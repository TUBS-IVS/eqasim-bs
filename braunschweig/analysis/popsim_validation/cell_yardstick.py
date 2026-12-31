"""Per 100 m cell yardstick: the finished population against published census values per cell.

The mean age and the mean household size per 100 m cell are published by the census. What each of
them can show about a model that is steered towards age, person and household-size targets of the
same cells is reasoned in ADR-0282 ("What the judgement can show"). Definitions (design 2026-12-22
of the CleanCensus repository, section 2 "M1", "M1-klein", "M2" and the slope of section 2.1):

* M1 (``m1_years``): population-weighted mean absolute difference between the published and the
  modelled mean age (modelled age = age + 0.5) after a constant offset is added; the offset is the
  population-weighted mean of (published - modelled) over the valid cells of the row.
* M1-klein (``m1_small_years``): the same with the same offset, averaged over valid cells with at
  most ``SMALL_CELL_MAX_HOUSEHOLDS`` published households.
* M2 (``m2_percent``): 100 * sum(|persons / households - published size| * published households)
  / sum(published size * published households), cells with at least ``M2_MIN_HOUSEHOLDS``
  published households only (below that the published mean is distorted by the perturbation of
  small counts).
* ``slope``: population-weighted regression slope of the published on the modelled mean age over
  valid cells with at least ``SLOPE_MIN_POPULATION`` residents. A value well above 1 would mean
  the model is over-smoothed.
* ``size_target_wape_percent``: 100 * sum |modelled households - size target| / sum modelled, over
  all cells of the row and the six household sizes (6 = six and more). A FIT CHECK, no comparison
  with the census: the size columns of the prepared cell file are the harmonised, non-integer
  control targets of the model, not the published counts, which the file does not hold. For a run
  with ``private_households_only`` (#938) they are the targets of private households only, computed
  as in ``controls``; the published census values stay as they are.

Cells of a household: the finished population is judged at its HOME LOCATION. Each household's
home point is transformed to EPSG:3035 and floored to the 100 m grid (``cell_of_homes``), so
later relocation steps are included. The home stage clamps a home onto the edge of its cell where
the centroid of its building lies outside the cell (``synthesis.locations.home_cell``); on an edge,
flooring can count the household in the neighbouring cell. The homes within ``CELL_EDGE_TOLERANCE_M`` of a grid
line are therefore counted and reported as "cell ambiguous"; they stay in the measures.

Region: all census cells of the study-area Kreise (``ZGB_KREIS_PREFIXES``, first five ARS digits),
with or without a modelled home. Homes in a cell of another Kreis are unmatched and reported apart
from homes without a cell. M1, M2 and the slope use valid cells only; the size measure uses ALL
cells of the region (a cell with size targets but no modelled households counts).

Valid cell: published households > 0, published mean age > 0, published mean household size > 0,
residents minus (size * households) <= ``MAX_OUTSIDE_PRIVATE_HOUSEHOLDS`` (people outside private
households), modelled persons > 0 and households > 0. Rows: ``all``, ``city`` (ARS starts with
03101) and ``outside`` (the other Kreise of the region); each computes its own offset.

Full populations only: a sample holds only a part of the households of a cell, so below a sampling
rate of 1 the yardstick is not computed (``write_cell_yardstick``).

Caveat that belongs to every use of these numbers: the published values are census values
perturbed by the statistical office, not the truth.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.popsim_validation import controls as C
from braunschweig.data.cordon.network import ZGB_KREIS_PREFIXES
from braunschweig.popsim import private_households
from braunschweig.synthesis.locations.home_cell import CELL_SIZE_M, building_cell_id

LOGGER = logging.getLogger("braunschweig.analysis.popsim_validation.cell_yardstick")

# Published census columns, by their names in the prepared cell parquet. The hyphen alone does not
# mark a published value: the size columns below have it too and are prepared.
PUBLISHED_AGE_COLUMN = "Durchschnittsalter_Durchschnittsalter_100m-Gitter"
PUBLISHED_SIZE_COLUMN = "DurchschnHHGroesse_Durchschn_Haushaltsgroesse_100m-Gitter"
# Not POP_TOTAL_100m, which is a prepared, non-integer value.
PUBLISHED_POPULATION_COLUMN = "Einwohner_Bevoelkerungszahl_100m-Gitter"
PUBLISHED_HOUSEHOLDS_COLUMN = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter"
# Household-size control targets of the model (harmonised, non-integer), sizes 1 to 6 and more.
SIZE_TARGET_COLUMNS = (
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
# Share of unmatched or cell-ambiguous households above which the log line is a review warning.
WARN_SHARE = 0.05
# A home point this close (metres, EPSG:3035) to a 100 m grid line may belong to either cell.
CELL_EDGE_TOLERANCE_M = 0.01

SMALL_CELL_MAX_HOUSEHOLDS = 10
M2_MIN_HOUSEHOLDS = 15
SLOPE_MIN_POPULATION = 30
MAX_OUTSIDE_PRIVATE_HOUSEHOLDS = 10

ROWS = ("all", "city", "outside")
COLUMNS = ("m1_years", "m1_small_years", "m2_percent", "slope", "size_target_wape_percent", "cells")
# Columns each measure reads; a measure whose columns are missing is left out and reported.
_NEEDS = {
    "m1_years": (PUBLISHED_AGE_COLUMN, PUBLISHED_SIZE_COLUMN, PUBLISHED_POPULATION_COLUMN,
                 PUBLISHED_HOUSEHOLDS_COLUMN),
    "m2_percent": (PUBLISHED_SIZE_COLUMN, PUBLISHED_POPULATION_COLUMN,
                   PUBLISHED_HOUSEHOLDS_COLUMN),
}
_NEEDS["m1_small_years"] = _NEEDS["slope"] = _NEEDS["m1_years"]
# The size measure covers ALL cells of the region and needs only the six size targets.
_NEEDS["size_target_wape_percent"] = SIZE_TARGET_COLUMNS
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


# --- cell statistics ------------------------------------------------------------------------

def cell_of_homes(homes) -> pd.DataFrame:
    """100 m cell per household, from its home point (any CRS; transformed to EPSG:3035).

    Returns a frame indexed by ``household_id`` (as string) with ``cell`` (the cell id; ``None`` for
    an empty or missing home point, which the report counts as unmatched) and ``cell_ambiguous``
    (the point lies within ``CELL_EDGE_TOLERANCE_M`` of a 100 m grid line, see module docstring).
    """
    points = homes[["household_id", "geometry"]]
    points = gpd_to_3035(points)
    ids, ambiguous = [], []
    for point in points.geometry:
        missing = point is None or point.is_empty
        ids.append(None if missing else building_cell_id(point.y, point.x))
        ambiguous.append(not missing and any(
            abs(value - round(value / CELL_SIZE_M) * CELL_SIZE_M) <= CELL_EDGE_TOLERANCE_M
            for value in (point.x, point.y)))
    out = pd.DataFrame({"cell": pd.Series(ids, dtype=object), "cell_ambiguous": np.array(ambiguous, dtype=bool)})
    out.index = points["household_id"].astype(str).to_numpy()
    return out[~out.index.duplicated(keep="first")]


def gpd_to_3035(homes):
    """Home points in EPSG:3035 (a frame without a CRS is refused, never guessed)."""
    if homes.crs is None:
        raise ValueError("[cell_yardstick] the home points carry no CRS; cannot build the cells")
    return homes.to_crs(epsg=3035)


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
    unmatched: dict             # all homes left out: cells, persons, households
    outside_region: dict        # the part of them in a census cell of another Kreis
    cells_without_model: int
    persons: int
    households: int
    region_kreise: list = None
    region_cells: int = 0
    matched: bool = True
    ambiguous_households: int = None    # home on a cell edge; None = no home points were given


def _measure_row(frame: pd.DataFrame, available: set) -> dict:
    """The measures of one row; ``frame`` holds ALL cells of the row's region."""
    def has(measure):
        return set(_NEEDS[measure]) <= available

    row = {name: float("nan") for name in COLUMNS}
    # Size measure: all cells of the region and the six sizes (cells with a size target but no
    # modelled households count, with a modelled count of 0).
    if has("size_target_wape_percent") and len(frame):
        model = frame[[f"model_size_{s}" for s in range(1, SIZE_CLASSES + 1)]].to_numpy(dtype=float)
        target = frame[list(SIZE_TARGET_COLUMNS)].fillna(0).to_numpy(dtype=float)
        total = model.sum()
        if total > 0:
            row["size_target_wape_percent"] = float(100.0 * np.abs(model - target).sum() / total)

    # M1, M2, slope: valid cells only.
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
    row["cells"] = int(len(cells))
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
    return row


