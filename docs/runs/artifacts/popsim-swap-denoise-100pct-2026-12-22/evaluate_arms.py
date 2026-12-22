"""Compare the arms of the swap x denoised-targets experiment (aggregates only, no person records).

Run from the eqasim-bs checkout of one arm, with the experiment root as first argument:
    python -B evaluate_arms.py ROOT OUT_DIR PUBLISHED_CELLS_PARQUET ARM [ARM ...]
Each ARM is a directory ROOT/ARM made by scripts/isolated_run.py. Reads trusted files of these runs only:
the pickled output of the stage braunschweig.popsim.stage (after the household swap and the income
balance, before the home placement) and the PopulationSim batch folders. The first arm is the reference.
The published census values (mean age, mean household size, residents, households) come from ONE cell
file for all arms.
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.popsim_validation import cell_yardstick as cy
from braunschweig.popsim.control_groups import evaluate_expression

ROOT, OUT, PUBLISHED, ARMS = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
WORK = "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
BLOCKS = ("ZENSUS100m", "ZENSUS1km", "KREIS")
GROUPS = {  # judged groups; the two sexes of a band are summed first
    "tenure": lambda n: "Tenure" in n, "building_type": lambda n: n.startswith("building_type"),
    "household_size": lambda n: "Groesse_des_privaten_Haushalts" in n and "Insgesamt" not in n,
    "age": lambda n: "_AGE_" in n, "employed": lambda n: n.startswith("EMPLOYED_")}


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
            table = table.reindex(zones)[fields].fillna(0)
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


def group_errors(arm, against, actual, target, city):
    actual, target = both_sexes(actual), both_sexes(target)
    rows = []
    for group, match in GROUPS.items():
        names = [n for n in target.columns if match(n)]
        assert names, group
        for area, mask in (("all", np.ones(len(target), bool)), ("city", city), ("outside", ~city)):
            wrong = np.abs(actual.loc[mask, names].to_numpy() - target.loc[mask, names].to_numpy()).sum()
            total = target.loc[mask, names].to_numpy().sum()
            rows.append(dict(arm=arm, targets_of=against, group=group, area=area, abs_error=wrong,
                             target=total, wape_percent=100 * wrong / total))
    return rows


OUT.mkdir(parents=True, exist_ok=True)
published = cy.load_yardstick_cells(PUBLISHED)
published = published[published[cy.ARS_COLUMN].astype(str).str.zfill(12).str[:5].isin(cy.ZGB_KREIS_PREFIXES)]
yard, by_batch, groups, controls_out, reports, tables = [], [], [], [], {}, {}
for arm in ARMS:
    output = load_output(arm)
    persons = output.rename(columns={"ZENSUS100m": "cell"})
    report = cy.cell_yardstick_report(persons, published)
    yard.append(report.table.assign(arm=arm, persons=report.persons, households=report.households,
                                    unmatched_households=report.unmatched["households"]))
    for number, part in persons.groupby("source_batch"):
        cells = published[published.cell.isin(part.cell)]
        row = cy.cell_yardstick(part, cells).iloc[0]
        by_batch.append(dict(arm=arm, batch=number, **row.drop("row")))
    tables[arm] = solver_tables(arm, output)
    for block, (actual, target) in tables[arm].items():
        diff = (actual - target).abs()
        controls_out.append(pd.DataFrame({"arm": arm, "geography": block, "target": target.sum(),
                                          "actual": actual.sum(), "abs_error": diff.sum()}).rename_axis("control").reset_index())
    actual, target = tables[arm]["ZENSUS100m"]
    walks = pd.concat([pd.read_csv(b / "data/geo_cross_walk.csv", dtype=str)
                       for b in sorted((ROOT / arm / WORK).glob("batch_*"))])
    kreis = walks.drop_duplicates("ZENSUS100m").set_index("ZENSUS100m").KREIS.str.zfill(5)
    city = (kreis.loc[actual.index.get_level_values(1)] == "03101").to_numpy()
    groups += group_errors(arm, "own", actual, target, city)
    reference = tables[ARMS[0]]["ZENSUS100m"][1]
    if arm != ARMS[0]:  # same yardstick for every arm: the targets of the reference arm
        by_cell = actual.groupby(level=1).sum()
        ref_cell = reference.groupby(level=1).sum()
        index = ref_cell.index.union(by_cell.index)
        groups += group_errors(arm, ARMS[0], by_cell.reindex(index).fillna(0), ref_cell.reindex(index).fillna(0),
                               (kreis.reindex(index) == "03101").to_numpy())
    stage = one((ROOT / arm / "cache").glob("braunschweig.popsim.stage__*.cache/census_filtered_report.json"))
    reports[arm] = {k: v for k, v in json.loads(stage.read_text()).items() if k in ("household_swap", "income_balance")}

pd.concat(yard).to_csv(OUT / "yardstick.csv", index=False)
pd.DataFrame(by_batch).to_csv(OUT / "yardstick_by_batch.csv", index=False)
pd.DataFrame(groups).to_csv(OUT / "group_errors_100m.csv", index=False)
pd.concat(controls_out).to_csv(OUT / "control_errors.csv", index=False)
# Sums per 1 km square and per Kreis of the swap arm against its partner without the swap.
sums = []
for off, on in zip(ARMS[::2], ARMS[1::2]):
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
(OUT / "stage_reports.json").write_text(json.dumps(reports, indent=1, default=str))
print(pd.concat(yard).to_string(index=False))
print(pd.DataFrame(groups).query("area == 'all'").to_string(index=False))
print(pd.DataFrame(sums).to_string(index=False))
