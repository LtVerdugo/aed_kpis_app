# AED KPIs App

A Streamlit application for visualising regional indicators relating to the coverage of automated external defibrillators (AEDs) and emergency services in Hamburg.

## Project structure

aed_kpis_app/
├── app/
│   └── streamlit_kpis.py
├── aed_kpis/
│   ├── __init__.py
│   ├── aeds_cache.py
│   ├── bezirke.py
│   ├── cache_utils.py
│   ├── config.py
│   ├── drone_no_fly_cache.py
│   ├── emergency_cache.py
│   ├── io.py
│   ├── kpis.py
│   ├── population.py
│   ├── sozialmonitoring.py
│   ├── stadtteile.py
│   └── utils.py
├── data/
│   └── processed/
│       ├── hamburg_aeds.geojson
│       ├── hamburg_bezirke.geojson
│       ├── hamburg_drone_no_fly.geojson
│       ├── hamburg_emergency_services.geojson
│       ├── hamburg_sozialmonitoring.parquet
│       ├── hamburg_stadtteile.geojson
│       └── hamburg_population_stadtteile.parquet
├── docs/
│   └── sozialmonitoring.md
├── styles.css
├── requirements.txt
└── .gitignore

## Requirements

Install dependencies:

```bash
pip install -r requirements.txt
```

## Run the app

```bash
streamlit run app/streamlit_kpis.py
```

## Data

The application uses prebuilt cache files stored in data/processed/ to ensure faster startup and avoid recomputing layers during launch.


## Methodological note

This app uses the official Hamburg dataset "Drohnenflugverbotszonen Hamburg" as a spatial reference layer for visualization and zone-based analysis. According to the official metadata, the dataset was last updated on **2021-12-22**, while the metadata record itself was updated on **2026-01-28**. This distinction is important: a recent metadata update does not necessarily mean that the spatial content was updated at the same time.

The dataset is published under **Datenlizenz Deutschland Namensnennung 2.0** and attributed to **Freie und Hansestadt Hamburg, Polizei Hamburg**. It is therefore considered an appropriate official source for exploratory geospatial analysis in this project. However, it should not be treated as a definitive real-time legal confirmation for operational drone flight decisions.

The "Social status and dynamics vs Hamburg average" KPI is built from the City of Hamburg's **Sozialmonitoring Integrierte Stadtteilentwicklung** (not the SOEP household panel). See [docs/sozialmonitoring.md](docs/sozialmonitoring.md) for the data source, the seven underlying indicators, the "Hamburger Indexverfahren" methodology, and how this app aggregates it.