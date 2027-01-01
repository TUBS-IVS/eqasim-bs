"""Cell-accurate home placement for the PopulationSim workflows.

The legacy home-location chain (``synthesis.population.spatial.home.zones`` ->
``synthesis.locations.home.locations`` -> ``synthesis.population.spatial.home.locations``)
samples each household a home building anywhere inside its Gemeinde (IRIS),
weighted by building footprint area. That discards the spatial precision the
PopulationSim workflows produce: every household carries its real Zensus 2022
100 m INSPIRE cell (``ZENSUS100m``, EPSG:3035), so it can be placed in a building
INSIDE that 100 m cell instead of anywhere in the commune.

This module is a drop-in replacement for the FINAL home-point stage
``synthesis.population.spatial.home.locations``. It produces the IDENTICAL output
schema (``[household_id, commune_id, home_location_id, geometry]``, one row per
household, geometry = the chosen building point in the buildings' native
EPSG:25832), so every downstream stage (commute distance, primary/secondary
locations, MATSim writers) is unaffected in shape. Only the popsim configs alias
this stage; the legacy/IPF configs keep the Gemeinde-level home stage untouched.

Draw method
-----------
The stage option ``braunschweig.home_matching`` (``KEY_HOME_MATCHING``) selects the
method; the default is ``typed`` (:func:`assign_homes_typed`: ALKIS footprints typed from
the census building-count signal and households matched to dwelling slots on building type
and size, see its docstring). The description below is the ``legacy`` mode
(:func:`assign_homes_to_cell_buildings`) and the shared cell-grouping / fallback-reporting
structure.

In ``legacy`` mode, within each 100 m cell a household draws a building proportional to its
``weight`` (= footprint area, the dwelling-capacity proxy already used by the
legacy area-weighted sampler), seeded deterministically. This is more faithful
than the pure round-robin of ``braunschweig.popsim.handoff`` (a 1000 m^2 block
and a 40 m^2 single-family house should NOT receive equal household counts); it
keeps the legacy area-weighting semantics while adding the cell constraint. The
cell-grouping / fallback-reporting structure mirrors ``popsim.handoff``.

Fallback (CLAUDE.md "Fallback transparency", no silent fallbacks)
-----------------------------------------------------------------
PRIMARY path: the household's 100 m cell contains at least one building -> the
draw is restricted to that cell (cell-accurate). FALLBACK path (``legacy`` mode): the
cell has no building -> the household falls back to a commune-level area-weighted draw
(restricted to its own commune, the legacy behaviour). The cell-accurate vs
commune-fallback split is counted and logged; households whose commune ALSO has
no building (should be ~0) are logged loudly and left unplaced (they would be
dropped, never silently placed elsewhere).

In the default ``typed`` mode an empty cell is handled differently: the household is
first snapped to the nearest building in the neighbouring cells
(:func:`_nearest_neighbour_building`, up to ``NEIGHBOUR_MAX_RING`` rings) and only when
none exists is it placed at a random point inside its own cell; both counts are logged.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box as _shapely_box

from braunschweig import synpp_tokens
from braunschweig.popsim import cells as _cells
from braunschweig.popsim import prepared_cells as _prepared_cells
from braunschweig.popsim import private_households as _private_households
from braunschweig.popsim.cells import parse_inspire_id as _parse_inspire_id
from braunschweig.popsim.prepared_cells import clean_col_name, load_prepared_cells
from braunschweig.synthesis.locations import building_typing as bt
from braunschweig.synthesis.locations import cell_building_signals as cbs
from braunschweig.synthesis.locations import home_matcher as hm
from braunschweig.synthesis.locations import home_residuals

logger = logging.getLogger(__name__)

# Config key selecting the home-matching mode: "typed" (ALKIS type-aware, default)
# or "legacy" (the area-weighted cell draw, byte-identical to the prior behaviour).
KEY_HOME_MATCHING = "braunschweig.home_matching"
KEY_RECOVER_MFH = "braunschweig.home_recover_mfh"
KEY_HOME_RESIDUALS = "braunschweig.home_residuals"
# Reporting bounds of the residual moves (meaning and basis: configs/base_bs.yml); they limit no move.
KEY_LONG_MOVE_M = "braunschweig.home_residuals_long_move_m"
KEY_CELL_ONLY_WARN_SHARE = "braunschweig.home_residuals_cell_only_warn_share"
KEY_ALLOW_1KM_OVERSHOOT = "braunschweig.home_residuals_allow_1km_overshoot"

# Default value for the home-matching mode config key.
_DEFAULT_HOME_MATCHING = "typed"

# Config key for batching deterministic typed-home coordinate transforms.
KEY_HOME_BATCH_COORDINATES = "braunschweig.performance.home_coordinates"
_DEFAULT_HOME_BATCH_COORDINATES = True

# Config key for the prepared 100 m cell parquet (shared with the popsim stage).
KEY_CELLS_100M = "braunschweig.population.popsim.cells_100m_path"
KEY_MOVE_PERSONS = "braunschweig.population.popsim.move_persons_of_household_less_cells"
KEY_RESIDUAL_THRESHOLD = "braunschweig.population.popsim.household_less_cell_max_persons"
# What ``building_type_3class`` describes (issue #927); key and default are owned by
# braunschweig.popsim.stage.config_keys, a test keeps the copies here equal.
KEY_BUILDING_TYPE_CONTROL = "braunschweig.population.popsim.building_type_control"
_DEFAULT_BUILDING_TYPE_CONTROL = "own_dwelling"
# Residents of private households only (issue #938); owned like the key above, the name is shared with the
# error texts of home_residuals.
KEY_PRIVATE_HOUSEHOLDS_ONLY = home_residuals.KEY_PRIVATE_HOUSEHOLDS_ONLY
_DEFAULT_PRIVATE_HOUSEHOLDS_ONLY = False

# MiD ``building_type_3class`` label -> the matcher's 3-class building type.
_BTYPE_MAP = {
    "ein_zweifamilienhaus": "efh_zfh",
    "mehrfamilienhaus": "mfh",
    "sonstiges": "sonst",
}

# CRS of the Zensus INSPIRE grid (LAEA Europe). Building centroids are reprojected
# here to compute their 100 m cell id.
ZENSUS_CRS = "EPSG:3035"

# The buildings' native CRS (UTM zone 32N). The output geometry stays in this CRS
# to match exactly what the legacy home-location stage emits.
BUILDINGS_CRS = "EPSG:25832"

# Zensus INSPIRE 100 m cell edge length in metres.
CELL_SIZE_M = 100

# Deterministic seed offset for the home-cell draw, so this stage's RNG stream is
# independent of every other ``random_seed``-derived stream in the pipeline.
RANDOM_SEED_OFFSET = 91207

# Seed offset of the SEPARATE random stream that thins a cell's slots when only a
# sample of the households is placed (``sampling_rate < 1``). A separate stream keeps
# the main placement stream (``RANDOM_SEED_OFFSET``) untouched, so ``sampling_rate == 1``
# stays byte-identical to the unthinned behaviour.
SLOT_THINNING_SEED_OFFSET = 5040331

# Households whose building_type_3class is NaN/unknown (e.g. MiD haustyp=95
# "sonstige Angabe" donors, observed ~3.8% of placements in the 2026-07 audit)
# default to single-family (efh_zfh) rather than being dropped -- ASSUMPTION:
# efh_zfh is the regional modal building type, not a measured best guess for
# these households specifically. Above this rate the defaulted share is large
# enough to materially skew the housing-type mix, so it is escalated to a
# warning rather than passing through the info-level summary log unnoticed.
BTYPE_DEFAULT_WARN_RATE = 0.10

# Share of households placed through a census-signal fallback of
# :func:`assign_homes_typed` (cell missing from the signal table, no census building
# counts, no census dwelling counts, or slot share redistributed because a census
# class with dwellings had no footprint). Above this rate per fallback the primary
# census-calibrated method is not doing the work and a warning is logged.
# ASSUMPTION: 10 % mirrors BTYPE_DEFAULT_WARN_RATE; it is a monitoring threshold,
# not a validated limit.
FALLBACK_WARN_RATE = 0.10

# Upper area cap (m^2) applied ONLY in the legacy area-weighted draw.
# The shared buildings stage is now uncapped so the typed path can use large
# MFH blocks (it bounds via capacity). Legacy has no capacity mechanism, so a
# large footprint would dominate the area-weighted lottery -> restore the
# pre-branch 400 m^2 guard here only.
LEGACY_AREA_MAX = 400.0


def load_home_signal_cells(parquet_path: str | Path, cell_ids) -> pd.DataFrame:
    """Load only household-cell signals needed by :func:`assign_homes_typed`.

    The prepared national grid contains many unrelated PopulationSim controls.
    This stage-local loader maps the raw parquet schema through ``clean_col_name``
    and preserves source row order, matching ``load_prepared_cells`` for the
    relevant id and signal columns without changing that shared loader.
    """
    try:
        import pyarrow.parquet as pq
    except ImportError as error:  # pragma: no cover - pandas parquet needs an engine too
        raise RuntimeError(
            "[home_typed] Reading prepared home signals requires the parquet engine."
        ) from error

    raw_columns = list(pq.ParquetFile(parquet_path).schema.names)
    if not raw_columns:
        raise ValueError("[home_typed] Prepared cells parquet has no columns.")
    raw_by_clean_name = {}
    for raw_column in raw_columns:
        raw_by_clean_name.setdefault(clean_col_name(raw_column), raw_column)
    id_raw_column = raw_columns[0]
    raw_signal_columns = [
        raw_by_clean_name[column]
        for column in cbs.HOME_READ_COLUMNS
        if column in raw_by_clean_name
    ]
    selected_raw_columns = list(dict.fromkeys([id_raw_column, *raw_signal_columns]))
    cells = pd.read_parquet(parquet_path, columns=selected_raw_columns)
    cells.columns = [clean_col_name(column) for column in cells.columns]
    id_column = clean_col_name(id_raw_column)
    if id_column not in cells.columns:
        raise ValueError(
            f"[home_typed] Cell id column {id_column!r} is absent from the parquet projection."
        )
    cells = cells.rename(columns={id_column: "ZENSUS100m"})
    return cbs.select_home_signal_cells(cells, cell_ids)


def building_cell_id(north_m: float, east_m: float) -> str:
    """Return the 100 m INSPIRE cell id (``CRS3035RES100m...``) of a 3035 point.

    The INSPIRE id encodes the cell's south-west corner, so the SW corner is the
    point's coordinates floored to the enclosing 100 m grid line
    (``floor(coord / 100) * 100``). This is the inverse of
    :func:`braunschweig.popsim.cells.parse_inspire_id`.

    Parameters
    ----------
    north_m, east_m:
        A point's EPSG:3035 northing / easting in metres.

    Returns
    -------
    str
        The 100 m cell id whose square contains the point.
    """
    north_corner = int(math.floor(north_m / CELL_SIZE_M) * CELL_SIZE_M)
    east_corner = int(math.floor(east_m / CELL_SIZE_M) * CELL_SIZE_M)
    return f"CRS3035RES100mN{north_corner}E{east_corner}"


# Maximum search radius (in 100 m cells) for the neighbour-cell home fallback: when
# a household's own Zensus cell has no building, look for the spatially nearest real
# building in concentric rings of neighbouring cells up to this radius before
# resorting to a random point inside the own (building-less) cell. Ring 1 = the 8
# directly adjacent cells (the common "centroid fell just over the boundary" case);
# 3 rings reach ~300-420 m, still firmly local. Keep small so the household stays
# in its Zensus neighbourhood.
NEIGHBOUR_MAX_RING = 3


def _nearest_neighbour_building(cell_id, fps_by_cell_df, geom_by_bid, buildings_crs,
                                max_ring=NEIGHBOUR_MAX_RING):
    """Nearest real building to ``cell_id`` searched in expanding neighbour rings.

    For a household whose own 100 m Zensus cell contains no building, this finds the
    spatially nearest eligible building in the surrounding cells (ring 1 = the 8
    adjacent cells, then ring 2, ...), so the household is snapped to a genuine
    nearby dwelling instead of a coordinate in a building-less cell. This is most
    relevant for the dominant empty-cell cause: a boundary building whose centroid
    fell just into the neighbouring cell.

    Deterministic (NO RNG): candidates are ranked by Euclidean distance (in the
    buildings' metric CRS) with ties broken by ``building_id``, so the result is
    fully reproducible.

    Returns
    -------
    tuple[object, object]
        ``(building_id, point_in_buildings_crs)`` of the nearest neighbour building,
        or ``(None, None)`` if no building exists within ``max_ring`` rings.
    """
    _, n_sw, e_sw = _parse_inspire_id(cell_id)
    centre_3035 = Point(float(e_sw) + CELL_SIZE_M / 2.0, float(n_sw) + CELL_SIZE_M / 2.0)
    centre = gpd.GeoSeries([centre_3035], crs=ZENSUS_CRS).to_crs(buildings_crs).iloc[0]
    for ring in range(1, max_ring + 1):
        candidates = []  # (distance_m, building_id, point)
        for d_north in range(-ring, ring + 1):
            for d_east in range(-ring, ring + 1):
                # Only the shell at exactly this ring (inner rings already searched).
                if max(abs(d_north), abs(d_east)) != ring:
                    continue
                neighbour_id = building_cell_id(
                    north_m=n_sw + d_north * CELL_SIZE_M,
                    east_m=e_sw + d_east * CELL_SIZE_M,
                )
                neighbour_fps = fps_by_cell_df.get(neighbour_id)
                if neighbour_fps is None or len(neighbour_fps) == 0:
                    continue
                for bid in neighbour_fps["building_id"].to_numpy():
                    pt = geom_by_bid.get(bid)
                    if pt is not None:
                        candidates.append((centre.distance(pt), bid, pt))
        if candidates:
            candidates.sort(key=lambda t: (t[0], str(t[1])))
            _, bid, pt = candidates[0]
            return bid, pt
    return None, None


@dataclass(frozen=True)
class HomeCellReport:
    """Outcome of the cell-accurate home placement.

    Attributes
    ----------
    n_households:
        Total households to place.
    n_in_cell:
        Households placed in a building of their OWN 100 m cell (primary).
    n_commune_fallback:
        Households whose cell had no building, placed via the commune-level
        area-weighted fallback.
    n_unplaced:
        Households whose commune also had no building (left unplaced; should be
        ~0). Logged loudly, never silently relocated.
    in_cell_rate:
        ``n_in_cell / n_households`` (0..1).
    """

    n_households: int
    n_in_cell: int
    n_commune_fallback: int
    n_unplaced: int
    in_cell_rate: float


def _weighted_choice(rng: np.random.RandomState, row_indices: np.ndarray,
                     weights: np.ndarray) -> int:
    """Draw one row index proportional to ``weights`` (defensive on zero/NaN)."""
    weights = np.asarray(weights, dtype=float)
    weights = np.where(np.isfinite(weights) & (weights > 0.0), weights, 0.0)
    total = weights.sum()
    if total <= 0.0:
        # Degenerate weights (all zero): fall back to a uniform draw so a real
        # building is still chosen rather than crashing.
        return int(rng.choice(row_indices))
    probabilities = weights / total
    return int(rng.choice(row_indices, p=probabilities))


def _legacy_capped_buildings(buildings: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Re-apply the pre-branch <400 m^2 cap for the capacity-free legacy draw.

    The shared buildings stage is now uncapped (typed path uses large blocks);
    legacy has no capacity mechanism so a large footprint would dominate its
    area-weighted draw -> restore the cap here only.

    If ``area_m2`` is absent (should not happen after the shared-stage refactor
    but guarded defensively), the frame is returned unchanged.
    """
    if "area_m2" not in buildings.columns:
        return buildings
    capped = buildings[buildings["area_m2"] < LEGACY_AREA_MAX].copy().reset_index(drop=True)
    capped["building_id"] = np.arange(len(capped))
    return capped


def assign_homes_to_cell_buildings(
    households: pd.DataFrame,
    buildings: gpd.GeoDataFrame,
    *,
    random_seed: int,
    cell_col: str = "ZENSUS100m",
    commune_col: str = "commune_id",
    household_id_col: str = "household_id",
    weight_col: str = "weight",
) -> tuple[gpd.GeoDataFrame, HomeCellReport]:
    """Place each household in an area-weighted building of its own 100 m cell.

    For every household: if its ``ZENSUS100m`` cell contains buildings, draw one
    proportional to ``weight`` (PRIMARY, cell-accurate); otherwise draw an
    area-weighted building of its commune (FALLBACK); if the commune is empty too,
    leave it unplaced (logged loudly). The draw is seeded
    (``random_seed + RANDOM_SEED_OFFSET``) and deterministic.

    Parameters
    ----------
    households:
        One row per household with ``household_id_col``, ``commune_col`` and the
        ``cell_col`` (100 m INSPIRE id).
    buildings:
        Building GeoDataFrame from ``braunschweig.data.buildings`` (``building_id``,
        ``weight``, ``commune_id``, geometry in EPSG:25832). A per-building 100 m
        cell id is computed here from the reprojected centroid.
    random_seed:
        Base seed; the effective seed is ``random_seed + RANDOM_SEED_OFFSET``.

    Returns
    -------
    tuple[geopandas.GeoDataFrame, HomeCellReport]
        The ``[household_id, commune_id, home_location_id, geometry]`` frame (CRS
        EPSG:25832, one row per placed household) and the placement report.

    Raises
    ------
    ValueError
        If required columns are absent (fail-fast).
    """
    missing_h = [c for c in (household_id_col, commune_col, cell_col)
                 if c not in households.columns]
    if missing_h:
        raise ValueError(
            f"households frame is missing required column(s) {missing_h}; "
            f"available: {list(households.columns)}."
        )
    for col in ("building_id", weight_col, commune_col):
        if col not in buildings.columns:
            raise ValueError(
                f"buildings frame is missing required column {col!r}; available: "
                f"{list(buildings.columns)}."
            )
    if buildings.crs is None:
        raise ValueError("buildings frame has no CRS; cannot reproject to 3035.")

    rng = np.random.RandomState(int(random_seed) + RANDOM_SEED_OFFSET)

    # 1) Compute each building's 100 m cell id from its EPSG:3035 centroid.
    buildings = buildings.reset_index(drop=True)
    centroids_3035 = buildings.geometry.to_crs(ZENSUS_CRS)
    cell_ids = [
        building_cell_id(north_m=geom.y, east_m=geom.x) for geom in centroids_3035
    ]
    buildings = buildings.copy()
    buildings["_cell_id"] = cell_ids

    # 2) Index rows by cell and by commune for O(1) candidate lookup.
    cell_to_rows: dict[str, np.ndarray] = {
        str(cell): np.asarray(group.index.tolist(), dtype=int)
        for cell, group in buildings.groupby("_cell_id", sort=False)
    }
    commune_to_rows: dict[str, np.ndarray] = {
        str(commune): np.asarray(group.index.tolist(), dtype=int)
        for commune, group in buildings.groupby(commune_col, sort=False)
    }
    weights = buildings[weight_col].to_numpy(dtype=float)

    n_in_cell = 0
    n_commune_fallback = 0
    n_unplaced = 0

    chosen_household_ids: list = []
    chosen_commune_ids: list = []
    chosen_building_ids: list = []
    chosen_geometries: list = []

    building_id_values = buildings["building_id"].to_numpy()
    geometry_values = buildings.geometry.to_numpy()

    for row in households.itertuples(index=False):
        household_id = getattr(row, household_id_col)
        commune_id = str(getattr(row, commune_col))
        cell_id = str(getattr(row, cell_col))

        candidate_rows = cell_to_rows.get(cell_id)
        if candidate_rows is not None and len(candidate_rows) > 0:
            n_in_cell += 1
        else:
            candidate_rows = commune_to_rows.get(commune_id)
            if candidate_rows is not None and len(candidate_rows) > 0:
                n_commune_fallback += 1
            else:
                # No building in the cell AND none in the commune: leave unplaced
                # rather than silently relocating to another commune.
                n_unplaced += 1
                continue

        picked = _weighted_choice(rng, candidate_rows, weights[candidate_rows])
        chosen_household_ids.append(household_id)
        chosen_commune_ids.append(getattr(row, commune_col))
        chosen_building_ids.append(building_id_values[picked])
        chosen_geometries.append(geometry_values[picked])

    n_households = len(households)
    in_cell_rate = (n_in_cell / n_households) if n_households else 0.0

    report = HomeCellReport(
        n_households=n_households,
        n_in_cell=n_in_cell,
        n_commune_fallback=n_commune_fallback,
        n_unplaced=n_unplaced,
        in_cell_rate=in_cell_rate,
    )

    log = logger.warning if (n_commune_fallback or n_unplaced) else logger.info
    log(
        "[home_cell] %d households: %d placed in their 100m cell (%.1f%%), "
        "%d commune-fallback (no building in cell), %d unplaced (no building in "
        "commune)",
        n_households, n_in_cell, in_cell_rate * 100.0,
        n_commune_fallback, n_unplaced,
    )
    if n_unplaced:
        logger.error(
            "[home_cell] %d households left UNPLACED: their commune has no "
            "residential building footprint at all -- check the ALKIS coverage / "
            "commune_id join.", n_unplaced,
        )

    result = gpd.GeoDataFrame(
        {
            "household_id": chosen_household_ids,
            "commune_id": chosen_commune_ids,
            "home_location_id": chosen_building_ids,
            "geometry": chosen_geometries,
        },
        crs=buildings.crs,
    )
    # Match the buildings' native CRS in the output (the legacy stage emits 25832).
    if result.crs is not None and result.crs.to_epsg() != 25832:
        result = result.to_crs(BUILDINGS_CRS)
    return result, report


@dataclass(frozen=True)
class TypedHomeReport:
    """Outcome of the ALKIS-typed, census-calibrated home placement.

    Attributes
    ----------
    n_households:
        Total households to place.
    in_cell_rate:
        Fraction of households whose 100 m cell contained at least one building
        (so they were matched against in-cell typed slots rather than the
        in-cell random-point fallback).
    type_match_rate:
        Fraction of households assigned a building whose 3-class type equals the
        household's preferred type (``btype``); the primary objective of the
        lexicographic matcher.
    n_zero_building_cells:
        Households whose own 100 m cell had no building footprint at all. They are
        placed at the nearest neighbour-cell building when one exists within
        NEIGHBOUR_MAX_RING (``n_neighbour_cell_placed``), otherwise at a random
        point inside their own cell (never relocated to another commune).
    n_neighbour_cell_placed:
        Of ``n_zero_building_cells``, how many households were snapped to the
        spatially nearest building in a NEIGHBOURING cell (ring search) instead of
        a random in-cell point. Logged so the neighbour-fallback rate is visible.
    n_overcapacity:
        Households the matcher had to over-occupy an existing building for (more
        households than typed dwelling slots in the cell).
    n_btype_defaulted:
        Households whose building type (``type_col``) was NaN or an unmapped value
        (not one of ``_BTYPE_MAP``'s keys) and therefore defaulted to the
        single-family (``efh_zfh``) preference -- see :data:`BTYPE_DEFAULT_WARN_RATE`.
    btype_default_rate:
        ``n_btype_defaulted / n_households`` (0.0 when ``n_households`` is 0).
    dwelling_weight, reapportioned_weight:
        Census dwelling equivalents in cells with buildings, and the part
        whose class has no footprint. Count each cell once before rounding.
    n_recovered_mfh, recovered_mfh_weight:
        Additional apartment blocks and the dwelling weight they support.
    n_mfh_other_municipality:
        Blocks the census supports but homes leave as they were, because a household
        of the cell belongs to another municipality than its buildings (ADR-0275).
        ``dwelling_slots`` knows no household and does recover these blocks.
    n_geb_types_missing_hh, n_geb_types_incomplete_hh:
        In-cell households in cells with buildings whose type columns are all zero, or
        sum to at least 0.5 below the published building total. Reporting only.
    """

    n_households: int
    in_cell_rate: float
    type_match_rate: float
    n_zero_building_cells: int
    n_neighbour_cell_placed: int
    n_overcapacity: int
    n_btype_defaulted: int
    btype_default_rate: float
    n_signal_missing_hh: int = 0
    signal_missing_rate: float = 0.0
    n_geb_counts_zero_hh: int = 0
    geb_counts_zero_rate: float = 0.0
    n_whg_counts_zero_hh: int = 0
    whg_counts_zero_rate: float = 0.0
    n_slot_reapportioned_hh: int = 0
    slot_reapportioned_rate: float = 0.0
    dwelling_weight: float = 0.0
    reapportioned_weight: float = 0.0
    n_recovered_mfh: int = 0
    recovered_mfh_weight: float = 0.0
    n_mfh_other_municipality: int = 0
    n_geb_types_missing_hh: int = 0
    n_geb_types_incomplete_hh: int = 0
    # Fallback households (in-cell only; ``*_rate`` = count / n_households):
    #   n_signal_missing_hh      cell absent from the signal table (no census signal at all).
    #   n_geb_counts_zero_hh     signal present but all census building counts zero, so the
    #                            footprints are typed by LoD2 height only (or all efh_zfh).
    #   n_whg_counts_zero_hh     signal present but all census dwelling counts zero, so the
    #                            slot shares come from the typed footprint counts.
    #   n_slot_reapportioned_hh  a census class with dwellings had no typed footprint, so its
    #                            slots were redistributed over the classes that have one.
    # Reporting only (same in-cell households as n_geb_counts_zero_hh; no home changes):
    #   n_geb_types_missing_hh     the cell publishes buildings (total > 0) but its type
    #                              columns sum to zero.
    #   n_geb_types_incomplete_hh  the type columns sum to > 0 but at least 0.5 below the
    #                              published total. Both stay 0 when the cell file has no
    #                              building-total column.


def _batch_home_points_for_cells(
    pairs: list[tuple[object, str]],
    geom_by_bid: dict[object, object],
    buildings_crs: object,
) -> dict[tuple[object, str], object]:
    """Transform each selected ``(building_id, cell_id)`` pair once.

    This is the deterministic counterpart to ``_home_point_for_cell`` in
    :func:`assign_homes_typed`: the source centroid is transformed to EPSG:3035,
    clamped to its selected cell, then transformed back in the same CRS sequence.
    Random fallbacks remain in the original household loop because their draw order
    is part of the seeded model contract.
    """
    unique_pairs = list(dict.fromkeys(pairs))
    source_points = [geom_by_bid[bid] for bid, _ in unique_pairs]
    points_3035 = gpd.GeoSeries(source_points, crs=buildings_crs).to_crs(ZENSUS_CRS)
    clamped_points = []
    for point_3035, (_, cell_id) in zip(points_3035, unique_pairs):
        _, n_sw, e_sw = _parse_inspire_id(cell_id)
        east_m = max(float(e_sw), min(float(e_sw + CELL_SIZE_M), point_3035.x))
        north_m = max(float(n_sw), min(float(n_sw + CELL_SIZE_M), point_3035.y))
        clamped_points.append(Point(east_m, north_m))
    points_in_buildings_crs = gpd.GeoSeries(
        clamped_points, crs=ZENSUS_CRS
    ).to_crs(buildings_crs)
    return dict(zip(unique_pairs, points_in_buildings_crs))


def household_type_column(frame: pd.DataFrame, building_type_control: Optional[str] = None) -> str:
    """The column with the building type the placement aims at.

    The own building drawn after PopulationSim when ``frame`` carries it (``building_type_3class`` then describes
    the settlement surroundings, issue #927), else ``building_type_3class``.

    ``building_type_control`` is the run's config key :data:`KEY_BUILDING_TYPE_CONTROL`; None when the caller
    does not know the run. Raises ``ValueError`` for "surroundings" without the own-building column, where
    ``building_type_3class`` would silently place or measure homes by the settlement block.
    """
    if cbs.OWN_BUILDING_TYPE_COLUMN in frame.columns:
        return cbs.OWN_BUILDING_TYPE_COLUMN
    if building_type_control == "surroundings":
        raise ValueError(
            f"[home_cell] {KEY_BUILDING_TYPE_CONTROL} is 'surroundings' but the households have no column "
            f"'{cbs.OWN_BUILDING_TYPE_COLUMN}': 'building_type_3class' is the settlement block in such a run, "
            "not the own building. Re-run the PopulationSim stage that draws it.")
    return "building_type_3class"


def full_households_per_cell_type(
    full_households: pd.DataFrame,
    *,
    type_col: str = "building_type_3class",
    cell_col: str = "ZENSUS100m",
    household_id_col: str = "household_id",
    weight_col: str = "weight",
) -> dict:
    """Per 100 m cell, the FULL population's household count by preferred building type.

    ``full_households`` is the population BEFORE ``synthesis.population.sampled`` thins
    it (the ``data.census.filtered`` producer): one or more rows per household with its
    cell, ``type_col`` (:func:`household_type_column`) and, when present, the household ``weight`` the
    sampling stage multiplies by (absent -> 1 each). The type mapping and its default
    are the ones ``assign_homes_typed`` applies to the sampled households.

    Returns ``{cell_id: {btype: expected household count}}`` (floats: weighted sums).
    """
    hh = full_households.drop_duplicates(household_id_col)
    btype = hh[type_col].map(_BTYPE_MAP).fillna("efh_zfh")
    weight = hh[weight_col].astype(float) if weight_col in hh.columns else 1.0
    counts = (
        pd.DataFrame({"cell": hh[cell_col].astype(str), "btype": btype, "w": weight})
        .groupby(["cell", "btype"], sort=False)["w"].sum()
    )
    out: dict = {}
    for (cell, kind), value in counts.items():
        out.setdefault(cell, {})[kind] = float(value)
    return out


def _thin_slots_by_type(
    slots: pd.DataFrame,
    households_per_type: dict,
    full_households_per_type: Optional[dict],
    thin_rng: np.random.RandomState,
) -> pd.DataFrame:
    """Keep exactly the slots the sampled households will occupy (original order kept).

    The slots describe the whole census population of the cell, the households only a
    sample of it. The type routing is taken from the FULL population: the matcher's own
    type flow (:func:`home_matcher.solve_type_flow`: own type first, then the cheapest
    other type) is solved for ``full_households_per_type`` against the full slot counts.
    Each sampled household of type ``t`` then draws its destination type without
    replacement from the destinations that flow gives type ``t`` -- the routing of a
    uniformly chosen full-population household of its type. So a type that is short of
    slots at 100 % (2 MFH dwellings for 10 MFH-type households) is as contested in the
    sample as in the full run. Each slot type keeps a uniform random subset of exactly
    the slots drawn into it: every sampled household keeps a slot, and every kept slot
    is used, so the matcher's size-ordered, front-of-queue pairing cannot favour the
    largest building.

    ``full_households_per_type`` None (the cell is missing from the full-population
    table, or a caller passes none) falls back to the sampled counts as the demand:
    no type contention is modelled then; the caller counts and logs these cells.

    ASSUMPTION: the sampled households are a uniform (Bernoulli) thinning of the cell's
    full household set, as ``synthesis.population.sampled`` draws them, so the drawn
    routing and a uniform within-type subset of slots are the matching thinning of the
    100 % placement. Dwelling size pairing is assortative only within the kept subset.
    Full households the 100 % flow cannot seat (more households than slots) have no
    destination; a sampled household drawing none is routed by the matcher's flow over
    the remaining capacity instead.
    """
    classes = bt.SLOT_CLASSES
    positions_by_type = {
        kind: np.flatnonzero((slots["btype"] == kind).to_numpy()) for kind in classes
    }
    capacity = {kind: len(positions_by_type[kind]) for kind in classes}
    sampled = {kind: int(households_per_type.get(kind, 0)) for kind in classes}
    if full_households_per_type is None:
        full = dict(sampled)
    else:
        # The realised sample can exceed the rounded expectation of the full count.
        full = {
            kind: max(int(round(float(full_households_per_type.get(kind, 0.0)))), sampled[kind])
            for kind in classes
        }
    full_flow = hm.solve_type_flow(full, capacity)
    kept = {kind: 0 for kind in classes}
    unrouted = {kind: 0 for kind in classes}
    for source in classes:
        if sampled[source] == 0:
            continue
        destinations = [
            destination for destination in classes
            for _ in range(full_flow.get((source, destination), 0))
        ]
        n_draw = min(sampled[source], len(destinations))
        if n_draw == len(destinations):
            drawn = destinations
        else:
            drawn = [destinations[i] for i in
                     thin_rng.choice(len(destinations), size=n_draw, replace=False)]
        for destination in drawn:
            kept[destination] += 1
        unrouted[source] = sampled[source] - n_draw
    if any(unrouted.values()):
        rest_flow = hm.solve_type_flow(
            unrouted, {kind: capacity[kind] - kept[kind] for kind in classes})
        for (_, destination), amount in rest_flow.items():
            kept[destination] += amount
    keep_positions = []
    for kind in classes:
        positions = positions_by_type[kind]
        if kept[kind] < len(positions):
            positions = thin_rng.choice(positions, size=kept[kind], replace=False)
        keep_positions.extend(int(p) for p in positions)
    # Slots of an unknown type (never produced by the builders) are kept untouched.
    known = slots["btype"].isin(bt.SLOT_CLASSES).to_numpy()
    keep_positions.extend(int(p) for p in np.flatnonzero(~known))
    return slots.iloc[sorted(keep_positions)].reset_index(drop=True)


def assign_homes_typed(
    households: pd.DataFrame,
    buildings: gpd.GeoDataFrame,
    cells: pd.DataFrame,
    *,
    random_seed: int,
    cell_col: str = "ZENSUS100m",
    commune_col: str = "commune_id",
    household_id_col: str = "household_id",
    type_col: str = "building_type_3class",
    batch_coordinates: bool = True,
    sampling_rate: float = 1.0,
    full_households_by_cell_type: Optional[dict] = None,
    mfh_candidates: Optional[set] = None,
    planning_points: Optional[dict] = None,
) -> tuple[gpd.GeoDataFrame, TypedHomeReport]:
    """Place each household in a type- and size-matched building of its 100 m cell.

    Per 100 m cell: type the cell's ALKIS footprints from the census 3-class
    building-count signal (:func:`building_typing.assign_building_types`), build
    capacitated dwelling slots from the dwelling-count + occupancy + dwelling-size
    signals (:func:`building_typing.build_slots`), then lexicographically match the
    cell's households to slots on type (primary) and size (secondary)
    (:func:`home_matcher.match_cell`). The chosen ``building_id`` maps to that
    building's centroid (EPSG:25832). Households in a cell with NO building are
    snapped to the nearest building of a neighbouring cell
    (:func:`_nearest_neighbour_building`, up to ``NEIGHBOUR_MAX_RING`` rings); only
    when no building exists within that radius are they placed at a random point
    inside their own cell (:func:`home_matcher.random_point_in_cell`).

    Parameters
    ----------
    households:
        One row per household with ``household_id_col``, ``commune_col``,
        ``cell_col`` (100 m INSPIRE id), ``type_col`` (MiD label) and
        ``household_size``.
    type_col:
        Column with the building type the household is placed by (:func:`household_type_column`).
    buildings:
        Building GeoDataFrame from ``braunschweig.data.buildings`` (``building_id``,
        ``area_m2``, geometry in EPSG:25832). The per-building 100 m cell id is
        computed here from the reprojected centroid.
    cells:
        Prepared 100 m cell frame (from ``load_prepared_cells``) carrying the
        Gebaeudetyp / Wohnung / occupancy / dwelling-size columns the signal
        extractor reads.
    random_seed:
        Base seed; the effective seed is ``random_seed + RANDOM_SEED_OFFSET``.
    mfh_candidates:
        Residential building IDs eligible for the additional LoD2 check.
        None keeps the original census typing.
    planning_points:
        When supplied for residual moves, collect original points by household
        ID in recovered cells so finer addresses cannot change donor selection.
    batch_coordinates:
        When true, use the typed-home performance path: project relevant cell
        signals, match slots through indexed arrays, and batch deterministic
        centroid clamp/reprojection operations for repeated selected
        ``(building_id, cell_id)`` pairs. False preserves the legacy scalar
        path for equivalence checks and rollback.
    sampling_rate:
        Fraction of the population that ``households`` represents (``0 < r <= 1``).
        The slots are built from the FULL census occupied count, so for ``r < 1`` the
        few sampled households would otherwise fill the first (largest-building) slots
        of each cell. After the full slot set is built, each building type keeps a
        uniform random subset of exactly the slots the sampled households occupy under
        the FULL population's type flow (:func:`_thin_slots_by_type`, original order
        preserved), drawn from a separate stream seeded with
        ``random_seed + SLOT_THINNING_SEED_OFFSET``. ``r == 1`` draws nothing.
    full_households_by_cell_type:
        Only used for ``r < 1``: ``{cell_id: {btype: count}}`` of the population BEFORE
        sampling (:func:`full_households_per_cell_type`). It sizes the slot set like the
        100 % run does (``max(occupied, full household count)``) and gives the thinning
        the type contention of the full cell. ``None``, or a cell missing from it, falls
        back to the sampled households as the demand (counted, logged as a WARNING).

    Returns
    -------
    tuple[geopandas.GeoDataFrame, TypedHomeReport]
        The ``[household_id, commune_id, home_location_id, geometry]`` frame (CRS
        EPSG:25832, one row per household) and the placement report.
    """
    if not (0.0 < float(sampling_rate) <= 1.0):
        raise ValueError(
            f"[home_typed] sampling_rate must satisfy 0 < sampling_rate <= 1, got {sampling_rate!r}."
        )
    rng = np.random.RandomState(int(random_seed) + RANDOM_SEED_OFFSET)
    thin_rng = np.random.RandomState(int(random_seed) + SLOT_THINNING_SEED_OFFSET)
    buildings = buildings.reset_index(drop=True).copy()
    # Guard: if the buildings frame has no height_m column, default to NaN so
    # the area-only fallback path in assign_building_types / build_slots holds
    # and existing tests without LoD2 height data stay green.
    if "height_m" not in buildings.columns:
        buildings["height_m"] = float("nan")
    cent3035 = buildings.geometry.to_crs(ZENSUS_CRS)
    buildings["_cell_id"] = [building_cell_id(north_m=g.y, east_m=g.x) for g in cent3035]

    # A NaN cell id would be dropped silently by ``groupby`` below (the household would
    # vanish from the output), so fail loudly instead.
    _nan_cell = households[cell_col].isna()
    if _nan_cell.any():
        raise ValueError(
            f"[home_typed] {int(_nan_cell.sum())} household(s) have a missing '{cell_col}' "
            f"(NaN); they would be dropped from the output. Example household ids: "
            f"{households.loc[_nan_cell, household_id_col].head(5).tolist()}."
        )

    # Sanity-check: household ZENSUS100m ids must use the INSPIRE 100 m format.
    # A mismatch here almost certainly means a wrong CRS or misjoined column,
    # which would silently yield zero matches — better to fail loudly.
    _INSPIRE_PREFIX = "CRS3035RES100m"
    if len(households) > 0:
        _sample = households[cell_col].dropna().iloc[:5]
        _bad = _sample[~_sample.astype(str).str.startswith(_INSPIRE_PREFIX)]
        if not _bad.empty:
            raise ValueError(
                f"[home_typed] household '{cell_col}' values do not start with "
                f"'{_INSPIRE_PREFIX}' (expected INSPIRE 100m format). "
                f"Offending value: {_bad.iloc[0]!r}. "
                "Check that the ZENSUS100m column was joined correctly."
            )

    # building_id -> its centroid Point in the buildings' native CRS (EPSG:25832).
    bcent = buildings.geometry.centroid
    geom_by_bid = dict(zip(buildings["building_id"], bcent))

    # Build cell -> building-rows mapping.
    # INTERSECTION mode (preferred): when the buildings frame carries a ``footprint``
    # polygon column (EPSG:25832), reproject each footprint to EPSG:3035, enumerate
    # the 100 m INSPIRE cells it intersects via bbox + actual geometry check, and add
    # the building row to EACH of those cells.  This ensures that a footprint
    # straddling a cell boundary is a candidate in BOTH cells rather than only the
    # one containing its centroid, eliminating false zero-building orphans.
    #
    # CENTROID mode (backward-compatible fallback): if no ``footprint`` column is
    # present (e.g. legacy callers, unit tests without footprint data), fall back to
    # the centroid-based groupby — byte-identical to the previous behaviour.
    _has_footprint = "footprint" in buildings.columns

    if _has_footprint:
        # Orphan-only intersection mode.
        #
        # PRIMARY rule: a building's home cell is the cell containing its CENTROID
        # (``_cell_id`` computed above from the EPSG:3035 centroid).  Normal cells
        # use ONLY their centroid-resident buildings — each building has exactly ONE
        # type, in exactly ONE cell, and normal cells are byte-identical to the
        # centroid path.
        #
        # ORPHAN rule: a cell is an orphan when it has households but ZERO
        # centroid-resident buildings.  Only for these cells we fall back to a
        # vectorized footprint→cell sjoin to find INTERSECTING buildings whose
        # polygon reaches into the orphan cell (common for boundary footprints).
        # The household home point is clamped into the orphan cell's own square.
        #
        # A cell with neither centroid-resident NOR intersecting buildings stays a
        # true zero-building cell → existing random_point_in_cell fallback.

        # Step 1: centroid-based cell → building mapping (primary, unchanged).
        fps_by_cell_df: dict[str, object] = {
            c: g for c, g in buildings.groupby("_cell_id", sort=False)
        }

        # Step 2: determine which cells in the households frame are orphans
        # (have households but NO centroid-resident building).
        hh_cells = set(households[cell_col].dropna().astype(str).unique())
        orphan_cells = hh_cells - set(fps_by_cell_df.keys())

        if orphan_cells:
            # Step 3: reproject ALL footprints to EPSG:3035 in one call.
            fp3035 = gpd.GeoSeries(
                list(buildings["footprint"].values), crs=buildings.crs
            ).to_crs(ZENSUS_CRS)

            # Step 4: build cell-square polygons ONLY for orphan cells.
            cell_sq_geoms = []
            cell_sq_ids = []
            for cid in orphan_cells:
                try:
                    _, n_sw, e_sw = _parse_inspire_id(str(cid))
                except Exception:
                    continue
                cell_sq_geoms.append(
                    _shapely_box(e_sw, n_sw, e_sw + CELL_SIZE_M, n_sw + CELL_SIZE_M)
                )
                cell_sq_ids.append(str(cid))

            if cell_sq_geoms:
                cell_squares = gpd.GeoDataFrame(
                    {"ZENSUS100m": cell_sq_ids},
                    geometry=cell_sq_geoms,
                    crs=ZENSUS_CRS,
                )

                # Step 5: spatial join footprints → orphan cell squares.
                # Handle degenerate (None/empty) footprints: replace with centroid.
                cent3035_arr = cent3035.values  # already computed above in EPSG:3035
                fp3035_clean = [
                    (fp if (fp is not None and not fp.is_empty) else cent3035_arr[i])
                    for i, fp in enumerate(fp3035)
                ]
                fp_gdf = gpd.GeoDataFrame(
                    {"bld_row_idx": buildings.index.tolist()},
                    geometry=fp3035_clean,
                    crs=ZENSUS_CRS,
                )
                joined = gpd.sjoin(fp_gdf, cell_squares, predicate="intersects", how="inner")

                # Step 6: add intersecting buildings to orphan cells ONLY.
                for cell_id_j, row_idx_j in zip(joined["ZENSUS100m"], joined["bld_row_idx"]):
                    cid_str = str(cell_id_j)
                    if cid_str in orphan_cells:
                        # Accumulate row indices; convert to DataFrame after loop.
                        existing = fps_by_cell_df.get(cid_str)
                        if existing is None:
                            fps_by_cell_df[cid_str] = buildings.iloc[[int(row_idx_j)]]
                        else:
                            fps_by_cell_df[cid_str] = pd.concat(
                                [existing, buildings.iloc[[int(row_idx_j)]]]
                            ).drop_duplicates(subset="building_id")
    else:
        # Centroid fallback: byte-identical to the original behaviour.
        fps_by_cell_df = {c: g for c, g in buildings.groupby("_cell_id", sort=False)}

    # For intersection mode: home point for an HH placed in cell `c` on building `b`
    # = b's centroid clamped into c's 100 m square (EPSG:3035), then reprojected to
    # EPSG:25832.  This guarantees the home lies inside the household's own cell even
    # when b's centroid sits in a neighbouring cell (the common case for boundary
    # footprints).  For buildings already inside c, clamping is a no-op.
    def _home_point_for_cell(bid: int, cell_id: str) -> object:
        """Return the home point (EPSG:25832) for building ``bid`` placed in ``cell_id``."""
        pt_25832 = geom_by_bid.get(bid)
        if pt_25832 is None:
            return hm.random_point_in_cell(cell_id, rng)
        if not _has_footprint:
            return pt_25832
        # Clamp the centroid into the cell's 100 m square (EPSG:3035).
        _, n_sw, e_sw = _parse_inspire_id(cell_id)
        # Reproject centroid to 3035, clamp, reproject back.
        pt_3035_gs = gpd.GeoSeries([pt_25832], crs=buildings.crs).to_crs(ZENSUS_CRS)
        cx, cy = pt_3035_gs.iloc[0].x, pt_3035_gs.iloc[0].y
        cx_c = max(float(e_sw), min(float(e_sw + CELL_SIZE_M), cx))
        cy_c = max(float(n_sw), min(float(n_sw + CELL_SIZE_M), cy))
        clamped = gpd.GeoSeries(
            [Point(cx_c, cy_c)],
            crs=ZENSUS_CRS,
        ).to_crs(buildings.crs)
        return clamped.iloc[0]

    signal_cells = (
        cbs.select_home_signal_cells(cells, households[cell_col])
        if batch_coordinates else cells
    )
    sig = cbs.cell_signals(signal_cells).set_index("ZENSUS100m")
    slots_builder = bt.build_slots_arrays if batch_coordinates else bt.build_slots
    matcher = hm.match_cell_arrays if batch_coordinates else hm.match_cell

    hh = households.copy()
    _btype_mapped = hh[type_col].map(_BTYPE_MAP)
    # Instrumentation only (CLAUDE.md "no silent fallbacks"): count households whose
    # building type (``type_col``) did NOT resolve to a known 3-class label and therefore
    # fall back to the efh_zfh default below. The default itself is unchanged.
    n_btype_defaulted = int(_btype_mapped.isna().sum())
    hh["btype"] = _btype_mapped.fillna("efh_zfh")
    rec_id, rec_comm, rec_bid, rec_geom = [], [], [], []
    coordinate_positions_by_pair: dict[tuple[object, str], list[int]] = {}

    def _flush_batched_home_points() -> None:
        """Resolve the current deterministic coordinate batch in scalar order on error."""
        if not coordinate_positions_by_pair:
            return
        pairs = list(coordinate_positions_by_pair)
        try:
            points_by_pair = _batch_home_points_for_cells(
                pairs, geom_by_bid, buildings.crs,
            )
        except Exception as batch_error:
            # A vectorized CRS operation can fail after considering more than one
            # pair. Replay scalar transformations in first-occurrence order so the
            # observable exception remains the one raised by the original path.
            try:
                points_by_pair = {
                    pair: _home_point_for_cell(pair[0], pair[1]) for pair in pairs
                }
            except Exception:
                raise
            # A successful replay means the failure is specific to the optimized
            # path. Surface it rather than silently treating the scalar replay as
            # a normal fallback.
            raise batch_error
        for pair, positions in coordinate_positions_by_pair.items():
            for position in positions:
                rec_geom[position] = points_by_pair[pair]
        coordinate_positions_by_pair.clear()

    n_match = n_zero = n_over = n_in_cell = n_neighbour = 0
    n_zero_building_random = n_empty_slots_random = n_neighbour_rng_discarded = 0
    n_signal_missing = n_geb_zero = n_whg_zero = n_reapportioned = 0
    n_types_missing = n_types_incomplete = 0
    dwelling_weight = reapportioned_weight = recovered_mfh_weight = 0.0
    n_recovered_mfh = n_mfh_other_municipality = 0
    n_cells_thinned = n_thin_before = n_thin_after = n_thin_without_full = 0
    for cell_id, grp in hh.groupby(cell_col, sort=False):
        fps = fps_by_cell_df.get(str(cell_id))
        if fps is None or len(fps) == 0:
            _flush_batched_home_points()
            # The household's own 100 m cell has no building. Prefer the spatially
            # nearest real building in a NEIGHBOURING cell (ring search, ENH) -- this
            # captures the dominant empty-cell cause (a boundary building whose
            # centroid fell just into the next cell) and keeps the household in its
            # Zensus neighbourhood. Only if no building exists within NEIGHBOUR_MAX_RING
            # do we keep the random in-cell point (own cell still authoritative).
            #
            # We ALWAYS draw the in-cell random point so the seeded RNG stream stays
            # aligned with the prior behaviour for every NON-empty cell (their output
            # is byte-identical); the drawn point is simply overridden when a
            # neighbour building is found.
            nb_bid, nb_pt = _nearest_neighbour_building(
                str(cell_id), fps_by_cell_df, geom_by_bid, buildings.crs,
            )
            for r in grp.itertuples(index=False):
                rec_id.append(getattr(r, household_id_col))
                rec_comm.append(getattr(r, commune_col))
                in_cell_point = hm.random_point_in_cell(str(cell_id), rng)
                if nb_bid is not None:
                    rec_bid.append(nb_bid)
                    rec_geom.append(nb_pt)
                    n_neighbour += 1
                    n_neighbour_rng_discarded += 1
                else:
                    rec_bid.append(pd.NA)
                    rec_geom.append(in_cell_point)
                    n_zero_building_random += 1
            n_zero += len(grp)
            continue
        n_in_cell += len(grp)
        s = sig.loc[str(cell_id)] if str(cell_id) in sig.index else None
        geb = {c: float(s.get(f"geb_{c}", 0)) if s is not None else 0.0
               for c in cbs.THREE_CLASSES}
        whg = {c: float(s.get(f"whg_{c}", 0)) if s is not None else 0.0
               for c in cbs.THREE_CLASSES}
        occ = float(s["occupied"]) if s is not None else float(len(grp))
        size_hist = s["size_hist"] if s is not None else []
        # Fallback instrumentation (CLAUDE.md "no silent fallbacks"): count households
        # whose cell is NOT served by the full census signal.
        if s is None:
            n_signal_missing += len(grp)
        else:
            if sum(geb.values()) <= 0:
                n_geb_zero += len(grp)
            if sum(whg.values()) <= 0:
                n_whg_zero += len(grp)
            geb_total = float(s.get("geb_total", float("nan")))
            if not math.isnan(geb_total):
                type_sum = sum(geb.values())
                if geb_total > 0 and type_sum <= 0:
                    n_types_missing += len(grp)
                elif type_sum > 0 and geb_total - type_sum >= 0.5:
                    n_types_incomplete += len(grp)
        typed = bt.assign_building_types(fps[["building_id", "area_m2", "height_m"]], geb, rng)
        # Households the slot set must seat: the cell's FULL population when the run is
        # sampled and the full table knows the cell, else the households at hand.
        full_per_type = None
        n_seats = len(grp)
        if sampling_rate < 1.0:
            if full_households_by_cell_type is not None:
                full_per_type = full_households_by_cell_type.get(str(cell_id))
            if full_per_type is None:
                n_thin_without_full += len(grp)
            else:
                n_seats = max(n_seats, int(round(sum(full_per_type.values()))))
        capacity = max(occ, n_seats)
        apportionment = bt.slot_apportionment(typed, whg, capacity)
        slots = slots_builder(typed, whg, capacity, size_hist, rng, apportionment=apportionment)
        cell_hh = grp[[household_id_col, "btype", "household_size"]].rename(
            columns={household_id_col: "household_id"})
        if (mfh_candidates and whg["mfh"] >= bt.MFH_MIN_DWELLINGS
                and fps["_cell_id"].iat[0] == cell_id
                and fps["commune_id"].nunique() == 1):
            # Decide on census occupancy, independently of extra household demand.
            revised = bt.recover_mfh(typed, whg, size_hist, mfh_candidates, occ,
                                     slots if capacity == occ else None)
            if revised is not None and grp[commune_col].ne(fps["commune_id"].iat[0]).any():
                n_mfh_other_municipality += 1
            elif revised is not None:
                if planning_points is not None:
                    prior, _ = matcher(cell_hh, slots, rng)
                    pairs = [(bid, str(cell_id)) for bid in prior.building_id]
                    points = _batch_home_points_for_cells(pairs, geom_by_bid, buildings.crs) if _has_footprint else {}
                    for hid, pair in zip(prior.household_id, pairs):
                        planning_points[hid] = points.get(pair, geom_by_bid[pair[0]])
                if capacity == occ:
                    typed, apportionment, slots = revised
                else:
                    typed = revised[0]
                    apportionment, slots = bt.recovered_slots(typed, whg, capacity, size_hist, slots)
                n_recovered_mfh += 1
                recovered_mfh_weight += whg["mfh"]
        dwelling_weight += sum(whg.values())
        if s is not None and apportionment.reapportioned:
            n_reapportioned += len(grp)
            present = set(typed["btype"])
            reapportioned_weight += sum(w for kind, w in whg.items() if kind not in present)
        if sampling_rate < 1.0:
            n_before = len(slots)
            slots = _thin_slots_by_type(
                slots, grp["btype"].value_counts().to_dict(), full_per_type, thin_rng)
            if len(slots) < n_before:
                n_thin_before += n_before
                n_thin_after += len(slots)
                n_cells_thinned += 1
        amap, rep = matcher(cell_hh, slots, rng)
        n_match += rep.n_type_match
        n_over += rep.n_overcapacity
        bid_by_hh = dict(zip(amap["household_id"], amap["building_id"]))
        for r in grp.itertuples(index=False):
            hid = getattr(r, household_id_col)
            bid = bid_by_hh.get(hid)
            rec_id.append(hid)
            rec_comm.append(getattr(r, commune_col))
            rec_bid.append(bid)
            if pd.isna(bid):
                _flush_batched_home_points()
                rec_geom.append(hm.random_point_in_cell(str(cell_id), rng))
                n_empty_slots_random += 1
            elif batch_coordinates and _has_footprint and geom_by_bid.get(bid) is not None:
                pair = (bid, str(cell_id))
                coordinate_positions_by_pair.setdefault(pair, []).append(len(rec_geom))
                rec_geom.append(None)
            else:
                _flush_batched_home_points()
                rec_geom.append(_home_point_for_cell(bid, str(cell_id)))
        _flush_batched_home_points()

    n = len(hh)
    if sampling_rate < 1.0:
        logger.info(
            "[home_typed] slot thinning at sampling_rate=%.4g: %d cells thinned, slots %d -> %d "
            "(type-match %.1f%% of sampled households)",
            sampling_rate, n_cells_thinned, n_thin_before, n_thin_after,
            100.0 * n_match / n if n else 0.0,
        )
        # Primary: type routing from the full population's cell mix. Fallback: the
        # sampled households as demand (no type contention). Any fallback is a warning.
        thin_log = logger.warning if n_thin_without_full else logger.info
        thin_log(
            "[home_typed] slot thinning type routing: full-population cell mix for %d/%d "
            "in-cell households (%.1f%%), fallback to the sampled mix for %d (%.1f%%)",
            n_in_cell - n_thin_without_full, n_in_cell,
            100.0 * (n_in_cell - n_thin_without_full) / n_in_cell if n_in_cell else 0.0,
            n_thin_without_full,
            100.0 * n_thin_without_full / n_in_cell if n_in_cell else 0.0,
        )
    btype_default_rate = n_btype_defaulted / n if n else 0.0
    report = TypedHomeReport(
        n_households=n,
        in_cell_rate=(n_in_cell / n if n else 0.0),
        type_match_rate=(n_match / n if n else 0.0),
        n_zero_building_cells=n_zero,
        n_neighbour_cell_placed=n_neighbour,
        n_overcapacity=n_over,
        n_btype_defaulted=n_btype_defaulted,
        btype_default_rate=btype_default_rate,
        n_signal_missing_hh=n_signal_missing,
        signal_missing_rate=(n_signal_missing / n if n else 0.0),
        n_geb_counts_zero_hh=n_geb_zero,
        geb_counts_zero_rate=(n_geb_zero / n if n else 0.0),
        n_whg_counts_zero_hh=n_whg_zero,
        whg_counts_zero_rate=(n_whg_zero / n if n else 0.0),
        n_slot_reapportioned_hh=n_reapportioned,
        slot_reapportioned_rate=(n_reapportioned / n if n else 0.0),
        dwelling_weight=dwelling_weight,
        reapportioned_weight=reapportioned_weight,
        n_recovered_mfh=n_recovered_mfh,
        recovered_mfh_weight=recovered_mfh_weight,
        n_mfh_other_municipality=n_mfh_other_municipality,
        n_geb_types_missing_hh=n_types_missing,
        n_geb_types_incomplete_hh=n_types_incomplete,
    )
    weight_rate = reapportioned_weight / dwelling_weight if dwelling_weight else 0.
    (logger.warning if weight_rate > FALLBACK_WARN_RATE else logger.info)(
        "[home_typed] census dwelling weight in cells with buildings: %.1f supported, "
        "%.1f of %.1f redistributed (%.2f%%), %d recovered MFH (%.1f dwellings), "
        "%d not recovered beside households of another municipality",
        dwelling_weight - reapportioned_weight, reapportioned_weight, dwelling_weight,
        weight_rate * 100, n_recovered_mfh, recovered_mfh_weight, n_mfh_other_municipality)
    fallback_rates = (report.signal_missing_rate, report.geb_counts_zero_rate,
                      report.whg_counts_zero_rate, report.slot_reapportioned_rate)
    high_fallback = any(r > FALLBACK_WARN_RATE for r in fallback_rates)
    # Households may count in several fallbacks (e.g. no building and no dwelling counts),
    # so the per-fallback rates are not additive; each is reported on its own.
    (logger.warning if high_fallback else logger.info)(
        "[home_typed] census-signal fallback households (of %d): %d cell-signal-missing "
        "(%.1f%%), %d no-building-counts (%.1f%%), %d no-dwelling-counts (%.1f%%), "
        "%d slot-share-reapportioned (%.1f%%)%s",
        n,
        n_signal_missing, report.signal_missing_rate * 100,
        n_geb_zero, report.geb_counts_zero_rate * 100,
        n_whg_zero, report.whg_counts_zero_rate * 100,
        n_reapportioned, report.slot_reapportioned_rate * 100,
        (f" -- a fallback rate exceeds {FALLBACK_WARN_RATE:.0%}: the census-calibrated "
         "primary method is not carrying these cells") if high_fallback else "",
    )
    # Reporting only: census cells that publish buildings but not (all) of their types.
    # A cell file with the harmonized building table has neither.
    types_rate = (n_types_missing + n_types_incomplete) / n if n else 0.0
    if not any(c in signal_cells.columns for c in cbs.BUILDING_TOTAL_COLS):
        types_text = "not counted (no building-total column in the cell file)"
    else:
        types_text = (
            f"{n_types_missing} with buildings but no types ({n_types_missing / n * 100 if n else 0.0:.1f}%), "
            f"{n_types_incomplete} with types below the building total "
            f"({n_types_incomplete / n * 100 if n else 0.0:.1f}%)")
    (logger.warning if types_rate > FALLBACK_WARN_RATE else logger.info)(
        "[home_typed] census building-type gaps, households (of %d): %s%s", n, types_text,
        (f" -- together above {FALLBACK_WARN_RATE:.0%}: a cell file with the harmonized "
         "building table has neither") if types_rate > FALLBACK_WARN_RATE else "")
    log = logger.warning if (n_zero or n_over or btype_default_rate > BTYPE_DEFAULT_WARN_RATE) else logger.info
    n_random_emitted = n_zero_building_random + n_empty_slots_random
    n_random_calls = n_random_emitted + n_neighbour_rng_discarded
    log(
        "[home_typed] %d HH: in-cell %.1f%%, type-match %.1f%%, %d zero-building "
        "(%d snapped to nearest neighbour-cell building), %d random-point calls "
        "(%.1f%%; %d zero-building emitted, %d empty-slots emitted, %d neighbour "
        "RNG-preservation draws discarded), %d over-capacity, %d btype-defaulted "
        "to efh_zfh (%.1f%%)",
        n, report.in_cell_rate * 100, report.type_match_rate * 100,
        n_zero, n_neighbour, n_random_calls, n_random_calls / n * 100 if n else 0.0,
        n_zero_building_random, n_empty_slots_random, n_neighbour_rng_discarded, n_over,
        n_btype_defaulted, btype_default_rate * 100,
    )
    result = gpd.GeoDataFrame(
        {"household_id": rec_id, "commune_id": rec_comm,
         "home_location_id": rec_bid, "geometry": rec_geom},
        crs=buildings.crs,
    )
    if result.crs is not None and result.crs.to_epsg() != 25832:
        result = result.to_crs(BUILDINGS_CRS)
    return result[["household_id", "commune_id", "home_location_id", "geometry"]], report


#: Helper modules whose sources feed this stage's cache token (see :func:`validate`).
_HELPER_MODULES = (bt, cbs, hm, _cells, _prepared_cells, home_residuals, _private_households)


def validate(context):
    """synpp validation token: structured token over the helper modules' sources.

    synpp hashes only THIS module's source, so an edit to a helper it imports would
    otherwise leave the cached home placement in place although the rules that produced
    it changed (same mechanism as ``secondary_candidates.validate``).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``.
    """
    return synpp_tokens.source_token(
        _HELPER_MODULES, (), stage_label=__name__ + ".validate()")


def mfh_candidates(context, buildings):
    """Use the same residential evidence for home and visit slots."""
    if not context.config(KEY_RECOVER_MFH):
        return None
    if "OI" not in buildings or "height_m" not in buildings:
        logger.warning("[home_typed] No OI or height column, cannot recover MFH")
        return set()
    return bt.residential_candidates(buildings, context.stage("braunschweig.data.alkis"),
                                      context.stage("braunschweig.data.building_potentials"))


def _residual_skip_reasons(enabled, mode, sampling_rate, move_persons):
    """Why the residual correction (ADR-0278) does not run, one text per reason; empty when it runs."""
    if not enabled:
        return [f"{KEY_HOME_RESIDUALS} is false"]
    conditions = [
        (mode == "typed", f"{KEY_HOME_MATCHING} is {mode!r}, not 'typed'"),
        (sampling_rate == 1.0, f"sampling_rate is {sampling_rate:g}, but only the full population "
                               "is comparable to the census person counts"),
        (move_persons, f"{KEY_MOVE_PERSONS} is false"),
    ]
    return [reason for met, reason in conditions if not met]


def configure(context):
    context.stage("braunschweig.data.buildings")
    context.stage("synthesis.population.sampled")
    context.config("random_seed")
    # Fraction of the population the sampled households represent: thins the typed
    # home slots (see assign_homes_typed).
    # Sampled runs read the population BEFORE sampling for each cell's full household-type
    # mix (slot thinning). A 100 % run does not need it, so it adds no dependency there.
    sampling_rate = float(context.config("sampling_rate"))
    if sampling_rate < 1.0:
        context.stage("data.census.filtered")
    # Home-matching mode: "typed" (default, ALKIS type-aware) or "legacy".
    mode = context.config(KEY_HOME_MATCHING, _DEFAULT_HOME_MATCHING)
    residuals = context.config(KEY_HOME_RESIDUALS, True)
    context.config(KEY_ALLOW_1KM_OVERSHOOT, True)
    context.config(KEY_LONG_MOVE_M, 10000.)
    context.config(KEY_CELL_ONLY_WARN_SHARE, 0.7)
    move_persons = context.config(KEY_MOVE_PERSONS, False)
    context.config(KEY_RESIDUAL_THRESHOLD, 20.0)
    context.config(KEY_BUILDING_TYPE_CONTROL, _DEFAULT_BUILDING_TYPE_CONTROL)
    context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY, _DEFAULT_PRIVATE_HOUSEHOLDS_ONLY)
    recover = context.config(KEY_RECOVER_MFH, True)
    correct = not _residual_skip_reasons(residuals, mode, sampling_rate, move_persons)
    if correct or (mode == "typed" and recover):
        context.stage("braunschweig.data.alkis")
        context.stage("braunschweig.data.building_potentials")
    if correct:
        context.stage("eqasim_common.data.spatial.iris")
    # Batch deterministic typed-home coordinate transforms; OFF retains the scalar
    # transformation path for rollback and equivalence checks.
    context.config(KEY_HOME_BATCH_COORDINATES, _DEFAULT_HOME_BATCH_COORDINATES)
    # Prepared 100 m cell parquet path (only read on the typed path, but declared
    # here so the stage's config dependency is explicit).
    context.config(KEY_CELLS_100M)


