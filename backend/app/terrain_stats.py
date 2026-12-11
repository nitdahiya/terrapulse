"""
Terrain Stratification Statistics, Web Mercator RGBA Map Overlays, and GeoTIFF / CSV Exporters.
"""

import base64
import csv
import io
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image
from pyproj import CRS, Transformer
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine, from_bounds as transform_from_bounds
from rasterio.warp import reproject

ASPECT_SECTORS = [
    ("N", 337.5, 22.5),
    ("NE", 22.5, 67.5),
    ("E", 67.5, 112.5),
    ("SE", 112.5, 157.5),
    ("S", 157.5, 202.5),
    ("SW", 202.5, 247.5),
    ("W", 247.5, 292.5),
    ("NW", 292.5, 337.5),
]

SLOPE_BINS = [
    ("Flat (0°–3°)", 0.0, 3.0),
    ("Gentle (3°–10°)", 3.0, 10.0),
    ("Moderate (10°–20°)", 10.0, 20.0),
    ("Steep (20°–35°)", 20.0, 35.0),
    ("Very Steep (>35°)", 35.0, 90.0),
]


def _safe_mean(arr: np.ndarray, mask: np.ndarray) -> float | None:
    v = arr[mask & np.isfinite(arr)]
    return round(float(np.mean(v)), 4) if v.size >= 5 else None


def _safe_std(arr: np.ndarray, mask: np.ndarray) -> float | None:
    v = arr[mask & np.isfinite(arr)]
    return round(float(np.std(v)), 4) if v.size >= 5 else None


