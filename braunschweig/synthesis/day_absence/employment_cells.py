"""Employment cells of the day-absence draw: adults who are not students by employment status (issue #419).

A refinement of the cells of :mod:`braunschweig.synthesis.day_absence.cells` (ADR-0212), switched by
``day_absence_employment_cells_enabled`` and applied only on the cells path. It changes the cell of the
persons in an ``adult:<band>`` cell and of no one else:

* ``employment_status`` ``vollzeit`` / ``teilzeit`` / ``geringfuegig`` / ``in_ausbildung`` -> the cell of
  the table ``srv2023_absence_by_employment.csv`` whose ``v_erw_codes`` holds the SrV twin of the label
  (:data:`SRV_CODE_BY_STATUS`: 9, 10, 11, 8), at that cell's SrV rate;
* ``nicht_erwerbstaetig`` -> the ``not_employed:<bands>`` cell holding the person's age band;
* any other label (``sonstiges``, ``erwerbstaetig_unspec``, a missing value): the status is unknown and
  is never read as "not employed"; the person stays in ``adult:<band>`` at today's rate. That fallback
  is counted and logged as a rate, WARNS above ``max_unknown_share`` and raises when it holds every adult
  of those cells (the column is then broken).

Students, persons under 18 and adults of unreadable ``P_TAET`` keep their cell, so their residual
probabilities are those of the draw without this switch. Far commuters (issue #419 joint accounting)
count inside the cell of their status, like every other person. The table, its cells, support floor and
pooling are owned by :mod:`braunschweig.calibration.srv_absence_employment`.
"""
from __future__ import annotations

import logging
import os

import pandas as pd

from braunschweig.calibration import srv_absence_employment as srv_employment
from braunschweig.synthesis.day_absence.absence import _check_reference_coverage
from braunschweig.synthesis.day_absence.cells import ADULT_CELL_PREFIX

logger = logging.getLogger(__name__)
_LOG_TAG = "[day absence employment cells]"

#: SrV ``V_ERW`` twin of each employed ``employment_status`` label of the synthetic persons (the four
#: labels of ``braunschweig.popsim.attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES``; a test pins them).
SRV_CODE_BY_STATUS = {"vollzeit": 9, "teilzeit": 10, "geringfuegig": 11, "in_ausbildung": 8}
NOT_EMPLOYED_STATUS = "nicht_erwerbstaetig"
STATUS_COLUMN = "employment_status"
#: ASSUMPTION: more than 5 % of the adults of the ``adult:<band>`` cells without a known employment
#: status signals a broken column (a guard, not a target), the bound of the P_TAET fallback of the cells.
DEFAULT_MAX_UNKNOWN_SHARE = 0.05


def load_employment_table(srv_dir: str) -> pd.DataFrame:
    """The committed table, read by column name; raises on a missing column, cell or rate."""
    path = os.path.join(srv_dir, srv_employment.ABSENCE_BY_EMPLOYMENT_TABLE)
    table = pd.read_csv(path, comment="#", encoding="utf-8", dtype={"v_erw_codes": str, "age_bands": str})
    missing = [c for c in srv_employment.COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} {srv_employment.ABSENCE_BY_EMPLOYMENT_TABLE} lacks the column(s) {missing}")
    if table["cell"].duplicated().any() or table["p_absent"].isna().any():
        raise ValueError(f"{_LOG_TAG} {srv_employment.ABSENCE_BY_EMPLOYMENT_TABLE} repeats a cell or lacks a rate")
    _check_reference_coverage("employment cell rates", dict(zip(table["cell"], table["p_absent"])),
                              set(table["cell"]))
    return table


def _lookup(table: pd.DataFrame) -> tuple[dict, dict]:
    """``({status label: cell}, {adult band: not-employed cell})``; raises on a gap or an overlap."""
    split = lambda value: value.split(srv_employment.BAND_SEPARATOR)  # noqa: E731
    employed = table[table["cell"].str.startswith(srv_employment.EMPLOYED_CELL_PREFIX)]
    not_employed = table[table["cell"].str.startswith(srv_employment.NOT_EMPLOYED_CELL_PREFIX)]
    by_status = {}
    for status, code in SRV_CODE_BY_STATUS.items():
        hits = [row.cell for row in employed.itertuples() if str(code) in split(row.v_erw_codes)]
        if len(hits) != 1:
            raise ValueError(f"{_LOG_TAG} V_ERW {code} ({status}) is in {len(hits)} employed cells, not one: {hits}")
        by_status[status] = hits[0]
    by_band = {}
    for row in not_employed.itertuples():
        for band in split(row.age_bands):
            if band in by_band:
                raise ValueError(f"{_LOG_TAG} band {band} is in two not-employed cells")
            by_band[band] = row.cell
    gaps = sorted(set(srv_employment.ADULT_BANDS) - set(by_band))
    if gaps:
        raise ValueError(f"{_LOG_TAG} no not-employed cell for the adult band(s) {gaps}")
    return by_status, by_band


def refine_cells(person_cells: pd.Series, persons: pd.DataFrame, table: pd.DataFrame, *,
                 max_unknown_share: float = DEFAULT_MAX_UNKNOWN_SHARE) -> tuple[pd.Series, dict, dict]:
    """``(cells, rates, counts)``: the cells of :func:`cells.assign_cells` with the ``adult:<band>`` persons
    moved to their employment cell, the rate of every employment cell, and the fallback counts.

    ``persons`` needs ``person_id`` and ``employment_status``; ``person_cells`` is indexed by person_id.
    """
    if STATUS_COLUMN not in persons.columns:
        raise ValueError(f"{_LOG_TAG} persons lack the column {STATUS_COLUMN!r}")
    by_status, by_band = _lookup(table)
    status = persons.set_index("person_id")[STATUS_COLUMN].reindex(person_cells.index)
    in_scope = person_cells.str.startswith(ADULT_CELL_PREFIX)
    band = person_cells.str.slice(len(ADULT_CELL_PREFIX))
    new = status.map(by_status)
    not_employed = status.eq(NOT_EMPLOYED_STATUS)
    new[not_employed] = band[not_employed].map(by_band)
    unknown = in_scope & new.isna()
    refined = person_cells.where(~in_scope | unknown, new).rename(person_cells.name)
    n_scope, n_unknown = int(in_scope.sum()), int(unknown.sum())
    share = n_unknown / n_scope if n_scope else 0.0
    logger.info("%s employment status of the adults who are not students: primary %d/%d (%.2f%%), fallback %d "
                "(%.2f%%) of unknown status stay in their age-band cell at the rate of today's draw; unknown labels %s",
                _LOG_TAG, n_scope - n_unknown, n_scope, 100.0 * (1.0 - share) if n_scope else 0.0, n_unknown,
                100.0 * share, {str(k): int(v) for k, v in status[unknown].astype(str).value_counts().items()})
    if n_scope and n_unknown == n_scope:
        raise ValueError(f"{_LOG_TAG} not one of the {n_scope} adults has a known employment status; "
                         f"the {STATUS_COLUMN} column is broken")
    if share > max_unknown_share:
        logger.warning("%s %.2f%% of the adults have an unknown employment status, above the bound %.2f%%",
                       _LOG_TAG, 100.0 * share, 100.0 * max_unknown_share)
    rates = {row.cell: float(row.p_absent) for row in table.itertuples()}
    counts = {"n_adults_in_scope": n_scope, "n_adults_unknown_employment": n_unknown,
              "share_adults_unknown_employment": share if n_scope else float("nan"),
              "n_by_employment_cell": {c: int(n) for c, n in refined[in_scope].value_counts().sort_index().items()}}
    return refined, rates, counts
