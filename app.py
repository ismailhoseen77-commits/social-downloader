#!/usr/bin/env python3
"""Social media video/photo downloader — Python stdlib + yt-dlp.

Safety notes:
- Only http/https URLs on ports 80/443, host must resolve to public IPs only
  (blocks localhost / private-network SSRF targets for the submitted URL).
- No user credentials or cookies are accepted or stored.
- Duration / file-size limits and basic per-IP rate limiting.
- Users must only download their own or permitted content (see UI notice).
"""
import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yt_dlp

BASE = Path(__file__).parent
STATIC = BASE / "static"
PORT = int(os.environ.get("PORT", "8000"))
MAX_DURATION = int(os.environ.get("MAX_DURATION_SECONDS", "1800"))      # 30 min
MAX_FILESIZE = int(os.environ.get("MAX_FILESIZE_BYTES", str(200 * 1024 * 1024)))  # 200 MB
MAX_IMAGE = 15 * 1024 * 1024

PLATFORMS = [
    ("tiktok.com", "TikTok"), ("youtube.com", "YouTube"), ("youtu.be", "YouTube"),
    ("facebook.com", "Facebook"), ("fb.watch", "Facebook"),
    ("instagram.com", "Instagram"), ("twitter.com", "X (Twitter)"),
    ("x.com", "X (Twitter)"), ("pinterest.", "Pinterest"), ("pin.it", "Pinterest"),
    ("reddit.com", "Reddit"), ("redd.it", "Reddit"), ("vimeo.com", "Vimeo"),
    ("dailymotion.com", "Dailymotion"), ("twitch.tv", "Twitch"),
    ("snapchat.com", "Snapchat"), ("threads.net", "Threads"),
    ("linkedin.com", "LinkedIn"), ("soundcloud.com", "SoundCloud"),
]


def detect_platform(host: str) -> str:
    host = host.lower()
    for needle, name in PLATFORMS:
        if needle in host:
            return name
    return "Other / অন্যান্য"


class UserError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def validate_public_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise UserError("Sothik link din / Please paste a valid link.")
    url = url.strip()
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https"):
        raise UserError("Shudhu http/https link cholbe / Only http/https links are allowed.")
    if p.username or p.password:
        raise UserError("Link-e password thaka jabe na / Links with credentials are not allowed.")
    if p.port not in (None, 80, 443):
        raise UserError("Ei port allowed na / This port is not allowed.")
    host = p.hostname
    if not host or host in ("localhost",) or host.endswith(".local"):
        raise UserError("Ei link allowed na / This link is not allowed.")
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise UserError("Link-er website khuje pawa jayni / Could not resolve that link's host.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        # Some sandboxed dev environments resolve every host to the
        # 198.18.0.0/15 benchmarking range; only allow it when explicitly
        # enabled for local testing (never set this in production).
        if (os.environ.get("ALLOW_BENCHMARK_IPS") == "1"
                and ip in ipaddress.ip_network("198.18.0.0/15")):
            continue
        if not ip.is_global:
            raise UserError("Private/local link allowed na / Private or local links are blocked.")
    return url


# ---- basic per-IP rate limiting ----
_hits = defaultdict(deque)
_lock = threading.Lock()


def rate_limit(ip: str, bucket: str, limit: int, window: int = 600):
    now = time.time()
    with _lock:
        dq = _hits[(ip, bucket)]
        while dq and dq[0] < now - window:
            dq.popleft()
        if len(dq) >= limit:
            raise UserError("Onek beshi try hoyeche, ektu pore abar try korun / "
                            "Too many requests, please wait a few minutes.", 429)
        dq.append(now)


def is_youtube(url: str) -> bool:
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return "youtube.com" in host or host == "youtu.be" or host.endswith(".youtu.be")


def ydl_opts(url: str = "", clients=None, **extra):
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "socket_timeout": 30, "retries": 3, "fragment_retries": 3,
        "extractor_retries": 2, "nocheckcertificate": False,
        # Never use the visitor's cookies/credentials.
        "cookiefile": None,
    }
    if is_youtube(url):
        # YouTube often bot-blocks datacenter/server IPs on the default web
        # client. Ask yt-dlp to also try alternative player clients that can
        # work without cookies or a PO token; whichever client answers wins.
        # (No cookie/credential support is added — by design.)
        opts["extractor_args"] = {"youtube": {
            "player_client": clients or ["default"],
        }}
        opts["retries"] = 5
        opts["fragment_retries"] = 5
        opts["extractor_retries"] = 3
    opts.update(extra)
    return opts


