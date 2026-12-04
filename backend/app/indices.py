"""
Multi-Sensor Cloud/Shadow Masking (Sentinel-2 SCL & Landsat 8/9 QA_PIXEL),
Vegetation & Moisture Spectral Indices (NDVI, Topo-Corrected EVI, NDMI, NDRE),
3-Year Seasonal Anomaly, and Anomaly-Anchored Composite Vegetation Stress Score.
"""

from typing import Dict, Optional
import numpy as np
from rasterio.features import geometry_mask


def build_aoi_and_scl_masks(
    scl: np.ndarray,
    geom_utm,
    transform,
    shape_hw,
    tile_cloud_cover: float = 0.0,
    sensor: str = "sentinel-2-l2a",
) -> Dict[str, np.ndarray]:
    """
    Construct boolean masks for:
      - `inside_aoi`: True inside the user's polygon/buffer geometry
      - `valid_land`: Clear land pixels inside AOI (preserving mountain topographic shadows!)
      - `water`, `snow`, `cloud`: Diagnostic surface masks
    Supports both Sentinel-2 L2A `SCL` (uint8) and Landsat 8/9 C2 L2 `qa_pixel` (uint16).
    """
    outside_aoi = geometry_mask(
        [geom_utm], out_shape=shape_hw, transform=transform, invert=False
    )
    inside_aoi = ~outside_aoi

    if sensor == "landsat-c2-l2":
        qa = scl.astype(np.uint16)
        fill_m = (qa & (1 << 0)) != 0
        dilated_cloud = (qa & (1 << 1)) != 0
        cirrus = (qa & (1 << 2)) != 0
        cloud = (qa & (1 << 3)) != 0
        cloud_shadow = (qa & (1 << 4)) != 0
        snow = (qa & (1 << 5)) != 0
        water = (qa & (1 << 7)) != 0

        # In nearly cloud-free mountain scenes, QA_PIXEL bit 4 sometimes flags topographic shadows
        if tile_cloud_cover < 5.0:
            bad = fill_m | dilated_cloud | cirrus | cloud | snow | water
            cloud_mask = inside_aoi & (dilated_cloud | cirrus | cloud)
        else:
            bad = fill_m | dilated_cloud | cirrus | cloud | cloud_shadow | snow | water
            cloud_mask = inside_aoi & (dilated_cloud | cirrus | cloud | cloud_shadow)

        valid_land = inside_aoi & (~bad)
        return {
            "inside_aoi": inside_aoi,
            "valid_land": valid_land,
            "water": inside_aoi & water,
            "snow": inside_aoi & snow,
            "cloud": cloud_mask,
        }

    # Sentinel-2 L2A Sen2Cor Scene Classification Layer (SCL)
    # Preserve SCL=2 (Dark Area / Topographic Shadow) so SCS+C rescues north-facing mountain forests
    if tile_cloud_cover < 3.0:
        land_classes = [2, 3, 4, 5, 7]
    else:
        land_classes = [2, 4, 5, 7]

    valid_land = inside_aoi & np.isin(scl, land_classes)
    water_mask = inside_aoi & (scl == 6)
    snow_mask = inside_aoi & (scl == 11)
    cloud_mask = inside_aoi & np.isin(scl, [8, 9, 10] if tile_cloud_cover < 3.0 else [3, 8, 9, 10])

    return {
        "inside_aoi": inside_aoi,
        "valid_land": valid_land,
        "water": water_mask,
        "snow": snow_mask,
        "cloud": cloud_mask,
    }


