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
│   ├── emergency_cache.py
│   ├── io.py
│   ├── kpis.py
│   ├── population.py
│   ├── stadtteile.py
│   └── utils.py
├── data/
│   └── processed/
│       ├── hamburg_aeds.geojson
│       ├── hamburg_bezirke.geojson
│       ├── hamburg_emergency_services.geojson
│       ├── hamburg_stadtteile.geojson
│       └── hamburg_population_stadtteile.parquet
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
