# Data source: Hamburg Sozialmonitoring (Social status & dynamics KPI)

This note documents where the "Social status and dynamics vs Hamburg average"
KPI (`statusindex_score`, `dynamikindex_score` in [`aed_kpis/sozialmonitoring.py`](../aed_kpis/sozialmonitoring.py))
comes from, what it actually measures, and how it is aggregated in this app.

**It is not SOEP** (the German Socio-Economic Panel, a household survey run by
DIW Berlin). It is an administrative/statistical monitoring instrument run by
the City of Hamburg for urban planning purposes.

## What it is

**Sozialmonitoring Integrierte Stadtteilentwicklung** — a small-area social
observation system run since 2010 by the *Behörde für Stadtentwicklung und
Wohnen (BSW)* to identify neighbourhoods that may need support under the
*Rahmenprogramm Integrierte Stadtteilentwicklung (RISE)*.

- Overview page: https://www.hamburg.de/politik-und-verwaltung/behoerden/behoerde-fuer-stadtentwicklung-und-wohnen/themen/stadtentwicklung/integrierte-stadtteilentwicklung/sozialmonitoring-286416
- Annual reports (2010–2025, PDF): https://www.hamburg.de/sozialmonitoring/
- Methodology chapter ("Hamburger Indexverfahren", pp. 74–84), still cited as
  the reference by the 2025 report: https://www.hamburg.de/resource/blob/155684/2efc4912c4d66184eb209835c8d32d02/sozialmonitoring-bericht-2014-data.pdf
- Metadata record (contact, license): https://metaver.de/trefferanzeige?docuuid=92BCB98D-47E1-4FC6-858E-7DF6DE9C1FD8
- Transparenzportal dataset page: https://suche.transparenz.hamburg.de/dataset/sozialmonitoring-integrierte-stadtteilentwicklung-hamburg-karte-gesamtindex19

## API used by this app

- Landing page: https://api.hamburg.de/datasets/v1/sozialmonitoring
- OpenAPI spec: https://api.hamburg.de/datasets/v1/sozialmonitoring/api?f=json
- Collection (endpoint used in `_fetch_sozialmonitoring_raw`):
  https://api.hamburg.de/datasets/v1/sozialmonitoring/collections/sozialmonitoring/items

The API exposes one row per **Statistisches Gebiet** (sub-district statistical
area, ~941 in Hamburg, ~2,200 residents each; only areas with ≥300 residents
are analysed). It only returns the **final composite class labels**
(`statusindex`, `dynamikindex`, `gesamtindex`) — not the seven raw indicators
or the underlying z-scores. Those are only published in the annual report
PDFs (Anhang II: "Indikatoren auf Ebene der Statistischen Gebiete (z-Werte)").

## The seven "Aufmerksamkeitsindikatoren"

Each is measured both as a current value (**status indicator**, S1–S7) and,
except S7, as a 3-year change (**dynamics indicator**, D1–D6):

| # | Indicator | Status measured at | Dynamics = change vs. |
|---|---|---|---|
| S1/D1 | % of children/youth (<18) with a migration background | current year-end | 3 years earlier |
| S2/D2 | % of children of single parents (<18) | current year-end | 3 years earlier |
| S3/D3 | % of SGB-II recipients (total population) | current year-end | 3 years earlier |
| S4/D4 | % unemployed (age 15–65) | current year-end | 3 years earlier |
| S5/D5 | % of children (<15) in minimum income support (SGB II, not employable) | current year-end | 3 years earlier |
| S6/D6 | % of elderly (65+) receiving old-age minimum income support (SGB XII) | current year-end | 3 years earlier |
| S7 | % of school leavers without a degree or with only Haupt-/Realschulabschluss | sum of last 3 school years | *(no dynamics — case numbers too small)* |

Sources: Melderegister, Bundesagentur für Arbeit (pseudonymised), Sozialbehörde
Hamburg, Institut für Bildungsmonitoring — compiled by **Statistikamt Nord**.

## How the index is calculated ("Hamburger Indexverfahren")

1. For each of the 7 status indicators (and 6 dynamics indicators), compute
   the mean (μ) and standard deviation (σ) across all Statistische Gebiete.
2. Standardise every area's value to a **z-score**: `z = (x − μ) / σ`.
   A positive z-score = worse than the city average (more unemployment, etc.).
3. **Statussumme** = sum of the 7 status z-scores per area.
   **Dynamiksumme** = sum of the 6 dynamics z-scores per area.
4. Classify each area by how many standard deviations its sum is from 0.
   Thresholds are recalculated every year from that year's own SD — the
   table below is the worked example from the 2014 report:

   | Statusindex class | Range |
   |---|---|
   | Hoch (high) | > −1.0 SD |
   | Mittel (medium) | −1.0 to +1.0 SD |
   | Niedrig (low) | +1.0 to +1.5 SD |
   | Sehr niedrig (very low) | > +1.5 SD |

   | Dynamikindex class | Range |
   |---|---|
   | Positiv | > −1.0 SD |
   | Stabil | −1.0 to +1.0 SD |
   | Negativ | > +1.0 SD |

5. **Gesamtindex** = combination of the Status- and Dynamikindex classes
   (e.g. "very low status, stable dynamics").

Because the standardisation is redone each year against that year's own
citywide distribution, **absolute year-to-year comparisons of the composite
indices are not meaningful** — only the relative position of an area vs. the
same year's Hamburg average is. This is a limitation of the method noted in
the report itself, not of this app.

## How this app aggregates it

The API gives categorical labels per Statistisches Gebiet, not the z-scores.
`aed_kpis/sozialmonitoring.py` maps them to an ordinal number
(`sehr niedrig=1 … hoch=4`, `negativ=1 … positiv=3`) and takes a
**population-weighted mean** to roll them up from Statistisches Gebiet →
Stadtteil, and again from Stadtteil → zone (A/B/C) in `aed_kpis/kpis.py`.
The "Hamburg average" reference line shown in the KPI charts is the same
population-weighted mean computed over all Stadtteile.

This ordinal-mean approach is an approximation adopted because the raw
z-scores/sums aren't available via the API — it preserves ranking but is not
the same statistic BSW itself uses for its official area classifications.

## License

Datenlizenz Deutschland – Namensnennung 2.0, attributed to Freie und
Hansestadt Hamburg, Behörde für Stadtentwicklung und Wohnen.
