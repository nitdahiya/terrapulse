"""
Keyless Multi-Sensor STAC Client & Windowed COG Reader:
  - Sentinel-2 L2A (10–20m, ESA Sen2Cor) via AWS Earth Search v1
  - Landsat 8/9 Collection 2 L2 (30m, USGS LaSRC) via Microsoft Planetary Computer (cached collection SAS token)
  - Copernicus DEM GLO-30 (30m) via AWS Open Data (with local SSD caching)
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from pyproj import CRS, Transformer
from pystac_client import Client
from pystac_client.stac_api_io import StacApiIO
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import Affine, from_bounds as transform_from_bounds
from rasterio.vrt import WarpedVRT
from shapely.geometry import box, shape
from shapely.ops import transform as shapely_transform

from .cache import cache

os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
os.environ.setdefault("GDAL_HTTP_MULTIPLEX", "YES")
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "25")
os.environ.setdefault("VSI_CACHE", "TRUE")

EARTH_SEARCH_URL = "https://earth-search.aws.element84.com/v1"
PC_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
PC_TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/{collection}"

_TOKEN_LOCK = threading.Lock()
_PC_TOKEN_CACHE: Dict[str, Tuple[str, float]] = {}

S2_BANDS = {
    "blue": ("blue", Resampling.bilinear),
    "green": ("green", Resampling.bilinear),
    "red": ("red", Resampling.bilinear),
    "rededge1": ("rededge1", Resampling.bilinear),
    "nir": ("nir", Resampling.bilinear),
    "nir08": ("nir08", Resampling.bilinear),
    "swir16": ("swir16", Resampling.bilinear),
    "scl": ("scl", Resampling.nearest),
}

LANDSAT_BANDS = {
    "blue": ("blue", Resampling.bilinear),
    "green": ("green", Resampling.bilinear),
    "red": ("red", Resampling.bilinear),
    "nir08": ("nir08", Resampling.bilinear),
    "swir16": ("swir16", Resampling.bilinear),
    "qa_pixel": ("qa_pixel", Resampling.nearest),
}


def get_stac_client() -> Client:
    stac_io = StacApiIO(max_retries=2)
    return Client.open(EARTH_SEARCH_URL, stac_io=stac_io, timeout=20)


def get_pc_stac_client() -> Client:
    stac_io = StacApiIO(max_retries=2)
    return Client.open(PC_STAC_URL, stac_io=stac_io, timeout=20)


def _get_pc_sas_token(collection: str) -> str:
    """Fetch and cache a collection-level Planetary Computer SAS token for 30 minutes (avoids 429 limits)."""
    now = time.time()
    with _TOKEN_LOCK:
        cached = _PC_TOKEN_CACHE.get(collection)
        if cached and (now - cached[1]) < 1800:
            return cached[0]
        resp = httpx.get(PC_TOKEN_URL.format(collection=collection), timeout=15.0)
        resp.raise_for_status()
        token = resp.json()["token"]
        _PC_TOKEN_CACHE[collection] = (token, now)
        return token


def _sign_pc_url(href: str, token: str) -> str:
    sep = "&" if "?" in href else "?"
    return f"{href}{sep}{token}"


def utm_crs_for_lonlat(lon: float, lat: float) -> CRS:
    zone = int(math.floor((lon + 180.0) / 6.0) + 1)
    epsg = (32600 if lat >= 0 else 32700) + zone
    return CRS.from_epsg(epsg)


def prepare_aoi_grid(
    aoi_geojson: Dict[str, Any],
    max_area_km2: float = 120.0,
    sensor: str = "sentinel-2-l2a",
) -> Dict[str, Any]:
    """
    Validate user AOI geometry, project to local metric UTM CRS, enforce area limit,
    and construct a North-up pixel-aligned target grid (30m for Landsat 8/9; 10m–20m for Sentinel-2).
    """
    geom_wgs84 = shape(aoi_geojson)
    if not geom_wgs84.is_valid:
        geom_wgs84 = geom_wgs84.buffer(0)

    centroid = geom_wgs84.centroid
    target_crs = utm_crs_for_lonlat(centroid.x, centroid.y)

    to_utm = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True).transform
    to_wgs84 = Transformer.from_crs(target_crs, "EPSG:4326", always_xy=True).transform
    geom_utm = shapely_transform(to_utm, geom_wgs84)

    area_km2 = geom_utm.area / 1e6
    if area_km2 <= 0.01:
        raise ValueError("Selected area is too small (< 0.01 km²). Please select a larger area.")
    if area_km2 > max_area_km2:
        raise ValueError(
            f"Selected area is {area_km2:.1f} km², exceeding the on-demand limit of {max_area_km2:.0f} km². "
            "Please draw a smaller polygon or reduce the buffer radius."
        )

    if sensor == "landsat-c2-l2":
        res_m = 30.0
    else:
        res_m = 10.0 if area_km2 <= 12.0 else 20.0

    minx, miny, maxx, maxy = geom_utm.bounds
    minx = math.floor(minx / res_m) * res_m
    miny = math.floor(miny / res_m) * res_m
    maxx = math.ceil(maxx / res_m) * res_m
    maxy = math.ceil(maxy / res_m) * res_m

    width = max(int(round((maxx - minx) / res_m)), 4)
    height = max(int(round((maxy - miny) / res_m)), 4)
    transform = transform_from_bounds(minx, miny, maxx, maxy, width, height)

    bbox_utm_poly = box(minx, miny, maxx, maxy)
    bbox_wgs84 = shapely_transform(to_wgs84, bbox_utm_poly).bounds

    return {
        "geom_wgs84": geom_wgs84,
        "geom_utm": geom_utm,
        "bbox_wgs84": list(bbox_wgs84),
        "bbox_utm": [minx, miny, maxx, maxy],
        "crs": target_crs,
        "res_m": res_m,
        "width": width,
        "height": height,
        "transform": transform,
        "area_km2": round(area_km2, 3),
        "centroid_lonlat": [round(centroid.x, 5), round(centroid.y, 5)],
    }


def _read_warped_asset(
    href: str,
    crs: CRS,
    transform: Affine,
    width: int,
    height: int,
    resampling: Resampling,
    dtype: str = "float32",
    dst_nodata: Optional[float] = None,
) -> np.ndarray:
    vrt_kwargs: Dict[str, Any] = {
        "crs": crs,
        "transform": transform,
        "width": width,
        "height": height,
        "resampling": resampling,
    }
    if dst_nodata is not None:
        vrt_kwargs["nodata"] = dst_nodata
    with rasterio.open(href) as src:
        with WarpedVRT(src, **vrt_kwargs) as vrt:
            arr = vrt.read(1, out_dtype=dtype)
    return arr


def _resolve_s2_item_offset(
    item_props: Dict[str, Any],
    asset_extra: Dict[str, Any],
    sample_arrays: List[np.ndarray],
) -> float:
    """
    Determine whether an Earth Search Sentinel-2 L2A item actually needs the -0.1 (-1000 DN)
    BOA offset subtracted. Guards against known Earth Search STAC metadata bugs (e.g. S2C_*_1_L2A)
    where `earthsearch:boa_offset_applied` is marked False even though the COGs already had +1000 removed.
    """
    if item_props.get("earthsearch:boa_offset_applied") is True:
        return 0.0

    rb_list = asset_extra.get("raster:bands", [{}])
    rb = rb_list[0] if rb_list else {}
    scale = float(rb.get("scale", 0.0001))
    offset = float(rb.get("offset", 0.0))
    if offset >= 0.0:
        return offset

    expected_dn_shift = abs(offset) / max(scale, 1e-8)
    for arr in sample_arrays:
        pos = arr[arr > 0]
        if pos.size >= 20 and float(np.percentile(pos, 2)) < expected_dn_shift * 0.95:
            # Pixels well below +1000 DN prove the offset was already removed in the COG itself
            return 0.0
    return offset


def _scale_s2_reflectance(
    raw_dn: np.ndarray,
    item_props: Dict[str, Any],
    asset_extra: Dict[str, Any],
    resolved_offset: Optional[float] = None,
) -> np.ndarray:
    arr = raw_dn.astype(np.float32)
    nodata_mask = raw_dn == 0

    rb_list = asset_extra.get("raster:bands", [{}])
    rb = rb_list[0] if rb_list else {}
    scale = float(rb.get("scale", 0.0001))
    offset = (
        resolved_offset
        if resolved_offset is not None
        else _resolve_s2_item_offset(item_props, asset_extra, [raw_dn])
    )

    refl = arr * scale + offset
    refl = np.clip(refl, 0.0001, 1.2)
    refl[nodata_mask] = np.nan
    return refl


def _scale_landsat_reflectance(raw_dn: np.ndarray) -> np.ndarray:
    """USGS Landsat Collection 2 Level-2 surface reflectance scaling: DN * 0.0000275 - 0.2."""
    arr = raw_dn.astype(np.float32)
    nodata_mask = raw_dn == 0
    refl = arr * 0.0000275 - 0.2
    refl[nodata_mask | (refl <= -0.05)] = np.nan
    return np.clip(refl, 0.0001, 1.2)


def _group_items_by_date(items: List[Any]) -> List[Tuple[str, List[Any]]]:
    by_date: Dict[str, List[Any]] = {}
    for it in items:
        dt_str = it.properties.get("datetime", "")[:10]
        if dt_str:
            by_date.setdefault(dt_str, []).append(it)
    grouped = []
    for d in sorted(by_date.keys(), reverse=True):
        day_items = sorted(by_date[d], key=lambda x: x.properties.get("eo:cloud_cover", 100.0))
        grouped.append((d, day_items))
    return grouped


def _check_aoi_clear_fraction_s2(
    day_items: List[Any], grid: Dict[str, Any]
) -> Tuple[float, np.ndarray]:
    h, w = grid["height"], grid["width"]
    scl_comp = np.zeros((h, w), dtype=np.uint8)
    for it in day_items:
        if "scl" not in it.assets:
            continue
        arr = _read_warped_asset(
            it.assets["scl"].href, grid["crs"], grid["transform"], w, h, Resampling.nearest, dtype="uint8"
        )
        fill = (scl_comp == 0) & (arr > 0)
        scl_comp[fill] = arr[fill]

    if not np.any(scl_comp > 0):
        return 0.0, scl_comp

    clear = np.isin(scl_comp, [2, 4, 5, 6, 7])
    return float(np.count_nonzero(clear)) / float(scl_comp.size), scl_comp


def _check_aoi_clear_fraction_landsat(
    day_items: List[Any], grid: Dict[str, Any], token: str
) -> Tuple[float, np.ndarray]:
    h, w = grid["height"], grid["width"]
    qa_comp = np.zeros((h, w), dtype=np.uint16)
    for it in day_items:
        if "qa_pixel" not in it.assets:
            continue
        arr = _read_warped_asset(
            _sign_pc_url(it.assets["qa_pixel"].href, token),
            grid["crs"],
            grid["transform"],
            w,
            h,
            Resampling.nearest,
            dtype="uint16",
        )
        # Fill bit (bit 0) == 0 means valid data
        valid_px = (arr > 0) & ((arr & 1) == 0)
        fill = ((qa_comp == 0) | ((qa_comp & 1) != 0)) & valid_px
        qa_comp[fill] = arr[fill]

    valid_data = (qa_comp > 0) & ((qa_comp & 1) == 0)
    if not np.any(valid_data):
        return 0.0, qa_comp

    # Clear = no fill(1), dilated cloud(2), cirrus(4), cloud(8), snow(32)
    bad_bits = 1 | 2 | 4 | 8 | 32
    clear = valid_data & ((qa_comp & bad_bits) == 0)
    return float(np.count_nonzero(clear)) / float(qa_comp.size), qa_comp


def fetch_best_sentinel2_scene(
    grid: Dict[str, Any],
    target_date: Optional[str] = None,
    max_cloud_cover: float = 65.0,
    lookback_days: int = 90,
) -> Dict[str, Any]:
    cat = get_stac_client()
    if target_date:
        end_dt = datetime.strptime(target_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
    else:
        end_dt = datetime.now(timezone.utc)

    start_dt = end_dt - timedelta(days=lookback_days)
    dt_range = f"{start_dt.strftime('%Y-%m-%dT00:00:00Z')}/{end_dt.strftime('%Y-%m-%dT23:59:59Z')}"

    items = list(
        cat.search(
            collections=["sentinel-2-l2a"],
            bbox=grid["bbox_wgs84"],
            datetime=dt_range,
            query={"eo:cloud_cover": {"lt": max_cloud_cover}},
            sortby=[{"field": "properties.datetime", "direction": "desc"}],
            max_items=30,
        ).items()
    )

    if not items:
        start_dt = end_dt - timedelta(days=180)
        dt_range = f"{start_dt.strftime('%Y-%m-%dT00:00:00Z')}/{end_dt.strftime('%Y-%m-%dT23:59:59Z')}"
        items = list(
            cat.search(
                collections=["sentinel-2-l2a"],
                bbox=grid["bbox_wgs84"],
                datetime=dt_range,
                query={"eo:cloud_cover": {"lt": 85.0}},
                sortby=[{"field": "properties.datetime", "direction": "desc"}],
                max_items=30,
            ).items()
        )

    if not items:
        raise ValueError("No Sentinel-2 L2A imagery found for this location and date window.")

    grouped = _group_items_by_date(items)

    best_choice: Optional[Tuple[str, List[Any], float, np.ndarray]] = None
    for date_str, day_items in grouped[:6]:
        clear_frac, scl_arr = _check_aoi_clear_fraction_s2(day_items, grid)
        if clear_frac >= 0.65:
            best_choice = (date_str, day_items, clear_frac, scl_arr)
            break
        if best_choice is None or clear_frac > best_choice[2]:
            best_choice = (date_str, day_items, clear_frac, scl_arr)

    assert best_choice is not None
    chosen_date, chosen_items, clear_frac, scl_arr = best_choice
    primary_item = chosen_items[0]

    h, w = grid["height"], grid["width"]
    spectral_keys = [k for k in S2_BANDS.keys() if k != "scl"]

    def _load_raw_job(job: Tuple[int, str]):
        idx_i, bkey = job
        it = chosen_items[idx_i]
        asset_name, resamp = S2_BANDS[bkey]
        if asset_name not in it.assets:
            return (idx_i, bkey), None
        raw = _read_warped_asset(
            it.assets[asset_name].href, grid["crs"], grid["transform"], w, h, resamp, dtype="uint16"
        )
        return (idx_i, bkey), raw

    raw_by_item_band: Dict[Tuple[int, str], np.ndarray] = {}
    jobs = [(idx_i, bkey) for idx_i in range(len(chosen_items)) for bkey in spectral_keys]
    with ThreadPoolExecutor(max_workers=10) as pool:
        for key, arr in pool.map(_load_raw_job, jobs):
            if arr is not None:
                raw_by_item_band[key] = arr

    item_offsets: Dict[int, float] = {}
    for idx_i, it in enumerate(chosen_items):
        sample_arrs = [
            raw_by_item_band[(idx_i, b)]
            for b in ("blue", "green", "red", "rededge1", "nir", "swir16")
            if (idx_i, b) in raw_by_item_band
        ]
        ref_extra = it.assets["red"].extra_fields if "red" in it.assets else {}
        item_offsets[idx_i] = _resolve_s2_item_offset(it.properties, ref_extra, sample_arrs)

    bands: Dict[str, np.ndarray] = {}
    for bkey in spectral_keys:
        mosaic = np.full((h, w), np.nan, dtype=np.float32)
        for idx_i, it in enumerate(chosen_items):
            raw = raw_by_item_band.get((idx_i, bkey))
            if raw is None:
                continue
            asset = it.assets[S2_BANDS[bkey][0]]
            scaled = _scale_s2_reflectance(raw, it.properties, asset.extra_fields, item_offsets[idx_i])
            fill = ~np.isfinite(mosaic) & np.isfinite(scaled)
            mosaic[fill] = scaled[fill]
        bands[bkey] = mosaic

    return {
        "sensor": "sentinel-2-l2a",
        "scene_id": primary_item.id,
        "scene_ids": [it.id for it in chosen_items],
        "datetime": primary_item.properties.get("datetime"),
        "date": chosen_date,
        "tile_cloud_cover": round(float(primary_item.properties.get("eo:cloud_cover", 0.0)), 2),
        "aoi_clear_pct": round(clear_frac * 100.0, 1),
        "sun_elevation": round(float(primary_item.properties.get("view:sun_elevation", 45.0)), 2),
        "sun_azimuth": round(float(primary_item.properties.get("view:sun_azimuth", 150.0)), 2),
        "platform": primary_item.properties.get("platform", "sentinel-2"),
        "bands": bands,
        "scl": scl_arr,
        "available_dates": [
            {
                "date": d,
                "scene_id": d_items[0].id,
                "cloud_cover": round(float(d_items[0].properties.get("eo:cloud_cover", 0.0)), 1),
            }
            for d, d_items in grouped[:12]
        ],
    }


def fetch_best_landsat_scene(
    grid: Dict[str, Any],
    target_date: Optional[str] = None,
    max_cloud_cover: float = 50.0,
    lookback_days: int = 120,
) -> Dict[str, Any]:
    """
    Fetch the freshest clear USGS Landsat 8/9 Collection 2 L2 (LaSRC, 30m, no internal terrain correction)
    via Microsoft Planetary Computer using a single cached collection-level SAS token.
    """
    pc = get_pc_stac_client()
    token = _get_pc_sas_token("landsat-c2-l2")

    if target_date:
        end_dt = datetime.strptime(target_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
    else:
        end_dt = datetime.now(timezone.utc)

    start_dt = end_dt - timedelta(days=lookback_days)
    dt_range = f"{start_dt.strftime('%Y-%m-%dT00:00:00Z')}/{end_dt.strftime('%Y-%m-%dT23:59:59Z')}"

    items = list(
        pc.search(
            collections=["landsat-c2-l2"],
            bbox=grid["bbox_wgs84"],
            datetime=dt_range,
            query={
                "eo:cloud_cover": {"lt": max_cloud_cover},
                "platform": {"in": ["landsat-8", "landsat-9"]},
            },
            sortby=[{"field": "properties.datetime", "direction": "desc"}],
            max_items=25,
        ).items()
    )

    if not items:
        start_dt = end_dt - timedelta(days=240)
        dt_range = f"{start_dt.strftime('%Y-%m-%dT00:00:00Z')}/{end_dt.strftime('%Y-%m-%dT23:59:59Z')}"
        items = list(
            pc.search(
                collections=["landsat-c2-l2"],
                bbox=grid["bbox_wgs84"],
                datetime=dt_range,
                query={
                    "eo:cloud_cover": {"lt": 80.0},
                    "platform": {"in": ["landsat-8", "landsat-9"]},
                },
                sortby=[{"field": "properties.datetime", "direction": "desc"}],
                max_items=25,
            ).items()
        )

    if not items:
        raise ValueError("No Landsat 8/9 Collection 2 L2 imagery found for this location and date window.")

    grouped = _group_items_by_date(items)

    best_choice: Optional[Tuple[str, List[Any], float, np.ndarray]] = None
    for date_str, day_items in grouped[:5]:
        clear_frac, qa_arr = _check_aoi_clear_fraction_landsat(day_items, grid, token)
        if clear_frac >= 0.65:
            best_choice = (date_str, day_items, clear_frac, qa_arr)
            break
        if best_choice is None or clear_frac > best_choice[2]:
            best_choice = (date_str, day_items, clear_frac, qa_arr)

    assert best_choice is not None
    chosen_date, chosen_items, clear_frac, qa_arr = best_choice
    primary_item = chosen_items[0]

    h, w = grid["height"], grid["width"]
    spectral_keys = ["blue", "green", "red", "nir08", "swir16"]

    def _load_l_band(bkey: str) -> Tuple[str, np.ndarray]:
        asset_name, resamp = LANDSAT_BANDS[bkey]
        mosaic = np.full((h, w), np.nan, dtype=np.float32)
        for it in chosen_items:
            if asset_name not in it.assets:
                continue
            href = _sign_pc_url(it.assets[asset_name].href, token)
            raw = _read_warped_asset(href, grid["crs"], grid["transform"], w, h, resamp, dtype="uint16")
            scaled = _scale_landsat_reflectance(raw)
            fill = ~np.isfinite(mosaic) & np.isfinite(scaled)
            mosaic[fill] = scaled[fill]
        return bkey, mosaic

    bands: Dict[str, np.ndarray] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for bkey, arr in pool.map(_load_l_band, spectral_keys):
            bands[bkey] = arr

    # Alias OLI Band 5 (`nir08`) to `nir` so downstream indices share a uniform band map
    bands["nir"] = bands["nir08"]

    return {
        "sensor": "landsat-c2-l2",
        "scene_id": primary_item.id,
        "scene_ids": [it.id for it in chosen_items],
        "datetime": primary_item.properties.get("datetime"),
        "date": chosen_date,
        "tile_cloud_cover": round(float(primary_item.properties.get("eo:cloud_cover", 0.0)), 2),
        "aoi_clear_pct": round(clear_frac * 100.0, 1),
        "sun_elevation": round(float(primary_item.properties.get("view:sun_elevation", 45.0)), 2),
        "sun_azimuth": round(float(primary_item.properties.get("view:sun_azimuth", 150.0)), 2),
        "platform": primary_item.properties.get("platform", "landsat-9"),
        "bands": bands,
        "scl": qa_arr,
        "available_dates": [
            {
                "date": d,
                "scene_id": d_items[0].id,
                "cloud_cover": round(float(d_items[0].properties.get("eo:cloud_cover", 0.0)), 1),
            }
            for d, d_items in grouped[:12]
        ],
    }


def fetch_copernicus_dem(grid: Dict[str, Any]) -> np.ndarray:
    """
    Fetch Copernicus DEM GLO-30 (30m) warped to the exact UTM grid, with local SSD caching.
    """
    dem_key = cache.make_key(
        {
            "type": "cop-dem-glo-30-v2",
            "crs": str(grid["crs"]),
            "bbox_utm": grid["bbox_utm"],
            "width": grid["width"],
            "height": grid["height"],
        }
    )
    cache_file = cache.dem_path(dem_key)
    if cache_file.exists():
        try:
            with np.load(cache_file) as data:
                return data["dem"].astype(np.float32)
        except Exception:
            pass

    cat = get_stac_client()
    b = grid["bbox_wgs84"]
    padded_bbox = [b[0] - 0.01, b[1] - 0.01, b[2] + 0.01, b[3] + 0.01]
    dem_items = list(cat.search(collections=["cop-dem-glo-30"], bbox=padded_bbox, max_items=8).items())

    h, w = grid["height"], grid["width"]
    dem_mosaic = np.full((h, w), np.nan, dtype=np.float32)

    for ditem in dem_items:
        asset = ditem.assets.get("data") or next(iter(ditem.assets.values()))
        https_href = asset.href.replace(
            "s3://copernicus-dem-30m/", "https://copernicus-dem-30m.s3.amazonaws.com/"
        )
        arr = _read_warped_asset(
            https_href,
            grid["crs"],
            grid["transform"],
            w,
            h,
            Resampling.bilinear,
            dtype="float32",
            dst_nodata=float("nan"),
        )
        fill = ~np.isfinite(dem_mosaic) & np.isfinite(arr)
        dem_mosaic[fill] = arr[fill]

    if np.all(~np.isfinite(dem_mosaic)):
        dem_mosaic.fill(0.0)
    else:
        try:
            np.savez_compressed(cache_file, dem=dem_mosaic)
        except OSError:
            pass

    return dem_mosaic


def fetch_historical_context(
    grid: Dict[str, Any],
    anchor_date_str: str,
    years_back: int = 3,
    sensor: str = "sentinel-2-l2a",
) -> Dict[str, Any]:
    """
    Fast multi-threaded 3-year same-season baseline & 6-month trajectory fetcher.
    Uses coarse COG overviews (~80–90m) and band-level parallel HTTP range reads.
    """
    is_landsat = sensor == "landsat-c2-l2"
    cat = get_pc_stac_client() if is_landsat else get_stac_client()
    token = _get_pc_sas_token("landsat-c2-l2") if is_landsat else ""
    col_name = "landsat-c2-l2" if is_landsat else "sentinel-2-l2a"
    extra_q = {"platform": {"in": ["landsat-8", "landsat-9"]}} if is_landsat else {}

    anchor_dt = datetime.strptime(anchor_date_str[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)

    scale_div = max(2, int(math.ceil(max(grid["width"], grid["height"]) / 96.0)))
    cw = max(4, grid["width"] // scale_div)
    ch = max(4, grid["height"] // scale_div)
    minx, miny, maxx, maxy = grid["bbox_utm"]
    coarse_transform = transform_from_bounds(minx, miny, maxx, maxy, cw, ch)

    seasonal_candidates = []
    for yr_offset in range(1, years_back + 1):
        try:
            ref_center = anchor_dt.replace(year=anchor_dt.year - yr_offset)
        except ValueError:
            ref_center = anchor_dt - timedelta(days=365 * yr_offset)
        s_start = (ref_center - timedelta(days=28)).strftime("%Y-%m-%dT00:00:00Z")
        s_end = (ref_center + timedelta(days=28)).strftime("%Y-%m-%dT23:59:59Z")
        q = {"eo:cloud_cover": {"lt": 30.0}, **extra_q}
        res = list(
            cat.search(
                collections=[col_name],
                bbox=grid["bbox_wgs84"],
                datetime=f"{s_start}/{s_end}",
                query=q,
                sortby=[{"field": "properties.eo:cloud_cover", "direction": "asc"}],
                max_items=2,
            ).items()
        )
        if res:
            seasonal_candidates.append(res[0])

    traj_start = (anchor_dt - timedelta(days=185)).strftime("%Y-%m-%dT00:00:00Z")
    traj_end = (anchor_dt - timedelta(days=10)).strftime("%Y-%m-%dT23:59:59Z")
    traj_items_raw = list(
        cat.search(
            collections=[col_name],
            bbox=grid["bbox_wgs84"],
            datetime=f"{traj_start}/{traj_end}",
            query={"eo:cloud_cover": {"lt": 35.0}, **extra_q},
            sortby=[{"field": "properties.datetime", "direction": "asc"}],
            max_items=18,
        ).items()
    )
    traj_candidates = []
    last_kept_dt: Optional[datetime] = None
    for it in traj_items_raw:
        d_str = it.properties.get("datetime", "")[:10]
        if not d_str:
            continue
        dt_obj = datetime.strptime(d_str, "%Y-%m-%d")
        if last_kept_dt is None or (dt_obj - last_kept_dt).days >= 28:
            traj_candidates.append(it)
            last_kept_dt = dt_obj
    traj_candidates = traj_candidates[-4:]

    tagged_items = [("seasonal", i, it) for i, it in enumerate(seasonal_candidates)] + [
        ("traj", i, it) for i, it in enumerate(traj_candidates)
    ]

    if is_landsat:
        band_specs = [
            ("qa_pixel", Resampling.nearest, "uint16"),
            ("red", Resampling.bilinear, "uint16"),
            ("nir08", Resampling.bilinear, "uint16"),
            ("swir16", Resampling.bilinear, "uint16"),
        ]
    else:
        band_specs = [
            ("scl", Resampling.nearest, "uint8"),
            ("red", Resampling.bilinear, "uint16"),
            ("nir", Resampling.bilinear, "uint16"),
            ("swir16", Resampling.bilinear, "uint16"),
        ]

    read_jobs = []
    for tag, idx_i, item in tagged_items:
        for bname, resamp, dt_str in band_specs:
            if bname in item.assets:
                href = _sign_pc_url(item.assets[bname].href, token) if is_landsat else item.assets[bname].href
                read_jobs.append((tag, idx_i, bname, href, resamp, dt_str))

    raw_arrays: Dict[Tuple[str, int, str], np.ndarray] = {}

    def _run_job(job):
        tag, idx_i, bname, href, resamp, dt_str = job
        try:
            arr = _read_warped_asset(href, grid["crs"], coarse_transform, cw, ch, resamp, dt_str)
            return (tag, idx_i, bname), arr
        except Exception:
            return (tag, idx_i, bname), None

    if read_jobs:
        with ThreadPoolExecutor(max_workers=14) as pool:
            for key, arr in pool.map(_run_job, read_jobs):
                if arr is not None:
                    raw_arrays[key] = arr

    seasonal_results = []
    traj_results = []

    for tag, idx_i, item in tagged_items:
        if is_landsat:
            qa = raw_arrays.get((tag, idx_i, "qa_pixel"))
            r_dn = raw_arrays.get((tag, idx_i, "red"))
            n_dn = raw_arrays.get((tag, idx_i, "nir08"))
            s_dn = raw_arrays.get((tag, idx_i, "swir16"))
            if qa is None or r_dn is None or n_dn is None or s_dn is None:
                continue
            valid = (qa > 0) & ((qa & (1 | 2 | 4 | 8 | 32 | 128)) == 0)
            if np.count_nonzero(valid) < 0.30 * qa.size:
                continue
            red = _scale_landsat_reflectance(r_dn)
            nir = _scale_landsat_reflectance(n_dn)
            swir16 = _scale_landsat_reflectance(s_dn)
        else:
            scl = raw_arrays.get((tag, idx_i, "scl"))
            r_dn = raw_arrays.get((tag, idx_i, "red"))
            n_dn = raw_arrays.get((tag, idx_i, "nir"))
            s_dn = raw_arrays.get((tag, idx_i, "swir16"))
            if scl is None or r_dn is None or n_dn is None or s_dn is None:
                continue
            valid = np.isin(scl, [2, 4, 5, 7])
            if np.count_nonzero(valid) < 0.30 * scl.size:
                continue
            props = item.properties
            resolved_off = _resolve_s2_item_offset(
                props, item.assets["red"].extra_fields, [r_dn, n_dn, s_dn]
            )
            red = _scale_s2_reflectance(r_dn, props, item.assets["red"].extra_fields, resolved_off)
            nir = _scale_s2_reflectance(n_dn, props, item.assets["nir"].extra_fields, resolved_off)
            swir16 = _scale_s2_reflectance(s_dn, props, item.assets["swir16"].extra_fields, resolved_off)

        ndvi = (nir - red) / np.maximum(nir + red, 1e-6)
        evi = np.clip(2.5 * (nir - red) / np.maximum(nir + 2.4 * red + 1.0, 0.1), -0.2, 1.0)
        ndmi = (nir - swir16) / np.maximum(nir + swir16, 1e-6)

        mask = valid & np.isfinite(ndvi) & np.isfinite(evi) & np.isfinite(ndmi)
        if np.count_nonzero(mask) < 12:
            continue

        ndvi_m = np.where(mask, ndvi, np.nan)
        evi_m = np.where(mask, evi, np.nan)
        ndmi_m = np.where(mask, ndmi, np.nan)

        rec = {
            "date": item.properties.get("datetime", "")[:10],
            "scene_id": item.id,
            "ndvi_mean": round(float(np.nanmean(ndvi_m)), 4),
            "evi_mean": round(float(np.nanmean(evi_m)), 4),
            "ndmi_mean": round(float(np.nanmean(ndmi_m)), 4),
            "ndvi_grid": ndvi_m,
            "ndmi_grid": ndmi_m,
        }
        if tag == "seasonal":
            seasonal_results.append(rec)
        else:
            traj_results.append(rec)

    baseline_ndvi_full = None
    baseline_ndmi_full = None
    seasonal_summary = []

    if seasonal_results:
        from scipy.ndimage import zoom

        ndvi_stack = np.stack([r["ndvi_grid"] for r in seasonal_results], axis=0)
        ndmi_stack = np.stack([r["ndmi_grid"] for r in seasonal_results], axis=0)
        valid_cnt = np.sum(np.isfinite(ndvi_stack), axis=0)
        mean_ndvi_c = np.divide(
            np.nansum(ndvi_stack, axis=0),
            np.maximum(valid_cnt, 1),
            where=valid_cnt > 0,
            out=np.full((ch, cw), np.nan, dtype=np.float32),
        )
        mean_ndmi_c = np.divide(
            np.nansum(ndmi_stack, axis=0),
            np.maximum(valid_cnt, 1),
            where=valid_cnt > 0,
            out=np.full((ch, cw), np.nan, dtype=np.float32),
        )

        zy = grid["height"] / float(ch)
        zx = grid["width"] / float(cw)
        nan_c = ~np.isfinite(mean_ndvi_c)
        fill_ndvi = np.where(nan_c, float(np.nanmedian(mean_ndvi_c)) if not np.all(nan_c) else 0.4, mean_ndvi_c)
        fill_ndmi = np.where(nan_c, float(np.nanmedian(mean_ndmi_c)) if not np.all(nan_c) else 0.1, mean_ndmi_c)
        baseline_ndvi_full = zoom(fill_ndvi, (zy, zx), order=1)[: grid["height"], : grid["width"]].astype(np.float32)
        baseline_ndmi_full = zoom(fill_ndmi, (zy, zx), order=1)[: grid["height"], : grid["width"]].astype(np.float32)

        for r in sorted(seasonal_results, key=lambda x: x["date"]):
            seasonal_summary.append(
                {
                    "date": r["date"],
                    "scene_id": r["scene_id"],
                    "ndvi_mean": r["ndvi_mean"],
                    "evi_mean": r["evi_mean"],
                    "ndmi_mean": r["ndmi_mean"],
                }
            )

    time_series = [
        {
            "date": r["date"],
            "scene_id": r["scene_id"],
            "ndvi_mean": r["ndvi_mean"],
            "evi_mean": r["evi_mean"],
            "ndmi_mean": r["ndmi_mean"],
        }
        for r in sorted(traj_results, key=lambda x: x["date"])
    ]

    return {
        "seasonal_scenes": seasonal_summary,
        "baseline_ndvi_grid": baseline_ndvi_full,
        "baseline_ndmi_grid": baseline_ndmi_full,
        "seasonal_ndvi_mean": round(float(np.mean([s["ndvi_mean"] for s in seasonal_summary])), 4) if seasonal_summary else None,
        "seasonal_evi_mean": round(float(np.mean([s["evi_mean"] for s in seasonal_summary])), 4) if seasonal_summary else None,
        "seasonal_ndmi_mean": round(float(np.mean([s["ndmi_mean"] for s in seasonal_summary])), 4) if seasonal_summary else None,
        "time_series": time_series,
    }