def compute_terrain_stratification(
    dem_m: np.ndarray,
    slope_rad: np.ndarray,
    aspect_rad: np.ndarray,
    cos_i: np.ndarray,
    idx: Dict[str, np.ndarray],
    valid_land: np.ndarray,
    pixel_size_m: float,
    sensor: str = "sentinel-2-l2a",
) -> Dict[str, Any]:
    """
    Compute publication-ready terrain stratification metrics:
      1. Overall index & stress summary + Stress Class distribution (% of vegetated area)
      2. Topographic Correction validation metrics (r(EVI_raw, cos_i) vs r(EVI_corr, cos_i), N vs S slope bias)
      3. 8-sector Aspect breakdown (N, NE, E, SE, S, SW, W, NW)
      4. 5-class Slope steepness breakdown
      5. 5-band Elevation zone breakdown
    """
    slope_deg = np.rad2deg(slope_rad)
    aspect_deg = np.mod(np.rad2deg(aspect_rad), 360.0)
    veg_mask = idx["veg_mask"]
    px_area_ha = (pixel_size_m * pixel_size_m) / 10000.0

    dem_valid = dem_m[valid_land & np.isfinite(dem_m)]
    slope_valid = slope_deg[valid_land & np.isfinite(slope_deg)]
    evi_diff_valid = idx["evi_diff"][valid_land & np.isfinite(idx["evi_diff"])]

    # 1. Overall summary
    overall = {
        "ndvi_mean": _safe_mean(idx["ndvi"], valid_land),
        "ndvi_std": _safe_std(idx["ndvi"], valid_land),
        "evi_raw_mean": _safe_mean(idx["evi_raw"], valid_land),
        "evi_corr_mean": _safe_mean(idx["evi_corr"], valid_land),
        "ndmi_mean": _safe_mean(idx["ndmi"], valid_land),
        "ndre_mean": _safe_mean(idx["ndre"], valid_land),
        "stress_mean": _safe_mean(idx["stress"], veg_mask),
        "anomaly_mean": _safe_mean(idx["anomaly"], valid_land),
        "elev_min_m": round(float(np.min(dem_valid)), 1) if dem_valid.size > 0 else 0.0,
        "elev_max_m": round(float(np.max(dem_valid)), 1) if dem_valid.size > 0 else 0.0,
        "elev_mean_m": round(float(np.mean(dem_valid)), 1) if dem_valid.size > 0 else 0.0,
        "slope_mean_deg": round(float(np.mean(slope_valid)), 2) if slope_valid.size > 0 else 0.0,
        "slope_max_deg": round(float(np.max(slope_valid)), 2) if slope_valid.size > 0 else 0.0,
        "vegetated_area_ha": round(float(np.count_nonzero(veg_mask)) * px_area_ha, 2),
        "clear_land_area_ha": round(float(np.count_nonzero(valid_land)) * px_area_ha, 2),
    }

    # Stress distribution classes across vegetated pixels
    stress_vals = idx["stress"][veg_mask & np.isfinite(idx["stress"])]
    n_veg = max(stress_vals.size, 1)
    stress_classes = [
        {"label": "Healthy (0–20)", "pct": round(float(np.sum(stress_vals < 20.0)) * 100.0 / n_veg, 1), "color": "#16a34a"},
        {"label": "Mild Watch (20–40)", "pct": round(float(np.sum((stress_vals >= 20.0) & (stress_vals < 40.0))) * 100.0 / n_veg, 1), "color": "#84cc16"},
        {"label": "Moderate Stress (40–60)", "pct": round(float(np.sum((stress_vals >= 40.0) & (stress_vals < 60.0))) * 100.0 / n_veg, 1), "color": "#eab308"},
        {"label": "High Stress (60–80)", "pct": round(float(np.sum((stress_vals >= 60.0) & (stress_vals < 80.0))) * 100.0 / n_veg, 1), "color": "#f97316"},
        {"label": "Severe Stress (80–100)", "pct": round(float(np.sum(stress_vals >= 80.0)) * 100.0 / n_veg, 1), "color": "#dc2626"},
    ]

    # 2. Topographic Correction Quantitative Validation (only meaningful when mean terrain slope >= 3 deg)
    is_flat_regime = overall["slope_mean_deg"] < 3.0
    sloped_veg = veg_mask & (slope_deg >= 5.0) & np.isfinite(cos_i) & np.isfinite(idx["evi_raw"]) & np.isfinite(idx["evi_corr"])
    if (not is_flat_regime) and np.count_nonzero(sloped_veg) >= 80:
        ndvi_v = idx["ndvi_raw"]
        strata = [(0.20, 0.38), (0.38, 0.55), (0.55, 0.72), (0.72, 1.01)]
        w_sum = 0
        r_raw_acc = 0.0
        r_corr_acc = 0.0
        for lo, hi in strata:
            sm = sloped_veg & (ndvi_v >= lo) & (ndvi_v < hi)
            cnt = int(np.count_nonzero(sm))
            if cnt >= 40 and float(np.std(cos_i[sm])) > 0.02:
                r0 = abs(float(np.corrcoef(cos_i[sm], idx["evi_raw"][sm])[0, 1]))
                r1 = abs(float(np.corrcoef(cos_i[sm], idx["evi_corr"][sm])[0, 1]))
                if np.isfinite(r0) and np.isfinite(r1):
                    r_raw_acc += r0 * cnt
                    r_corr_acc += r1 * cnt
                    w_sum += cnt
        if w_sum > 0:
            r_evi_raw = round(r_raw_acc / w_sum, 4)
            r_evi_corr = round(r_corr_acc / w_sum, 4)
        else:
            r_evi_raw = round(abs(float(np.corrcoef(cos_i[sloped_veg], idx["evi_raw"][sloped_veg])[0, 1])), 4)
            r_evi_corr = round(abs(float(np.corrcoef(cos_i[sloped_veg], idx["evi_corr"][sloped_veg])[0, 1])), 4)

        bias_reduction_pct = (
            round(max(0.0, (1.0 - (r_evi_corr / max(r_evi_raw, 1e-4))) * 100.0), 1)
            if r_evi_raw >= 0.02
            else 0.0
        )
    else:
        r_evi_raw = None
        r_evi_corr = None
        bias_reduction_pct = 0.0

    # 3. Aspect breakdown (only meaningful on slopes >= 2.0 deg; flat pixels excluded from directional compass bias)
    sloped_for_aspect = valid_land & (slope_deg >= 2.0)
    aspect_stats: List[Dict[str, Any]] = []
    for label, deg_min, deg_max in ASPECT_SECTORS:
        if deg_min > deg_max:  # North wraps 337.5 -> 22.5
            sec_mask = sloped_for_aspect & ((aspect_deg >= deg_min) | (aspect_deg < deg_max))
        else:
            sec_mask = sloped_for_aspect & (aspect_deg >= deg_min) & (aspect_deg < deg_max)
        sec_veg = sec_mask & veg_mask
        aspect_stats.append(
            {
                "sector": label,
                "area_ha": round(float(np.count_nonzero(sec_mask)) * px_area_ha, 2),
                "evi_raw": _safe_mean(idx["evi_raw"], sec_veg),
                "evi_corr": _safe_mean(idx["evi_corr"], sec_veg),
                "ndvi": _safe_mean(idx["ndvi"], sec_veg),
                "ndmi": _safe_mean(idx["ndmi"], sec_veg),
                "ndre": _safe_mean(idx["ndre"], sec_veg),
                "stress": _safe_mean(idx["stress"], sec_veg),
                "cos_i": _safe_mean(cos_i, sec_mask),
            }
        )

    # Compute North vs South EVI disparity before and after SCS+C correction (only on sloped regimes)
    n_stat = next((a for a in aspect_stats if a["sector"] == "N"), {})
    s_stat = next((a for a in aspect_stats if a["sector"] == "S"), {})
    ns_gap_raw = (
        round(float(s_stat["evi_raw"] - n_stat["evi_raw"]), 4)
        if ((not is_flat_regime) and n_stat.get("evi_raw") is not None and s_stat.get("evi_raw") is not None)
        else None
    )
    ns_gap_corr = (
        round(float(s_stat["evi_corr"] - n_stat["evi_corr"]), 4)
        if ((not is_flat_regime) and n_stat.get("evi_corr") is not None and s_stat.get("evi_corr") is not None)
        else None
    )

    if is_flat_regime:
        correction_mode = "Flat Identity (Bypassed)"
        topo_note = "Flat alluvial terrain (< 3° mean slope): SCS+C operates as an exact identity transform (0.0000 ΔEVI)."
    elif sensor == "landsat-c2-l2":
        correction_mode = "Primary SCS+C (Landsat LaSRC)"
        topo_note = "Full primary SCS+C topographic illumination correction applied to uncorrected USGS Landsat 8/9 C2 L2 reflectance."
    else:
        correction_mode = "30m DEM Refinement (S2 Sen2Cor)"
        topo_note = "30m Copernicus DEM canopy-stratified refinement of Sentinel-2 L2A (which includes coarse 90m Sen2Cor correction)."

    topo_validation = {
        "terrain_regime": "Steep Mountainous" if overall["slope_mean_deg"] >= 12.0 else ("Hilly / Rolling" if overall["slope_mean_deg"] >= 3.0 else "Flat Alluvial Plain"),
        "correction_mode": correction_mode,
        "topo_note": topo_note,
        "stress_mode": idx.get("stress_mode", "instantaneous"),
        "r_evi_cosi_before": r_evi_raw,
        "r_evi_cosi_after": r_evi_corr,
        "illumination_bias_reduction_pct": bias_reduction_pct,
        "south_minus_north_evi_raw": ns_gap_raw,
        "south_minus_north_evi_corr": ns_gap_corr,
        "rms_evi_adjustment": round(float(np.sqrt(np.mean(evi_diff_valid ** 2))), 4) if evi_diff_valid.size > 0 else 0.0,
    }

    # 4. Slope steepness breakdown
    slope_stats: List[Dict[str, Any]] = []
    for label, s_min, s_max in SLOPE_BINS:
        smask = valid_land & (slope_deg >= s_min) & (slope_deg < s_max)
        sveg = smask & veg_mask
        slope_stats.append(
            {
                "class": label,
                "area_ha": round(float(np.count_nonzero(smask)) * px_area_ha, 2),
                "evi_raw": _safe_mean(idx["evi_raw"], sveg),
                "evi_corr": _safe_mean(idx["evi_corr"], sveg),
                "ndmi": _safe_mean(idx["ndmi"], sveg),
                "stress": _safe_mean(idx["stress"], sveg),
            }
        )

    # 5. Elevation 5-band breakdown
    elev_stats: List[Dict[str, Any]] = []
    if np.any(valid_land):
        emin = float(np.nanmin(dem_m[valid_land]))
        emax = float(np.nanmax(dem_m[valid_land]))
        edges = np.linspace(emin, max(emax, emin + 5.0), 6)
        for i in range(5):
            lo, hi = float(edges[i]), float(edges[i + 1])
            emask = valid_land & (dem_m >= lo) & (dem_m <= hi if i == 4 else dem_m < hi)
            eveg = emask & veg_mask
            elev_stats.append(
                {
                    "band": f"{lo:.0f}–{hi:.0f} m",
                    "area_ha": round(float(np.count_nonzero(emask)) * px_area_ha, 2),
                    "evi_corr": _safe_mean(idx["evi_corr"], eveg),
                    "ndmi": _safe_mean(idx["ndmi"], eveg),
                    "ndre": _safe_mean(idx["ndre"], eveg),
                    "stress": _safe_mean(idx["stress"], eveg),
                }
            )

    return {
        "overall": overall,
        "stress_classes": stress_classes,
        "topo_validation": topo_validation,
        "by_aspect": aspect_stats,
        "by_slope": slope_stats,
        "by_elevation": elev_stats,
    }


