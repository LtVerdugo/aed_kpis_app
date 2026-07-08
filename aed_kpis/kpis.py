from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import pandas as pd
import numpy as np

from shapely.geometry import shape, Point
from shapely.ops import transform as shp_transform
from shapely.strtree import STRtree

from pyproj import Transformer

# CHANGED (2026-02-24): Transformer como constante a nivel de módulo
# Evita instanciar el objeto 104 veces (una por Stadtteil) en cada llamada a _compute_area_km2
_TRANSFORMER_4326_TO_25832 = Transformer.from_crs("EPSG:4326", "EPSG:25832", always_xy=True)

def _safe_prop(props: dict[str, Any] | None, key: str) -> str | None:
    if not props:
        return None
    v = props.get(key)
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def _to_points(fc: dict[str, Any]) -> list[tuple[Point, dict[str, Any]]]:
    out: list[tuple[Point, dict[str, Any]]] = []
    for f in fc.get("features", []) or []:
        geom = f.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        lon, lat = geom.get("coordinates", [None, None])
        if lon is None or lat is None:
            continue
        out.append((Point(float(lon), float(lat)), f.get("properties") or {}))
    return out


def _compute_area_km2(geom_4326) -> float:
    # CHANGED (2026-02-24): usa el Transformer preconstruido a nivel de módulo
    geom_m = shp_transform(_TRANSFORMER_4326_TO_25832.transform, geom_4326)
    return float(geom_m.area) / 1_000_000.0


def _assign_points_to_polygons(points: list[Point], polygons: list) -> list[int | None]:
    """
    Devuelve el índice del polígono que contiene el punto (o None).
    Compatible con Shapely 1.x (query devuelve geometrías) y Shapely 2.x (query devuelve índices).
    """

    tree = STRtree(polygons)
    poly_id_to_idx = {id(p): i for i, p in enumerate(polygons)}

    out: list[int | None] = []
    for pt in points:
        idx_found: int | None = None
        hits = tree.query(pt)

        for hit in hits:
            # Shapely 2.x: hit es un índice (numpy.int64 / int)
            if isinstance(hit, (int, np.integer)):
                cand = polygons[int(hit)]
                if cand.contains(pt):
                    idx_found = int(hit)
                    break
            else:
                # Shapely 1.x: hit es una geometría
                cand = hit
                if cand.contains(pt):
                    idx_found = poly_id_to_idx.get(id(cand))
                    break

        out.append(idx_found)

    return out



def _assign_bezirk_by_max_intersection(stadtteil_geoms: list, bezirk_fc: dict[str, Any]) -> list[str | None]:
    bezirk_geoms = []
    bezirk_names = []
    for f in bezirk_fc.get("features", []) or []:
        name = (f.get("properties") or {}).get("name")
        if not name:
            continue
        bezirk_names.append(str(name))
        bezirk_geoms.append(shape(f.get("geometry")))

    out: list[str | None] = []
    for g in stadtteil_geoms:
        best_name = None
        best_area = -1.0
        for bn, bg in zip(bezirk_names, bezirk_geoms):
            inter = g.intersection(bg)
            a = inter.area
            if a > best_area:
                best_area = a
                best_name = bn
        out.append(best_name)
    return out


