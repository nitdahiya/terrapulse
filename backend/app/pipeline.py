"""
End-to-End TerraPulse Scientific Analysis Pipeline:
AOI Grid -> Parallel Sentinel-2/Landsat-8/9 + Copernicus DEM -> Cloud/Shadow Masking
-> Horn Slope/Aspect & Canopy-Stratified SCS+C Correction -> Multi-Index & 3-Yr Seasonal Anomaly
-> Terrain Stratification + EPSG:3857 Map Overlays + GeoTIFF/CSV Exports.
"""

from concurrent.futures import ThreadPoolExecutor
import math
import time
from typing import Any, Dict, Optional

import numpy as np
from pyproj import Transformer
from shapely.geometry import Point, box, mapping
from shapely.ops import transform as shapely_transform

from .cache import cache
from .indices import build_aoi_and_scl_masks, compute_spectral_indices
from .stac_client import (
    fetch_best_landsat_scene,
    fetch_best_sentinel2_scene,
    fetch_copernicus_dem,
    fetch_historical_context,
    prepare_aoi_grid,
    utm_crs_for_lonlat,
)
from .terrain_stats import (
    compute_terrain_stratification,
    render_map_overlays,
    write_export_artifacts,
)
from .topo_correction import (
    apply_scsc_correction,
    compute_illumination_cosine,
    compute_slope_aspect,
)


