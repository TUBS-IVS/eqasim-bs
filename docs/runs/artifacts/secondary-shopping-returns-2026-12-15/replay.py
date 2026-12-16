"""Paired daily-shopping destination replay, using only the archived run's cached inputs."""
import argparse
import gc
import importlib.metadata
import os
import pickle
import sys
from copy import copy
from multiprocessing import get_context
from pathlib import Path

import chainsolvers as cs
from chainsolvers import io as cs_io
import numpy as np
import pandas as pd
import yaml

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from scripts import calibrate_secondary_scorer as cal
from braunschweig.synthesis.locations import passive_joint_links as joint
from braunschweig.synthesis.locations import secondary_chainsolvers as sc
from braunschweig.synthesis.locations.secondary_chainsolvers.parallel_solving import _derive_shard_seed
from braunschweig.synthesis.locations.secondary_chainsolvers.distance_sampling import _sample_leg_distance

OUT = Path(os.environ["REPLAY_SCRATCH"]).resolve(strict=True)
if not OUT.is_dir() or OUT.stat().st_mode & 0o077 or OUT.is_relative_to(ROOT):
    raise ValueError("Use a private working directory outside the repository")
if not __debug__:
    raise RuntimeError("Run with assertions enabled")
os.umask(0o077)
CACHE = ROOT.parent / "cache"
TRIP_FILE = "braunschweig.synthesis.portal_trips.trips_final__421be153e6676cec00582d10ec7a80f4.p"
RUN = yaml.safe_load((CACHE / ".merged_config.yml").read_text())
assert "f3301926" in importlib.metadata.distribution("chainsolvers").read_text("direct_url.json")
assert RUN["config"]["random_seed"] == 1234


def project():
    """Limit peak RAM by retaining only trip columns read during the two passes."""
    trips = pd.read_pickle(CACHE / TRIP_FILE)
    fields = ("person_id trip_index mode preceding_purpose following_purpose departure_time arrival_time "
              "W_ID W_ZWD W_ZWECK passive_pair_status passive_pair_adult_p_id passive_pair_adult_w_id "
              "is_synthetic_closure is_first_trip is_last_trip wegkm_imp").split()
    assert len(trips) == 3427207
    with (OUT / "trips.pkl").open("xb") as stream:
        pickle.dump({k: trips[k].copy(deep=False).array for k in fields}, stream, protocol=5)
        pickle.dump(trips.index, stream, protocol=5)


def mid_trip_columns(directory):
    """Project the archived comma-separated MiD delivery onto the deciders' input fields."""
    cols = ("H_ID P_ID W_ID W_ZWECK W_ZWD W_GEW hvm_imp kernwo W_RBW W_SZS W_SZM W_AZS W_AZM "
            "wegmin_imp1 wegkm_imp W_SO1 W_FOLGETAG").split()
    return pd.read_csv(Path(directory) / "MiD2023_Wege.csv", usecols=cols, low_memory=False)


def collapse():
    ctx = cal.CachedStageContext(str(CACHE), RUN, sc.configure)
    with (OUT / "trips.pkl").open("rb") as stream:
        trips = pd.DataFrame(pickle.load(stream), index=pickle.load(stream))
    trips = trips.sort_values(["person_id", "trip_index"])
    trips["travel_time"] = trips["arrival_time"] - trips["departure_time"]
    print("ordered", len(trips))
    _, loop, _ = sc._flag_loop_trips(ctx, trips, mid_trip_columns)
    print("loops", loop.sum())
    assert loop.sum() == 71738
    people = ctx.stage("synthesis.population.sampled")
    links, _, _ = sc._passive_joint_link_table(
        people[["person_id", "household_id", "source_H_ID", "source_P_ID", "HP_ALTER"]], trips,
        surrogate_enabled=ctx.config(joint.KEY_SURROGATE_ENABLED),
        max_gap_minutes=ctx.config(joint.KEY_SURROGATE_MAX_GAP_MINUTES),
        min_age_years=ctx.config(joint.KEY_SURROGATE_MIN_AGE_YEARS),
        require_same_purpose=ctx.config(joint.KEY_SURROGATE_REQUIRE_SAME_PURPOSE))
    print("links", len(links))
    assert len(links) == 11421
    trips = trips[["person_id", "trip_index", "mode", "travel_time", "preceding_purpose",
                   "following_purpose", "is_first_trip", "is_last_trip", "is_synthetic_closure"]]
    gc.collect()
    trips, linked, anchors = sc._apply_escort_household_link(ctx, trips)
    portal = ctx.stage(sc.PORTAL_ANCHORS_STAGE)
    sc._require_anchors_for_outside_trips(portal, trips)
    anchors, gates = sc._apply_portal_anchors(portal, anchors)
    c = sc._collapse_loops_and_move_anchors(trips, loop, activity_anchors=anchors,
                                            linked_location_rows=linked, portal_location_rows=gates, links=links)
    assert len(c.loop_table) == 71034
    print("collapsed", len(c.trips))
    with (OUT / "collapsed.pkl").open("xb") as stream:
        pickle.dump((c.trips, c.activity_anchors, c.links, c.index_map), stream, protocol=5)


