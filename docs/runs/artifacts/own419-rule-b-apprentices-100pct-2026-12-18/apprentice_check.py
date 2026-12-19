"""Read-only #419 check: why apprentice Tue-Thu diaries hold fewer own-workplace visits.

Apprentice residents 14+ (eight districts, all diary days) of one archive, assigned diary
(PopulationSim trips), by original MiD weekday group: share with an own-workplace arrival,
with an education arrival (vocational school), with both, with neither; and the number of
distinct donor diaries and households behind each group. Released only where the household
support rule of home_office_own_work passes. Aggregates only.
"""
import json
import sys
from pathlib import Path

import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis import home_office_own_work as work

run_root, out = Path(sys.argv[1]), Path(sys.argv[2])
data = archive.read_archive(run_root, resident_stages=True, own_work_by_status=True)
own = data["own_work"]
people = own["people"].set_index("person_id", verify_integrity=True)
before = own["before"].set_index("person_id", verify_integrity=True).reindex(people.index)
p = people.assign(own=before.own_arrival.astype(bool), edu=before.education_arrival.astype(bool))
p = p.loc[p.age.ge(14)]
p["group"] = p.employment_status.map(work.STATUSES)
p["week"] = p.original_kernwo.map({1: "mon", 2: "tue_thu", 3: "fri"})
if p.week.isna().any():
    raise ValueError("diary weekday outside kernwo 1-3")
rows = []
for group in ("apprentice", "full_time", "marginal"):
    for week, g in [("all", p.loc[p.group.eq(group)]),
                    *((w, p.loc[p.group.eq(group) & p.week.eq(w)]) for w in ("tue_thu", "mon", "fri")),
                    ("mon_fri", p.loc[p.group.eq(group) & p.week.ne("tue_thu")])]:
        base = pd.Series(True, index=g.index)
        cells = {"own": g.own, "edu": g.edu, "own_and_edu": g.own & g.edu, "neither": ~(g.own | g.edu)}
        ok = not g.empty and work._published(base, cells, [g[f] for f in work.SUPPORTS])
        row = dict(group=group, week=week, n=len(g) if ok else None)
        if ok:
            row.update({k: round(100 * v.mean(), 2) for k, v in cells.items()})
            row["distinct_diaries"] = int(g.hts_id.nunique())
            row["distinct_households"] = int(g.original_household.nunique())
            shares = g.hts_id.value_counts(normalize=True)
            row["effective_diaries"] = round(float(1 / shares.pow(2).sum()), 1)
        rows.append(row)
out.write_text(json.dumps({"run": run_root.name, "rows": rows}, indent=1))
print(pd.DataFrame(rows).to_string())