def _safe_norm_diff(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> np.ndarray:
    out = np.full(a.shape, np.nan, dtype=np.float32)
    valid = mask & np.isfinite(a) & np.isfinite(b) & ((a + b) > 1e-5)
    out[valid] = (a[valid] - b[valid]) / (a[valid] + b[valid])
    return np.clip(out, -1.0, 1.0)


def compute_evi(
    nir: np.ndarray, red: np.ndarray, blue: np.ndarray, mask: np.ndarray
) -> np.ndarray:
    """
    Enhanced Vegetation Index (Huete et al., 2002):
        EVI = 2.5 * (NIR - Red) / (NIR + 6*Red - 7.5*Blue + 1.0)
    """
    out = np.full(nir.shape, np.nan, dtype=np.float32)
    denom = nir + 6.0 * red - 7.5 * blue + 1.0
    valid = (
        mask
        & np.isfinite(nir)
        & np.isfinite(red)
        & np.isfinite(blue)
        & (denom > 0.1)
    )
    out[valid] = 2.5 * (nir[valid] - red[valid]) / denom[valid]
    return np.clip(out, -0.2, 1.0)


def compute_spectral_indices(
    raw_bands: Dict[str, np.ndarray],
    corr_bands: Dict[str, np.ndarray],
    valid_land: np.ndarray,
    baseline_ndvi: Optional[np.ndarray] = None,
    baseline_ndmi: Optional[np.ndarray] = None,
) -> Dict[str, np.ndarray]:
    """
    Compute raw vs. topo-corrected indices + anomaly-anchored composite vegetation stress (0..100).

    Stress calibration:
      - Vegetated surface mask requires NDVI_corr >= 0.20 (excludes bare stubble/urban concrete).
      - When a 3-year same-season historical baseline is available (`seasonal_anomaly_anchored`),
        stress is anchored 60% on seasonal departure below historical normal, 25% on canopy moisture
        (NDMI), and 15% on canopy vigor/chlorophyll—preventing healthy early-season/winter crops
        from triggering false High Stress alarms.
      - When historical mode is disabled (`instantaneous`), stress reflects absolute canopy moisture
        and vigor/chlorophyll deficit without seasonal adjustment.
    """
    ndvi_raw = _safe_norm_diff(raw_bands["nir"], raw_bands["red"], valid_land)
    ndvi_corr = _safe_norm_diff(corr_bands["nir"], corr_bands["red"], valid_land)

    evi_raw = compute_evi(raw_bands["nir"], raw_bands["red"], raw_bands["blue"], valid_land)
    evi_corr = compute_evi(corr_bands["nir"], corr_bands["red"], corr_bands["blue"], valid_land)
    evi_diff = evi_corr - evi_raw

    # Canopy Moisture (NDMI: Narrow NIR B8A/OLI-B5 & SWIR1 B11/OLI-B6)
    ndmi_raw = _safe_norm_diff(raw_bands["nir08"], raw_bands["swir16"], valid_land)
    ndmi_corr = _safe_norm_diff(corr_bands["nir08"], corr_bands["swir16"], valid_land)

    # Red-Edge Chlorophyll (NDRE: Sentinel-2 B8A/B05; absent on Landsat 8/9 OLI)
    has_rededge = "rededge1" in corr_bands and corr_bands["rededge1"] is not None
    if has_rededge:
        ndre_corr = _safe_norm_diff(corr_bands["nir08"], corr_bands["rededge1"], valid_land)
    else:
        ndre_corr = np.full(ndvi_corr.shape, np.nan, dtype=np.float32)

    # 3-Year Same-Season Historical Anomaly (negative = below seasonal normal)
    anomaly = np.full(ndvi_corr.shape, np.nan, dtype=np.float32)
    has_baseline = baseline_ndvi is not None and baseline_ndmi is not None
    if has_baseline:
        valid_anom = (
            valid_land
            & np.isfinite(ndvi_corr)
            & np.isfinite(ndmi_corr)
            & np.isfinite(baseline_ndvi)
            & np.isfinite(baseline_ndmi)
        )
        anomaly[valid_anom] = (
            0.55 * (ndvi_corr[valid_anom] - baseline_ndvi[valid_anom])
            + 0.45 * (ndmi_corr[valid_anom] - baseline_ndmi[valid_anom])
        )

    # Active vegetated surface mask (NDVI >= 0.20 excludes bare harvested soil & dense urban areas)
    veg_mask = (
        valid_land
        & np.isfinite(evi_corr)
        & np.isfinite(ndmi_corr)
        & (ndvi_corr >= 0.20)
    )
    if has_rededge:
        veg_mask = veg_mask & np.isfinite(ndre_corr)

    # Normalized component deficits [0 .. 100]:
    # 1. Canopy Vigor Deficit (Topo-EVI: >= 0.45 healthy -> 0, <= 0.10 sparse/severely stressed -> 100)
    vigor_stress = np.clip((0.45 - evi_corr) / (0.45 - 0.10), 0.0, 1.0) * 100.0
    # 2. Canopy Moisture Deficit (NDMI: >= 0.25 turgid -> 0, <= -0.15 parched -> 100)
    moisture_stress = np.clip((0.25 - ndmi_corr) / (0.25 - (-0.15)), 0.0, 1.0) * 100.0
    # 3. Red-Edge Chlorophyll Deficit (NDRE: >= 0.40 -> 0, <= 0.10 -> 100)
    if has_rededge:
        chloro_stress = np.clip((0.40 - ndre_corr) / (0.40 - 0.10), 0.0, 1.0) * 100.0
        bio_stress = 0.50 * vigor_stress + 0.50 * chloro_stress
    else:
        bio_stress = vigor_stress

    stress = np.full(evi_corr.shape, np.nan, dtype=np.float32)
    if np.any(np.isfinite(anomaly)):
        # Anomaly-Anchored Stress:
        #   anomaly = +0.04 -> 0 (thriving above seasonal normal)
        #   anomaly =  0.00 -> ~18 (Healthy / normal for this time of year)
        #   anomaly = -0.10 -> ~64 (High Stress relative to seasonal norm)
        #   anomaly <= -0.18 -> 100 (Severe Stress)
        anom_stress = np.clip((0.04 - anomaly) / (0.04 - (-0.18)), 0.0, 1.0) * 100.0
        combined = (
            0.60 * np.where(np.isfinite(anom_stress), anom_stress, bio_stress)
            + 0.25 * moisture_stress
            + 0.15 * bio_stress
        )
        stress_mode = "seasonal_anomaly_anchored"
    else:
        combined = 0.45 * moisture_stress + 0.55 * bio_stress
        stress_mode = "instantaneous"

    stress[veg_mask] = np.clip(combined[veg_mask], 0.0, 100.0)

    return {
        "ndvi_raw": ndvi_raw,
        "ndvi": ndvi_corr,
        "evi_raw": evi_raw,
        "evi_corr": evi_corr,
        "evi_diff": evi_diff,
        "ndmi_raw": ndmi_raw,
        "ndmi": ndmi_corr,
        "ndre": ndre_corr,
        "anomaly": anomaly,
        "stress": stress,
        "veg_mask": veg_mask,
        "stress_mode": stress_mode,
        "has_rededge": has_rededge,
    }
