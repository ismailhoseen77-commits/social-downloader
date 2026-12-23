FROM python:3.12-slim
# ffmpeg: merging + MP3 conversion. Deno: JS runtime yt-dlp now needs for
# YouTube (EJS challenge solving) and for the bgutil PO-token provider,
# which helps YouTube accept requests from a server IP.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip git ca-certificates \
    && curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh \
    && git clone --depth 1 --single-branch --branch 2.0.2 \
       https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil \
    && cd /opt/bgutil/server && deno install --allow-scripts=npm:canvas --frozen \
    && apt-get purge -y git unzip && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY static ./static
COPY start.sh .
RUN chmod +x start.sh && useradd -m appuser && chown -R appuser /app /opt/bgutil
USER appuser
ENV PORT=8000 DENO_DIR=/tmp/deno
EXPOSE 8000
CMD ["./start.sh"]
