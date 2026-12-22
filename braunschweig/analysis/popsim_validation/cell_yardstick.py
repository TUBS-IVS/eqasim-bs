"""Per 100 m cell yardstick: the finished population against census values no model step uses.

The census publishes, per 100 m cell, a mean age and a mean household size. Neither is a
PopulationSim control, a swap target or an input of the denoising, so they can judge the finished
population without rewarding a fit to noise. Definitions (design 2026-12-22 of the CleanCensus
repository, section 2 "M1", "M1-klein", "M2" and the slope of section 2.1):

* M1 (``m1_years``): population-weighted mean absolute difference between the published and the
  modelled mean age (modelled age = age + 0.5) after a constant offset is added; the offset is the
  population-weighted mean of (published - modelled) over the valid cells of the row.
* M1-klein (``m1_small_years``): the same with the same offset, averaged over valid cells with at
  most ``SMALL_CELL_MAX_HOUSEHOLDS`` published households.
* M2 (``m2_percent``): 100 * sum(|persons / households - published size| * published households)
  / sum(published size * published households), cells with at least ``M2_MIN_HOUSEHOLDS``
  published households only (below that the published mean is distorted by the 0/3 rule).
* ``slope``: population-weighted regression slope of the published on the modelled mean age over
  valid cells with at least ``SLOPE_MIN_POPULATION`` residents. A value well above 1 would mean
  the model is over-smoothed.
* ``size_wape_percent``: 100 * sum |modelled - published household count| / sum modelled, over all
  cells and the six household sizes (6 = six and more).
* ``size_noise_floor_percent``: the same measure that a perfect population, whose own household
  counts were published with the census noise rule, would show: 100 * sum E|published(n) - n| /
  sum n with ``n`` the modelled household count of a cell and size.

Valid cell: published households > 0, published mean age > 0, published mean household size > 0,
residents minus (size * households) <= ``MAX_OUTSIDE_PRIVATE_HOUSEHOLDS`` (people outside private
households), modelled persons > 0 and households > 0. Rows: ``all``, ``city`` (ARS starts with
03101) and ``outside``; each computes its own offset.

Caveats that belong to every use of these numbers: the published values are census values
perturbed by the statistical office, not the truth. The noise rule (1 -> 3 with 1/3, 2 -> 3 with
2/3, otherwise 0; from 3 on a rounded normal error with standard deviation 1.385 clipped to +-4,
results below 3 appear as 3) is an ASSUMPTION; the office does not publish its parameters. The
noise floor is only as good as that assumption.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

LOGGER = logging.getLogger("braunschweig.analysis.popsim_validation.cell_yardstick")

# Published (hyphen) census columns of the prepared cell parquet. The underscore variants of the
# same names are prepared control targets and are NOT used here.
PUBLISHED_AGE_COLUMN = "Durchschnittsalter_Durchschnittsalter_100m-Gitter"
PUBLISHED_SIZE_COLUMN = "DurchschnHHGroesse_Durchschn_Haushaltsgroesse_100m-Gitter"
PUBLISHED_POPULATION_COLUMN = "POP_TOTAL_100m"
PUBLISHED_HOUSEHOLDS_COLUMN = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter"
PUBLISHED_SIZE_CLASS_COLUMNS = (
    "1_Person_Groesse_des_privaten_Haushalts_100m-Gitter",
    "2_Personen_Groesse_des_privaten_Haushalts_100m-Gitter",
    "3_Personen_Groesse_des_privaten_Haushalts_100m-Gitter",
    "4_Personen_Groesse_des_privaten_Haushalts_100m-Gitter",
    "5_Personen_Groesse_des_privaten_Haushalts_100m-Gitter",
    "6_Personen_und_mehr_Groesse_des_privaten_Haushalts_100m-Gitter",
)
ARS_COLUMN = "RegionalSchlussel_ARS"
CITY_ARS_PREFIX = "03101"
SIZE_CLASSES = 6

SMALL_CELL_MAX_HOUSEHOLDS = 10
M2_MIN_HOUSEHOLDS = 15
SLOPE_MIN_POPULATION = 30
MAX_OUTSIDE_PRIVATE_HOUSEHOLDS = 10

# Census noise rule (ASSUMPTION, see module docstring).
NOISE_SIGMA = 1.385
NOISE_MAX_SHIFT = 4
NOISE_MIN_PUBLISHED = 3

ROWS = ("all", "city", "outside")
COLUMNS = ("m1_years", "m1_small_years", "m2_percent", "slope", "size_wape_percent",
           "size_noise_floor_percent", "cells")
# Columns each measure reads; a measure whose columns are missing is left out and reported.
_NEEDS = {
    "m1_years": (PUBLISHED_AGE_COLUMN, PUBLISHED_SIZE_COLUMN, PUBLISHED_POPULATION_COLUMN,
                 PUBLISHED_HOUSEHOLDS_COLUMN),
    "m2_percent": (PUBLISHED_SIZE_COLUMN, PUBLISHED_POPULATION_COLUMN,
                   PUBLISHED_HOUSEHOLDS_COLUMN),
}
_NEEDS["m1_small_years"] = _NEEDS["slope"] = _NEEDS["m1_years"]
_NEEDS["size_wape_percent"] = _NEEDS["size_noise_floor_percent"] = (
    *_NEEDS["m2_percent"], *PUBLISHED_SIZE_CLASS_COLUMNS)
_MIN_COLUMNS = (PUBLISHED_AGE_COLUMN, PUBLISHED_SIZE_COLUMN, PUBLISHED_POPULATION_COLUMN,
                PUBLISHED_HOUSEHOLDS_COLUMN)


# --- measures on plain arrays -------------------------------------------------------------

def _m1(model, published, weights, small_mask=None):
    """Offset-corrected weighted mean absolute age error; second value only over ``small_mask``."""
    model, published, weights = (np.asarray(a, dtype=float) for a in (model, published, weights))
    if len(weights) == 0 or weights.sum() <= 0:
        return float("nan"), float("nan")
    offset = np.average(published - model, weights=weights)
    error = np.abs(published - (model + offset))
    small = float("nan")
    if small_mask is not None:
        small_mask = np.asarray(small_mask, dtype=bool)
        if small_mask.any() and weights[small_mask].sum() > 0:
            small = float(np.average(error[small_mask], weights=weights[small_mask]))
    return float(np.average(error, weights=weights)), small


def _m2(persons_per_household, published_size, published_households):
    """Weighted relative error (percent) of persons per household."""
    p, s, h = (np.asarray(a, dtype=float)
               for a in (persons_per_household, published_size, published_households))
    denominator = float((s * h).sum())
    if len(h) == 0 or denominator <= 0:
        return float("nan")
    return float(100.0 * (np.abs(p - s) * h).sum() / denominator)


def _slope(model, published, weights):
    """Weighted regression slope of ``published`` on ``model``."""
    x, y, w = (np.asarray(a, dtype=float) for a in (model, published, weights))
    if len(w) < 2 or w.sum() <= 0:
        return float("nan")
    mx, my = np.average(x, weights=w), np.average(y, weights=w)
    variance = float((w * (x - mx) ** 2).sum())
    return float((w * (x - mx) * (y - my)).sum() / variance) if variance > 0 else float("nan")


def _noise_pmf(sigma=NOISE_SIGMA, max_shift=NOISE_MAX_SHIFT):
    """Probability of each integer noise shift -max..max (rounded normal, tails clipped)."""
    def cdf(x):
        return 0.5 * (1.0 + math.erf(x / (sigma * math.sqrt(2.0))))
    shifts = np.arange(-max_shift, max_shift + 1)
    pmf = np.array([cdf(k + 0.5) - cdf(k - 0.5) for k in shifts])
    pmf[0] = cdf(-max_shift + 0.5)
    pmf[-1] = 1.0 - cdf(max_shift - 0.5)
    return shifts, pmf


def expected_noise_error(true_count):
    """E|published - true| for each true household count under the (assumed) noise rule."""
    counts = np.asarray(true_count, dtype=int)
    shifts, pmf = _noise_pmf()
    out = np.zeros(counts.shape, dtype=float)
    out[counts == 1] = (1 / 3) * 2 + (2 / 3) * 1
    out[counts == 2] = (2 / 3) * 1 + (1 / 3) * 2
    big = counts >= 3
    if big.any():
        n = counts[big][:, None]
        published = np.maximum(NOISE_MIN_PUBLISHED, n + shifts[None, :])
        out[big] = (np.abs(published - n) * pmf[None, :]).sum(axis=1)
    return out


# --- cell statistics ------------------------------------------------------------------------

def cell_of_persons(persons: pd.DataFrame) -> pd.Series:
    """100 m cell id of each person: the ``ZENSUS100m`` column, else the household id prefix.

    The synthetic household id is ``<cell>_<donor id>_<occurrence>``
    (``braunschweig.popsim.expand.assign_synthetic_household_ids``), so the cell is everything
    before the last two underscores. Persons whose cell is wrong simply fail to match the cell
    table and are counted as unmatched in the report.
    """
    if "ZENSUS100m" in persons.columns:
        return persons["ZENSUS100m"].astype(str)
    return persons["household_id"].astype(str).str.rsplit("_", n=2).str[0]


def _model_cells(persons: pd.DataFrame) -> pd.DataFrame:
    """Per cell: persons ``n``, households ``h``, mean age, household counts per size class."""
    work = persons[["cell", "household_id", "age"]].copy()
    work["age_mid"] = pd.to_numeric(work["age"], errors="coerce") + 0.5
    grouped = work.groupby("cell")
    stats = pd.DataFrame({
        "n": grouped.size(),
        "h": grouped["household_id"].nunique(),
        "model_age": grouped["age_mid"].mean()})
    sizes = work.groupby(["cell", "household_id"]).size().clip(upper=SIZE_CLASSES)
    per_class = sizes.groupby(level="cell").value_counts().unstack(fill_value=0)
    for size in range(1, SIZE_CLASSES + 1):
        stats[f"model_size_{size}"] = per_class.get(size, pd.Series(dtype=float)).reindex(
            stats.index).fillna(0).to_numpy()
    return stats


@dataclass
class YardstickReport:
    """The yardstick table plus what could not be computed or matched (never dropped silently)."""

    table: pd.DataFrame
    missing_columns: list
    unmatched: dict
    cells_without_model: int
    persons: int
    households: int


def _measure_row(frame: pd.DataFrame, available: set) -> dict:
    valid = np.ones(len(frame), dtype=bool)
    if PUBLISHED_HOUSEHOLDS_COLUMN in available:
        valid &= (frame[PUBLISHED_HOUSEHOLDS_COLUMN] > 0).to_numpy()
    if PUBLISHED_AGE_COLUMN in available:
        valid &= (frame[PUBLISHED_AGE_COLUMN] > 0).to_numpy()
    if PUBLISHED_SIZE_COLUMN in available:
        valid &= (frame[PUBLISHED_SIZE_COLUMN] > 0).to_numpy()
    if {PUBLISHED_SIZE_COLUMN, PUBLISHED_HOUSEHOLDS_COLUMN, PUBLISHED_POPULATION_COLUMN} <= available:
        outside = (frame[PUBLISHED_POPULATION_COLUMN]
                   - frame[PUBLISHED_SIZE_COLUMN] * frame[PUBLISHED_HOUSEHOLDS_COLUMN])
        valid &= (outside <= MAX_OUTSIDE_PRIVATE_HOUSEHOLDS).to_numpy()
    valid &= ((frame["n"] > 0) & (frame["h"] > 0)).to_numpy()
    cells = frame[valid]
    row = {name: float("nan") for name in COLUMNS}
    row["cells"] = int(len(cells))

    def has(measure):
        return set(_NEEDS[measure]) <= available

    if len(cells) == 0:
        return row
    households = cells[PUBLISHED_HOUSEHOLDS_COLUMN] if PUBLISHED_HOUSEHOLDS_COLUMN in available else None
    population = cells[PUBLISHED_POPULATION_COLUMN] if PUBLISHED_POPULATION_COLUMN in available else None
    if has("m1_years"):
        small = (households <= SMALL_CELL_MAX_HOUSEHOLDS).to_numpy()
        row["m1_years"], row["m1_small_years"] = _m1(
            cells["model_age"], cells[PUBLISHED_AGE_COLUMN], population, small)
        big = (population >= SLOPE_MIN_POPULATION).to_numpy()
        row["slope"] = _slope(cells["model_age"][big], cells[PUBLISHED_AGE_COLUMN][big],
                              population[big])
    if has("m2_percent"):
        enough = (households >= M2_MIN_HOUSEHOLDS).to_numpy()
        row["m2_percent"] = _m2((cells["n"] / cells["h"])[enough],
                                cells[PUBLISHED_SIZE_COLUMN][enough], households[enough])
    if has("size_wape_percent"):
        model = cells[[f"model_size_{s}" for s in range(1, SIZE_CLASSES + 1)]].to_numpy(dtype=float)
        published = cells[list(PUBLISHED_SIZE_CLASS_COLUMNS)].fillna(0).to_numpy(dtype=float)
        total = model.sum()
        if total > 0:
            row["size_wape_percent"] = float(100.0 * np.abs(model - published).sum() / total)
            row["size_noise_floor_percent"] = float(
                100.0 * expected_noise_error(model.round().astype(int)).sum() / total)
    return row


def cell_yardstick_report(persons: pd.DataFrame, cells: pd.DataFrame) -> YardstickReport:
    """Compute the yardstick; ``persons`` has ``cell, household_id, age``, ``cells`` has ``cell``,
    ``RegionalSchlussel_ARS`` and the published census columns (missing ones are reported)."""
    if cells["cell"].duplicated().any():
        raise ValueError("[cell_yardstick] the cell table has duplicate cell ids")
    available = {c for c in (*_MIN_COLUMNS, *PUBLISHED_SIZE_CLASS_COLUMNS) if c in cells.columns}
    missing = [c for c in (*_MIN_COLUMNS, *PUBLISHED_SIZE_CLASS_COLUMNS) if c not in available]
    if ARS_COLUMN not in cells.columns:
        missing.append(ARS_COLUMN)
    for column in missing:
        LOGGER.warning("[cell_yardstick] census column %r not available; the measures that "
                       "need it are left out", column)

    stats = _model_cells(persons)
    in_table = stats.index.isin(cells["cell"])
    lost = persons["cell"].isin(stats.index[~in_table])
    unmatched = {"cells": int((~in_table).sum()), "persons": int(lost.sum()),
                 "households": int(persons.loc[lost, "household_id"].nunique())}
    LOGGER.warning("[cell_yardstick] unmatched to a census cell: %d cells, %d persons, %d "
                   "households (of %d persons, %d households)", unmatched["cells"],
                   unmatched["persons"], unmatched["households"], len(persons),
                   persons["household_id"].nunique())
    joined = cells.merge(stats, left_on="cell", right_index=True, how="left")
    joined[["n", "h"]] = joined[["n", "h"]].fillna(0)
    for column in [c for c in joined.columns if c.startswith("model_size_")]:
        joined[column] = joined[column].fillna(0)
    without_model = int(joined["model_age"].isna().sum())

    rows = {"all": joined}
    if ARS_COLUMN in cells.columns:
        is_city = joined[ARS_COLUMN].astype(str).str.zfill(12).str.startswith(CITY_ARS_PREFIX)
        rows["city"], rows["outside"] = joined[is_city], joined[~is_city]
    table = pd.DataFrame(
        [{"row": name, **(_measure_row(rows[name], available) if name in rows
                          else {**{c: float("nan") for c in COLUMNS}, "cells": 0})}
         for name in ROWS], columns=["row", *COLUMNS])
    table["cells"] = table["cells"].astype(int)
    LOGGER.info("[cell_yardstick] valid cells all/city/outside: %s",
                "/".join(str(int(c)) for c in table["cells"]))
    return YardstickReport(table, missing, unmatched, without_model, int(len(persons)),
                           int(persons["household_id"].nunique()))


def cell_yardstick(persons: pd.DataFrame, cells: pd.DataFrame) -> pd.DataFrame:
    """The yardstick table (rows all, city, outside); see :func:`cell_yardstick_report`."""
    return cell_yardstick_report(persons, cells).table


# --- loading and reporting ------------------------------------------------------------------

def load_yardstick_cells(parquet_path) -> pd.DataFrame:
    """Read the id, ARS and the published census columns that exist in the prepared parquet.

    The raw column names are matched, not the cleaned ones: cleaning turns the hyphen into an
    underscore, which would mix the published ``100m-Gitter`` columns with the prepared
    ``100m_Gitter`` targets. Missing columns are left out (reported by the yardstick).
    """
    import pyarrow.parquet as pq
    from braunschweig.popsim.prepared_cells import clean_col_name

    raw_names = pq.ParquetFile(parquet_path).schema.names
    chosen = {"cell": raw_names[0]}
    for raw in raw_names:
        if clean_col_name(raw) == clean_col_name(ARS_COLUMN):
            chosen.setdefault(ARS_COLUMN, raw)
    for wanted in (*_MIN_COLUMNS, *PUBLISHED_SIZE_CLASS_COLUMNS):
        for raw in raw_names:
            if clean_col_name(raw) == clean_col_name(wanted) and (
                    "-" in raw or "-" not in wanted):
                chosen.setdefault(wanted, raw)
    frame = pd.read_parquet(parquet_path, columns=list(chosen.values()))
    frame.columns = list(chosen.keys())
    return frame


def markdown_section(report: YardstickReport) -> str:
    """The summary.md section of the yardstick."""
    lines = [
        "## Cell yardstick: mean age and persons per household vs. published census values", "",
        "Mean age and mean household size per 100 m cell are published by the census but used by "
        "no model step. M1 and M2 compare the finished population with these published, "
        "PERTURBED census values (not with the truth). The noise floor is the error a perfect "
        "population would show against its own noisy census; its noise rule is an ASSUMPTION "
        "(the statistical office does not publish its parameters).", "",
        report.table.to_string(index=False, float_format=lambda v: f"{v:.3f}"), "",
        f"- Persons {report.persons:,}, households {report.households:,}.",
        f"- Not matched to a census cell: {report.unmatched['cells']:,} cells, "
        f"{report.unmatched['persons']:,} persons, {report.unmatched['households']:,} "
        "households (left out of the table above).",
        f"- Census cells without any modelled person: {report.cells_without_model:,}.",
    ]
    for column in report.missing_columns:
        lines.append(f"- not available: census column `{column}`; the measures that need it "
                     "are left out.")
    return "\n".join(lines)


def unavailable_section(reason: str) -> str:
    """The summary.md section when the yardstick could not run at all."""
    return ("## Cell yardstick: mean age and persons per household vs. published census values"
            f"\n\nnot available: {reason}")


def write_cell_yardstick(persons: pd.DataFrame, parquet_path, out_dir) -> str:
    """Compute, write ``cell_yardstick.csv`` and return the summary.md section."""
    parquet_path = Path(parquet_path)
    if not parquet_path.exists():
        LOGGER.warning("[cell_yardstick] cell file %s not found; yardstick skipped", parquet_path)
        return unavailable_section(f"cell file `{parquet_path}` not found")
    cells = load_yardstick_cells(parquet_path)
    work = persons[["household_id", "age"]].copy()
    work["cell"] = cell_of_persons(persons).to_numpy()
    report = cell_yardstick_report(work, cells)
    report.table.to_csv(Path(out_dir) / "cell_yardstick.csv", index=False)
    return markdown_section(report)
