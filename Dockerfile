# Wine inventory app image (TASKS.md 8.1). Built for linux/amd64 (Synology DS225+).
FROM python:3.12-slim

# HOME=/tmp: the container may run as any uid (PUID), which has no home dir.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    HOME=/tmp \
    BIND=0.0.0.0:8000 \
    OCR_LANGS=eng+fra+deu+ita+spa+por

# tesseract + label languages for OCR; tini reaps processes and forwards signals;
# tzdata so TZ (compose.yaml) gives "today" in the household's time zone.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-fra tesseract-ocr-deu tesseract-ocr-ita \
        tesseract-ocr-spa tesseract-ocr-por \
        tini \
        tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first (cached layer), from the pinned list.
COPY requirements.txt .
RUN pip install -r requirements.txt

# App code is run from /app, not pip-installed: migrations/ sits beside the
# wine/ package and is located relative to it.
COPY wine/ wine/
COPY migrations/ migrations/
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# Default non-root user. Compose overrides the uid:gid (PUID/PGID) to match the
# Synology user that owns the shared folder; the code is world-readable so any
# uid works. The chmods also strip Synology ACLs, which files built from a DSM
# shared folder carry into the image (else: "exec entrypoint.sh: Permission
# denied").
RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin wine \
 && mkdir -p /data && chown wine:wine /data \
 && chmod -R a+rX /app \
 && chmod 755 /usr/local/bin/entrypoint.sh
USER wine

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
