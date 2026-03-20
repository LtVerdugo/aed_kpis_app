from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Any
from shapely.geometry import LineString, MultiLineString, mapping
from shapely.ops import polygonize, unary_union

import requests

from .config import (
    EMERGENCY_LAYERS,
    OSM_AREA_NAME,
    OSM_AREA_ADMIN_LEVEL,   # CHANGED (2026-01-28)
    OSM_AREA_ISO3166_2,     # CHANGED (2026-01-28)
    OSM_AREA_WIKIDATA,      # CHANGED (2026-01-28)
    OSM_AREA_RELATION_ID,   # CHANGED (2026-01-28)
    OVERPASS_BACKOFF_BASE_S,
    OVERPASS_ENDPOINTS,
    OVERPASS_HTTP_TIMEOUT_S,
    OVERPASS_MAX_ENDPOINT_ATTEMPTS,
    OVERPASS_QUERY_TIMEOUT_S,
)
logger = logging.getLogger(__name__)


# CHANGED (2026-01-14): Own error to differentiate Overpass failures

@dataclass(frozen=True)
class OverpassError(RuntimeError):
    message: str
    last_endpoint: str | None = None
    last_status: int | None = None
    last_snippet: str | None = None

    def __str__(self) -> str:
        parts = [self.message]
        if self.last_endpoint:
            parts.append(f"endpoint={self.last_endpoint}")
        if self.last_status:
            parts.append(f"status={self.last_status}")
        if self.last_snippet:
            parts.append(f"snippet={self.last_snippet}")
        return " | ".join(parts)
    
# CHANGED (2026-01-14): typical list of retryable codes in APIs
_RETRYABLE_STATUS = {429, 502, 503, 504}


def call_overpass(query: str) -> dict[str, Any]:
    """
    CHANGED (January 14, 2026):
    - Rotate endpoints (shuffle) to avoid always connecting to the same one.
    - Retries per endpoint with backoff.
    - Logs: debug per endpoint; warning only if all fail.
    """
    endpoints = list(OVERPASS_ENDPOINTS)
    random.shuffle(endpoints)

    session = requests.Session()
    last_exc: Exception | None = None
    last_snippet: str | None = None
    last_status: int | None = None
    last_endpoint: str | None = None

    for endpoint in endpoints:
        last_endpoint = endpoint

        for attempt in range(1, OVERPASS_MAX_ENDPOINT_ATTEMPTS + 1):
            try:
                resp = session.post(
                    endpoint,
                    data={"data": query},
                    timeout=OVERPASS_HTTP_TIMEOUT_S,
                    headers={"User-Agent": "aed_python/1.0 (local project)"},
                )

                last_status = resp.status_code

                # si es retryable, esperamos y reintentamos o cambiamos de endpoint
                if resp.status_code in _RETRYABLE_STATUS:
                    last_snippet = (resp.text or "")[:300].replace("\n", " ")
                    # debug para no ensuciar consola si luego funciona con otro endpoint
                    logger.debug(
                        "Overpass endpoint retryable failure | endpoint=%s | attempt=%s/%s | status=%s",
                        endpoint,
                        attempt,
                        OVERPASS_MAX_ENDPOINT_ATTEMPTS,
                        resp.status_code,
                    )
                    time.sleep(OVERPASS_BACKOFF_BASE_S * attempt)
                    continue

                resp.raise_for_status()

                text = (resp.text or "").strip()
                if not text:
                    raise ValueError("Empty response body.")

                # intenta json con robustez
                try:
                    return resp.json()
                except json.JSONDecodeError:
                    # a veces Overpass devuelve HTML/texto
                    raise ValueError(f"Non-JSON response. First chars: {text[:120]}")

            except (requests.RequestException, ValueError) as e:
                last_exc = e
                # solo debug aquí; warning final si no hay forma
                logger.debug(
                    "Overpass endpoint failed | endpoint=%s | attempt=%s/%s | status=%s | error=%s",
                    endpoint,
                    attempt,
                    OVERPASS_MAX_ENDPOINT_ATTEMPTS,
                    last_status,
                    e,
                )
                # si el fallo no es retryable, no insistimos mucho en este endpoint
                time.sleep(OVERPASS_BACKOFF_BASE_S * attempt)

        # pasa al siguiente endpoint

    # warning final (ahora sí)
    logger.warning(
        "Overpass failed on all endpoints | last_endpoint=%s | last_status=%s | error=%s",
        last_endpoint,
        last_status,
        last_exc,
    )
    raise OverpassError(
        message="Overpass failed on all endpoints",
        last_endpoint=last_endpoint,
        last_status=last_status,
        last_snippet=last_snippet,
    )