def friendly_error(e: Exception, url: str = "") -> UserError:
    msg = str(e).lower()
    # YouTube bot-check on a server IP: say so plainly instead of a generic
    # error, and point the user at platforms that usually work.
    if is_youtube(url) and any(s in msg for s in (
            "sign in to confirm", "not a bot", "bot", "403", "429",
            "po token", "potoken", "http error 403", "too many requests")):
        return UserError(
            "YouTube ei server-ke block koreche (bot check), tai ekhon YouTube "
            "video download hocche na. TikTok / Facebook / Instagram link try "
            "korun, ba pore abar try korun / YouTube is blocking this server "
            "(bot check), so YouTube downloads may not work right now. Try a "
            "TikTok / Facebook / Instagram link, or try again later.", 502)
    if "not a bot" in msg or ("sign in to confirm" in msg and "age" not in msg):
        return UserError("Platform server-ke block koreche (bot check), pore abar try korun / "
                         "The platform blocked the server (bot check); please try again later.", 502)
    if any(s in msg for s in ("timed out", "timeout", "connection", "network", "temporary failure")):
        return UserError("Platform theke info ante deri hocche, ektu pore abar try korun / "
                         "The platform took too long to respond; please try again shortly.", 502)
    if any(s in msg for s in ("private", "login required", "log in", "sign in to confirm your age",
                               "age-restricted", "cookies", "members-only", "join this channel")):
        return UserError("Ei video private ba login chara download hobe na / "
                         "This is private or needs login, so it cannot be downloaded.", 403)
    if "unsupported url" in msg or "no suitable extractor" in msg:
        return UserError("Ei link support kore na / This link is not supported.", 415)
    if any(s in msg for s in ("unavailable", "removed", "not found", "404")):
        return UserError("Video pawa jayni (delete/private hote pare) / "
                         "Content not found — it may be deleted or private.", 404)
    if "sign in to confirm" in msg or "bot" in msg or "403" in msg:
        return UserError("Platform server-ke block koreche, pore abar try korun / "
                         "The platform blocked the server; please try again later.", 502)
    detail = re.sub(r"https?://\S+", "<url>", str(e))[:300]
    return UserError("Download info ana jayni, link check kore abar try korun / "
                     f"Could not fetch this link; check it and try again. [{detail}]", 502)


def _is_watermarked(f: dict) -> bool:
    text = f"{f.get('format_note') or ''} {f.get('format_id') or ''}".lower()
    if any(s in text for s in ("non-watermark", "no watermark", "no-watermark",
                                "without watermark", "watermark-free")):
        return False
    return "watermark" in text


def _codec_score(f: dict) -> int:
    # Prefer widely playable codecs when quality/size are otherwise equal.
    v = str(f.get("vcodec") or "").lower()
    if v.startswith(("h264", "avc")):
        return 3
    if v.startswith(("h265", "hevc", "bytevc")):
        return 2
    if v.startswith(("vp9", "vp09")):
        return 1
    return 0


