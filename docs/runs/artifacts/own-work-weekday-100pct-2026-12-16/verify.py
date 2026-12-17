"""Check the D solve and compare protected resident outcomes on the trusted machine.

Run from the D checkout. Pass absolute paths to the A/B parent, C, D,
the protected v3 reference and a private report directory, in that order.
"""
from pathlib import Path
import runpy
import sys

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis import home_office_own_work as work

# The documented stdin invocation reads scripts from the measured D checkout.
ARTIFACTS = Path("docs/runs/artifacts") if __file__ == "<stdin>" else Path(__file__).resolve().parents[1]
PRIOR = ARTIFACTS / "own-work-four-status-100pct-2026-12-16"
checks = runpy.run_path(str(PRIOR / "compare.py"))
decision = runpy.run_path(str(PRIOR / "decision.py"))
require = checks["require"]
CONTROL = checks["CONTROL"]
D_REV = "a62f61d1233f50840f5f083c32492d6c3143f691"
C_REV = "d1f127a49f5155207f095d528b33f12b4ed8e587"
REFERENCE = "a0631b994ee295b755b55479344e5072806e94583e29d749b1b6de31ea42f8fd"
COLLAPSE = {
    "marginal_core_own": "marginal_own", "marginal_edge_own": "marginal_own",
    "marginal_core_other": "other", "marginal_edge_other": "other",
}


def check_parts(c, d, core_share):
    """Compare every original target, including the implicit non-visit denominator."""
    fields = {label: f"{CONTROL}_{label}_KREIS" for label in COLLAPSE}
    own = f"{CONTROL}_marginal_own_KREIS"
    other = f"{CONTROL}_other_KREIS"
    require(len(c) == len(d) == checks["N_PARTS"] and 0 < core_share < 1, "Invalid parts or calendar")
    visits = c[own]
    expected = c["employment_status_geringfuegig_KREIS"] - visits
    require((expected >= 0).all(), "Negative non-visits")
    for label, field in fields.items():
        total = visits if COLLAPSE[label] == "marginal_own" else expected
        fraction = core_share if "_core_" in label else 1 - core_share
        np.testing.assert_allclose(d[field], fraction * total, atol=1e-8, rtol=0)
    restored = d.drop(columns=list(fields.values())).copy()
    restored[own] = d[fields["marginal_core_own"]] + d[fields["marginal_edge_own"]]
    restored[other] += d[fields["marginal_core_other"]] + d[fields["marginal_edge_other"]]
    pd.testing.assert_frame_equal(c, restored, check_like=True, rtol=0, atol=1e-8)


def compare_solve(c, d):
    def pair(file):
        return [pd.read_csv(root / "quality" / file, dtype={"KREIS": str, "ars5": str},
                            float_precision="round_trip") for root in (c, d)]

    old, new = pair("inputs.csv")
    require(len(old) == len(new) == 60 and set(old) == set(new) == set(checks["HASH_INPUTS"]),
            "Unexpected batch inputs")
    exceptions = [checks["SEED"], checks["SPEC"]]
    pd.testing.assert_frame_equal(old.drop(columns=exceptions), new.drop(columns=exceptions), check_exact=True)
    seeds = []
    for root, table in zip((c, d), (old, new)):
        require(table[exceptions].nunique().eq(1).all(), "Seed or specification varies across batches")
        path = checks["work_dir"](root) / "batch_000" / checks["SEED"]
        require(archive.sha256(path) == table.iloc[0][checks["SEED"]], "Unverified seed")
        seeds.append(pd.read_csv(path, dtype=str, keep_default_na=False))
    prior, current = seeds
    eligible = current.HP_ALTER.astype(float).ge(14) & current.employment_status.eq("geringfuegig")
    labels = current.loc[eligible, CONTROL]
    require(set(labels) == set(COLLAPSE), "Missing marginal diary class")
    core = labels.str.startswith("marginal_core_")
    current[CONTROL] = current[CONTROL].replace(COLLAPSE)
    pd.testing.assert_frame_equal(prior, current, check_exact=True)
    print("Identical seed after regrouping", len(prior), "core diaries", core.sum(), "of", len(core))
    check_parts(*pair("parts_targets.csv"), core.mean())
    controls = pair("controls.csv")
    common = [x.loc[~x.control_field.str.startswith(CONTROL + "_")].reset_index(drop=True) for x in controls]
    pd.testing.assert_frame_equal(*common, check_exact=True)
    a, b = [x[x.active].set_index(["ars5", "control", "category"], verify_integrity=True).sort_index()
            for x in pair("control_fit.csv")]
    shared = [x.drop(index=CONTROL, level="control") for x in (a, b)]
    pd.testing.assert_frame_equal(*[x[["target_share", "tier"]] for x in shared], check_exact=True)
    require(len(shared[1]) == 536 and shared[1].tier.eq("hard").sum() == 320, "Incomplete common fit")
    own = b.xs(CONTROL, level="control")
    categories = {*COLLAPSE, "full_time_own", "part_time_own", "apprentice_own", "other"}
    require(set(own.index) == {(k, v) for k in checks["ZGB_KREISE"] for v in categories}, "Missing D fit")
    require(b.meets_target.isin([True, False]).all() and np.isfinite(b.realised_share).all(), "Invalid fit")
    print("Met / total", int(b.meets_target.sum()), len(b), "hard misses",
          int((~b.meets_target & b.tier.eq("hard")).sum()), "own misses", int((~own.meets_target).sum()))
    print("Maximum workplace deviation (pp)", 100 * (own.realised_share - own.target_share).abs().max())


