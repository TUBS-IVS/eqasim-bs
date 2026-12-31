"""Throwaway probe: run the real PopulationSim stage on solved batches with another age weight in the household swap.

    cd CHECKOUT && PYTHONPATH=. python -B swap_probe_stage.py OUT_DIR AGE_WEIGHT RUN_YML EXPECT_MOVED EXPECT_OBJECTIVE

Starts scripts/run_synpp.py configs/base_bs.yml RUN_YML with household_swap.swap_households wrapped. The wrapper first
runs the original function with the production weights and stops unless its report equals the recorded run (EXPECT_*).
Then it runs the function with the age weight AGE_WEIGHT and hands that result to the stage, which goes on with the
income balance as usual. Nothing in the repository is changed; the cache token of the stage does not see the weight,
so the working directory of RUN_YML must be a fresh one.
"""
import json
import runpy
import sys
import time
from pathlib import Path

import braunschweig.popsim.household_swap as hs

OUT, AGE, RUN = Path(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
EXPECT = {"moved": int(sys.argv[4]), "objective_after": float(sys.argv[5])}
PRODUCTION = {"size": 3.0, "age": 1.4, "persons": 1.0, "employed": 1.4, "tenure": 2.0, "building": 2.0}
assert hs.WEIGHTS == PRODUCTION, hs.WEIGHTS
original, calls = hs.swap_households, []


def probe(combined, cells, controls_df, seed_households, seed_persons, **kwargs):
    assert not calls, "the stage is expected to call the swap once"
    calls.append(1)
    OUT.mkdir(parents=True, exist_ok=True)
    quiet = {k: v for k, v in kwargs.items() if k != "check_candidate"}  # that hook writes into the stage report
    start = time.time()
    _, control = original(combined, cells, controls_df, seed_households, seed_persons, **quiet)
    same = control["moved"] == EXPECT["moved"] and abs(control["objective_after"] - EXPECT["objective_after"]) < 1e-3
    (OUT / "control.json").write_text(json.dumps(
        dict(control, expected=EXPECT, identical=same, seconds=round(time.time() - start, 1)), indent=1, default=float))
    print(f"[swap probe] production weights: moved {control['moved']}, objective after {control['objective_after']:.4f}, "
          f"identical to the recorded run: {same}", flush=True)
    if not same:
        raise RuntimeError("[swap probe] the swap with the production weights does not reproduce the recorded run")
    hs.WEIGHTS["age"] = AGE
    try:
        swapped, report = original(combined, cells, controls_df, seed_households, seed_persons, **kwargs)
    finally:
        hs.WEIGHTS["age"] = PRODUCTION["age"]
    (OUT / "variant.json").write_text(json.dumps(dict(report, age_weight=AGE, weights=dict(PRODUCTION, age=AGE)),
                                                 indent=1, default=float))
    print(f"[swap probe] age weight {AGE}: moved {report['moved']}, objective after {report['objective_after']:.4f}",
          flush=True)
    return swapped, report


hs.swap_households = probe
sys.path.insert(0, str(Path("scripts").resolve()))  # as if the script had been started directly
sys.argv = ["scripts/run_synpp.py", "configs/base_bs.yml", RUN]
try:
    runpy.run_path("scripts/run_synpp.py", run_name="__main__")
finally:
    print(f"[swap probe] swap calls seen by the wrapper: {len(calls)}", flush=True)
