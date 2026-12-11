FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    AWS_NO_SIGN_REQUEST=YES \
    GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR \
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif,.TIF,.tiff,.TIFF \
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES=YES \
    GDAL_HTTP_MULTIPLEX=NO \
    GDAL_HTTP_TIMEOUT=25 \
    GDAL_HTTP_MAX_RETRY=3 \
    GDAL_HTTP_RETRY_DELAY=1 \
    GDAL_CACHEMAX=1024 \
    VSI_CACHE=TRUE \
    VSI_CACHE_SIZE=268435456 \
    TERRAPULSE_CACHE_DIR=/data/cache \
    TERRAPULSE_MAX_CACHE_GB=35.0

# Complete PEP 599 manylinux runtime shared libraries + RHEL->Debian CA bundle symlink for rasterio's bundled libcurl
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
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
    && mkdir -p /etc/pki/tls/certs \
    && ln -sf /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/terrapulse

COPY backend/requirements.txt /srv/terrapulse/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --only-binary=rasterio,numpy,scipy,shapely,pyproj,Pillow \
    -r /srv/terrapulse/backend/requirements.txt

COPY backend /srv/terrapulse/backend
COPY frontend /srv/terrapulse/frontend

RUN mkdir -p /data/cache

WORKDIR /srv/terrapulse/backend

# Verify at image build time that all native C-extensions (.so), CA bundle paths, and FastAPI app load cleanly
RUN python -c "import os, rasterio, scipy, numpy, shapely, pyproj, PIL, pystac_client, httpx; assert os.path.exists(os.environ['CURL_CA_BUNDLE']); from app.main import app; print('Smoke test OK:', app.title)"

EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=10s --start-period=40s --retries=4 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-keep-alive", "75"]
