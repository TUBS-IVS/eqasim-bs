"""Measure one full run of the PopulationSim population against fixed yardsticks (issue #938). Sums only, no records of persons.

    python -B measure_run.py RUN_DIR COMMON_TARGETS OWN_TARGETS CELLS_100M PUBLISHED OFFICIAL OUT_DIR ARM [--all-cells]

Run from an eqasim-bs checkout (PYTHONPATH=.). Reads trusted files of these runs only.
RUN_DIR         run folder of scripts/isolated_run.py, finished up to braunschweig.synthesis.locations.home_cell
COMMON_TARGETS  unrounded 100 m targets of run a (export_exact_targets.py), the yardstick of rules 6, 7 and 11 in every run
OWN_TARGETS     the same table of the run itself (rule 12, reported household sizes)
CELLS_100M      cell file of the runs; residents, residents of homes, households and municipality of the 43,598 modelled cells
PUBLISHED       fixed table of these cells with the published census values, the masks of the cell yardstick and the 60 solver areas
OFFICIAL        official_65plus_by_county.csv (official_65plus.py)

Writes to OUT_DIR
by_area_ARM.csv          measure, area (one of the 60 solver areas), error, reference: rules 6 to 14 and 16
older_by_county_ARM.csv  persons from 65 per county and the official number: rule 15
checks_ARM.json          counts of rules 1 to 5, and everything that was missing, filled or left out
reported_ARM.csv         same columns as by_area; plain counts have the reference 0; not judged
donors_ARM.csv           table of braunschweig.analysis.popsim_batch_diagnostics.donor_fit; not judged

A value of a measure is the summed error over the summed reference. The private residents are computed here from the cell file and
not taken from the code of the switch, so that this script also checks that code. --all-cells adds the measures of rules 6, 7
and 12 over all cells, for the comparison with recorded runs; limits.py refuses such a table.
"""
import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from braunschweig.analysis.popsim_batch_diagnostics import donor_fit
from braunschweig.analysis.popsim_validation import cell_yardstick as cy
from braunschweig.popsim.batch import COMPLETION_MARKER
from braunschweig.popsim.control_groups import CONTROL_GROUPS, evaluate_expression
from braunschweig.popsim.prepared_cells import clean_col_name
from braunschweig.popsim.stage import solver_path_gate
from surroundings_columns import PLAIN_TENURE, fold_exact, fold_tenure  # beside this script

WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
AREAS, CELLS = 60, 43598  # solver areas and modelled 100 m cells of the region
KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
HOUSEHOLDS = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m_Gitter_adj"
SIZES = [clean_col_name(c) for c in cy.SIZE_TARGET_COLUMNS]
OBSERVED = [f"observed_size_{i}" for i in range(1, 7)]
EMPLOYED = {f"EMPLOYED_{band}_agg": f"employed_{band}" for band in ("16_29", "30_39", "40_49", "50_59", "60plus")}
AGE_BANDS = [f"AGE_{band}_agg" for band in ("0_9", "10_14", "15_17", "18_19", "20_29", "30_39", "40_49", "50_59", "60_69", "70_79", "80_plus")]


def need(condition, message):
    """Stop with a message; unlike assert it also works under python -O."""
    if not condition:
        raise SystemExit(f"measure_run: STOP: {message}")


def one_file(folder, pattern):
    paths = list(Path(folder).glob(pattern))
    need(len(paths) == 1, f"expected exactly one {pattern} in {folder}, found {len(paths)}")
    return paths[0]


def load(run_dir, stage):
    with one_file(Path(run_dir) / "cache", stage + "__*.p").open("rb") as handle:
        return pickle.load(handle)


def both_sexes(frame):
    names = [re.sub(r"^[MF]_(?=AGE_)", "", re.sub(r"^EMPLOYED_[MF]_", "EMPLOYED_", n)) for n in frame.columns]
    return frame.T.groupby(np.array(names)).sum().T


