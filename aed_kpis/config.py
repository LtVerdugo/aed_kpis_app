from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final


@dataclass(frozen=True)
class EmergencyLayer:
    key: str
    label: str
    tag_key: str
    tag_value: str
    folium_icon: str
    folium_color: str


# -----------------------------
# App / Map settings
# -----------------------------
HAMBURG_CENTER: Final[tuple[float, float]] = (53.5511, 9.9937)
DEFAULT_ZOOM: Final[int] = 12

# -----------------------------
# Model parameters
# -----------------------------
WALK_SPEED_M_S: Final[float] = 1.7
ISOCHRONE_TIME_S: Final[int] = 120  # 2 min (one-way)
INDOOR_PENALTY_S: Final[int] = 20

COVERAGE_T_GREEN_S: Final[int] = 120
COVERAGE_T_YELLOW_S: Final[int] = 240

GRID_STEP_M: Final[int] = 204

# -----------------------------
# Overpass
# -----------------------------

OSM_AREA_NAME: Final[str] = "Hamburg"

# CHANGED (2026-01-28): Disambiguation for Hamburg (Germany) in Overpass
OSM_AREA_ADMIN_LEVEL = "4"          # Hamburg city-state
OSM_AREA_ISO3166_2 = "DE-HH"
OSM_AREA_WIKIDATA = "Q1055"

# Optional override: if you ever want to pin the exact relation id to skip resolving
OSM_AREA_RELATION_ID: int | None = None
 

OVERPASS_ENDPOINTS: Final[tuple[str, ...]] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
)

# CHANGED (2026-01-14): controlled timeouts and retries
OVERPASS_HTTP_TIMEOUT_S: Final[int] = 180          # timeout de requests (cliente)
OVERPASS_QUERY_TIMEOUT_S: Final[int] = 120         # timeout interno de Overpass (en la query)
OVERPASS_MAX_ENDPOINT_ATTEMPTS: Final[int] = 2     # intentos por endpoint
OVERPASS_BACKOFF_BASE_S: Final[float] = 2.0

# CHANGED (2026-01-14): cache TTL for Streamlit (remains unchanged)
CACHE_TTL_S: Final[int] = 3600

# -----------------------------
# OSM layers
# -----------------------------
EMERGENCY_LAYERS: Final[tuple[EmergencyLayer, ...]] = (
    EmergencyLayer("fire_stations", "Fire stations", "amenity", "fire_station", "fire", "darkred"),
    EmergencyLayer("police", "Police stations", "amenity", "police", "shield", "blue"),
    EmergencyLayer("hospital", "Hospitals", "amenity", "hospital", "plus-square", "green"),
    EmergencyLayer("clinic", "Ambulance stations", "emergency", "ambulance_station", "ambulance", "red"),
)

# -------------------------------------------------------------------
# Local network asset (Step 2)
# -------------------------------------------------------------------
# CHANGED (2026-01-14): relative paths (the parquet is outside Git, but inside the local project)

NETWORK_PARQUET_REL_PATH: Final[Path] = Path("data/raw/network/hh_network_raw.parquet")
WALK_GRAPH_CACHE_REL_PATH: Final[Path] = Path("data/interim/walk_graph.pkl")

# CHANGED (2026-01-23): method-aware cache paths
NETWORK_ISO_ALLOWED_METHODS: Final[tuple[str,...]] = ("buffer", "convex_hull")

def network_isochrones_cache_rel_path(method: str) -> Path:
    """
    CHANGED (2026-01-23):
    Returns the relative cache path for a given isochrone polygon method.
    Keeps caches separated to enable easy visual comparison without recomputation.
    """
    m = (method or "buffer").strip().lower()
    if m not in NETWORK_ISO_ALLOWED_METHODS:
        m="buffer"
    return Path("data") / "processed" / f"network_isochrones_2_4min__{m}.parquet"

# CHANGED (2026-01-23): backward-compatible default path (buffer)
NETWORK_ISOCHRONES_PARQUET_REL_PATH : Final[Path] = network_isochrones_cache_rel_path("buffer")

# CHANGED (2026-01-19): bandas “fijas” para el demo
NETWORK_ISO_BANDS_S: list[tuple[str, int]] = [
    ("2min", 120),
    ("4min", 240),
]

# CHANGED (2026-01-19): buffer fijo (antes era slider)
NETWORK_ISO_BUFFER_M: float = 10.0

# CHANGED (2026-01-22): method flags for "pretty" network isochrones (safe defaults)
# Keep default as "buffer" to avoid changing current behaviour
# Enable "convex hull" only when we are ready
NETWORK_ISO_METHOD: Final[str] = "buffer" # Allowed: "buffer" | "convex_hull"
NETWORK_ISO_APPLY_WATER_CLIP: Final[bool] = False # Apply water clipping in post-procession

# CHANGED (2026-01-22): disk cache for the Hamburg "water-map" (union geometry, GeoJSON)
WATER_UNION_CACHE_REL_PATH: Final[Path] = Path("data/processed/hamburg_water_union.geojson")


# CHANGED (2026-01-19): Hamburg districts (Bezirke) layer (auto-load + disk cache)
BEZIRKE_ADMIN_LEVEL = "9"  # Germany: Bezirke typically admin_level=9
BEZIRKE_NAMES = [
    "Altona",
    "Bergedorf",
    "Eimsbüttel",
    "Hamburg-Mitte",
    "Hamburg-Nord",
    "Harburg",
    "Wandsbek",
]
BEZIRKE_CACHE_REL_PATH = "data/processed/hamburg_bezirke.geojson"  # disk cache

# CHANGED (2026-01-27): Water mask disk cache (OSM water polygons for later clipping/validation)
WATER_MASK_CACHE_REL_PATH: Final[Path] = Path("data/processed/hamburg_water_mask.geojson")

# CHANGED (2026-01-29): disk cache for Hamburg boundary
HAMBURG_BOUNDARY_GEOJSON_CACHE_REL_PATH = "data/processed/hamburg_boundary.geojson"

# CHANGED (2026-01-29): emergency services GeoJSON disk cache
EMERGENCY_GEOJSON_CACHE_REL_PATH = "data/processed/hamburg_emergency_services.geojson"

# CHANGED (2026-02-10):
STADTTEILE_CACHE_REL_PATH = "data/processed/hamburg_stadtteile.geojson"

# CHANGED (2026-02-10):
AEDS_GEOJSON_CACHE_REL_PATH = "data/processed/hamburg_aeds.geojson"

# CHANGED (2026-02-20): Population data per Stadtteil (Hamburg official API)
POPULATION_CACHE_REL_PATH: Final[Path] = Path("data/processed/hamburg_population_stadtteile.parquet")

# CHANGED (2026-03-30): Drone no-fly zones cache (Hamburg official dataset)
DRONE_NO_FLY_CACHE_REL_PATH: Final[Path] = Path("data/processed/hamburg_drone_no_fly.geojson")

# CHANGED (2026-04-30):
SOZIALMONITORING_TARGET_YEAR: Final[int] = 2025
SOZIALMONITORING_CACHE_REL_PATH: Final[Path] = Path("data/processed/hamburg_sozialmonitoring.parquet")