# -------------------------------------------------------------------
# Overpass queries
# -------------------------------------------------------------------

def _resolve_hamburg_admin_relation_id() -> int:
    """
    CHANGED (2026-01-23): Resolve correct Hamburg (Germany) administrative relation id.
    Uses config disambiguation tags (Wikidata / ISO3166-2 / admin_level).
    """
    if OSM_AREA_RELATION_ID is not None:
        return int(OSM_AREA_RELATION_ID)

    # strict query first
    q1 = f"""
    [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
    relation
      ["boundary"="administrative"]
      ["name"="{OSM_AREA_NAME}"]
      ["admin_level"="{OSM_AREA_ADMIN_LEVEL}"]
      ["ISO3166-2"="{OSM_AREA_ISO3166_2}"];
    out tags;
    """
    r1 = call_overpass(q1)
    candidates = [el for el in (r1.get("elements") or []) if el.get("type") == "relation"]

    # fallback: try wikidata (often the most reliable)
    if not candidates:
        q2 = f"""
        [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
        relation
          ["boundary"="administrative"]
          ["wikidata"="{OSM_AREA_WIKIDATA}"];
        out tags;
        """
        r2 = call_overpass(q2)
        candidates = [el for el in (r2.get("elements") or []) if el.get("type") == "relation"]

    # last fallback: admin_level+name only (still better than area-by-name)
    if not candidates:
        q3 = f"""
        [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
        relation
          ["boundary"="administrative"]
          ["name"="{OSM_AREA_NAME}"]
          ["admin_level"="{OSM_AREA_ADMIN_LEVEL}"];
        out tags;
        """
        r3 = call_overpass(q3)
        candidates = [el for el in (r3.get("elements") or []) if el.get("type") == "relation"]

    if not candidates:
        raise ValueError("Could not resolve Hamburg (DE) administrative relation id (no candidates).")

    # if multiple candidates remain, prefer those with ISO3166-2 / wikidata
    def _score(el: dict[str, Any]) -> int:
        tags = el.get("tags") or {}
        s = 0
        if tags.get("admin_level") == str(OSM_AREA_ADMIN_LEVEL):
            s += 10
        if tags.get("ISO3166-2") == OSM_AREA_ISO3166_2:
            s += 100
        if tags.get("wikidata") == OSM_AREA_WIKIDATA:
            s += 90
        return s

    best = max(candidates, key=_score)
    return int(best["id"])

def fetch_aeds_overpass() -> dict[str, Any]:
    """
    CHANGED (2026-01-23): Use resolved Hamburg admin relation -> map_to_area.
    Avoid ambiguous Hamburg in other countries.
    """
    rel_id = _resolve_hamburg_admin_relation_id()

    query = f"""
    [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
    relation({rel_id});
    map_to_area->.a;
    (
        node["emergency"="defibrillator"](area.a);
    );
    out body;
    """
    return call_overpass(query)


def fetch_bezirke_overpass(
    bezirke_names: list[str],
    admin_level: str = "9",
    timeout_s: int = 180,    
) -> dict:
    """
    CHANGED (2026-01-19): Fetch Hamburg Bezirke from Overpass.
    Returns raw Overpass JSON (relations + ways + nodes).
    """
    # build a strict regex: ^(A|B|C)$
    name_regex = "^(" + "|".join([n.replace("(", "\\(").replace(")", "\\)") for n in bezirke_names]) + ")$"

    query = f"""
    [out:json][timeout:{int(timeout_s)}];
    area["name"="Hamburg"]["boundary"="administrative"]["admin_level"="8"]->.a;
    (
      relation(area.a)["boundary"="administrative"]["admin_level"="{admin_level}"]["name"~"{name_regex}"];
    );
    out body;
    >;
    out geom;
    """
    return call_overpass(query)


