FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AWS_NO_SIGN_REQUEST=YES \
    GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR \
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES=YES \
    GDAL_HTTP_MULTIPLEX=YES \
    GDAL_HTTP_TIMEOUT=25 \
    GDAL_CACHEMAX=1024 \
    VSI_CACHE=TRUE \
    VSI_CACHE_SIZE=268435456 \
    TERRAPULSE_CACHE_DIR=/data/cache \
    TERRAPULSE_MAX_CACHE_GB=35.0

# Complete PEP 599 manylinux runtime shared libraries for rasterio (GDAL), scipy (OpenMP), shapely, pyproj & Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    libexpat1 \
    libgomp1 \
    libstdc++6 \
    libglib2.0-0 \
    libgl1 \
    libx11-6 \
    libxext6 \
    libxrender1 \
    libice6 \
    libsm6 \
    zlib1g \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/terrapulse

COPY backend/requirements.txt /srv/terrapulse/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /srv/terrapulse/backend/requirements.txt

COPY backend /srv/terrapulse/backend
COPY frontend /srv/terrapulse/frontend

RUN mkdir -p /data/cache

WORKDIR /srv/terrapulse/backend

# Verify at image build time that all native C-extensions (.so) and FastAPI app load cleanly
RUN python -c "import rasterio, scipy, numpy, shapely, pyproj, PIL, pystac_client, httpx; from app.main import app; print('Smoke test OK:', app.title)"

EXPOSE 8000

# Explicit IPv4 127.0.0.1 avoids Bookworm ::1 IPv6 loopback mismatch; 40s start-period prevents false unhealthy state
HEALTHCHECK --interval=20s --timeout=10s --start-period=40s --retries=4 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

# Direct Uvicorn server (eliminates inner Nginx 502 hop; --timeout-keep-alive 75 prevents external gateway 502s)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-keep-alive", "75"]
