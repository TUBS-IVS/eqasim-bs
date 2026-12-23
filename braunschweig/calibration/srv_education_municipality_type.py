"""SrV 2023 school distances by municipality type, with the support of each cell (issue #357, #279).

A measured survey aggregate, not a validation of the model. The committed education target table already
holds one ``rs7`` row per RegioStaR-7 type and education level; what it lacks is how many people, households
and municipalities stand behind such a row, and the pools of neighbouring types. This module adds that, so
that a later fit can see which cells can carry it.

Definitions
-----------
* Universe: the persons that :func:`braunschweig.calibration.srv_distance_targets.select_person_observations`
  selects for the education purposes (one observation per person), whose (purpose, age) maps to one of the
  five comparable levels (:data:`~braunschweig.calibration.srv_distance_targets.COMPARABLE_LEVELS`) through
  ``education_level``. Persons without a level are not in the education table either.
* Type: the column ``REGIOSTAR7`` of the survey (the observation column ``regiostar7``), the RegioStaR-7
  municipality type 71 to 77 of the person's home. It is NOT ``REGIOSTAR_GEM7``; the slopes of the model read
  ``REGIOSTAR7``. This module checks the code range (72 to 77 occur in the region) but could not check the
  codes against the official RegioStaR reference table, which is not available locally.
* Groups (:data:`TYPE_GROUPS`): the six single types and the pools :data:`TYPE_POOLS` (73+74, 72+73+74,
  75+76+77). A person belongs to every group that lists its type; pools overlap with the single types by
  design.
* Unknown type: the code -1 (the survey field is empty) is left out of every cell and counted with its rate,
  in the log and in ``table.attrs["diagnostics"]``. Any other code outside 72 to 77 raises ``ValueError``, so a
  person cannot drop out of a pool unnoticed.
* Support per cell: ``n_persons``, ``n_households`` and ``n_municipalities`` (distinct household AGS) are
  unweighted counts; ``largest_municipality_share`` is the unweighted share of the cell's persons who live in
  the one municipality with the most of them; ``n_effective_kish`` is ``(sum w)^2 / sum w^2``.
* ``meets_person_floor`` is true from ``min_persons`` persons (200, the person floor of ADR-0103). A cell below
  the floor is reported, not hidden, but does not carry a fit on its own.

Withheld cells
--------------
A cell with at least one but fewer than ``MIN_DISCLOSURE_HOUSEHOLDS`` households (the ten-household rule of
``srv_participation_universe``) keeps its keys, ``n_persons``, ``n_households`` and ``meets_person_floor``; every
other value is empty and ``values_withheld`` is true. A cell without respondents has 0 persons and
``values_withheld`` false. A pool is withheld too when subtracting published groups inside it would leave a remainder
of fewer than that many households, because the remainder could then be calculated back
(:func:`_recoverable_pools`).

Values per cell
---------------
``mean_km``, ``median_km``, the raw band shares ``share_<band>`` and ``emd_noise_95`` are computed exactly as
the ``rs7`` rows of ``build_education_table`` (same functions, the same weight of the observations, the same
bootstrap size and the same seed for every cell), so the published single-type rows equal those rows; that table
withholds its small cells by the same household count (``srv_education_withheld_cells``). There is no
shrinkage here. A cell with no person has 0 persons and no values (not a zero share).

Weight: the module takes whatever weight the observations carry. This module has no synpp dependency.
"""
from __future__ import annotations

import logging
import os
from itertools import combinations

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_distance_targets import (
    COMPARABLE_LEVELS, DEST_AT_OWN_HOME, EDUCATION_BAND_EDGES_KM, EDUCATION_BAND_LABELS, START_AT_OWN_HOME, _ags8,
    bootstrap_emd_noise_floor,
    education_level, weighted_band_shares, weighted_quantiles)
from braunschweig.calibration.srv_participation_universe import MIN_DISCLOSURE_HOUSEHOLDS

