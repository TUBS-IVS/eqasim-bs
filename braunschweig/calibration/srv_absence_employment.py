"""SrV 2023 full-day absence of adults by employment status (issue #419, test of the employment cells).

One committed table, ``srv2023_absence_by_employment.csv``, for the employment cells of the general
day absence (:mod:`braunschweig.synthesis.day_absence.employment_cells`). It splits the adults who
are not students (aged 18 or older, ``V_ERW`` readable and not the student code) into:

* ``employed:full_time`` (``V_ERW`` 9), ``employed:part_time`` (10) and ``employed:other`` (8
  apprenticeship and 11 marginal employment, pooled up front: 360 and 240 respondents in the
  comparison group of issue #419, too few for cells of their own);
* ``not_employed:<bands>`` -- every other readable code (1, 2, 3, 4, 5, 6, 12, 70: homemaker,
  retired, voluntary service, unemployed, pupil, on leave, other activity) per adult age band of
  :data:`braunschweig.calibration.srv_absence.AGE_BAND_LABELS`.

Support floor, fixed before any rate was looked at: every cell needs at least
:data:`MIN_ABSENT_RESPONDENTS` absent respondents, the floor every age band of ADR-0110 meets.
Pooling is fixed in advance as well: ``employed:other`` below the floor joins ``employed:part_time``;
the not-employed bands are joined from the youngest upwards until each group reaches the floor, and
a last group below it joins the group before it. A full-time or part-time cell below the floor raises.

Same universe, absence definition and weight as :mod:`braunschweig.calibration.srv_absence` (every
person with a positive ``GEWICHT_P_ZENSUS``, ``E_ANZ_WEGE == -7``, raw ``GEWICHT_P_ZENSUS``); the
persons come from :func:`braunschweig.calibration.srv_absence.prepare_absence_persons`, which this
module imports but never changes. Pure module: no file I/O; ``scripts/extract_srv_absence_employment.py``
owns the CLI and the header.
"""
from __future__ import annotations

import logging

import pandas as pd

from braunschweig.calibration.srv_absence import AGE_BAND_BOUNDS, AGE_BAND_LABELS, ADULT_MIN_AGE

logger = logging.getLogger(__name__)
_LOG_TAG = "[srv absence employment]"

ABSENCE_BY_EMPLOYMENT_TABLE = "srv2023_absence_by_employment.csv"
#: ADR-0110's support floor: every one of its age bands has at least 31 absent respondents.
MIN_ABSENT_RESPONDENTS = 31
FULL_TIME_V_ERW = (9,)
PART_TIME_V_ERW = (10,)
#: Apprenticeship (8) and marginal employment (11), pooled before any rate was seen.
OTHER_EMPLOYED_V_ERW = (8, 11)
EMPLOYED_CELL_PREFIX = "employed:"
NOT_EMPLOYED_CELL_PREFIX = "not_employed:"
FULL_TIME_CELL = EMPLOYED_CELL_PREFIX + "full_time"
PART_TIME_CELL = EMPLOYED_CELL_PREFIX + "part_time"
OTHER_EMPLOYED_CELL = EMPLOYED_CELL_PREFIX + "other"
ADULT_BANDS = tuple(band for band in AGE_BAND_LABELS if AGE_BAND_BOUNDS[band][0] >= ADULT_MIN_AGE)
BAND_SEPARATOR = "|"
COLUMNS = ["cell", "v_erw_codes", "age_bands", "n_unweighted", "n_absent_unweighted", "p_absent"]


def not_employed_cell(bands) -> str:
    """``not_employed:<first band>..<last band>`` (a single band: ``not_employed:<band>``)."""
    bands = list(bands)
    return NOT_EMPLOYED_CELL_PREFIX + (bands[0] if len(bands) == 1 else f"{bands[0]}..{bands[-1]}")


def _row(cell: str, codes, bands, group: pd.DataFrame) -> dict:
    total = float(group["weight"].sum())
    absent_weight = float(group.loc[group["absent"], "weight"].sum())
    return {"cell": cell, "v_erw_codes": BAND_SEPARATOR.join(str(int(c)) for c in sorted(codes)),
            "age_bands": BAND_SEPARATOR.join(bands), "n_unweighted": int(len(group)),
            "n_absent_unweighted": int(group["absent"].sum()),
            "p_absent": absent_weight / total if total > 0 else float("nan")}


