"""Dwelling slots per residential building at full census scale (issue #748).

A private visit and a residential escort trip go to people's homes, so the weight of a
residential secondary candidate (``pot_visit``, see
``braunschweig.synthesis.locations.secondary_candidates`` and its config key
``secondary_visit_weight``) is the number of dwellings in the building, not its footprint area.
This stage counts them with the home placement's own building typing and slot building: per
100 m Zensus cell the footprints are typed from the census building counts
(:func:`building_typing.assign_building_types`) with optional missing-block recovery
(:func:`building_typing.recover_mfh`). The cell's dwelling total is split over the typed
classes (:func:`building_typing.slot_apportionment`) and handed to the buildings
(:func:`building_typing.build_slots_arrays`), exactly as :func:`home_cell.assign_homes_typed` does
before it thins the slots to the sample.

Sample independence
-------------------
The home placement builds slots only for the cells of the SAMPLED households and keeps only the
thinned subset, so its slots cannot be the visit weight. This stage runs the same steps over every
cell that holds a residential building, reads the residential and classified inventories
and the census grid (no population, no ``sampling_rate``) and draws no random number.
Typing and slot building are
deterministic (``assign_building_types`` and ``build_slots_arrays`` ignore their ``rng``
argument, so ``None`` is passed and a future random draw would fail here instead of making the
table depend on a draw order). The table is therefore the same for every sampling rate.

Where the table differs from the home placement (ASSUMPTIONS, measured in the #748 task report)
---------------------------------------------------------------------------------------------
- Slot total: the census occupied-dwelling count of the cell (its dwelling count when no dwelling
  is occupied), the ``occupied`` argument of ``slot_apportionment``. The home placement raises it
  to the cell's household count where the synthetic population holds more households than the
  census reports (``max(occupied, households)``); this stage has no population.
- Missing-block recovery: both stages decide on the census occupied count with the same candidates
  and only on buildings centred in the cell. By design (ADR-0275) the home placement also requires
  the cell's households to belong to the buildings' municipality; it counts the blocks it leaves
  out (``n_mfh_other_municipality``), and this stage recovers them. Its recovery count also covers
  census cells without a synthetic household.
- Cells that reach no building: households the home placement snaps to a neighbouring cell's
  building or places at a random point hold no slot, so their dwellings are not in the table.
- Cells with a census row but no building centroid get the buildings whose footprint reaches into
  them, the home placement's rule for a household cell without a building (the ``footprint``
  branch of ``assign_homes_typed``). Here the census row decides, not a sampled household.

Census signal and fallback (CLAUDE.md "Fallback transparency")
--------------------------------------------------------------
PRIMARY (``slot_basis`` ``census_signal``): the building's 100 m cell has a row in the census
grid. Its slots are the census-calibrated slots above, zero where the census reports no dwelling.
A cell without a row is a cell the census reports no resident for (the prepared grid lists the
populated cells only), so the home placement never seats a household of its own there: zero
slots from it, also ``census_signal``. FALLBACK (``slot_basis`` ``area_fallback``): a populated
cell whose census row gives no whole dwelling (``slot_apportionment`` rounds its total to 0: all
counts zero, a float-noise count, or an occupancy below one half); the home placement seats its
households without a census dwelling total there. Its buildings get
footprint area x the regional dwellings per footprint m^2 of the buildings with a census dwelling
count. Counts and the fallback share of all dwellings are logged and written to
``dwelling_slots_report.json`` in the stage directory (:data:`STAGE_REPORT_FILENAME`); a share above
``VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE`` warns, and a table without a single census dwelling
raises (the census grid or the cell join is broken).
"""
from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import asdict, dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import box as _shapely_box

from braunschweig import synpp_tokens
from braunschweig.popsim.cells import parse_inspire_id as _parse_inspire_id
from braunschweig.synthesis.locations import building_typing as bt
from braunschweig.synthesis.locations import cell_building_signals as cbs
from braunschweig.synthesis.locations import home_cell as hc
from braunschweig.synthesis.locations.secondary_chainsolvers.candidate_columns import (
    DWELLING_SLOT_BASIS_AREA_FALLBACK,
    DWELLING_SLOT_BASIS_CENSUS,
    VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE,
)

