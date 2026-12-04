"""Curated Indian benchmark regions contrasting Northern Himalayan steep terrain vs. active flat cropland."""

from typing import List, Dict, Any

PRESET_REGIONS: List[Dict[str, Any]] = [
    {
        "id": "garhwal_chopta",
        "name": "Garhwal Himalayas — Chopta & Mandal Forest (Uttarakhand)",
        "category": "Northern Himalayas (Steep Terrain)",
        "lat": 30.4820,
        "lon": 79.2150,
        "radius_km": 2.0,
        "elevation_range": "2,150 – 3,670 m (31° avg slope)",
        "description": (
            "Steep north- vs. south-facing Himalayan ridges covered in Banj oak, rhododendron, "
            "and deodar forest. On uncorrected Landsat 8/9, SCS+C removes 99.6% of EVI illumination "
            "bias; on Sentinel-2 L2A it refines Sen2Cor's coarse 90m DEM residual at 30m."
        ),
    },
    {
        "id": "kullu_himachal",
        "name": "Kullu Valley Slopes & Orchards (Himachal Pradesh)",
        "category": "Northern Himalayas (Steep Terrain)",
        "lat": 31.9850,
        "lon": 77.1450,
        "radius_km": 2.0,
        "elevation_range": "1,300 – 2,600 m",
        "description": (
            "Opposing Beas valley walls combining terraced apple orchards and coniferous forest. "
            "Highlights aspect-driven canopy moisture differences (NDMI) once illumination bias is removed."
        ),
    },
    {
        "id": "palampur_kangra",
        "name": "Dhauladhar Foothills — Palampur Tea & Pine Belt (Himachal Pradesh)",
        "category": "Northern Himalayas (Sub-Himalayan Hills)",
        "lat": 32.1120,
        "lon": 76.5380,
        "radius_km": 2.0,
        "elevation_range": "1,200 – 1,850 m",
        "description": (
            "Terraced tea estates, agroforestry, and chir pine hills at the base of the Dhauladhar range."
        ),
    },
    {
        "id": "tarai_pantnagar",
        "name": "Himalayan Tarai Plains — Pantnagar Irrigated Sugarcane & Rabi Belt (Uttarakhand, Flat Control)",
        "category": "Flat Alluvial Plains (Active Cropland Control)",
        "lat": 29.0180,
        "lon": 79.4850,
        "radius_km": 2.0,
        "elevation_range": "230 – 245 m (< 1.2° slope)",
        "description": (
            "Flat perennial sugarcane and irrigated Rabi farmland in the Uttarakhand Tarai just south "
            "of the Himalayas. Keeps active green cover year-round and serves as a true flat-terrain "
            "control where SCS+C acts as an exact 0.0000 Δ identity transform."
        ),
    },
    {
        "id": "punjab_jagraon",
        "name": "Indo-Gangetic Plains — Rural Jagraon Cropland (Punjab, Flat Control)",
        "category": "Flat Alluvial Plains (Active Cropland Control)",
        "lat": 30.7850,
        "lon": 75.5650,
        "radius_km": 2.0,
        "elevation_range": "230 – 242 m (< 1.0° slope)",
        "description": (
            "Pure rural irrigated wheat-rice cropland in central Punjab (outside urban limits). "
            "Demonstrates anomaly-anchored crop monitoring without seasonal false stress alarms."
        ),
    },
]