def prepare():
    """Replay plan draws in order. Resolve passive anchors from archived adult destinations."""
    ctx = cal.CachedStageContext(str(CACHE), RUN, sc.configure)
    with (OUT / "collapsed.pkl").open("rb") as stream:
        trips, anchors, links, index_map = pickle.load(stream)
    primary, crs = sc._prepare_primary(ctx)
    assert crs.to_epsg() == 25832
    shared = sc._build_shared_solve_state(ctx, crs, mid_wege_loader=mid_trip_columns)
    assert shared["solver_name"] == "carla_sample" and shared["n_shards"] == 62
    assert shared["fallback_strategy"] == "rda"
    assert shared["scorer_spec"]["attr_transform"] == "linear"
    assert shared["scorer_spec"]["_cs_parameters"] is None
    print("distributions", list(shared["distance_distributions"]))
    homes = ctx.stage("synthesis.population.spatial.home.locations").set_index("household_id")
    people = ctx.stage("synthesis.population.sampled").set_index("person_id")
    home_by_person = people.household_id.map(cal.ags_from_ars(homes.commune_id))
    cand = shared["df_secondary"]
    municipalities = cal.ags_from_ars(cand.commune_id).set_axis(cand.location_id.astype(str))
    assert municipalities.index.is_unique and not municipalities.isna().any()
    cached, _ = ctx.stage("braunschweig.synthesis.locations.secondary_chainsolvers")
    placed = cached.loc[cached.loop_origin.isna(), ["person_id", "activity_index", "location_id", "geometry"]].copy()
    placed["activity_index"] = sc.loops.to_collapsed_activity_index(
        placed.person_id.to_numpy(), placed.activity_index.to_numpy(), index_map, what="production anchors")
    choice = placed.set_index(["person_id", "activity_index"]).location_id
    assert choice.index.is_unique
    selected_areas = cal.load_covered_municipalities(cal.DEFAULT_SRV_COVERED_MUNICIPALITIES)
    streams = []
    rng = shared["random"]

    def capture(frame, primary, fixed, shared, *, pass_label):
        number = len(streams) + 1
        print("rebuilding", pass_label)
        problems = list(sc.find_assignment_problems(frame, primary, activity_anchors=fixed))
        shadow = np.random.RandomState()
        shadow.set_state(rng.get_state())
        plans, meta, unbounded, stats, _ = sc._build_plans_df(
            problems, shared["distance_distributions"], shared["leisure_corr"], rng,
            shop_subtype_decider=shared["shop_subtype_decider"],
            leisure_subtype_decider=shared["leisure_subtype_decider"],
            other_subtype_decider=shared["other_subtype_decider"],
            escort_location_decider=shared["escort_location_decider"],
            escort_distance_by_type=shared["escort_distance_factor_map"] is not None,
            srv_location_decider=shared["srv_location_decider"])
        print("plans", len(problems), len(meta), len(plans), stats["shop_daily"])
        assert (len(problems), len(meta), len(plans)) == [(845280, 840407, 1970914), (3782, 3777, 7974)][number-1]
        uniforms = shadow.random_sample(len(plans))
        assert shadow.get_state()[2] == rng.get_state()[2]
        np.testing.assert_array_equal(shadow.get_state()[1], rng.get_state()[1])
        if "index" not in shared["rda_index_cache"]:
            shared["rda_index_cache"]["index"] = sc._build_rda_candidate_index(shared["df_fallback"])
        sc._rda_fallback_place(problems, unbounded, shared["rda_index_cache"]["index"],
                               shared["distance_distributions"], shared["leisure_corr"], rng, crs)
        base_seed = int(rng.randint(0, 2**31 - 1))
        daily = plans.to_act_type.eq("shop_daily").to_numpy()
        indices = np.flatnonzero(daily)
        problem_numbers = plans["_problem_idx"].to_numpy()[indices]
        leg = plans["_leg_index"].to_numpy()[indices]
        selected = [problems[i] for i in problem_numbers]
        visits = pd.DataFrame({
            "row": indices, "person_id": [p["person_id"] for p in selected],
            "activity_index": np.asarray([p["activity_index"] for p in selected]) + leg,
            "size": [p["size"] for p in selected], "leg": leg,
            "out_mode": [p["modes"][i] for p, i in zip(selected, leg)],
            "out_s": [p["travel_times"][i] for p, i in zip(selected, leg)],
            "next_mode": [p["modes"][i+1] for p, i in zip(selected, leg)],
            "next_s": [p["travel_times"][i+1] for p, i in zip(selected, leg)],
            "u_out": uniforms[indices], "u_next": uniforms[indices+1],
            "out_m": plans.distance_meters.to_numpy()[indices],
            "next_m": plans.distance_meters.to_numpy()[indices+1]})
        assert len(visits) == stats["shop_daily"]
        keys = pd.MultiIndex.from_frame(visits[["person_id", "activity_index"]])
        visits["chosen"] = choice.reindex(keys).to_numpy()
        visits["home"] = visits.person_id.map(home_by_person)
        visits["destination"] = visits.chosen.map(municipalities)
        assert not visits[["chosen", "home", "destination"]].isna().any().any()
        shop_trips = frame.loc[frame.following_purpose.eq("shop") | frame.preceding_purpose.eq("shop")]
        incoming = shop_trips.set_index(["person_id", "trip_index"])
        before = pd.MultiIndex.from_arrays([visits.person_id, visits.activity_index-1])
        assert incoming.following_purpose.reindex(before).eq("shop").all()
        assert incoming.preceding_purpose.reindex(keys).eq("shop").all()
        visits["from_home"] = incoming.preceding_purpose.reindex(before).eq("home").to_numpy()
        visits["to_home"] = incoming.following_purpose.reindex(keys).eq("home").to_numpy()
        visits["synthetic"] = incoming.is_synthetic_closure.reindex(keys).to_numpy()
        visits["covered"] = visits.home.isin(selected_areas)
        visits["direct"] = visits.from_home & visits.to_home
        assert visits.loc[visits.direct, "size"].eq(1).all()
        print("visits", number, base_seed, len(visits), visits.covered.sum(), (visits.direct & visits.covered).sum())
        plans = sc._plans_frame_for_solver(plans)
        with (OUT / f"plans{number}.pkl").open("wb") as stream:
            pickle.dump((plans, visits, base_seed), stream, protocol=5)
        streams.append(len(visits))
        adults = placed.loc[placed.person_id.isin(links.adult_person_id)]
        return adults if number == 1 else adults.iloc[:0], pd.DataFrame(), {}

    _, _, _, resolved = sc._compose_two_pass(trips, primary, anchors, links, shared, solve=capture)
    assert resolved["n_resolved"] == 11421 and sum(streams) == 241186
    with (OUT / "state.pkl").open("wb") as stream:
        pickle.dump((shared["locations_df"], municipalities, shared["scorer_spec"],
                     shared["distance_distributions"], shared["leisure_corr"]), stream, protocol=5)
    print("prepared", streams)