def read_cells(cells_path, published_path):
    """The 43,598 modelled cells with their published values, solver area, municipality and private residents."""
    cells = pd.read_parquet(published_path)
    need(len(cells) == CELLS and cells.index.is_unique and cells.m1_mask.sum() == 37877 and cells.m2_mask.sum() == 10770
         and (cells.v8_rawh > 0).sum() == 38327 and cells.batch_id.nunique() == AREAS, "the table of published values is another one")
    raw = {clean_col_name(n): n for n in pq.ParquetFile(cells_path).schema_arrow.names}
    wanted = {"GITTER_ID_100m": "cell", "POP_TOTAL_100m_adj": "residents", "Pers_ausserhalb_HH_100m_Gitter": "outside",
              HOUSEHOLDS: "households", "RegionalSchlussel_ARS": "ars"}
    need(set(wanted) <= set(raw), f"the cell file lacks {sorted(set(wanted) - set(raw))}")
    grid = pq.read_table(cells_path, columns=[raw[n] for n in wanted]).to_pandas()
    grid = grid.rename(columns={raw[n]: name for n, name in wanted.items()})
    grid["ars"] = grid.ars.astype(str).str.zfill(12)
    grid = grid[grid.ars.str[:5].isin(KREISE)].set_index("cell")
    need(grid.index.is_unique and cells.index.isin(grid.index).all(), "a modelled cell is missing or doubled in the cell file")
    left_out = grid[~grid.index.isin(cells.index)]
    grid = grid.reindex(cells.index)
    need(np.isfinite(grid[["residents", "outside"]].to_numpy(float)).all() and (grid[["residents", "outside"]] >= 0).all().all(),
         "missing or negative residents in the cell file")
    # A cell can publish more residents of homes than residents; then nobody lives there privately.
    limited = np.minimum(grid.outside, grid.residents)
    notes = {"cells_of_the_counties_that_are_not_modelled": len(left_out), "residents_of_these_cells": float(left_out.residents.sum()),
             "cells_without_a_household_total_read_as_0": int(grid.households.isna().sum()),
             "cells_with_more_residents_of_homes_than_residents": int((grid.outside > grid.residents).sum())}
    cells = cells.assign(ars=grid.ars, private=grid.residents - limited, homes=grid.outside > 0, occupied=grid.households.fillna(0) > 0)
    need(cells.ars.str[:5].eq(cells.kreis.astype(str)).all(), "county of the cell file and of the published table differ")
    # A blank size class of a cell with published households is a published zero (rule of compare_cell_files.py).
    counted = cells.v8_rawh > 0
    cells.loc[counted, OBSERVED] = cells.loc[counted, OBSERVED].fillna(0)
    return cells, notes


def read_targets(path, cells, notes, name):
    """Unrounded targets of a run: sexes and surroundings added up, in the order of the cells."""
    table = pd.read_parquet(path).set_index("ZENSUS100m", verify_integrity=True)
    need(set(table.index) == set(cells.index), f"the {name} targets do not cover the modelled cells")
    age = [c for c in table.columns if re.sub(r"^[MF]_", "", c) in AGE_BANDS]
    employed = [c for c in table.columns if c.startswith("EMPLOYED_")]
    table = fold_exact(table.reindex(cells.index))[[*age, *employed, *PLAIN_TENURE, *SIZES]]
    need(len(age) == 22 and len(employed) == 10, f"{len(age)} age and {len(employed)} employment columns in the {name} targets")
    notes[f"missing_values_in_the_{name}_targets"] = int(table.isna().sum().sum())
    need(notes[f"missing_values_in_the_{name}_targets"] == 0, f"missing values in the {name} targets")
    table = both_sexes(table.astype(float))
    need(set(AGE_BANDS) | set(EMPLOYED) <= set(table.columns), f"unknown age or employment bands in the {name} targets")
    return table


