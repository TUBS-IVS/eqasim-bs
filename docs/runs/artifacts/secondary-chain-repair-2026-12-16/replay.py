"""Replay of the secondary chain repair on the cached 100 % run (issue #818): three arms, one table.

Arms: ``off``, ``redraw``, ``redraw_then_longest_leg`` (config key ``secondary_chain_repair``). ``base``
is the code before the repair (its tree first on PYTHONPATH): it only builds the plans, and ``off``
must reproduce its distances and solver seed bit for bit.

Usage, from the eqasim-bs folder of the cached run (the input paths of its configuration are relative)::

    PYTHONPATH=<base tree>   python replay.py arm base --tree <base tree> ...
    PYTHONPATH=<branch tree> python replay.py arm off  --tree <branch tree> ...   (then the two repairs)
    PYTHONPATH=<branch tree> python replay.py tables --out <scratch>

The distance layers are rebuilt with the code on PYTHONPATH and compared with the cached stage. The
archived configuration is overlaid with the ``secondary_*`` and ``braunschweig.plan_check.*`` keys of
the tree's ``configs/base_bs.yml``; every key that differs is printed and stored. All arms share plans,
first draws and solver seed. First placement pass only, as in the calibration tool. Outputs hold
aggregates (``arm_<arm>.json``, the CSV tables) and per-leg pickles that stay in the scratch folder.
"""

import argparse
import dataclasses
import glob
import json
import logging
import os
import pickle
import time

import numpy as np
import pandas as pd
import yaml

REPAIR_ARMS = ("off", "redraw", "redraw_then_longest_leg")
KEY_REPAIR = "secondary_chain_repair"
KEY_WALK_LIMIT = "braunschweig.plan_check.walk_max_distance_m"
KEY_BICYCLE_LIMIT = "braunschweig.plan_check.bicycle_max_distance_m"
OVERLAY_PREFIXES = ("secondary_", "braunschweig.plan_check.")
LAYER_STAGE = "braunschweig.popsim.distance_distributions"
TRIPS_STAGE = "synthesis.population.trips.final"
#: Feasible up to rounding, for the first draw and the final distances (FEASIBILITY_TOLERANCE_M of the module).
TOLERANCE_M = 1e-6
WEGE_COLUMNS = ("H_ID P_ID W_ID W_ZWECK W_ZWD W_GEW hvm_imp kernwo W_RBW W_SZS W_SZM W_AZS W_AZM wegmin_imp1 "
                "wegkm_imp W_SO1 W_FOLGETAG").split()


def run_config(cache, tree):
    """The archived run configuration with the production keys of ``tree``; returns it and the changes."""
    with open(os.path.join(cache, ".merged_config.yml"), encoding="utf-8") as stream:
        run = yaml.safe_load(stream)
    with open(os.path.join(tree, "configs", "base_bs.yml"), encoding="utf-8") as stream:
        production = yaml.safe_load(stream)["config"]
    config, changes = dict(run["config"]), {}
    for key, value in production.items():
        if key.startswith(OVERLAY_PREFIXES) and config.get(key, "<absent>") != value:
            changes[key] = [config.get(key, "<absent>"), value]
            config[key] = value
    return dict(run, config=config), changes


def rebuild_layers(cal, dd, cache, run, scratch):
    """Distance layers from the code on PYTHONPATH; the pooled values must equal the cached stage."""
    context = cal.CachedStageContext(cache, run, dd.configure)
    os.makedirs(scratch, exist_ok=True)
    context.path = lambda: scratch
    layers = dd.execute(context)
    cached = pd.read_pickle(glob.glob(os.path.join(cache, LAYER_STAGE + "__*.p"))[0])
    equal = all(np.array_equal(a["cdf"], b["cdf"]) and np.array_equal(a["values"], b["values"])
                for purpose in cached for mode in cached[purpose]
                for a, b in zip(cached[purpose][mode]["distributions"], layers[purpose][mode]["distributions"]))
    if not equal:
        raise RuntimeError("the rebuilt pooled distance layers differ from the cached stage")
    return layers