def execute(context):
    buildings = context.stage("braunschweig.data.buildings")
    df_sampled = context.stage("synthesis.population.sampled")

    if "ZENSUS100m" not in df_sampled.columns:
        raise ValueError(
            "[home_cell] synthesis.population.sampled has no 'ZENSUS100m' column; "
            "this stage is intended for the PopulationSim workflows where every "
            "household carries its 100 m cell. Use the legacy home stage for the "
            "IPF/open workflows."
        )

    # The default is registered in configure() (synpp's ExecuteContext.config() does
    # NOT accept a default argument -- only the PrepareContext does), so read by key only.
    mode = context.config(KEY_HOME_MATCHING)
    batch_coordinates = bool(context.config(KEY_HOME_BATCH_COORDINATES))
    sampling_rate = float(context.config("sampling_rate"))
    skip_reasons = _residual_skip_reasons(
        context.config(KEY_HOME_RESIDUALS), mode, sampling_rate, context.config(KEY_MOVE_PERSONS))
    for reason in skip_reasons:
        logger.info("[home_residuals] Correction skipped: %s", reason)
    if mode == "legacy":
        households = (
            df_sampled[["household_id", "ZENSUS100m", "commune_id"]]
            .drop_duplicates("household_id")
            .reset_index(drop=True)
        )
        result, _ = assign_homes_to_cell_buildings(
            households, _legacy_capped_buildings(buildings),
            random_seed=context.config("random_seed"),
        )
        return result[["household_id", "commune_id", "home_location_id", "geometry"]]

    # Typed path: type- and size-matched placement against ALKIS footprints,
    # calibrated by the prepared 100 m cell signals.
    type_col = household_type_column(df_sampled, context.config(KEY_BUILDING_TYPE_CONTROL))
    logger.info("[home_typed] Households are placed by the building type in '%s'.", type_col)
    typed_cols = ["household_id", "ZENSUS100m", "commune_id", type_col, "household_size"]
    missing = [c for c in typed_cols if c not in df_sampled.columns]
    if missing:
        raise ValueError(
            f"[home_cell] typed home matching needs column(s) {missing} on "
            f"synthesis.population.sampled; available: {list(df_sampled.columns)}. "
            "Set braunschweig.home_matching='legacy' for workflows whose sampled "
            "frame lacks building_type_3class / household_size."
        )
    households = df_sampled[typed_cols].drop_duplicates("household_id").reset_index(drop=True)
    cells_path = context.config(KEY_CELLS_100M)
    cells = (
        load_home_signal_cells(cells_path, households["ZENSUS100m"])
        if batch_coordinates else load_prepared_cells(cells_path)
    )
    full_by_cell_type = None
    if sampling_rate < 1.0:
        # The population before sampling gives each cell's full household-type mix.
        df_full = context.stage("data.census.filtered")
        # The same column as the sample: the own building is drawn once, for the full population (#927).
        needed = ["household_id", "ZENSUS100m", type_col]
        missing_full = [c for c in needed if c not in df_full.columns]
        if missing_full:
            raise ValueError(
                f"[home_cell] data.census.filtered lacks column(s) {missing_full} needed for "
                "the slot thinning at sampling_rate < 1."
            )
        keep = needed + (["weight"] if "weight" in df_full.columns else [])
        full_by_cell_type = full_households_per_cell_type(df_full[keep], type_col=type_col)
    candidates = mfh_candidates(context, buildings)
    correct = not skip_reasons
    planning_points = {} if correct and candidates else None
    result, report = assign_homes_typed(
        households, buildings, cells, random_seed=context.config("random_seed"),
        type_col=type_col,
        batch_coordinates=batch_coordinates,
        sampling_rate=sampling_rate,
        full_households_by_cell_type=full_by_cell_type,
        mfh_candidates=candidates,
        planning_points=planning_points,
    )
    residual_report = {} if correct else {"skipped": skip_reasons}
    # Only the full population is comparable to the census person counts.
    # Keep the solver's control cells intact. Correct the final home points only.
    if correct:
        zones = context.stage("eqasim_common.data.spatial.iris")
        private_only = bool(context.config(KEY_PRIVATE_HOUSEHOLDS_ONLY))
        residual_report["private_households_only"] = private_only
        grid = home_residuals.read_grid(cells_path, zones["commune_id"].unique(),
                                        private_households_only=private_only, report=residual_report)
        result = home_residuals.relocate(
            result, df_sampled, buildings, grid, zones=zones,
            planning_points=planning_points,
            alkis=context.stage("braunschweig.data.alkis"),
            classified=context.stage("braunschweig.data.building_potentials"),
            allow_1km_overshoot=context.config(KEY_ALLOW_1KM_OVERSHOOT),
            random_seed=context.config("random_seed"),
            report=residual_report, long_move_m=float(context.config(KEY_LONG_MOVE_M)),
            cell_only_warn_share=float(context.config(KEY_CELL_ONLY_WARN_SHARE)),
            threshold=context.config(KEY_RESIDUAL_THRESHOLD),
            few_targets_expected=private_only)
    # Top level: the first assignment. "residuals": the moves after it, or why there are none.
    (Path(context.path()) / "home_cell_report.json").write_text(
        json.dumps({**asdict(report), "residuals": residual_report}, indent=2, sort_keys=True), encoding="utf-8")
    return result[["household_id", "commune_id", "home_location_id", "geometry"]]