class Solver:
    """The solved batches of a run: controls, rounded targets and households before the household swap."""

    def __init__(self, run_dir):
        self.work = Path(run_dir) / WORK
        self.batches = sorted(self.work.glob("batch_*"))
        need(self.batches, f"no batch folder in {self.work}")
        self.controls = pd.read_csv(self.batches[0] / "configs/controls.csv")
        self.walk = pd.concat([pd.read_csv(b / "data/geo_cross_walk.csv", dtype=str).assign(area=b.name) for b in self.batches])
        self.walk = self.walk.set_index("ZENSUS100m", verify_integrity=True)
        self.walk["KREIS"] = self.walk.KREIS.str.zfill(5)
        parts = []
        for table, name in (("households", "seed_households.csv"), ("persons", "seed_persons.csv")):
            seed = pd.read_csv(self.batches[0] / "data" / name, low_memory=False)
            wanted = self.controls[self.controls.seed_table == table]
            hits = pd.DataFrame({c.control_field: evaluate_expression(c.expression, seed).astype(float) for c in wanted.itertuples()})
            parts.append(hits.groupby(seed.H_ID.to_numpy()).sum())
        self.hits = parts[0].join(parts[1])
        self.households_without_persons_in_the_seed = int(self.hits.isna().any(axis=1).sum())
        self.hits = self.hits.fillna(0)

    def fields(self, block):
        return self.controls[self.controls.geography == block].control_field.tolist()

    def targets(self, block):
        """Rounded targets by (area, zone); a missing value would read as "nobody wanted" and stops the script."""
        parts = []
        for batch in self.batches:
            table = pd.read_csv(batch / f"data/control_totals_{block}.csv", dtype={block: str}).set_index(block)
            zones = pd.read_csv(batch / "data/geo_cross_walk.csv", dtype=str)[block].unique()
            need(table.index.is_unique and set(zones) == set(table.index), f"{batch.name}: zones of {block} without targets, or doubled")
            table = table[self.fields(block)]
            need(table.notna().all().all(), f"{batch.name}: missing {block} targets")
            table.index = pd.MultiIndex.from_product([[batch.name], table.index.str.zfill(5)])
            parts.append(table)
        return pd.concat(parts)

    def households(self):
        """One row per solved household before the swap (area, KREIS, ZENSUS1km, ZENSUS100m, H_ID) and the number of persons."""
        parts, persons = [], 0
        for batch in self.batches:
            table = pd.read_csv(batch / "output/synthetic_households.csv", usecols=["household_id", "KREIS", "ZENSUS1km", "ZENSUS100m", "H_ID"])
            members = pd.read_csv(batch / "output/synthetic_persons.csv", usecols=["household_id"]).household_id
            need(table.household_id.is_unique and set(members) == set(table.household_id), f"{batch.name}: households and persons do not fit")
            persons += len(members)
            parts.append(table.assign(area=batch.name, KREIS=table.KREIS.astype(str).str.zfill(5)))
        return pd.concat(parts, ignore_index=True), persons

    def counts(self, households, fields, by):
        """Realised counts of the controls: every household counts what its donor counts."""
        need(households.H_ID.isin(self.hits.index).all(), "a household has a donor that is not in the seed")
        rows = self.hits.loc[households.H_ID, fields]
        return rows.groupby([households[c].to_numpy() for c in by]).sum()


def without_suffix(table, block):
    return table.rename(columns=lambda c: c.removesuffix(f"_{block}"))


def family_of(field):
    names = [g.name for g in CONTROL_GROUPS if re.search(g.target_pattern, field)]
    need(len(names) == 1, f"county control {field} belongs to the groups {names}")
    return names[0]


def kreis_measures(solver, before):
    """Rule 13: county controls of the solved batches before the swap, error and target sum per area and control group."""
    target = solver.targets("KREIS")
    actual = solver.counts(before, solver.fields("KREIS"), ["area", "KREIS"])
    need(actual.index.isin(target.index).all(), "households in a county without targets")
    error = (actual.reindex(target.index).fillna(0) - target).abs()
    families = np.array([family_of(c) for c in target.columns])
    rows = []
    for family in sorted(set(families)):
        chosen = families == family
        table = pd.DataFrame({"error": error.loc[:, chosen].sum(axis=1), "reference": target.loc[:, chosen].sum(axis=1)})
        table = table.groupby(level=0).sum().rename_axis("area").reset_index()
        rows.append(table.assign(measure=f"kreis_{family}"))
    return pd.concat(rows)


