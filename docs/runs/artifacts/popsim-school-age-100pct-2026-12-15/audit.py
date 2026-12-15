"""Audit trusted PopulationSim folders in the paired 100% runs, never external CSVs.

Run via stdin from the treatment checkout, with ../.. as the experiment root.
Uses the same trusted expressions as the project's control_groups module.
Only aggregate diagnostics are written. No row-level records leave the server.
"""

from pathlib import Path
import hashlib
import sys
import numpy as np
import pandas as pd
from braunschweig.popsim.control_groups import evaluate_expression
from braunschweig.popsim.control_spec import importance_group_for_field

ROOT = Path("../..")
DATA = Path("eqasim-data/data/braunschweig/popsim")
BLOCKS = ("ZENSUS100m", "ZENSUS1km", "KREIS")
ARMS = sys.argv[1:] or ["off", "on"]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def incidence(batch, controls):
    # All batches use the same donor roster, checked before pooling.
    people = pd.read_csv(batch / "data/seed_persons.csv", dtype={"H_ID": np.int64}, low_memory=False)
    households = pd.read_csv(batch / "data/seed_households.csv", dtype={"H_ID": np.int64})
    assert households.H_ID.is_unique and set(people.H_ID) == set(households.H_ID)

    def hits(frame, table):
        df = pd.DataFrame(
            {
                r.control_field: evaluate_expression(r.expression, frame)
                for r in controls[controls.seed_table == table].itertuples()
            }
        )
        return df.groupby(frame.H_ID, sort=False).sum().astype(np.int32)

    return hits(households, "households").join(hits(people, "persons"), validate="1:1")


def metrics(records, name):
    realised, target = records
    pd.testing.assert_index_equal(realised.index, target.index)
    pd.testing.assert_index_equal(realised.columns, target.columns)
    assert np.isfinite(realised.to_numpy()).all() and np.isfinite(target.to_numpy()).all()
    diff = (realised - target).abs()
    return pd.DataFrame(
        {
            "geography": name,
            "target": target.sum(),
            "actual": realised.sum(),
            "abs_err": diff.sum(),
            "max_err": diff.max(),
            "n_rows": len(target),
            "n_accurate": (diff <= 0.5).sum(),
            "sq_err": diff.pow(2).sum(),
        }
    )