def _log_unmatched(unmatched: dict, outside_region: dict, persons: int, households: int) -> None:
    """Log the share of households without a census cell in the region (info when none, else warning)."""
    share = unmatched["households"] / households if households else 0.0
    message = ("[cell_yardstick] households matched to a census cell of the region: %d of %d, unmatched "
               "%d (%.1f%%), of these in a cell of another Kreis %d; persons unmatched %d of %d; "
               "home cells left out %d")
    args = (households - unmatched["households"], households, unmatched["households"],
            100.0 * share, outside_region["households"], unmatched["persons"], persons,
            unmatched["cells"])
    if unmatched["households"] == 0:
        LOGGER.info(message, *args)
    elif share > WARN_SHARE:
        LOGGER.warning(message + " -- ABOVE the %.0f%% review threshold: the home points may not "
                       "fit the cell file", *args, 100.0 * WARN_SHARE)
    else:
        LOGGER.warning(message, *args)


def _left_out(persons: pd.DataFrame) -> dict:
    """Home cells, persons and households of the persons that are left out."""
    return {"cells": int(persons["cell"].nunique()), "persons": int(len(persons)),
            "households": int(persons["household_id"].nunique())}


def cell_yardstick_report(persons: pd.DataFrame, cells: pd.DataFrame, *,
                          kreis_prefixes=ZGB_KREIS_PREFIXES) -> YardstickReport:
    """Compute the yardstick.

    ``persons`` has ``cell`` (the home cell id of the person's household, null when the household
    has no home point), ``household_id`` and ``age``; ``cells`` has ``cell``,
    ``RegionalSchlussel_ARS``, the published census columns and the size targets (missing ones are
    reported). The region is the cells whose ARS starts with one of ``kreis_prefixes``. Persons
    without a cell in the region are unmatched (counted, reported, left out); those in a cell of
    another Kreis are counted a second time on their own.
    """
    if cells["cell"].duplicated().any():
        raise ValueError("[cell_yardstick] the cell table has duplicate cell ids")
    available = {c for c in (*_MIN_COLUMNS, *SIZE_TARGET_COLUMNS) if c in cells.columns}
    missing = [c for c in (*_MIN_COLUMNS, *SIZE_TARGET_COLUMNS) if c not in available]
    if ARS_COLUMN not in cells.columns:
        missing.append(ARS_COLUMN)
    for column in missing:
        LOGGER.warning("[cell_yardstick] census column %r not available; the measures that "
                       "need it are left out", column)

    if ARS_COLUMN in cells.columns:
        kreise = sorted(kreis_prefixes)
        region = cells[_ars(cells).str[:5].isin(kreise)]
    else:
        LOGGER.warning("[cell_yardstick] no ARS column: the region is the whole cell table and "
                       "the rows city / outside are not available")
        kreise, region = [], cells

    n_persons, n_households = int(len(persons)), int(persons["household_id"].nunique())
    is_matched = persons["cell"].isin(set(region["cell"]))
    unmatched = _left_out(persons[~is_matched])
    outside_region = _left_out(persons[~is_matched & persons["cell"].isin(set(cells["cell"]))])
    _log_unmatched(unmatched, outside_region, n_persons, n_households)
    if not is_matched.any():
        LOGGER.warning("[cell_yardstick] no household matched a census cell of the region; no yardstick rows")
        return YardstickReport(pd.DataFrame(columns=["row", *COLUMNS]), missing, unmatched, outside_region,
                               0, n_persons, n_households, kreise, int(len(region)), matched=False)

    stats = _model_cells(persons[is_matched])
    region = region.merge(stats, left_on="cell", right_index=True, how="left")
    region[["n", "h"]] = region[["n", "h"]].fillna(0)
    for column in [c for c in region.columns if c.startswith("model_size_")]:
        region[column] = region[column].fillna(0)
    without_model = int(region["model_age"].isna().sum())

    rows = {"all": region}
    if kreise:
        is_city = _ars(region).str.startswith(CITY_ARS_PREFIX)
        rows["city"], rows["outside"] = region[is_city], region[~is_city]
    table = pd.DataFrame(
        [{"row": name, **(_measure_row(rows[name], available) if name in rows
                          else {**{c: float("nan") for c in COLUMNS}, "cells": 0})}
         for name in ROWS], columns=["row", *COLUMNS])
    table["cells"] = table["cells"].astype(int)
    LOGGER.info("[cell_yardstick] region %s: %d census cells (%d without a modelled person); "
                "valid cells all/city/outside: %s", kreise, len(region), without_model,
                "/".join(str(int(c)) for c in table["cells"]))
    return YardstickReport(table, missing, unmatched, outside_region, without_model, n_persons,
                           n_households, kreise, int(len(region)))