class Table:
    """Collects error and reference per cell and adds them up over the 60 solver areas."""

    def __init__(self, area):
        self.area, self.rows = area, []

    def add(self, measure, error, reference, where=None):
        error, reference = (np.broadcast_to(np.asarray(v, float), len(self.area)) for v in (error, reference))
        where = np.ones(len(self.area), bool) if where is None else np.asarray(where, bool)
        need(np.isfinite(error[where]).all() and np.isfinite(reference[where]).all(), f"{measure}: missing values in the cells used")
        table = pd.DataFrame({"error": np.where(where, error, 0), "reference": np.where(where, reference, 0)}).groupby(self.area.to_numpy()).sum()
        self.rows.append(table.rename_axis("area").reset_index().assign(measure=measure))

    def frame(self):
        return pd.concat(self.rows)[["measure", "area", "error", "reference"]]


def published_measures(table, prefix, sizes, persons, age_sum, cells, notes):
    """Rules 8, 9 and 10 (prefix "" after PopulationSim, "home_" at the home address)."""
    households = sizes.sum(axis=1)
    inhabited = persons > 0
    # Mean age: numerator of cell_yardstick._m1. The offset is one number for the whole region, the error is split by area.
    mask = cells.m1_mask.to_numpy(bool) & inhabited
    weight, observed = cells.v8_rawp.to_numpy(float), cells.observed_mean_age.to_numpy(float)
    age = np.divide(age_sum, persons, out=np.zeros(len(cells)), where=inhabited) + 0.5
    offset = np.average((observed - age)[mask], weights=weight[mask])
    error = weight * np.abs(observed - age - offset)
    table.add(prefix + "mean_age", error, weight, mask)
    need(np.isclose(error[mask].sum() / weight[mask].sum(), cy._m1(age[mask], observed[mask], weight[mask])[0], rtol=1e-12), "mean age differs from _m1")
    notes[prefix + "mean_age_cells_without_a_person"] = int((cells.m1_mask & ~inhabited).sum())
    # Persons per household: numerator of cell_yardstick._m2.
    mask = cells.m2_mask.to_numpy(bool) & inhabited
    weight, observed = cells.v8_rawh.to_numpy(float), cells.v8_mean.to_numpy(float)
    size = np.divide(persons, households, out=np.zeros(len(cells)), where=households > 0)
    error = weight * np.abs(size - observed)
    table.add(prefix + "persons_per_household", error, weight * observed, mask)
    need(np.isclose(100 * error[mask].sum() / (weight * observed)[mask].sum(), cy._m2(size[mask], observed[mask], weight[mask]), rtol=1e-12), "size differs from _m2")
    notes[prefix + "persons_per_household_cells_without_a_person"] = int((cells.m2_mask & ~inhabited).sum())
    observed = cells[OBSERVED].to_numpy(float)
    table.add(prefix + "sizes_published", np.abs(sizes - observed).sum(axis=1), observed.sum(axis=1), cells.v8_rawh > 0)


