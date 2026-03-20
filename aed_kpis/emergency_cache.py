from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aed_kpis.io import fetch_emergency_services_overpass, overpass_emergency_to_geojson
from aed_kpis.cache_utils import load_or_build_geojson, CacheReport


@dataclass(frozen=True)
class EmergencyCacheReport(CacheReport):
    pass


def load_or_build_emergency_geojson(
    *,
    project_root: Path,
    out_rel_path: str,
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], EmergencyCacheReport]:
    gj, rep = load_or_build_geojson(
        out_path=project_root / out_rel_path,
        build_fn=lambda: overpass_emergency_to_geojson(fetch_emergency_services_overpass()),
        force_rebuild=force_rebuild,
    )
    return gj, EmergencyCacheReport(**vars(rep))