def build_stadtteil_kpi_table(
    *,
    stadtteile_fc: dict[str, Any],
    bezirk_fc: dict[str, Any],
    aed_fc: dict[str, Any],
    emergency_fc: dict[str, Any],
    population_df: pd.DataFrame | None = None,       # CHANGED (2026-02-20)
    sozialmonitoring_df: pd.DataFrame | None = None, # CHANGED (2026-04-30)
) -> pd.DataFrame:
    """
    Devuelve tabla por Stadtteil con conteos y completitud de tags AED.
    Diferenciamos explícitamente:
      - hospital: amenity=hospital
      - fire_station: amenity=fire_station
      - ambulance_station: emergency=ambulance_station
    """
    # --- Stadtteile geometrías
    st_features = stadtteile_fc.get("features", []) or []
    st_names = []
    st_geoms = []
    for f in st_features:
        st_names.append(str((f.get("properties") or {}).get("name")))
        st_geoms.append(shape(f.get("geometry")))

    areas_km2 = [_compute_area_km2(g) for g in st_geoms]
    bezirk_names = _assign_bezirk_by_max_intersection(st_geoms, bezirk_fc)

    # --- AED points
    aed_pts = _to_points(aed_fc)
    aed_points = [p for p, _ in aed_pts]
    aed_assign = _assign_points_to_polygons(aed_points, st_geoms)

    aed_count = [0] * len(st_geoms)
    aed_access = [0] * len(st_geoms)
    aed_opening = [0] * len(st_geoms)
    aed_indoor = [0] * len(st_geoms)
    aed_level = [0] * len(st_geoms)

    for (pt, props), idx in zip(aed_pts, aed_assign):
        if idx is None:
            continue
        aed_count[idx] += 1
        if _safe_prop(props, "access") is not None:
            aed_access[idx] += 1
        if _safe_prop(props, "opening_hours") is not None:
            aed_opening[idx] += 1
        if _safe_prop(props, "indoor") is not None:
            aed_indoor[idx] += 1
        if _safe_prop(props, "level") is not None:
            aed_level[idx] += 1

    # --- Emergency points (hospital/fire/ambulance/police)
    em_pts = _to_points(emergency_fc)
    em_points = [p for p, _ in em_pts]
    em_assign = _assign_points_to_polygons(em_points, st_geoms)

    hospital_count = [0] * len(st_geoms)
    fire_station_count = [0] * len(st_geoms)
    ambulance_station_count = [0] * len(st_geoms)
    police_station_count = [0] * len(st_geoms)

    for (_, props), idx in zip(em_pts, em_assign):
        if idx is None:
            continue
        amenity = _safe_prop(props, "amenity")
        emergency = _safe_prop(props, "emergency")

        if amenity == "hospital":
            hospital_count[idx] += 1
        elif amenity == "fire_station":
            fire_station_count[idx] += 1
        elif amenity == "police":
            police_station_count[idx] += 1

        if emergency == "ambulance_station":
            ambulance_station_count[idx] += 1

    # --- Build dataframe
    df = pd.DataFrame(
        {
            "stadtteil": st_names,
            "bezirk": bezirk_names,
            "area_km2": areas_km2,
            "aed_count": aed_count,
            "aed_density_km2": [(c / a) if a > 0 else 0.0 for c, a in zip(aed_count, areas_km2)],
            "hospital_density_km2": [(c / a) if a > 0 else 0.0 for c, a in zip(hospital_count, areas_km2)],
            "fire_station_density_km2": [(c / a) if a > 0 else 0.0 for c, a in zip(fire_station_count, areas_km2)],
            "ambulance_station_density_km2": [(c / a) if a > 0 else 0.0 for c, a in zip(ambulance_station_count, areas_km2)],
            "police_station_density_km2": [(c / a) if a > 0 else 0.0 for c, a in zip(police_station_count, areas_km2)],
            "hospital_count": hospital_count,
            "fire_station_count": fire_station_count,
            "ambulance_station_count": ambulance_station_count,
            "police_station_count": police_station_count,
            "pct_access_present": [(x / c) if c > 0 else 0.0 for x, c in zip(aed_access, aed_count)],
            "pct_opening_present": [(x / c) if c > 0 else 0.0 for x, c in zip(aed_opening, aed_count)],
            "pct_indoor_present": [(x / c) if c > 0 else 0.0 for x, c in zip(aed_indoor, aed_count)],
            "pct_level_present": [(x / c) if c > 0 else 0.0 for x, c in zip(aed_level, aed_count)],
        }
    )

    # --- CHANGED (2026-02-20): Join de población ---
    if population_df is not None and not population_df.empty:

        # Columnas demográficas que queremos unir al DataFrame principal
        # Todas las que existen en population_df excepto las de identificación API
        cols_to_drop = {"api_name", "api_bezirk", "stadtteil_nr",
                        "bezirk_nr", "year", "population_source"}
        pop_cols = [c for c in population_df.columns if c not in cols_to_drop]

        # Left join por nombre de Stadtteil — no perdemos filas sin match
        df = df.merge(
            population_df[pop_cols],
            on="stadtteil",
            how="left",
        )

        # Densidad poblacional oficial (de la API, ya convertida a hab/km²)
        # La renombramos para que sea clara su fuente
        if "pop_density_km2" in df.columns:
            df = df.rename(columns={"pop_density_km2": "pop_density_km2_official"})

        # CHANGED (2026-02-24): cálculos per-10k vectorizados
        # operaciones vectorizadas sobre toda la columna a la vez

        # Máscara para filas con población válida (> 0 y no NaN)
        # La usamos en todos los cálculos para evitar división por cero
        pop_valid = df["population"].notna() & (df["population"] > 0)

        # AED por 10.000 habitantes
        df["aed_per_10k_pop"] = float("nan")
        df.loc[pop_valid, "aed_per_10k_pop"] = (
            df.loc[pop_valid, "aed_count"] / df.loc[pop_valid, "population"] * 10_000
        ).round(2)

        # Resto de servicios de emergencia — mismo patrón, en un solo bucle
        for col_count, col_out in [
            ("hospital_count",          "hospital_per_10k"),
            ("fire_station_count",      "fire_per_10k"),
            ("ambulance_station_count", "ambulance_per_10k"),
            ("police_station_count",    "police_per_10k"),
        ]:
            df[col_out] = float("nan")
            df.loc[pop_valid, col_out] = (
                df.loc[pop_valid, col_count] / df.loc[pop_valid, "population"] * 10_000
            ).round(2)

        # Personas por AED — requiere además que aed_count > 0
        aed_valid = pop_valid & (df["aed_count"] > 0)
        df["pop_per_aed"] = float("nan")
        df.loc[aed_valid, "pop_per_aed"] = (
            df.loc[aed_valid, "population"] / df.loc[aed_valid, "aed_count"]
        ).round(0)

        # Mayores de 65 por AED — requiere además que pop_65plus no sea NaN
        elderly_valid = aed_valid & df["pop_65plus"].notna()
        df["elderly_per_aed"] = float("nan")
        df.loc[elderly_valid, "elderly_per_aed"] = (
            df.loc[elderly_valid, "pop_65plus"] / df.loc[elderly_valid, "aed_count"]
        ).round(0)
    else:
        # Sin datos de población — añadir columnas vacías para no romper el resto
        df["population"]              = float("nan")
        df["pop_male"]                = float("nan")
        df["pop_female"]              = float("nan")
        df["pop_under6"]              = float("nan")
        df["pop_under18"]             = float("nan")
        df["pop_21_44"]               = float("nan")
        df["pop_45_64"]               = float("nan")
        df["pop_65plus"]              = float("nan")
        df["pop_under18_pct"]         = float("nan")
        df["pop_65plus_pct"]          = float("nan")
        df["pop_density_km2_official"]= float("nan")
        df["aed_per_10k_pop"]         = float("nan")
        # CHANGED (2026-02-23)
        df["pop_per_aed"]             = float("nan")
        df["elderly_per_aed"]         = float("nan")
        # CHANGED (2026-02-24): columnas vacías para mantener consistencia
        df["hospital_per_10k"]        = float("nan")
        df["fire_per_10k"]            = float("nan")
        df["ambulance_per_10k"]       = float("nan")
        df["police_per_10k"]          = float("nan")

    # --- CHANGED (2026-04-30): Join de Sozialmonitoring ---
    if sozialmonitoring_df is not None and not sozialmonitoring_df.empty:
        cols_to_drop = {"source"}  # internal column not needed in KPI table
        sozial_cols = [c for c in sozialmonitoring_df.columns if c not in cols_to_drop]
        df = df.merge(sozialmonitoring_df[sozial_cols], on="stadtteil", how="left")
    else:
        df["statusindex_score"]    = float("nan")
        df["statusindex_label"]    = None
        df["dynamikindex_score"]   = float("nan")
        df["dynamikindex_label"]   = None
        df["bevoelkerung_sozial"]  = float("nan")
        df["n_statgeb"]            = float("nan")

    return df