def pool_bands(absent_by_band: dict, floor: int = MIN_ABSENT_RESPONDENTS) -> list[list[str]]:
    """Groups of consecutive adult bands, each with at least ``floor`` absent respondents.

    Bands are joined from the youngest upwards; a last group below the floor joins the one before it.
    Raises when all adult bands together stay below the floor.
    """
    groups, current, n_current = [], [], 0
    for band in ADULT_BANDS:
        current.append(band)
        n_current += int(absent_by_band.get(band, 0))
        if n_current >= floor:
            groups.append(current)
            current, n_current = [], 0
    if current:
        if not groups:
            raise ValueError(f"{_LOG_TAG} the not-employed adults have only {n_current} absent respondents, "
                             f"below the support floor of {floor}")
        groups[-1] = groups[-1] + current
    return groups


def build_absence_by_employment(prepared: pd.DataFrame, student_code: int,
                                floor: int = MIN_ABSENT_RESPONDENTS) -> pd.DataFrame:
    """One row per cell (see the module docstring) from the frame of ``prepare_absence_persons``.

    ``prepared`` needs ``age``, ``band``, ``weight``, ``absent`` and ``erw``. Only adults with a
    readable ``V_ERW`` that is not ``student_code`` enter; the excluded adults (unreadable code) are
    counted and logged as a rate. Raises when a full-time or part-time cell, or a pooled cell, is
    below ``floor`` absent respondents.
    """
    missing = [c for c in ("age", "band", "weight", "absent", "erw") if c not in prepared.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} prepared persons lack the column(s) {missing}")
    adults = prepared[prepared["band"].isin(ADULT_BANDS)]
    readable = adults["erw"].notna() & (adults["erw"] >= 0)
    n_adults, n_unreadable = len(adults), int((~readable).sum())
    logger.info("%s V_ERW of the adults: readable %d/%d (%.2f%%), %d without a readable code (%.2f%%) are in no cell",
                _LOG_TAG, n_adults - n_unreadable, n_adults,
                100.0 * (n_adults - n_unreadable) / n_adults if n_adults else float("nan"), n_unreadable,
                100.0 * n_unreadable / n_adults if n_adults else float("nan"))
    known = adults[readable & (adults["erw"] != student_code)]
    employed_codes = set(FULL_TIME_V_ERW) | set(PART_TIME_V_ERW) | set(OTHER_EMPLOYED_V_ERW)
    rows = []
    for cell, codes in ((FULL_TIME_CELL, FULL_TIME_V_ERW), (PART_TIME_CELL, PART_TIME_V_ERW),
                        (OTHER_EMPLOYED_CELL, OTHER_EMPLOYED_V_ERW)):
        rows.append(_row(cell, codes, ADULT_BANDS, known[known["erw"].isin(codes)]))
    for row in rows[:2]:
        if row["n_absent_unweighted"] < floor:
            raise ValueError(f"{_LOG_TAG} {row['cell']} has {row['n_absent_unweighted']} absent respondents, "
                             f"below the support floor of {floor}")
    if rows[2]["n_absent_unweighted"] < floor:
        logger.info("%s %s has %d absent respondents (< %d): pooled into %s", _LOG_TAG, OTHER_EMPLOYED_CELL,
                    rows[2]["n_absent_unweighted"], floor, PART_TIME_CELL)
        codes = PART_TIME_V_ERW + OTHER_EMPLOYED_V_ERW
        rows = [rows[0], _row(PART_TIME_CELL, codes, ADULT_BANDS, known[known["erw"].isin(codes)])]
    not_employed = known[~known["erw"].isin(employed_codes)]
    codes_not_employed = sorted(int(c) for c in not_employed["erw"].unique())
    absent_by_band = not_employed.groupby("band")["absent"].sum().to_dict()
    for bands in pool_bands(absent_by_band, floor):
        rows.append(_row(not_employed_cell(bands), codes_not_employed, bands,
                         not_employed[not_employed["band"].isin(bands)]))
    table = pd.DataFrame(rows, columns=COLUMNS)
    logger.info("%s %d cells: %s", _LOG_TAG, len(table),
                {r.cell: f"{100 * r.p_absent:.2f}% (n={r.n_unweighted}, absent={r.n_absent_unweighted})"
                 for r in table.itertuples()})
    return table