def build_inputs(args):
    from braunschweig.popsim import distance_distributions as dd
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    from scripts import calibrate_secondary_scorer as cal

    tree = os.path.realpath(args.tree)
    if not os.path.realpath(sc.__file__).startswith(tree + os.sep):
        raise RuntimeError("the stage code comes from %s, not from --tree %s" % (sc.__file__, tree))
    run, changes = run_config(args.cache, tree)
    print("CONFIG CHANGES", json.dumps(changes, default=str), flush=True)
    if args.arm != "base":
        run["config"][KEY_REPAIR] = args.arm
    context = cal.CachedStageContext(args.cache, run, sc.configure)
    context._stages[LAYER_STAGE] = rebuild_layers(cal, dd, args.cache, run,
                                                  os.path.join(args.out, "layers_" + args.arm))
    # trips.final of the run, pickled as two objects (data, index): the stage file itself is cleaned up.
    with open(args.trips, "rb") as stream:
        data = pickle.load(stream)
        trips = pd.DataFrame(data, index=pickle.load(stream))
    context._stages[context._aliases.get(TRIPS_STAGE, TRIPS_STAGE)] = trips
    memo = {}

    def load_wege(directory):
        if directory not in memo:
            memo[directory] = pd.read_csv(os.path.join(directory, "MiD2023_Wege.csv"), usecols=WEGE_COLUMNS,
                                          low_memory=False)
        return memo[directory]

    sc._shared_mid_wege_loader = lambda: load_wege
    build, seconds = sc._build_plans_for_pass, []

    def timed(*a, **k):
        start = time.perf_counter()
        result = build(*a, **k)
        seconds.append(time.perf_counter() - start)
        return result

    sc._build_plans_for_pass = timed
    inputs = cal.prepare_inputs(context)
    region = {k: v for k, v in inputs.diagnostics["subtype_draws"].items() if k.startswith(("region", "anchor"))}
    print("COUNTS", args.arm, region, flush=True)
    if not any(v > 0 for k, v in region.items() if k.startswith("region")):
        raise RuntimeError("no leg took a region factor: the layers carry none, the replay would be wrong")
    return cal, run, changes, inputs, region, seconds[0]


def chain_frame(inputs):
    """Chain number, gap (m), first and last row of each chain, in plan order."""
    plans = inputs.plans_df
    problem = inputs.legs["problem_idx"].to_numpy()
    first = np.flatnonzero(np.r_[True, problem[1:] != problem[:-1]])
    last = np.r_[first[1:], len(problem)] - 1
    gap = np.hypot(plans["to_x"].to_numpy(float)[last] - plans["from_x"].to_numpy(float)[first],
                   plans["to_y"].to_numpy(float)[last] - plans["from_y"].to_numpy(float)[first])
    return first, last, gap


def infeasibility(distance_m, first, gap):
    """``calculate_feasibility`` of every chain at once (m)."""
    total = np.add.reduceat(distance_m, first)
    longest = np.maximum.reduceat(distance_m, first)
    return np.maximum(np.maximum(gap - total, 2.0 * longest - total - gap), 0.0)


def mode_class(modes, chain, n_chains):
    def every(allowed):
        return np.bincount(chain, weights=~np.isin(modes, allowed), minlength=n_chains) == 0
    return np.select([every(["walk"]), every(["walk", "bicycle", "bike"]), every(["car", "car_passenger", "pt"])],
                     ["walk", "non_motorised", "motorised"], "mixed")


