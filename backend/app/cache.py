"""Local disk caching for DEM tiles, processed analyses, and exportable GeoTIFF/CSV artifacts."""

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_CACHE_DIR = Path(
    os.environ.get(
        "TERRAPULSE_CACHE_DIR",
        str(Path(__file__).resolve().parent.parent / "data_cache"),
    )
)
MAX_CACHE_GB = float(os.environ.get("TERRAPULSE_MAX_CACHE_GB", "15.0"))


class DiskCache:
    """Simple, thread-safe file-based SSD cache for geospatial arrays and JSON payloads."""

    def __init__(self, base_dir: Path = DEFAULT_CACHE_DIR) -> None:
        self.base_dir = Path(base_dir)
        self.dem_dir = self.base_dir / "dem"
        self.analysis_dir = self.base_dir / "analyses"
        self.exports_dir = self.base_dir / "exports"
        for d in (self.dem_dir, self.analysis_dir, self.exports_dir):
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(payload: Dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:20]

    def get_json(self, key: str, max_age_seconds: int = 86400) -> Optional[Dict[str, Any]]:
        path = self.analysis_dir / f"{key}.json"
        if not path.exists():
            return None
        if (time.time() - path.stat().st_mtime) > max_age_seconds:
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def set_json(self, key: str, data: Dict[str, Any]) -> Path:
        path = self.analysis_dir / f"{key}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
        self._maybe_prune()
        return path

    def dem_path(self, key: str) -> Path:
        return self.dem_dir / f"{key}.npz"

    def export_dir_for(self, analysis_id: str) -> Path:
        d = self.exports_dir / analysis_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _maybe_prune(self) -> None:
        """Evict oldest cached files if cache exceeds MAX_CACHE_GB."""
        max_bytes = MAX_CACHE_GB * (1024 ** 3)
        files = [p for p in self.base_dir.rglob("*") if p.is_file()]
        total = sum(p.stat().st_size for p in files)
        if total <= max_bytes:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for p in files:
            try:
                sz = p.stat().st_size
                p.unlink(missing_ok=True)
                total -= sz
                if total <= max_bytes * 0.8:
                    break
            except OSError:
                continue


cache = DiskCache()
