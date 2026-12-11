"""
TerraPulse FastAPI Server:
Serves the REST geospatial analysis API, GeoTIFF/CSV export endpoints, and the interactive Leaflet Web GIS frontend.
"""

import asyncio
from pathlib import Path
from typing import Any, Dict, Literal, Optional

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .cache import cache
from .pipeline import make_aoi_from_point, run_terrapulse_analysis
from .presets import PRESET_REGIONS
from .stac_client import run_gdal_stac_selfcheck

app = FastAPI(
    title="TerraPulse — Terrain-Aware Satellite Vegetation Stress Monitor",
    description=(
        "Near-real-time Sentinel-2 L2A & Copernicus DEM GLO-30 vegetation stress dashboard "
        "with SCS+C topographic illumination correction, 4-index spectral analysis "
        "(NDVI, Topo-EVI, NDMI, NDRE), and 3-year seasonal anomaly detection."
    ),
    version=__version__,
)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    sensor: Literal["sentinel-2-l2a", "landsat-c2-l2"] = Field(
        default="sentinel-2-l2a",
        description="Satellite sensor: 'sentinel-2-l2a' (10-20m, includes Red-Edge) or 'landsat-c2-l2' (30m, uncorrected LaSRC input for full primary SCS+C showcase).",
    )
    aoi_geojson: Optional[Dict[str, Any]] = Field(
        default=None,
        description="GeoJSON Polygon geometry in EPSG:4326. Provide either `aoi_geojson` or (`lat`, `lon`).",
    )
    lat: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    lon: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    radius_km: float = Field(default=2.0, ge=0.2, le=6.0)
    shape_type: Literal["box", "circle"] = Field(default="box")
    target_date: Optional[str] = Field(
        default=None,
        description="Optional ISO date YYYY-MM-DD to analyze imagery on or before that date.",
    )
    include_historical: bool = Field(
        default=True,
        description="Compute 3-year same-season anomaly baseline and recent 6-month trajectory.",
    )
    use_cache: bool = Field(default=True)


FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">'
    '<rect width="64" height="64" rx="14" fill="#0b1324"/>'
    '<circle cx="46" cy="17" r="6" fill="#38bdf8"/>'
    '<path d="M10 50L24 25L34 40L44 24L54 50H10Z" fill="#10b981" fill-opacity="0.22" '
    'stroke="#10b981" stroke-width="4" stroke-linejoin="round"/></svg>'
)


@app.api_route("/health", methods=["GET", "HEAD"], tags=["Health"])
@app.api_route("/healthz", methods=["GET", "HEAD"], tags=["Health"])
@app.api_route("/api/health", methods=["GET", "HEAD"], tags=["Health"])
@app.api_route("/api/healthz", methods=["GET", "HEAD"], tags=["Health"])
async def health_check() -> Dict[str, Any]:
    """Universal health endpoint supporting /health, /healthz, and /api/health (GET & HEAD)."""
    return {
        "status": "ok",
        "service": "TerraPulse",
        "version": __version__,
    }


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
async def favicon_ico() -> Response:
    ico_path = FRONTEND_DIR / "favicon.ico"
    headers = {"Cache-Control": "public, max-age=86400"}
    if ico_path.exists():
        return FileResponse(path=ico_path, media_type="image/x-icon", headers=headers)
    svg_path = FRONTEND_DIR / "favicon.svg"
    if svg_path.exists():
        return FileResponse(path=svg_path, media_type="image/svg+xml", headers=headers)
    return Response(content=FAVICON_SVG, media_type="image/svg+xml", headers=headers)


@app.get("/api/selfcheck")
async def deep_self_check() -> Dict[str, Any]:
    """Verify STAC catalog connectivity and GDAL/libcurl HTTPS SSL COG header access."""
    try:
        return await asyncio.to_thread(run_gdal_stac_selfcheck)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"GDAL/STAC self-check failed: {exc}") from exc


@app.get("/api/presets")
async def list_presets() -> Dict[str, Any]:
    return {"presets": PRESET_REGIONS}


@app.post("/api/analyze")
async def analyze_aoi(req: AnalyzeRequest) -> Dict[str, Any]:
    try:
        if req.aoi_geojson is not None:
            geom = req.aoi_geojson
            # Unwrap GeoJSON Feature if user pasted a Feature instead of Geometry
            if geom.get("type") == "Feature" and "geometry" in geom:
                geom = geom["geometry"]
            elif geom.get("type") == "FeatureCollection" and geom.get("features"):
                geom = geom["features"][0]["geometry"]
        elif req.lat is not None and req.lon is not None:
            geom = make_aoi_from_point(
                lat=req.lat,
                lon=req.lon,
                radius_km=req.radius_km,
                shape_type=req.shape_type,
            )
        else:
            raise ValueError("Provide either `aoi_geojson` or both `lat` and `lon`.")

        result = await asyncio.to_thread(
            run_terrapulse_analysis,
            aoi_geojson=geom,
            sensor=req.sensor,
            target_date=req.target_date,
            include_historical=req.include_historical,
            use_cache=req.use_cache,
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Satellite processing error: {exc}",
        ) from exc


@app.get("/api/export/{analysis_id}/geotiff")
async def download_geotiff(analysis_id: str) -> FileResponse:
    safe_id = "".join(c for c in analysis_id if c.isalnum())
    path = cache.export_dir_for(safe_id) / f"terrapulse_{safe_id}.tif"
    if not path.exists():
        raise HTTPException(status_code=404, detail="GeoTIFF export not found or expired. Re-run analysis.")
    return FileResponse(
        path=path,
        media_type="image/tiff",
        filename=f"terrapulse_{safe_id}.tif",
    )


@app.get("/api/export/{analysis_id}/csv")
async def download_csv(analysis_id: str) -> FileResponse:
    safe_id = "".join(c for c in analysis_id if c.isalnum())
    path = cache.export_dir_for(safe_id) / f"terrapulse_{safe_id}.csv"
    if not path.exists():
        raise HTTPException(status_code=404, detail="CSV report not found or expired. Re-run analysis.")
    return FileResponse(
        path=path,
        media_type="text/csv",
        filename=f"terrapulse_{safe_id}.csv",
    )


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