# The legacy and new model use exactly the same global potential/distance pair.
# Solve intervening problems in order to preserve exact production random states.
class Quantile:
    def __init__(self, value):
        self.value = value

    def random_sample(self):
        return self.value


def alternatives(row):
    """Reuse the actual second uniform even when changing its distribution."""
    def sample(layer, mode, seconds, u):
        return _sample_leg_distance(DISTRIBUTIONS, mode, seconds, layer, CORRECTION, Quantile(u))

    assert sample("other", row.next_mode, row.next_s, row.u_next) == row.next_m
    assert sample("shop_daily", row.out_mode, row.out_s, row.u_out) == row.out_m
    return {
        "other": row.next_m,
        "rank": sample("other", row.next_mode, row.next_s, row.u_out),
        "home": sample("home", row.next_mode, row.next_s, row.u_next),
        "daily": sample("shop_daily", row.next_mode, row.next_s, row.u_next),
        "independent": sample("shop_daily", row.out_mode, row.out_s, row.u_next),
        "shared": row.out_m,
    }


def evaluate(task):
    number, shard, lo, hi, seed = task
    plans, visits = DATA[number]
    subset = visits[(visits.row >= lo) & (visits.row < hi)]
    name = OUT / f"full-{number}-{shard:02d}.pkl"
    if name.exists():
        return
    solver = copy(CONTEXT.solver)
    solver.rng = np.random.default_rng(_derive_shard_seed(seed, shard))
    # A unique person in chainsolvers is one bounded assignment problem.
    frame = plans.iloc[lo:hi]
    chains = cs_io.segment_plans(cs_io.convert_to_segmented_plans(
        frame, required_leg_fields=solver.required_leg_fields()))
    index = dict(zip(plans.unique_leg_id.iloc[subset.row], subset.itertuples(index=False)))
    answers = []
    for (segment,) in chains.values():
        state = solver.rng.bit_generator.state
        rows = [index[leg.unique_leg_id] for leg in segment if leg.unique_leg_id in index]
        if not rows:
            solver.scorer = SCORERS["linear"]
            solver.solve_segment(segment)
            continue
        direct = rows[0].direct
        if direct:
            assert len(segment) == 2 and np.array_equal(segment[0].from_location, segment[1].to_location)
        measures = [{"row": r.row} for r in rows]
        returns = alternatives(rows[0]) if direct else {"other": segment[-1].distance}
        for arm, desired in returns.items():
            legs = (*segment[:-1], segment[-1]._replace(distance=desired))
            for transform, scorer in SCORERS.items():
                solver.scorer = scorer
                solver.rng.bit_generator.state = state
                placed, _ = solver.solve_segment(legs)
                if arm == "other" and transform == "linear":
                    next_state = solver.rng.bit_generator.state
                for r, values in zip(rows, measures):
                    chosen = placed[r.leg].to_act_identifier
                    if arm == "other" and transform == "linear":
                        values["matched"] = chosen == r.chosen
                    key = f"{transform}_{arm}"
                    values[key] = MUNICIPALITIES[chosen] != r.home
                    if direct:
                        values[arm + "_m"] = desired
                        values[key + "_m"] = float(np.linalg.norm(placed[0].to_location - placed[0].from_location))
        solver.rng.bit_generator.state = next_state
        answers.extend(measures)
    assert len(answers) == len(subset)
    result = pd.DataFrame(answers)
    print("solved", number, shard, len(answers), "different from archived", (~result.matched).sum(), flush=True)
    result.to_pickle(name.with_suffix(".tmp"))
    name.with_suffix(".tmp").rename(name)