def cell_measures(solver, population, cells, common, own, notes, all_cells):
    """Rules 6 to 12 and the reported sizes, from the population after swap and income balance.

    ``population``: one row per household with area, KREIS, ZENSUS1km, ZENSUS100m, H_ID, persons and age_sum.
    """
    table, reported = Table(cells.batch_id), Table(cells.batch_id)
    need(population.ZENSUS100m.isin(cells.index).all(), "households in a cell that is not modelled")
    counts = without_suffix(solver.counts(population, solver.fields("ZENSUS100m"), ["ZENSUS100m"]), "ZENSUS100m")
    counts = both_sexes(fold_tenure(counts.reindex(cells.index).fillna(0)))
    size, persons, age_sum = by_cell(population, population.ZENSUS100m, cells)
    # Members a control does not count would look like missing persons or households of the population.
    notes["persons_in_no_age_band"] = int(persons.sum() - counts[AGE_BANDS].to_numpy().sum())
    notes["households_in_no_tenure_control"] = int(len(population) - counts[list(PLAIN_TENURE)].to_numpy().sum())
    need(notes["persons_in_no_age_band"] == 0, "persons and age controls do not add up")
    for suffix, where in (("_no_homes", ~cells.homes), *((("_all_cells", None),) if all_cells else ())):
        target = common[AGE_BANDS].to_numpy()
        table.add("age" + suffix, np.abs(counts[AGE_BANDS].to_numpy() - target).sum(axis=1), target.sum(axis=1), where)
        table.add("persons" + suffix, np.abs(persons - target.sum(axis=1)), target.sum(axis=1), where)
        target, actual = own[list(EMPLOYED)], counts[list(EMPLOYED)]
        table.add("employed" + suffix, (actual - target).abs().sum(axis=1), target.sum(axis=1), where)
        for column, name in EMPLOYED.items():
            table.add(name + suffix, (actual[column] - target[column]).abs(), target[column], where)
    published_measures(table, "", size, persons, age_sum, cells, notes)
    target = common[list(PLAIN_TENURE)]
    table.add("tenure", (counts[list(PLAIN_TENURE)] - target).abs().sum(axis=1), target.sum(axis=1))
    target = own[SIZES].to_numpy()
    reported.add("sizes_own_targets", np.abs(size - target).sum(axis=1), target.sum(axis=1))
    for i in range(6):
        reported.add(f"households_of_size_{i + 1}{'_and_more' if i == 5 else ''}", size[:, i], 0)
    mixed = cells.homes & cells.occupied
    reported.add("cells_with_homes_and_households_persons", np.abs(persons - cells.private), cells.private, mixed)
    reported.add("cells_with_homes_and_households_sizes_own_targets", np.abs(size - target).sum(axis=1), target.sum(axis=1), mixed)
    notes["cells_with_homes_and_households"] = int(mixed.sum())
    return table, reported


def by_cell(population, cell, cells):
    """Households by six sizes, persons and the sum of ages in every modelled cell."""
    inside = cell.isin(cells.index).to_numpy()
    where = cells.index.get_indexer(cell[inside])
    size = np.zeros((len(cells), 6))
    np.add.at(size, (where, population.persons[inside].clip(upper=6).to_numpy() - 1), 1)
    return (size, *(np.bincount(where, population[c][inside], len(cells)) for c in ("persons", "age_sum")))


def solver_checks(solver, cells):
    """Rule 1: areas solved, and parents or zones whose whole numbers did not come from the regular solution."""
    records = solver_path_gate.read_records(solver.work)
    paths, calls = solver_path_gate.summarize_solver_paths(records), solver_path_gate.summarize_call_totals(records)
    names = set(cells.batch_id)
    solved = {b.name for b in solver.batches if (b / COMPLETION_MARKER).is_file()} & set(records.batch)
    area = solver.walk.area.reindex(cells.index)
    need(set(solver.walk.index) == set(cells.index), "the batches do not hold the modelled cells")
    return {
        "areas_solved": len(solved & names), "areas_unknown": len({b.name for b in solver.batches} - names),
        "cells_in_another_area_than_the_published_table": int((area != cells.batch_id).sum()),
        "replacement_solutions": int(paths.non_simultaneous.sum() + paths.rounded_zones.sum() + calls[solver_path_gate.SINGLE_FAILED_OUTCOME]),
        "replacement_detail": {"parents": int(paths.parents.sum()), "parents_not_solved_as_one": int(paths.non_simultaneous.sum()),
                               "zones_rounded_alone": int(paths.rounded_zones.sum()), "single_calls_rounded": calls[solver_path_gate.SINGLE_FAILED_OUTCOME],
                               "parents_solved_at_second_attempt": int(paths.retry_simultaneous.sum()), "calls_not_solved": calls["not_solved_calls"]}}


def fallbacks_of_the_run(run_dir):
    """What the stages of the run logged themselves: {tag: [items on the fallback, all items]}, the last line of each tag, and the warnings."""
    logs = sorted((Path(run_dir) / "logs").glob("run_*.log"))
    need(logs, "the run has no log")
    text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in logs)
    found = re.findall(r"\[([\w.]+)\][^\n]*?primary (\d+)/(\d+) \([\d.]+%\), fallback (\d+)", text)
    return {"logs": len(logs), "warnings": len(re.findall(r"\bWARNING\b", text)),
            "rates": {tag: [int(used), int(total)] for tag, _, total, used in found if int(used)}}