def _ars(cells: pd.DataFrame) -> pd.Series:
    """The twelve-digit ARS of each cell (a lost leading zero is padded)."""
    return cells[ARS_COLUMN].astype(str).str.zfill(12)


def cell_yardstick(persons: pd.DataFrame, cells: pd.DataFrame, *,
                   kreis_prefixes=ZGB_KREIS_PREFIXES) -> pd.DataFrame:
    """The yardstick table (rows all, city, outside); see :func:`cell_yardstick_report`."""
    return cell_yardstick_report(persons, cells, kreis_prefixes=kreis_prefixes).table


# --- loading and reporting ------------------------------------------------------------------

def load_yardstick_cells(parquet_path, *, private_households_only: bool = False) -> pd.DataFrame:
    """Read the id, the ARS, the published census columns and the size targets from the prepared parquet.

    The census columns are looked up by their exact names, so a prepared neighbour of a published
    column (``POP_TOTAL_100m``, ``..._100m-Gitter_adj``) never stands in for it. Missing columns are
    left out (reported by the yardstick). The ARS column is ``RegionalSchl\u00fcssel_ARS`` in the file.

    With ``private_households_only`` the size targets of the region are those of private households
    (``controls.keep_private_households``); the returned columns are the same. A file that cannot
    give them raises ``ValueError``.
    """
    import pyarrow.parquet as pq
    from braunschweig.popsim.prepared_cells import clean_col_name

    raw_names = pq.ParquetFile(parquet_path).schema.names
    chosen = {"cell": raw_names[0]}
    ars_names = {clean_col_name(ARS_COLUMN), clean_col_name("RegionalSchl\u00fcssel_ARS")}
    for raw in raw_names:
        if clean_col_name(raw) in ars_names:
            chosen.setdefault(ARS_COLUMN, raw)
    for wanted in (*_MIN_COLUMNS, *SIZE_TARGET_COLUMNS):
        if wanted in raw_names:
            chosen[wanted] = wanted
    # Read for the calculation of the private households only, not returned.
    inputs_only = (private_households.RESIDENTS_COLUMN, private_households.OUTSIDE_COLUMN)
    if private_households_only:
        for raw in raw_names:
            if clean_col_name(raw) in inputs_only:
                chosen.setdefault(clean_col_name(raw), raw)
    frame = pd.read_parquet(parquet_path, columns=list(chosen.values()))
    frame.columns = list(chosen.keys())
    if private_households_only:
        _keep_private_size_targets(frame, parquet_path)
        frame = frame.drop(columns=[column for column in inputs_only if column in frame.columns])
    return frame


