"""SrV 2023 modal split over ALL trips of the residents, with household-clustered uncertainty (eqasim-bs#23, ADR-0317).

The committed table ``srv2023_modal_split.csv`` is the observed modal split the mode-choice calibration compares
with. ``srv2023_mode_by_distance_band.csv`` (ADR-0145) cannot serve that purpose: it leaves out every trip without
a valid GIS length, and those trips have another mode mix.

Unit: trip. Weight: ``GEWICHT_W_ZENSUS`` (ADR-0055) times the respondent's school factor (ADR-0253, ADR-0285);
the extractor applies the factor. Universe: reporting days that are an average weekday (``MITTL_WERKTAG`` = 1,
Tuesday to Thursday). Mode: ``E_HVM_5``, the survey's own main-mode hierarchy. A trip without a known main mode is
dropped and counted. Nothing else is dropped: a trip without a valid GIS length, with an unknown purpose, or with
an end outside the region counts.

Rows (``dimension`` / ``category``):

* ``region`` / ``all`` -- the surveyed municipalities together, the headline split;
* ``kreis`` / 5-digit code of the household's municipality (the surveyed municipalities only, not the whole Kreis);
* ``purpose_group`` / work, education, other -- ``srv_mode_by_distance_band.purpose_group_of``: business trips are
  work, a trip to home takes the group of its origin; a trip of unknown purpose is in none of them;
* ``distance_band`` / ``BAND_EDGES_KM`` in straight-line km (GIS length / detour factor), plus ``no_valid_length``, so
  that the bands add up to ``region``, as the Kreise do. Valid is the
  survey's flag ``GIS_LAENGE_GUELTIG``: most trips without it do have a computed length, and no valid trip is 100 km
  (routed) or longer, so the open top band ends there;
* ``variant`` -- the region under ONE changed definition (see ``VARIANTS``), to show what a definition is worth.

Uncertainty: trips of one household are not independent, so the standard error is the linearised (Taylor) one of a
ratio with the household as the sampling unit within the study area ``ST_CODE``. ASSUMPTION: the study areas are the
strata of the sample; the codebook names them, but does not describe the sampling. Every responding household is in
the variance, also one without a trip in the cell. The interval follows Korn and Graubard: Clopper-Pearson with the
effective sample size p(1-p)/se^2, at most the number of trips and without their degrees-of-freedom factor. It stays
inside 0 to 1. At a share of 0 or 1, where se is 0, the Kish effective number of households replaces it, so that the
interval keeps a width. Not covered: the error of the expansion weights and the school factors (taken as fixed),
nonresponse and reporting error.

Disclosure: no value rests on one to nine households (``MIN_DISCLOSURE_HOUSEHOLDS``). That holds for the cell and for the
users of every single mode in it; the builder raises when a value would break it, it never prints or blanks one. So
trips of unknown purpose have no row (they are counted in the header), the top distance band starts at 20 km, and the
bands from 10 km on carry walking and cycling as one mode, ``walk_bicycle``. Blanking single values would not do:
the modes of a cell add up to one, so a single missing share could be computed from the others. The older table
``srv2023_mode_by_distance_band.csv`` does not follow this rule (ADR-0317, decision 4).
"""
from __future__ import annotations

import logging
import os

import numpy as np
import pandas as pd
from scipy import stats

from braunschweig.calibration.srv_distance_targets import kreis_from_ags
from braunschweig.calibration.srv_mode_by_distance_band import (
    DEFAULT_DETOUR_FACTOR, MODE_BY_E_HVM_5, purpose_group_of)
from braunschweig.calibration.srv_mode_by_distance_band_table import MODES, PURPOSE_GROUPS, band_label
from braunschweig.calibration.srv_participation_universe import MIN_DISCLOSURE_HOUSEHOLDS

logger = logging.getLogger(__name__)