logger = logging.getLogger(__name__)
_LOG_TAG = "[srv_education_municipality_type]"

SINGLE_TYPES = (72, 73, 74, 75, 76, 77)
TYPE_POOLS = {"73_74": (73, 74), "72_73_74": (72, 73, 74), "75_76_77": (75, 76, 77)}
TYPE_GROUPS = {**{str(code): (code,) for code in SINGLE_TYPES}, **TYPE_POOLS}
TYPE_UNKNOWN = -1               # `select_person_observations` writes -1 for an empty REGIOSTAR7

DEFAULT_MIN_PERSONS = 200       # person floor of ADR-0103
DEFAULT_N_BOOTSTRAP = 500       # as build_education_table
DEFAULT_SEED = 0                # as build_education_table
# Share of the persons with an unknown type above which the read counts as broken (the survey has none or a
# handful); a high share means the type column was misread, not that the survey is incomplete.
DEFAULT_MAX_UNKNOWN_TYPE_SHARE = 0.05

MUNICIPALITY_TYPE_TABLE = "srv2023_education_distance_by_municipality_type.csv"
COLUMNS = (["education_level", "type_group", "n_persons", "n_households", "n_municipalities",
            "largest_municipality_share", "n_effective_kish", "mean_km", "median_km"]
           + [f"share_{label}" for label in EDUCATION_BAND_LABELS] + ["emd_noise_95", "meets_person_floor", "values_withheld"])
# What a withheld cell still shows.
_ALWAYS_PUBLISHED = ("education_level", "type_group", "n_persons", "n_households", "meets_person_floor", "values_withheld")
_REQUIRED_OBSERVATION_COLUMNS = ("hhnr", "regiostar7", "purpose_code", "age", "distance_km", "weight")