def clean_formats(info: dict) -> list:
    """Turn raw yt-dlp formats into a short, de-duplicated button list.

    - Exact/near duplicates (same quality + ext + approx size, e.g. TikTok
      CDN mirrors "-0"/"-1" and h264-vs-h265 twins) collapse to the best one.
    - Watermarked variants are dropped when a clean variant exists.
    - Portrait quality uses the short side (576x1024 -> 540p-ish, not 1024p).
    - Audio-only is labelled clearly, with bitrate when known/estimable.
    - Formats with no useful info (no dimensions, no size, no bitrate)
      are hidden unless nothing better exists.
    """
    duration = info.get("duration")
    raw, seen_ids = [], set()
    for f in info.get("formats") or []:
        fid = str(f.get("format_id") or "")
        if not fid or fid in seen_ids:
            continue
        seen_ids.add(fid)
        if f.get("protocol") in ("mhtml",) or "storyboard" in str(f.get("format_note") or "").lower():
            continue
        has_v = f.get("vcodec") not in (None, "none")
        has_a = f.get("acodec") not in (None, "none")
        if not has_v and not has_a:
            continue
        size = f.get("filesize") or f.get("filesize_approx")
        if size and size > MAX_FILESIZE:
            continue
        width, height = f.get("width"), f.get("height")
        quality = min(width, height) if (width and height) else (height or width)
        if quality:  # snap to the usual ladder (576-wide TikTok -> 540p)
            for rung in (144, 240, 360, 480, 540, 720, 1080, 1440, 2160):
                if abs(quality - rung) <= 0.1 * rung:
                    quality = rung
                    break
        raw.append({
            "format_id": fid, "ext": (f.get("ext") or "mp4").lower(),
            "height": height or 0, "quality": quality or 0,
            "has_video": has_v, "has_audio": has_a, "filesize": size,
            "abr": f.get("abr"), "tbr": f.get("tbr"), "fps": f.get("fps"),
            "watermarked": _is_watermarked(f), "_codec": _codec_score(f),
            "_note": str(f.get("format_note") or ""),
        })

    # Downloads must be watermark-free: watermarked variants are excluded
    # entirely, never offered as a button.
    if any(x["has_video"] and x["watermarked"] for x in raw) and \
            not any(x["has_video"] and not x["watermarked"] for x in raw):
        raise UserError(
            "Ei video shudhu watermark shoho pawa jacche, watermark chara "
            "download ekhon sombhob na. Onno link try korun / This video is "
            "only available with a watermark, so a watermark-free download "
            "is not possible right now. Please try another link.", 502)
    raw = [x for x in raw if not x["watermarked"]]

    # Hide entries with no useful info when better-described ones exist.
    def useful(x):
        return bool(x["quality"] or x["filesize"] or x["abr"] or x["tbr"])
    if any(useful(x) for x in raw):
        raw = [x for x in raw if useful(x) or not x["has_video"]]

    def score(x):
        return (x["has_video"] and x["has_audio"], x["_codec"],
                bool(x["filesize"]), x["tbr"] or 0, x["filesize"] or 0)

    def approx_same_size(a, b):
        if not a or not b:
            return True  # unknown size duplicates a known one at same quality
        return abs(a - b) <= max(300 * 1024, 0.15 * max(a, b))

    kept = []
    for x in sorted(raw, key=score, reverse=True):
        dup = False
        for k in kept:
            if x["has_video"] and k["has_video"]:
                if (x["quality"] == k["quality"] and x["ext"] == k["ext"]
                        and x["has_audio"] == k["has_audio"]
                        and approx_same_size(x["filesize"], k["filesize"])):
                    dup = True
                    break
            elif not x["has_video"] and not k["has_video"]:
                # Audio: dedupe by ext + bitrate bucket (16 kbps steps);
                # unknown-bitrate audio duplicates any same-ext audio.
                xa, ka = x["abr"] or x["tbr"], k["abr"] or k["tbr"]
                if x["ext"] == k["ext"] and (not xa or not ka
                                              or abs(xa - ka) <= 16):
                    dup = True
                    break
        if not dup:
            kept.append(x)

    # A video-only entry is redundant if the same quality already has sound.
    combined_q = {x["quality"] for x in kept
                  if x["has_video"] and x["has_audio"]}
    kept = [x for x in kept if not (x["has_video"] and not x["has_audio"]
                                     and x["quality"] in combined_q)]

    videos = sorted((x for x in kept if x["has_video"]),
                    key=lambda x: (x["quality"], x["filesize"] or 0), reverse=True)
    audios = sorted((x for x in kept if not x["has_video"]),
                    key=lambda x: (x["abr"] or x["tbr"] or 0), reverse=True)[:3]

    out = []
    for x in videos + audios:
        if x["has_video"]:
            label = f"{x['quality']}p" if x["quality"] else "Video"
            if x["fps"] and x["fps"] > 30:
                label += f"{int(round(x['fps']))}"
            if not x["has_audio"]:
                label += " (sound merge hobe / audio will be merged)"
        else:
            abr = x["abr"] or x["tbr"]
            if not abr and x["filesize"] and duration:
                abr = x["filesize"] * 8 / duration / 1000  # estimate kbps
            label = "Audio only / শুধু অডিও"
            if abr:
                label += f" — {int(round(abr))} kbps"
        out.append({
            "format_id": x["format_id"], "label": label, "ext": x["ext"],
            "height": x["height"], "has_video": x["has_video"],
            "has_audio": x["has_audio"], "filesize": x["filesize"],
            "_tbr": x["tbr"],
        })

    # Same label twice (e.g. two 540p bitrates): disambiguate with bitrate.
    counts = {}
    for o in out:
        counts[o["label"]] = counts.get(o["label"], 0) + 1
    for o in out:
        if counts[o["label"]] > 1 and o["_tbr"]:
            o["label"] += f" • {int(round(o['_tbr']))} kbps"
        del o["_tbr"]
    return out[:12]


