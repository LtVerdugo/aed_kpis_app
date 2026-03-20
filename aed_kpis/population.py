"""
population.py
=============
Descarga, normaliza y mapea la población oficial por Stadtteil de Hamburgo
desde la OGC API Features del Open Data Portal de Hamburg.

Problema clave que resuelve:
  OSM tiene 104 Stadtteile pero la estadística oficial tiene ~99
  porque algunos están "fusionados" (ej: "Kleiner Grasbrook und Steinwerder").
  Solución: detectar fusionados y repartir su población por área geométrica.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import requests

logger = logging.getLogger(__name__)

# --- API Hamburg Open Data ---
_BASE = "https://api.hamburg.de/datasets/v1/regionalstatistische_daten_stadtteile"
_COLLECTION = "regionalstatistische_daten_stadtteile"
_ITEMS_URL = f"{_BASE}/collections/{_COLLECTION}/items"
_TARGET_YEAR: int = 2024

# ---------------------------------------------------------------------------
# Fusionados HARDCODED
# Clave: nombre EXACTO como viene en el campo "stadtteil" de la API
# Valor: lista de nombres OSM individuales que corresponden
#
# MUY IMPORTANTE: usamos "Kl. Grasbrook" (como dice la API),
# NO "Kleiner Grasbrook" (que sería el nombre completo en OSM).
# El matching contra OSM lo resolvemos en MANUAL_NAME_MAP más abajo.
# ---------------------------------------------------------------------------
MERGED_STADTTEILE: dict[str, list[str]] = {
    "Steinwerder/Kl. Grasbrook": ["Steinwerder", "Kleiner Grasbrook"],
    "Waltershof/Finkenwerder":   ["Waltershof", "Finkenwerder"],
    "Neuland/Gut Moor":          ["Neuland", "Gut Moor"],
    "Moorburg/Altenwerder":      ["Moorburg", "Altenwerder"],
}

# Mapeos manuales: nombre OSM → nombre exacto en la API
# Necesario cuando los nombres difieren entre OSM y las estadísticas oficiales
MANUAL_NAME_MAP: dict[str, str] = {
    "Altstadt": "Hamburg-Altstadt",  # OSM usa nombre corto, API usa nombre completo
}

# ---------------------------------------------------------------------------
# Columnas que extraemos de la API y cómo las renombramos en nuestro modelo
# Formato: (nombre_en_api, alias_en_nuestro_df)
# ---------------------------------------------------------------------------
_COLUMN_MAP: list[tuple[str, str]] = [
    # Identificación
    ("stadtteil_nr",         "stadtteil_nr"),
    ("stadtteil",            "api_name"),
    ("bezirk_nr",            "bezirk_nr"),
    ("bezirk",               "api_bezirk"),
    ("jahr",                 "year"),

    # Población total y género
    ("bev_insgesamt",        "population"),       # total — columna principal
    ("bev_maennlich",        "pop_male"),          # hombres
    ("bev_weiblich",         "pop_female"),        # mujeres

    # Grupos de edad (valores absolutos)
    ("bev_u6",               "pop_under6"),        # < 6 años
    ("bev_u18",              "pop_under18"),       # < 18 años
    ("bev_21_bis_44",        "pop_21_44"),         # 21–44 años
    ("bev_45_bis_64",        "pop_45_64"),         # 45–64 años
    ("bev_ab65",             "pop_65plus"),        # 65+ años (clave para AED)

    # Grupos de edad (porcentajes — NO se reparten en fusionados, se copian)
    ("bev_u18_proz",         "pop_under18_pct"),
    ("bev_ab65_proz",        "pop_65plus_pct"),   # % mayores 65 — indicador AED

    # Densidad: la API da hab/ha → multiplicamos ×100 para tener hab/km²
    # (1 ha = 0.01 km²  →  hab/ha × 100 = hab/km²)
    ("flaeche_einw_pro_ha",  "pop_density_km2"),
]


@dataclass(frozen=True)
class PopulationLoadReport:
    used_cache: bool
    out_path: str
    n_rows: int          # filas en la tabla final (una por OSM Stadtteil)
    n_merged_split: int  # cuántos fusionados se repartieron por área


# ---------------------------------------------------------------------------
# Helpers de normalización de nombres
# ---------------------------------------------------------------------------

def _normalize_name(s: str) -> str:
    """
    Normaliza un nombre de Stadtteil para comparación robusta:
      - quita tildes/diéresis
      - pasa a minúsculas
      - colapsa espacios
    Importante: NO elimina los guiones (ej: "Horn-Lehe") ni las letras alemanas (ß→ss).
    """
    # Normalización Unicode: descompone caracteres con diacríticos
    s = unicodedata.normalize("NFC", s).strip()
    # ß → ss para comparación
    s = s.replace("ß", "ss")
    s = s.lower()
    # Colapsa espacios múltiples
    s = re.sub(r"\s+", " ", s)
    return s


def _name_key(s: str) -> str:
    """Clave de lookup: normalización + quitar todo lo que no sea alfanumérico."""
    return re.sub(r"[^a-z0-9]", "", _normalize_name(s))


# ---------------------------------------------------------------------------
# Descarga de la API
# ---------------------------------------------------------------------------

def _fetch_all_pages(
    year: int = _TARGET_YEAR,
    timeout: int = 60,
    page_size: int = 100,
) -> list[dict[str, Any]]:
    """
    Descarga todas las features de la API con paginación OGC (offset/limit)
    y filtra en Python las que corresponden a 'year'.

    Por qué filtramos en Python y no en la API:
      - La API Hamburg OGC puede o no soportar CQL2 (filtros en query string).
      - El enfoque más seguro y portable es descargar todo y filtrar en memoria.
      - El dataset completo es pequeño (~500-1000 filas para todos los años),
        así que el overhead de red es mínimo.

    Devuelve lista de dicts de properties (sin geometría), solo del año indicado.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": "aed_kpis/1.0 (local project)"})

    all_rows: list[dict[str, Any]] = []
    offset = 0
    year_field: str | None = None  # nombre real del campo año en la API

    # ── Descarga paginada ──────────────────────────────────────────────────
    while True:
        params: dict[str, Any] = {
            "f":      "json",
            "limit":  page_size,
            "offset": offset,
        }

        try:
            r = session.get(_ITEMS_URL, params=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            raise RuntimeError(
                f"Error descargando desde Hamburg API "
                f"(offset={offset}): {exc}\nURL: {_ITEMS_URL}"
            ) from exc

        features = data.get("features") or []
        if not features:
            break  # sin más datos → fin de la paginación

        # Extraer solo las properties (descartamos geometría, no la necesitamos)
        rows = [f.get("properties") or {} for f in features]

        # Detectar el nombre del campo año en la primera página
        # (puede ser "jahr", "JAHR" o "Jahr" dependiendo de la versión de la API)
        if year_field is None and rows:
            for candidate in ("jahr", "JAHR", "Jahr"):
                if candidate in rows[0]:
                    year_field = candidate
                    logger.info(
                        "Campo año detectado en la API: '%s'", year_field
                    )
                    break
            if year_field is None:
                logger.warning(
                    "No se encontró campo de año en las properties. "
                    "Se devolverán TODAS las features sin filtrar por año. "
                    "Keys disponibles: %s",
                    list(rows[0].keys()),
                )

        all_rows.extend(rows)

        logger.debug(
            "Página descargada: offset=%d, features=%d, total acumulado=%d",
            offset, len(features), len(all_rows),
        )

        # OGC: si la respuesta trae menos que page_size → última página
        if len(features) < page_size:
            break

        offset += page_size

    logger.info(
        "Descarga completa: %d features totales (todos los años).",
        len(all_rows),
    )

    # ── Filtro por año en Python ───────────────────────────────────────────
    if year_field is None:
        # No encontramos campo año → devolvemos todo con advertencia
        logger.warning(
            "Devolviendo %d features SIN filtrar por año %d. "
            "Revisa la estructura de la API.",
            len(all_rows), year,
        )
        return all_rows

    year_str = str(year)
    filtered = [
        row for row in all_rows
        # str(val).startswith() cubre: int 2024, float 2024.0, str "2024-01-01"
        if str(row.get(year_field, "")).startswith(year_str)
    ]

    logger.info(
        "Filtrado por %s=%d: %d features (de %d totales).",
        year_field, year, len(filtered), len(all_rows),
    )

    if not filtered:
        raise RuntimeError(
            f"No se encontraron features para {year_field}={year}. "
            f"Años disponibles en el dataset: "
            f"{sorted({str(r.get(year_field)) for r in all_rows})}. "
            f"Cambia _TARGET_YEAR si es necesario."
        )

    return filtered

def _split_population_by_area(
    merged_pop: float,
    sub_names: list[str],
    osm_areas: dict[str, float],  # name → area_km2 (de la tabla KPI)
) -> dict[str, float]:
    """
    Reparte la población de un fusionado entre sus partes
    en proporción al área geométrica de cada parte.
    Si no se tienen áreas, reparte equitativamente.
    """
    areas = {n: osm_areas.get(n, 0.0) for n in sub_names}
    total_area = sum(areas.values())

    if total_area <= 0:
        # Fallback: reparto igualitario
        equal = merged_pop / max(len(sub_names), 1)
        return {n: equal for n in sub_names}

    return {n: merged_pop * (a / total_area) for n, a in areas.items()}


# ---------------------------------------------------------------------------
# Función principal de construcción
# ---------------------------------------------------------------------------

def build_population_df(
    osm_stadtteile_names: list[str],
    osm_areas_km2: dict[str, float] | None = None,
    year: int = _TARGET_YEAR,
    timeout: int = 60,
) -> tuple[pd.DataFrame, int]:
    """
    Construye un DataFrame con una fila por cada Stadtteil OSM (los 104),
    con datos demográficos del año 2024.

    Flujo:
      1. Descarga los 99 registros de la API (filtrados a 2024)
      2. Extrae solo las columnas de _COLUMN_MAP
      3. Para los 95 Stadtteile normales: match directo por nombre
      4. Para los 4 fusionados: reparte sus valores por área OSM
      5. Los que no tengan match quedan con NaN y se loguean

    Devuelve:
      - df:             una fila por OSM Stadtteil, columnas de _COLUMN_MAP
      - n_merged_split: cuántos fusionados se repartieron (debería ser 4)
    """
    osm_areas: dict[str, float] = osm_areas_km2 or {}

    # ------------------------------------------------------------------
    # 1) Descargar los 99 registros de 2024
    # ------------------------------------------------------------------
    rows = _fetch_all_pages(year=year, timeout=timeout)
    if not rows:
        raise RuntimeError("La API no devolvió datos para 2024.")

    # ------------------------------------------------------------------
    # 2) Extraer solo las columnas que nos interesan (_COLUMN_MAP)
    #    y construir un dict {api_name → {alias: valor}}
    #
    #    api_name es el nombre tal como viene en la API,
    #    ej: "Steinwerder/Kl. Grasbrook", "Hamburg-Altstadt", etc.
    # ------------------------------------------------------------------
    api_data: dict[str, dict[str, Any]] = {}

    for row in rows:
        # El nombre viene en el campo "stadtteil" de la API
        api_name = str(row.get("stadtteil", "")).strip()
        if not api_name:
            continue

        # Extraer solo las columnas de _COLUMN_MAP renombrándolas al alias
        extracted: dict[str, Any] = {}
        for api_col, alias in _COLUMN_MAP:
            val = row.get(api_col)
            # Convertir a float las columnas numéricas (pueden venir como string)
            if alias not in ("stadtteil_nr", "api_name", "api_bezirk", "year"):
                val = pd.to_numeric(val, errors="coerce")
            extracted[alias] = val

        # Conversión densidad: hab/ha → hab/km²  (×100)
        if "pop_density_km2" in extracted and pd.notna(extracted["pop_density_km2"]):
            extracted["pop_density_km2"] = extracted["pop_density_km2"] * 100.0

        api_data[api_name] = extracted

    logger.info("API: %d registros procesados para 2024.", len(api_data))

    # ------------------------------------------------------------------
    # 3) Construir lookup por clave normalizada para el match con OSM
    #    Clave: _name_key(api_name) → strips espacios, minúsculas, etc.
    # ------------------------------------------------------------------
    api_lookup: dict[str, str] = {
        _name_key(api_name): api_name
        for api_name in api_data
    }

    # ------------------------------------------------------------------
    # 4) Saber qué OSM Stadtteile son "parte" de un fusionado
    #    para no intentar matchearlos directamente
    # ------------------------------------------------------------------
    osm_in_merged: set[str] = {
        osm_name
        for parts in MERGED_STADTTEILE.values()
        for osm_name in parts
    }

    # ------------------------------------------------------------------
    # 5) Procesar cada OSM Stadtteil
    # ------------------------------------------------------------------
    result_rows: list[dict[str, Any]] = []
    matched_osm: set[str] = set()
    n_merged_split = 0

    for osm_name in osm_stadtteile_names:

        # ── Caso A: es parte de un fusionado → se procesa aparte (paso 6)
        if osm_name in osm_in_merged:
            continue

        # ── Caso B: match directo por nombre normalizado
        # Primero consultar MANUAL_NAME_MAP por si el nombre OSM difiere de la API
        api_name_to_lookup = MANUAL_NAME_MAP.get(osm_name, osm_name)
        api_name = api_lookup.get(_name_key(api_name_to_lookup))

        if api_name is not None:
            row_out = dict(api_data[api_name])  # copia para no mutar
            row_out["stadtteil"] = osm_name     # nombre OSM (clave de unión)
            row_out["population_source"] = "api_direct"
            result_rows.append(row_out)
            matched_osm.add(osm_name)
        else:
            # Sin match — se reporta al final
            pass

    # ------------------------------------------------------------------
    # 6) Procesar los 4 fusionados: buscar su fila en la API y repartir
    # ------------------------------------------------------------------
    for api_merged_name, osm_parts in MERGED_STADTTEILE.items():

        # Buscar la fila del fusionado en api_data
        api_name_found = api_lookup.get(_name_key(api_merged_name))

        if api_name_found is None:
            logger.warning(
                "Fusionado '%s' no encontrado en la API. "
                "Sus partes quedarán sin datos de población.",
                api_merged_name,
            )
            # Añadir filas vacías para no romper el merge posterior
            for osm_name in osm_parts:
                if osm_name in osm_stadtteile_names:
                    result_rows.append({
                        "stadtteil": osm_name,
                        "population_source": f"no_match_merged:{api_merged_name}",
                    })
                    matched_osm.add(osm_name)
            continue

        merged_row = api_data[api_name_found]

        # Repartir cada columna numérica proporcionalmente al área OSM
        # Las columnas de porcentaje (pct) y densidad NO se reparten — se copian
        pct_or_ratio_cols = {
            alias for _, alias in _COLUMN_MAP
            if alias.endswith("_pct")
            or alias in ("pop_density_km2", "stadtteil_nr", "api_name",
                         "api_bezirk", "year")
        }

        # Calcular pesos de área para el reparto
        areas = {n: osm_areas.get(n, 0.0) for n in osm_parts}
        total_area = sum(areas.values())

        if total_area <= 0:
            # Sin áreas: reparto igualitario
            weights = {n: 1.0 / len(osm_parts) for n in osm_parts}
            logger.warning(
                "Áreas OSM no disponibles para '%s'. Reparto igualitario.",
                api_merged_name,
            )
        else:
            weights = {n: areas[n] / total_area for n in osm_parts}

        n_merged_split += 1

        for osm_name in osm_parts:
            if osm_name not in osm_stadtteile_names:
                continue

            w = weights[osm_name]
            row_out: dict[str, Any] = {}

            for _, alias in _COLUMN_MAP:
                val = merged_row.get(alias)
                if alias in pct_or_ratio_cols:
                    # Copiar sin repartir (es un ratio, no una suma)
                    row_out[alias] = val
                elif pd.notna(val) if val is not None else False:
                    # Repartir proporcional al área y redondear a entero
                    row_out[alias] = round(float(val) * w)
                else:
                    row_out[alias] = val

            row_out["stadtteil"] = osm_name
            row_out["population_source"] = f"api_split:{api_merged_name}"
            result_rows.append(row_out)
            matched_osm.add(osm_name)

    # ------------------------------------------------------------------
    # 7) Reportar los que quedaron sin match
    # ------------------------------------------------------------------
    still_unmatched = [n for n in osm_stadtteile_names if n not in matched_osm]

    for osm_name in still_unmatched:
        logger.warning(
            "Stadtteil OSM sin match: '%s'. "
            "Añade un mapeo en MERGED_STADTTEILE o revisa el nombre.",
            osm_name,
        )
        result_rows.append({
            "stadtteil":         osm_name,
            "population_source": "no_match",
        })

    # ------------------------------------------------------------------
    # 8) Construir DataFrame final
    # ------------------------------------------------------------------
    result_df = pd.DataFrame(result_rows)

    # Asegurar que 'stadtteil' y 'population_source' van primero
    first_cols = ["stadtteil", "population_source"]
    rest_cols  = [c for c in result_df.columns if c not in first_cols]
    result_df  = result_df[first_cols + rest_cols]

    logger.info(
        "build_population_df: %d/%d Stadtteile mapeados. "
        "Fusionados repartidos: %d. Sin match: %d.",
        len(matched_osm),
        len(osm_stadtteile_names),
        n_merged_split,
        len(still_unmatched),
    )

    return result_df, n_merged_split


# ---------------------------------------------------------------------------
# Cache (parquet) — mismo patrón que el resto del proyecto
# ---------------------------------------------------------------------------

def load_or_build_population_df(
    *,
    osm_stadtteile_names: list[str],
    osm_areas_km2: dict[str, float] | None = None,
    out_path: Path,
    force_rebuild: bool = False,
    year: int = _TARGET_YEAR,   # AÑADIR este parámetro
    timeout: int = 60,
) -> tuple[pd.DataFrame, PopulationLoadReport]:

    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force_rebuild:
        df = pd.read_parquet(out_path)
        rep = PopulationLoadReport(
            used_cache=True,
            out_path=str(out_path),
            n_rows=len(df),
            n_merged_split=0,
        )
        logger.info("Población cargada desde caché: %s (%d filas)", out_path, len(df))
        return df, rep

    logger.info("Construyendo población desde Hamburg Open Data API (jahr=%d)...", year)
    df, n_merged = build_population_df(
        osm_stadtteile_names=osm_stadtteile_names,
        osm_areas_km2=osm_areas_km2,
        year=year,          # AÑADIR — pasar el año
        timeout=timeout,
    )

    df.to_parquet(out_path, index=False)

    rep = PopulationLoadReport(
        used_cache=False,
        out_path=str(out_path),
        n_rows=len(df),
        n_merged_split=n_merged,
    )
    return df, rep