def _sanitize_json_floats(obj: Any) -> Any:
    """Recursively replace any NaN/Inf floats with None so JSON serialization never fails."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (np.floating,)):
        val = float(obj)
        return val if math.isfinite(val) else None
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, dict):
        return {k: _sanitize_json_floats(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_floats(v) for v in obj]
    return obj


def make_aoi_from_point(
    lat: float, lon: float, radius_km: float = 2.0, shape_type: str = "box"
) -> Dict[str, Any]:
    """Create a metric-accurate GeoJSON Polygon around (lat, lon) in WGS84."""
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("Invalid coordinates: latitude must be [-90, 90] and longitude [-180, 180].")
    if not (0.2 <= radius_km <= 6.0):
        raise ValueError("Radius must be between 0.2 km and 6.0 km.")

    utm_crs = utm_crs_for_lonlat(lon, lat)
    to_utm = Transformer.from_crs("EPSG:4326", utm_crs, always_xy=True).transform
    to_wgs = Transformer.from_crs(utm_crs, "EPSG:4326", always_xy=True).transform

    cx, cy = to_utm(lon, lat)
    r_m = radius_km * 1000.0
    if shape_type == "circle":
        geom_utm = Point(cx, cy).buffer(r_m, quad_segs=16)
    else:
        geom_utm = box(cx - r_m, cy - r_m, cx + r_m, cy + r_m)

    geom_wgs = shapely_transform(to_wgs, geom_utm)
    return mapping(geom_wgs)


def run_terrapulse_analysis(
    aoi_geojson: Dict[str, Any],
    sensor: str = "sentinel-2-l2a",
    target_date: Optional[str] = None,
    include_historical: bool = True,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """
    Execute the full terrain-aware vegetation stress workflow for either Sentinel-2 L2A
    or USGS Landsat 8/9 Collection 2 L2 and return a JSON-compliant payload.
    """
    t0 = time.perf_counter()
    if sensor not in ("sentinel-2-l2a", "landsat-c2-l2"):
        raise ValueError("Unsupported sensor. Choose 'sentinel-2-l2a' or 'landsat-c2-l2'.")

    req_signature = {
        "v": "1.8",
        "sensor": sensor,
        "aoi": aoi_geojson,
        "target_date": target_date or "latest",
        "include_historical": include_historical,
    }
    analysis_id = cache.make_key(req_signature)

    if use_cache:
        cached = cache.get_json(analysis_id, max_age_seconds=43200)
        if cached is not None:
            export_dir = cache.export_dir_for(analysis_id)
            if (export_dir / f"terrapulse_{analysis_id}.tif").exists():
                cached["cache_hit"] = True
                cached["elapsed_sec"] = round(time.perf_counter() - t0, 2)
                return cached

    # 1. Build metric UTM grid (30m for Landsat, 10m–20m for Sentinel-2)
    grid = prepare_aoi_grid(aoi_geojson, max_area_km2=120.0, sensor=sensor)

    # 2. Fetch optical scene & Copernicus GLO-30 DEM concurrently
    scene_fetcher = fetch_best_landsat_scene if sensor == "landsat-c2-l2" else fetch_best_sentinel2_scene
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_opt = pool.submit(scene_fetcher, grid, target_date)
        fut_dem = pool.submit(fetch_copernicus_dem, grid)
        scene = fut_opt.result()
        dem_m = fut_dem.result()

    # 3. Build AOI & cloud/shadow land masks early to validate clear land visibility
    masks = build_aoi_and_scl_masks(
        scl=scene["scl"],
        geom_utm=grid["geom_utm"],
        transform=grid["transform"],
        shape_hw=(grid["height"], grid["width"]),
        tile_cloud_cover=scene["tile_cloud_cover"],
        sensor=sensor,
    )
    if int(np.count_nonzero(masks["valid_land"])) < 10:
        raise ValueError(
            "Selected area has almost no cloud-free land pixels (covered by dense cloud, snow, or open water). "
            "Try selecting another date or moving the AOI over land."
        )

    # 4. Run 3-year historical baseline fetch & DEM slope/aspect/SCS+C normalization concurrently!
    def _compute_topo():
        s_rad, a_rad = compute_slope_aspect(dem_m, pixel_size_m=grid["res_m"])
        ci = compute_illumination_cosine(
            slope_rad=s_rad,
            aspect_rad=a_rad,
            sun_elevation_deg=scene["sun_elevation"],
            sun_azimuth_deg=scene["sun_azimuth"],
        )
        c_bands, diag = apply_scsc_correction(
            bands=scene["bands"],
            slope_rad=s_rad,
            cos_i=ci,
            sun_elevation_deg=scene["sun_elevation"],
            valid_land_mask=masks["valid_land"],
        )
        return s_rad, a_rad, ci, c_bands, diag

    if include_historical:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_hist = pool.submit(fetch_historical_context, grid, scene["date"], 3, sensor)
            fut_topo = pool.submit(_compute_topo)
            hist = fut_hist.result()
            slope_rad, aspect_rad, cos_i, corr_bands, scsc_diag = fut_topo.result()
    else:
        hist = {
            "seasonal_scenes": [],
            "baseline_ndvi_grid": None,
            "baseline_ndmi_grid": None,
            "seasonal_ndvi_mean": None,
            "seasonal_evi_mean": None,
            "seasonal_ndmi_mean": None,
            "time_series": [],
        }
        slope_rad, aspect_rad, cos_i, corr_bands, scsc_diag = _compute_topo()

    # 5. Compute Spectral Indices, 3-Yr Seasonal Departure, and Anomaly-Anchored Stress Score
    idx = compute_spectral_indices(
        raw_bands=scene["bands"],
        corr_bands=corr_bands,
        valid_land=masks["valid_land"],
        baseline_ndvi=hist["baseline_ndvi_grid"],
        baseline_ndmi=hist["baseline_ndmi_grid"],
    )

    # 6. Terrain Stratification & Quantitative Topographic Validation
    stats = compute_terrain_stratification(
        dem_m=dem_m,
        slope_rad=slope_rad,
        aspect_rad=aspect_rad,
        cos_i=cos_i,
        idx=idx,
        valid_land=masks["valid_land"],
        pixel_size_m=grid["res_m"],
        sensor=sensor,
    )

    ts_list = list(hist["time_series"])
    if not any(pt["date"] == scene["date"] for pt in ts_list):
        if stats["overall"]["ndvi_mean"] is not None:
            ts_list.append(
                {
                    "date": scene["date"],
                    "scene_id": scene["scene_id"],
                    "ndvi_mean": stats["overall"]["ndvi_mean"],
                    "evi_mean": stats["overall"]["evi_corr_mean"],
                    "ndmi_mean": stats["overall"]["ndmi_mean"],
                }
            )
            ts_list.sort(key=lambda x: x["date"])
    hist["time_series"] = ts_list

    # 7. Render Web Mercator RGBA Overlays & Write GeoTIFF/CSV Exports
    leaflet_bounds, overlays = render_map_overlays(
        grid=grid,
        raw_bands=scene["bands"],
        corr_bands=corr_bands,
        idx=idx,
        slope_rad=slope_rad,
        cos_i=cos_i,
        inside_aoi=masks["inside_aoi"],
    )

    export_dir = cache.export_dir_for(analysis_id)
    write_export_artifacts(
        export_dir=export_dir,
        analysis_id=analysis_id,
        grid=grid,
        dem_m=dem_m,
        slope_rad=slope_rad,
        aspect_rad=aspect_rad,
        cos_i=cos_i,
        idx=idx,
        stats=stats,
        scene_meta=scene,
        scsc_diag=scsc_diag,
        hist_data=hist,
    )

    elapsed = round(time.perf_counter() - t0, 2)

    payload = _sanitize_json_floats(
        {
            "analysis_id": analysis_id,
            "sensor": sensor,
            "cache_hit": False,
            "elapsed_sec": elapsed,
            "aoi": {
                "geojson": aoi_geojson,
                "centroid_lonlat": grid["centroid_lonlat"],
                "area_km2": grid["area_km2"],
                "crs": str(grid["crs"]),
                "resolution_m": grid["res_m"],
                "grid_shape": [grid["height"], grid["width"]],
                "leaflet_bounds": leaflet_bounds,
            },
            "scene": {
                "sensor": sensor,
                "scene_id": scene["scene_id"],
                "scene_ids": scene["scene_ids"],
                "date": scene["date"],
                "datetime": scene["datetime"],
                "platform": scene["platform"],
                "tile_cloud_cover": scene["tile_cloud_cover"],
                "aoi_clear_pct": scene["aoi_clear_pct"],
                "sun_elevation": scene["sun_elevation"],
                "sun_azimuth": scene["sun_azimuth"],
                "available_dates": scene["available_dates"],
            },
            "stats": stats,
            "scsc_diagnostics": scsc_diag,
            "historical": {
                "seasonal_scenes": hist["seasonal_scenes"],
                "seasonal_ndvi_mean": hist["seasonal_ndvi_mean"],
                "seasonal_evi_mean": hist["seasonal_evi_mean"],
                "seasonal_ndmi_mean": hist["seasonal_ndmi_mean"],
                "time_series": hist["time_series"],
            },
            "overlays": overlays,
            "exports": {
                "geotiff_url": f"api/export/{analysis_id}/geotiff",
                "csv_url": f"api/export/{analysis_id}/csv",
            },
        }
    )

    cache.set_json(analysis_id, payload)
    return payload
