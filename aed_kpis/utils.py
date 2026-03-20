from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Iterable


def setup_logging(level: int = logging.INFO) -> None:
    """
    Configura logging básico. En Streamlit puede ejecutarse varias veces;
    esta función evita duplicar handlers.
    """
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level)
        return

    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )


def find_project_root(start: Path | None = None, markers: Iterable[str] = ("pyproject.toml", "README.md", ".git")) -> Path:
    """
    Busca hacia arriba desde 'start' hasta encontrar un marcador.
    Si no encuentra, devuelve el directorio donde está 'start' (o cwd).
    """
    if start is None:
        start = Path.cwd()

    start = start.resolve()
    for parent in [start, *start.parents]:
        for m in markers:
            if (parent / m).exists():
                return parent
    return start


def read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def meters_to_deg_lat(m: float) -> float:
    return m / 111_320.0


def meters_to_deg_lon(m: float, lat_deg: float) -> float:
    return m / (111_320.0 * math.cos(math.radians(lat_deg)) + 1e-9)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Distancia de gran círculo entre (lat, lon) en metros.
    Aproximación esférica.
    """
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)

    a = (math.sin(dphi / 2) ** 2) + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return r * c
