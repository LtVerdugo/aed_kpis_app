from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aed_kpis.io import fetch_aeds_overpass, overpass_aeds_to_geojson
from aed_kpis.cache_utils import load_or_build_geojson, CacheReport


# Mantenemos el dataclass propio por compatibilidad con las apps que
# ya importan AedsCacheReport — no queremos romper ningún import existente.
@dataclass(frozen=True)
class AedsCacheReport(CacheReport):
    pass


def load_or_build_aeds_geojson(
    *,
    project_root: Path,
    out_rel_path: str,
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], AedsCacheReport]:
    gj, rep = load_or_build_geojson(
        out_path=project_root / out_rel_path,
        build_fn=lambda: overpass_aeds_to_geojson(fetch_aeds_overpass()),
        force_rebuild=force_rebuild,
    )
    return gj, AedsCacheReport(**vars(rep))