from __future__ import annotations
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import logging
from pathlib import Path

import plotly.express as px
import plotly.graph_objects as go
import pandas as pd

import streamlit as st
from streamlit_theme import st_theme

import folium
from folium.plugins import Fullscreen
from shapely.geometry import shape, mapping
from shapely.ops import unary_union
from streamlit.components.v1 import html

from aed_kpis.utils import find_project_root, setup_logging, read_text_file
from aed_kpis.emergency_cache import load_or_build_emergency_geojson
from aed_kpis.bezirke import load_or_build_bezirke_geojson
from aed_kpis.aeds_cache import load_or_build_aeds_geojson
from aed_kpis.stadtteile import load_or_build_stadtteile_geojson
from aed_kpis.kpis import build_stadtteil_kpi_table, aggregate_zone, _compute_area_km2
from aed_kpis.population import load_or_build_population_df
from aed_kpis.drone_no_fly_cache import load_or_build_drone_no_fly_geojson
from aed_kpis.sozialmonitoring import load_or_build_sozialmonitoring_df  # CHANGED (2026-04-30)

from aed_kpis.config import (
    STADTTEILE_CACHE_REL_PATH,      # ruta cache Stadtteile
    AEDS_GEOJSON_CACHE_REL_PATH,    # ruta cache AEDs
    EMERGENCY_GEOJSON_CACHE_REL_PATH,  # ruta cache servicios de emergencia
    BEZIRKE_CACHE_REL_PATH,         # ruta cache Bezirke
    POPULATION_CACHE_REL_PATH,
    DRONE_NO_FLY_CACHE_REL_PATH,
    SOZIALMONITORING_CACHE_REL_PATH,   # CHANGED (2026-04-30)
    SOZIALMONITORING_TARGET_YEAR,      # CHANGED (2026-04-30)
)


logger = logging.getLogger(__name__)

st.set_page_config(page_title="Hamburg Livinglab KPIs (OSM)", layout="wide")

# --- Consistent colors for zones across ALL charts AND the map ---
ZONE_COLORS = {
    "A": "#7DD3FC",  # light blue
    "B": "#2563EB",  # blue
    "C": "#FB7185",  # pink
}


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def inject_css_if_present(project_root: Path, filename: str = "styles.css") -> None:
    css_path = project_root / filename
    if not css_path.exists():
        return
    st.markdown(f"<style>{read_text_file(css_path)}</style>", unsafe_allow_html=True)