def fetch_emergency_services_overpass() -> dict[str, Any]:
    """
    CHANGED (2026-01-28): Use resolved Hamburg admin relation -> map_to_area.
    Avoid ambiguous Hamburg in other countries.
    """
    rel_id = _resolve_hamburg_admin_relation_id()

    layer_lines = "\n".join(
        [f' nwr["{layer.tag_key}"="{layer.tag_value}"](area.a);' for layer in EMERGENCY_LAYERS]
    )

    query = f"""
    [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
    relation({rel_id});
    map_to_area->.a;
    (
    {layer_lines}
    );
    out center tags;
    """
    return call_overpass(query)



def fetch_hamburg_boundary_overpass() -> dict[str, Any]:
    """
    CHANGED (2026-01-28): Fetch Hamburg boundary using resolved Hamburg admin relation id.
    Returns relation + members with geometry (ways), converter will keep only ways.
    """
    rel_id = _resolve_hamburg_admin_relation_id()

    query = f"""
    [out:json][timeout:{OVERPASS_QUERY_TIMEOUT_S}];
    relation({rel_id});
    (._;>;);
    out geom;
    """
    return call_overpass(query)

# -------------------------------------------------------------------
# Converters (Overpass -> GeoJSON)
# -------------------------------------------------------------------


def overpass_aeds_to_geojson(overpass_json: dict[str, Any]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []

    for el in overpass_json.get("elements", []):
        if el.get("type") != "node":
            continue

        lat = el.get("lat")
        lon = el.get("lon")
        if lat is None or lon is None:
            continue

        tags = el.get("tags", {}) or {}
        props = dict(tags)
        props["id"] = el.get("id")

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )

    return {"type": "FeatureCollection", "features": features}

def overpass_bezirke_to_geojson(overpass_json: dict) -> dict:
    """
    CHANGED (2026-01-19): Convert Overpass JSON (relations + ways) into a GeoJSON FeatureCollection
    of Bezirke polygons (EPSG:4326).
    """
    elements = overpass_json.get("elements", []) or []

    # index ways by id -> list[(lon,lat), ...]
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

    features = []

    for el in elements:
        if el.get("type") != "relation":
            continue

        tags = el.get("tags", {}) or {}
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

            # CHANGED (2026-01-19): separate outer/inner for multipolygons
            if role == "inner":
                inner_lines.append(ls)
            else:
                # treat "", "outer", etc. as outer
                outer_lines.append(ls)

        if not outer_lines:
            continue

        # polygonize outer rings
        outer_ml = MultiLineString(outer_lines)
        outer_polys = list(polygonize(outer_ml))
        if not outer_polys:
            continue
        outer_geom = unary_union(outer_polys)

        # subtract holes if any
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

        # small fix for validity
        try:
            geom_final = geom_final.buffer(0)
        except Exception:
            pass

        if geom_final.is_empty:
            continue

        features.append(
            {
                "type": "Feature",
                "properties": {
                    "name": name,
                    "osm_id": el.get("id"),
                    "admin_level": tags.get("admin_level"),
                },
                "geometry": mapping(geom_final),
            }
        )

    return {"type": "FeatureCollection", "features": features}


def overpass_emergency_to_geojson(overpass_json: dict[str, Any]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []

    for el in overpass_json.get("elements", []):
        tags = el.get("tags", {}) or {}

        lat = el.get("lat") or (el.get("center", {}) or {}).get("lat")
        lon = el.get("lon") or (el.get("center", {}) or {}).get("lon")
        if lat is None or lon is None:
            continue

        props = dict(tags)
        props["id"] = el.get("id")
        props["osm_type"] = el.get("type")

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )

    return {"type": "FeatureCollection", "features": features}


def overpass_boundary_to_geojson(overpass_json: dict[str, Any]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []

    for el in overpass_json.get("elements", []):
        if el.get("type") != "way":
            continue

        geometry = el.get("geometry", [])
        if not geometry or len(geometry) < 2:
            continue

        coords = [(pt["lon"], pt["lat"]) for pt in geometry]
        tags = el.get("tags", {}) or {}
        props = dict(tags)
        props["id"] = el.get("id")

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": props,
            }
        )

    return {"type": "FeatureCollection", "features": features}