def solve(workers):
    global CONTEXT, DATA, SCORERS, MUNICIPALITIES, DISTRIBUTIONS, CORRECTION
    with (OUT / "state.pkl").open("rb") as stream:
        locations, municipalities, spec, DISTRIBUTIONS, CORRECTION = pickle.load(stream)
    MUNICIPALITIES = municipalities.to_dict()
    spec.pop("_cs_parameters")
    assert spec["pot_weight"] == spec["dist_dev_weight"] == 1 and not spec["activity_weights"]
    SCORERS = {t: sc.build_scorer(**{**spec, "attr_transform": t}) for t in ("linear", "log")}
    CONTEXT = cs.setup(locations_df=locations, solver="carla_sample", scorer=SCORERS["linear"], rng_seed=1234)
    assert CONTEXT.solver.config.number_of_branches == 1
    print("initialized", CONTEXT.solver.config)
    tasks = []
    DATA = {}
    for number in [1, 2]:
        plans, visits, seed = pd.read_pickle(OUT / f"plans{number}.pkl")
        visits = visits.loc[visits.covered]
        DATA[number] = plans, visits
        starts = np.flatnonzero(~plans.unique_person_id.duplicated())
        edges = [s[0] for s in np.array_split(starts, 62)] + [len(plans)]
        for i in range(62):
            if visits.row.between(edges[i], edges[i+1]-1).any():
                tasks.append((number, i, edges[i], edges[i+1], seed))
    gc.collect()
    gc.freeze()
    with get_context("fork").Pool(workers) as pool:
        for _ in pool.imap_unordered(evaluate, tasks):
            pass


