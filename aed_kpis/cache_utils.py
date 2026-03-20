from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CacheReport:
    used_cache: bool
    out_path: str
    n_features: int


def load_or_build_geojson(
    *,
    out_path: Path,
    build_fn: Callable[[], dict[str, Any]],
    force_rebuild: bool = False,
) -> tuple[dict[str, Any], CacheReport]:
    """
    Patrón genérico de cache para GeoJSON FeatureCollections.

    Si el archivo existe y force_rebuild=False, lo carga desde disco.
    Si no existe o force_rebuild=True, llama a build_fn() para construirlo
    y lo guarda en disco para la próxima vez.

    Parámetros:
    - out_path:      ruta donde guardar/leer el GeoJSON.
    - build_fn:      función sin argumentos que devuelve el GeoJSON fresco.
    - force_rebuild: si True, ignora el cache y reconstruye siempre.
    """
    if out_path.exists() and not force_rebuild:
        with out_path.open("r", encoding="utf-8") as f:
            gj = json.load(f)
        n = len(gj.get("features", []))
        logger.debug("GeoJSON cache hit: %s (%d features)", out_path, n)
        return gj, CacheReport(used_cache=True, out_path=str(out_path), n_features=n)

    # Cache miss o force_rebuild
    out_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Building GeoJSON (no cache or force_rebuild=True): %s", out_path)

    gj = build_fn()

    with out_path.open("w", encoding="utf-8") as f:
        json.dump(gj, f, ensure_ascii=False)

    n = len(gj.get("features", []))
    return gj, CacheReport(used_cache=False, out_path=str(out_path), n_features=n)