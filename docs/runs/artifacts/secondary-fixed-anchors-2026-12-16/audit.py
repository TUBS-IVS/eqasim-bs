"""Audit fixed-end distances against the two saved passes of the 11 December run.

Run from the archived checkout with this branch first on PYTHONPATH. REPLAY_SCRATCH
must contain the trusted private intermediates of the 15 December shopping replay.
"""
from functools import lru_cache
import os
from pathlib import Path
import pickle

import numpy as np
import pandas as pd
import yaml

from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from scripts import calibrate_secondary_scorer as cal

cache = Path.cwd().parent / "cache"
scratch = Path(os.environ["REPLAY_SCRATCH"]).resolve(strict=True)
if not __debug__ or scratch.stat().st_mode & 0o077:
    raise RuntimeError("Enable assertions and use a private scratch directory")
config = yaml.safe_load((cache / ".merged_config.yml").read_text())
context = cal.CachedStageContext(str(cache), config, sc.configure)
assert context.config("secondary_distance_by_purpose") and context.config("secondary_fixed_anchor_distances")
with (scratch / "collapsed.pkl").open("rb") as stream:
    trips, anchors, links, index_map = pickle.load(stream)
primary, crs = sc._prepare_primary(context)
assert crs.to_epsg() == 25832


@lru_cache(maxsize=1)
def mid_trip_columns(directory):
    """Same projection as the original replay, shared by every decider."""
    fields = ("H_ID P_ID W_ID W_ZWECK W_ZWD W_GEW hvm_imp kernwo W_RBW W_SZS W_SZM W_AZS W_AZM "
              "wegmin_imp1 wegkm_imp W_SO1 W_FOLGETAG").split()
    return pd.read_csv(Path(directory) / "MiD2023_Wege.csv", usecols=fields, low_memory=False)


shared = sc._build_shared_solve_state(context, crs, mid_wege_loader=mid_trip_columns)
mid_trip_columns.cache_clear()
assert shared["fixed_anchor_distances"]
cached, _ = context.stage("braunschweig.synthesis.locations.secondary_chainsolvers")
adults = cached.loc[cached.loop_origin.isna() & cached.person_id.isin(links.adult_person_id),
                    ["person_id", "activity_index", "location_id", "geometry"]].copy()
adults["activity_index"] = sc.loops.to_collapsed_activity_index(
    adults.person_id.to_numpy(), adults.activity_index.to_numpy(), index_map, what="production anchors")
del cached
index = sc._build_rda_candidate_index(shared["df_fallback"])
passes = []


def audit(frame, primary, fixed, shared, *, pass_label):
    number = len(passes) + 1
    print("rebuilding", pass_label)
    problems = list(sc.find_assignment_problems(frame, primary, activity_anchors=fixed))
    print("problems", len(problems))
    plans, meta, unbounded, stats, _ = sc._build_plans_for_pass(problems, shared)
    sc._rda_fallback_place(problems, unbounded, index, shared["distance_distributions"],
                           shared["leisure_corr"], shared["random"], crs)
    seed = int(shared["random"].randint(0, 2**31 - 1))
    original, _, original_seed = pd.read_pickle(scratch / f"plans{number}.pkl")
    assert seed == original_seed
    new = sc._plans_frame_for_solver(plans)
    pd.testing.assert_frame_equal(new.drop(columns="distance_meters"),
                                  original.drop(columns="distance_meters"), check_exact=True)
    end = new.to_x.notna().to_numpy()
    changed = new.distance_meters.to_numpy() != original.distance_meters.to_numpy()
    assert not (changed & ~end).any()
    assert end.sum() == len(meta) == sum(v for k, v in stats.items() if k.startswith("anchor_distance_"))
    single = end & plans._leg_index.eq(1).to_numpy()
    same = single & new.from_x.shift().eq(new.to_x).to_numpy() & new.from_y.shift().eq(new.to_y).to_numpy()
    assert same.sum() == stats["anchor_distance_shared"]
    assert new.distance_meters[same].eq(new.distance_meters.shift()[same]).all()
    assert np.isfinite(new.distance_meters).all()
    print("verified", number, "seed", seed, "rows", len(plans), "changed", changed.sum(),
          "shared changed", (changed & same).sum(), "unbounded", len(unbounded),
          {k: v for k, v in stats.items() if k.startswith("anchor_distance_")})
    passes.append(number)
    return adults if number == 1 else adults.iloc[:0], pd.DataFrame(), {}


_, _, _, resolved = sc._compose_two_pass(trips, primary, anchors, links, shared, solve=audit)
assert passes == [1, 2] and resolved["n_resolved"] == 11421
print("complete", resolved)
