"""
Topographic Terrain Derivatives & Canopy-Stratified SCS+C / Empirical-Rotation Normalization.

References:
    - Soenen, S. A., Peddle, D. R., & Coburn, C. A. (2005).
      SCS+C: A modified sun-canopy-sensor topographic correction in forested terrain.
      IEEE Transactions on Geoscience and Remote Sensing, 43(9), 2148-2159.
    - Tan, B., et al. (2010). Improved forest change detection with terrain illumination
      corrected Landsat images. Remote Sensing of Environment, 114(8), 1788-1797.
    - Reese, H., & Olsson, H. (2011). C-correction of optical satellite data over alpine
      vegetation areas: A comparison of sampling strategies for determining the empirical c-parameter.
      Remote Sensing of Environment, 115(6), 1387-1400.
"""

from typing import Dict, Tuple
import numpy as np
from scipy.ndimage import gaussian_filter


def compute_slope_aspect(
    dem_m: np.ndarray, pixel_size_m: float, smooth_sigma: float = 0.7
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Compute terrain slope (radians) and aspect (radians clockwise from North, [0, 2*pi))
    on a North-up projected metric grid using Horn's (1981) 3x3 finite-difference operator.
    """
    dem_clean = np.array(dem_m, dtype=np.float64, copy=True)
    nan_mask = ~np.isfinite(dem_clean)
    if np.any(nan_mask):
        fill_val = float(np.nanmedian(dem_clean)) if not np.all(nan_mask) else 0.0
        dem_clean[nan_mask] = fill_val

    if smooth_sigma > 0:
        dem_clean = gaussian_filter(dem_clean, sigma=smooth_sigma, mode="nearest")

    padded = np.pad(dem_clean, pad_width=1, mode="edge")
    z_nw = padded[:-2, :-2]
    z_n  = padded[:-2, 1:-1]
    z_ne = padded[:-2, 2:]
    z_w  = padded[1:-1, :-2]
    z_e  = padded[1:-1, 2:]
    z_sw = padded[2:, :-2]
    z_s  = padded[2:, 1:-1]
    z_se = padded[2:, 2:]

    dz_dx = ((z_ne + 2.0 * z_e + z_se) - (z_nw + 2.0 * z_w + z_sw)) / (8.0 * pixel_size_m)
    dz_dy = ((z_nw + 2.0 * z_n + z_ne) - (z_sw + 2.0 * z_s + z_se)) / (8.0 * pixel_size_m)

    slope_rad = np.arctan(np.hypot(dz_dx, dz_dy))
    aspect_rad = np.mod(np.arctan2(-dz_dx, -dz_dy), 2.0 * np.pi)

    if np.any(nan_mask):
        slope_rad[nan_mask] = np.nan
        aspect_rad[nan_mask] = np.nan

    return slope_rad.astype(np.float32), aspect_rad.astype(np.float32)


def compute_illumination_cosine(
    slope_rad: np.ndarray,
    aspect_rad: np.ndarray,
    sun_elevation_deg: float,
    sun_azimuth_deg: float,
) -> np.ndarray:
    """
    Compute local solar illumination cosine (cos i) per pixel:
        cos(i) = cos(theta_s)*cos(alpha) + sin(theta_s)*sin(alpha)*cos(phi_s - phi_a)
    """
    theta_s = np.deg2rad(90.0 - float(sun_elevation_deg))
    phi_s = np.deg2rad(float(sun_azimuth_deg))

    cos_i = (
        np.cos(theta_s) * np.cos(slope_rad)
        + np.sin(theta_s) * np.sin(slope_rad) * np.cos(phi_s - aspect_rad)
    )
    return np.clip(cos_i, -1.0, 1.0).astype(np.float32)


def _ols_slope_intercept_r(x: np.ndarray, y: np.ndarray) -> Tuple[float, float, float]:
    if x.size > 60000:
        step = x.size // 60000
        x, y = x[::step], y[::step]
    xm = float(np.mean(x))
    ym = float(np.mean(y))
    dx = x - xm
    dy = y - ym
    vx = float(np.dot(dx, dx))
    vy = float(np.dot(dy, dy))
    if vx < 1e-12 or vy < 1e-12:
        return 0.0, ym, 0.0
    cov = float(np.dot(dx, dy))
    b = cov / vx
    a = ym - b * xm
    r = cov / np.sqrt(vx * vy)
    return b, a, r


def apply_scsc_correction(
    bands: Dict[str, np.ndarray],
    slope_rad: np.ndarray,
    cos_i: np.ndarray,
    sun_elevation_deg: float,
    valid_land_mask: np.ndarray,
) -> Tuple[Dict[str, np.ndarray], Dict[str, Dict[str, float]]]:
    """
    Canopy-Stratified SCS+C & 30m DEM Residual Empirical-Rotation Normalization
    (Soenen et al., 2005; Reese & Olsson, 2011; Tan et al., 2010).

    Why Canopy Stratification Matters in Mountain Ranges (e.g., Himalayas):
      1. Aspect controls microclimate: north slopes support dense oak/conifer forest while
         south slopes often host drier grass/shrub. Stratifying by NDVI bins prevents
         topographic correction from erasing genuine ecological differences across aspects.
      2. Sentinel-2 L2A (Sen2Cor) uses a coarse 90m DEM that frequently leaves 30m ridge/gully
         under-correction (b > 0) OR diffuse path-radiance over-correction on shaded slopes (b < 0).
         Within each canopy stratum:
           - When b > 0: applies Sun-Canopy-Sensor + C (SCS+C) multiplicative normalization.
           - When b < 0: applies Tan et al. (2010) residual empirical rotation to remove
             coarse-DEM over-brightening using the 30m Copernicus DEM.
      3. On flat terrain (alpha = 0 -> cos(i) = cos(theta_s)), BOTH equations evaluate to an
         exact identity transform (rho_corr == rho_raw).
    """
    theta_s = np.deg2rad(90.0 - float(sun_elevation_deg))
    cos_theta_s = float(np.cos(theta_s))
    cos_alpha = np.cos(slope_rad)
    slope_deg = np.rad2deg(slope_rad)

    # Preliminary band-ratio NDVI (scale-invariant) for canopy cover stratification
    nir_raw = bands["nir"]
    red_raw = bands["red"]
    ndvi_pre = np.where(
        (nir_raw + red_raw) > 1e-5,
        (nir_raw - red_raw) / np.maximum(nir_raw + red_raw, 1e-5),
        0.0,
    )

    strata_edges = [(-1.0, 0.30), (0.30, 0.52), (0.52, 0.70), (0.70, 1.01)]
    base_sloped = (
        valid_land_mask
        & np.isfinite(cos_i)
        & np.isfinite(slope_rad)
        & (slope_deg >= 3.0)
        & (cos_i >= 0.08)
    )
    cos_i_safe = np.maximum(cos_i, 0.08)
    mean_slope_deg = float(np.nanmean(slope_deg[valid_land_mask])) if np.any(valid_land_mask) else 0.0
    enough_sloped = (
        mean_slope_deg >= 3.0
        and int(np.count_nonzero(base_sloped)) >= 200
        and float(np.nanstd(cos_i[base_sloped])) >= 0.02
    )

    corrected: Dict[str, np.ndarray] = {}
    diagnostics: Dict[str, Dict[str, float]] = {}

    for name, rho in bands.items():
        rho_f = rho.astype(np.float32, copy=True)
        full_valid = base_sloped & np.isfinite(rho_f) & (rho_f > 0.001) & (rho_f < 0.85)

        if not enough_sloped or int(np.count_nonzero(full_valid)) < 200:
            corrected[name] = rho_f
            diagnostics[name] = {
                "applied": 0.0,
                "c_factor": 999.0,
                "reg_slope": 0.0,
                "reg_intercept": 0.0,
                "r_before": 0.0,
                "r_after": 0.0,
            }
            continue

        rho_out = rho_f.copy()
        weighted_b = 0.0
        weighted_a = 0.0
        weighted_c = 0.0
        weighted_r_before = 0.0
        weighted_r_after = 0.0
        total_w = 0
        any_applied = False

        for lo, hi in strata_edges:
            smask = full_valid & (ndvi_pre >= lo) & (ndvi_pre < hi)
            n_px = int(np.count_nonzero(smask))
            if n_px < 120 or float(np.std(cos_i[smask])) < 0.02:
                continue

            b, a, r_bef = _ols_slope_intercept_r(
                cos_i[smask].astype(np.float64), rho_f[smask].astype(np.float64)
            )

            apply_mask = (
                valid_land_mask
                & np.isfinite(rho_f)
                & (ndvi_pre >= lo)
                & (ndvi_pre < hi)
            )

            if abs(r_bef) < 0.12:
                # Already well-normalized in this canopy stratum (e.g., Sen2Cor residual < 0.12) -> do not overfit noise
                c_val = 999.0
            elif b > 5e-4:
                # Classic SCS+C normalization for under-illuminated slopes
                c_val = float(np.clip(a / b, 0.05, 50.0))
                factor = np.clip(
                    (cos_alpha * cos_theta_s + c_val) / (cos_i_safe + c_val),
                    0.45,
                    2.35,
                ).astype(np.float32)
                rho_out[apply_mask] = np.clip(rho_f[apply_mask] * factor[apply_mask], 0.0005, 1.0)
                any_applied = True
            elif b < -5e-4:
                # Tan et al. (2010) 30m DEM empirical rotation for Sen2Cor coarse-DEM over-brightening
                c_val = float(np.clip(abs(a / b), 0.05, 50.0))
                delta = (b * (cos_i - cos_alpha * cos_theta_s)).astype(np.float32)
                adjusted = rho_f[apply_mask] - delta[apply_mask]
                # Bound adjustment within [0.55x .. 1.65x] of input reflectance for radiometric safety
                rho_out[apply_mask] = np.clip(
                    adjusted,
                    np.maximum(0.0005, 0.55 * rho_f[apply_mask]),
                    np.minimum(1.0, 1.65 * rho_f[apply_mask]),
                )
                any_applied = True
            else:
                c_val = 999.0

            _, _, r_aft = _ols_slope_intercept_r(
                cos_i[smask].astype(np.float64), rho_out[smask].astype(np.float64)
            )

            weighted_b += b * n_px
            weighted_a += a * n_px
            weighted_c += min(c_val, 50.0) * n_px
            weighted_r_before += abs(r_bef) * n_px
            weighted_r_after += abs(r_aft) * n_px
            total_w += n_px

        rho_out[~np.isfinite(rho_f)] = np.nan
        corrected[name] = rho_out

        if total_w > 0 and any_applied:
            diagnostics[name] = {
                "applied": 1.0,
                "c_factor": round(weighted_c / total_w, 4),
                "reg_slope": round(weighted_b / total_w, 5),
                "reg_intercept": round(weighted_a / total_w, 5),
                "r_before": round(weighted_r_before / total_w, 4),
                "r_after": round(weighted_r_after / total_w, 4),
            }
        else:
            b_all, a_all, r_all = _ols_slope_intercept_r(
                cos_i[full_valid].astype(np.float64), rho_f[full_valid].astype(np.float64)
            )
            diagnostics[name] = {
                "applied": 0.0,
                "c_factor": 999.0,
                "reg_slope": round(b_all, 5),
                "reg_intercept": round(a_all, 5),
                "r_before": round(abs(r_all), 4),
                "r_after": round(abs(r_all), 4),
            }

    # Self-validating quality gate: verify candidate correction reduces within-stratum |r(EVI, cos_i)|
    # on sloped vegetation (>= 5 deg). If ESA Sen2Cor already flattened EVI and localized valley haze
    # in Blue would increase residual correlation, retain the input bands untouched.
    if enough_sloped and all(k in corrected for k in ("nir", "red", "blue")):
        d0 = bands["nir"] + 6.0 * bands["red"] - 7.5 * bands["blue"] + 1.0
        d1 = corrected["nir"] + 6.0 * corrected["red"] - 7.5 * corrected["blue"] + 1.0
        chk = (
            valid_land_mask
            & (slope_deg >= 5.0)
            & (ndvi_pre >= 0.20)
            & np.isfinite(cos_i)
            & np.isfinite(d0)
            & np.isfinite(d1)
            & (d0 > 0.1)
            & (d1 > 0.1)
        )
        if int(np.count_nonzero(chk)) >= 80:
            evi0 = np.clip(2.5 * (bands["nir"] - bands["red"]) / np.maximum(d0, 0.1), -0.2, 1.0)
            evi1 = np.clip(2.5 * (corrected["nir"] - corrected["red"]) / np.maximum(d1, 0.1), -0.2, 1.0)
            w_c, r0_sum, r1_sum = 0, 0.0, 0.0
            for lo, hi in [(0.20, 0.38), (0.38, 0.55), (0.55, 0.72), (0.72, 1.01)]:
                sm = chk & (ndvi_pre >= lo) & (ndvi_pre < hi)
                cnt = int(np.count_nonzero(sm))
                if cnt >= 40 and float(np.std(cos_i[sm])) > 0.02:
                    _, _, rc0 = _ols_slope_intercept_r(cos_i[sm].astype(np.float64), evi0[sm].astype(np.float64))
                    _, _, rc1 = _ols_slope_intercept_r(cos_i[sm].astype(np.float64), evi1[sm].astype(np.float64))
                    r0_sum += abs(rc0) * cnt
                    r1_sum += abs(rc1) * cnt
                    w_c += cnt
            if w_c > 0 and (r1_sum / w_c) >= (r0_sum / w_c):
                for k, v in bands.items():
                    corrected[k] = v.astype(np.float32, copy=True)
                    diagnostics[k]["applied"] = 0.0
                    diagnostics[k]["r_after"] = diagnostics[k]["r_before"]

    return corrected, diagnostics