logger = logging.getLogger(__name__)

#: Columns of the stage result, one row per building of ``braunschweig.data.buildings``.
OUTPUT_COLUMNS = ("building_id", "dwelling_slots", "slot_basis")

#: The stage report in ``context.path()``: the fields of :class:`DwellingSlotsReport`.
STAGE_REPORT_FILENAME = "dwelling_slots_report.json"


@dataclass(frozen=True)
class DwellingSlotsReport:
    """Counts behind one dwelling-slot table (all dwelling figures are slot counts).

    Attributes
    ----------
    n_buildings:
        Buildings in the table (every building of the input frame).
    n_census_signal / n_area_fallback:
        Buildings per ``slot_basis``.
    n_without_dwellings:
        Buildings with zero dwelling slots (no visit candidate).
    n_cells_without_row:
        Building cells (by centroid) that have no row in the census grid.
    n_orphan_cells:
        Census cells without a building centroid whose slots went to the buildings reaching into
        them.
    census_dwellings / area_fallback_dwellings:
        Dwelling slots per basis; ``orphan_dwellings`` is the part of ``census_dwellings`` that
        came from orphan cells.
    area_fallback_share:
        ``area_fallback_dwellings`` / all dwellings (0..1).
    dwellings_per_footprint_m2:
        Regional density used by the area fallback (census dwellings / footprint m^2 of the
        buildings in cells with a census dwelling count).
    """

    n_buildings: int
    n_census_signal: int
    n_area_fallback: int
    n_without_dwellings: int
    n_cells_without_row: int
    n_orphan_cells: int
    census_dwellings: float
    orphan_dwellings: float
    area_fallback_dwellings: float
    area_fallback_share: float
    dwellings_per_footprint_m2: float
    n_recovered_mfh: int = 0
    recovered_mfh_weight: float = 0.