TABLE_FILE_NAME = "srv2023_modal_split.csv"
#: Car driver plus car passenger. A sixth row per cell, because its interval cannot be derived from the two.
CAR_COMBINED = "car_combined"
TABLE_COLUMNS = ["dimension", "category", "mode", "share", "se", "ci95_low", "ci95_high", "n_trips", "n_persons",
                 "n_households"]
#: Walking and cycling together, in the distance bands from POOL_ACTIVE_FROM_KM on (see "Disclosure").
WALK_BICYCLE = "walk_bicycle"
POOLED_MODES = (WALK_BICYCLE,) + tuple(mode for mode in MODES if mode not in ("walk", "bicycle"))
MEMBERS = {WALK_BICYCLE: ("walk", "bicycle"), CAR_COMBINED: ("car", "car_passenger")}
BAND_EDGES_KM = (0.0, 5.0, 10.0, 15.0, 20.0, float("inf"))
POOL_ACTIVE_FROM_KM = 10.0
NO_VALID_LENGTH = "no_valid_length"
UNKNOWN_PURPOSE = "unknown"
AVERAGE_WEEKDAY = 1          # MITTL_WERKTAG
OWN_WORKPLACE_CODE = 1       # V_ZWECK "Eigener Arbeitsplatz"
BUSINESS_CODE = 2            # V_ZWECK "Anderer Dienstort/-weg"
HOME_CODE = 19               # V_ZWECK "Eigene Wohnung"
SCHOOL_START_AGE = 6
CONFIDENCE = 0.95

#: One changed definition per variant, everything else as in ``region``.
VARIANTS = {
    "plain_weight": "GEWICHT_W_ZENSUS without the school factor",
    "valid_gis_length": "only trips with GIS_LAENGE_GUELTIG > 0, the base of srv2023_mode_by_distance_band.csv",
    "srv_valid_trip": "only trips the survey flags as valid (E_WEG_GUELTIG: duration and length given, below 100 km)",
    "both_ends_in_region": "only trips that start and end in one of the eight Kreise of the model region "
                          "(a trip with an unknown municipality at either end is left out)",
    "without_business": "without business trips (to another place of work, V_ZWECK 2, and from there home or to the own workplace)",
    "business_only": "only these business trips",
    "without_business_between_work": "without business trips between two stays at work (origin and destination purpose 1 or 2, "
                                     "at least one of them 2); business trips from and to home stay in",
    "age_6_plus": "only persons aged 6 or older (an unknown age is left out)",
}

TRIP_COLUMNS = ["HHNR", "PNR", "WNR", "V_ZWECK", "E_START_ZWECK", "E_HVM_5", "GIS_LAENGE", "GIS_LAENGE_GUELTIG",
                "GEWICHT_W_ZENSUS", "MITTL_WERKTAG", "E_WEG_GUELTIG", "V_START_AGS", "V_ZIEL_AGS"]
HOUSEHOLD_COLUMNS = ["HHNR", "ST_CODE", "AGS", "MITTL_WERKTAG"]
PERSON_COLUMNS = ["HHNR", "PNR", "V_ALTER"]
_LOGICAL = {"WAHR": True, "TRUE": True, "-1": True, "FALSCH": False, "FALSE": False, "0": False}


def _require(frame: pd.DataFrame, columns: list, name: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"[srv_modal_split] the {name} frame lacks the columns {missing}")


