"""Compare the two arms of the control run for issue 927 (aggregates only, no person records).

Copy of the script of the last control run (popsim-cell-file-v10-100pct-2026-12-30) with four changes:
1. An arm that controls tenure within the surroundings has four tenure columns; the two columns of each class are added up before
   the comparison with the exact owner and renter targets (surroundings_columns.py). Both arms are measured against the same
   unrounded targets.
2. The building-type controls are left out of the group comparison, because the arms count different things. Their deviation from
   the arm's own targets stays in control_errors.csv.
3. New group "tenure per km2": owners and renters summed per 1 km square before the comparison.
4. control_errors.csv names the family of each control, and control_coverage.csv says for every control of every arm where it is
   compared. A control that only one arm has and that no rule here explains stops the script.

Run from the eqasim-bs checkout of the new arm, with the experiment root as first argument:
    python -B evaluate_arms.py ROOT OUT_DIR PUBLISHED_CELLS_PARQUET ARM [ARM ...]
ROOT/exact_targets_ARM.parquet (export_exact_targets.py) holds the unrounded 100 m targets of the arm.
Each ARM is a directory ROOT/ARM made by scripts/isolated_run.py. Reads trusted files of these runs only:
the pickled output of the stage braunschweig.popsim.stage (after the household swap and the income
balance, before the home placement) and the PopulationSim batch folders. The first arm is the reference.
The published census values (mean age, mean household size, residents, households) come from ONE cell
file for all arms.
"""
import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.popsim_validation import cell_yardstick as cy
from braunschweig.popsim.control_groups import CONTROL_GROUPS, evaluate_expression
from surroundings_columns import BUILDING, FOUR_TENURE, PLAIN_TENURE, fold_exact, fold_tenure  # beside this script

ROOT, OUT, PUBLISHED, ARMS = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
# The decision rule is judged on these batches (the ladder); a batch means its cells in the FIRST arm.
LADDER = (0, 13, 28, 32)
BLOCKS = ("ZENSUS100m", "ZENSUS1km", "KREIS")
GROUPS = {  # judged groups; the two sexes of a band are summed first
    "tenure": lambda n: "Tenure" in n,
    "household_size": lambda n: "Groesse_des_privaten_Haushalts" in n and "Insgesamt" not in n,
    "age": lambda n: "AGE_" in n, "employed": lambda n: n.startswith("EMPLOYED_")}


FILLED = {}  # (arm, what) -> [missing target values read as 0, values read]; written to stage_reports.json


def zero_filled(frame, arm, what):
    """Missing targets read as 0, counted: a filled target can only raise the error of its arm where persons live."""
    seen = FILLED.setdefault(arm, {}).setdefault(what, [0, 0])
    seen[0] += int(frame.isna().to_numpy().sum())
    seen[1] += int(frame.size)
    return frame.fillna(0)


def one(paths):
    paths = list(paths)
    assert len(paths) == 1, paths
    return paths[0]


def load_output(arm):
    path = one((ROOT / arm / "cache").glob("braunschweig.popsim.stage__*.p"))
    with path.open("rb") as handle:
        frame = pickle.load(handle)
    frame = frame[["household_id", "H_ID", "ZENSUS100m", "ZENSUS1km", "KREIS", "source_batch", "age"]].copy()
    frame["KREIS"] = frame.KREIS.astype(str).str.zfill(5)
    return frame


def incidence(batch, controls):
    seed_h = pd.read_csv(batch / "data/seed_households.csv", low_memory=False)
    seed_p = pd.read_csv(batch / "data/seed_persons.csv", low_memory=False)
    parts = []
    for table, seed in (("households", seed_h), ("persons", seed_p)):
        hits = {c.control_field: np.asarray(evaluate_expression(c.expression, seed), dtype=float)
                for c in controls[controls.seed_table == table].itertuples()}
        parts.append(pd.DataFrame(hits).groupby(seed.H_ID.to_numpy()).sum())
    return parts[0].join(parts[1]).fillna(0)


def both_sexes(frame):
    names = [n[2:] if n[:2] in ("M_", "F_") else n.replace("EMPLOYED_M_", "EMPLOYED_").replace("EMPLOYED_F_", "EMPLOYED_")
             for n in frame.columns]
    return frame.T.groupby(np.array(names)).sum().T


