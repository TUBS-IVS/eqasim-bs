"""Withhold the distance values of very small survey cells in the SrV education distance table (issue #357).

``srv_distance_targets.build_education_table`` computes every cell; :func:`withhold_small_cells` runs after it, in
``scripts/extract_srv_primary_distance_targets.py``. It is a module of its own because the source of
``srv_distance_targets`` is part of the cache identity of synthesis stages, which do not read this table.

Rule, per cell (``level_geo``, ``code``, ``education_level``)
-------------------------------------------------------------
* Small cell: a cell with at least one but fewer than ``MIN_DISCLOSURE_HOUSEHOLDS`` households (the ten-household rule of
  ``srv_participation_universe``) keeps :data:`KEPT_COLUMNS`; every other value is empty and ``values_withheld`` is true.
  The Wolfsburg proxy row counts the households of its pool. A cell without respondents is not withheld.
* Counterpart: ``upper_secondary`` is the sum of the descriptive levels ``oberstufe`` and ``bbs``. If one of the two is
  small in an area, the other one is withheld there too; ``upper_secondary`` itself stays.
* Shrunk shares: a Kreis row mixes its own shares with those of its RegioStaR-7 pool. If the row is published but the cell
  of the pool is withheld, the shrunk shares of the row are empty in a descriptive level; its other values stay and
  ``values_withheld`` is false. In a comparable level the shrunk shares are the targets of the calibration: they stay, and
  the rows are counted and logged.

The rule looks at single cells and these two relations, not at sums over several withheld cells. This module has no
synpp dependency.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_distance_targets import (
    DESCRIPTIVE_ONLY_LEVELS, PROXY_RS7, PROXY_SOURCE, dominant_rs7_by_kreis, education_level, education_level_descriptive)
from braunschweig.calibration.srv_participation_universe import MIN_DISCLOSURE_HOUSEHOLDS

logger = logging.getLogger(__name__)
_LOG_TAG = "[srv_education_withheld_cells]"

KEPT_COLUMNS = ("level_geo", "code", "source", "education_level", "comparable", "n_persons")
WITHHELD_COLUMN = "values_withheld"
SHRUNK_PREFIX = "share_shrunk_"
ZGB = "zgb"


def _persons_of(row, observations):
    """The observations behind one table row, selected as ``build_education_table`` selects them."""
    persons = observations[observations["level" if row.comparable else "level_descriptive"] == row.education_level]
    if row.source == PROXY_SOURCE:
        return persons[persons["regiostar7"] == PROXY_RS7]
    if row.level_geo == "rs7":
        return persons[persons["regiostar7"] == int(row.code)]
    if row.level_geo == "kreis":
        return persons[persons["kreis"] == row.code]
    return persons


def _households_per_row(table, observations):
    """Households behind every row of ``table``; raises when the observations are not those of the table."""
    households = []
    for row in table.itertuples(index=False):
        persons = _persons_of(row, observations)
        if len(persons) != row.n_persons:
            raise ValueError(
                f"{row.education_level} {row.level_geo} {row.code}: the table has {row.n_persons} persons, the observations "
                f"{len(persons)}; the household counts need the observations the table was built from")
        households.append(int(persons["hhnr"].nunique()))
    return np.array(households)


def _pool_of(row, dominant_type, cells):
    """Key of the cell a Kreis row is shrunk toward (as in ``build_education_table``); None if it is not shrunk."""
    if row.level_geo != "kreis" or (row.source == PROXY_SOURCE and row.n_persons > 0):
        return None
    pool = ("rs7", str(dominant_type.get(row.code)), row.education_level)
    if row.source == PROXY_SOURCE or pool not in cells:
        return ZGB, ZGB, row.education_level
    return pool


def withhold_small_cells(table: pd.DataFrame, obs_edu: pd.DataFrame) -> pd.DataFrame:
    """``table`` with the small cells emptied (rule in the module docstring) and the new last column ``values_withheld``.

    ``table`` is the result of ``build_education_table`` for the observations ``obs_edu`` (columns ``hhnr``, ``kreis``,
    ``regiostar7``, ``purpose_code``, ``age``, ``weight`` are read). Published values are not changed.
    ``attrs["withheld"]`` counts the rows: ``n_small``, ``n_counterpart``, ``n_shrunk_only`` and
    ``n_comparable_shrunk_kept`` (comparable rows whose shrunk shares stay although their pool is withheld).
    """
    observations = obs_edu.assign(
        level=[education_level(p, a) for p, a in zip(obs_edu["purpose_code"], obs_edu["age"])],
        level_descriptive=[education_level_descriptive(p, a) for p, a in zip(obs_edu["purpose_code"], obs_edu["age"])])
    observations = observations[observations["level"].notna()]
    households = _households_per_row(table, observations)

    cells = dict(zip(zip(table["level_geo"], table["code"], table["education_level"]), households))
    small = {cell for cell, count in cells.items() if 0 < count < MIN_DISCLOSURE_HOUSEHOLDS}
    first, second = DESCRIPTIVE_ONLY_LEVELS
    other_half = {first: second, second: first}
    counterparts = {(geo, code, other_half[level]) for geo, code, level in small if level in other_half}
    counterparts = {cell for cell in counterparts - small if cells.get(cell, 0) > 0}
    withheld = small | counterparts

    dominant_type = dominant_rs7_by_kreis(observations)
    marked, shrunk_only, comparable_kept = [], [], []
    for row in table.itertuples(index=False):
        is_withheld = (row.level_geo, row.code, row.education_level) in withheld
        reveals_pool = not is_withheld and _pool_of(row, dominant_type, cells) in withheld
        marked.append(is_withheld)
        shrunk_only.append(reveals_pool and not row.comparable)
        comparable_kept.append(reveals_pool and bool(row.comparable))

    result = table.copy()
    result.loc[marked, [c for c in table.columns if c not in KEPT_COLUMNS]] = np.nan
    result.loc[shrunk_only, [c for c in table.columns if c.startswith(SHRUNK_PREFIX)]] = np.nan
    result[WITHHELD_COLUMN] = marked
    result.attrs["withheld"] = {"n_small": len(small), "n_counterpart": len(counterparts),
                                "n_shrunk_only": sum(shrunk_only), "n_comparable_shrunk_kept": sum(comparable_kept)}
    logger.info("%s %d of %d cells have fewer than %d households, %d more are the counterpart of such a cell (counts kept, "
                "values empty); %d published descriptive rows without shrunk shares", _LOG_TAG, len(small), len(table),
                MIN_DISCLOSURE_HOUSEHOLDS, len(counterparts), sum(shrunk_only))
    if any(comparable_kept):
        logger.warning("%s %d published rows of comparable levels (%s) keep their shrunk shares, the calibration targets, "
                       "although their pool is withheld", _LOG_TAG, sum(comparable_kept),
                       ", ".join(sorted(set(table.loc[comparable_kept, "education_level"]))))
    return result