def prepare_trips(trips: pd.DataFrame, persons: pd.DataFrame, households: pd.DataFrame, model_kreise,
                  *, detour_factor: float = DEFAULT_DETOUR_FACTOR) -> tuple:
    """The trips with a known main mode and the attributes the table needs, plus the selection counts.

    ``trips`` carries the corrected weight in ``GEWICHT_W_ZENSUS`` and the survey's own one in ``plain_weight``.
    """
    _require(trips, TRIP_COLUMNS + ["plain_weight"], "trips")
    _require(persons, PERSON_COLUMNS, "persons")
    _require(households, HOUSEHOLD_COLUMNS, "households")
    if not detour_factor > 0:
        raise ValueError(f"detour_factor must be > 0, got {detour_factor!r}")
    if not (trips["MITTL_WERKTAG"].eq(AVERAGE_WEEKDAY).all() and households["MITTL_WERKTAG"].eq(AVERAGE_WEEKDAY).all()):
        raise ValueError("[srv_modal_split] a reporting day is not an average weekday (MITTL_WERKTAG 1)")
    if trips.duplicated(["HHNR", "PNR", "WNR"]).any():
        raise ValueError("[srv_modal_split] duplicate trip identifiers (HHNR, PNR, WNR)")
    for column in ("GEWICHT_W_ZENSUS", "plain_weight"):
        weight = pd.to_numeric(trips[column], errors="coerce")
        if not (np.isfinite(weight) & (weight > 0)).all():
            raise ValueError(f"[srv_modal_split] {column} has missing or non-positive weights")

    frame = trips.reset_index(drop=True)
    home = households[["HHNR", "ST_CODE"]].assign(kreis=kreis_from_ags(households["AGS"]))
    frame = frame.merge(home, on="HHNR", how="left", validate="m:1")
    frame = frame.merge(persons[PERSON_COLUMNS], on=["HHNR", "PNR"], how="left", validate="m:1", indicator="_person")
    if frame["kreis"].isna().any() or frame["_person"].ne("both").any():
        raise ValueError("[srv_modal_split] a trip has no household with a municipality or no person record")

    destination = pd.to_numeric(frame["V_ZWECK"], errors="coerce")
    origin = pd.to_numeric(frame["E_START_ZWECK"], errors="coerce")
    km = pd.to_numeric(frame["GIS_LAENGE"], errors="coerce")
    length_valid = pd.to_numeric(frame["GIS_LAENGE_GUELTIG"], errors="coerce") > 0
    labels = [band_label(*edges) for edges in zip(BAND_EDGES_KM[:-1], BAND_EDGES_KM[1:])]
    band = pd.cut(km / float(detour_factor), BAND_EDGES_KM, right=False, labels=labels).astype(object)
    if band[length_valid].isna().any():
        raise ValueError("[srv_modal_split] a valid GIS length lies in no distance band")
    srv_valid = frame["E_WEG_GUELTIG"].astype(str).str.upper().map(_LOGICAL)
    if srv_valid.isna().any():
        raise ValueError("[srv_modal_split] E_WEG_GUELTIG has an unknown value")

    prepared = pd.DataFrame({
        "household": frame["HHNR"], "person": frame["PNR"], "kreis": frame["kreis"],
        "mode": pd.to_numeric(frame["E_HVM_5"], errors="coerce").map(MODE_BY_E_HVM_5),
        "weight": pd.to_numeric(frame["GEWICHT_W_ZENSUS"]).astype(float),
        "plain_weight": pd.to_numeric(frame["plain_weight"]).astype(float),
        "purpose_group": purpose_group_of(destination, origin).fillna(UNKNOWN_PURPOSE),
        "distance_band": band.where(length_valid, NO_VALID_LENGTH),
        "business": destination.eq(BUSINESS_CODE) | (destination.isin([OWN_WORKPLACE_CODE, HOME_CODE])
                                                            & origin.eq(BUSINESS_CODE)),
        "business_between_work": (destination.isin([OWN_WORKPLACE_CODE, BUSINESS_CODE])
                                  & origin.isin([OWN_WORKPLACE_CODE, BUSINESS_CODE])
                                  & (destination.eq(BUSINESS_CODE) | origin.eq(BUSINESS_CODE))),
        "both_ends_in_region": (kreis_from_ags(frame["V_START_AGS"]).isin(model_kreise)
                                & kreis_from_ags(frame["V_ZIEL_AGS"]).isin(model_kreise)),
        "srv_valid": srv_valid.astype(bool),
        "age_6_plus": pd.to_numeric(frame["V_ALTER"], errors="coerce") >= SCHOOL_START_AGE,
    })
    known = prepared["mode"].notna()
    log = {"n_trips": int(len(prepared)), "n_mode_unknown": int((~known).sum()), "n_selected": int(known.sum()),
           "weight_share_mode_unknown": float(prepared.loc[~known, "weight"].sum() / prepared["weight"].sum()),
           "n_no_valid_length": int((~length_valid & known).sum()),
           "n_purpose_unknown": int((prepared["purpose_group"].eq(UNKNOWN_PURPOSE) & known).sum()),
           "n_business_between_work": int((prepared["business_between_work"] & known).sum()),
           "n_end_municipality_unknown": int(((kreis_from_ags(frame["V_START_AGS"]).isna()
                                               | kreis_from_ags(frame["V_ZIEL_AGS"]).isna()) & known).sum()),
           "n_home_to_home": int((destination.eq(HOME_CODE) & origin.eq(HOME_CODE)).sum())}
    return prepared[known].reset_index(drop=True), log