def swap_checks(solver, before, population):
    """Rule 4: sums of the 100 m controls before (batch output) and after the swap, per 1 km square and per county."""
    fields, result = solver.fields("ZENSUS100m"), {}
    for name, by in (("square", ["area", "KREIS", "ZENSUS1km"]), ("county", ["KREIS"])):
        one, two = (solver.counts(t, fields, by) for t in (before, population))
        one, two = one.align(two, join="outer", axis=0, fill_value=0)
        gap = (one - two).abs().to_numpy()
        result[f"swap_{name}_sums_changed"] = float(gap.sum())
        result[f"swap_{name}_zones_changed"] = int((gap.max(axis=1) > 0).sum())
        result[f"swap_{name}_zones"] = len(one)
    return result


def lost_or_doubled(first, second):
    """Ids of two tables that do not pair one to one: missing on one side, or there more than once."""
    first, second = pd.Index(first), pd.Index(second)
    return int(len(first.symmetric_difference(second)) + first.duplicated().sum() + second.duplicated().sum())


def follow_households(run_dir, solved_households, solved_persons):
    """Rule 3: the same households and persons in solver output, stage output, sample and homes. Returns households, sexes and checks."""
    stage = load(run_dir, "braunschweig.popsim.stage")[["person_id", "household_id", "household_size", "age", "sex", "H_ID", "KREIS", "ZENSUS1km",
                                                       "ZENSUS100m", "source_batch", "commune_id"]]
    group = stage.groupby("household_id", sort=False)
    of_household = ["household_size", "H_ID", "KREIS", "ZENSUS1km", "ZENSUS100m", "source_batch", "commune_id"]
    households = group[of_household].first().assign(persons=group.size(), age_sum=group.age.sum())
    split = int((group[of_household].nunique(dropna=False) != 1).any(axis=1).sum())
    households["KREIS"] = households.KREIS.astype(str).str.zfill(5)
    sample = load(run_dir, "synthesis.population.sampled")[["census_person_id", "census_household_id", "person_id", "household_id", "commune_id"]]
    link = sample.drop_duplicates(["census_household_id", "household_id"])
    homes = load(run_dir, "braunschweig.synthesis.locations.home_cell")
    zones = load(run_dir, "data.spatial.municipalities")[["commune_id", "geometry"]]
    members = pd.DataFrame({"sample": sample.groupby("census_household_id").size(), "stage": households.persons})
    checks = {
        "households": len(households), "persons": len(stage),
        "households_lost_or_doubled": {
            "solver_to_stage": abs(len(households) - solved_households), "split_in_the_stage_output": split,
            "stage_to_sample": lost_or_doubled(households.index, link.census_household_id) + int(link.household_id.duplicated().sum()),
            "sample_to_homes": lost_or_doubled(link.household_id, homes.household_id),
            "without_a_home_point": int((homes.geometry.isna() | homes.geometry.is_empty).sum())},
        "persons_lost_or_doubled": {
            "solver_to_stage": abs(len(stage) - solved_persons), "stage_to_sample": lost_or_doubled(stage.person_id, sample.census_person_id),
            "doubled_in_the_sample": int(sample.person_id.duplicated().sum()),
            "households_with_another_size": int((households.persons != households.household_size).sum() + (members["sample"] != members["stage"]).sum())}}
    for name in ("households", "persons"):
        need(not any(checks[f"{name}_lost_or_doubled"].values()), f"{name} lost or doubled: {checks[f'{name}_lost_or_doubled']}")
    # From here on every household has one row in each table.
    link, homes = link.set_index("census_household_id").reindex(households.index), homes.set_index("household_id")
    homes = homes.reindex(link.household_id)
    points = homes.geometry.to_crs(zones.crs)
    town = zones.set_index("commune_id").geometry.reindex(households.commune_id)
    need(town.notna().all(), "a municipality of the population has no area")
    outside_m = town.reset_index(drop=True).distance(points.reset_index(drop=True), align=False)
    need(outside_m.notna().all(), "a home point has no distance to its municipality")
    checks["households_in_another_municipality"] = {
        "sample": int((link.commune_id.astype(str).to_numpy() != households.commune_id.astype(str).to_numpy()).sum()),
        "homes": int((homes.commune_id.astype(str).to_numpy() != households.commune_id.astype(str).to_numpy()).sum())}
    # The municipality column of the homes is handed on, not measured, so the home points are held against the area of the municipality. A
    # cell on the border belongs to one municipality and can hold buildings of the next one: ASSUMPTION, up to one cell width is no move.
    checks["households_in_another_municipality"]["home_points_more_than_100_m_outside"] = int((outside_m > 100).sum())
    checks["home_points_outside_the_municipality"] = {"households": int((outside_m > 0).sum()), "largest_distance_m": float(outside_m.max())}
    cell = cy.cell_of_homes(homes.reset_index()).cell.reindex(link.household_id.astype(str))
    households["home"] = cell.to_numpy()
    households["area"] = households.source_batch.map("batch_{:03d}".format)
    older = pd.crosstab(stage.household_id, [stage.sex.astype(str), np.where(stage.age >= 75, "75plus", np.where(stage.age >= 65, "65_74", "younger"))])
    need(set(older.columns.get_level_values(0)) == {"male", "female"}, "a person without male or female")
    for sex, name in (("female", "women"), ("male", "men")):
        households[f"{name}_75plus"] = older[(sex, "75plus")].reindex(households.index)
        households[f"{name}_65plus"] = households[f"{name}_75plus"] + older[(sex, "65_74")].reindex(households.index)
    return households, checks


