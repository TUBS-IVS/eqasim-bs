"""View of the census grid cells with private households only (#938).

Problem: the 100 m cells of the Zensus count all residents, including those of care homes,
dormitories and other accommodation outside private households, while the household tables
count private households only. A population of private households built to the resident
columns therefore puts the persons living outside them into private households.

This module turns a frame of cells (column names after ``clean_col_name``) into that view:

- Residents: of every cell the share ``min(1, outside / residents)`` leaves every resident
  column.
- Household sizes: the households of a cell stay, but shift between the size classes 1 to "6 and
  more" so that the households of a municipality need exactly its private residents in cells with
  households. One factor ``lambda`` per municipality weights class ``k`` with
  ``exp(lambda * k)``; each cell is scaled back to its number of households, so an empty class
  stays empty. A municipality without a solution for ``lambda`` in [-3, 3] keeps its sizes and
  is counted and listed in the report.

ASSUMPTION: the persons inside and outside private households of a cell have the same age and
sex structure.
ASSUMPTION: the gap between the household sizes and the private residents is spread evenly
within a municipality.
ASSUMPTION: a household of the class "6 and more" counts as 6 persons.

The module reads and writes no files; callers add the file names to its messages.
"""

from __future__ import annotations

import logging
import re
from typing import Sequence

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

OUTSIDE_COLUMN = "Pers_ausserhalb_HH_100m_Gitter"
RESIDENTS_COLUMN = "POP_TOTAL_100m_adj"
MUNICIPALITY_COLUMN = "RegionalSchlussel_ARS"
LARGEST_HOUSEHOLD = 6
UNALIGNED_WARN_SHARE = 0.01
# Persons outside beyond the residents of a cell up to this many are float noise of the input sums, not a limit.
LIMITED_MIN_PERSONS = 1e-3

_AGE_OR_TOTAL_COLUMN = re.compile(r"^(?:[MF]_)?(?:AGE_\d+(?:_(?:\d+|plus)_agg)?|TOTAL)$")
_LAMBDA_BOUND = 3.0
_BISECTION_STEPS = 50
_SOLVED_PERSONS = 1e-3


def private_residents(residents: pd.Series, outside: pd.Series) -> pd.Series:
    """Residents in private households per cell: ``residents - min(outside, residents)``.

    Both series share one index. A missing, infinite or negative value raises ``ValueError``.
    """
    if not outside.index.equals(residents.index):
        raise ValueError("residents and outside must have the same index")
    living = _non_negative(residents, "residents")
    elsewhere = _non_negative(outside, "persons outside private households")
    return pd.Series(living - np.minimum(elsewhere, living), index=residents.index, name=residents.name)