def valid_cells(cells):
    """The published conditions of the yardstick for the mean age (cell_yardstick._measure_row)."""
    residents, size, households, age = (cells[c] for c in (cy.PUBLISHED_POPULATION_COLUMN, cy.PUBLISHED_SIZE_COLUMN,
                                                           cy.PUBLISHED_HOUSEHOLDS_COLUMN, cy.PUBLISHED_AGE_COLUMN))
    return cells[(households > 0) & (age > 0) & (size > 0)
                 & (residents - size * households <= cy.MAX_OUTSIDE_PRIVATE_HOUSEHOLDS)].set_index("cell")


def perfect_population_rows(arm, persons, cells, targets, place, draws=20, seed=1234):
    """What error of the mean age would remain for a perfect population? Two figures, reported, not judged.

    scenario: takes the population of the arm as the truth and publishes its cell means with ONE perturbed count
    per cell (rounded normal, sd 1.385, at most 4; the noise model of the CleanCensus denoising): that many
    random residents of the cell are counted twice or left out. ASSUMPTION: the statistical office says that means
    are computed from the perturbed counts, not how this is done for the mean age of a grid cell.
    targets: M1 of the arm's exact age targets themselves (mean age per band from the population). The error of
    targets that are independent of the noise in the published mean cannot be smaller than that noise alone.
    """
    cells = valid_cells(cells)
    age = pd.to_numeric(persons.age).to_numpy() + 0.5
    grouped = dict(persons.reset_index(drop=True).groupby("cell").indices)
    cells = cells[cells.index.isin(grouped)]
    ages = [age[grouped[c]] for c in cells.index]
    mean = np.array([a.mean() for a in ages])
    rng = np.random.default_rng(seed)
    simulated = np.empty((draws, len(cells)))
    for draw in range(draws):
        shift = np.clip(np.round(rng.normal(0, 1.385, len(cells))), -4, 4).astype(int)
        for i, (a, k) in enumerate(zip(ages, shift)):
            k = max(k, 1 - len(a))
            picked = rng.choice(a, k) if k > 0 else rng.choice(a, -k, replace=False)
            simulated[draw, i] = (a.sum() + np.sign(k) * picked.sum()) / (len(a) + k)
    names = [c for c in targets.columns if c.startswith(("M_AGE_", "F_AGE_")) and c.endswith("_agg")]
    lows = np.array([int(n.split("_")[2]) for n in names])
    edges = np.unique(lows)
    band_mean = {low: age[(age >= low) & (age < (edges[edges > low].min() if (edges > low).any() else 200))].mean()
                 for low in edges}
    wanted = zero_filled(targets.reindex(cells.index)[names], arm, "age targets of the perfect population").to_numpy()
    total = wanted.sum(axis=1)
    target_mean = np.divide(wanted @ np.array([band_mean[low] for low in lows]), total,
                            out=np.full(len(total), np.nan), where=total > 0)
    residents = cells[cy.PUBLISHED_POPULATION_COLUMN].to_numpy()
    spot = place.reindex(cells.index)
    areas = {"ladder": spot.batch.isin(LADDER), "all": spot.batch.notna(), "city": spot.KREIS == "03101",
             "outside": spot.batch.notna() & (spot.KREIS != "03101")}
    rows = []
    for area, mask in areas.items():
        mask = mask.to_numpy()
        usable = mask & np.isfinite(target_mean)
        rows.append(dict(arm=arm, area=area, cells=int(mask.sum()),
                         scenario_m1_years=np.mean([cy._m1(mean[mask], x[mask], residents[mask])[0] for x in simulated]),
                         targets_m1_years=cy._m1(target_mean[usable], cells[cy.PUBLISHED_AGE_COLUMN].to_numpy()[usable],
                                                 residents[usable])[0], cells_with_age_targets=int(usable.sum())))
    return rows


def batch_of_cell(arm):
    """Batch number and Kreis per 100 m cell."""
    walks = pd.concat([pd.read_csv(b / "data/geo_cross_walk.csv", dtype=str).assign(batch=i)
                       for i, b in enumerate(sorted((ROOT / arm / WORK).glob("batch_*")))])
    assert walks.ZENSUS100m.is_unique
    return walks.set_index("ZENSUS100m").assign(KREIS=lambda w: w.KREIS.str.zfill(5))


