# TerraPulse — Terrain-Aware Satellite Vegetation Stress Observatory

[![Live Observatory](https://img.shields.io/badge/Live_Observatory-geokatha.cv-10b981.svg)](https://geokatha.cv/)
[![License: MIT](https://img.shields.io/badge/License-MIT-059669.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](backend/requirements.txt)
[![Sensors](https://img.shields.io/badge/Sensors-Sentinel--2%20L2A%20%7C%20Landsat%208%2F9%20C2%20L2-0284c7.svg)](#key-features)
[![DEM](https://img.shields.io/badge/DEM-Copernicus%20GLO--30%20(30m)-0d9488.svg)](#key-features)

> **Live Web GIS Observatory:** **[https://geokatha.cv/](https://geokatha.cv/)** — Launch the interactive dashboard directly in your browser to analyze curated Northern Himalayan vs. Indo-Gangetic benchmark sites or draw any custom polygon worldwide.

**TerraPulse** is an open-source, near-real-time Web GIS platform that monitors canopy vigor, water stress, and seasonal anomalies anywhere on Earth using **ESA Sentinel-2 Level-2A (10–20m)**, **USGS Landsat 8/9 Collection 2 Level-2 (30m)**, and **Copernicus GLO-30 (30m) Digital Elevation Models**—with **zero API keys, zero cloud vendor lock-in, and canopy-stratified topographic illumination normalization**.

---

## Why TerraPulse Goes Beyond Standard Flat-Terrain NDVI Dashboards

Most vegetation dashboards assume flat terrain and rely solely on single-date NDVI. In hilly and mountainous landscapes (such as the Indian Himalayas, Western Ghats, Alps, or Rockies), standard pipelines suffer from three critical flaws:

1. **Topographic Illumination Bias in Non-Ratio Indices:** While pure band ratios like NDVI partially cancel uniform multiplicative shading, **EVI** contains an additive canopy background constant (`+1.0`) in its denominator—causing sunlit south-facing slopes and shaded north-facing slopes to report dramatically skewed vigor values (up to a **3× artificial gap** on uncorrected surface reflectance). Furthermore, coarse 90m DEM terrain corrections inside standard Sentinel-2 L2A (Sen2Cor) products frequently leave 30m sub-ridge residuals and diffuse blue/NIR over-brightening on steep slopes.
2. **Mountain Shadow Misclassification:** Standard cloud masks routinely discard `SCL = 2` (*Dark Area / Topographic Shadow*) pixels, punching massive data voids across healthy north-facing mountain forests during autumn and winter. TerraPulse preserves clear topographic shadows and normalizes their reflectance in metric UTM space.
3. **Single-Index Blindness & Phenology Confusion:** Chlorophyll loss (NDVI) lags behind leaf water loss, and low winter greenness in freshly sown Rabi cropland is normal phenology—not crop failure. TerraPulse combines **NDVI, Topo-EVI, NDMI (SWIR1 moisture), and NDRE (Red-Edge chlorophyll)** anchored to a **3-year same-season historical baseline** so seasonal phenology is separated from true abnormal stress.

---

## Key Features

* **Dual-Sensor Keyless STAC Engine:**
  * **Sentinel-2 L2A (10–20m + Red-Edge):** Streamed from AWS Earth Search with pixel-level BOA offset verification (`_resolve_s2_item_offset`) and 30m Copernicus DEM residual refinement.
  * **USGS Landsat 8/9 C2 L2 (30m LaSRC):** Streamed via Microsoft Planetary Computer (cached collection-level SAS tokens) demonstrating full primary **SCS+C** topographic normalization on uncorrected surface reflectance.
* **Canopy-Stratified Topographic Normalization with Self-Validating Quality Gate:**
  * Derives metric UTM slope ($\alpha$), aspect ($\phi_a$), and per-pixel solar incidence ($\cos i$) via Horn's (1981) $3 \times 3$ operator on 30m Copernicus DEM (seamlessly mosaicked across tile boundaries).
  * Applies canopy-stratified **SCS+C** (*Soenen et al., 2005*) and **Empirical-Rotation** (*Tan et al., 2010; Reese & Olsson, 2011*) with an automatic non-degradation quality gate—acting as an **exact `0.0000 ΔEVI` identity** on flat alluvial plains while removing **50%–93%** of terrain illumination bias on mountain slopes.
* **Interactive Web GIS Studio (FastAPI + Leaflet + Chart.js):**
  * Draw any custom **Polygon / Rectangle** or pick **Lat/Lon + Radius** anywhere on Earth (up to 120 $\text{km}^2$ per on-demand run).
  * **Before vs. After Topographic Correction Split-Swipe Slider** (for both EVI and True-Color RGB).
  * **8-Sector Compass Aspect Radar Chart** (`N, NE, E, SE, S, SW, W, NW`), **3-Year Seasonal Baseline & Trajectory Chart**, and **Slope / Elevation Gradient Charts**.
  * One-click **11-band Float32 GeoTIFF** (with named bands for QGIS / ArcGIS Pro) and **Statistical CSV** exports.

---

## Independent Multi-Sensor Validation (Himalayas vs. Indo-Gangetic Plains)

All five Indian preset benchmark sites were cross-validated against **USGS Landsat 8/9 C2 L2**, **NASA MODIS `MOD13Q1`** (official 250m 16-day NDVI/EVI), **NASA `NASADEM`** (30m SRTM), and **NOAA astronomical solar geometry**:

### 1. Sensor & Physical Model Verification
* **Elevation & Slope (Garhwal Himalayas):** Copernicus GLO-30 (`2,151–3,673 m`, `31.4°` mean slope) matched **NASA NASADEM** at **$r = 0.99949$** (`RMSE = 14.9 m` across `68°` cliffs; `2.3–2.8 m` RMSE on Indo-Gangetic plains).
* **Solar Geometry:** Scene solar elevation & azimuth matched **NOAA astronomical equations** within **`0.13°–0.44°`** across all sites.
* **Cross-Mission Index Agreement:** Pixel-level Sentinel-2 vs. Landsat-9 correlations reached **$r = 0.955$ (NDVI)** and **$r = 0.939$ (NDMI)** in Garhwal ($n = 39{,}303$), and **$r = 0.926$ (EVI)** / **$r = 0.912$ (NDVI)** on Indo-Gangetic cropland ($n = 39{,}567$). Garhwal EVI converged across all three missions: **Sentinel-2 (`0.289`)**, **Landsat-9 (`0.271–0.284`)**, and **NASA MODIS `MOD13Q1` (`0.293`)**.

### 2. Five-Site Benchmark Summary (Post-Correction)

| Benchmark Region | Terrain Regime (Mean Slope) | Landsat 8/9 Primary SCS+C $\|r(\text{EVI}, \cos i)\|$ | Landsat S−N Slope EVI Gap (Before $\rightarrow$ After) | Sentinel-2 L2A 30m Refinement $\|r(\text{EVI}, \cos i)\|$ | Flat / Mountain Outcome |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Garhwal Himalayas — Chopta & Mandal (Uttarakhand)** | Steep Mountainous (`31.4°`) | `0.908` $\rightarrow$ `0.202` (**77.7% removed**) | `+0.2605` $\rightarrow$ **`+0.0035`** | `0.156` $\rightarrow$ `0.079` (**49.1% removed**) | Eliminates severe north-slope shadow bias |
| **Kullu Valley Slopes & Orchards (Himachal Pradesh)** | Steep Mountainous (`26.1°`) | `0.830` $\rightarrow$ `0.183` (**77.9% removed**) | `+0.1569` $\rightarrow$ **`-0.0002`** | `0.089` $\rightarrow$ `0.089` (Quality-gated) | Collapses `+0.157` valley-wall gap to zero |
| **Dhauladhar Foothills — Palampur Tea Belt (HP)** | Hilly / Rolling (`8.1°`) | `0.761` $\rightarrow$ `0.057` (**92.5% removed**) | `+0.0676` $\rightarrow$ `-0.0226` | `0.128` $\rightarrow$ `0.026` (**79.8% removed**) | Strong normalization on both sensors |
| **Himalayan Tarai — Pantnagar Cropland (Uttarakhand)** | Flat Alluvial Control (`0.84°`) | Identity (`0.2501` $\rightarrow$ `0.2501`) | `0.0000 Δ` | Identity (`0.2522` $\rightarrow$ `0.2522`) | Exact identity across `29°N` DEM seam |
| **Indo-Gangetic Plains — Rural Jagraon (Punjab)** | Flat Alluvial Control (`0.48°`) | Identity (`0.2270` $\rightarrow$ `0.2270`) | `0.0000 Δ` | Identity (`0.1952` $\rightarrow$ `0.1952`) | Zero distortion on flat irrigated farmland |

---

## Project Architecture

```text
terrapulse/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI REST endpoints, GZip, CORS & static frontend mount
│   │   ├── pipeline.py          # End-to-end async/threaded multi-sensor orchestrator
│   │   ├── stac_client.py       # Keyless AWS Earth Search + Planetary Computer COG reader
│   │   ├── topo_correction.py   # Horn 3x3 slope/aspect, cos(i), Canopy-Stratified SCS+C & gate
│   │   ├── indices.py           # Mountain shadow-preserving masks, NDVI, EVI, NDMI, NDRE & Stress
│   │   ├── terrain_stats.py     # Aspect/Slope/Elevation stats, EPSG:3857 PNGs, GeoTIFF/CSV export
│   │   ├── presets.py           # Curated Northern Himalayan & Indo-Gangetic benchmark sites
│   │   └── cache.py             # Local SSD cache with automatic size pruning
│   └── requirements.txt
├── frontend/
│   ├── index.html               # Interactive Web GIS layout & scientific methodology modal
│   ├── styles.css               # Dark geospatial studio theme
│   └── app.js                   # Leaflet, Leaflet.draw, CSS clip-path split swipe & Chart.js
├── deploy/
│   ├── Dockerfile               # Production Python 3.11 + GDAL/VSICURL container
│   ├── docker-compose.yml       # Tuned for 4 vCPU / 12 GB RAM / 100+ GB SSD Ubuntu VPS
│   ├── nginx.conf               # Reverse proxy with compression & satellite query timeouts
│   └── setup_vps.sh             # Turnkey 1-command Ubuntu VPS installer
├── run_local.ps1                # One-command local launcher (Windows PowerShell)
├── run_local.sh                 # One-command local launcher (Linux / macOS)
└── LICENSE                      # MIT License
```

---

## Local Quickstart (Windows / Linux / macOS)

```bash
# 1. Create a Python 3.11+ virtual environment & install dependencies
uv venv .venv --python 3.11
uv pip install -r backend/requirements.txt

# 2. Launch TerraPulse
# Windows PowerShell:
.\run_local.ps1
# Linux / macOS:
bash run_local.sh
```

Open **http://127.0.0.1:8000** in your browser.

---

## One-Command Live Deployment on Ubuntu VPS (4 vCPU / 12 GB RAM / 100+ GB SSD)

* **Official Live Deployment:** **[https://geokatha.cv/](https://geokatha.cv/)** (`GET https://geokatha.cv/health`)

To self-host your own instance, SSH into an Ubuntu 22.04 / 24.04 VPS and run:

```bash
curl -fsSL https://raw.githubusercontent.com/nitdahiya/terrapulse/main/deploy/setup_vps.sh | bash
```

The installer automatically checks whether port `80` is free or already used by an existing reverse proxy (Nginx / Caddy / Coolify / Traefik), selects port `80` (if free) or conflict-free port `8080`, verifies Docker health, and prints both your direct live URL and upstream gateway target (`127.0.0.1:8080` / Docker bridge IP).

Or manually with Docker Compose:

```bash
git clone https://github.com/nitdahiya/terrapulse.git
cd terrapulse/deploy
TERRAPULSE_PORT=8080 sudo docker compose up -d --build --remove-orphans
curl http://127.0.0.1:8080/health
curl http://127.0.0.1:8080/api/selfcheck
```

### Optional: Enable Free HTTPS (Domain + Let's Encrypt)
Point your domain's `A` record to your Ubuntu VPS public IP, set `server_name yourdomain.com;` in `deploy/nginx.conf`, or run Caddy / Certbot in front of port `80`.

---

## Key Scientific References

1. **Soenen, S. A., Peddle, D. R., & Coburn, C. A. (2005).** *SCS+C: A modified sun-canopy-sensor topographic correction in forested terrain.* IEEE Transactions on Geoscience and Remote Sensing, 43(9), 2148–2159.
2. **Tan, B., et al. (2010).** *Improved forest change detection with terrain illumination corrected Landsat images.* Remote Sensing of Environment, 114(8), 1788–1797.
3. **Reese, H., & Olsson, H. (2011).** *C-correction of optical satellite data over alpine vegetation areas.* Remote Sensing of Environment, 115(6), 1387–1400.
4. **Huete, A., et al. (2002).** *Overview of the radiometric and biophysical performance of the MODIS vegetation indices.* Remote Sensing of Environment, 83(1–2), 195–213.
5. **Horn, B. K. P. (1981).** *Hill shading and the reflectance map.* Proceedings of the IEEE, 69(1), 14–47.

---

## License

Released under the [MIT License](LICENSE).
