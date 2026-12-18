"""#419: release only the direction of the part-time own-workplace change (no counts)."""
import json, runpy
from pathlib import Path
m = runpy.run_path(str(Path.home() / "own419_absence_by_employment_20261218" / "compare_absence_by_employment.py"))
pf, pg = m["people"](m["F_ROOT"]), m["people"](m["G_ROOT"])
assert pf.index.equals(pg.index)
wide = (pf.home_ags.isin(m["MUNICIPALITIES"]) & pf.original_kernwo.eq(2)
        & pf.age.ge(m["work"].participation.MIN_AGE_WORK) & pf.employment_status.isin(m["work"].STATUSES))
out = {}
for name, base in (("legacy_part_time", pf.legacy & pf.status.eq("part_time")),
                   ("four_part_time", wide & pf.status.eq("part_time"))):
    a, b = pf.completed.eq("own")[base], pg.completed.eq("own")[base]
    out[name] = {"not_lower": bool(b.sum() >= a.sum()), "higher": bool(b.sum() > a.sum())}
(Path.home() / "own419_absence_by_employment_20261218" / "part_time_direction.json").write_text(json.dumps(out, indent=2))
print(out)