# ---------------------------------------------------------------------------
# Color ramps & Web Mercator (EPSG:3857) PNG Data-URI Renderer for Leaflet
# ---------------------------------------------------------------------------

COLOR_STOPS: Dict[str, List[Tuple[float, Tuple[int, int, int]]]] = {
    # Vegetation Vigor (NDVI / EVI / NDRE): brown -> tan -> yellow-green -> lush forest green
    "veg": [
        (0.00, (140, 81, 10)),
        (0.20, (216, 179, 101)),
        (0.40, (246, 232, 195)),
        (0.55, (166, 217, 106)),
        (0.75, (26, 152, 80)),
        (1.00, (0, 68, 27)),
    ],
    # Canopy Moisture (NDMI): parched terracotta -> sand -> pale cyan -> deep teal-blue
    "moisture": [
        (0.00, (158, 1, 66)),
        (0.25, (244, 109, 67)),
        (0.45, (254, 224, 139)),
        (0.60, (224, 243, 248)),
        (0.80, (69, 117, 180)),
        (1.00, (8, 48, 107)),
    ],
    # Composite Stress (0 Healthy -> 100 Severe): emerald -> lime -> amber -> orange -> crimson
    "stress": [
        (0.00, (22, 163, 74)),
        (0.25, (132, 204, 22)),
        (0.50, (234, 179, 8)),
        (0.75, (249, 115, 22)),
        (1.00, (185, 28, 28)),
    ],
    # Diverging EVI Correction Delta (-0.12 -> 0 -> +0.12) & Seasonal Anomaly (-0.20 -> 0 -> +0.20)
    "diverging": [
        (0.00, (178, 24, 43)),
        (0.25, (239, 138, 98)),
        (0.50, (247, 247, 247)),
        (0.75, (103, 169, 207)),
        (1.00, (33, 102, 172)),
    ],
    # Slope steepness (0 -> 45 deg): cool slate -> teal -> gold -> magenta-red
    "slope": [
        (0.00, (30, 41, 59)),
        (0.25, (14, 165, 233)),
        (0.55, (250, 204, 21)),
        (0.80, (249, 115, 22)),
        (1.00, (220, 38, 38)),
    ],
}