def _prepare_buildings(buildings: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Validated copy with ``height_m`` (NaN when absent) and the centroid cell ``_cell_id``."""
    missing = [c for c in ("building_id", "area_m2") if c not in buildings.columns]
    if missing:
        raise ValueError(
            f"[dwelling_slots] buildings frame is missing column(s) {missing}; available: "
            f"{list(buildings.columns)}.")
    if buildings.crs is None:
        raise ValueError("[dwelling_slots] buildings frame has no CRS; cannot reproject to EPSG:3035.")
    if buildings["building_id"].duplicated().any():
        raise ValueError("[dwelling_slots] buildings frame has duplicate building_id values.")
    out = buildings.reset_index(drop=True).copy()
    if "height_m" not in out.columns:
        # Same guard as assign_homes_typed: typing then uses the footprint area only.
        out["height_m"] = float("nan")
    centroids_3035 = out.geometry.to_crs(hc.ZENSUS_CRS)
    out["_cell_id"] = [hc.building_cell_id(north_m=g.y, east_m=g.x) for g in centroids_3035]
    return out


def _footprints_3035(buildings: gpd.GeoDataFrame) -> gpd.GeoSeries | None:
    """Footprint polygons in EPSG:3035 (a missing or empty footprint becomes its centroid).

    None when the frame carries no ``footprint`` column: the home placement then uses the
    centroid cells only, and so does this stage.
    """
    if "footprint" not in buildings.columns:
        return None
    footprints = gpd.GeoSeries(list(buildings["footprint"].values), crs=buildings.crs).to_crs(hc.ZENSUS_CRS)
    centroids = buildings.geometry.to_crs(hc.ZENSUS_CRS).to_numpy()
    cleaned = [fp if (fp is not None and not fp.is_empty) else centroids[i]
               for i, fp in enumerate(footprints)]
    return gpd.GeoSeries(cleaned, crs=hc.ZENSUS_CRS)


def candidate_cell_ids(buildings: gpd.GeoDataFrame) -> list:
    """Every 100 m cell a building centroid lies in or a footprint's bounding box touches.

    The census rows of these cells are all :func:`dwelling_slots_by_building` reads, so the
    stage loads only them from the national grid.
    """
    prepared = _prepare_buildings(buildings)
    cells = dict.fromkeys(prepared["_cell_id"])
    footprints = _footprints_3035(prepared)
    if footprints is not None:
        size = hc.CELL_SIZE_M
        for min_e, min_n, max_e, max_n in footprints.bounds.to_numpy():
            for north in range(int(math.floor(min_n / size)), int(math.floor(max_n / size)) + 1):
                for east in range(int(math.floor(min_e / size)), int(math.floor(max_e / size)) + 1):
                    cells.setdefault(f"CRS3035RES100mN{north * size}E{east * size}")
    return list(cells)


def _orphan_cell_buildings(prepared, footprints, orphan_cells) -> dict:
    """``{orphan cell: building rows}`` of the footprints that intersect each orphan cell.

    Mirrors the ``footprint`` branch of :func:`home_cell.assign_homes_typed`: an exact
    ``intersects`` join of the footprints with the cell squares, rows in join order, a building
    counted once per cell.
    """
    if footprints is None or not orphan_cells:
        return {}
    ids, squares = [], []
    for cell_id in orphan_cells:
        _, north, east = _parse_inspire_id(str(cell_id))
        ids.append(str(cell_id))
        squares.append(_shapely_box(east, north, east + hc.CELL_SIZE_M, north + hc.CELL_SIZE_M))
    cell_squares = gpd.GeoDataFrame({"ZENSUS100m": ids}, geometry=squares, crs=hc.ZENSUS_CRS)
    footprint_frame = gpd.GeoDataFrame(
        {"building_row": np.arange(len(prepared))}, geometry=footprints.values, crs=hc.ZENSUS_CRS)
    joined = gpd.sjoin(footprint_frame, cell_squares, predicate="intersects", how="inner")
    rows_by_cell: dict = {}
    for cell_id, row in zip(joined["ZENSUS100m"], joined["building_row"]):
        rows_by_cell.setdefault(str(cell_id), {}).setdefault(int(row), None)
    return {cell_id: prepared.iloc[list(rows)] for cell_id, rows in rows_by_cell.items()}


def _cell_slots(footprints: pd.DataFrame, signal: pd.Series, mfh_candidates=None) -> tuple[pd.Series, float]:
    """Return slots per building and recovered MFH dwelling weight (zero if unchanged).

    Empty when the census row gives no whole dwelling: ``slot_apportionment`` rounds the cell
    total (occupied, else the dwelling count) to an integer, so a zero, a float-noise count or
    an occupancy below one half yields no slot. With at least one footprint the slots sum to
    that total, so "no slot" is exactly "no census dwelling count" for the caller.
    """
    geb = {c: float(signal.get(f"geb_{c}", 0)) for c in cbs.THREE_CLASSES}
    whg = {c: float(signal.get(f"whg_{c}", 0)) for c in cbs.THREE_CLASSES}
    occupied = float(signal["occupied"])
    typed = bt.assign_building_types(footprints[["building_id", "area_m2", "height_m"]], geb, None)
    apportionment = bt.slot_apportionment(typed, whg, occupied)
    # The size histogram only sizes the dwellings, never their building, so none is passed.
    slots = bt.build_slots_arrays(typed, whg, occupied, [], None, apportionment=apportionment)
    recovered = 0.
    if mfh_candidates and whg["mfh"] >= bt.MFH_MIN_DWELLINGS and footprints.commune_id.nunique() == 1:
        revised = bt.recover_mfh(typed, whg, signal["size_hist"], mfh_candidates, occupied, slots)
        if revised is not None:
            _, _, slots = revised
            recovered = whg["mfh"]
    return slots["building_id"].value_counts(), recovered


def dwelling_slots_by_building(
    buildings: gpd.GeoDataFrame,
    cells: pd.DataFrame,
    *,
    mfh_candidates=None,
) -> tuple[pd.DataFrame, DwellingSlotsReport]:
    """Full-scale dwelling slots of every building, with the basis of each count.

    Parameters
    ----------
    buildings:
        ``braunschweig.data.buildings`` (``building_id``, ``area_m2``, optional ``height_m`` and
        ``footprint``, centroid geometry in a projected CRS, EPSG:25832 in production).
    cells:
        Census grid rows (``ZENSUS100m`` plus the home-signal columns of
        ``cell_building_signals``), at least those of :func:`candidate_cell_ids`.
    mfh_candidates:
        Residential building IDs eligible for missing-block recovery.

    Returns
    -------
    tuple[pandas.DataFrame, DwellingSlotsReport]
        One row per building: ``building_id``, ``dwelling_slots`` (float; whole numbers on the
        census basis), ``slot_basis`` (``census_signal`` or ``area_fallback``), and the counts.

    Raises
    ------
    ValueError
        On missing columns, duplicate ids or cell rows, or when no building gets a census
        dwelling (the grid or the cell join is broken; the area fallback would carry 100 %).
    """
    prepared = _prepare_buildings(buildings)
    signal_cells = cbs.select_home_signal_cells(cells, candidate_cell_ids(prepared))
    if signal_cells["ZENSUS100m"].duplicated().any():
        raise ValueError("[dwelling_slots] the census grid has duplicate ZENSUS100m rows.")
    signals = cbs.cell_signals(signal_cells).set_index("ZENSUS100m")

    n = len(prepared)
    census_slots = np.zeros(n, dtype=float)
    orphan_slots = np.zeros(n, dtype=float)
    position_by_id = pd.Series(np.arange(n), index=prepared["building_id"].to_numpy())
    row_state = np.full(n, "no_row", dtype=object)  # no_row | dwellings | no_dwellings

    n_recovered = 0
    recovered_weight = 0.
    for cell_id, group in prepared.groupby("_cell_id", sort=False):
        positions = group.index.to_numpy()
        if cell_id not in signals.index:
            continue
        counts, weight = _cell_slots(group, signals.loc[cell_id], mfh_candidates)
        n_recovered += int(weight > 0)
        recovered_weight += weight
        has_count = len(counts) > 0
        row_state[positions] = "dwellings" if has_count else "no_dwellings"
        if has_count:
            census_slots[position_by_id.loc[counts.index].to_numpy()] += counts.to_numpy(dtype=float)

    centroid_cells = set(prepared["_cell_id"])
    orphan_candidates = [c for c in signals.index if c not in centroid_cells]
    orphan_buildings = _orphan_cell_buildings(prepared, _footprints_3035(prepared), orphan_candidates)
    n_orphan_cells = 0
    for cell_id, group in orphan_buildings.items():
        counts, _ = _cell_slots(group, signals.loc[cell_id])
        if len(counts) == 0:
            continue
        n_orphan_cells += 1
        orphan_slots[position_by_id.loc[counts.index].to_numpy()] += counts.to_numpy(dtype=float)

    area = prepared["area_m2"].astype(float).fillna(0.0).to_numpy()
    fallback = row_state == "no_dwellings"
    census_rows = row_state == "dwellings"
    census_area = float(area[census_rows].sum())
    census_total = float(census_slots[census_rows].sum())
    if census_total <= 0 or census_area <= 0:
        raise ValueError(
            "[dwelling_slots] no building lies in a cell with a census dwelling count "
            f"({n} buildings, {len(signals)} census rows matched): the census grid or the "
            "building-to-cell join is broken, and the area fallback would carry every building.")
    density = census_total / census_area
    dwellings = census_slots + orphan_slots
    dwellings[fallback] += area[fallback] * density

    table = pd.DataFrame({
        "building_id": prepared["building_id"].to_numpy(),
        "dwelling_slots": dwellings,
        "slot_basis": np.where(fallback, DWELLING_SLOT_BASIS_AREA_FALLBACK, DWELLING_SLOT_BASIS_CENSUS),
    })
    area_fallback_dwellings = float((area[fallback] * density).sum())
    total = float(dwellings.sum())
    report = DwellingSlotsReport(
        n_buildings=n,
        n_census_signal=int((~fallback).sum()),
        n_area_fallback=int(fallback.sum()),
        n_without_dwellings=int((dwellings <= 0).sum()),
        n_cells_without_row=int(len(centroid_cells - set(signals.index))),
        n_orphan_cells=n_orphan_cells,
        census_dwellings=float((census_slots + orphan_slots).sum()),
        orphan_dwellings=float(orphan_slots.sum()),
        area_fallback_dwellings=area_fallback_dwellings,
        area_fallback_share=area_fallback_dwellings / total if total > 0 else 0.0,
        dwellings_per_footprint_m2=density,
        n_recovered_mfh=n_recovered, recovered_mfh_weight=recovered_weight,
    )
    _log_report(report)
    return table, report


def _log_report(report: DwellingSlotsReport) -> None:
    """Primary vs fallback rate of the table; a high area-fallback share warns."""
    high = report.area_fallback_share > VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE
    n = report.n_buildings
    (logger.warning if high else logger.info)(
        "[dwelling_slots] %d buildings: census signal %d (%.1f%%), area fallback %d (%.1f%%); "
        "dwellings: census %.0f (of them %.0f from %d census cells without a building centroid), "
        "area fallback %.1f (%.1f%% of all dwellings, %.5f dwellings per footprint m^2); "
        "recovered MFH: %d blocks, %.2f dwelling equivalents. %d buildings without dwellings (no visit candidate); %d building cells have no census row%s",
        n, report.n_census_signal, 100.0 * report.n_census_signal / n if n else 0.0,
        report.n_area_fallback, 100.0 * report.n_area_fallback / n if n else 0.0,
        report.census_dwellings, report.orphan_dwellings, report.n_orphan_cells,
        report.area_fallback_dwellings, 100.0 * report.area_fallback_share,
        report.dwellings_per_footprint_m2, report.n_recovered_mfh, report.recovered_mfh_weight,
        report.n_without_dwellings, report.n_cells_without_row,
        (f" -- the area fallback exceeds {VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE:.0%} of the "
         "dwellings: the census signal is not carrying the visit weight") if high else "",
    )


#: Helper modules whose sources feed this stage's cache token (see :func:`validate`).
_HELPER_MODULES = (bt, cbs, hc)

#: The rest of this stage's import closure, hashed by dotted name (tests/test_audit_synpp_helper_hash.py,
#: ADR-0136): the slot-basis labels (imported as names, not as a module) and the modules the helpers
#: above import.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.synthesis.locations.secondary_chainsolvers.candidate_columns",
    "braunschweig.synthesis.locations.secondary_chainsolvers.activity_types",
    "braunschweig.popsim.cells",
    "braunschweig.popsim.prepared_cells",
    "braunschweig.synthesis.locations.home_matcher",
    "braunschweig.synthesis.locations.home_residuals",
    # Reached through home_residuals (#938).
    "braunschweig.popsim.private_households",
)


def validate(context):
    """synpp validation token: structured token over the helper modules' sources.

    synpp hashes only THIS module's source, so an edit to the typing, slot building or signal
    extraction it runs would otherwise keep a stale table (same mechanism as
    ``home_cell.validate``).
    """
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.stage("braunschweig.data.buildings")
    if context.config(hc.KEY_RECOVER_MFH, True):
        context.stage("braunschweig.data.alkis")
        context.stage("braunschweig.data.building_potentials")
    # The prepared 100 m census grid the home placement reads (same key, same file).
    context.config(hc.KEY_CELLS_100M)


def execute(context):
    buildings = context.stage("braunschweig.data.buildings")
    cells = hc.load_home_signal_cells(context.config(hc.KEY_CELLS_100M), candidate_cell_ids(buildings))
    table, report = dwelling_slots_by_building(
        buildings, cells, mfh_candidates=hc.mfh_candidates(context, buildings))
    with open(os.path.join(context.path(), STAGE_REPORT_FILENAME), "w", encoding="utf-8") as fh:
        json.dump(asdict(report), fh, indent=2, sort_keys=True, default=_json_scalar)
    return table


def _json_scalar(value):
    """numpy scalars (counts and sums of the report) as plain JSON numbers."""
    if hasattr(value, "item"):
        return value.item()
    raise TypeError("report value %r is not JSON serialisable" % (value,))