def solver_tables(arm, output):
    """Realised counts and targets per solver zone (batch, zone) and control, for each geography."""
    batches = sorted((ROOT / arm / WORK).glob("batch_*"))
    controls = pd.read_csv(batches[0] / "configs/controls.csv")
    households = output.drop_duplicates("household_id")
    assert set(households.source_batch) <= set(range(len(batches)))
    hits = incidence(batches[0], controls)
    assert households.H_ID.isin(hits.index).all()
    result = {}
    for block in BLOCKS:
        fields = controls[controls.geography == block].control_field.tolist()
        targets = []
        for number, batch in enumerate(batches):
            walk = pd.read_csv(batch / "data/geo_cross_walk.csv", dtype=str)
            zones = walk[block].drop_duplicates()
            table = pd.read_csv(batch / f"data/control_totals_{block}.csv", dtype={block: str}).set_index(block)
            missing = [f for f in fields if f not in table.columns]
            assert not missing, (block, missing[:3])
            table = zero_filled(table.reindex(zones)[fields], arm, f"solver targets {block}")
            table.index = pd.MultiIndex.from_product([[number], table.index.str.zfill(5)])
            targets.append(table)
        target = pd.concat(targets)
        rows = hits.loc[households.H_ID, fields]
        rows.index = pd.MultiIndex.from_arrays([households.source_batch, households[block].astype(str).str.zfill(5)])
        actual = rows.groupby(level=[0, 1]).sum()
        assert actual.index.isin(target.index).all(), block
        actual = actual.reindex(target.index).fillna(0)
        suffix = f"_{block}"
        for table in (actual, target):
            table.columns = [c[:-len(suffix)] if c.endswith(suffix) else c for c in table.columns]
        result[block] = actual, target
    return result


def group_errors(labels, actual, target, where):
    """Summed absolute deviation per group (and per employment band) for the areas of ``where``."""
    actual, target = both_sexes(actual), both_sexes(target)
    city = (where.KREIS == "03101").to_numpy()
    ladder = where.batch.isin(LADDER).to_numpy()
    everywhere = np.ones(len(where), bool)
    areas = {"ladder": ladder, "all": everywhere, "city": city, "outside": ~city,
             **{f"batch_{b:03d}": (where.batch == b).to_numpy() for b in LADDER}}
    wanted = {g: [n for n in target.columns if match(n)] for g, match in GROUPS.items()}
    assert all(wanted.values()), wanted
    wanted.update({f"employed: {n}": [n] for n in wanted["employed"]})
    rows = []
    for group, names in wanted.items():
        for area, mask in areas.items():
            wrong = np.abs(actual.loc[mask, names].to_numpy() - target.loc[mask, names].to_numpy()).sum()
            total = target.loc[mask, names].to_numpy().sum()
            rows.append(dict(**labels, group=group, area=area, abs_error=wrong, target=total,
                             wape_percent=100 * wrong / total))
    return rows


def tenure_per_square(labels, actual, target, where):
    """Owners and renters per 1 km square: the cells are summed first, then compared."""
    assert where.ZENSUS1km.notna().all()
    names, square = list(PLAIN_TENURE), where.ZENSUS1km.to_numpy()
    wrong = (actual[names].groupby(square).sum() - target[names].groupby(square).sum()).abs().to_numpy().sum()
    total = target[names].to_numpy().sum()
    return dict(**labels, group="tenure per km2", area="all", abs_error=wrong, target=total, wape_percent=100 * wrong / total)


def family_of(control, block):
    """The control group of the repository a control belongs to; household totals have none. The patterns expect the full field name."""
    names = [g.name for g in CONTROL_GROUPS if re.search(g.target_pattern, f"{control}_{block}")]
    assert len(names) <= 1, (control, names)
    return names[0] if names else "none"


