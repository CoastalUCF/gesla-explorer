# Production image for GESLA Explorer.
#   docker build -t gesla-explorer .
#   docker run -p 8000:8000 -e GESLA_STORAGE=s3 -e GESLA_S3_BUCKET=... gesla-explorer
# See docs/DEPLOYMENT.md.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[s3,server]"

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /var/cache/gesla /app/GESLA_stations \
    && chown -R app:app /var/cache/gesla /app/GESLA_stations
USER app

ENV GESLA_ENV=production \
    GESLA_HOST=0.0.0.0 \
    GESLA_PORT=8000 \
    GESLA_DATA_DIR=/app/GESLA_stations \
    GESLA_CACHE_DIR=/var/cache/gesla \
    GESLA_PROXY_FIX=1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", \
     "--timeout", "120", "--access-logfile", "-", "gesla_explorer.wsgi:app"]