def inject_runtime_theme_tokens() -> tuple[str, dict[str, str]]:
    """
    Inyecta CSS variables --lw-* basadas en el tema activo (dark/light).
    Retorna (base, colors) para usarlo también en Plotly.
    """
    theme = st_theme()  # debe llamarse una sola vez por script

    # fallback al config si st_theme devuelve None
    base = (theme or {}).get("base") or st.get_option("theme.base") or "dark"

    def pick(key: str, option_key: str, fallback: str) -> str:
        v = (theme or {}).get(key)
        if v:
            return v
        try:
            v2 = st.get_option(f"theme.{option_key}")
            return v2 if v2 else fallback
        except Exception:
            return fallback

    primary = pick("primaryColor", "primaryColor", "#93C5FD")
    bg = pick("backgroundColor", "backgroundColor", "#F3F6FB")
    surface = pick("secondaryBackgroundColor", "secondaryBackgroundColor", "#FFFFFF")
    text = pick("textColor", "textColor", "#111827")
    border = pick("borderColor", "borderColor", "#E5E7EB")
    muted = "rgba(250,250,250,0.70)" if base == "dark" else "#6B7280"

    st.markdown(
        f"""
        <style>
        :root {{
          --lw-primary: {primary};
          --lw-bg: {bg};
          --lw-surface: {surface};
          --lw-text: {text};
          --lw-muted: {muted};
          --lw-border: {border};

          /* scorecards = mismo fondo que widgets (secondaryBackgroundColor) */
          --lw-control-bg: {surface};
          --lw-control-border: {border};
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

    colors = {
        "primary": primary,
        "bg": bg,
        "surface": surface,
        "text": text,
        "border": border,
        "muted": muted,
    }
    return base, colors


def apply_plotly_theme(fig, base: str, theme_colors: dict):
    """
    Aplica estilo a Plotly según tema activo (dark/light).
    Compatible con Plotly que no soporta xaxis.titlefont.
    """

    # Soporta varios nombres de keys por si theme_colors cambió entre versiones
    font_color = (
        theme_colors.get("text")
        or theme_colors.get("textColor")
        or ("#FAFAFA" if base == "dark" else "#111827")
    )

    grid_color = theme_colors.get("grid")
    if not grid_color:
        grid_color = "rgba(255,255,255,0.12)" if base == "dark" else "rgba(17,24,39,0.12)"

    fig.update_layout(
        template="plotly_dark" if base == "dark" else "plotly_white",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=font_color),
        legend=dict(font=dict(color=font_color)),
        margin=dict(l=20, r=20, t=40, b=20),
    )

    # Ejes cartesianos (bar, line, etc.)
    fig.update_xaxes(
        showgrid=True,
        gridcolor=grid_color,
        zeroline=False,
        linecolor=grid_color,
        tickfont=dict(color=font_color),
        title=dict(font=dict(color=font_color)),  # ✅ aquí va el font del título
    )

    fig.update_yaxes(
        showgrid=True,
        gridcolor=grid_color,
        zeroline=False,
        linecolor=grid_color,
        tickfont=dict(color=font_color),
        title=dict(font=dict(color=font_color)),  # ✅ aquí va el font del título
    )

    # Radar / polar (si la figura lo usa, no molesta si no)
    fig.update_layout(
        polar=dict(
            bgcolor="rgba(0,0,0,0)",
            radialaxis=dict(
                showgrid=True,
                gridcolor=grid_color,
                tickfont=dict(color=font_color),
                linecolor=grid_color,
            ),
            angularaxis=dict(
                showgrid=True,
                gridcolor=grid_color,
                tickfont=dict(color=font_color),
                linecolor=grid_color,
            ),
        )
    )

    return fig


def _reference_max_from_df(df: pd.DataFrame, key: str) -> float:
    """
    Referencia global para normalizar radar: p95 por métrica (robusto).
    Fallback: max.
    """
    if key not in df.columns:
        return 1.0
    s = pd.to_numeric(df[key], errors="coerce").dropna()
    if s.empty:
        return 1.0
    ref = float(s.quantile(0.95))
    if ref <= 0:
        ref = float(s.max())
    return ref if ref > 0 else 1.0


@st.cache_resource
def build_geom_indexes(
    stadtteile_fc: dict,
    simplify_tol: float = 0.0,
) -> tuple[dict[str, object], dict[str, object]]:
    """
    Devuelve:
      - idx:  name -> shapely geom (original)
      - idx_s: name -> shapely geom (simplificada o igual a original si simplify_tol==0)
    """
    idx: dict[str, object] = {}
    idx_s: dict[str, object] = {}

    feats = (stadtteile_fc or {}).get("features", [])
    for ft in feats:
        props = ft.get("properties", {}) or {}
        name = props.get("name")
        geom = ft.get("geometry")
        if not name or not geom:
            continue

        g = shape(geom)
        name = str(name)
        idx[name] = g

        if simplify_tol and simplify_tol > 0.0:
            idx_s[name] = g.simplify(simplify_tol, preserve_topology=True)
        else:
            idx_s[name] = g  # máximo detalle (sin simplificar)

    return idx, idx_s



def zone_union_fc(zone_names: list[str], idx_s: dict[str, object], zone_label: str) -> dict | None:
    """Crea un FeatureCollection con la unión geométrica de los Stadtteile seleccionados."""
    geoms = [idx_s[n] for n in zone_names if n in idx_s]
    if not geoms:
        return None

    u = unary_union(geoms)
    if u.is_empty:
        return None

    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"zone": zone_label},
                "geometry": mapping(u),
            }
        ],
    }

def dissolve_featurecollection_geom(fc: dict | None):
    """
    Une todas las geometrías válidas de un FeatureCollection
    en una sola geometría Shapely.
    """
    if not fc:
        return None

    geoms = []
    for feat in fc.get("features", []) or []:
        geom = feat.get("geometry")
        if not geom:
            continue

        try:
            g = shape(geom)
        except Exception:
            continue

        if g.is_empty:
            continue

        geoms.append(g)

    if not geoms:
        return None

    u = unary_union(geoms)
    if getattr(u, "is_empty", True):
        return None

    return u

def clip_union_to_zone_fc(zone_fc: dict | None, union_geom):
    """
    Recorta una geometría unida (union_geom) usando la geometría
    de una zona representada como FeatureCollection de una sola feature.

    Devuelve:
      - FeatureCollection con la geometría recortada
      - None si no hay zona o no hay intersección
    """
    if zone_fc is None or union_geom is None:
        return None

    features = zone_fc.get("features", []) or []
    if not features:
        return None

    geom = features[0].get("geometry")
    props = features[0].get("properties") or {}

    if not geom:
        return None

    try:
        zone_geom = shape(geom)
    except Exception:
        return None

    if zone_geom.is_empty:
        return None

    clipped = union_geom.intersection(zone_geom)

    if clipped.is_empty:
        return None

    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "zone": props.get("zone"),
                },
                "geometry": mapping(clipped),
            }
        ],
    }

def clipped_zone_area_km2(fc: dict | None) -> float:
    """
    Calcula el área en km² de un clip devuelto como FeatureCollection.
    El clip esperado tiene una sola feature.
    """
    if not fc:
        return 0.0

    features = fc.get("features", []) or []
    if not features:
        return 0.0

    geom = features[0].get("geometry")
    if not geom:
        return 0.0

    try:
        g = shape(geom)
    except Exception:
        return 0.0

    if g.is_empty:
        return 0.0

    return float(_compute_area_km2(g))


def add_zone_layer(m: folium.Map, fc: dict, label: str, color: str, fill_opacity: float = 0.15) -> None:
    folium.GeoJson(
        fc,
        name=f"Zone {label}",
        style_function=lambda f, c=color, fo=fill_opacity: {
            "color": c,
            "weight": 4,          # frontera marcada
            "fillColor": c,
            "fillOpacity": fo,    # relleno suave
        },
    ).add_to(m)

def add_drone_clip_layer(
    m: folium.Map,
    fc: dict,
    label: str,
    color: str,
    fill_opacity: float = 0.28,
) -> None:
    folium.GeoJson(
        fc,
        name=f"Drone restriction – Zone {label}",
        style_function=lambda f, c=color, fo=fill_opacity: {
            "color": c,
            "weight": 2,
            "fillColor": c,
            "fillOpacity": fo,
            "dashArray": "4, 4",
        },
    ).add_to(m)


def fit_map_to_unions(m: folium.Map, union_geoms: list[object]) -> None:
    """Ajusta el zoom a la unión de todas las zonas seleccionadas."""
    geoms = [g for g in union_geoms if g is not None and (not getattr(g, "is_empty", True))]
    if not geoms:
        return
    u = unary_union(geoms)
    if u.is_empty:
        return

    minx, miny, maxx, maxy = u.bounds  # lon/lat (EPSG:4326)
    m.fit_bounds([[miny, minx], [maxy, maxx]])


def main() -> None:
    setup_logging()
    project_root = find_project_root(Path(__file__).resolve())
    inject_css_if_present(project_root, "styles.css")
    base, theme_colors = inject_runtime_theme_tokens()

    # --- Rutas cache: vienen de config.py para tener una única fuente de verdad
    STADTTEILE_CACHE = str(STADTTEILE_CACHE_REL_PATH)
    AEDS_CACHE = str(AEDS_GEOJSON_CACHE_REL_PATH)
    EMERGENCY_CACHE = str(EMERGENCY_GEOJSON_CACHE_REL_PATH)
    BEZIRKE_CACHE = str(BEZIRKE_CACHE_REL_PATH)
    DRONE_NO_FLY_CACHE = str(DRONE_NO_FLY_CACHE_REL_PATH)

    st.title("Hamburg – KPIs (OSM-only)")

    # ---------------- Sidebar ----------------
    st.sidebar.header("Data & Cache")

    auto_load = st.sidebar.checkbox("Auto-load caches if present", value=True)

    force_stadtteile = st.sidebar.checkbox("Force rebuild Stadtteile", value=False)
    force_aeds = st.sidebar.checkbox("Force rebuild AEDs", value=False)
    force_emergency = st.sidebar.checkbox("Force rebuild Emergency", value=False)
    force_population = st.sidebar.checkbox("Force rebuild Population", value=False)  # CHANGED (2026-02-20)
    force_drone_no_fly = st.sidebar.checkbox("Force rebuild Drone no-fly zones", value=False)
    force_sozialmonitoring = st.sidebar.checkbox(
        "Force rebuild Sozialmonitoring", value=False
    )  # CHANGED (2026-04-30)

    if st.sidebar.button("Build / load Stadtteile"):
        st.session_state["stadtteile_fc"] = None
    if st.sidebar.button("Build / load AEDs"):
        st.session_state["aeds_fc"] = None
    if st.sidebar.button("Build / load Emergency"):
        st.session_state["emergency_fc"] = None

    # ---------------- Load caches (session) ----------------
    st.session_state.setdefault("stadtteile_fc", None)
    st.session_state.setdefault("aeds_fc", None)
    st.session_state.setdefault("emergency_fc", None)
    st.session_state.setdefault("bezirke_fc", None)
    # --- CHANGED (2026-02-20): Población por Stadtteil ---
    st.session_state.setdefault("population_df", None)
    st.session_state.setdefault("drone_no_fly_fc", None)
    st.session_state.setdefault("sozialmonitoring_df", None)  # CHANGED (2026-04-30)

    # Bezirke
    if st.session_state["bezirke_fc"] is None:
        try:
            fc, rep = load_or_build_bezirke_geojson(
                project_root=project_root,
                boundary_overpass={"elements": []},
                out_rel_path=BEZIRKE_CACHE,
                force_rebuild=False,
            )
            st.session_state["bezirke_fc"] = fc
        except Exception as e:
            st.error(f"Bezirke load failed: {e}")
            return
        

    # Stadtteile
    if st.session_state["stadtteile_fc"] is None:
        if auto_load:
            try:
                with st.spinner("Loading/building Stadtteile (admin_level=10)..."):
                    fc, rep = load_or_build_stadtteile_geojson(
                        project_root=project_root,
                        out_rel_path=STADTTEILE_CACHE,
                        force_rebuild=force_stadtteile,
                    )
                st.session_state["stadtteile_fc"] = fc
                st.caption(f"Stadtteile: {'cache' if rep.used_cache else 'built'} · features={rep.n_features}")
            except Exception as e:
                st.error(f"Stadtteile load/build failed: {e}")
                return

    # AEDs
    if st.session_state["aeds_fc"] is None:
        if auto_load:
            try:
                with st.spinner("Loading/building AEDs..."):
                    fc, rep = load_or_build_aeds_geojson(
                        project_root=project_root,
                        out_rel_path=AEDS_CACHE,
                        force_rebuild=force_aeds,
                    )
                st.session_state["aeds_fc"] = fc
                st.caption(f"AEDs: {'cache' if rep.used_cache else 'built'} · features={rep.n_features}")
            except Exception as e:
                st.error(f"AEDs load/build failed: {e}")
                return

    # Emergency services
    if st.session_state["emergency_fc"] is None:
        if auto_load:
            try:
                with st.spinner("Loading/building Emergency services..."):
                    fc, rep = load_or_build_emergency_geojson(
                        project_root=project_root,
                        out_rel_path=EMERGENCY_CACHE,
                        force_rebuild=force_emergency,
                    )
                st.session_state["emergency_fc"] = fc
                st.caption(f"Emergency: {'cache' if rep.used_cache else 'built'} · features={rep.n_features}")
            except Exception as e:
                st.error(f"Emergency load/build failed: {e}")
                return
            
    # Drone no-fly zones
    if st.session_state["drone_no_fly_fc"] is None:
        if auto_load:
            try:
                with st.spinner("Loading/building Drone no-fly zones..."):
                    fc, rep = load_or_build_drone_no_fly_geojson(
                        project_root=project_root,
                        out_rel_path=DRONE_NO_FLY_CACHE,
                        force_rebuild=force_drone_no_fly,
                    )
                st.session_state["drone_no_fly_fc"] = fc
                st.caption(
                    f"Drone no-fly zones: {'cache' if rep.used_cache else 'built'} · features={rep.n_features}"
                )
            except Exception as e:
                st.error(f"Drone no-fly zones load/build failed: {e}")
                return
            
    # Population
    if st.session_state["population_df"] is None and auto_load:
        try:
            # Extraer nombres OSM y áreas del stadtteile_fc ya cargado
            # Las áreas son necesarias para repartir los 4 fusionados
            osm_names: list[str] = []
            osm_areas: dict[str, float] = {}

            if st.session_state.get("stadtteile_fc"):
                from aed_kpis.kpis import _compute_area_km2

                for feat in (st.session_state["stadtteile_fc"].get("features") or []):
                    props = feat.get("properties") or {}
                    name  = props.get("name")
                    geom  = feat.get("geometry")
                    if not name or not geom:
                        continue
                    osm_names.append(str(name))
                    try:
                        osm_areas[str(name)] = _compute_area_km2(shape(geom))
                    except Exception:
                        osm_areas[str(name)] = 0.0

            with st.spinner("Cargando datos de población (Hamburg Open Data 2024)..."):
                pop_df, pop_rep = load_or_build_population_df(
                    osm_stadtteile_names=osm_names,
                    osm_areas_km2=osm_areas,
                    out_path=project_root / POPULATION_CACHE_REL_PATH,
                    force_rebuild=force_population,
                )

            st.session_state["population_df"] = pop_df

            # Diagnóstico: cuántos sin match (meta siempre 0)
            no_match = pop_df[pop_df["population_source"] == "no_match"]
            if not no_match.empty:
                st.warning(
                    f"⚠️ {len(no_match)} Stadtteile sin match de población: "
                    f"{no_match['stadtteil'].tolist()}"
                )
            else:
                st.caption(
                    f"✅ Población: {'caché' if pop_rep.used_cache else 'descargado'} · "
                    f"{pop_rep.n_rows} Stadtteile · "
                    f"{pop_rep.n_merged_split} fusionados repartidos por área"
                )

        except Exception as e:
            st.warning(f"No se pudo cargar población: {e}")
            logger.exception("Population load failed")

    # CHANGED (2026-04-30): Sozialmonitoring per Stadtteil
    if st.session_state["sozialmonitoring_df"] is None and auto_load:
        try:
            osm_names = [
                str((f.get("properties") or {}).get("name"))
                for f in (st.session_state.get("stadtteile_fc") or {}).get("features", [])
                if (f.get("properties") or {}).get("name")
            ]
            with st.spinner("Loading Sozialmonitoring data (2025)..."):
                sozial_df, sozial_rep = load_or_build_sozialmonitoring_df(
                    osm_stadtteile_names=osm_names,
                    out_path=project_root / SOZIALMONITORING_CACHE_REL_PATH,
                    force_rebuild=force_sozialmonitoring,
                    year=SOZIALMONITORING_TARGET_YEAR,
                )
            st.session_state["sozialmonitoring_df"] = sozial_df
            if sozial_rep.n_unmatched > 0:
                st.warning(f"⚠️ {sozial_rep.n_unmatched} Stadtteile without Sozialmonitoring match")
            else:
                st.caption(
                    f"✅ Sozialmonitoring: {'cache' if sozial_rep.used_cache else 'downloaded'} · "
                    f"{sozial_rep.n_rows} Stadtteile · "
                    f"{sozial_rep.n_copied} partner-copied · "
                    f"year={SOZIALMONITORING_TARGET_YEAR}"
                )
        except Exception as e:
            st.warning(f"Sozialmonitoring load failed: {e}")
            logger.exception("Sozialmonitoring load failed")

    # ---------------- Build KPI table (cached in-memory) ----------------
    @st.cache_data(ttl=3600)
    def _build_table(stadtteile_fc, bezirke_fc, aeds_fc, emergency_fc,
                     population_df, sozialmonitoring_df):  # CHANGED (2026-04-30)
        return build_stadtteil_kpi_table(
            stadtteile_fc=stadtteile_fc,
            bezirk_fc=bezirke_fc,
            aed_fc=aeds_fc,
            emergency_fc=emergency_fc,
            population_df=population_df,
            sozialmonitoring_df=sozialmonitoring_df,  # CHANGED (2026-04-30)
        )

    df = _build_table(
        st.session_state["stadtteile_fc"],
        st.session_state["bezirke_fc"],
        st.session_state["aeds_fc"],
        st.session_state["emergency_fc"],
        st.session_state.get("population_df"),
        st.session_state.get("sozialmonitoring_df"),  # CHANGED (2026-04-30)
    )

    # --- Display formatting
    df_display = df.copy()
    float_cols = df_display.select_dtypes(include=["float"]).columns
    df_display[float_cols] = df_display[float_cols].round(2)

    # ---------------- Tabs ----------------
    tab_overview, tab_table, tab_zone = st.tabs(["Overview", "Neighborhood KPIs", "Zone Builder"])

    with tab_overview:
        c1, c2, c3, c4, c5, c6 = st.columns(6)

        total_area = float(df["area_km2"].sum())
        total_aeds = int(df["aed_count"].sum())
        total_hosp = int(df["hospital_count"].sum())
        total_ambulance = int(df["ambulance_station_count"].sum())
        total_police = int(df["police_station_count"].sum())
        total_fire = int(df["fire_station_count"].sum())

        c1.metric("Total AED", f"{total_aeds}")
        c2.metric("Area (km²)", f"{total_area:.2f}")
        c3.metric("Hospitals", f"{total_hosp}")
        c4.metric("Ambulance stations", f"{total_ambulance}")
        c5.metric("Police stations", f"{total_police}")
        c6.metric("Fire stations", f"{total_fire}")

        st.subheader("Top-10 Stadtteile by AED density")

        cols_overview = [
            "stadtteil", "bezirk", "area_km2",
            "aed_count", "aed_density_km2",
            "hospital_count", "fire_station_count",
            "ambulance_station_count", "police_station_count",
        ]
        top10 = df_display.sort_values("aed_density_km2", ascending=False).head(10)[cols_overview]
        st.dataframe(top10, width="stretch")

    with tab_table:
        st.subheader("KPI table (per Stadtteil)")
        st.dataframe(df_display, width="stretch")

    with tab_zone:
        st.subheader("Zone Builder (A/B/C)")
        st.caption("Select districts and/or neighborhoods. When you select a district, its neighborhoods are automatically added.")

        bezirke_list = sorted(df["bezirk"].dropna().unique().tolist())

        label_to_stadtteil = {}
        labels_by_bezirk = {b: [] for b in bezirke_list}
        all_labels = []

        for b in bezirke_list:
            sub = df[df["bezirk"] == b].copy().sort_values("stadtteil")
            for stn in sub["stadtteil"].dropna().tolist():
                label = f"{b} — {stn}"
                label_to_stadtteil[label] = stn
                labels_by_bezirk[b].append(label)
                all_labels.append(label)

        for zp in ("zoneA", "zoneB", "zoneC"):
            st.session_state.setdefault(f"{zp}_bezirke", [])
            st.session_state.setdefault(f"{zp}_labels", [])

        def _add_bezirk_stadtteile(zone_prefix: str) -> None:
            bez_key = f"{zone_prefix}_bezirke"
            lab_key = f"{zone_prefix}_labels"

            selected_bez = st.session_state.get(bez_key, []) or []
            current_labels = set(st.session_state.get(lab_key, []) or [])

            desired = set(current_labels)
            for b in selected_bez:
                desired.update(labels_by_bezirk.get(b, []))

            st.session_state[lab_key] = [lab for lab in all_labels if lab in desired]

        colA, colB, colC = st.columns(3)

        with colA:
            st.multiselect(
                "Zone A – Bezirke",
                options=bezirke_list,
                key="zoneA_bezirke",
                on_change=_add_bezirk_stadtteile,
                args=("zoneA",),
            )
            st.multiselect("Zone A – Stadtteile", options=all_labels, key="zoneA_labels")

        with colB:
            st.multiselect(
                "Zone B – Bezirke",
                options=bezirke_list,
                key="zoneB_bezirke",
                on_change=_add_bezirk_stadtteile,
                args=("zoneB",),
            )
            st.multiselect("Zone B – Stadtteile", options=all_labels, key="zoneB_labels")

        with colC:
            st.multiselect(
                "Zone C – Bezirke",
                options=bezirke_list,
                key="zoneC_bezirke",
                on_change=_add_bezirk_stadtteile,
                args=("zoneC",),
            )
            st.multiselect("Zone C – Stadtteile", options=all_labels, key="zoneC_labels")

        zoneA = [label_to_stadtteil[l] for l in (st.session_state.get("zoneA_labels") or [])]
        zoneB = [label_to_stadtteil[l] for l in (st.session_state.get("zoneB_labels") or [])]
        zoneC = [label_to_stadtteil[l] for l in (st.session_state.get("zoneC_labels") or [])]

        st.markdown("### Map Zone (A/B/C)")

        show_drone_restrictions = st.checkbox(
            "Show drone flight restrictions",
            value=False,
            help="Displays only the drone no-fly areas clipped to Zone A, B and C.",
        )

        SIMPLIFY_TOL = 0.0  # máximo detalle (sin simplificación)
        idx, idx_s = build_geom_indexes(st.session_state["stadtteile_fc"], SIMPLIFY_TOL)

        fcA = zone_union_fc(zoneA, idx_s, "A")
        fcB = zone_union_fc(zoneB, idx_s, "B")
        fcC = zone_union_fc(zoneC, idx_s, "C")

        drone_no_fly_union = dissolve_featurecollection_geom(
            st.session_state.get("drone_no_fly_fc")
        )

        drone_clip_A = clip_union_to_zone_fc(fcA, drone_no_fly_union)
        drone_clip_B = clip_union_to_zone_fc(fcB, drone_no_fly_union)
        drone_clip_C = clip_union_to_zone_fc(fcC, drone_no_fly_union)

        m = folium.Map(
            location=[53.55, 10.0],
            zoom_start=10,
            tiles="CartoDB positron",
            control_scale=True,
        )

        Fullscreen(
            position="topleft",
            title="Pantalla completa",
            title_cancel="Salir de pantalla completa",
            force_separate_button=True,
        ).add_to(m)

        if st.session_state.get("bezirke_fc"):
            folium.GeoJson(
                st.session_state["bezirke_fc"],
                name="Bezirke",
                style_function=lambda f: {"color": "#64748b", "weight": 2, "fillOpacity": 0},
            ).add_to(m)

        # --- Zonas (3 overlays) usando la misma paleta que los charts ---
        if fcA: add_zone_layer(m, fcA, "A", ZONE_COLORS["A"], fill_opacity=0.15)
        if fcB: add_zone_layer(m, fcB, "B", ZONE_COLORS["B"], fill_opacity=0.15)
        if fcC: add_zone_layer(m, fcC, "C", ZONE_COLORS["C"], fill_opacity=0.15)

        if show_drone_restrictions:
            if drone_clip_A:
                add_drone_clip_layer(m, drone_clip_A, "A", ZONE_COLORS["A"], fill_opacity=0.28)
            if drone_clip_B:
                add_drone_clip_layer(m, drone_clip_B, "B", ZONE_COLORS["B"], fill_opacity=0.28)
            if drone_clip_C:
                add_drone_clip_layer(m, drone_clip_C, "C", ZONE_COLORS["C"], fill_opacity=0.28)

        union_geoms = []
        for fc in (fcA, fcB, fcC):
            if fc and fc.get("features"):
                union_geoms.append(shape(fc["features"][0]["geometry"]))
        fit_map_to_unions(m, union_geoms)

        folium.LayerControl(collapsed=True).add_to(m)
        html(m._repr_html_(), height=550)

        zA = aggregate_zone(df, zoneA)
        zB = aggregate_zone(df, zoneB)
        zC = aggregate_zone(df, zoneC)

        # CHANGED (2026-04-30): city-wide reference for section 4
        # Defined here unconditionally so section 4 always has valid refs
        def _city_ref(col: str) -> float:
            vals = pd.to_numeric(df[col], errors="coerce")
            weights = pd.to_numeric(df["population"], errors="coerce").fillna(0)
            mask = vals.notna() & (weights > 0)
            if mask.sum() == 0:
                return float("nan")
            return float((vals[mask] * weights[mask]).sum() / weights[mask].sum())

        ref_status  = _city_ref("statusindex_score")
        ref_dynamik = _city_ref("dynamikindex_score")

        # --- Drone restriction metrics by zone ---
        zoneA_area_km2 = float(zA.get("area_km2", 0.0))
        zoneB_area_km2 = float(zB.get("area_km2", 0.0))
        zoneC_area_km2 = float(zC.get("area_km2", 0.0))

        droneA_area_km2 = clipped_zone_area_km2(drone_clip_A)
        droneB_area_km2 = clipped_zone_area_km2(drone_clip_B)
        droneC_area_km2 = clipped_zone_area_km2(drone_clip_C)

        droneA_restricted_pct = (droneA_area_km2 / zoneA_area_km2 * 100.0) if zoneA_area_km2 > 0 else 0.0
        droneB_restricted_pct = (droneB_area_km2 / zoneB_area_km2 * 100.0) if zoneB_area_km2 > 0 else 0.0
        droneC_restricted_pct = (droneC_area_km2 / zoneC_area_km2 * 100.0) if zoneC_area_km2 > 0 else 0.0

        droneA_restricted_pct = min(100.0, max(0.0, droneA_restricted_pct))
        droneB_restricted_pct = min(100.0, max(0.0, droneB_restricted_pct))
        droneC_restricted_pct = min(100.0, max(0.0, droneC_restricted_pct))

        droneA_allowed_pct = max(0.0, 100.0 - droneA_restricted_pct)
        droneB_allowed_pct = max(0.0, 100.0 - droneB_restricted_pct)
        droneC_allowed_pct = max(0.0, 100.0 - droneC_restricted_pct)

        zA["drone_restricted_area_km2"] = droneA_area_km2
        zB["drone_restricted_area_km2"] = droneB_area_km2
        zC["drone_restricted_area_km2"] = droneC_area_km2

        zA["drone_restricted_share_pct"] = droneA_restricted_pct
        zB["drone_restricted_share_pct"] = droneB_restricted_pct
        zC["drone_restricted_share_pct"] = droneC_restricted_pct

        zA["drone_allowed_share_pct"] = droneA_allowed_pct
        zB["drone_allowed_share_pct"] = droneB_allowed_pct
        zC["drone_allowed_share_pct"] = droneC_allowed_pct

        st.markdown("### Summary")
        s1, s2, s3 = st.columns(3)
        s1.metric("Zone A – AED", f"{zA['aed_count']}")
        s2.metric("Zone B – AED", f"{zB['aed_count']}")
        s3.metric("Zone C – AED", f"{zC['aed_count']}")

        # --- CHANGED (2026-02-23): segunda fila — población y vulnerabilidad ---
        p1, p2, p3 = st.columns(3)
        p1.metric(
            "Zone A – Population",
            f"{zA.get('population', 0):,}",
            # delta muestra el % de mayores de 65 como contexto de riesgo
            delta=f"{zA.get('pop_65plus_pct', 0):.1f}% over 65",
            delta_color="off",  # neutro — no es bueno ni malo por sí solo
        )
        p2.metric(
            "Zone B – Population",
            f"{zB.get('population', 0):,}",
            delta=f"{zB.get('pop_65plus_pct', 0):.1f}% over 65",
            delta_color="off",
        )
        p3.metric(
            "Zone C – Population",
            f"{zC.get('population', 0):,}",
            delta=f"{zC.get('pop_65plus_pct', 0):.1f}% over 65",
            delta_color="off",
        )

        # --- CHANGED (2026-02-20): tercera fila — cobertura real per cápita ---
        c1, c2, c3 = st.columns(3)
        c1.metric(
            "Zone A – Hab. per AED",
            f"{int(zA.get('pop_per_aed', 0)):,}" if zA.get('pop_per_aed', 0) > 0 else "—",
        )
        c2.metric(
            "Zone B – Hab. per AED",
            f"{int(zB.get('pop_per_aed', 0)):,}" if zB.get('pop_per_aed', 0) > 0 else "—",
        )
        c3.metric(
            "Zone C – Hab. per AED",
            f"{int(zC.get('pop_per_aed', 0)):,}" if zC.get('pop_per_aed', 0) > 0 else "—",
        )


        # --- Drone flight restriction summary ---
        d1, d2, d3 = st.columns(3)
        d1.metric(
            "Zone A – Drone restricted",
            f"{zA.get('drone_restricted_share_pct', 0.0):.1f}%",
            delta=f"{zA.get('drone_allowed_share_pct', 0.0):.1f}% allowed",
            delta_color="off",
        )
        d2.metric(
            "Zone B – Drone restricted",
            f"{zB.get('drone_restricted_share_pct', 0.0):.1f}%",
            delta=f"{zB.get('drone_allowed_share_pct', 0.0):.1f}% allowed",
            delta_color="off",
        )
        d3.metric(
            "Zone C – Drone restricted",
            f"{zC.get('drone_restricted_share_pct', 0.0):.1f}%",
            delta=f"{zC.get('drone_allowed_share_pct', 0.0):.1f}% allowed",
            delta_color="off",
        )


        comp_df = pd.DataFrame([{"zone": "A", **zA}, {"zone": "B", **zB}, {"zone": "C", **zC}])

        preferred_cols = [
            "zone",
            "n_stadtteile",
            "area_km2",
            "aed_count",
            "aed_density_km2",
            "aed_per_10k_pop",
            # --- Drone restrictions ---
            "drone_restricted_area_km2",
            "drone_restricted_share_pct",
            "drone_allowed_share_pct",
            # --- infraestructura ---
            "hospital_count",
            "hospital_density_km2",
            "hospital_per_10k",
            "fire_station_count",
            "fire_station_density_km2",
            "fire_per_10k",
            "ambulance_station_count",
            "ambulance_station_density_km2",
            "ambulance_per_10k",
            "police_station_count",
            "police_station_density_km2",
            "police_per_10k",
            # --- CHANGED (2026-02-23): población y cobertura real ---
            "population",
            "pop_density_km2_official",
            "pop_65plus_pct",
            "pop_per_aed",
            "elderly_per_aed",
        ]
        comp_df = comp_df[[c for c in preferred_cols if c in comp_df.columns]]

        float_cols = comp_df.select_dtypes(include=["float"]).columns
        comp_df[float_cols] = comp_df[float_cols].round(2)


        # CHANGED (2026-02-25): altura dinámica para evitar scrollbar vertical innecesario.
        # Fórmula: 35px por fila de datos + 38px de cabecera + 3px de margen de seguridad.
        # Con 3 zonas (A/B/C) el resultado es ~144px, suficiente para mostrar todo sin scroll.
        _row_height_px = 35
        _header_px     = 38
        _table_height  = len(comp_df) * _row_height_px + _header_px + 3

        st.dataframe(comp_df, height=_table_height, use_container_width=True)

        st.markdown("### Charts")

        density_metrics = {
            "aed_density_km2":               "AED / km²",
            "hospital_density_km2":          "Hospitals / km²",
            "fire_station_density_km2":      "Fire stations / km²",
            "ambulance_station_density_km2": "Ambulance stations / km²",
            "police_station_density_km2":    "Police stations / km²",
        }
        metric_keys = list(density_metrics.keys())
        metric_labels = [density_metrics[k] for k in metric_keys]

        rows = []
        for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
            for key, label in density_metrics.items():
                rows.append(
                    {
                        "zone": zone,
                        "metric_key": key,
                        "metric_label": label,
                        "value": float(z.get(key, 0.0)),
                    }
                )

        dens_long = pd.DataFrame(rows)
        dens_long["value"] = dens_long["value"].round(2)

        PLOTLY_SVG_CONFIG = {
            "displaylogo": False,
            "toImageButtonOptions": {"format": "png", "filename": "livinglab_chart", "scale": 2},
        }

        # CHANGED (2026-02-24): header de sección — agrupa los charts de infraestructura
        st.markdown("### 1) Infrastructure density")
        st.caption("How dense is the emergency infrastructure in each zone? — all metrics per km²")

        st.markdown("#### 1a) Grouped bars")

        fig_bar = px.bar(
            dens_long,
            x="metric_label",
            y="value",
            color="zone",
            barmode="group",
            color_discrete_map=ZONE_COLORS,
        )
        fig_bar.update_layout(
            height=380,
            xaxis_title="Metric",
            yaxis_title="Density (per km²)",
            legend_title="Zone",
        )
        fig_bar = apply_plotly_theme(fig_bar, base, theme_colors)
        st.plotly_chart(fig_bar, config=PLOTLY_SVG_CONFIG, use_container_width=True)

        st.markdown("<div style='height: 1.0rem;'></div>", unsafe_allow_html=True)
        st.markdown("---")
        st.markdown("<div style='height: 0.75rem;'></div>", unsafe_allow_html=True)

        st.markdown("#### 1b) Radar")

        dens_wide = dens_long.pivot(index="zone", columns="metric_key", values="value").reindex(
            columns=metric_keys
        ).fillna(0.0)

        ref_max = {k: _reference_max_from_df(df, k) for k in metric_keys}

        dens_norm = dens_wide.copy()
        for k in metric_keys:
            denom = ref_max.get(k, 1.0) or 1.0
            dens_norm[k] = (dens_wide[k] / denom).clip(0, 1)

        fig_radar = go.Figure()

        for zone in dens_norm.index:
            raw_vals = dens_wide.loc[zone, metric_keys].tolist()
            norm_vals = dens_norm.loc[zone, metric_keys].tolist()

            line_color = ZONE_COLORS.get(zone, theme_colors.get("primary", "#93C5FD"))
            fill_alpha = 0.22 if base == "dark" else 0.18
            fill_color = _hex_to_rgba(line_color, fill_alpha)

            fig_radar.add_trace(
                go.Scatterpolar(
                    r=norm_vals,
                    theta=metric_labels,
                    fill="toself",
                    name=f"Zone {zone}",
                    customdata=raw_vals,
                    hovertemplate=(
                        "%{theta}<br>"
                        "Value: %{customdata:.2f}<br>"
                        "Normalized: %{r:.2f}"
                        "<extra></extra>"
                    ),
                    line=dict(color=line_color, width=2),
                    fillcolor=fill_color,
                )
            )

        fig_radar = apply_plotly_theme(fig_radar, base, theme_colors)

        if base == "dark":
            font_color = theme_colors.get("text", "#FAFAFA")
            grid_color = "rgba(255,255,255,0.18)"
            axis_line = "rgba(255,255,255,0.28)"
        else:
            font_color = theme_colors.get("text", "#111827")
            grid_color = "rgba(17,24,39,0.18)"
            axis_line = "rgba(17,24,39,0.28)"

        fig_radar.update_layout(
            height=520,
            margin=dict(l=40, r=40, t=30, b=30),
            polar=dict(
                bgcolor="rgba(0,0,0,0)",
                radialaxis=dict(
                    visible=True,
                    range=[0, 1],
                    showticklabels=True,
                    tickfont=dict(color=font_color),
                    gridcolor=grid_color,
                    linecolor=axis_line,
                ),
                angularaxis=dict(
                    tickfont=dict(color=font_color, size=12),
                    gridcolor=grid_color,
                    linecolor=axis_line,
                ),
            ),
            showlegend=True,
            legend=dict(font=dict(color=font_color)),
        )

        st.plotly_chart(fig_radar, config=PLOTLY_SVG_CONFIG, use_container_width=True)







        # -------------------------------------------------------
        # CHANGED (2026-02-24): SECTION 2 — Population coverage
        # Pregunta: ¿Cuántos servicios le corresponden a cada ciudadano?
        # Todas las métricas en la misma unidad (per 10k hab) → escala comparable
        # -------------------------------------------------------
        st.markdown("---")
        st.markdown("### 2) Population coverage")
        st.caption("How many emergency services does each citizen have access to? — all metrics per 10.000 inhabitants")

        # Métricas per-10k y sus etiquetas legibles
        per10k_metrics = {
            "aed_per_10k_pop":    "AED / 10k",
            "hospital_per_10k":   "Hospitals / 10k",
            "fire_per_10k":       "Fire stations / 10k",
            "ambulance_per_10k":  "Ambulance / 10k",
            "police_per_10k":     "Police / 10k",
        }

        # Construimos una fila por zona con los valores de cada métrica
        rows_10k = []
        for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
            for key, label in per10k_metrics.items():
                rows_10k.append({
                    "zone":         zone,
                    "metric_key":   key,
                    "metric_label": label,
                    "value":        float(z.get(key, 0.0)),
                })
        df_10k = pd.DataFrame(rows_10k)

        # ── Lollipop chart ──────────────────────────────────────
        # Plotly no tiene lollipop nativo.
        # Lo construimos con dos traces por zona:
        #   - Scatter mode='markers'  → la cabeza del lollipop
        #   - Scatter mode='lines'    → el tallo (línea desde 0 hasta el valor)
        # Usamos un offset horizontal pequeño por zona para que no se solapen

        fig_lollipop = go.Figure()

        # Offset en el eje X para separar visualmente las 3 zonas
        # Las métricas son categorías, así que trabajamos con índices numéricos
        metric_labels  = list(per10k_metrics.values())
        metric_indices = list(range(len(metric_labels)))
        offsets = {"A": -0.18, "B": 0.0, "C": 0.18}  # desplazamiento por zona

        for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
            color  = ZONE_COLORS.get(zone, "#ffffff")
            offset = offsets[zone]

            values = [float(z.get(k, 0.0)) for k in per10k_metrics]
            x_pos  = [i + offset for i in metric_indices]

            # Tallos — una línea vertical de 0 al valor por cada métrica
            # Agrupamos en un solo trace usando None para separar segmentos
            x_stems, y_stems = [], []
            for xi, vi in zip(x_pos, values):
                x_stems += [xi, xi, None]   # None corta la línea entre segmentos
                y_stems += [0,  vi, None]

            fig_lollipop.add_trace(go.Scatter(
                x=x_stems,
                y=y_stems,
                mode="lines",
                line=dict(color=color, width=2),
                showlegend=False,       # el tallo no aparece en la leyenda
                hoverinfo="skip",       # el hover solo en la cabeza
            ))

            # Cabezas — puntos en la punta del tallo
            fig_lollipop.add_trace(go.Scatter(
                x=x_pos,
                y=values,
                mode="markers",
                name=f"Zone {zone}",
                marker=dict(color=color, size=10, line=dict(color="#ffffff", width=1.5)),
                customdata=[[zone, label, val] for label, val in zip(metric_labels, values)],
                hovertemplate=(
                    "<b>Zone %{customdata[0]}</b><br>"
                    "%{customdata[1]}<br>"
                    "Value: %{customdata[2]:.2f} per 10k<extra></extra>"
                ),
            ))

        # Eje X categórico usando los índices y reemplazando con las etiquetas
        fig_lollipop.update_layout(
            height=400,
            legend_title="Zone",
            xaxis=dict(
                tickmode="array",
                tickvals=metric_indices,
                ticktext=metric_labels,
                showgrid=False,
            ),
            yaxis=dict(
                title="Per 10.000 inhabitants",
                rangemode="tozero",     # Y siempre empieza en 0
            ),
        )

        fig_lollipop = apply_plotly_theme(fig_lollipop, base, theme_colors)

        st.markdown("#### 2) Services per 10.000 inhabitants")
        st.plotly_chart(fig_lollipop, config=PLOTLY_SVG_CONFIG, use_container_width=True)


        # --- CHANGED (2026-02-20): Chart 3 — Age distribution by zone (normalized %) ---
        st.markdown("<div style='height: 1.0rem;'></div>", unsafe_allow_html=True)
        st.markdown("---")
        st.markdown("<div style='height: 0.75rem;'></div>", unsafe_allow_html=True)

        # CHANGED (2026-02-24): header de sección demográfica
        st.markdown("### 3) Demographic risk")
        st.caption("Who lives here and how vulnerable are they?")

        st.markdown("#### 3a) Age distribution by zone (% of total population)")

        age_groups = {
            "pop_under18": "Under 18",
            "pop_21_44":   "21 – 44",
            "pop_45_64":   "45 – 64",
            "pop_65plus":  "65 and over",
        }

        age_rows = []
        for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
            total_pop = z.get("population", 0) or 0
            for col, label in age_groups.items():
                count = int(z.get(col, 0) or 0)
                # Convertir a porcentaje sobre el total de la zona
                pct_val = round(count / total_pop * 100, 1) if total_pop > 0 else 0.0
                age_rows.append({
                    "zone":      zone,
                    "age_group": label,
                    "pct":       pct_val,
                    "count":     count,   # guardamos el absoluto para el hover
                })
        age_df = pd.DataFrame(age_rows)

        AGE_COLORS = {
            "Under 18":    "#93C5FD",   # light blue
            "21 – 44":     "#3B82F6",   # blue
            "45 – 64":     "#F59E0B",   # amber
            "65 and over": "#EF4444",   # red — highest cardiac risk
        }

        fig_age = px.bar(
            age_df,
            x="zone",
            y="pct",
            color="age_group",
            barmode="stack",
            color_discrete_map=AGE_COLORS,
            custom_data=["count"],      # para el hover
            labels={
                "zone":      "Zone",
                "pct":       "Population (%)",
                "age_group": "Age group",
            },
        )

        # Hover: mostrar tanto % como número absoluto
        fig_age.update_traces(
            hovertemplate=(
                "<b>%{fullData.name}</b><br>"
                "%{y:.1f}%<br>"
                "%{customdata[0]:,} people"
                "<extra></extra>"
            )
        )

        # Anotación del % de 65+ encima de cada barra (siempre llega a ~100%)
        for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
            pct_65 = z.get("pop_65plus_pct", 0) or 0
            if pct_65 > 0:
                fig_age.add_annotation(
                    x=zone,
                    y=100,
                    text=f"<b>{pct_65:.1f}% 65+</b>",
                    showarrow=False,
                    yshift=12,
                    font=dict(size=11),
                )

        fig_age.update_layout(
            height=400,
            xaxis_title="Zone",
            yaxis_title="Population (%)",
            yaxis=dict(range=[0, 108], ticksuffix="%"),
            legend_title="Age group",
            legend=dict(traceorder="normal"),
        )

        fig_age = apply_plotly_theme(fig_age, base, theme_colors)
        st.plotly_chart(fig_age, config=PLOTLY_SVG_CONFIG, use_container_width=True)


        # -------------------------------------------------------
        # CHANGED (2026-02-24): SECTION 3b — Demographic risk heatmap
        # Pregunta: ¿Qué zona tiene mayor densidad y vulnerabilidad?
        # Filas = métricas de riesgo, columnas = zonas A/B/C
        # -------------------------------------------------------
        st.markdown("#### 3b) Demographic risk heatmap")
        st.caption("Color = normalized intensity (0–1 vs city p95). Text = actual value.")

        # Métricas que queremos mostrar en el heatmap y sus etiquetas
        heatmap_metrics = {
            "pop_density_km2_official": "Population density (hab/km²)",
            "pop_65plus_pct":           "% aged 65+",
            "elderly_per_aed":          "Elderly per AED",
            "pop_per_aed":              "Inhabitants per AED",
            "statusindex_score":        "Social status index (1–4)",   # CHANGED (2026-04-30)
            "dynamikindex_score":       "Social dynamics index (1–3)", # CHANGED (2026-04-30)
        }

        # Valores reales por zona — extraemos del dict de cada zona
        zone_labels  = ["A", "B", "C"]
        zone_dicts   = {"A": zA, "B": zB, "C": zC}

        # Referencia de normalización: p95 de cada métrica en el df completo
        # Usamos p95 en lugar de max para evitar que outliers colapsen la escala
        def _ref_p95(col: str) -> float:
            if col not in df.columns:
                return 1.0
            s = pd.to_numeric(df[col], errors="coerce").dropna()
            if s.empty:
                return 1.0
            ref = float(s.quantile(0.95))
            return ref if ref > 0 else 1.0

        # Construimos dos matrices:
        #   z_norm  → valores normalizados [0-1] para el color
        #   z_text  → texto con el valor real para la anotación
        # CHANGED (2026-04-30): fixed normalization ranges for index metrics
        # These use theoretical min-max instead of p95 to avoid scale collapse
        # when most values cluster near the same point.
        # Format: col -> (min, max) where max is the theoretical maximum.
        FIXED_NORM_RANGES: dict[str, tuple[float, float]] = {
            "statusindex_score":  (1.0, 4.0),  # theoretical: 1=sehr niedrig, 4=hoch
            "dynamikindex_score": (1.0, 3.0),  # theoretical: 1=negativ, 3=positiv
        }

        # CHANGED (2026-04-30): Metrics where high value = good (low risk) -> invert color scale
        INVERTED_NORM_METRICS: set[str] = {
            "statusindex_score",  # 4=hoch (good) should be yellow, 1=sehr niedrig (bad) should be red
        }

        z_norm = []
        z_text = []

        for metric_key in heatmap_metrics:
            row_norm = []
            row_text = []
            if metric_key not in FIXED_NORM_RANGES:
                ref = _ref_p95(metric_key)

            for zone in zone_labels:
                raw = float(zone_dicts[zone].get(metric_key, 0.0) or 0.0)

                if metric_key in FIXED_NORM_RANGES:
                    norm_min, norm_max = FIXED_NORM_RANGES[metric_key]
                    norm_range = norm_max - norm_min
                    normalized = (raw - norm_min) / norm_range if norm_range > 0 else 0.0
                    normalized = max(0.0, min(normalized, 1.0))  # clamp to [0, 1]
                else:
                    normalized = min(raw / ref, 1.0) if ref > 0 else 0.0
                if metric_key in INVERTED_NORM_METRICS:
                    normalized = 1.0 - normalized
                row_norm.append(normalized)

                # Texto: formato limpio según el tipo de métrica
                if "pct" in metric_key:
                    row_text.append(f"{raw:.1f}%")
                elif "density" in metric_key:
                    row_text.append(f"{raw:,.0f}")
                elif metric_key in ("statusindex_score", "dynamikindex_score"):
                    row_text.append(f"{raw:.2f}")
                else:
                    row_text.append(f"{raw:,.0f}")

            z_norm.append(row_norm)
            z_text.append(row_text)

        metric_row_labels = list(heatmap_metrics.values())

        fig_heatmap = go.Figure(go.Heatmap(
            z=z_norm,
            x=zone_labels,
            y=metric_row_labels,
            colorscale="YlOrRd",        # amarillo (bajo) → rojo (alto riesgo)
            zmin=0,
            zmax=1,
            showscale=True,
            colorbar=dict(
                title="Normalized<br>intensity",
                tickvals=[0, 0.5, 1],
                ticktext=["Low", "Medium", "High"],
                thickness=14,
                len=0.7,
            ),
            hovertemplate=(
                "<b>Zone %{x}</b><br>"
                "%{y}<br>"
                "Intensity: %{z:.2f}<extra></extra>"
            ),
        ))
        # CHANGED (2026-02-25): anotaciones con color adaptativo por celda.
        # Umbral 0.45: por debajo → fondo claro → texto oscuro.
        #              por encima → fondo naranja/rojo → texto blanco.
        annotations = []
        for row_idx, (metric_key, row_text_vals) in enumerate(
            zip(heatmap_metrics.keys(), z_text)
        ):
            for col_idx, (zone, text_val) in enumerate(zip(zone_labels, row_text_vals)):
                norm_val = z_norm[row_idx][col_idx]

                # Color del texto: oscuro para fondos claros, blanco para fondos oscuros
                font_color = "#1f2937" if norm_val < 0.45 else "#ffffff"

                annotations.append(dict(
                    x=zone,
                    y=metric_row_labels[row_idx],
                    text=f"<b>{text_val}</b>",
                    showarrow=False,
                    font=dict(size=13, color=font_color),
                    xref="x",
                    yref="y",
                ))

        fig_heatmap.update_layout(annotations=annotations)

        fig_heatmap = apply_plotly_theme(fig_heatmap, base, theme_colors)

        st.plotly_chart(fig_heatmap, config=PLOTLY_SVG_CONFIG, use_container_width=True)

        st.markdown("<div style='height: 1.0rem;'></div>", unsafe_allow_html=True)
        st.markdown("---")
        st.markdown("<div style='height: 0.75rem;'></div>", unsafe_allow_html=True)
        st.markdown("### 4) Social context")
        st.caption(
            "How do the zones compare socioeconomically? "
            "Status = current social level (1=very low … 4=high). "
            "Dynamics = trend over last 3 years (1=worsening … 3=improving)."
        )

        # Guard: skip section 4 charts if no zone has valid scores
        any_zone_has_scores = any(
            float(z.get("statusindex_score") or 0) > 0
            for z in [zA, zB, zC]
        )

        if any_zone_has_scores:
            # --- 4a) GROUPED BAR ---
            st.markdown("#### 4a) Social status and dynamics vs Hamburg average")
            st.caption(
                "How far is each zone from the Hamburg city average? "
                "Status = current social level (1=very low … 4=high). "
                "Dynamics = trend over last 3 years (1=worsening … 3=improving). "
                "Dashed line = Hamburg population-weighted average."
            )

            metrics_4a = {
                "statusindex_score":  "Social status (1–4)",
                "dynamikindex_score": "Social dynamics (1–3)",
            }

            rows_4a = []
            for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
                for col, label in metrics_4a.items():
                    rows_4a.append({
                        "zone":   zone,
                        "metric": label,
                        "value":  round(float(z.get(col, 0.0) or 0.0), 3),
                    })
            df_4a = pd.DataFrame(rows_4a)

            fig_4a = px.bar(
                df_4a,
                x="metric",
                y="value",
                color="zone",
                barmode="group",
                color_discrete_map=ZONE_COLORS,
                labels={"metric": "Index", "value": "Score", "zone": "Zone"},
            )

            ref_values = {
                "Social status (1–4)":    ref_status,
                "Social dynamics (1–3)":  ref_dynamik,
            }
            for metric_label, ref_val in ref_values.items():
                if ref_val != ref_val:  # NaN
                    continue
                fig_4a.add_trace(go.Scatter(
                    x=[metric_label],
                    y=[ref_val],
                    mode="markers",
                    marker=dict(
                        symbol="line-ew",
                        size=32,
                        color="black",
                        line=dict(color="black", width=2),
                    ),
                    name="Hamburg avg",
                    showlegend=(metric_label == "Social status (1–4)"),
                    hovertemplate=f"Hamburg avg: {ref_val:.2f}<extra></extra>",
                ))

            fig_4a.update_layout(
                height=380,
                xaxis_title="Index",
                yaxis_title="Score",
                yaxis=dict(range=[0, 4.3]),
                legend_title="Zone",
            )
            fig_4a = apply_plotly_theme(fig_4a, base, theme_colors)
            st.plotly_chart(fig_4a, config=PLOTLY_SVG_CONFIG, use_container_width=True)

            # --- 4b) QUADRANT SCATTER ---
            st.markdown("<div style='height: 0.5rem;'></div>", unsafe_allow_html=True)
            st.markdown("#### 4b) Socioeconomic positioning — status vs dynamics")
            st.caption(
                "Each point = one zone. "
                "X axis = current social status. Y axis = recent trend. "
                "Dashed lines = Hamburg city averages. "
                "Top-right = high status & improving (low urgency). "
                "Bottom-left = low status & worsening (highest priority)."
            )

            all_status  = [float(z.get("statusindex_score",  0) or 0)
                           for z in [zA, zB, zC]
                           if float(z.get("statusindex_score", 0) or 0) > 0]
            all_dynamik = [float(z.get("dynamikindex_score", 0) or 0)
                           for z in [zA, zB, zC]
                           if float(z.get("dynamikindex_score", 0) or 0) > 0]

            if ref_status  == ref_status:  all_status.append(ref_status)
            if ref_dynamik == ref_dynamik: all_dynamik.append(ref_dynamik)

            def _axis_range(vals: list, v_min: float, v_max: float) -> list:
                if not vals:
                    return [v_min - 0.1, v_max + 0.1]
                lo, hi = min(vals), max(vals)
                pad = max((hi - lo) * 0.35, 0.3)
                return [max(v_min - 0.1, lo - pad), min(v_max + 0.1, hi + pad)]

            x_range = _axis_range(all_status,  1.0, 4.0)
            y_range = _axis_range(all_dynamik, 1.0, 3.0)

            mx = ref_status  if ref_status  == ref_status  else 2.5
            my = ref_dynamik if ref_dynamik == ref_dynamik else 2.0

            fig_quad = go.Figure()

            quad_defs = [
                (mx, x_range[1], my, y_range[1], "rgba(34,197,94,0.08)"),
                (x_range[0], mx, my, y_range[1], "rgba(251,191,36,0.08)"),
                (mx, x_range[1], y_range[0], my, "rgba(251,191,36,0.08)"),
                (x_range[0], mx, y_range[0], my, "rgba(239,68,68,0.10)"),
            ]
            for x0, x1, y0, y1, clr in quad_defs:
                fig_quad.add_shape(
                    type="rect", x0=x0, x1=x1, y0=y0, y1=y1,
                    fillcolor=clr, line_width=0, layer="below",
                )

            fig_quad.add_vline(
                x=mx, line_dash="dot", line_color="gray", line_width=1.5,
            )
            fig_quad.add_hline(
                y=my, line_dash="dot", line_color="gray", line_width=1.5,
            )

            fig_quad.add_annotation(
                x=mx, y=y_range[1],
                text=f"HH status avg {mx:.2f}",
                showarrow=False, yanchor="top",
                font=dict(size=10, color="gray"), xshift=4,
            )
            fig_quad.add_annotation(
                x=x_range[1], y=my,
                text=f"HH dynamics avg {my:.2f}",
                showarrow=False, xanchor="right",
                font=dict(size=10, color="gray"), yshift=10,
            )

            x_mid_left  = (x_range[0] + mx) / 2
            x_mid_right = (mx + x_range[1]) / 2
            y_mid_top   = (my + y_range[1]) / 2
            y_mid_bot   = (y_range[0] + my) / 2

            for (x, y, txt) in [
                (x_mid_right, y_mid_top, "High status & improving"),
                (x_mid_left,  y_mid_top, "Low status & improving"),
                (x_mid_right, y_mid_bot, "High status & worsening"),
                (x_mid_left,  y_mid_bot, "Low status & worsening ⚠️"),
            ]:
                fig_quad.add_annotation(
                    x=x, y=y, text=txt, showarrow=False,
                    font=dict(size=10, color="gray"), opacity=0.8,
                )

            for zone, z in [("A", zA), ("B", zB), ("C", zC)]:
                sx = float(z.get("statusindex_score",  0.0) or 0.0)
                dy = float(z.get("dynamikindex_score", 0.0) or 0.0)
                if sx == 0.0 and dy == 0.0:
                    continue
                sl = z.get("statusindex_label",  "—") or "—"
                dl = z.get("dynamikindex_label", "—") or "—"

                fig_quad.add_trace(go.Scatter(
                    x=[sx], y=[dy],
                    mode="markers+text",
                    name=f"Zone {zone}",
                    marker=dict(
                        color=ZONE_COLORS[zone], size=20,
                        line=dict(color="white", width=2),
                    ),
                    text=[f"Zone {zone}"],
                    textposition="top center",
                    textfont=dict(size=12),
                    customdata=[[zone, sx, dy, sl, dl]],
                    hovertemplate=(
                        "<b>Zone %{customdata[0]}</b><br>"
                        "Status: %{customdata[1]:.2f} (%{customdata[3]})<br>"
                        "Dynamics: %{customdata[2]:.2f} (%{customdata[4]})"
                        "<extra></extra>"
                    ),
                ))

            fig_quad.update_layout(
                height=460,
                xaxis=dict(
                    title="Social status index (1 = very low … 4 = high)",
                    range=x_range,
                ),
                yaxis=dict(
                    title="Social dynamics index (1 = worsening … 3 = improving)",
                    range=y_range,
                ),
                legend_title="Zone",
            )
            fig_quad = apply_plotly_theme(fig_quad, base, theme_colors)
            st.plotly_chart(fig_quad, config=PLOTLY_SVG_CONFIG, use_container_width=True)
        else:
            st.info("Select at least one zone to see the social context charts.")

if __name__ == "__main__":
    main()