def run(old, c, d, reference, output):
    require(Path.cwd().resolve() == (d / "eqasim-bs").resolve(), "Run from D")
    require(archive.sha256(reference) == REFERENCE, "Unexpected reference")
    ref = checks["verify_reference"](reference, old)
    municipalities = checks["read_json"](reference)["municipalities"]
    cfg, meta = checks["verify_run"](d, "on", [checks["PORTAL"]], D_REV, fresh_solve=True)
    before, cm = checks["verify_run"](c, "on", [checks["PORTAL"]], C_REV, fresh_solve=True)
    # #811 changed two settings of the later secondary location choice.
    delta = {k for k in cfg.keys() | before.keys() if cfg.get(k) != before.get(k)}
    require(delta == {"secondary_fixed_anchor_distances", "secondary_scorer_attr_transform"}
            and all(delta.isdisjoint(row["config"]) for cache in [cm, meta] for row in cache.values()),
            "Changed active input settings")
    upstream = checks["read_json"](c.parent / "upstream/pipeline.json")
    require(len(upstream) == 44 and all(cm[key]["output_hash"] == meta[key]["output_hash"]
                                        for key in upstream), "Upstream outputs changed")
    compare_solve(c, d)
    output.mkdir(exist_ok=True)
    folder = checks["checked_audit"]("D", d, meta, reference, output, checks["audit_inputs"](d, meta))
    rows = checks["matched_rows"](folder, "D", ref)
    rows.to_csv(output / "matched-d.csv", index=False)
    roots = {"D": d, "A": old / "combined/off", "B": old / "combined/on", "C": c}
    results = {}
    for arm, root in roots.items():
        source = folder if arm == "D" else c.parent / "report" / arm
        stamp = checks["read_json"](source / "reuse.json")
        require(stamp["signature"]["reference"] == REFERENCE and
                all(archive.sha256(source / name) == digest for name, digest in stamp["outputs"].items()),
                f"Unverified audit {arm}")
        checked = checks["matched_rows"](source, arm, ref)
        data = archive.read_archive(root, resident_stages=True, own_work_by_status=True)
        require(data["provenance"]["input_sha256"] == stamp["signature"]["inputs"], "Changed archive")
        decision["verify_resident_changes"](data, root)
        model = decision["rates"](data["own_work"], municipalities)
        results[arm] = model
        day = checked.loc[checked.population.eq(checks["STATUS_14PLUS"]) & checked.stage.eq(work.DAY)
                          & checked.weight_variant.eq("school_corrected")].set_index("status")
        released = day.own_share.dropna()
        np.testing.assert_allclose(released, results[arm].loc[work.DAY, released.index], rtol=0, atol=1e-10)
        print(arm, "completed day, released shares", released.to_dict(), flush=True)
        del data
    for baseline in "ABC":
        for stage in [work.PRE, work.DAY]:
            print("Higher than", baseline, stage,
                  (results["D"].loc[stage] > results[baseline].loc[stage]).to_dict())
    final = pd.DataFrame({arm: frame.loc[work.DAY] for arm, frame in results.items()})
    for weight in work.WEIGHTS:
        target = ref.xs((work.STATUS_14PLUS_DAY, weight), level=("population", "weight_variant")).own_share
        gaps = final.sub(target.loc[final.index], axis=0).abs()
        passed = decision["judge"](gaps[["A", "B", "D"]].rename(columns={"D": "C"}))
        print(weight, "original criteria", passed.to_dict())
        for arm in "ABC":
            print(weight, "closer than", arm, (gaps.D < gaps[arm]).to_dict())


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