def fetch_info(url: str) -> dict:
    # YouTube: different player clients get blocked differently per server
    # IP, so try several in turn; first that returns formats wins.
    attempts = ([["default"], ["tv"], ["android_vr"], ["web_embedded"],
                 ["ios"], ["mweb"], ["tv_embedded"]] if is_youtube(url) else [None])
    info, last_err = None, None
    for clients in attempts:
        try:
            with yt_dlp.YoutubeDL(ydl_opts(url, clients=clients, skip_download=True)) as ydl:
                info = ydl.extract_info(url, download=False)
            if info and (info.get("formats") or info.get("entries")):
                break
            last_err = Exception("no formats")
        except Exception as e:
            last_err = e
    if info is None or not (info.get("formats") or info.get("entries")):
        raise friendly_error(last_err or Exception("no formats"), url)
    if info is None:
        raise UserError("Kichu pawa jayni / Nothing found at this link.", 404)
    if info.get("_type") == "playlist" or "entries" in info:
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise UserError("Playlist-e kichu pawa jayni / Playlist is empty.", 404)
        info = entries[0]
    duration = info.get("duration")
    if duration and duration > MAX_DURATION:
        raise UserError(f"Video onek lomba (max {MAX_DURATION // 60} minute) / "
                        f"Video too long (max {MAX_DURATION // 60} minutes).", 413)

    formats = clean_formats(info)
    # Clear headline options Ismail asked for, on every platform with media:
    # High Quality video (best merged, capped 1080p for size/speed) + MP3.
    headline = [
        {"format_id": "hq", "label": "⭐ High Quality Video / সেরা ভিডিও (1080p পর্যন্ত)",
         "ext": "mp4", "height": 1080, "has_video": True, "has_audio": True, "filesize": None},
        {"format_id": "mp3", "label": "🎵 Audio MP3 / শুধু গান-অডিও (MP3)",
         "ext": "mp3", "height": 0, "has_video": False, "has_audio": True, "filesize": None},
    ]
    formats = headline + [f for f in formats if f["format_id"] not in ("hq", "mp3")]
    if len(formats) == 2:
        # Direct media file / extractor with a single stream
        formats = [{"format_id": "best", "label": "Best quality / সেরা কোয়ালিটি",
                    "ext": info.get("ext") or "mp4", "height": info.get("height") or 0,
                    "has_video": True, "has_audio": True, "filesize": None}]

    thumbs, tseen = [], set()
    for t in (info.get("thumbnails") or []):
        u = t.get("url")
        if u and u not in tseen and u.startswith("http"):
            tseen.add(u)
            thumbs.append({"url": u, "width": t.get("width"), "height": t.get("height")})
    if info.get("thumbnail") and info["thumbnail"] not in tseen:
        thumbs.insert(0, {"url": info["thumbnail"], "width": None, "height": None})

    return {
        "title": info.get("title") or "Untitled",
        "platform": detect_platform(urllib.parse.urlparse(url).hostname or ""),
        "duration": duration,
        "uploader": info.get("uploader") or info.get("channel"),
        "thumbnail": info.get("thumbnail"),
        "formats": formats,
        "photos": thumbs[-6:],
        "webpage_url": info.get("webpage_url") or url,
    }