def clustered_share(in_mode: np.ndarray, weight: np.ndarray, household: np.ndarray, strata: pd.Series) -> tuple:
    """Weighted share, its linearised standard error and the Korn-Graubard interval.

    ``strata`` is indexed by EVERY sampled household. A household without a trip in the cell adds a zero; leaving it
    out would hide that the size of the cell is random too.
    """
    weight = np.asarray(weight, dtype=float)
    in_mode = np.asarray(in_mode, dtype=float)
    total = weight.sum()
    share = float((weight * in_mode).sum() / total)
    per_household = pd.Series(weight, index=household).groupby(level=0).sum()
    residual = pd.Series(weight * (in_mode - share) / total, index=household).groupby(level=0).sum()
    if not residual.index.isin(strata.index).all():
        raise ValueError("[srv_modal_split] a trip belongs to a household outside the sample frame")
    grouped = residual.reindex(strata.index, fill_value=0.0).groupby(strata.to_numpy())
    size = grouped.size()
    if (size < 2).any():
        raise ValueError("[srv_modal_split] a stratum has one household only; its variance is undefined")
    variance = float((size * grouped.var(ddof=1)).sum())
    if 0.0 < share < 1.0 and variance > 0.0:
        effective = share * (1.0 - share) / variance
    else:  # nobody or everybody uses the mode: the sample variance is 0, so count households (Kish)
        effective = float(per_household.sum() ** 2 / (per_household ** 2).sum())
    effective = min(effective, float(len(weight)))
    tail, hits = (1.0 - CONFIDENCE) / 2.0, share * effective
    low = 0.0 if share <= 0.0 else float(stats.beta.ppf(tail, hits, effective - hits + 1.0))
    high = 1.0 if share >= 1.0 else float(stats.beta.ppf(1.0 - tail, hits + 1.0, effective - hits))
    return share, float(np.sqrt(variance)), low, high


def _cell_rows(dimension: str, category: str, cell: pd.DataFrame, strata: pd.Series, weight: str = "weight",
               modes: tuple = MODES) -> list:
    """One row per mode; raises when a value would rest on one to nine households."""
    n_households = int(cell["household"].nunique())
    if n_households < MIN_DISCLOSURE_HOUSEHOLDS:
        raise ValueError(f"[srv_modal_split] the cell {dimension}/{category} has fewer than "
                         f"{MIN_DISCLOSURE_HOUSEHOLDS} households; pool it")
    rows = []
    for mode in modes + (CAR_COMBINED,):
        in_mode = cell["mode"].isin(MEMBERS.get(mode, (mode,)))
        if 0 < cell.loc[in_mode, "household"].nunique() < MIN_DISCLOSURE_HOUSEHOLDS:
            raise ValueError(f"[srv_modal_split] {mode} in the cell {dimension}/{category} rests on fewer than "
                             f"{MIN_DISCLOSURE_HOUSEHOLDS} households; pool it")
        share, se, low, high = clustered_share(in_mode, cell[weight], cell["household"].to_numpy(), strata)
        rows.append({"dimension": dimension, "category": category, "mode": mode, "share": share, "se": se,
                     "ci95_low": low, "ci95_high": high, "n_trips": len(cell),
                     "n_persons": len(cell[["household", "person"]].drop_duplicates()), "n_households": n_households})
    return rows