def _apply_colormap(
    arr: np.ndarray, vmin: float, vmax: float, ramp_name: str, alpha_val: int = 215
) -> np.ndarray:
    """Vectorized piecewise-linear RGBA colormap mapping."""
    h, w = arr.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    valid = np.isfinite(arr)
    if not np.any(valid):
        return rgba

    norm = np.clip((arr[valid] - vmin) / max(vmax - vmin, 1e-6), 0.0, 1.0)
    stops = COLOR_STOPS[ramp_name]
    xs = np.array([s[0] for s in stops], dtype=np.float32)
    for c_idx in range(3):
        ys = np.array([s[1][c_idx] for s in stops], dtype=np.float32)
        rgba[valid, c_idx] = np.interp(norm, xs, ys).astype(np.uint8)
    rgba[valid, 3] = alpha_val
    return rgba


def _warp_to_mercator(
    arr: np.ndarray,
    src_crs: CRS,
    src_transform: Affine,
    dst_transform: Affine,
    dst_w: int,
    dst_h: int,
    resampling: Resampling = Resampling.bilinear,
) -> np.ndarray:
    dst = np.full((dst_h, dst_w), np.nan, dtype=np.float32)
    reproject(
        source=arr.astype(np.float32),
        destination=dst,
        src_transform=src_transform,
        src_crs=src_crs,
        src_nodata=np.nan,
        dst_transform=dst_transform,
        dst_crs=CRS.from_epsg(3857),
        dst_nodata=np.nan,
        resampling=resampling,
    )
    return dst


