"""Checks of the targets before anything is solved. Sums only. Run in the checkout of the run: PYTHONPATH=. python -B check_targets.py ROOT

Stops if cells are missing, households and building classes disagree or the education targets do not fit the residents. Owners and renters are
rounded on their own and need not add up to the households of a cell; the accepted run of 2022 has the same (reported, rule 0 of the review).
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

root = Path(sys.argv[1])
ref = Path.home() / "runs/popsim_private_households_20270101"
tag = (root / "tag.txt").read_text().strip()
work = {2022: ref / "b/eqasim-bs/eqasim-data/popsim_work_allfeat_opt", 2025: root / f"targets/popsim_work_bs_2025_{tag}"}
exact = {2022: ref / "exact_targets_b.parquet", 2025: root / "exact_targets_2025.parquet"}
report = {}
for year in (2022, 2025):
    batches = sorted(work[year].glob("batch_*"))
    cells = pd.concat([pd.read_csv(b / "data/control_totals_ZENSUS100m.csv") for b in batches]).set_index("ZENSUS100m", verify_integrity=True)
    geo = pd.concat([pd.read_csv(b / "data/geo_cross_walk.csv", dtype=str) for b in batches]).set_index("ZENSUS100m", verify_integrity=True)
    county = pd.concat([pd.read_csv(b / "data/control_totals_KREIS.csv", dtype={"KREIS": str}) for b in batches]).groupby("KREIS").sum()
    fine = pd.read_parquet(exact[year]).set_index("ZENSUS100m", verify_integrity=True)
    assert set(cells.index) == set(geo.index) == set(fine.index) and cells.notna().all().all() and (cells >= 0).all().all()
    assert all(0 < len(pd.read_csv(b / "data/geo_cross_walk.csv")) <= 750 for b in batches)
    households = cells.filter(regex="^Insgesamt_Haushalte_Groesse").iloc[:, 0]
    classes = cells.filter(regex="^building_type_surroundings_")
    tenure = cells.filter(regex="_Tenure_surroundings_")
    assert classes.shape[1] == 2 and tenure.shape[1] == 4 and (classes.sum(axis=1) == households).all() and (classes.gt(0).sum(axis=1) <= 1).all()
    without = 0  # rounding leaves an owner in a few cells without any household. Nobody can live there, and 2022 has one too
    for c in classes:
        other = tenure.filter(regex=c.split("building_type")[1]).sum(axis=1)[cells[c].eq(0)]
        assert other[households.gt(0)].sum() == 0, "owners or renters in a building class without households"
        without += int(other.gt(0).sum())
    assert without <= 10, "owners or renters in too many cells without households"
    ages = fine.filter(regex=r"^[MF]_AGE_\d+$")
    older = ages[[c for c in ages if int(c.rsplit("_", 1)[1]) >= 15]].sum(axis=1).groupby(geo.KREIS.reindex(ages.index)).sum()
    degrees = county.filter(regex="^beruflabschluss").sum(axis=1)
    assert ages.shape[1] == 202 and len(degrees) == 8 and np.allclose(degrees.sort_index(), older.sort_index(), rtol=0.002, atol=0), "education targets and residents from 15"
    off = (tenure.sum(axis=1) - households).abs()
    report[year] = dict(batches=len(batches), cells=len(cells), households=int(households.sum()), persons=round(float(ages.to_numpy().sum()), 3),
                        cells_owner_plus_renter_off=int((off > 0).sum()), owners_without_any_household=without, percent=round(100 * float((off > 0).mean()), 2), largest=int(off.max()))
if 2025 in report:
    grid = pd.read_parquet(root / f"{os.environ.get('RUN_NAME', 'bs25_final')}/eqasim-bs/eqasim-data/data/annual/bs-2025-{tag}/private_100m.parquet", columns=["GITTER_ID_100m", "POP_TOTAL_100m_adj"])
    assert set(grid.GITTER_ID_100m) == set(fine.index) and abs(grid.POP_TOTAL_100m_adj.sum() - report[2025]["persons"]) < 1e-2
(root / "targets.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