def build_table(trips: pd.DataFrame, persons: pd.DataFrame, households: pd.DataFrame, model_kreise,
                *, detour_factor: float = DEFAULT_DETOUR_FACTOR) -> tuple:
    """The table (one row per cell and mode) and the selection counts."""
    selected, log = prepare_trips(trips, persons, households, model_kreise, detour_factor=detour_factor)
    strata = households.set_index("HHNR", verify_integrity=True)["ST_CODE"]
    log.update(n_sampled_households=int(len(strata)), n_strata=int(strata.nunique()),
               n_municipalities=int(households["AGS"].nunique()),
               n_kreise=int(kreis_from_ags(households["AGS"]).nunique()))
    rows = _cell_rows("region", "all", selected, strata)
    for kreis in sorted(selected["kreis"].unique()):
        rows += _cell_rows("kreis", kreis, selected[selected["kreis"].eq(kreis)], strata)
    for group in PURPOSE_GROUPS:
        rows += _cell_rows("purpose_group", group, selected[selected["purpose_group"].eq(group)], strata)
    for lower, upper in zip(BAND_EDGES_KM[:-1], BAND_EDGES_KM[1:]):
        label = band_label(lower, upper)
        rows += _cell_rows("distance_band", label, selected[selected["distance_band"].eq(label)], strata,
                           modes=POOLED_MODES if lower >= POOL_ACTIVE_FROM_KM else MODES)
    no_length = selected[selected["distance_band"].eq(NO_VALID_LENGTH)]
    if not no_length.empty:
        rows += _cell_rows("distance_band", NO_VALID_LENGTH, no_length, strata)
    everything = pd.Series(True, index=selected.index)
    keep = {"plain_weight": everything, "valid_gis_length": selected["distance_band"].ne(NO_VALID_LENGTH),
            "srv_valid_trip": selected["srv_valid"], "both_ends_in_region": selected["both_ends_in_region"],
            "without_business": ~selected["business"], "business_only": selected["business"],
            "without_business_between_work": ~selected["business_between_work"],
            "age_6_plus": selected["age_6_plus"]}
    for variant in VARIANTS:
        rows += _cell_rows("variant", variant, selected[keep[variant]], strata,
                           weight="plain_weight" if variant == "plain_weight" else "weight")
    return pd.DataFrame(rows, columns=TABLE_COLUMNS), log


def load_table(srv_dir) -> pd.DataFrame:
    """Read the committed table and check that the modes of every cell add up to one."""
    path = os.path.join(str(srv_dir), TABLE_FILE_NAME)
    if not os.path.exists(path):
        raise FileNotFoundError(f"[srv_modal_split] committed table {TABLE_FILE_NAME} not found at {path}; regenerate "
                                "it with scripts/extract_srv_modal_split.py")
    table = pd.read_csv(path, comment="#", dtype={"category": str})
    _require(table, TABLE_COLUMNS, "table")
    for (dimension, category), cell in table.groupby(["dimension", "category"]):
        share = cell.set_index("mode", verify_integrity=True)["share"]
        modes = POOLED_MODES if WALK_BICYCLE in share.index else MODES
        if set(share.index) != {*modes, CAR_COMBINED}:
            raise ValueError(f"[srv_modal_split] {TABLE_FILE_NAME} lacks a mode in the cell {dimension}/{category}")
        if not (np.isclose(share[list(modes)].sum(), 1.0, atol=1e-5)
                and np.isclose(share["car"] + share["car_passenger"], share[CAR_COMBINED], atol=1e-5)):
            raise ValueError(f"[srv_modal_split] the shares of the cell {dimension}/{category} do not add up")
    return table[TABLE_COLUMNS]