def summarize():
    """Only print aggregates. Require complete keyed reproduction of the control."""
    with (OUT / "state.pkl").open("rb") as stream:
        distributions = pickle.load(stream)[3]
    for purpose in ("shop_daily", "other", "home"):
        for mode, data in distributions[purpose].items():
            cells = data["distributions"]
            assert all(np.all(np.diff(c["values"]) >= 0) for c in cells)
            inversions = sum(np.any(np.diff(c["cdf"]) < 0) for c in cells)
            if inversions:
                print("non-monotone thresholds", purpose, mode, inversions, len(cells))
    parts = []
    for number in [1, 2]:
        _, visits, _ = pd.read_pickle(OUT / f"plans{number}.pkl")
        arms = pd.concat(pd.read_pickle(f) for f in sorted(OUT.glob(f"full-{number}-*.pkl")))
        rows = visits.loc[visits.covered].merge(arms, how="outer", on="row", validate="1:1", indicator=True)
        assert rows._merge.eq("both").all()
        parts.append(rows)
    v = pd.concat(parts, ignore_index=True)
    d = v.loc[v.direct]
    assert len(v) == 170927 and len(d) == 81942
    print("sample, direct, matched", len(v), len(d), v.matched.sum())
    assert v.matched.all() and v.linear_other.eq(v.destination.ne(v.home)).all()
    ref = cal.load_srv_destination_shares(cal.DEFAULT_SRV_DESTINATION_SHARES)
    own = ref.loc[ref.activity_group.eq("shop_daily") & ref.home_area.eq("all"), "share_own_municipality"].item()
    target = 1 - own
    print("target", target, "synthetic", d.synthetic.sum())
    print("outbound median", d.out_m.median())
    for arm in ("other", "rank", "home", "daily", "independent", "shared"):
        deviation = abs(d.out_m - d[arm + "_m"])
        print(arm, "return median", d[arm + "_m"].median(), "absolute gap median, mean, >1km",
              deviation.median(), deviation.mean(), (deviation > 1000).sum())
    for t in ("linear", "log"):
        k = t + "_other"
        other = v.loc[~v.direct, k]
        base = d[k].astype(bool)
        print(t, "remaining", len(other), other.sum(), other.mean())
        for ends, sub in v.groupby(["from_home", "to_home"]):
            print("from home, to home", ends, len(sub), sub[k].sum(), sub[k].mean())
        for synthetic, sub in d.groupby("synthetic"):
            print("synthetic closure", synthetic, len(sub), sub[k].sum(),
                  sub[t + "_rank"].sum(), sub[t + "_shared"].sum())
        nonwalk = d.loc[d.out_mode.ne("walk") & d.next_mode.ne("walk")]
        print("neither leg walking", len(nonwalk), nonwalk[k].sum(),
              nonwalk[t + "_rank"].sum(), nonwalk[t + "_shared"].sum())
        for arm in ("other", "rank", "home", "daily", "independent", "shared"):
            key = t + "_" + arm
            assert d[key].notna().all()
            change = d[key].astype(bool)
            all_outside = change.sum() + other.sum()
            gap = v[k].mean() - target
            print(t, arm, change.sum(), all_outside, (base & ~change).sum(), (~base & change).sum(),
                  change.mean(), all_outside / len(v), 100 * (change.sum() - base.sum()) / len(v),
                  (base.sum() - change.sum()) / len(v) / gap, d[key + "_m"].median())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("project", "collapse", "prepare", "solve", "summarize"))
    parser.add_argument("--workers", type=int, default=13)
    args = parser.parse_args()
    steps = {"project": project, "collapse": collapse, "prepare": prepare,
             "solve": lambda: solve(args.workers), "summarize": summarize}
    steps[args.step]()
