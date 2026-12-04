FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AWS_NO_SIGN_REQUEST=YES \
    GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR \
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES=YES \
    GDAL_HTTP_MULTIPLEX=YES \
    GDAL_CACHEMAX=1024 \
    VSI_CACHE=TRUE \
    VSI_CACHE_SIZE=268435456 \
    TERRAPULSE_CACHE_DIR=/data/cache \
    TERRAPULSE_MAX_CACHE_GB=35.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/terrapulse

COPY backend/requirements.txt /srv/terrapulse/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /srv/terrapulse/backend/requirements.txt

COPY backend /srv/terrapulse/backend
COPY frontend /srv/terrapulse/frontend

RUN mkdir -p /data/cache

WORKDIR /srv/terrapulse/backend

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/api/health || exit 1

# 2 Uvicorn workers + internal threadpools balance 4 vCPUs and 12 GB RAM cleanly
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