def to_private_households(cells: pd.DataFrame, *, size_cols: Sequence[str]) -> tuple[pd.DataFrame, dict]:
    """Return a copy of ``cells`` with private households only, and a report.

    ``size_cols`` are the household counts of the sizes 1 to "6 and more", in this order; with
    none of them in ``cells`` only the residents change and ``report["household_sizes"]`` is
    None. Resident columns are ``RESIDENTS_COLUMN`` and the age and total columns. A missing
    household count counts as 0 households and stays missing.

    Report keys: ``residents``, ``residents_outside_households`` (the persons taken out),
    ``private_residents``, ``cells``, ``cells_changed``, ``cells_limited`` and
    ``persons_limited`` (cells with more persons outside than residents, by more than
    ``LIMITED_MIN_PERSONS``, and the persons beyond their residents), and ``household_sizes`` with ``municipalities``,
    ``aligned``, ``not_aligned`` (their ARS), ``households``, ``households_not_aligned``,
    ``households_moved``, ``persons_needed_before`` and ``persons_needed_after``.
    """
    size_cols = _present_size_columns(cells, size_cols)
    required = [RESIDENTS_COLUMN, OUTSIDE_COLUMN, *([MUNICIPALITY_COLUMN] if size_cols else [])]
    missing = [col for col in required if col not in cells.columns]
    if missing:
        raise ValueError(f"the cells have no column(s) {missing}; the view of private households needs them")

    private = private_residents(cells[RESIDENTS_COLUMN], cells[OUTSIDE_COLUMN]).to_numpy()
    residents = cells[RESIDENTS_COLUMN].to_numpy(dtype="float64")
    outside = cells[OUTSIDE_COLUMN].to_numpy(dtype="float64")
    if not (outside > 0).any():
        raise ValueError(
            f"none of the {len(cells)} cells has persons outside private households; "
            f"check that column {OUTSIDE_COLUMN} of the input is filled"
        )

    share = np.divide(outside, residents, out=np.where(outside > 0, 1.0, 0.0), where=residents > 0)
    keep = 1.0 - np.minimum(share, 1.0)
    changed = keep < 1.0
    result = cells.copy()
    for col in cells.columns:
        if col == RESIDENTS_COLUMN:
            _replace(result, col, changed, private)
        elif _AGE_OR_TOTAL_COLUMN.match(str(col)):
            _replace(result, col, changed, cells[col].to_numpy(dtype="float64", na_value=np.nan) * keep)

    limited = outside - residents > LIMITED_MIN_PERSONS
    report = {
        "residents": float(residents.sum()),
        "residents_outside_households": float((residents - private).sum()),
        "private_residents": float(private.sum()),
        "cells": len(cells),
        "cells_changed": int((private < residents).sum()),
        "cells_limited": int(limited.sum()),
        "persons_limited": float((outside - residents)[limited].sum()),
        "household_sizes": None,
    }
    logger.info(
        "[private_households] %.0f of %.0f residents live outside private households, taken out of %d of %d "
        "cells; %d cells had more persons outside than residents (%.3g persons beyond them)",
        report["residents_outside_households"], report["residents"], report["cells_changed"], report["cells"],
        report["cells_limited"], report["persons_limited"],
    )
    if size_cols:
        report["household_sizes"] = _align_household_sizes(result, size_cols, private)
    else:
        logger.info("[private_households] no household size columns in the cells, household sizes skipped")
    return result, report


def by_municipality(before: pd.DataFrame, after: pd.DataFrame, *, size_cols: Sequence[str]) -> pd.DataFrame:
    """The change of ``to_private_households`` per municipality, one row per ARS.

    ``before`` and ``after`` are its input and result. Without household size columns the two
    household columns are NaN.
    """
    if not after.index.equals(before.index):
        raise ValueError("before and after must have the same index")
    size_cols = _present_size_columns(before, size_cols)
    codes, municipalities = _municipality_codes(before)

    def total(values: np.ndarray) -> np.ndarray:
        return np.bincount(codes, weights=values, minlength=len(municipalities))

    residents = total(before[RESIDENTS_COLUMN].to_numpy(dtype="float64"))
    private = total(after[RESIDENTS_COLUMN].to_numpy(dtype="float64"))
    households = moved = np.full(len(municipalities), np.nan)
    if size_cols:
        old = _household_counts(before, size_cols)
        households = total(old.sum(axis=1))
        moved = total(np.abs(_household_counts(after, size_cols) - old).sum(axis=1) / 2)
    table = pd.DataFrame(
        {
            "municipality_ars": municipalities,
            "residents": residents,
            "residents_outside_households": residents - private,
            "private_residents": private,
            "households": households,
            "households_moved_to_another_size": moved,
        }
    )
    return table.sort_values("municipality_ars", ignore_index=True)