def _rgba_to_data_uri(rgba: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def render_map_overlays(
    grid: Dict[str, Any],
    raw_bands: Dict[str, np.ndarray],
    corr_bands: Dict[str, np.ndarray],
    idx: Dict[str, np.ndarray],
    slope_rad: np.ndarray,
    cos_i: np.ndarray,
    inside_aoi: np.ndarray,
) -> Tuple[List[List[float]], Dict[str, str]]:
    """
    Reproject analysis layers into Web Mercator (EPSG:3857) so Leaflet `L.imageOverlay`
    aligns pixel-for-pixel with basemap tiles and drawn polygons.
    Returns (leaflet_bounds [[south, west], [north, east]], dict_of_png_data_uris).
    """
    minx, miny, maxx, maxy = grid["bbox_utm"]
    to_3857 = Transformer.from_crs(grid["crs"], "EPSG:3857", always_xy=True)
    to_4326 = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)

    xs_3857, ys_3857 = to_3857.transform([minx, maxx, minx, maxx], [miny, miny, maxy, maxy])
    m_minx, m_maxx = min(xs_3857), max(xs_3857)
    m_miny, m_maxy = min(ys_3857), max(ys_3857)

    # Cap overlay dimensions at max 650 px on longest side for snappy browser rendering
    aspect_ratio = (m_maxx - m_minx) / max(m_maxy - m_miny, 1.0)
    max_side = min(max(grid["width"], grid["height"]), 650)
    if aspect_ratio >= 1.0:
        dst_w = max_side
        dst_h = max(int(round(max_side / aspect_ratio)), 8)
    else:
        dst_h = max_side
        dst_w = max(int(round(max_side * aspect_ratio)), 8)

    dst_transform = transform_from_bounds(m_minx, m_miny, m_maxx, m_maxy, dst_w, dst_h)
    west, south = to_4326.transform(m_minx, m_miny)
    east, north = to_4326.transform(m_maxx, m_maxy)
    leaflet_bounds = [[round(south, 6), round(west, 6)], [round(north, 6), round(east, 6)]]

    def _mask_outside(a: np.ndarray) -> np.ndarray:
        out = a.astype(np.float32, copy=True)
        out[~inside_aoi] = np.nan
        return out

    def _render_rgb(b_dict: Dict[str, np.ndarray]) -> str:
        r = _warp_to_mercator(_mask_outside(b_dict["red"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h)
        g = _warp_to_mercator(_mask_outside(b_dict["green"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h)
        b = _warp_to_mercator(_mask_outside(b_dict["blue"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h)
        valid = np.isfinite(r) & np.isfinite(g) & np.isfinite(b)
        rgba = np.zeros((dst_h, dst_w, 4), dtype=np.uint8)
        if np.any(valid):
            # True-color stretch [0.01 .. 0.24] with mild 0.82 gamma for crisp canopy detail
            for ch_i, ch_arr in enumerate((r, g, b)):
                norm = np.clip((ch_arr[valid] - 0.01) / 0.23, 0.0, 1.0) ** 0.82
                rgba[valid, ch_i] = (norm * 255.0).astype(np.uint8)
            rgba[valid, 3] = 245
        return _rgba_to_data_uri(rgba)

    overlays: Dict[str, str] = {
        "rgb_raw": _render_rgb(raw_bands),
        "rgb_corr": _render_rgb(corr_bands),
        "evi_raw": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["evi_raw"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.05, 0.65, "veg",
            )
        ),
        "evi_corr": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["evi_corr"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.05, 0.65, "veg",
            )
        ),
        "evi_diff": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["evi_diff"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                -0.10, 0.10, "diverging",
            )
        ),
        "ndvi": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["ndvi"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.05, 0.85, "veg",
            )
        ),
        "ndmi": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["ndmi"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                -0.15, 0.45, "moisture",
            )
        ),
        "stress": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["stress"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.0, 100.0, "stress", alpha_val=225,
            )
        ),
        "slope": _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(np.rad2deg(slope_rad)), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.0, 42.0, "slope", alpha_val=205,
            )
        ),
    }

    if np.any(np.isfinite(idx["ndre"])):
        overlays["ndre"] = _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["ndre"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                0.05, 0.55, "veg",
            )
        )

    # Hillshade grayscale overlay from cos_i
    hs = _warp_to_mercator(_mask_outside(cos_i), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h)
    hs_rgba = np.zeros((dst_h, dst_w, 4), dtype=np.uint8)
    hs_valid = np.isfinite(hs)
    if np.any(hs_valid):
        lum = (np.clip((hs[hs_valid] + 0.15) / 1.15, 0.0, 1.0) * 255.0).astype(np.uint8)
        hs_rgba[hs_valid, 0] = lum
        hs_rgba[hs_valid, 1] = lum
        hs_rgba[hs_valid, 2] = lum
        hs_rgba[hs_valid, 3] = 215
    overlays["hillshade"] = _rgba_to_data_uri(hs_rgba)

    if np.any(np.isfinite(idx["anomaly"])):
        overlays["anomaly"] = _rgba_to_data_uri(
            _apply_colormap(
                _warp_to_mercator(_mask_outside(idx["anomaly"]), grid["crs"], grid["transform"], dst_transform, dst_w, dst_h),
                -0.20, 0.20, "diverging",
            )
        )

    return leaflet_bounds, overlays


