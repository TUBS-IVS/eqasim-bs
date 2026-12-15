"""Aggregate only people on comparable workplace trips by origin and educational group."""

import os
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis import work_time_classes_vs_srv as V

old = Path(os.environ["OLD"])


def get(name):
    (file,) = (old.parent / "cache").glob("*." + name + "__*.p")
    return pd.read_pickle(file)


p = get("population.sampled").set_index("person_id")[["bildung1", "age"]]
p["school"] = np.select([p.bildung1.isin([2, 3]), p.bildung1.eq(4)], ["other_completed", "higher"], "outside")
p.loc[~p.age.between(20, 69), "school"] = "outside"
survey = V.surveyed_districts(
    pd.read_csv(
        old / "eqasim-data/data/braunschweig/srv/srv2023_work_time_class_by_home_kreis.csv",
        comment="#",
        dtype={"code": str},
    )
)
summary = []
cuts = []
for arm in ["archive", "pr792", "peine", "optimal", "campus_legacy", "campus"]:
    same = arm in ("archive", "pr792")
    base = Path(arm)
    path = (
        old / "eqasim-data/output_bs_100pct_allfeat_popsim" if arm == "archive" else base / "output"
    ) / "analysis/work_time_classes_vs_srv"
    work = (get("workplace_exchange_stage") if same else pd.read_pickle(base / "work.p"))[0]
    places = get("workplace_places_stage") if same else pd.read_pickle(base / "places.p")
    wp = work.merge(places[["location_id", "town", "site_id"]], on="location_id", validate="m:1")
    d = pd.read_csv(path / "class_by_step.csv", dtype={"home_ars5": str}).set_index("person_id")
    q = (
        wp[wp.town.str.startswith("03103")]
        .set_index("person_id")
        .join(d, validate="1:1")
        .join(p, validate="1:1")
    )
    q["plant"] = q.site_id.eq("vw_wolfsburg_stammwerk")
    q["late"] = q.class_reporting_day.eq("late")
    q["selected"] = q.in_control_universe & q.own_workplace_trip_reporting_day
    q["survey"] = q.home_ars5.isin(survey)
    q["late_before"] = q.class_trips_built.eq("late")
    z = q[q.selected & q.survey]
    t = pd.read_csv(path / "by_destination.csv")
    v = t[(t.group == "wolfsburg") & (t.work_time_class == "late")].iloc[0]
    assert len(z) == v.n_base_model and z.late.sum() == v.n_class_model
    a = pd.read_csv(path / "acceptance.csv")
    print(
        "failures",
        arm,
        a.loc[a.passed == False, "scope"].tolist(),
        "unscored",
        a.loc[a.passed.isna(), "scope"].tolist(),
    )
    print("Peine internal", a[a.scope.str.contains("klinikum_peine")].to_string(index=False))
    summary.append(
        dict(
            arm=arm,
            total_checks=len(a),
            passed=a.passed.eq(True).sum(),
            failed=a.passed.eq(False).sum(),
            unscored=a.passed.isna().sum(),
            late=int(z.late.sum()),
            base=len(z),
            share=v.share_model,
            reference=v.share_srv,
            lower=v.ci95_low_srv,
            eligible_assigned=len(q[q.survey]),
            before=q[q.survey].late_before.sum(),
            plant_late=z[z.plant].late.sum(),
            plant_base=z.plant.sum(),
            local_wob_late=q[q.selected & ~q.survey].late.sum(),
            local_wob_base=len(q[q.selected & ~q.survey]),
        )
    )
    for col in ["home_ars5", "school"]:
        for g, sub in z.groupby(col):
            cuts.append(
                dict(
                    arm=arm,
                    dimension=col,
                    group=g,
                    late=int(sub.late.sum()),
                    base=len(sub),
                    share=sub.late.mean(),
                    plant_late=int(sub[sub.plant].late.sum()),
                )
            )
s = pd.DataFrame(summary)
s.to_csv("comparison.csv", index=False)
c = pd.DataFrame(cuts)
c.to_csv("strata.csv", index=False)
print(s.to_string(index=False))
print(c[c.dimension.eq("school")].to_string(index=False))
print(c[c.dimension.eq("home_ars5")].pivot(index="group", columns="arm", values="late").to_string())
