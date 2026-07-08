from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from shapely.geometry import shape, mapping

from aed_kpis.cache_utils import load_or_build_geojson, CacheReport


# OGC API Features — Hamburg official dataset
_OAF_BASE = "https://api.hamburg.de/datasets/v1/drohnenflugverbotszonen"
_POLYGON_COLLECTIONS: tuple[str, ...] = (
    "puffer1500flugplatz",
    "puffer1500mhubschrauberlandepkrankenh",
)


@dataclass(frozen=True)
class DroneNoFlyCacheReport(CacheReport):
    pass


def _fetch_collection_items(
    session: requests.Session,
    collection: str,
    *,
    limit: int = 10000,
    timeout: int = 60,
) -> list[dict[str, Any]]:
    """
    Descarga los items GeoJSON de una colección OGC API Features
    y devuelve su lista de features.
    """
    url = f"{_OAF_BASE}/collections/{collection}/items"
    resp = session.get(
        url,
        params={"f": "json", "limit": limit},
        timeout=timeout,
    )
    resp.raise_for_status()

    data = resp.json()
    features = data.get("features") or []
    return features


def _build_drone_no_fly_geojson() -> dict[str, Any]:
    """
    Construye un único FeatureCollection uniendo las dos colecciones
    poligonales del dataset oficial:
      - puffer1500flugplatz
      - puffer1500mhubschrauberlandepkrankenh

    Filtra para conservar solo Polygon / MultiPolygon y añade
    la propiedad 'source_collection' a cada feature.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": "aed_kpis/1.0 (local project)"})

    out_features: list[dict[str, Any]] = []

    for collection in _POLYGON_COLLECTIONS:
        raw_features = _fetch_collection_items(session, collection)

        for feat in raw_features:
            geom = feat.get("geometry")
            if not geom:
                continue

            geom_type = geom.get("type")
            if geom_type not in {"Polygon", "MultiPolygon"}:
                continue

            try:
                shp = shape(geom)
            except Exception:
                continue

            if shp.is_empty:
                continue

            if not shp.is_valid:
                try:
                    shp = shp.buffer(0)
                except Exception:
                    continue

            if shp.is_empty:
                continue

            props = dict(feat.get("properties") or {})
            props["source_collection"] = collection

            out_features.append(
                {
                    "type": "Feature",
                    "properties": props,
                    "geometry": mapping(shp),
                }
            )

    return {
        "type": "FeatureCollection",
        "features": out_features,
    }


def load_or_build_drone_no_fly_geojson(
    *,
    project_root: Path,
    out_rel_path: str,
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], DroneNoFlyCacheReport]:
    gj, rep = load_or_build_geojson(
        out_path=project_root / out_rel_path,
        build_fn=_build_drone_no_fly_geojson,
        force_rebuild=force_rebuild,
    )
    return gj, DroneNoFlyCacheReport(**vars(rep))