def run_arm(args):
    cal, run, changes, inputs, region, build_seconds = build_inputs(args)
    plans = inputs.plans_df
    distance_m = plans["distance_meters"].to_numpy(float)
    reference = os.path.join(args.out, "base.pkl")
    if args.arm == "base":
        with open(reference, "wb") as stream:
            pickle.dump(dict(ids=plans["unique_leg_id"].to_numpy(), distance=distance_m.tobytes(),
                             acts=plans["to_act_type"].to_numpy(), seed=inputs.base_seed), stream)
        print("BASE plans", len(plans), "seed", inputs.base_seed, "build seconds", round(build_seconds, 1))
        return
    with open(reference, "rb") as stream:
        base = pickle.load(stream)
    first_draw = np.frombuffer(base["distance"], dtype=float)
    if not np.array_equal(base["ids"], plans["unique_leg_id"].to_numpy()):
        raise RuntimeError("the plans of the arm and of the base code hold different legs")
    first, last, gap = chain_frame(inputs)
    size = last - first + 1
    chain = np.repeat(np.arange(len(first)), size)
    before, after = infeasibility(first_draw, first, gap), infeasibility(distance_m, first, gap)
    # A direct round trip is two legs of one shared distance; it is feasible and the repair skips it.
    direct = (size == 2) & (plans["to_x"].to_numpy(float)[last] == plans["from_x"].to_numpy(float)[first]) & (
        plans["to_y"].to_numpy(float)[last] == plans["from_y"].to_numpy(float)[first])
    fits = before <= TOLERANCE_M
    checks = dict(
        seed_equal_base=bool(inputs.base_seed == base["seed"]),
        distances_equal_base=bool(distance_m.tobytes() == base["distance"]),
        activities_equal_base=bool(np.array_equal(base["acts"], plans["to_act_type"].to_numpy())),
        feasible_chains_unchanged=bool(np.array_equal(distance_m[fits[chain]], first_draw[fits[chain]])),
        n_infeasible_beyond_tolerance=int((after > TOLERANCE_M).sum()))
    print("CHECKS", args.arm, checks, flush=True)
    classes = mode_class(inputs.legs["mode"].to_numpy(str), chain, len(first))
    chains = pd.DataFrame(dict(
        kind=np.where(direct, "direct_round_trip", np.where(gap < 1.0, "same_point", "different_ends")),
        mode_class=classes, infeasible_first=before > TOLERANCE_M, infeasible_final=after > TOLERANCE_M,
        all=1))
    table = chains.groupby(["kind", "mode_class"], as_index=False)[["all", "infeasible_first", "infeasible_final"]].sum()

    inputs.solver_settings = dataclasses.replace(inputs.solver_settings, configured_procs=args.workers)
    spec = cal.scorer_spec_for(inputs, {})
    start = time.perf_counter()
    result, failed = cal.solve_plans(inputs, spec)
    solve_seconds = time.perf_counter() - start
    legs = cal.measure_legs(inputs, result, failed)
    # Every leg of a chain, the one to its fixed end included, with the tool's own measurement.
    every = cal.measure_legs(dataclasses.replace(inputs, legs=inputs.legs.assign(is_secondary=True)), result, failed)
    position = pd.Series(np.arange(len(plans)), index=plans["unique_leg_id"].to_numpy())
    row = every["unique_leg_id"].map(position).to_numpy()
    limits = {"walk": float(run["config"][KEY_WALK_LIMIT]), "bicycle": float(run["config"][KEY_BICYCLE_LIMIT])}
    placed = pd.DataFrame(dict(
        row=row, chain=chain[row], mode=every["mode"].to_numpy(str), kind=chains["kind"].to_numpy()[chain[row]],
        mode_class=classes[chain[row]], secondary=inputs.legs["is_secondary"].to_numpy()[row],
        infeasible_first=chains["infeasible_first"].to_numpy()[chain[row]], desired_km=every["desired_km"].to_numpy(),
        first_draw_km=first_draw[row] / 1000.0, realised_km=every["realised_km"].to_numpy()))
    placed["gap_km"] = (placed["realised_km"] - placed["desired_km"]).abs()
    # Straight line against the limit, strictly above, as the plan check compares it.
    placed["beyond_limit"] = placed["realised_km"] * 1000.0 > placed["mode"].map(limits).fillna(np.inf)
    placed["desired_beyond_limit"] = placed["desired_km"] * 1000.0 > placed["mode"].map(limits).fillna(np.inf)
    placed.to_pickle(os.path.join(args.out, "placed_%s.pkl" % args.arm))

    from braunschweig.calibration.targets import _w12_row_to_band_shares
    mid_dir = os.path.join(args.tree, "eqasim-data", "data", "braunschweig", "mid")
    emd = cal.w12_emd_by_purpose(legs, cal.load_w12_band_shares(mid_dir))
    escort = legs.loc[legs["main_purpose"] == "escort"]
    if len(escort):
        row_w12 = pd.read_csv(os.path.join(mid_dir, "mid2023_W12_triplength_by_purpose.csv"), comment="#").set_index(
            "hauptwegezweck").loc["Begleitung"]
        routed, networks = np.empty(len(escort)), escort["mode"].map(cal.mode_to_network).to_numpy()
        for network in np.unique(networks):
            mask = networks == network
            routed[mask] = cal.circuity.euclidean_to_routed(escort["realised_km"].to_numpy(float)[mask], network,
                                                            mode="constant")
        emd["escort"] = float(cal.emd_on_bands(cal.w12_band_shares(routed), _w12_row_to_band_shares(row_w12)))
    covered = cal.load_covered_municipalities(os.path.join(args.tree, cal.DEFAULT_SRV_COVERED_MUNICIPALITIES))
    srv = cal.load_srv_destination_shares(os.path.join(args.tree, cal.DEFAULT_SRV_DESTINATION_SHARES))
    trips = cal.model_trips(legs, covered, inputs.fixed_legs, home_ags_by_household=inputs.home_ags_by_household)
    leave = cal.leave_home_comparison(srv, cal.destination_shares(trips, "weight", min_cell_trips=30, n_replicates=50,
                                                                  seed=1))
    leave.to_csv(os.path.join(args.out, "leave_home_%s.csv" % args.arm), index=False)
    table.assign(arm=args.arm).to_csv(os.path.join(args.out, "chains_%s.csv" % args.arm), index=False)
    report = dict(arm=args.arm, checks=checks, config_changes=changes, limits_m=limits, scorer={
        k: v for k, v in inputs.scorer_config.items()}, region_counts=region, plan_build_seconds=build_seconds,
        solve_seconds=solve_seconds, failed_chains=len(failed), w12_emd=emd,
        chain_repair=inputs.diagnostics.get("chain_repair"),
        n_direct_round_trips=int(direct.sum()), n_chains=int((~direct).sum()))
    with open(os.path.join(args.out, "arm_%s.json" % args.arm), "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=1, default=str)
    print("DONE", args.arm, json.dumps(report, default=str), flush=True)


def leg_rows(placed, arm):
    """Placement gap and plan-check share of the arm's legs, by leg set, mode and chain set."""
    chains = placed["kind"] != "direct_round_trip"
    rows = []
    for leg_set, in_set in (("all_legs", np.ones(len(placed), bool)), ("secondary_legs", placed["secondary"])):
        for chain_set, in_chains in (("chains", chains), ("chains_infeasible_at_first_draw",
                                                          chains & placed["infeasible_first"]),
                                     ("with_direct_round_trips", np.ones(len(placed), bool))):
            for mode in ("all", "walk", "bicycle", "car", "car_passenger", "pt"):
                legs = placed.loc[in_set & in_chains & (True if mode == "all" else placed["mode"] == mode)]
                if legs.empty:
                    continue
                rows.append(dict(arm=arm, leg_set=leg_set, chain_set=chain_set, mode=mode, n=len(legs),
                                 mean_first_draw_km=legs["first_draw_km"].mean(), mean_desired_km=legs["desired_km"].mean(),
                                 mean_realised_km=legs["realised_km"].mean(), mean_gap_km=legs["gap_km"].mean(),
                                 share_beyond_plan_check_limit=legs["beyond_limit"].mean(),
                                 n_beyond_plan_check_limit=int(legs["beyond_limit"].sum()),
                                 share_desired_beyond_plan_check_limit=legs["desired_beyond_limit"].mean()))
    return rows


def tables(args):
    """Collect the arms into the committed tables and print the rows the criteria of the spec need."""
    reports, legs, changed = {}, [], []
    for arm in REPAIR_ARMS:
        with open(os.path.join(args.out, "arm_%s.json" % arm), encoding="utf-8") as stream:
            reports[arm] = json.load(stream)
        placed = pd.read_pickle(os.path.join(args.out, "placed_%s.pkl" % arm))
        legs += leg_rows(placed, arm)
        moved = placed.loc[placed["desired_km"] != placed["first_draw_km"]]
        changed.append(moved.groupby(["kind", "mode_class", "mode"], as_index=False).agg(
            n=("row", "size"), n_desired_beyond_plan_check_limit=("desired_beyond_limit", "sum"),
            n_realised_beyond_plan_check_limit=("beyond_limit", "sum"), mean_first_draw_km=("first_draw_km", "mean"),
            mean_desired_km=("desired_km", "mean")).assign(arm=arm))
    legs = pd.DataFrame(legs)
    legs.round(6).to_csv(os.path.join(args.out, "legs_by_mode.csv"), index=False)
    pd.concat(changed).round(6).to_csv(os.path.join(args.out, "changed_legs.csv"), index=False)
    pd.concat([pd.read_csv(os.path.join(args.out, "chains_%s.csv" % a)) for a in REPAIR_ARMS]).to_csv(
        os.path.join(args.out, "chains_by_type_and_mode_class.csv"), index=False)
    pd.concat([pd.read_csv(os.path.join(args.out, "leave_home_%s.csv" % a)).assign(arm=a) for a in REPAIR_ARMS]).round(
        6).to_csv(os.path.join(args.out, "leave_home_vs_srv.csv"), index=False)
    outcomes = []
    for arm, report in reports.items():
        repair = report["chain_repair"] or {}
        for level, groups in (("overall", {"all": repair.get("outcomes")}), ("chain_type", repair.get("by_chain_type")),
                              ("mode_class", repair.get("by_mode_class"))):
            for group, counts in (groups or {}).items():
                if counts:
                    outcomes.append(dict(arm=arm, level=level, group=group, **counts))
    pd.DataFrame(outcomes).to_csv(os.path.join(args.out, "repair_outcomes.csv"), index=False)
    summary = pd.DataFrame([dict(arm=a, plan_build_seconds=r["plan_build_seconds"], solve_seconds=r["solve_seconds"],
                                 failed_chains=r["failed_chains"], **r["checks"],
                                 **{"w12_emd_" + k: v for k, v in r["w12_emd"].items()}) for a, r in reports.items()])
    summary.to_csv(os.path.join(args.out, "arms.csv"), index=False)
    print(summary.T.to_string())
    print(legs.loc[legs["mode"].isin(["all", "walk"])].round(4).to_string())
    print(pd.DataFrame(outcomes).to_string())


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    arm = commands.add_parser("arm")
    arm.add_argument("arm", choices=("base",) + REPAIR_ARMS)
    arm.add_argument("--tree", required=True, help="checkout whose code is first on PYTHONPATH")
    arm.add_argument("--cache", required=True, help="synpp working directory of the archived run")
    arm.add_argument("--trips", required=True, help="pickle of the run's trips.final (data, then index)")
    arm.add_argument("--workers", type=int, default=20)
    arm.add_argument("--out", required=True)
    collect = commands.add_parser("tables")
    collect.add_argument("--out", required=True)
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    (run_arm if args.command == "arm" else tables)(args)


if __name__ == "__main__":
    main()
