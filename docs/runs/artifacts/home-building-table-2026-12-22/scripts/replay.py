"""Replay the home placement on an archived household roster with a chosen 100 m census cell file.

The script calls ``braunschweig.synthesis.locations.home_cell.execute`` and
``braunschweig.synthesis.locations.dwelling_slots.execute`` themselves, through a small stand-in for the
synpp context. The placement (``assign_homes_typed``), the residual moves (``home_residuals.relocate``) and
every argument are therefore the production ones with ``configs/base_bs.yml``. Only two settings are given
here: ``sampling_rate`` 1.0 and the path of the cell file. The stage inputs come from an archived run.

Some functions are wrapped to RECORD their results. No argument, return value or random draw changes.

Variants
--------
today            the production cell file (``--cells-today``)
new              the cell file with harmonized building types (``--cells-new``)
new_keep_height  the new file, with the ten building types set to 0 in every cell where the production file
                 has buildings but no building type. These cells keep being typed by building height.
new_gaps_only    the new file, with the published building types and the published building total in every cell
                 whose types are complete in the production file (:func:`cell_classes`). The new types count
                 only where the published ones are missing or incomplete.

The last two are changed in memory only (:class:`CellFile`), there is no such file.

Files in ``--out`` (household rows are survey based and must stay on the server)
--------------------------------------------------------------------------------
households.parquet         one row per household: census cell, municipality, wanted building type, first building
                           and its type, ``type_matched``, and the final home after the residual moves
building_cells.parquet     one row per building and household cell it was typed for: type, dwellings, households
buildings.parquet          one row per building: type and dwellings of the placement, dwellings of
                           ``dwelling_slots_by_building``, area (m2), height (m), municipality, cell
cells.parquet              one row per cell: census counts of this variant, households and persons
home_cell_report.json      written by the home stage, moves under ``residuals``
dwelling_slots_report.json written by the dwelling stage
manifest.json              code commit, input checksums, settings, checks, sums and shares, runtime, memory

``type_matched`` compares the wanted type with the type of the assigned building in the household's own
cell, before the residual moves. A household without a building in its cell counts as not matched. This is
the definition of ``TypedHomeReport.type_match_rate``.

Run (from anywhere, with the unpacked commit on PYTHONPATH)
-----------------------------------------------------------
python replay.py --variant today --cells-today CELLS.parquet --archive RUN_ARCHIVE --out OUT/today

``<code>/source_tree.txt`` must hold ``commit <sha>`` and then the output of ``git ls-tree -r <sha>``. Every
imported project module and ``configs/base_bs.yml`` are checked against it.
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import hashlib
import json
import logging
import os
import platform
import sys
import threading
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

from braunschweig.popsim.cells import derive_1km_parent_id
from braunschweig.popsim.prepared_cells import clean_col_name
from braunschweig.synthesis.locations import building_typing as bt
from braunschweig.synthesis.locations import cell_building_signals as cbs
from braunschweig.synthesis.locations import dwelling_slots as ds
from braunschweig.synthesis.locations import home_cell as hc
from braunschweig.synthesis.locations import home_matcher as hm
from braunschweig.synthesis.locations import home_residuals as hr

logger = logging.getLogger("replay")

VARIANTS = ("today", "new", "new_keep_height", "new_gaps_only")
#: Variants of the new file that also read the production file.
MIXED_VARIANTS = ("new_keep_height", "new_gaps_only")
CELL = "ZENSUS100m"
#: Households of the archived roster. A full run with another number stops.
EXPECTED_HOUSEHOLDS = 558195
#: Building rows of the archived registry with LoD2 heights.
EXPECTED_BUILDINGS = 310512
#: SHA256 of the ALKIS file with source identifiers (docs/runs/mid-lod2-balance-2026-12-21.yml).
EXPECTED_ALKIS_SHA256 = "4aac4b913c811f420a59fec1d34dd6b746cc2af08141305c950ce2149e562818"
#: Municipality key prefix of the city of Braunschweig.
CITY_PREFIX = "03101"

TYPE_COLUMNS = [column for columns in cbs.BUILDING_COUNT_COLS.values() for column in columns]
TOTAL_PUBLISHED = "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_100m_Gitter"
TOTAL_ADJUSTED = TOTAL_PUBLISHED + "_adj"

#: Settings the comparison relies on. A changed base configuration stops the run.
REQUIRED_SETTINGS = {
    "random_seed": 1234,
    "sampling_rate": 1.0,
    hc.KEY_HOME_MATCHING: "typed",
    hc.KEY_RECOVER_MFH: True,
    hc.KEY_HOME_RESIDUALS: True,
    hc.KEY_ALLOW_1KM_OVERSHOOT: True,
    hc.KEY_MOVE_PERSONS: True,
    hc.KEY_RESIDUAL_THRESHOLD: 20.0,
    hc.KEY_HOME_BATCH_COORDINATES: True,
}


def require(condition, message):
    """Stop the replay when an internal check fails (also under ``python -O``)."""
    if not bool(condition):
        raise RuntimeError(f"[replay] check failed: {message}")


class MemoryGuard:
    """Measure the resident memory of this process and all its children, and stop above a limit.

    The replay itself starts no process. Shared pages of children count more than once, so the sum is an
    upper bound. The guard ends the process directly, because a thread cannot raise in the main thread.
    """

    def __init__(self, limit_gib, interval_s=1.0):
        self.limit_gib, self.interval_s, self.peak_gib = limit_gib, interval_s, 0.0
        self.measure()  # fails here, not in the thread, where /proc is missing
        threading.Thread(target=self._watch, name="memory-guard", daemon=True).start()

    @staticmethod
    def _read(path):
        """Text of a /proc file, empty when its process or thread has just ended."""
        try:
            return Path(path).read_text()
        except (FileNotFoundError, ProcessLookupError):
            return ""

    def measure(self):
        """Current sum in GiB."""
        total_kib, pending = 0, [os.getpid()]
        while pending:
            pid = pending.pop()
            for line in self._read(f"/proc/{pid}/status").splitlines():
                if line.startswith("VmRSS:"):
                    total_kib += int(line.split()[1])
                elif line.startswith("VmHWM:"):  # peak of one process since its start
                    self.peak_gib = max(self.peak_gib, int(line.split()[1]) / 2 ** 20)
            for children in glob.glob(f"/proc/{pid}/task/*/children"):
                pending.extend(int(child) for child in self._read(children).split())
        require(total_kib > 0, "resident memory readable from /proc")
        self.peak_gib = max(self.peak_gib, total_kib / 2 ** 20)
        return total_kib / 2 ** 20

    def _watch(self):
        while True:
            used = self.measure()
            if used > self.limit_gib:
                logger.error("[replay] %.1f GiB in use, limit %.1f GiB: stopped", used, self.limit_gib)
                logging.shutdown()
                os._exit(3)
            time.sleep(self.interval_s)


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(1 << 24):
            digest.update(block)
    return digest.hexdigest()


def verify_source(code_root):
    """Compare every imported project file with the git blobs of the stated commit."""
    lines = (code_root / "source_tree.txt").read_text(encoding="utf-8").splitlines()
    require(lines[0].startswith("commit "), "source_tree.txt does not start with the commit")
    blobs = {}
    for line in lines[1:]:
        meta, name = line.split("\t")
        blobs[name] = meta.split()[2]
    files = {code_root / "configs" / "base_bs.yml"}
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve().is_relative_to(code_root):
            files.add(Path(file).resolve())
    checked = {}
    for path in sorted(files):
        name = path.relative_to(code_root).as_posix()
        data = path.read_bytes()
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        require(blobs.get(name) == blob, f"{name} differs from {lines[0]}")
        checked[name] = blob
    return lines[0].split()[1], checked


# ---------------------------------------------------------------------------
# Stand-in for the synpp context
# ---------------------------------------------------------------------------

class ReplayContext:
    """Serve ``configure`` and ``execute`` of a stage like synpp: declared keys and stages only."""

    def __init__(self, settings, stages, path):
        self._settings, self._stages, self._path = settings, stages, path
        self._declared_stages = set()
        self._configuring = False
        self.used = {}

    def run(self, module):
        self._declared_stages, declared_before = set(), self.used
        self.used = {}
        self._configuring = True
        module.configure(self)
        self._configuring = False
        result = module.execute(self)
        self.used = {**declared_before, **self.used}
        return result

    def config(self, key, *default):
        if self._configuring:
            if key in self._settings:
                self.used[key] = self._settings[key]
            else:
                require(default, f"setting {key} has no value")
                self.used[key] = default[0]
        return self.used[key]

    def stage(self, name):
        if self._configuring:
            require(name in self._stages, f"no archived input for stage {name}")
            self._declared_stages.add(name)
            return None
        require(name in self._declared_stages, f"stage {name} was not declared")
        return self._stages[name]

    def path(self):
        return str(self._path)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def input_paths(archive):
    """The archived stage inputs. A cache pattern must match exactly one file."""
    def cached(stage):
        found = sorted((archive / "prod-sumo" / "cache").glob(stage + "__*.p"))
        require(len(found) == 1, f"{len(found)} cache files for {stage}")
        return found[0]

    return {
        "synthesis.population.sampled": cached("synthesis.population.sampled"),
        "braunschweig.data.building_potentials": cached("braunschweig.data.building_potentials"),
        "eqasim_common.data.spatial.iris": cached("eqasim_common.data.spatial.iris"),
        "braunschweig.data.buildings": archive / "diagnostics-census-8224" / "buildings_lod2.p",
        # The copy the stopped production run read was removed. This is the verified original.
        "braunschweig.data.alkis":
            archive / "diagnostics-mid-lod2" / "lod2" / "verified" / "alkis_buildings.parquet",
    }


def load_stages(paths, only_communes):
    stages = {name: pd.read_pickle(path) for name, path in paths.items() if path.suffix == ".p"}
    alkis = gpd.read_parquet(paths["braunschweig.data.alkis"], columns=["OI", "activity", "geometry"])
    alkis["activity"] = alkis["activity"].astype(str)  # as braunschweig.data.alkis
    stages["braunschweig.data.alkis"] = alkis
    buildings = stages["braunschweig.data.buildings"]
    require(len(buildings) == EXPECTED_BUILDINGS and buildings.building_id.is_unique, "building registry")
    if only_communes:
        population, zones = stages["synthesis.population.sampled"], stages["eqasim_common.data.spatial.iris"]
        stages["synthesis.population.sampled"] = population[population.commune_id.isin(only_communes)]
        stages["eqasim_common.data.spatial.iris"] = zones[zones.commune_id.isin(only_communes)]
        require(len(stages["synthesis.population.sampled"]), "no person in the chosen municipalities")
    return stages


def read_cell_columns(path, clean_names):
    """Columns of a cell file by their cleaned names (absent ones are left out), plus the cell id."""
    raw_names = pq.ParquetFile(path).schema.names
    wanted = {}
    for raw in raw_names[1:]:
        if clean_col_name(raw) in clean_names:
            wanted.setdefault(clean_col_name(raw), raw)
    frame = pd.read_parquet(path, columns=[raw_names[0], *wanted.values()])
    frame.columns = [CELL, *wanted]
    return frame


def cell_classes(building_total, building_type_sum):
    """How complete the published building types of each cell are.

    ``no_buildings``: no published building. ``no_type``: buildings, but the ten types sum to 0.
    ``partial``: the types sum to at least 0.5 less than the buildings. ``complete``: all other cells.
    """
    total, type_sum = building_total.fillna(0), building_type_sum.fillna(0)
    return pd.Series(np.select([total.le(0), type_sum.le(0), type_sum.le(total - 0.5)],
                               ["no_buildings", "no_type", "partial"], "complete"), index=total.index)


class CellFile:
    """The census cells of one variant, including the in-memory changes of the two mixed variants."""

    def __init__(self, variant, cells_today, cells_new):
        self.variant = variant
        self.path = cells_today if variant == "today" else cells_new
        self.changed = set()
        self._published = None
        if variant in MIXED_VARIANTS:
            published = read_cell_columns(cells_today, {TOTAL_PUBLISHED, *TYPE_COLUMNS}).set_index(CELL)
            require(published.index.is_unique and {TOTAL_PUBLISHED, *TYPE_COLUMNS} == set(published),
                    "building columns of the production file")
            classes = cell_classes(published[TOTAL_PUBLISHED], published[TYPE_COLUMNS].fillna(0).sum(axis=1))
            logger.info("[replay] cells of the production file by published building types: %s",
                        classes.value_counts().to_dict())
            self._published = published[classes.eq("no_type" if variant == "new_keep_height" else "complete")]

    def adjust(self, cells):
        """Apply the change of a mixed variant to rows read from :attr:`path` (cleaned column names)."""
        if self._published is None:
            return cells
        cells = cells.copy()
        rows = cells[CELL].isin(self._published.index)
        present = [column for column in TYPE_COLUMNS if column in cells]
        if self.variant == "new_keep_height":
            cells.loc[rows, present] = 0.0
        else:
            source = self._published.loc[cells.loc[rows, CELL]]
            for column in present:
                cells.loc[rows, column] = source[column].to_numpy()
            for column in (TOTAL_PUBLISHED, TOTAL_ADJUSTED):
                if column in cells:
                    cells.loc[rows, column] = source[TOTAL_PUBLISHED].to_numpy()
        self.changed.update(cells.loc[rows, CELL])
        return cells

    def totals(self, cell_ids):
        """Published and, where the file has it, adjusted building total of the given cells."""
        frame = read_cell_columns(self.path, {TOTAL_PUBLISHED, TOTAL_ADJUSTED})
        return self.adjust(frame[frame[CELL].isin(cell_ids)]).set_index(CELL)


# ---------------------------------------------------------------------------
# Observation
# ---------------------------------------------------------------------------

class Observer:
    """Record what the placement decides in each cell and the planned residual moves."""

    def __init__(self, household_cell):
        self.household_cell = household_cell
        self.cells = {}
        self.first_homes = self.report = self.grid = None
        self.moves = pd.Series(dtype=object)
        self._typed = self._revised = None

    def _typing(self, func):
        def observed(footprints, geb_counts, rng):
            out = func(footprints, geb_counts, rng)
            self._typed, self._revised = out[["building_id", "btype"]].copy(), None
            return out
        return observed

    def _recovery(self, func):
        def observed(*args, **kwargs):
            out = func(*args, **kwargs)
            self._revised = None if out is None else out[0][["building_id", "btype"]].copy()
            return out
        return observed

    def _matching(self, func):
        def observed(households, slots, rng):
            out, report = func(households, slots, rng)
            # A cell with a recovered block is matched twice. The later call is the placement.
            self.cells[self.household_cell[households.household_id.iat[0]]] = {
                "typed": self._typed, "revised": self._revised,
                "slots": slots[["building_id", "btype"]].copy(), "homes": out.copy(),
                "matches": report.n_type_match}
            return out, report
        return observed

    def _placement(self, func):
        def observed(*args, **kwargs):
            homes, report = func(*args, **kwargs)
            self.first_homes, self.report = homes.copy(), report
            return homes, report
        return observed

    def _keep(self, name, func):
        def observed(*args, **kwargs):
            out = func(*args, **kwargs)
            setattr(self, name, out.copy())
            return out
        return observed

    @contextlib.contextmanager
    def attached(self):
        wrappers = [
            (bt, "assign_building_types", self._typing),
            (bt, "recover_mfh", self._recovery),
            (hm, "match_cell_arrays", self._matching),
            (hc, "assign_homes_typed", self._placement),
            (hr, "read_grid", lambda func: self._keep("grid", func)),
            (hr, "_plan_moves", lambda func: self._keep("moves", func)),
        ]
        originals = [(module, name, getattr(module, name)) for module, name, _ in wrappers]
        try:
            for module, name, wrap in wrappers:
                setattr(module, name, wrap(getattr(module, name)))
            yield self
        finally:
            for module, name, original in originals:
                setattr(module, name, original)

    def building_cells(self):
        """Final type, dwellings and households of every building in every matched cell."""
        typing, slots, homes = [], [], []
        n_recovered = n_not_recovered = 0
        for cell, seen in self.cells.items():
            typed = seen["typed"]
            # recover_mfh proposes a block only where no footprint was an MFH, so MFH dwellings in the
            # final slots show that home_cell used the proposal.
            used = seen["revised"] is not None and seen["slots"].btype.eq("mfh").any()
            n_recovered += int(used)
            n_not_recovered += int(seen["revised"] is not None and not used)
            final = seen["revised"] if used else typed
            require(final.building_id.reset_index(drop=True).equals(typed.building_id.reset_index(drop=True)),
                    "building order after recovery")
            typing.append(final.assign(btype_census=typed.btype.to_numpy(), **{CELL: cell}))
            slots.append(seen["slots"].assign(**{CELL: cell}))
            homes.append(seen["homes"].assign(**{CELL: cell}))
        keys = [CELL, "building_id"]
        table = pd.concat(typing, ignore_index=True)
        table["recovered_mfh"] = table.btype.ne(table.btype_census)
        require(not table.duplicated(keys).any(), "a building is typed once per cell")
        slots, homes = pd.concat(slots, ignore_index=True), pd.concat(homes, ignore_index=True)
        labelled = slots.merge(table[[*keys, "btype"]], on=keys, how="left", suffixes=("", "_table"))
        require(labelled.btype.eq(labelled.btype_table).all(), "slot types agree with the building types")
        table = table.merge(slots.groupby(keys).size().rename("dwellings").reset_index(), on=keys, how="left")
        table = table.merge(homes.groupby(keys).size().rename("households").reset_index(), on=keys, how="left")
        table[["dwellings", "households"]] = table[["dwellings", "households"]].fillna(0).astype("int64")
        require(table.dwellings.sum() == len(slots), "all dwellings belong to a known building")
        require(table.households.sum() == len(homes), "all matched households live in a known building")
        require(n_recovered == self.report.n_recovered_mfh == int(table.recovered_mfh.sum()),
                "recovered blocks as reported")
        require(n_not_recovered == self.report.n_mfh_other_municipality, "blocks left out as reported")
        require(sum(seen["matches"] for seen in self.cells.values())
                == round(self.report.type_match_rate * self.report.n_households), "matches per cell as reported")
        return table


# ---------------------------------------------------------------------------
# Result tables
# ---------------------------------------------------------------------------

def household_table(persons, observer, building_cells, final):
    """One row per household: wish, first building, final home. Runs the household checks."""
    first, report = observer.first_homes, observer.report
    roster = persons.drop_duplicates("household_id").set_index("household_id")
    size = persons.household_id.value_counts()
    require(len(first) == len(roster) == report.n_households and first.household_id.is_unique
            and first.household_id.isin(roster.index).all(), "every household is placed once")
    require(first.household_id.equals(final.household_id) and first.commune_id.equals(final.commune_id),
            "household order after the moves")
    out = first[["household_id", "commune_id"]].copy()
    for column in (CELL, "building_type_3class", "building_type_imputed", "household_size"):
        out[column] = out.household_id.map(roster[column])
    out["persons"] = out.household_id.map(size).astype("int64")
    wanted = out.building_type_3class.map(hc._BTYPE_MAP)
    require(int(wanted.isna().sum()) == report.n_btype_defaulted, "households without a known building type")
    out["wanted_btype"] = wanted.fillna("efh_zfh")  # as assign_homes_typed
    out["first_building_id"] = first.home_location_id.astype("Int64")

    out["has_building_in_cell"] = out[CELL].isin(observer.cells)
    require(int((~out.has_building_in_cell).sum()) == report.n_zero_building_cells, "households without a building")
    types = building_cells.astype({"building_id": "Int64"})[[CELL, "building_id", "btype"]]
    pairs = out[[CELL, "first_building_id"]].rename(columns={"first_building_id": "building_id"})
    out["first_btype"] = pairs.merge(types, on=[CELL, "building_id"], how="left", validate="m:1").btype.to_numpy()
    require(out.loc[out.has_building_in_cell, "first_btype"].notna().all()
            and out.loc[~out.has_building_in_cell, "first_btype"].isna().all(), "assigned building known in its cell")
    out["type_matched"] = out.first_btype.eq(out.wanted_btype)
    require(out.type_matched.sum() / len(out) == report.type_match_rate, "own match count equals type_match_rate")

    out["moved"] = out.index.isin(observer.moves.index)
    preferred = out[CELL].astype(object)
    out["first_point_cell"] = hr._point_cells(first, preferred)
    preferred = preferred.copy()
    preferred.loc[observer.moves.index] = observer.moves
    out["final_cell"] = hr._point_cells(final, preferred)
    require(out.loc[observer.moves.index, "final_cell"].equals(observer.moves.rename("final_cell")),
            "moved households are in their target cell")
    kept = ~out.moved
    require(final.home_location_id[kept].astype("Int64").equals(out.first_building_id[kept])
            and (final.geometry[kept].to_wkb() == first.geometry[kept].to_wkb()).all(), "other households stay")
    out["final_building_id"] = final.home_location_id.astype("Int64")
    out["first_x_m"], out["first_y_m"] = first.geometry.x, first.geometry.y
    out["final_x_m"], out["final_y_m"] = final.geometry.x, final.geometry.y
    return out


def building_table(buildings, building_cells, households, dwelling_table):
    """One row per building with the dwellings of both stages."""
    out = pd.DataFrame(buildings[["building_id", "commune_id", "area_m2", "height_m"]]).reset_index(drop=True)
    centroid = buildings.geometry.to_crs(hc.ZENSUS_CRS)
    out["centroid_cell"] = [hc.building_cell_id(north_m=p.y, east_m=p.x) for p in centroid]
    known = out.building_id
    for name in ("first_building_id", "final_building_id"):
        require(households[name].dropna().isin(known).all(), f"{name} in the building registry")
    require(building_cells.building_id.isin(known).all(), "typed buildings in the building registry")
    keys = pd.MultiIndex.from_frame(out[["centroid_cell", "building_id"]])
    own = building_cells.set_index([CELL, "building_id"])
    # Empty where the building's own cell has no household: the placement never typed it.
    out["btype"] = own.btype.reindex(keys).to_numpy()
    out["recovered_mfh"] = own.recovered_mfh.reindex(keys).eq(True).to_numpy()
    out["placement_dwellings"] = known.map(building_cells.groupby("building_id").dwellings.sum()).fillna(0)
    for name, column in (("first_building_id", "households_first"), ("final_building_id", "households_final")):
        out[column] = known.map(households[name].value_counts()).fillna(0).astype("int64")
    require(dwelling_table.building_id.is_unique and set(dwelling_table.building_id) == set(known),
            "dwelling table covers every building")
    dwellings = dwelling_table.set_index("building_id")
    out["dwelling_slots"] = known.map(dwellings.dwelling_slots)
    out["slot_basis"] = known.map(dwellings.slot_basis)
    return out


def cell_table(cell_file, households, buildings, grid):
    """Census counts used by this variant, with households and persons per cell."""
    centroid = buildings.centroid_cell.value_counts()
    ids = pd.Index(sorted({*households[CELL], *households.final_cell, *centroid.index, *grid.index}))
    signals = cbs.cell_signals(hc.load_home_signal_cells(cell_file.path, ids)).drop(columns="size_hist")
    require(signals[CELL].is_unique, "one census row per cell")
    totals = cell_file.totals(ids)
    signals = signals.set_index(CELL)
    out = pd.DataFrame(index=pd.Index(ids, name=CELL))
    out["has_census_row"] = out.index.isin(signals.index)
    out = out.join(signals)
    out["building_type_sum"] = out[[f"geb_{kind}" for kind in cbs.THREE_CLASSES]].sum(axis=1, min_count=1)
    out["building_total_published"] = totals[TOTAL_PUBLISHED].reindex(out.index)
    out["building_total_adjusted"] = (
        totals[TOTAL_ADJUSTED].reindex(out.index) if TOTAL_ADJUSTED in totals else np.nan)
    out["n_registry_buildings"] = centroid.reindex(out.index, fill_value=0)
    out["census_persons_adjusted"] = grid["pop"].reindex(out.index)
    out["census_commune_id"] = grid.ars.astype(object).reindex(out.index)
    by_cell = households.groupby(CELL)
    out["households"] = by_cell.size().reindex(out.index, fill_value=0)
    out["households_matched"] = by_cell.type_matched.sum().reindex(out.index, fill_value=0)
    for column, name in ((CELL, "persons_census_cell"), ("first_point_cell", "persons_first"),
                         ("final_cell", "persons_final")):
        out[name] = households.groupby(column).persons.sum().reindex(out.index, fill_value=0)
        require(out[name].sum() == households.persons.sum(), f"{name} adds up to the roster")
    return out.reset_index()


def check_person_errors(cells, residuals):
    """Recount the absolute person errors of the residual report from the household table."""
    if "error_100m_after" not in residuals:
        logger.warning("[replay] no residual move, person errors not reported by the stage")
        return
    parent = cells[CELL].map(derive_1km_parent_id)
    for name, suffix in (("persons_first", "before"), ("persons_final", "after")):
        error = cells[name] - cells.census_persons_adjusted.fillna(0)
        for size, value in (("100m", error.abs().sum()), ("1km", error.groupby(parent).sum().abs().sum())):
            require(np.isclose(value, residuals[f"error_{size}_{suffix}"], rtol=0, atol=1e-4),
                    f"person error {size} {suffix}: {value} against the report")


def summarize(households, buildings, cells):
    """Sums and shares only. No household row leaves the server."""
    def match(rows):
        return {"households": int(len(rows)), "matched": int(rows.type_matched.sum()),
                "share": float(rows.type_matched.mean()) if len(rows) else None}

    city = households.commune_id.astype(str).str.startswith(CITY_PREFIX)
    by_cell = cells.set_index(CELL)
    group = households[CELL].map(cell_classes(by_cell.building_total_published, by_cell.building_type_sum))
    return {
        "all": match(households),
        "wanted_btype": {k: match(v) for k, v in households.groupby("wanted_btype")},
        "area": {"city": match(households[city]), "surroundings": match(households[~city])},
        "building_types_in_this_cell_file": {k: match(v) for k, v in households.groupby(group)},
        "persons": int(households.persons.sum()),
        "households_moved": int(households.moved.sum()),
        "persons_moved": int(households.persons[households.moved].sum()),
        "buildings_by_btype": {k: int(v) for k, v in buildings.btype.fillna("not_typed").value_counts().items()},
        "placement_dwellings": float(buildings.placement_dwellings.sum()),
        "dwelling_slots": float(buildings.dwelling_slots.sum()),
    }


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def parse_arguments():
    parser = argparse.ArgumentParser(description="Replay the home placement with a chosen census cell file.")
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument("--cells-today", type=Path, help="production 100 m cell file")
    parser.add_argument("--cells-new", type=Path, help="100 m cell file with harmonized building types")
    parser.add_argument("--archive", required=True, type=Path, help="folder of the archived production run")
    parser.add_argument("--out", required=True, type=Path, help="new or empty folder for the results")
    parser.add_argument("--only-communes", nargs="+", default=[], metavar="ARS",
                        help="test run with the households of these municipalities (12-digit keys) only")
    parser.add_argument("--memory-limit-gib", type=float, default=30.0,
                        help="stop when this process and its children use more (GiB, default: 30)")
    args = parser.parse_args()
    if args.variant != "new" and args.cells_today is None:
        parser.error(f"--variant {args.variant} needs --cells-today")
    if args.variant != "today" and args.cells_new is None:
        parser.error(f"--variant {args.variant} needs --cells-new")
    return args


def main():
    args = parse_arguments()
    started = time.time()
    os.umask(0o077)
    args.out.mkdir(parents=True, exist_ok=True)
    require(not any(args.out.iterdir()), f"{args.out} is not empty")
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    memory = MemoryGuard(args.memory_limit_gib)

    code_root = Path(hc.__file__).resolve().parents[3]
    commit, _ = verify_source(code_root)
    logger.info("[replay] variant %s, code %s in %s", args.variant, commit, code_root)
    paths = input_paths(args.archive)
    used_cells = {"cells": args.cells_today if args.variant == "today" else args.cells_new}
    if args.variant in MIXED_VARIANTS:
        used_cells["cells_today"] = args.cells_today
    inputs = {name: {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
              for name, path in {**paths, **used_cells}.items()}
    require(inputs["braunschweig.data.alkis"]["sha256"] == EXPECTED_ALKIS_SHA256, "ALKIS file as documented")
    logger.info("[replay] inputs hashed after %.0f s", time.time() - started)

    cell_file = CellFile(args.variant, args.cells_today, args.cells_new)
    settings = dict(yaml.safe_load((code_root / "configs" / "base_bs.yml").read_text(encoding="utf-8"))["config"])
    settings.update({"sampling_rate": 1.0, hc.KEY_CELLS_100M: str(cell_file.path)})
    stages = load_stages(paths, args.only_communes)
    persons = stages["synthesis.population.sampled"]
    household_cell = persons.drop_duplicates("household_id").set_index("household_id")[CELL].to_dict()
    require(args.only_communes or len(household_cell) == EXPECTED_HOUSEHOLDS, "households of the archived roster")
    context = ReplayContext(settings, stages, args.out)

    production_loader = hc.load_home_signal_cells

    def load_variant_cells(path, cell_ids):
        return cell_file.adjust(production_loader(path, cell_ids))

    observer = Observer(household_cell)
    try:
        if args.variant in MIXED_VARIANTS:
            hc.load_home_signal_cells = load_variant_cells
        with observer.attached():
            final = context.run(hc)
        logger.info("[replay] homes placed after %.0f s", time.time() - started)
        for key, value in REQUIRED_SETTINGS.items():
            require(context.used[key] == value, f"setting {key} is {context.used[key]!r}, expected {value!r}")
        dwelling_table = context.run(ds)
        logger.info("[replay] dwellings counted after %.0f s", time.time() - started)

        building_cells = observer.building_cells()
        households = household_table(persons, observer, building_cells, final)
        buildings = building_table(stages["braunschweig.data.buildings"], building_cells, households, dwelling_table)
        cells = cell_table(cell_file, households, buildings, observer.grid)
    finally:
        hc.load_home_signal_cells = production_loader
    residuals = json.loads((args.out / "home_cell_report.json").read_text(encoding="utf-8"))["residuals"]
    require(residuals["households"] == int(households.moved.sum())
            and residuals["persons"] == int(households.persons[households.moved].sum()), "moves as reported")
    check_person_errors(cells, residuals)

    centroid = buildings.set_index("building_id").centroid_cell
    building_cells["is_centroid_cell"] = building_cells.building_id.map(centroid).eq(building_cells[CELL])
    for name, table in (("households", households), ("building_cells", building_cells),
                        ("buildings", buildings), ("cells", cells)):
        table.to_parquet(args.out / f"{name}.parquet", index=False)
    # Imports inside the stages are covered as well.
    commit, sources = verify_source(code_root)
    manifest = {
        "variant": args.variant, "test_municipalities": args.only_communes, "code_commit": commit,
        "source_blobs": sources, "script_sha256": sha256(__file__), "inputs": inputs,
        "settings": context.used, "command": sys.argv,
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                        "geopandas": gpd.__version__, "host": platform.node()},
        "cells_changed_in_memory": len(cell_file.changed),
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(started)),
        "runtime_s": round(time.time() - started, 1),
        "peak_memory_gib": round(memory.peak_gib, 2), "memory_limit_gib": args.memory_limit_gib,
        "summary": summarize(households, buildings, cells),
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    logger.info("[replay] summary %s", json.dumps(manifest["summary"]))
    logger.info("[replay] all checks passed, %.0f s, %.2f GiB", manifest["runtime_s"], manifest["peak_memory_gib"])


if __name__ == "__main__":
    main()