def _validate(obs, household_ags, min_persons, max_unknown_type_share):
    """Fail early on input that would silently change a cell."""
    if min_persons < 1:
        raise ValueError(f"min_persons must be >= 1 (got {min_persons})")
    if not 0.0 <= max_unknown_type_share <= 1.0:
        raise ValueError(f"max_unknown_type_share must be within [0, 1] (got {max_unknown_type_share})")
    absent = [column for column in _REQUIRED_OBSERVATION_COLUMNS if column not in obs.columns]
    if absent:
        raise ValueError(f"observations lack the columns {absent}")
    if obs.empty:
        raise ValueError("no education observations")
    if not household_ags.index.is_unique:
        raise ValueError("household_ags has duplicated household numbers")
    weight = pd.to_numeric(obs["weight"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(weight).all() or (weight < 0).any():
        raise ValueError("weights must be finite and >= 0")
    n_without_household = int((~obs["hhnr"].isin(household_ags.index)).sum())
    if n_without_household:
        raise ValueError(f"{n_without_household} persons belong to a household that has no AGS in household_ags")


def _home_municipality(obs, household_ags):
    """The 8-digit household AGS of each person (the home municipality), as a Series on the index of ``obs``."""
    home = _ags8(pd.Series(household_ags.reindex(obs["hhnr"].to_numpy()).to_numpy(), index=obs.index))
    if home.isna().any():
        raise ValueError(f"{int(home.isna().sum())} persons live in a household with a missing or invalid AGS")
    return home


def _recoverable_pools(households_by_type, withheld):
    """The pools to withhold so that no withheld group can be calculated from the published ones.

    ``households_by_type`` maps a type code to its number of households in one level, ``withheld`` holds the groups
    withheld for their own size. A published pool minus any disjoint published groups inside it gives the values of the
    remaining types; if these types together have at least one but fewer than ``MIN_DISCLOSURE_HOUSEHOLDS``
    households, the pool is withheld. Repeated until nothing changes, as a withheld pool changes what is published.
    """
    recoverable = set()
    changed = True
    while changed:
        changed = False
        published = {g: set(types) for g, types in TYPE_GROUPS.items() if g not in withheld | recoverable}
        for pool in [g for g in TYPE_POOLS if g in published]:
            inside = [types for g, types in published.items() if types < published[pool]]
            for size in range(1, len(inside) + 1):
                for parts in combinations(inside, size):
                    covered = set().union(*parts)
                    if len(covered) != sum(len(part) for part in parts):
                        continue                                    # overlapping groups cannot be subtracted together
                    rest = sum(households_by_type[t] for t in published[pool] - covered)
                    if 0 < rest < MIN_DISCLOSURE_HOUSEHOLDS:
                        recoverable.add(pool)
                        changed = True
    return recoverable


def _withhold(row):
    """``row`` with every value outside :data:`_ALWAYS_PUBLISHED` empty and marked as withheld."""
    return {**{c: value if c in _ALWAYS_PUBLISHED else np.nan for c, value in row.items()}, "values_withheld": True}


def _cell_row(level, group, sub, n_bootstrap, seed, min_persons):
    """One cell: the support of ``sub`` and its band shares, mean, median and noise as the education table has them."""
    row = {column: np.nan for column in COLUMNS}
    row.update(education_level=level, type_group=group, n_persons=int(len(sub)),
               n_households=int(sub["hhnr"].nunique()), n_municipalities=int(sub["home"].nunique()),
               meets_person_floor=bool(len(sub) >= min_persons), values_withheld=False)
    if sub.empty:
        return row
    distance, weight = sub["distance_km"].to_numpy(dtype=float), sub["weight"].to_numpy(dtype=float)
    squares = float((weight ** 2).sum())
    row["largest_municipality_share"] = float(sub["home"].value_counts().iloc[0] / len(sub))
    row["n_effective_kish"] = float(weight.sum() ** 2 / squares) if squares > 0 else np.nan
    if weight.sum() > 0:
        row["mean_km"] = float(np.average(distance, weights=weight))
        row["median_km"] = float(weighted_quantiles(distance, weight, [0.5])[0])
    shares = weighted_band_shares(distance, weight, EDUCATION_BAND_EDGES_KM)
    row.update({f"share_{label}": float(share) for label, share in zip(EDUCATION_BAND_LABELS, shares)})
    row["emd_noise_95"] = bootstrap_emd_noise_floor(distance, weight, EDUCATION_BAND_EDGES_KM,
                                                    n_bootstrap=n_bootstrap, seed=seed)
    return row


def build_municipality_type_table(obs_edu, household_ags, min_persons=DEFAULT_MIN_PERSONS,
                                  n_bootstrap=DEFAULT_N_BOOTSTRAP, seed=DEFAULT_SEED,
                                  max_unknown_type_share=DEFAULT_MAX_UNKNOWN_TYPE_SHARE):
    """Support and raw distance distribution of every (education level, municipality-type group) cell.

    ``obs_edu`` is the observation frame of ``select_person_observations`` for the education purposes (columns
    ``hhnr``, ``regiostar7``, ``purpose_code``, ``age``, ``distance_km``, ``weight`` are read);
    ``household_ags`` is indexed by the household number and holds the household AGS. Returns one row per
    comparable level and group of :data:`TYPE_GROUPS` (single types first, then the pools), with the columns
    :data:`COLUMNS`; the module docstring defines them. ``table.attrs["diagnostics"]`` holds the persons of
    the universe, the persons with an unknown type and the same per level, and the numbers of withheld cells (see
    "Withheld cells" in the module docstring).

    Raises ``ValueError`` for an invalid option, a person whose household has no valid AGS, a negative or
    non-finite weight, a type code that is neither -1 nor one of 72 to 77, or more than
    ``max_unknown_type_share`` of the persons with an unknown type.
    """
    _validate(obs_edu, household_ags, min_persons, max_unknown_type_share)
    obs = obs_edu.copy()
    obs["level"] = [education_level(purpose, age) for purpose, age in zip(obs["purpose_code"], obs["age"])]
    n_without_level = int(obs["level"].isna().sum())
    obs = obs[obs["level"].notna()]
    if obs.empty:
        raise ValueError("no observation has a comparable education level")
    logger.info("%s %d/%d persons without a comparable level (%.1f%%) left out, as in the education table",
                _LOG_TAG, n_without_level, len(obs_edu), 100.0 * n_without_level / len(obs_edu))

    codes = pd.to_numeric(obs["regiostar7"], errors="coerce")
    invalid = sorted(set(codes[~codes.isin(SINGLE_TYPES + (TYPE_UNKNOWN,))].fillna(-999).astype(int)))
    if invalid:
        raise ValueError(f"REGIOSTAR7 codes {invalid} are neither {TYPE_UNKNOWN} (unknown) nor one of "
                         f"{SINGLE_TYPES}; a person with such a code would fall out of every pool "
                         "(a code of REGIOSTAR_GEM7 or a misread column?)")
    unknown = codes == TYPE_UNKNOWN
    n_unknown, share_unknown = int(unknown.sum()), float(unknown.mean())
    per_level = {level: {"n_persons_with_level": int((obs["level"] == level).sum()),
                         "n_type_unknown": int(((obs["level"] == level) & unknown).sum())}
                 for level in COMPARABLE_LEVELS}
    logger.info("%s type known (primary) %d/%d persons (%.2f%%), type unknown (-1, left out of every cell, "
                "counted) %d (%.2f%%)", _LOG_TAG, len(obs) - n_unknown, len(obs), 100.0 * (1.0 - share_unknown),
                n_unknown, 100.0 * share_unknown)
    if share_unknown > max_unknown_type_share:
        raise ValueError(f"{n_unknown} of {len(obs)} persons ({100.0 * share_unknown:.1f}%) have an unknown "
                         f"municipality type, above the limit of {100.0 * max_unknown_type_share:.1f}%; the "
                         "REGIOSTAR7 column is probably misread")
    obs = obs[~unknown].assign(regiostar7=codes[~unknown].astype(int))
    obs["home"] = _home_municipality(obs, household_ags)

    rows = []
    n_small_cells = n_recoverable = 0
    for level in COMPARABLE_LEVELS:
        sel = obs[obs["level"] == level]
        cells = {group: _cell_row(level, group, sel[sel["regiostar7"].isin(types)], n_bootstrap, seed, min_persons)
                 for group, types in TYPE_GROUPS.items()}
        small = {group for group, row in cells.items() if 0 < row["n_households"] < MIN_DISCLOSURE_HOUSEHOLDS}
        recoverable = _recoverable_pools({t: cells[str(t)]["n_households"] for t in SINGLE_TYPES}, small)
        n_small_cells += len(small)
        n_recoverable += len(recoverable)
        rows.extend(_withhold(row) if group in small | recoverable else row for group, row in cells.items())
    table = pd.DataFrame(rows, columns=COLUMNS).astype({"n_municipalities": "Int64"})    # empty where withheld
    table.attrs["diagnostics"] = {
        "n_persons_selected": int(len(obs_edu)), "n_persons_with_level": int(len(obs) + n_unknown),
        "n_type_unknown": n_unknown, "share_type_unknown": share_unknown, "per_level": per_level,
        "n_cells_withheld_small": n_small_cells, "n_pools_withheld_recoverable": n_recoverable}
    n_small = int(((table["n_persons"] > 0) & ~table["meets_person_floor"]).sum())
    logger.info("%s table: %d rows, %d cells below the %d-person floor (reported, not hidden), %d bootstrap "
                "replicates, seed %d", _LOG_TAG, len(table), n_small, min_persons, n_bootstrap, seed)
    logger.info("%s withheld: %d of %d cells have fewer than %d households (counts kept, values empty), %d further pools "
                "would reveal such a cell", _LOG_TAG, n_small_cells, len(table), MIN_DISCLOSURE_HOUSEHOLDS, n_recoverable)
    return table


def length_limit_dropouts(trips, persons, purpose_codes, limit_km):
    """Who drops out of the education selection because the survey validates no routed length above ``limit_km``.

    ``trips`` is the raw trip frame, ``persons`` the person frame with ``V_ALTER``. The candidate trips are those of
    ``select_person_observations`` (home->purpose or purpose->home for ``purpose_codes``). Returns
    ``n_trips_beyond_limit`` (candidate trips with ``GIS_LAENGE`` above the limit), ``n_valid_beyond_limit`` (of them
    with ``GIS_LAENGE_GUELTIG > 0``; 0 if the survey validates none), ``longest_valid_km`` (longest validated
    candidate trip, NaN if none) and ``n_persons_dropped_beyond_limit_by_level``: the persons for whom EVERY
    candidate trip is GIS-invalid and at least one has a recorded length above the limit, counted per education
    level of that trip's purpose and the person's age (``no_level`` if they map to none).
    """
    purpose_codes = tuple(int(c) for c in purpose_codes)
    t = trips.reset_index(drop=True)
    outbound = (t["V_START_LAGE"] == START_AT_OWN_HOME) & t["V_ZWECK"].isin(purpose_codes)
    inbound = (t["V_ZIEL_LAGE"] == DEST_AT_OWN_HOME) & t["E_START_ZWECK"].isin(purpose_codes)
    cand = t[outbound | inbound][["HHNR", "PNR"]].copy()
    cand["purpose_code"] = np.where(outbound[cand.index], t.loc[cand.index, "V_ZWECK"],
                                    t.loc[cand.index, "E_START_ZWECK"])
    length = pd.to_numeric(t.loc[cand.index, "GIS_LAENGE"], errors="coerce")
    cand["valid"] = pd.to_numeric(t.loc[cand.index, "GIS_LAENGE_GUELTIG"], errors="coerce") > 0
    cand["beyond"] = length > limit_km
    per_person = cand.groupby(["HHNR", "PNR"]).agg(any_valid=("valid", "any"), any_beyond=("beyond", "any"))
    dropped = per_person[~per_person["any_valid"] & per_person["any_beyond"]].reset_index()
    first_beyond = cand[cand["beyond"]].drop_duplicates(["HHNR", "PNR"])[["HHNR", "PNR", "purpose_code"]]
    dropped = dropped.merge(first_beyond, on=["HHNR", "PNR"], how="left", validate="1:1").merge(
        persons[["HHNR", "PNR", "V_ALTER"]], on=["HHNR", "PNR"], how="left", validate="m:1")
    levels = [education_level(p, a) or "no_level" for p, a in zip(dropped["purpose_code"], dropped["V_ALTER"])]
    by_level = pd.Series(levels, dtype=object).value_counts().to_dict()
    return {"n_trips_beyond_limit": int(cand["beyond"].sum()),
            "n_valid_beyond_limit": int((cand["beyond"] & cand["valid"]).sum()),
            "longest_valid_km": float(length[cand["valid"]].max()) if cand["valid"].any() else float("nan"),
            "n_persons_dropped_beyond_limit_by_level": {k: int(v) for k, v in sorted(by_level.items())}}


def load_municipality_type_table(srv_dir):
    """Read the committed table back (``type_group`` stays a string; ``values_withheld`` marks the empty cells)."""
    path = os.path.join(str(srv_dir), MUNICIPALITY_TYPE_TABLE)
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Committed SrV table missing: {path}. Regenerate with "
            "scripts/extract_srv_education_distance_by_municipality_type.py (needs the local-only SrV raw data).")
    return pd.read_csv(path, comment="#", dtype={"type_group": str, "n_municipalities": "Int64"})
