"""
sozialmonitoring.py
===================
Data source: Hamburg Sozialmonitoring Integrierte Stadtteilentwicklung
API endpoint: https://api.hamburg.de/datasets/v1/sozialmonitoring/collections/sozialmonitoring/items
              ?f=json&limit=1000&filter=jahr={year}&filter-lang=cql2-text

Aggregation method:
  The API returns one row per Statistische Gebiet (sub-district statistical area).
  Scores are aggregated to Stadtteil level using a weighted mean by bevoelkerung
  (population count per statistical area).  Rows with missing/zero bevoelkerung
  or unrecognized index values are silently skipped.

Why only statusindex and dynamikindex are available:
  The Hamburg OGC API exposes only the composite index values (statusindex,
  dynamikindex, gesamtindex) — not the 7 raw indicator fields used to compute
  them.  The raw indicators are only accessible via the HTML portal.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

logger = logging.getLogger(__name__)

_BASE      = "https://api.hamburg.de/datasets/v1/sozialmonitoring"
_ITEMS_URL = f"{_BASE}/collections/sozialmonitoring/items"

_STATUS_MAP    = {"sehr niedrig": 1, "niedrig": 2, "mittel": 3, "hoch": 4}
_DYNAMIK_MAP   = {"negativ": 1, "stabil": 2, "positiv": 3}
_STATUS_LABEL  = {1: "sehr niedrig", 2: "niedrig", 3: "mittel", 4: "hoch"}
_DYNAMIK_LABEL = {1: "negativ", 2: "stabil", 3: "positiv"}

# CHANGED (2026-04-30):
# OSM name → exact API stadtteil name when the two differ (e.g. "Hamburg-" prefix)
MANUAL_NAME_MAP: dict[str, str] = {
    "Altstadt": "Hamburg-Altstadt",
}

# CHANGED (2026-04-30):
MERGED_SOZIALMONITORING: dict[str, str] = {
    # OSM name (missing) → API partner name (present)
    # These Stadtteile are not covered by Sozialmonitoring individually.
    # We copy the partner's index scores (not split, because these are
    # quality indices, not population sums).
    "Altenwerder": "Moorburg",
    "Gut Moor":    "Neuland",
    "Steinwerder": "Kleiner Grasbrook",
    "Waltershof":  "Finkenwerder",
}


@dataclass(frozen=True)
class SozialdatenLoadReport:
    used_cache:  bool
    out_path:    str
    n_rows:      int
    n_unmatched: int
    n_copied:    int  # Stadtteile filled by partner copy


# ---------------------------------------------------------------------------
# Name normalisation helpers (copied from population.py — intentionally not
# imported so both modules remain independently loadable)
# ---------------------------------------------------------------------------

def _normalize_name(s: str) -> str:
    s = unicodedata.normalize("NFC", s).strip()
    s = s.replace("ß", "ss")
    s = s.lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _name_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _normalize_name(s))


# ---------------------------------------------------------------------------
# API fetch with offset pagination
# ---------------------------------------------------------------------------

def _fetch_sozialmonitoring_raw(year: int, timeout: int = 60) -> list[dict]:
    """
    Downloads all features for *year* from the Sozialmonitoring OGC API using
    CQL2-text filtering and offset/limit pagination.
    Returns a list of properties dicts (geometry is discarded).
    Raises RuntimeError on HTTP error or empty result.
    """
    session = requests.Session()
    session.headers.update({"User-Agent": "aed_kpis/1.0 (local project)"})

    all_rows: list[dict] = []
    offset    = 0
    page_size = 1000

    while True:
        params = {
            "f":           "json",
            "limit":       page_size,
            "offset":      offset,
            "filter":      f"jahr={year}",
            "filter-lang": "cql2-text",
        }

        try:
            r = session.get(_ITEMS_URL, params=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            raise RuntimeError(
                f"Sozialmonitoring API error (offset={offset}, year={year}): {exc}\n"
                f"URL: {_ITEMS_URL}"
            ) from exc

        features = data.get("features") or []
        if not features:
            break

        all_rows.extend(f.get("properties") or {} for f in features)

        logger.debug(
            "Sozialmonitoring page: offset=%d, page_size=%d, total_so_far=%d",
            offset, len(features), len(all_rows),
        )

        if len(features) < page_size:
            break
        offset += page_size

    if not all_rows:
        raise RuntimeError(
            f"Sozialmonitoring API returned no features for jahr={year}."
        )

    logger.info("Sozialmonitoring: %d raw rows fetched for year=%d", len(all_rows), year)
    return all_rows


# ---------------------------------------------------------------------------
# Aggregation: Statistische Gebiete → Stadtteile
# ---------------------------------------------------------------------------

def _aggregate_to_stadtteil(rows: list[dict]) -> pd.DataFrame:
    """
    Aggregates per-Statistische-Gebiet rows to Stadtteil level.

    For each Stadtteil computes population-weighted means of statusindex and
    dynamikindex numeric scores, then reconstructs a label from the nearest
    integer.  Rows with bevoelkerung <= 0 or unrecognised index values are
    skipped with a warning.

    Output columns:
      stadtteil, statusindex_score, statusindex_label,
      dynamikindex_score, dynamikindex_label,
      bevoelkerung_sozial, n_statgeb
    """
    _empty = pd.DataFrame(columns=[
        "stadtteil", "statusindex_score", "statusindex_label",
        "dynamikindex_score", "dynamikindex_label",
        "bevoelkerung_sozial", "n_statgeb",
    ])

    records = []
    for row in rows:
        stadtteil = str(row.get("stadtteil", "")).strip()
        if not stadtteil:
            continue

        try:
            bev = float(row.get("bevoelkerung") or 0)
        except (TypeError, ValueError):
            bev = 0.0
        if bev <= 0:
            continue

        status_raw  = str(row.get("statusindex",  "")).strip().lower()
        dynamik_raw = str(row.get("dynamikindex", "")).strip().lower()

        status_num  = _STATUS_MAP.get(status_raw)
        dynamik_num = _DYNAMIK_MAP.get(dynamik_raw)

        if status_num is None or dynamik_num is None:
            logger.warning(
                "Unrecognised index values: statusindex=%r dynamikindex=%r — row skipped",
                status_raw, dynamik_raw,
            )
            continue

        records.append({
            "stadtteil":   stadtteil,
            "statgeb":     str(row.get("statgeb", "")),
            "status_num":  status_num,
            "dynamik_num": dynamik_num,
            "bevoelkerung": bev,
        })

    if not records:
        return _empty

    df = pd.DataFrame(records)

    def _wavg(grp: pd.DataFrame, val_col: str) -> float:
        w = grp["bevoelkerung"]
        return float((grp[val_col] * w).sum() / w.sum())

    agg_rows = []
    for stadtteil, grp in df.groupby("stadtteil", sort=True):
        status_score  = _wavg(grp, "status_num")
        dynamik_score = _wavg(grp, "dynamik_num")

        agg_rows.append({
            "stadtteil":           stadtteil,
            "statusindex_score":   status_score,
            "statusindex_label":   _STATUS_LABEL.get(round(status_score),  "mittel"),
            "dynamikindex_score":  dynamik_score,
            "dynamikindex_label":  _DYNAMIK_LABEL.get(round(dynamik_score), "stabil"),
            "bevoelkerung_sozial": float(grp["bevoelkerung"].sum()),
            "n_statgeb":           int(len(grp)),
        })

    return pd.DataFrame(agg_rows)


# ---------------------------------------------------------------------------
# Public builder
# ---------------------------------------------------------------------------

def build_sozialmonitoring_df(
    osm_stadtteile_names: list[str],
    year: int = 2025,
    timeout: int = 60,
) -> tuple[pd.DataFrame, int, int]:
    """
    Fetches and aggregates Sozialmonitoring data matched to OSM Stadtteile.

    Matching priority:
      1. MANUAL_NAME_MAP — direct name fixes (e.g. Altstadt → Hamburg-Altstadt)
      2. Normalised key match — handles umlauts, spacing, punctuation
      3. MERGED_SOZIALMONITORING — copy scores from a known partner Stadtteil
      4. NaN row — truly unmatched (only Neuwerk in practice)

    Returns (df, n_unmatched, n_copied).
    """
    raw_rows = _fetch_sozialmonitoring_raw(year=year, timeout=timeout)
    api_df   = _aggregate_to_stadtteil(raw_rows)

    api_lookup: dict[str, str] = {
        _name_key(name): name for name in api_df["stadtteil"].tolist()
    }

    result_rows: list[dict] = []
    n_unmatched = 0

    # --- Main pass: direct and MANUAL_NAME_MAP matches ---
    for osm_name in osm_stadtteile_names:
        lookup_name = MANUAL_NAME_MAP.get(osm_name, osm_name)
        api_name    = api_lookup.get(_name_key(lookup_name))

        if api_name is not None:
            row = api_df[api_df["stadtteil"] == api_name].iloc[0].to_dict()
            row["stadtteil"] = osm_name  # normalise to OSM name as join key
            result_rows.append(row)
        elif osm_name in MERGED_SOZIALMONITORING:
            pass  # deferred to second pass below
        else:
            logger.warning("Sozialmonitoring: no match for OSM Stadtteil '%s'", osm_name)
            n_unmatched += 1
            result_rows.append({
                "stadtteil":           osm_name,
                "statusindex_score":   float("nan"),
                "statusindex_label":   None,
                "dynamikindex_score":  float("nan"),
                "dynamikindex_label":  None,
                "bevoelkerung_sozial": float("nan"),
                "n_statgeb":           float("nan"),
                "source":              "no_match",
            })

    # --- Second pass: partner copy for MERGED_SOZIALMONITORING ---
    score_cols = [
        "statusindex_score", "statusindex_label",
        "dynamikindex_score", "dynamikindex_label",
        "bevoelkerung_sozial", "n_statgeb",
    ]

    # Build lookup from already-matched rows (partner names are plain API names)
    aggregated_lookup = {
        row["stadtteil"]: row
        for row in result_rows
        if row.get("stadtteil") in MERGED_SOZIALMONITORING.values()
    }

    n_copied = 0
    for osm_name, partner_api_name in MERGED_SOZIALMONITORING.items():
        if osm_name not in osm_stadtteile_names:
            continue
        # Skip if already matched in the main pass
        if any(r["stadtteil"] == osm_name for r in result_rows):
            continue

        partner_row = aggregated_lookup.get(partner_api_name)
        if partner_row is None:
            logger.warning(
                "Sozialmonitoring: partner '%s' not found for '%s'. "
                "Leaving as NaN.",
                partner_api_name, osm_name,
            )
            continue

        copied = {col: partner_row.get(col) for col in score_cols}
        copied["stadtteil"] = osm_name
        copied["source"]    = f"copied_from:{partner_api_name}"
        result_rows.append(copied)
        n_copied += 1
        logger.info(
            "Sozialmonitoring: '%s' scores copied from partner '%s' "
            "(statusindex=%.2f, dynamikindex=%.2f)",
            osm_name, partner_api_name,
            copied.get("statusindex_score", float("nan")),
            copied.get("dynamikindex_score", float("nan")),
        )

    result_df = pd.DataFrame(result_rows)
    logger.info(
        "build_sozialmonitoring_df: %d Stadtteile, %d unmatched, %d partner-copied",
        len(result_df), n_unmatched, n_copied,
    )
    return result_df, n_unmatched, n_copied


# ---------------------------------------------------------------------------
# Cache (parquet) — same pattern as load_or_build_population_df
# ---------------------------------------------------------------------------

def load_or_build_sozialmonitoring_df(
    *,
    osm_stadtteile_names: list[str],
    out_path: Path,
    force_rebuild: bool = False,
    year: int = 2025,
    timeout: int = 60,
) -> tuple[pd.DataFrame, SozialdatenLoadReport]:

    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not force_rebuild:
        df = pd.read_parquet(out_path)
        rep = SozialdatenLoadReport(
            used_cache=True,
            out_path=str(out_path),
            n_rows=len(df),
            n_unmatched=0,
            n_copied=0,
        )
        logger.info(
            "Sozialmonitoring loaded from cache: %s (%d rows)", out_path, len(df)
        )
        return df, rep

    logger.info(
        "Building Sozialmonitoring from Hamburg OGC API (jahr=%d)...", year
    )
    df, n_unmatched, n_copied = build_sozialmonitoring_df(
        osm_stadtteile_names=osm_stadtteile_names,
        year=year,
        timeout=timeout,
    )

    df.to_parquet(out_path, index=False)

    rep = SozialdatenLoadReport(
        used_cache=False,
        out_path=str(out_path),
        n_rows=len(df),
        n_unmatched=n_unmatched,
        n_copied=n_copied,
    )
    return df, rep