def school_by_age(pop, out):
    ref = pd.read_csv(DATA / "zensus2022_school_degree_by_kreis_age.csv", comment="#", dtype={"kreis": str})
    age = pop.age.astype(int)
    qual = pd.to_numeric(pop.bildung1)
    sub = pd.DataFrame({"kreis": pop.departement_id, "lo": age // 10 * 10, "high": qual.eq(4)})
    sub = sub[age.between(20, 69) & qual.isin([2, 3, 4])]
    sub["age_band"] = sub.lo.astype(str) + "_" + (sub.lo + 9).astype(str)
    estimated = sub.groupby(["kreis", "age_band"]).high.agg(["mean", "size"]).reset_index()
    res = ref.merge(estimated, on=["kreis", "age_band"], how="outer", validate="1:1")
    assert len(res) == 40 and not res.isna().any().any()
    res["gap_pp"] = (res["mean"] - res.share_with) * 100
    res.to_csv(out / "school_by_age.csv", index=False)
    q = res.gap_pp.abs()
    print(
        "School, mean |pp|, census weighted |pp|, worst",
        q.mean(),
        np.average(q, weights=res.n_completed),
        q.max(),
    )
    print(
        "By district, absolute gap pp",
        res.groupby("kreis").gap_pp.apply(lambda s: s.abs().mean()).round(3).to_dict(),
    )
    print(
        "By age, absolute gap pp",
        res.groupby("age_band").gap_pp.apply(lambda s: s.abs().mean()).round(3).to_dict(),
    )
    from braunschweig.popsim.mid.kreis_controls import load_kreis_control_table
    from braunschweig.popsim.control_spec import tier3_controls

    t = load_kreis_control_table(DATA / "kreis_controls").set_index("ARS_kreis")
    basic = pop[age.ge(15) & qual.isin([2, 3, 4])]
    obs = pd.crosstab(basic.departement_id, basic.bildung1, normalize="index")
    theory = pd.DataFrame(
        {
            i: t.loc[obs.index, list(c.census_source)].sum(axis=1)
            for i, c in enumerate(
                [c for c in tier3_controls() if c.name.startswith("schulabschluss_")], start=2
            )
        }
    )
    err = (obs - theory.div(theory.sum(axis=1), axis=0)) * 100
    print("Original 24 school margins: mean |pp|, max |pp|", err.abs().mean().mean(), err.abs().max().max())
    err.to_csv(out / "school_all.csv")


def audit(root, cache, folder="eqasim-data/popsim_work_allfeat_opt"):
    work = root / "eqasim-bs" / folder
    batches = sorted(work.glob("batch_*"))
    assert len(batches) == 60
    out = root / "quality"
    out.mkdir(exist_ok=True)
    spec = pd.read_csv(batches[0] / "configs/controls.csv")
    assert spec.control_field.is_unique and set(spec.geography) == set(BLOCKS)
    spec.to_csv(out / "controls.csv", index=False)
    incidence_by_hh = incidence(batches[0], spec)
    records = {g: [] for g in BLOCKS}
    inputs = []
    n_total = 0
    for b in batches:
        inputs.append(
            {
                k: digest(b / k)
                for k in [
                    "data/seed_persons.csv",
                    "data/seed_households.csv",
                    "configs/controls.csv",
                    "configs/settings.yaml",
                    "data/geo_cross_walk.csv",
                    "data/control_totals_ZENSUS100m.csv",
                    "data/control_totals_ZENSUS1km.csv",
                    "data/control_totals_STAAT.csv",
                    "data/control_totals_WELT.csv",
                ]
            }
        )
        placed = pd.read_csv(
            b / "output/synthetic_households.csv", dtype={**{g: str for g in BLOCKS}, "H_ID": np.int64}
        )
        placed["KREIS"] = placed["KREIS"].str.zfill(5)
        assert placed.household_id.is_unique
        rows = incidence_by_hh.loc[placed.H_ID].reset_index(drop=True)
        n_total += len(placed)
        for g in BLOCKS:
            names = spec.loc[spec.geography == g, "control_field"].tolist()
            target = pd.read_csv(b / f"data/control_totals_{g}.csv", dtype={g: str}).set_index(g)[names]
            assert target.index.is_unique and set(placed[g]).issubset(target.index)
            real = rows[names].groupby(placed[g]).sum().reindex(target.index, fill_value=0)
            records[g].append((real, target))
    hashes = pd.DataFrame(inputs)
    assert (
        hashes[["data/seed_persons.csv", "data/seed_households.csv", "configs/controls.csv"]]
        .nunique()
        .eq(1)
        .all()
    )
    hashes.to_csv(out / "inputs.csv", index=False)
    metrics_by_level = []
    for g in BLOCKS:
        tables = [pd.concat(d) for d in zip(*records[g])]
        if g == "KREIS":
            for tab, name in zip(tables, ["actual", "targets"]):
                tab.to_csv(out / f"parts_{name}.csv")
            metrics(tables, "KREIS_parts").to_csv(out / "parts_errors.csv")
            tables = [t.groupby(level=0).sum() for t in tables]
            for tab, name in zip(tables, ["actual", "targets"]):
                tab.to_csv(out / f"kreis_{name}.csv")
        else:
            assert tables[0].index.is_unique
        metrics_by_level.append(metrics(tables, g))
    totals = pd.concat(metrics_by_level)
    totals.index.name = "control_field"
    totals = totals.join(spec.set_index("control_field")[["importance", "seed_table"]])
    totals["group"] = [importance_group_for_field(c) for c in totals.index]
    totals.to_csv(out / "metrics.csv")
    print(root, "households", n_total, "existing controls", len(totals))
    print(totals.groupby("geography")[["target", "abs_err", "sq_err"]].sum())
    if cache:
        (path,) = (root / "cache").glob("braunschweig.popsim.stage__*.p")
        pop = pd.read_pickle(path)
        assert pop.household_id.nunique() == n_total
        print("persons", len(pop))
        school_by_age(pop, out)


def compare():
    old, new = [ROOT / arm / "quality" for arm in ["off", "on"]]

    def pair(file, **kwargs):
        return [pd.read_csv(x / file, **kwargs) for x in [old, new]]

    a, b = pair("inputs.csv")
    pd.testing.assert_frame_equal(
        a.drop(columns="configs/controls.csv"), b.drop(columns="configs/controls.csv")
    )
    a, b = pair("controls.csv")
    pd.testing.assert_frame_equal(a, b[~b.control_field.str.startswith("school_age_")].reset_index(drop=True))
    a, b = pair("parts_targets.csv")
    pd.testing.assert_frame_equal(a, b[a.columns], check_exact=True)
    a, b = pair("metrics.csv", index_col="control_field")
    df = a.join(b[["abs_err", "sq_err", "n_accurate", "max_err"]], rsuffix="_on")
    assert df.abs_err_on.notna().all()
    df["delta"] = df.abs_err_on - df.abs_err
    df.to_csv(ROOT / "control_comparison.csv")
    print(
        "Common controls: wins, ties, losses",
        (df.delta < -1e-6).sum(),
        (df.delta.abs() <= 1e-6).sum(),
        (df.delta > 1e-6).sum(),
    )
    for col in ["geography", "group"]:
        agg = df.groupby(col, dropna=False)[
            ["target", "abs_err", "abs_err_on", "delta", "sq_err", "sq_err_on", "n_rows"]
        ].sum()
        print(agg.round(3).to_string())
    print("worst", df.nlargest(7, "delta").delta.to_dict())
    print("best", df.nsmallest(7, "delta").delta.to_dict())
    ages = pair("school_by_age.csv")
    equal = ages[0][["kreis", "age_band", "share_with"]].equals(ages[1][["kreis", "age_band", "share_with"]])
    assert equal
    print("ages improved", sum(ages[0].gap_pp.abs() > ages[1].gap_pp.abs()))
    a, b = pair("kreis_actual.csv", index_col="KREIS")
    ref = pd.read_csv(old / "kreis_targets.csv", index_col="KREIS")
    for prefix in [
        "work_by_employment_",
        "work_time_class_",
        "student_education_",
        "schulabschluss_",
        "beruflabschluss_",
    ]:
        cols = [c for c in a.columns if c.startswith(prefix)]
        print(
            prefix,
            "MAE counts",
            abs(a[cols] - ref[cols]).to_numpy().mean(),
            abs(b[cols] - ref[cols]).to_numpy().mean(),
        )
    print(
        "late days by solve district",
        pd.concat([x.work_time_class_late_KREIS for x in (ref, a, b)], axis=1).round(1).to_string(),
    )


if __name__ == "__main__":
    for arm in ARMS:
        if arm == "probe":
            audit(ROOT / "off", False)
        elif arm == "compare":
            compare()
        else:
            assert arm in ["on", "off"]
            audit(ROOT / arm, True)
