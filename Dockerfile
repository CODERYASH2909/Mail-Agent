# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# CPU-only PyTorch first (large layer, changes rarely), then the pinned application dependencies.
COPY requirements.txt requirements-postgres.txt ./
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.5,<3" \
 && pip install -r requirements.txt
# Optional PostgreSQL driver:  docker build --build-arg WITH_POSTGRES=true .
ARG WITH_POSTGRES=false
RUN if [ "$WITH_POSTGRES" = "true" ]; then pip install -r requirements-postgres.txt; fi

COPY app ./app

# Run as an unprivileged user; /app/data holds the SQLite file when no external database is configured.
RUN useradd --create-home --uid 10001 aurora && mkdir -p /app/data && chown -R aurora /app
USER aurora

ENV PORT=8080
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/healthz',timeout=4)"

# Cloud Run injects $PORT. A single worker keeps in-process run threads and the SQLite file simple.
CMD ["sh", "-c", "exec uvicorn app.main:app_factory --factory --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
