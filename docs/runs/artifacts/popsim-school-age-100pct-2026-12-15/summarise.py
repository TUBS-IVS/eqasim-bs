"""Summarise the paired school-age run and write aggregate diagnostics."""

from pathlib import Path
import pandas as pd
from braunschweig.analysis.population_validation import control_acceptance as ca

root = Path("../..")
old, new = (root / a / "quality" for a in ("off", "on"))


def read(name, *args, **kwargs):
    return [pd.read_csv(x / name, *args, **kwargs) for x in (old, new)]


districts = {"ars5": str}
# The evaluator uses an empty reason for success. NaN would be truthy in its
# failure check. Preserve the strings without altering any numerical fields.
a, b = read("control_fit.csv", dtype=districts, converters={"reason": str})
de, df = read("diaries.csv", dtype=districts)
pd.testing.assert_frame_equal(
    a[["ars5", "control", "category", "target_share"]],
    b[["ars5", "control", "category", "target_share"]],
    check_exact=True,
)
assert len(a) == len(b) == 536
acceptance = ca.evaluate_control_runs(a, b, df)
acceptance.to_csv(root / "checks.csv", index=False, float_format="%.10g")
print("existing per-margin checks by point", acceptance.groupby("point").passed.agg(["sum", "count"]))
print("failed conditions", acceptance.loc[~acceptance.passed, ["point", "scope", "reason"]].head(6))
compact = a[["ars5", "control", "category", "level", "tier", "target_share"]].copy()
for source, arm in [(a, "off"), (b, "on")]:
    compact[arm] = source.realised_share
    compact["pp_" + arm] = 100 * (source.realised_share - source.target_share)
    compact["meets_" + arm] = source.meets_target
    print(
        "Within bounds",
        arm,
        source.meets_target.value_counts().to_dict(),
        "max",
        compact["pp_" + arm].abs().max(),
    )
    print("Min effective diaries", arm, (de if arm == "off" else df).n_effective_diaries.min())
print("New misses", sum(compact.meets_off & ~compact.meets_on))
compact.to_csv(root / "district_fit.csv", index=False, float_format="%.10g")
print("District MAE (percentage points)")
print(
    compact.assign(off=compact.pp_off.abs(), on=compact.pp_on.abs())
    .groupby("control")[["off", "on"]]
    .mean()
    .round(4)
)
print("All district margins", compact[["pp_off", "pp_on"]].abs().mean().round(4).to_dict())
print(
    compact.query("ars5=='03103' and control=='work_time_class' and category=='late'")
    .round(5)
    .to_string(index=False)
)
a, b = read("school_by_age.csv", dtype={"kreis": str})
assert a[["kreis", "age_band", "n_with", "n_completed", "share_with"]].equals(
    b[["kreis", "age_band", "n_with", "n_completed", "share_with"]]
)
res = a.rename(columns={"mean": "plain", "size": "completed_off", "gap_pp": "pp_off"})
res["controlled"] = b["mean"]
res["completed_on"] = b["size"]
res["pp_on"] = b.gap_pp
res["change_abs_pp"] = res.pp_on.abs() - res.pp_off.abs()
res.to_csv(root / "school_comparison.csv", index=False, float_format="%.11g")
print("Worst before and after")
for k in ["pp_off", "pp_on"]:
    print(
        res.loc[
            res[k].abs().idxmax(), ["kreis", "age_band", "share_with", "plain", "controlled", k]
        ].to_dict()
    )
print("Count errors on home districts: two new counts per district and age band")
for k in ("off", "on"):
    ns = res["completed_" + k]
    above = (res["plain" if k == "off" else "controlled"] * ns).round()
    errors = pd.concat([(above - res.n_with).abs(), ((ns - above) - (res.n_completed - res.n_with)).abs()])
    print(k, "absolute total", errors.sum(), "MAE", errors.mean(), "maximum", errors.max())
print(
    "Reversals",
    res.loc[res.change_abs_pp >= 0, ["kreis", "age_band", "pp_off", "pp_on"]].to_string(index=False),
)

x = pd.read_csv(root / "control_comparison.csv")
x["delta_abs"] = x.abs_err_on - x.abs_err
x["better"] = x.delta_abs < -1e-6
x["worse"] = x.delta_abs > 1e-6
for name in ["geography", "seed_table"]:
    groups = x.groupby(name)
    agg = groups[["target", "abs_err", "abs_err_on", "better", "worse"]].sum()
    agg["ties"] = groups.size() - agg.better - agg.worse
    agg["WAPE_off"] = 100 * agg.abs_err / agg.target
    agg["WAPE_on"] = 100 * agg.abs_err_on / agg.target
    print(agg.round(5).to_string())
print("Hard and soft")
print(
    x.groupby(["geography", "group"])[["abs_err", "abs_err_on", "delta_abs", "better", "worse"]]
    .sum()
    .round(2)
    .to_string()
)
print(
    "Overall relative absolute error", (x[["abs_err", "abs_err_on"]].sum() / x.target.sum() * 100).to_dict()
)
print("Top increases")
print(
    x.nlargest(10, "delta_abs")[["control_field", "abs_err", "abs_err_on", "delta_abs"]]
    .round(1)
    .to_string(index=False)
)
print("Top decreases")
print(
    x.nsmallest(10, "delta_abs")[["control_field", "abs_err", "abs_err_on", "delta_abs"]]
    .round(1)
    .to_string(index=False)
)