def _align_household_sizes(result: pd.DataFrame, size_cols: list[str], private: np.ndarray) -> dict:
    """Shift the household sizes of ``result`` in place to the private residents; return the report."""
    codes, municipalities = _municipality_codes(result)
    number = len(municipalities)
    old = _household_counts(result, size_cols)
    households = old.sum(axis=1)
    sizes = np.arange(1, LARGEST_HOUSEHOLD + 1, dtype="float64")

    def total(values: np.ndarray) -> np.ndarray:
        return np.bincount(codes, weights=values, minlength=number)

    def reweighted(factors: np.ndarray) -> np.ndarray:
        weighted = old * np.exp(np.outer(factors[codes], sizes))
        scale = np.divide(households, weighted.sum(axis=1), out=np.zeros_like(households), where=households > 0)
        return weighted * scale[:, None]

    target = total(np.where(households > 0, private, 0.0))
    low = np.full(number, -_LAMBDA_BOUND)
    high = np.full(number, _LAMBDA_BOUND)
    # The persons needed grow with lambda, so all municipalities are bisected at once.
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2
        too_few = total(reweighted(middle) @ sizes) < target
        low = np.where(too_few, middle, low)
        high = np.where(too_few, high, middle)

    municipal_households = total(households)
    # A municipality without households needs no persons and is aligned by definition.
    solved = np.abs(total(reweighted(middle) @ sizes) - target) < _SOLVED_PERSONS
    new = old.copy()
    rows = solved[codes] & (households > 0)
    new[rows] = reweighted(middle)[rows]
    for k, col in enumerate(size_cols):
        present = result[col].notna().to_numpy()
        _replace(result, col, rows & present, new[:, k])

    not_aligned = sorted(str(ars) for ars in municipalities[~solved])
    report = {
        "municipalities": number,
        "aligned": int(solved.sum()),
        "not_aligned": not_aligned,
        "households": float(households.sum()),
        "households_not_aligned": float(municipal_households[~solved].sum()),
        "households_moved": float(np.abs(new - old).sum() / 2),
        "persons_needed_before": float((old @ sizes).sum()),
        "persons_needed_after": float((new @ sizes).sum()),
    }
    unaligned_share = report["households_not_aligned"] / report["households"] if report["households"] > 0 else 0.0
    logger.log(
        logging.WARNING if unaligned_share > UNALIGNED_WARN_SHARE else logging.INFO,
        "[private_households] household sizes: primary (aligned to the private residents) %d of %d "
        "municipalities, fallback (sizes kept, no solution) %d with %.1f%% of the households%s; %.0f households "
        "moved to another size",
        report["aligned"], report["municipalities"], len(not_aligned), 100 * unaligned_share,
        f": {', '.join(not_aligned)}" if not_aligned else "", report["households_moved"],
    )
    return report


def _non_negative(values: pd.Series, what: str) -> np.ndarray:
    """``values`` as floats; missing, infinite or negative values raise with count and labels."""
    array = values.to_numpy(dtype="float64", na_value=np.nan)
    bad = ~(np.isfinite(array) & (array >= 0))
    if bad.any():
        raise ValueError(
            f"{what} (column {values.name}): missing, infinite or negative value in {int(bad.sum())} cell(s), "
            f"index labels {list(values.index[bad][:5])}; correct the input cells"
        )
    return array


def _present_size_columns(cells: pd.DataFrame, size_cols: Sequence[str]) -> list[str]:
    """The six size columns, or an empty list when ``cells`` has none of them."""
    size_cols = list(size_cols)
    if len(size_cols) != LARGEST_HOUSEHOLD:
        raise ValueError(f"size_cols must name the {LARGEST_HOUSEHOLD} household sizes, got {len(size_cols)} columns")
    missing = [col for col in size_cols if col not in cells.columns]
    if len(missing) == len(size_cols):
        return []
    if missing:
        raise ValueError(f"the cells have only some household size columns; add {missing} or drop all of them")
    return size_cols


def _household_counts(cells: pd.DataFrame, size_cols: list[str]) -> np.ndarray:
    """Households per cell and size; a missing count is 0, infinite or negative counts raise."""
    counts = np.column_stack([_non_negative(cells[col].fillna(0.0), "households") for col in size_cols])
    empty = int(cells[size_cols].isna().any(axis=1).sum())
    if empty:
        logger.info("[private_households] %d of %d cells have a missing household count, taken as 0", empty, len(cells))
    return counts


def _municipality_codes(cells: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Integer code of the municipality per cell and the municipalities behind the codes."""
    municipality = cells[MUNICIPALITY_COLUMN]
    if municipality.isna().any():
        raise ValueError(
            f"column {MUNICIPALITY_COLUMN} is missing in {int(municipality.isna().sum())} cell(s); "
            "every cell needs its municipality"
        )
    codes, municipalities = pd.factorize(municipality)
    return codes, np.asarray(municipalities)


def _replace(frame: pd.DataFrame, col: str, rows: np.ndarray, values: np.ndarray) -> None:
    """Write ``values[rows]`` into ``frame[col]``; a column without such a row is left as it is."""
    if not rows.any():
        return
    column = frame[col]
    column = column.copy() if pd.api.types.is_float_dtype(column.dtype) else column.astype("float64")
    column.iloc[np.flatnonzero(rows)] = values[rows]
    frame[col] = column
