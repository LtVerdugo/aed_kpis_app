from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, MultiLineString, mapping
from shapely.ops import polygonize, unary_union

from aed_kpis.io import call_overpass, _resolve_hamburg_admin_relation_id  # internal helper (OK dentro del paquete)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StadtteileLoadReport:
    used_cache: bool
    out_path: Path
    n_features: int


def fetch_stadtteile_overpass(*, admin_level: str = "10", timeout_s: int = 300) -> dict[str, Any]:
    """
    Stadtteile (Hamburg) como relations boundary=administrative admin_level=10.
    """
    rel_id = _resolve_hamburg_admin_relation_id()

    query = f"""
    [out:json][timeout:{int(timeout_s)}];
    relation({rel_id});
    map_to_area->.hh;
    (
      relation(area.hh)["boundary"="administrative"]["admin_level"="{admin_level}"];
    );
    out body;
    >;
    out geom;
    """
    return call_overpass(query)


def overpass_stadtteile_to_geojson(overpass_json: dict[str, Any], *, admin_level: str = "10") -> dict[str, Any]:
    """
    Convierte relations (stadtteile) + ways a FeatureCollection de polígonos.
    Maneja outer/inner.
    """
    elements = overpass_json.get("elements", []) or []

    # ways_by_id
    ways_by_id: dict[int, list[tuple[float, float]]] = {}
    for el in elements:
        if el.get("type") != "way":
            continue
        wid = el.get("id")
        geom = el.get("geometry")
        if wid is None or not geom:
            continue
        coords = [(float(p["lon"]), float(p["lat"])) for p in geom if "lon" in p and "lat" in p]
        if len(coords) >= 2:
            ways_by_id[int(wid)] = coords

    feats: list[dict[str, Any]] = []

    for el in elements:
        if el.get("type") != "relation":
            continue

        tags = el.get("tags", {}) or {}
        if str(tags.get("admin_level")) != str(admin_level):
            continue

        name = tags.get("name")
        if not name:
            continue

        members = el.get("members", []) or []
        outer_lines = []
        inner_lines = []

        for mem in members:
            if mem.get("type") != "way":
                continue
            ref = mem.get("ref")
            if ref is None:
                continue
            coords = ways_by_id.get(int(ref))
            if not coords or len(coords) < 2:
                continue

            role = (mem.get("role") or "").strip().lower()
            ls = LineString(coords)

            if role == "inner":
                inner_lines.append(ls)
            else:
                outer_lines.append(ls)

        if not outer_lines:
            continue

        outer_ml = MultiLineString(outer_lines)
        outer_polys = list(polygonize(outer_ml))
        if not outer_polys:
            continue
        outer_geom = unary_union(outer_polys)

        if inner_lines:
            inner_ml = MultiLineString(inner_lines)
            inner_polys = list(polygonize(inner_ml))
            if inner_polys:
                inner_geom = unary_union(inner_polys)
                geom_final = outer_geom.difference(inner_geom)
            else:
                geom_final = outer_geom
        else:
            geom_final = outer_geom

        try:
            geom_final = geom_final.buffer(0)
        except Exception:
            pass

        if geom_final.is_empty:
            continue

        feats.append(
            {
                "type": "Feature",
                "properties": {
                    "name": str(name),
                    "admin_level": int(admin_level),
                    "relation_id": el.get("id"),
                },
                "geometry": mapping(geom_final),
            }
        )

    return {"type": "FeatureCollection", "features": feats}


def load_or_build_stadtteile_geojson(
    *,
    project_root: Path,
    out_rel_path: str,
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], StadtteileLoadReport]:
    """
    Disk cache Stadtteile.
    """
    out_path = project_root / out_rel_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force_rebuild:
        try:
            fc = json.loads(out_path.read_text(encoding="utf-8"))
            n = len(fc.get("features") or [])
            if n > 0:
                return fc, StadtteileLoadReport(True, out_path, n)
        except Exception:
            pass

    raw = fetch_stadtteile_overpass(admin_level="10", timeout_s=300)
    fc = overpass_stadtteile_to_geojson(raw, admin_level="10")

    out_path.write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    n = len(fc.get("features") or [])
    return fc, StadtteileLoadReport(False, out_path, n)
