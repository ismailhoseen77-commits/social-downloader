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


def ydl_opts(**extra):
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "socket_timeout": 30, "retries": 3, "nocheckcertificate": False,
        # Never use the visitor's cookies/credentials.
        "cookiefile": None,
    }
    opts.update(extra)
    return opts


def friendly_error(e: Exception) -> UserError:
    msg = str(e).lower()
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
    return UserError("Download info ana jayni, link check kore abar try korun / "
                     "Could not fetch this link; check it and try again.", 502)


def fetch_info(url: str) -> dict:
    try:
        with yt_dlp.YoutubeDL(ydl_opts(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
    except UserError:
        raise
    except Exception as e:
        raise friendly_error(e)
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

    formats, seen = [], set()
    for f in info.get("formats") or []:
        fid = str(f.get("format_id") or "")
        if not fid or fid in seen or f.get("protocol") in ("mhtml",):
            continue
        vcodec, acodec = f.get("vcodec"), f.get("acodec")
        has_v, has_a = vcodec not in (None, "none"), acodec not in (None, "none")
        if not has_v and not has_a:
            continue
        size = f.get("filesize") or f.get("filesize_approx")
        if size and size > MAX_FILESIZE:
            continue
        seen.add(fid)
        height = f.get("height")
        label = (f"{height}p" if height else (f.get("format_note") or "Audio"))
        if has_v and not has_a:
            label += " (video only, sound merge hobe)"
        if has_a and not has_v:
            label = f"Audio {f.get('abr') or ''}kbps".strip()
        formats.append({
            "format_id": fid, "label": label, "ext": f.get("ext") or "mp4",
            "height": height or 0, "has_video": has_v, "has_audio": has_a,
            "filesize": size,
        })
    # Best combined first, then by height
    formats.sort(key=lambda x: (x["has_video"] and x["has_audio"], x["height"]), reverse=True)
    formats = formats[:24]
    if not formats:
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
    if format_id == "best":
        selector = "bv*+ba/b"
    elif format_id == "audio":
        selector = "ba/b"
    elif re.fullmatch(r"[\w.\-+]{1,64}", format_id):
        selector = f"{format_id}+ba/{format_id}/b"  # merge audio if video-only
    else:
        raise UserError("Format sothik na / Invalid format.")
    tmp = tempfile.mkdtemp(prefix="dl-")
    opts = ydl_opts(
        format=selector,
        outtmpl=os.path.join(tmp, "%(title).80s.%(ext)s"),
        max_filesize=MAX_FILESIZE,
        merge_output_format="mp4",
        restrictfilenames=True,
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
    except Exception as e:
        raise friendly_error(e)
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
                self.send_json({"ok": True, "yt_dlp": yt_dlp.version.__version__})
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
