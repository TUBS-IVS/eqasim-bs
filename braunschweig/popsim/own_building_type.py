"""Draw the own building of every household for the home placement (issue #927).

With ``building_type_control: "surroundings"`` the household attribute ``building_type_3class`` (from MiD
``haustyp``) describes the settlement block, not the building the household lives in. The home placement
needs the own building, so the PopulationSim stage draws one per household from the dwellings of its cell:

* Counts: the households of a cell times the dwelling shares of its three building classes, rounded to
  the households of the cell (largest remainder). A cell without a dwelling count takes the shares of its
  1 km square, then of its Kreis (``building_type_targets.rescale_building_type_to_households_with_report``).
  The households are those of the synthetic population, not the census count of the cell.
* One/two-family dwellings: a weighted draw without replacement. The weight of a household is how much
  more often its tenure, times how much more often its size, occurs in one/two-family houses than in
  apartment buildings (the committed profile table, :data:`PROFILE_RELPATH`).
* Other buildings: a uniform draw from the rest. The remaining households live in apartment buildings.

ASSUMPTION: tenure and household size act independently on the own building, so their two ratios are
multiplied; the grid publishes neither crossed with the building type.

Each cell has its own generator and works on its households sorted by id, so a cell depends neither on
the row order nor on other cells, and no other random stream of the pipeline moves. The draw covers the
FULL population: ``synthesis.population.sampled`` passes the column on, so a sampled run places a
household by the building it has in the full run.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.popsim import building_type_targets, control_spec, folders
from braunschweig.popsim.cells import parse_inspire_id
from braunschweig.popsim.controls import largest_remainder_round
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.popsim.mid.control_cells import _ARS_COLUMN
from braunschweig.popsim.stage.cell_attributes import derive_geo_kreis_from_ars
from braunschweig.synthesis.locations.cell_building_signals import DWELLING_COUNT_COLS, OWN_BUILDING_TYPE_COLUMN

logger = logging.getLogger(__name__)

#: Stage tag of every log line of this module.
LOG_TAG = "popsim.own_building_type"

#: The committed profile table, relative to ``data_path``. Its definitions are in
#: ``scripts/extract_zensus2022_household_profile_by_building_type.py`` and its header.
PROFILE_RELPATH = "braunschweig/calibration/zensus2022_household_profile_by_building_type.csv"

#: Building class of the dwelling columns -> value of the drawn column, as in ``building_type_3class``.
LABEL_BY_CLASS = {"efh_zfh": "ein_zweifamilienhaus", "mfh": "mehrfamilienhaus", "sonst": "sonstiges"}

#: Second entry of the seed sequence of a cell ``[random_seed, offset, north, east]``: keeps the draw
#: apart from every other stream that starts from ``random_seed``.
SEED_OFFSET = 927051

_TENURES = ("owner", "renter")
#: The last household size of the profile stands for this size and more.
_LARGEST_SIZE = 6
_PROFILE_CATEGORIES = {"tenure": _TENURES,
                       "household_size": tuple(str(size) for size in range(1, _LARGEST_SIZE + 1))}
_PROFILE_BUILDING_TYPES = ("one_two_family", "apartment")
#: Columns of the ``households`` argument of :func:`assign_own_building_type`.
HOUSEHOLD_COLUMNS = ("household_id", "ZENSUS100m", "housing_tenure", "household_size")


def load_profile(data_path) -> pd.DataFrame:
    """Read and check the committed profile table (columns as in its extract script).

    Raises ``ValueError`` when a row is absent or double, a share is not positive (a household of that
    category could never, or always, be drawn) or the shares of an attribute do not sum to 1.
    """
    path = Path(data_path) / PROFILE_RELPATH
    profile = pd.read_csv(path, comment="#", dtype={"category": str})
    expected = {(building_type, attribute, category) for building_type in _PROFILE_BUILDING_TYPES
                for attribute, categories in _PROFILE_CATEGORIES.items() for category in categories}
    keys = list(profile[["building_type", "attribute", "category"]].itertuples(index=False, name=None))
    if len(keys) != len(expected) or set(keys) != expected:
        raise ValueError(f"[{LOG_TAG}] {path} must hold each of the rows {sorted(expected)} once; "
                         f"found {sorted(keys)}")
    sums = profile.groupby(["building_type", "attribute"])["share"].sum()
    if not (profile["share"] > 0).all() or (sums - 1.0).abs().gt(1e-5).any():
        raise ValueError(f"[{LOG_TAG}] {path}: every share must be positive and those of an attribute sum to 1; "
                         f"sums {sums.to_dict()}")
    return profile


def _check_households(households: pd.DataFrame, cells: pd.DataFrame) -> pd.Series:
    """Refuse a household the draw cannot use; return the sizes as numbers."""
    missing = [column for column in HOUSEHOLD_COLUMNS if column not in households.columns]
    if missing:
        raise ValueError(f"[{LOG_TAG}] the households lack the column(s) {missing}")
    size = pd.to_numeric(households["household_size"], errors="coerce")
    for column, bad, rule in (
            ("household_id", households["household_id"].isna() | households["household_id"].duplicated(),
             "must be present and unique"),
            ("ZENSUS100m", ~households["ZENSUS100m"].isin(cells["ZENSUS100m"]), "must be a cell of the cells frame"),
            ("housing_tenure", ~households["housing_tenure"].isin(_TENURES), f"must be one of {_TENURES}"),
            ("household_size", ~(size >= 1), "must be at least 1")):
        if bad.any():
            raise ValueError(
                f"[{LOG_TAG}] {int(bad.sum())} of {len(households)} households: {column} {rule} "
                f"(e.g. {households.loc[bad, column].iloc[0]!r} of household "
                f"{households.loc[bad, 'household_id'].iloc[0]!r})")
    return size


def _one_two_family_weights(households: pd.DataFrame, size: pd.Series, profile: pd.DataFrame) -> np.ndarray:
    """Ratio of the tenure shares times ratio of the size shares, one/two-family over apartment."""
    shares = profile.pivot(index=["attribute", "category"], columns="building_type", values="share")
    ratio = shares["one_two_family"] / shares["apartment"]
    category = size.astype(int).clip(upper=_LARGEST_SIZE).astype(str)
    return (households["housing_tenure"].map(ratio["tenure"]).to_numpy(dtype="float64")
            * category.map(ratio["household_size"]).to_numpy(dtype="float64"))


def _class_targets(cells: pd.DataFrame, n_by_cell: pd.Series) -> tuple[pd.DataFrame, dict]:
    """Unrounded households per building class of every cell that has households, and the tier report."""
    dwelling_columns = [column for columns in DWELLING_COUNT_COLS.values() for column in columns]
    missing = [c for c in ("ZENSUS1km", _ARS_COLUMN, *dwelling_columns) if c not in cells.columns]
    if missing:
        raise ValueError(f"[{LOG_TAG}] the cells frame lacks the column(s) {missing}")
    if cells["ZENSUS100m"].duplicated().any():
        raise ValueError(f"[{LOG_TAG}] the cells frame holds a cell twice "
                         f"(e.g. {cells.loc[cells['ZENSUS100m'].duplicated(), 'ZENSUS100m'].iloc[0]!r})")
    work = pd.DataFrame({
        "ZENSUS100m": cells["ZENSUS100m"], folders.GEO_1KM: cells["ZENSUS1km"],
        folders.GEO_KREIS: derive_geo_kreis_from_ars(cells[_ARS_COLUMN]),
        control_spec.HH_TOTAL_CENSUS_COLUMN: cells["ZENSUS100m"].map(n_by_cell).fillna(0.0).astype("float64"),
        # A class sum stays empty only when all its columns are; the rescale counts and reads it as 0.
        **{name: cells[list(columns)].sum(axis=1, min_count=1) for name, columns in DWELLING_COUNT_COLS.items()}})
    work, report = building_type_targets.rescale_building_type_to_households_with_report(
        work, list(DWELLING_COUNT_COLS))
    return work.set_index("ZENSUS100m").loc[n_by_cell.index, list(DWELLING_COUNT_COLS)], report


def assign_own_building_type(households: pd.DataFrame, cells: pd.DataFrame, profile: pd.DataFrame, *,
                             random_seed: int) -> tuple[pd.Series, dict]:
    """Draw the own building of every household; the rule is in the module docstring.

    Args:
        households: one row per household of the full population with ``household_id``, ``ZENSUS100m``,
            ``housing_tenure`` (``owner`` or ``renter``) and ``household_size`` (persons).
        cells: 100 m cells with ``ZENSUS100m``, ``ZENSUS1km``, the ARS and the ten dwelling counts of
            ``cell_building_signals.DWELLING_COUNT_COLS``; it may hold cells without a household, whose
            dwellings count in the parent levels.
        profile: the table of :func:`load_profile`.
        random_seed: seed of the run.

    Returns:
        ``(types, report)``. ``types`` is on the index of ``households`` with the values of
        ``building_type_3class``. ``report`` (JSON-safe) holds ``households``, ``cells_with_households``,
        ``share_tiers`` (cells and households per level the dwelling shares come from),
        ``fallback_cells``, ``fallback_households``, ``households_by_type`` and
        ``unrounded_households_by_type`` (their difference is the rounding to whole households per cell).

    Raises:
        ValueError: a column is absent, a household is double, has no known cell, tenure or size, or lies
            in a cell without a dwelling count at any level.
    """
    size = _check_households(households, cells)
    weights = pd.Series(_one_two_family_weights(households, size, profile), index=households.index)
    n_by_cell = households.groupby("ZENSUS100m").size()
    targets, tier_report = _class_targets(cells, n_by_cell)

    classes = list(DWELLING_COUNT_COLS)
    labels = np.array([LABEL_BY_CLASS[name] for name in classes], dtype=object)
    one_two, apartment, other = (classes.index(name) for name in ("efh_zfh", "mfh", "sonst"))
    # Positions of the households, grouped by cell in the order of n_by_cell and by id within a cell.
    order = np.lexsort((pd.factorize(households["household_id"], sort=True)[0],
                        n_by_cell.index.get_indexer(households["ZENSUS100m"])))
    ends = np.cumsum(n_by_cell.to_numpy())
    drawn = np.full(len(households), apartment)
    weight_values = weights.to_numpy()
    for cell, end, n, target in zip(n_by_cell.index, ends, n_by_cell.to_numpy(), targets.to_numpy()):
        members = order[end - n:end]
        counts = largest_remainder_round(target, int(n))
        _, north_m, east_m = parse_inspire_id(cell)
        rng = np.random.default_rng([int(random_seed), SEED_OFFSET, north_m, east_m])
        weight = weight_values[members]
        chosen = rng.choice(int(n), size=counts[one_two], replace=False, p=weight / weight.sum())
        drawn[members[chosen]] = one_two
        rest = np.delete(members, chosen)
        drawn[rng.choice(rest, size=counts[other], replace=False)] = other
    types = pd.Series(labels[drawn], index=households.index, name=OWN_BUILDING_TYPE_COLUMN)

    log_fallback_rate(logger, LOG_TAG, tier_report["fallback_households"], len(households),
                      what="households whose cell has no dwelling count took the dwelling shares of a parent level")
    by_type = types.value_counts()
    unrounded = targets.sum()
    report = {
        "households": int(len(households)),
        **{key: tier_report[key] for key in (
            "cells_with_households", "share_tiers", "fallback_cells", "fallback_households")},
        "households_by_type": {label: int(by_type.get(label, 0)) for label in LABEL_BY_CLASS.values()},
        "unrounded_households_by_type": {label: float(unrounded[name]) for name, label in LABEL_BY_CLASS.items()},
    }
    logger.info("[%s] own buildings of %d households in %d cells: %s (before rounding per cell: %s)", LOG_TAG,
                report["households"], report["cells_with_households"], report["households_by_type"],
                {label: round(value, 1) for label, value in report["unrounded_households_by_type"].items()})
    return types, report