def main(argv):
    all_cells = "--all-cells" in argv
    argv = [a for a in argv if a != "--all-cells"]
    need(len(argv) == 8, "eight arguments, see the head of the script")
    run_dir, common_path, own_path, cells_path, published_path, official_path, out, arm = argv
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    notes = {}
    cells, notes["cell_file"] = read_cells(cells_path, published_path)
    common, own = (read_targets(p, cells, notes, n) for p, n in ((common_path, "common"), (own_path, "own")))
    official = pd.read_csv(official_path, dtype={"county": str}).set_index("county", verify_integrity=True).persons_65plus
    need(sorted(official.index) == sorted(KREISE) and (official > 0).all(), "the official table does not hold the eight counties")

    # How far the common yardstick is from what run ARM was steered to, in the cells of rules 6 and 7.
    away = ~cells.homes.to_numpy()
    notes["persons_by_which_own_and_common_age_targets_differ_in_cells_without_homes"] = float(np.abs(own[AGE_BANDS] - common[AGE_BANDS]).to_numpy()[away].sum())
    notes["households_by_which_own_and_common_tenure_targets_differ"] = float(np.abs(own[list(PLAIN_TENURE)] - common[list(PLAIN_TENURE)]).to_numpy().sum())

    solver = Solver(run_dir)
    before, solved_persons = solver.households()
    checks = solver_checks(solver, cells)
    population, followed = follow_households(run_dir, len(before), solved_persons)
    checks.update(followed)
    need((population.area == solver.walk.area.reindex(population.ZENSUS100m).to_numpy()).all(), "a household left its solver area")
    need((population.commune_id.astype(str) == cells.ars.reindex(population.ZENSUS100m).to_numpy()).all(), "municipality of household and cell differ")

    # Rule 2: rounded targets of the run itself.
    rounded = without_suffix(solver.targets("ZENSUS100m"), "ZENSUS100m").droplevel(0).reindex(cells.index)
    households = population.ZENSUS100m.value_counts().reindex(cells.index, fill_value=0)
    checks["cells_with_another_number_of_households"] = int((households != rounded[HOUSEHOLDS]).sum())
    checks["persons_rounded_target"] = float(both_sexes(rounded)[AGE_BANDS].to_numpy().sum())
    checks.update(swap_checks(solver, before, population))

    table, reported = cell_measures(solver, population, cells, common, own, notes, all_cells)
    size, persons, age_sum = by_cell(population, population.home, cells)
    published_measures(table, "home_", size, persons, age_sum, cells, notes)
    table.add("home_persons_private", np.abs(persons - cells.private), cells.private)
    # Rule 5: cells that hold residents of homes and no private household.
    only_homes = cells.homes & ~cells.occupied
    checks["cells_with_homes_and_no_household"] = int(only_homes.sum())
    checks["persons_at_home_in_these_cells"] = int(persons[only_homes.to_numpy()].sum())
    elsewhere = ~population.home.isin(cells.index)
    notes["homes_outside_the_modelled_cells"] = {"households": int(elsewhere.sum()), "persons": int(population.persons[elsewhere].sum())}
    notes["fallbacks_logged_by_the_run"] = fallbacks_of_the_run(run_dir)
    notes["households_without_persons_in_the_seed"] = solver.households_without_persons_in_the_seed

    kreis = kreis_measures(solver, before)
    result = pd.concat([table.frame(), kreis])[["measure", "area", "error", "reference"]]
    for measure, areas in result.groupby("measure").area.nunique().items():
        need(areas == AREAS, f"{measure} covers {areas} of {AREAS} areas")
    result.to_csv(out / f"by_area_{arm}.csv", index=False)

    # Rule 15, counties and municipalities by the ARS of the cell.
    population["ars"] = cells.ars.reindex(population.ZENSUS100m).to_numpy()
    population["persons_65plus"] = population.women_65plus + population.men_65plus
    population["one_person"] = (population.persons == 1).astype(int)
    older = population.groupby(population.ars.str[:5]).persons_65plus.sum().rename_axis("county").reset_index()
    need(list(older.county) == sorted(KREISE), "persons from 65 do not cover the eight counties")
    older["official_65plus"] = older.county.map(official)
    older["difference"] = older.persons_65plus - older.official_65plus
    older.to_csv(out / f"older_by_county_{arm}.csv", index=False)

    where = cells.index.get_indexer(population.ZENSUS100m)
    for name in ("women_65plus", "women_75plus", "men_65plus", "men_75plus"):
        reported.add(name, np.bincount(where, population[name], len(cells)), 0)
    moved = population.home != population.ZENSUS100m
    reported.add("households_with_home_in_another_cell", np.bincount(where, moved, len(cells)), 0)
    reported.add("persons_with_home_in_another_cell", np.bincount(where, population.persons * moved, len(cells)), 0)
    towns = population.groupby("ars")[["persons", "persons_65plus", "one_person"]].sum()
    towns.columns = ["municipality_persons", "municipality_persons_65plus", "municipality_one_person_households"]
    towns = towns.reindex(sorted(cells.ars.unique()), fill_value=0).rename_axis("area").reset_index().melt("area", var_name="measure", value_name="error")
    stage = one_file(Path(run_dir) / "cache", "braunschweig.popsim.stage__*.p")
    donor_fit.main(["--stage-output", str(stage), "--batches", str(solver.work), "--cells-100m", cells_path, "--out", str(out / f"donors_{arm}.csv")])
    donors = pd.read_csv(out / f"donors_{arm}.csv").set_index("scope").loc["region"]
    region = pd.DataFrame([dict(measure="effective_donors", area="region", error=donors.effective_donors)])
    pd.concat([reported.frame(), towns, region]).fillna({"reference": 0})[["measure", "area", "error", "reference"]].to_csv(out / f"reported_{arm}.csv", index=False)
    (out / f"checks_{arm}.json").write_text(json.dumps({**checks, "notes": notes}, indent=1))

    print(json.dumps({**checks, "notes": notes}, indent=1))
    total = result.groupby("measure", sort=False)[["error", "reference"]].sum()
    print(total.assign(value=total.error / total.reference).to_string())
    print(older.to_string(index=False), "\nsum of the absolute differences", int(older.difference.abs().sum()))


if __name__ == "__main__":
    main(sys.argv[1:])