def write_export_artifacts(
    export_dir: Path,
    analysis_id: str,
    grid: Dict[str, Any],
    dem_m: np.ndarray,
    slope_rad: np.ndarray,
    aspect_rad: np.ndarray,
    cos_i: np.ndarray,
    idx: Dict[str, np.ndarray],
    stats: Dict[str, Any],
    scene_meta: Dict[str, Any],
    scsc_diag: Dict[str, Any],
    hist_data: Dict[str, Any],
) -> Tuple[Path, Path]:
    """
    Save:
      1. Multi-band Float32 GeoTIFF (`terrapulse_<id>.tif`) with named bands for QGIS / ArcGIS Pro.
      2. Structured analytical CSV (`terrapulse_<id>.csv`) with terrain & historical tables.
    """
    tif_path = export_dir / f"terrapulse_{analysis_id}.tif"
    csv_path = export_dir / f"terrapulse_{analysis_id}.csv"

    layers = [
        ("NDVI_TopoCorrected", idx["ndvi"]),
        ("EVI_Raw", idx["evi_raw"]),
        ("EVI_TopoCorrected", idx["evi_corr"]),
        ("NDMI_Moisture", idx["ndmi"]),
        ("NDRE_RedEdge", idx["ndre"]),
        ("Composite_Stress_0_100", idx["stress"]),
        ("Seasonal_Anomaly", idx["anomaly"]),
        ("Elevation_m", dem_m),
        ("Slope_deg", np.rad2deg(slope_rad)),
        ("Aspect_deg", np.mod(np.rad2deg(aspect_rad), 360.0)),
        ("Solar_Illumination_CosI", cos_i),
    ]

    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=grid["height"],
        width=grid["width"],
        count=len(layers),
        dtype="float32",
        crs=grid["crs"],
        transform=grid["transform"],
        nodata=np.nan,
        compress="deflate",
        predictor=3,
    ) as dst:
        for b_idx, (desc, arr) in enumerate(layers, start=1):
            dst.write(arr.astype(np.float32), b_idx)
            dst.set_band_description(b_idx, desc)

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["TerraPulse Vegetation Stress & Topographic Correction Report"])
        w.writerow(["Analysis ID", analysis_id])
        w.writerow(["Scene ID", scene_meta["scene_id"]])
        w.writerow(["Acquisition Date", scene_meta["date"]])
        w.writerow(["Sun Elevation (deg)", scene_meta["sun_elevation"]])
        w.writerow(["Sun Azimuth (deg)", scene_meta["sun_azimuth"]])
        w.writerow(["AOI Clear Surface (%)", scene_meta["aoi_clear_pct"]])
        w.writerow(["Grid Resolution (m)", grid["res_m"]])
        w.writerow(["AOI Area (km2)", grid["area_km2"]])
        w.writerow([])

        w.writerow(["--- OVERALL METRICS ---"])
        for k, v in stats["overall"].items():
            w.writerow([k, v])
        w.writerow([])

        w.writerow(["--- TOPOGRAPHIC CORRECTION VALIDATION (SCS+C) ---"])
        for k, v in stats["topo_validation"].items():
            w.writerow([k, v])
        w.writerow([])

        w.writerow(["--- SCS+C BAND REGRESSION DIAGNOSTICS ---"])
        w.writerow(["Band", "Applied", "C_Factor", "Reg_Slope", "Reg_Intercept", "r_Before", "r_After"])
        for bname, diag in scsc_diag.items():
            w.writerow([bname, diag["applied"], diag["c_factor"], diag["reg_slope"], diag["reg_intercept"], diag["r_before"], diag["r_after"]])
        w.writerow([])

        w.writerow(["--- ASPECT STRATIFICATION (SLOPES >= 2 DEG) ---"])
        w.writerow(["Sector", "Area_ha", "EVI_Raw", "EVI_TopoCorrected", "NDVI", "NDMI", "NDRE", "Stress_0_100", "Mean_CosI"])
        for row in stats["by_aspect"]:
            w.writerow([row["sector"], row["area_ha"], row["evi_raw"], row["evi_corr"], row["ndvi"], row["ndmi"], row["ndre"], row["stress"], row["cos_i"]])
        w.writerow([])

        w.writerow(["--- SLOPE STEEPNESS STRATIFICATION ---"])
        w.writerow(["Slope_Class", "Area_ha", "EVI_Raw", "EVI_TopoCorrected", "NDMI", "Stress_0_100"])
        for row in stats["by_slope"]:
            w.writerow([row["class"], row["area_ha"], row["evi_raw"], row["evi_corr"], row["ndmi"], row["stress"]])
        w.writerow([])

        w.writerow(["--- ELEVATION BAND STRATIFICATION ---"])
        w.writerow(["Elevation_Band", "Area_ha", "EVI_TopoCorrected", "NDMI", "NDRE", "Stress_0_100"])
        for row in stats["by_elevation"]:
            w.writerow([row["band"], row["area_ha"], row["evi_corr"], row["ndmi"], row["ndre"], row["stress"]])
        w.writerow([])

        if hist_data.get("time_series"):
            w.writerow(["--- RECENT TIME SERIES ---"])
            w.writerow(["Date", "Scene_ID", "NDVI_Mean", "EVI_Mean", "NDMI_Mean"])
            for ts in hist_data["time_series"]:
                w.writerow([ts["date"], ts["scene_id"], ts["ndvi_mean"], ts["evi_mean"], ts["ndmi_mean"]])

    return tif_path, csv_path