def aggregate_zone(df: pd.DataFrame, stadtteile: Iterable[str]) -> dict[str, Any]:
    """
    Agrega una "zona" como combinación de Stadtteile seleccionados.
    - Conteos: suma
    - Densidades: recomputa con área total
    - Porcentajes de metadata: promedio ponderado por aed_count
    """
    sel = df[df["stadtteil"].isin(list(stadtteile))].copy()

    # Caso vacío: devolver todas las keys esperadas
    if sel.empty:
        return {
            "n_stadtteile": 0,
            "area_km2": 0.0,
            "aed_count": 0,
            "aed_density_km2": 0.0,
            "hospital_count": 0,
            "hospital_density_km2": 0.0,
            "fire_station_count": 0,
            "fire_station_density_km2": 0.0,
            "ambulance_station_count": 0,
            "ambulance_station_density_km2": 0.0,
            "police_station_count": 0,
            "police_station_density_km2": 0.0,
            "pct_access_present": 0.0,
            "pct_opening_present": 0.0,
            "pct_indoor_present": 0.0,
            "pct_level_present": 0.0,
            # --- CHANGED (2026-02-20) ---
            "population":               0,
            "pop_male":                 0,
            "pop_female":               0,
            "pop_under18":              0,
            "pop_65plus":               0,
            "pop_21_44":                0,
            "pop_45_64":                0,
            "pop_density_km2_official":       0.0,
            "aed_per_10k_pop":           0.0,
            "pop_65plus_pct":            0.0,
            "pop_under18_pct":           0.0,
            # CHANGED (2026-02-23)
            "pop_per_aed":     0.0,
            "elderly_per_aed": 0.0,
            # CHANGED (2026-02-24)
            "hospital_per_10k":  0.0,
            "fire_per_10k":      0.0,
            "ambulance_per_10k": 0.0,
            "police_per_10k":    0.0,
            # CHANGED (2026-04-30)
            "statusindex_score":  float("nan"),
            "statusindex_label":  None,
            "dynamikindex_score": float("nan"),
            "dynamikindex_label": None,
        }

    # --- IMPORTANT: calcular area ANTES de usarla
    area = float(sel["area_km2"].sum())

    aeds = int(sel["aed_count"].sum())
    hospital = int(sel["hospital_count"].sum())
    fire = int(sel["fire_station_count"].sum())
    ambulance = int(sel["ambulance_station_count"].sum())
    police = int(sel["police_station_count"].sum())
    # --- CHANGED (2026-02-20): sumas de población ---
    population   = int(sel["population"].sum(skipna=True))   if "population"   in sel.columns else 0
    pop_male     = int(sel["pop_male"].sum(skipna=True))      if "pop_male"     in sel.columns else 0
    pop_female   = int(sel["pop_female"].sum(skipna=True))    if "pop_female"   in sel.columns else 0
    pop_under18  = int(sel["pop_under18"].sum(skipna=True))   if "pop_under18"  in sel.columns else 0
    pop_65plus   = int(sel["pop_65plus"].sum(skipna=True))    if "pop_65plus"   in sel.columns else 0
    pop_21_44    = int(sel["pop_21_44"].sum(skipna=True))     if "pop_21_44"    in sel.columns else 0
    pop_45_64    = int(sel["pop_45_64"].sum(skipna=True))     if "pop_45_64"    in sel.columns else 0

    # ponderaciones para pct_* (por cantidad de AED)
    w = sel["aed_count"].astype(float)

    def wavg(col: str) -> float:
        if aeds <= 0 or w.sum() <= 0:
            return 0.0
        return float((sel[col] * w).sum() / w.sum())

    # --- CHANGED (2026-04-30): Sozialmonitoring weighted averages ---
    # Weight by population so larger Stadtteile influence the zone score more.
    # If population column is missing or all zero, fall back to simple mean.

    def _weighted_avg_score(col: str, weight_col: str = "population") -> float:
        if col not in sel.columns:
            return float("nan")
        vals = pd.to_numeric(sel[col], errors="coerce")
        if weight_col in sel.columns:
            weights = pd.to_numeric(sel[weight_col], errors="coerce").fillna(0)
        else:
            weights = pd.Series([1.0] * len(sel), index=sel.index)
        mask = vals.notna() & (weights > 0)
        if mask.sum() == 0:
            return float("nan")
        return float((vals[mask] * weights[mask]).sum() / weights[mask].sum())

    statusindex_score_zone  = _weighted_avg_score("statusindex_score")
    dynamikindex_score_zone = _weighted_avg_score("dynamikindex_score")

    def _status_label(score: float) -> str | None:
        if score != score:  # NaN check
            return None
        mapping = {1: "sehr niedrig", 2: "niedrig", 3: "mittel", 4: "hoch"}
        return mapping.get(min(4, max(1, round(score))))

    def _dynamik_label(score: float) -> str | None:
        if score != score:
            return None
        mapping = {1: "negativ", 2: "stabil", 3: "positiv"}
        return mapping.get(min(3, max(1, round(score))))

    return {
        "n_stadtteile": int(sel.shape[0]),
        "area_km2": area,

        "aed_count": aeds,
        "aed_density_km2": (aeds / area) if area > 0 else 0.0,

        "hospital_count": hospital,
        "hospital_density_km2": (hospital / area) if area > 0 else 0.0,

        "fire_station_count": fire,
        "fire_station_density_km2": (fire / area) if area > 0 else 0.0,

        "ambulance_station_count": ambulance,
        "ambulance_station_density_km2": (ambulance / area) if area > 0 else 0.0,

        "police_station_count": police,
        "police_station_density_km2": (police / area) if area > 0 else 0.0,

        "pct_access_present": wavg("pct_access_present"),
        "pct_opening_present": wavg("pct_opening_present"),
        "pct_indoor_present": wavg("pct_indoor_present"),
        "pct_level_present": wavg("pct_level_present"),
        
        # --- CHANGED (2026-02-20): población ---
        "population":           population,
        "pop_male":             pop_male,
        "pop_female":           pop_female,
        "pop_under18":          pop_under18,
        "pop_65plus":           pop_65plus,
        "pop_21_44":            pop_21_44,
        "pop_45_64":            pop_45_64,

        # Densidades y ratios a nivel de zona (recomputadas con el total)
        "pop_density_km2_official":      (population / area) if area > 0 else 0.0,
        "aed_per_10k_pop":      round(aeds / population * 10_000, 2) if population > 0 else 0.0,

        # Porcentajes de la zona (sumas / total población)
        "pop_65plus_pct":       round(pop_65plus / population * 100, 1) if population > 0 else 0.0,
        "pop_under18_pct":      round(pop_under18 / population * 100, 1) if population > 0 else 0.0,

        # CHANGED (2026-02-23): personas por AED a nivel de zona
        "pop_per_aed": round(population / aeds) if aeds > 0 and population > 0 else 0.0,

        # CHANGED (2026-02-23): mayores de 65 por AED a nivel de zona
        "elderly_per_aed": round(pop_65plus / aeds) if aeds > 0 and pop_65plus > 0 else 0.0,

        # CHANGED (2026-02-24): métricas per-10k para todos los servicios de emergencia
        # Se recomputan desde los totales de la zona — no se promedian entre Stadtteile
        # porque el promedio de ratios no es igual al ratio del total
        "hospital_per_10k":   round(hospital  / population * 10_000, 2) if population > 0 else 0.0,
        "fire_per_10k":       round(fire      / population * 10_000, 2) if population > 0 else 0.0,
        "ambulance_per_10k":  round(ambulance / population * 10_000, 2) if population > 0 else 0.0,
        "police_per_10k":     round(police    / population * 10_000, 2) if population > 0 else 0.0,

        # CHANGED (2026-04-30): Sozialmonitoring
        "statusindex_score":  round(statusindex_score_zone, 3),
        "statusindex_label":  _status_label(statusindex_score_zone),
        "dynamikindex_score": round(dynamikindex_score_zone, 3),
        "dynamikindex_label": _dynamik_label(dynamikindex_score_zone),

    }
