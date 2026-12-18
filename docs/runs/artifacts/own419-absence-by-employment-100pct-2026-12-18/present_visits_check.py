"""#419: full-time and part-time workplace visits among the present, F vs F plus the rule (booleans only)."""
import json, runpy
from pathlib import Path
m = runpy.run_path(str(Path.home() / "own419_absence_by_employment_20261218" / "compare_absence_by_employment.py"))
pf, pg = m["people"](m["F_ROOT"]), m["people"](m["G_ROOT"])
assert pf.index.equals(pg.index)
wide = (pf.home_ags.isin(m["MUNICIPALITIES"]) & pf.original_kernwo.eq(2)
        & pf.age.ge(m["work"].participation.MIN_AGE_WORK) & pf.employment_status.isin(m["work"].STATUSES))
out = {}
for status in ("full_time", "part_time", "marginal", "apprentice"):
    base = wide & pf.status.eq(status)
    f, g = pf.loc[base], pg.loc[base]
    pres_f, pres_g = f.completed.ne("absent"), g.completed.ne("absent")
    both = pres_f & pres_g
    unexplained = both & f.completed.ne(g.completed) & ~f.replaced & ~g.replaced
    share_f = (f.completed.eq("own") & pres_f).sum() / pres_f.sum()
    share_g = (g.completed.eq("own") & pres_g).sum() / pres_g.sum()
    stable = (f.completed.eq("own") & both).sum() / both.sum(), (g.completed.eq("own") & both).sum() / both.sum()
    out[status] = {
        "day_changes_only_by_absence_or_replacement": bool(not unexplained.any()),
        "own_among_present_abs_change_below_0.1pp": bool(abs(share_g - share_f) < 0.001),
        "own_among_present_abs_change_below_0.3pp": bool(abs(share_g - share_f) < 0.003),
        "own_among_present_not_lower": bool(share_g >= share_f),
        "own_among_present_in_both_abs_change_below_0.1pp": bool(abs(stable[1] - stable[0]) < 0.001),
    }
(Path.home() / "own419_absence_by_employment_20261218" / "present_visits_check.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=1))
