# VulcanoMusic — production image (amd64 and arm64)

# Deno is the JavaScript runtime yt-dlp uses to solve YouTube challenges.
FROM denoland/deno:bin-2.9.0 AS deno

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    WEBPANEL_HOST=0.0.0.0

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=deno /deno /usr/local/bin/deno

# Non-root user (least privilege).
RUN groupadd --gid 1000 vulcano \
    && useradd --uid 1000 --gid vulcano --create-home --shell /usr/sbin/nologin vulcano \
    && mkdir -p /app/data \
    && chown -R vulcano:vulcano /app

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

# The code belongs to root, so the bot cannot change it; config, assets and data it can.
COPY main.py VERSION index.html style.css script.js ./
COPY --chown=vulcano:vulcano config.yml ./
COPY --chown=vulcano:vulcano assets/ ./assets/

USER vulcano

# tini as PID 1 for clean signal handling.
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-u", "main.py"]