def _keep_private_size_targets(frame: pd.DataFrame, parquet_path) -> None:
    """Replace the size targets of ``frame`` by those of private households, in place (#938)."""
    from braunschweig.popsim.prepared_cells import clean_col_name

    names = {column: clean_col_name(column) for column in SIZE_TARGET_COLUMNS if column in frame.columns}
    work = frame.rename(columns=names)
    work["ars5"] = _ars(work).str[:5] if ARS_COLUMN in work.columns else pd.NA
    C.keep_private_households(work, parquet_path)
    for column, name in names.items():
        frame[column] = work[name]


def markdown_section(report: YardstickReport) -> str:
    """The summary.md section of the yardstick."""
    head = ["## Cell yardstick: mean age and persons per household vs. published census values", ""]
    unmatched, outside = report.unmatched, report.outside_region
    households = max(report.households, 1)
    unmatched_line = (
        f"- Left out of the table, home not in a census cell of the region: {unmatched['households']:,} of "
        f"{report.households:,} households ({100.0 * unmatched['households'] / households:.1f} %), "
        f"{unmatched['persons']:,} of {report.persons:,} persons. In a cell of another Kreis: "
        f"{outside['households']:,} households, {outside['persons']:,} persons, {outside['cells']:,} home cells. "
        f"Without a cell (no home point, or the cell is not in the cell file): "
        f"{unmatched['households'] - outside['households']:,} households, "
        f"{unmatched['persons'] - outside['persons']:,} persons, "
        f"{unmatched['cells'] - outside['cells']:,} home cells.")
    if not report.matched:
        return "\n".join([*head, "not available: no household could be matched to a census cell "
                          "of the region (home points and cell file do not fit).", "", unmatched_line])
    lines = [
        *head,
        "M1 (mean age) and M2 (persons per household) compare the finished population, at its home "
        "locations, with PERTURBED census values published per 100 m cell (not with the truth). Only "
        "the mean age is a value the model is not steered towards directly, and even its age groups "
        "are control targets; the published household size rests on the same counts as the targets "
        "(ADR-0282). size_target_wape_percent is the distance to the model's own household-size "
        "control targets: a fit check, no comparison with the census. M1, M2 and slope use valid "
        "cells; the size measure uses all cells of the region.", "",
        report.table.to_string(index=False, float_format=lambda v: f"{v:.3f}"), "",
        f"- Persons {report.persons:,}, households {report.households:,}.",
        unmatched_line,
        f"- Region: {report.region_cells:,} census cells of the Kreise {', '.join(report.region_kreise)}"
        if report.region_kreise else f"- Region: all {report.region_cells:,} cells of the file "
        "(no ARS column).",
        f"- Census cells of the region without any modelled person: {report.cells_without_model:,}.",
    ]
    if report.ambiguous_households is not None:
        lines.append(
            f"- cell ambiguous: the home of {report.ambiguous_households:,} of {report.households:,} households "
            f"({100.0 * report.ambiguous_households / households:.1f} %) lies within {CELL_EDGE_TOLERANCE_M} m of "
            "a cell edge and may be counted in the neighbouring cell.")
    for column in report.missing_columns:
        lines.append(f"- not available: census column `{column}`; the measures that need it "
                     "are left out.")
    return "\n".join(lines)