def coverage(tables, exact):
    """One row per arm, geography and control: where it is compared, or why not. Stops on an unexplained difference."""
    fields = {arm: {(block, n) for block, (_, target) in tables[arm].items() for n in target.columns} for arm in ARMS}
    everywhere, rows = set.intersection(*fields.values()), []
    for arm in ARMS:
        for block, name in sorted(fields[arm]):
            if name in BUILDING:
                where = "own targets only (control_errors.csv): the arms count different things"
            elif name in FOUR_TENURE:
                where = f"added up to {FOUR_TENURE[name]}, then group comparison"
            elif name in PLAIN_TENURE:
                where = "group comparison"
            else:
                assert (block, name) in everywhere, f"only some arms have the control {name} ({block}); nothing here says how to compare it"
                grouped = block == "ZENSUS100m" and any(m(name) for m in GROUPS.values())
                assert not grouped or name in exact[arm].columns, (arm, name)
                where = "group comparison" if grouped else "own targets (control_errors.csv)"
            rows.append(dict(arm=arm, geography=block, control=name, family=family_of(name, block), in_every_arm=(block, name) in everywhere, compared=where))
    return pd.DataFrame(rows)


def yardstick_rows(arm, kind, persons, cells):
    """Whole region (all, city, outside), the ladder together and every batch."""
    table = cy.cell_yardstick_report(persons, cells).table.assign(area=lambda t: t["row"])
    rows = [table]
    parts = {"ladder": first.index[first.batch.isin(LADDER)],
             **{f"batch_{b:03d}": index for b, index in first.groupby("batch").groups.items()}}
    for area, index in parts.items():
        part = persons[persons.cell.isin(index)]
        assert len(part), area
        rows.append(cy.cell_yardstick(part, cells[cells.cell.isin(index)]).iloc[[0]].assign(area=area))
    return pd.concat(rows).drop(columns="row").assign(arm=arm, cells_used=kind)


OUT.mkdir(parents=True, exist_ok=True)
published = cy.load_yardstick_cells(PUBLISHED)
published = published[published[cy.ARS_COLUMN].astype(str).str.zfill(12).str[:5].isin(cy.ZGB_KREIS_PREFIXES)]
first = batch_of_cell(ARMS[0])
outputs = {arm: load_output(arm) for arm in ARMS}
# Every arm is scored on the same cells: those with modelled persons in ALL arms (the published conditions
# come from one file and are the same anyway).
common = set.intersection(*(set(outputs[a].ZENSUS100m) for a in ARMS[:4]))  # not the extra arm, which is not judged
exact = {arm: fold_exact(pd.read_parquet(ROOT / f"exact_targets_{arm}.parquet").set_index("ZENSUS100m", verify_integrity=True)) for arm in ARMS}
for arm in ARMS[1:]:  # one tenure yardstick for all arms
    pd.testing.assert_frame_equal(exact[arm][list(PLAIN_TENURE)], exact[ARMS[0]][list(PLAIN_TENURE)], check_exact=False, rtol=0, atol=1e-6)
yard, groups, controls_out, perfect, reports, tables, notes = [], [], [], [], {}, {}, {}
for arm in ARMS:
    output = outputs[arm]
    persons = output.rename(columns={"ZENSUS100m": "cell"})
    yard.append(yardstick_rows(arm, "common", persons[persons.cell.isin(common)], published[published.cell.isin(common)]))
    yard.append(yardstick_rows(arm, "own", persons, published))
    perfect += perfect_population_rows(arm, persons[persons.cell.isin(common)], published[published.cell.isin(common)],
                                       exact[arm], first)
    tables[arm] = solver_tables(arm, output)
    for block, (actual, target) in tables[arm].items():
        diff = (actual - target).abs()
        controls_out.append(pd.DataFrame({"arm": arm, "geography": block, "target": target.sum(),
                                          "actual": actual.sum(), "abs_error": diff.sum()}).rename_axis("control").reset_index()
                            .assign(family=lambda t: t.control.map(lambda name: family_of(name, block))))
    where = batch_of_cell(arm)
    moved = where.join(first, rsuffix="_first", how="outer")
    notes[arm] = dict(persons=len(output), households=output.household_id.nunique(), cells=output.ZENSUS100m.nunique(),
                      common_cells=len(common), cells_in_another_batch=int((moved.batch != moved.batch_first).sum()))
    # Same cells for every arm: the cells of the first arm's batches plus those of this arm.
    index = where.index.union(first.index)
    place = first.reindex(index).fillna(where.reindex(index))
    counts, rounded = (fold_tenure(t.groupby(level=1).sum().reindex(index).fillna(0)) for t in tables[arm]["ZENSUS100m"])
    # A household that fits none of the tenure controls would look like a missing owner or renter: counted.
    notes[arm]["households_in_no_tenure_control"] = notes[arm]["households"] - int(counts[list(PLAIN_TENURE)].to_numpy().sum())
    names = [c for c in counts.columns if any(m(c) for m in GROUPS.values())]  # control_coverage.csv lists the others
    absent = [(against, c) for against in (arm, ARMS[0]) for c in names if c not in exact[against].columns]
    assert not absent, absent
    for against in dict.fromkeys([arm, ARMS[0]]):
        target = zero_filled(exact[against].reindex(index)[names], arm, f"exact targets of {against}")
        groups += group_errors(dict(arm=arm, targets_of=against, targets="exact"), counts[names], target, place)
        groups.append(tenure_per_square(dict(arm=arm, targets_of=against, targets="exact"), counts, target, place))
    groups += group_errors(dict(arm=arm, targets_of=arm, targets="rounded"), counts[names], rounded[names], place)
    stage = one((ROOT / arm / "cache").glob("braunschweig.popsim.stage__*.cache/census_filtered_report.json"))
    reports[arm] = {k: v for k, v in json.loads(stage.read_text()).items() if k in ("household_swap", "tenure_owner_limited_to_dwellings", "building_type_rescale", "own_building_type")}

