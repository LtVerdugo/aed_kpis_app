# src/aed_kpis/bezirke.py
# CHANGED (2026-01-19): NEW - robust Bezirke loader (Overpass) + GeoJSON builder + disk cache

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, MultiLineString, Polygon, mapping
from shapely.ops import polygonize, unary_union

# Usamos la capa de Overpass centralizada en io.py.
# Esto elimina la duplicación de endpoints, retry y logging que existía aquí.
from aed_kpis.io import call_overpass, _resolve_hamburg_admin_relation_id


logger = logging.getLogger(__name__)


# CHANGED (2026-01-20): exact Bezirke names from the scan
BEZIRKE_NAMES = [
    "Altona",
    "Bergedorf",
    "Eimsbüttel",
    "Hamburg-Mitte",
    "Hamburg-Nord",
    "Harburg",
    "Wandsbek",
]

def build_bezirke_query_from_hamburg_relation(hh_relation_id: int) -> str:
    """
    CHANGED (2026-01-20): Build query constrained to Hamburg boundary relation -> area -> Bezirke.
    Avoids the 'Hamburg (Illinois/Missouri)' ambiguity completely.
    """
    # Regex of the 7 names
    name_regex = "^(" + "|".join(BEZIRKE_NAMES) + ")$"

    return f"""
    [out:json][timeout:300];
    relation({hh_relation_id});
    map_to_area->.hh;
    (
      relation(area.hh)["boundary"="administrative"]["admin_level"="9"]["name"~"{name_regex}"];
    );
    out body;
    >;
    out geom;
    """


def _ways_by_id(overpass: dict[str, Any]) -> dict[int, dict[str, Any]]:
    ways: dict[int, dict[str, Any]] = {}
    for e in overpass.get("elements", []) or []:
        if e.get("type") == "way" and isinstance(e.get("id"), int):
            ways[int(e["id"])] = e
    return ways


def _lines_from_way(way_el: dict[str, Any]) -> LineString | None:
    geom = way_el.get("geometry")
    if not geom or not isinstance(geom, list) or len(geom) < 2:
        return None
    coords = [(p["lon"], p["lat"]) for p in geom if "lon" in p and "lat" in p]
    if len(coords) < 2:
        return None
    return LineString(coords)


def _polygonize_relation(relation_el: dict[str, Any], ways: dict[int, dict[str, Any]]) -> Polygon | None:
    """
    CHANGED (2026-01-20): Build polygon from relation's OUTER member ways via polygonize.
    (Inner rings are ignored for MVP; usually fine for Bezirke boundaries.)
    """
    members = relation_el.get("members", []) or []
    outer_way_ids = [m["ref"] for m in members if m.get("type") == "way" and (m.get("role") in ("outer", ""))]
    lines: list[LineString] = []

    for wid in outer_way_ids:
        w = ways.get(int(wid))
        if not w:
            continue
        ls = _lines_from_way(w)
        if ls is not None:
            lines.append(ls)

    if not lines:
        return None

    mls = MultiLineString(lines)
    polys = list(polygonize(mls))
    if not polys:
        return None

    # union in case polygonize returns multiple parts
    uni = unary_union(polys)
    # unary_union may return Polygon or MultiPolygon; we accept only Polygon-like
    if isinstance(uni, Polygon):
        return uni
    # If MultiPolygon, we convert to one Polygon via union buffer(0) is risky; keep as is by taking hull-ish union
    # Better: return the union geometry as Polygon is not guaranteed; for folium GeoJson MultiPolygon is also ok.
    # We'll handle in geojson creation by mapping() directly.
    return uni  # type: ignore[return-value]


def overpass_bezirke_to_geojson(overpass: dict[str, Any]) -> dict[str, Any]:
    """
    CHANGED (2026-01-20): Convert Bezirke relations to GeoJSON FeatureCollection.
    """
    ways = _ways_by_id(overpass)

    feats: list[dict[str, Any]] = []
    for e in overpass.get("elements", []) or []:
        if e.get("type") != "relation":
            continue
        tags = e.get("tags", {}) or {}
        name = tags.get("name")
        admin_level = tags.get("admin_level")
        if str(admin_level) != "9":
            continue
        if name not in BEZIRKE_NAMES:
            continue

        geom = _polygonize_relation(e, ways)
        if geom is None:
            logger.warning("Could not polygonize Bezirk: %s (relation id=%s)", name, e.get("id"))
            continue

        feats.append(
            {
                "type": "Feature",
                "properties": {
                    "name": name,
                    "admin_level": 9,
                    "relation_id": e.get("id"),
                },
                "geometry": mapping(geom),
            }
        )

    return {"type": "FeatureCollection", "features": feats}


@dataclass
class BezirkeLoadReport:
    used_cache: bool
    out_path: Path
    n_features: int


def load_or_build_bezirke_geojson(
    project_root: Path,
    boundary_overpass: dict[str, Any],
    out_rel_path: str = "data/processed/hamburg_bezirke.geojson",
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], BezirkeLoadReport]:
    """
    CHANGED (2026-01-20): Disk cache loader/builder.
    - If file exists and has features -> load
    - If missing/empty OR force_rebuild -> fetch from Overpass (using Hamburg boundary relation) and write
    """
    out_path = project_root / out_rel_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force_rebuild:
        try:
            fc = json.loads(out_path.read_text(encoding="utf-8"))
            n = len((fc.get("features") or []))
            if n > 0:
                return fc, BezirkeLoadReport(used_cache=True, out_path=out_path, n_features=n)
            # CHANGED (2026-01-20): if cached file is empty, rebuild automatically
        except Exception:
            pass

    # _resolve_hamburg_admin_relation_id() ya maneja internamente los
    # fallbacks (ISO3166-2, wikidata, admin_level) con retry y logging.
    # Eliminamos _extract_relation_id_from_boundary_overpass() porque
    # era una aproximación frágil que fallaba cuando boundary_overpass
    # solo contenía ways (sin relation). La función de io.py es más robusta.
    hh_rel_id = _resolve_hamburg_admin_relation_id()
    q = build_bezirke_query_from_hamburg_relation(hh_rel_id)
    data = call_overpass(q)
    fc = overpass_bezirke_to_geojson(data)

    # write even if empty, but report it
    out_path.write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    n = len((fc.get("features") or []))

    return fc, BezirkeLoadReport(used_cache=False, out_path=out_path, n_features=n)