def unavailable_section(reason: str) -> str:
    """The summary.md section when the yardstick could not run at all."""
    return ("## Cell yardstick: mean age and persons per household vs. published census values"
            f"\n\nnot available: {reason}")


def write_cell_yardstick(persons: pd.DataFrame, homes, parquet_path, out_dir, *, sampling_rate=1.0,
                         kreis_prefixes=ZGB_KREIS_PREFIXES, private_households_only: bool = False) -> str:
    """Compute, write ``cell_yardstick.csv`` (not when nothing matched) and return the section.

    ``homes`` is the GeoDataFrame of home points (``household_id``, ``geometry``, any CRS).
    Below a ``sampling_rate`` of 1 nothing is computed: the cells of a sample hold only a part of
    the households the census values and size targets describe. ``private_households_only``: see
    :func:`load_yardstick_cells`.
    """
    if sampling_rate < 1.0:
        reason = (f"sampling rate {sampling_rate:g}: the cells of a sample hold only a part of their "
                  "households, the yardstick needs the full population")
        LOGGER.warning("[cell_yardstick] skipped, %s", reason)
        return unavailable_section(reason)
    parquet_path = Path(parquet_path)
    if not parquet_path.exists():
        LOGGER.warning("[cell_yardstick] cell file %s not found; yardstick skipped", parquet_path)
        return unavailable_section(f"cell file `{parquet_path}` not found")
    cells = load_yardstick_cells(parquet_path, private_households_only=private_households_only)
    home_cells = cell_of_homes(homes)
    work = persons[["household_id", "age"]].copy()
    household = work["household_id"].astype(str)
    work["cell"] = household.map(home_cells["cell"])
    report = cell_yardstick_report(work, cells, kreis_prefixes=kreis_prefixes)
    report.ambiguous_households = int(
        home_cells.loc[home_cells.index.isin(household), "cell_ambiguous"].sum())
    share = report.ambiguous_households / max(report.households, 1)
    LOGGER.log(logging.WARNING if share > WARN_SHARE else logging.INFO,
               "[cell_yardstick] cell ambiguous: %d of %d households (%.1f%%) have a home within %s m "
               "of a cell edge", report.ambiguous_households, report.households, 100.0 * share,
               CELL_EDGE_TOLERANCE_M)
    if report.matched:
        report.table.to_csv(Path(out_dir) / "cell_yardstick.csv", index=False)
    return markdown_section(report)