def download_to_temp(url: str, format_id: str):
    # Watermark-free only, even if a watermarked format_id is requested
    # directly (TikTok's watermarked variant has format_id "download").
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if "watermark" in format_id.lower() or ("tiktok" in host and format_id == "download"):
        raise UserError(
            "Watermark shoho download deya hoy na, watermark chara quality "
            "bechhe nin / Watermarked downloads are not offered; please pick "
            "a watermark-free quality.", 400)
    postprocessors = []
    if format_id in ("best", "hq"):
        selector = ("bv*[ext=mp4][height<=1080]+ba[ext=m4a]/"
                    "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b")
    elif format_id in ("audio", "mp3"):
        selector = "ba/b"
        postprocessors = [{"key": "FFmpegExtractAudio",
                           "preferredcodec": "mp3", "preferredquality": "192"}]
    elif re.fullmatch(r"[\w.\-+]{1,64}", format_id):
        selector = f"{format_id}+ba/{format_id}/b"  # merge audio if video-only
    else:
        raise UserError("Format sothik na / Invalid format.")
    tmp = tempfile.mkdtemp(prefix="dl-")
    opts = ydl_opts(
        url,
        format=selector,
        outtmpl=os.path.join(tmp, "%(title).80s.%(ext)s"),
        max_filesize=MAX_FILESIZE,
        merge_output_format="mp4",
        postprocessors=postprocessors,
        restrictfilenames=True,
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
    except Exception as e:
        raise friendly_error(e, url)
    # Merged file may have .mp4 extension instead of prepared name
    if not os.path.exists(path):
        files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
        if not files:
            raise UserError("Download file toiri hoyni / Download failed.", 502)
        path = max(files, key=os.path.getsize)
    if os.path.getsize(path) > MAX_FILESIZE:
        os.unlink(path)
        raise UserError("File onek boro / File is too large.", 413)
    return path


class Handler(BaseHTTPRequestHandler):
    server_version = "SocialDownloader/1.0"

    def log_message(self, fmt, *args):  # keep logs minimal, no URLs with tokens
        print(f"{self.client_address[0]} {self.command} {self.path.split('?')[0]}")

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def client_ip(self):
        # Render/most proxies set X-Forwarded-For; use first hop for rate limiting.
        xff = self.headers.get("X-Forwarded-For", "")
        return xff.split(",")[0].strip() or self.client_address[0]

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            if parsed.path in ("/", "/index.html"):
                data = (STATIC / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(data)
            elif parsed.path == "/api/health":
                pot = False
                try:
                    with urllib.request.urlopen("http://127.0.0.1:4416/ping", timeout=3) as r:
                        pot = r.status == 200
                except Exception:
                    pass
                self.send_json({"ok": True, "version": "2026-12-23-mp3-hq2",
                                "yt_dlp": yt_dlp.version.__version__, "pot_provider": pot})
            elif parsed.path == "/api/download":
                qs = urllib.parse.parse_qs(parsed.query)
                url = validate_public_url((qs.get("url") or [""])[0])
                fmt = (qs.get("format_id") or ["best"])[0]
                rate_limit(self.client_ip(), "download", 10)
                path = download_to_temp(url, fmt)
                try:
                    size = os.path.getsize(path)
                    name = os.path.basename(path)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.send_header("Content-Disposition",
                                     f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
                    self.end_headers()
                    with open(path, "rb") as fh:
                        while chunk := fh.read(1024 * 256):
                            self.wfile.write(chunk)
                finally:
                    try:
                        os.unlink(path)
                        os.rmdir(os.path.dirname(path))
                    except OSError:
                        pass
            elif parsed.path == "/api/photo":
                qs = urllib.parse.parse_qs(parsed.query)
                url = validate_public_url((qs.get("url") or [""])[0])
                rate_limit(self.client_ip(), "photo", 30)
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                try:
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        ctype = resp.headers.get_content_type()
                        if not ctype.startswith("image/"):
                            raise UserError("Eta chobi na / That is not an image.", 415)
                        data = resp.read(MAX_IMAGE + 1)
                except UserError:
                    raise
                except Exception:
                    raise UserError("Chobi ana jayni, pore abar try korun / "
                                    "Could not fetch that photo; try again later.", 502)
                if len(data) > MAX_IMAGE:
                    raise UserError("Chobi onek boro / Image too large.", 413)
                ext = ctype.split("/")[-1].replace("jpeg", "jpg")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition", f'attachment; filename="photo.{ext}"')
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_json({"error": "Not found"}, 404)
        except UserError as e:
            self.send_json({"error": str(e)}, e.status)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.send_json({"error": "Server error, pore abar try korun / Server error, try again."}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            if parsed.path != "/api/info":
                self.send_json({"error": "Not found"}, 404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 8192:
                raise UserError("Request onek boro / Request too large.", 413)
            payload = json.loads(self.rfile.read(length) or b"{}")
            url = validate_public_url(payload.get("url", ""))
            rate_limit(self.client_ip(), "info", 20)
            self.send_json(fetch_info(url))
        except UserError as e:
            self.send_json({"error": str(e)}, e.status)
        except (ValueError, json.JSONDecodeError):
            self.send_json({"error": "Sothik link din / Please paste a valid link."}, 400)
        except Exception:
            self.send_json({"error": "Server error, pore abar try korun / Server error, try again."}, 500)


if __name__ == "__main__":
    print(f"Listening on 0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