covered = coverage(tables, exact)
covered.to_csv(OUT / "control_coverage.csv", index=False)
print(covered[~covered.in_every_arm].to_string(index=False) if not covered.in_every_arm.all() else "every arm has the same controls")
yard = pd.concat(yard)
yard.to_csv(OUT / "yardstick.csv", index=False)
pd.DataFrame(groups).to_csv(OUT / "group_errors_100m.csv", index=False)
pd.DataFrame(perfect).to_csv(OUT / "perfect_population.csv", index=False)
print(pd.DataFrame(perfect).to_string(index=False))
pd.concat(controls_out).to_csv(OUT / "control_errors.csv", index=False)
# Sums per 1 km square and per Kreis of the swap arm against its partner without the swap.
# The fifth arm, if given, has no partner and is only scored.
sums = []
for off, on in zip(ARMS[:4:2], ARMS[1:4:2]):
    fine_off, fine_on = tables[off]["ZENSUS100m"][0], tables[on]["ZENSUS100m"][0]
    walk = pd.concat([pd.read_csv(b / "data/geo_cross_walk.csv", dtype=str).assign(batch=i)
                      for i, b in enumerate(sorted((ROOT / off / WORK).glob("batch_*")))])
    same_input = fine_off.index.equals(fine_on.index) and tables[off]["ZENSUS100m"][1].equals(tables[on]["ZENSUS100m"][1])
    square = walk.set_index(["batch", "ZENSUS100m"]).loc[fine_off.index]
    for name, key in (("1km", [square.index.get_level_values(0), square.ZENSUS1km.to_numpy(), square.KREIS.to_numpy()]),
                      ("kreis", [square.KREIS.to_numpy()])):
        gap = (fine_on.groupby(key).sum() - fine_off.groupby(key).sum()).abs().to_numpy()
        sums.append(dict(without_swap=off, with_swap=on, zones=name, controls="100 m controls",
                         same_targets=same_input, zones_that_differ=int((gap.max(axis=1) > 0).sum()), abs_difference=gap.sum()))
    gap = (tables[on]["KREIS"][0] - tables[off]["KREIS"][0]).abs().to_numpy()
    sums.append(dict(without_swap=off, with_swap=on, zones="kreis", controls="Kreis controls (after the income balance)",
                     same_targets=tables[off]["KREIS"][1].equals(tables[on]["KREIS"][1]),
                     zones_that_differ=int((gap.max(axis=1) > 0).sum()), abs_difference=gap.sum()))
pd.DataFrame(sums).to_csv(OUT / "swap_sums.csv", index=False)
(OUT / "stage_reports.json").write_text(json.dumps(dict(arms=notes, missing_targets_read_as_zero=FILLED, **reports), indent=1, default=str))
print(json.dumps(notes, indent=1))
print(yard[~yard.area.str.startswith("batch_") | yard.area.isin([f"batch_{b:03d}" for b in LADDER])].to_string(index=False))
print(pd.DataFrame(groups).query("area in ('ladder', 'all') and targets == 'exact'").to_string(index=False))
print(pd.DataFrame(sums).to_string(index=False))
