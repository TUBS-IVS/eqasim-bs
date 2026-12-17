"""Prototype harness: repair variants for MIXED secondary chains (issue #818). Committed as the evidence of the run
of the manifest secondary-chain-repair-mixed-chains-2026-12-17; it is not part of the pipeline.

The measurement plan was fixed before the run; the plan file is not committed, and its rules (arms, null case, guards,
gain rule, reporting list) are restated in the run manifest secondary-chain-repair-mixed-chains-2026-12-17.

The harness replaces ``plans._repaired_distances`` of the secondary chainsolvers stage in this process and
then runs the arm ``redraw_then_longest_leg`` of the committed replay script. Only a mixed chain (motorised and
non-motorised legs) that is infeasible at the first draw is treated by a variant rule; every other chain is
repaired as today:

    control  as today, decomposed: phase one (mode "redraw"), then phase two on the longest leg
    minimal  phase one as today; phase two on the longest MOTORISED leg of the kept draw
    tiered   first a redraw of the motorised legs only (walk and bicycle legs keep their first draw; an own
             generator); if no draw closes the chain: minimal, with today's random numbers
    strict   redraw of the motorised legs only (today's generator); phase two on the longest motorised leg

The control arm is the null case: it must reproduce the committed hybrid arm bit for bit.

Commands::

    PYTHONPATH=<tree> python variant_harness.py run --variant control --replay <replay.py> --tree <tree> ...
    PYTHONPATH=<tree> python variant_harness.py null-case --replay <replay.py> --base-out <out> --variant-out <dir>
    PYTHONPATH=<tree> python variant_harness.py compare --replay <replay.py> --base-out <out> --variants-out <dir>
"""
import argparse
import collections
import importlib.util
import json
import logging
import math
import os
import sys
import zlib

import numpy as np
import pandas as pd

VARIANTS = ("control", "minimal", "tiered", "strict")
REPAIR_ARM = "redraw_then_longest_leg"
TIERED_SEED_OFFSET = 90819  # the chain generator of the repair uses 90818
STATE = {"variant": None, "original": None, "phase_two": [], "steps": collections.Counter()}


def install(variant):
    """Replace ``plans._repaired_distances`` with the variant rule (``None`` restores the original)."""
    from braunschweig.synthesis.locations.secondary_chainsolvers import plans

    if STATE["original"] is None:
        STATE["original"] = plans._repaired_distances
    STATE["phase_two"].clear()
    STATE["steps"].clear()
    if variant is None:
        plans._repaired_distances = STATE["original"]
        STATE["variant"] = None
        return
    if variant not in VARIANTS:
        raise ValueError("variant must be one of %s, got %r" % (VARIANTS, variant))
    STATE["variant"] = variant
    plans._repaired_distances = variant_repaired_distances


def fit_leg(kept_m, gap_m, leg_index, draw_within):
    """Phase two on ``leg_index``: the rule of ``chain_repair._fit_longest_leg`` with the leg given."""
    from braunschweig.synthesis.locations.secondary_chainsolvers import chain_repair as cr

    lower_m, upper_m = cr.feasible_interval_m(np.delete(kept_m, leg_index), gap_m)
    value_m = draw_within(lower_m, upper_m)
    repaired = kept_m.copy()
    if value_m is None:
        repaired[leg_index] = min(max(kept_m[leg_index], lower_m), upper_m)
        return repaired, "clamped"
    if not lower_m <= value_m <= upper_m:
        raise ValueError("draw returned %r for leg %d, outside [%r, %r]" % (value_m, leg_index, lower_m, upper_m))
    repaired[leg_index] = value_m
    return repaired, "longest_leg"


def variant_repaired_distances(problem, legs, distance_purposes, first_draw_m, gap_m, distributions,
                               leisure_correction_factor, settings, report, limits_m):
    """Drop-in for ``plans._repaired_distances`` (same arguments, same report calls, same return)."""
    from braunschweig.constants import ROUTED_DETOUR_FACTOR
    from braunschweig.synthesis.locations.secondary_chainsolvers import chain_repair as cr
    from braunschweig.synthesis.locations.secondary_chainsolvers import distance_sampling as ds

    variant = STATE["variant"]
    region_type = problem.get("region_type")
    modes = [leg["mode"] for leg in legs]
    travel_times = [leg["travel_time"] for leg in legs]
    first = np.array(first_draw_m)
    chain_type, mode_class = cr.chain_type_of(gap_m), cr.mode_class_of(modes)
    motorised = [index for index, mode in enumerate(modes) if mode in cr._MOTORISED_MODES]
    use_variant = variant != "control" and mode_class == "mixed" and bool(motorised)
    fixed = np.array([mode not in cr._MOTORISED_MODES for mode in modes])
    captured = {}

    def distances_of():
        return ds._chain_distances_of(distributions, modes, travel_times, distance_purposes,
                                      leisure_correction_factor, region_type)

    def today_start():
        generator = cr.chain_generator(settings.random_seed, problem["person_id"], problem["activity_index"])
        captured["generator"] = generator
        return generator, distances_of()

    def own_start():
        modulus = 2 ** 32
        generator = np.random.RandomState([int(settings.random_seed) % modulus, TIERED_SEED_OFFSET,
                                           zlib.crc32(str(problem["person_id"]).encode()) % modulus,
                                           int(problem["activity_index"]) % modulus])
        captured["generator"] = generator
        return generator, distances_of()

    def motorised_only(start):
        def started():
            generator, of = start()

            def of_motorised(uniforms):
                drawn_m = of(uniforms)
                drawn_m[:, fixed] = first[fixed]
                return drawn_m
            return generator, of_motorised
        return started

    def phase_one(start):
        return cr.repair_chain_in_blocks(first, gap_m, start, None, mode="redraw", max_draws=settings.max_draws)

    if use_variant and variant == "tiered":
        kept, outcome = phase_one(motorised_only(own_start))
        if outcome == "redraw":
            STATE["steps"]["tiered_closed_by_motorised_redraw"] += 1
        elif outcome == "left":
            kept, outcome = phase_one(today_start)
    elif use_variant and variant == "strict":
        kept, outcome = phase_one(motorised_only(today_start))
    else:
        kept, outcome = phase_one(today_start)
    if use_variant and outcome != "feasible":
        STATE["steps"]["variant_rule_chains"] += 1

    if outcome == "left" and settings.mode == REPAIR_ARM:
        leg_index = max(motorised, key=lambda index: kept[index]) if use_variant else int(np.argmax(kept))
        before_m = float(kept[leg_index])
        repaired, outcome = fit_leg(kept, gap_m, leg_index, lambda lower_m, upper_m: ds._sample_leg_distance_within(
            distributions, modes[leg_index], travel_times[leg_index], distance_purposes[leg_index],
            leisure_correction_factor, captured["generator"], lower_m, upper_m, region_type))
        STATE["phase_two"].append(dict(
            person_id=problem["person_id"], activity_index=problem["activity_index"], chain_type=chain_type,
            mode_class=mode_class, leg_mode=modes[leg_index], outcome=outcome, first_km=float(first[leg_index]) / 1e3,
            kept_km=before_m / 1e3, final_km=float(repaired[leg_index]) / 1e3, variant_rule=use_variant))
    else:
        repaired = kept

    report.add_chain(chain_type, mode_class, outcome)
    final_m = [float(distance_m) for distance_m in repaired]
    for leg, first_m, distance_m in zip(legs, first_draw_m, final_m):
        if distance_m == first_m:
            continue
        speed_kmh = (distance_m * ROUTED_DETOUR_FACTOR / leg["travel_time"] * 3.6 if leg["travel_time"] > 0.0
                     else None)
        report.add_changed_leg(leg["mode"], speed_kmh, distance_m > limits_m.get(leg["mode"], math.inf))
    return final_m


def load_replay(path):
    spec = importlib.util.spec_from_file_location("replay_818", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def phase_two_table(records):
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame
    return frame.groupby(["chain_type", "mode_class", "leg_mode", "outcome"], as_index=False).agg(
        n=("final_km", "size"), mean_first_km=("first_km", "mean"), mean_kept_km=("kept_km", "mean"),
        mean_final_km=("final_km", "mean"), p95_final_km=("final_km", lambda s: s.quantile(0.95)),
        max_final_km=("final_km", "max"))


def run(args):
    replay = load_replay(args.replay)
    install(args.variant)
    namespace = argparse.Namespace(command="arm", arm=REPAIR_ARM, tree=args.tree, cache=args.cache, trips=args.trips,
                                   workers=args.workers, out=args.out)
    os.makedirs(args.out, exist_ok=True)
    replay.run_arm(namespace)
    phase_two_table(STATE["phase_two"]).round(6).to_csv(os.path.join(args.out, "phase_two_legs.csv"), index=False)
    with open(os.path.join(args.out, "variant.json"), "w", encoding="utf-8") as stream:
        json.dump(dict(variant=args.variant, steps=dict(STATE["steps"]), n_phase_two=len(STATE["phase_two"])),
                  stream, indent=1)
    print("VARIANT", args.variant, dict(STATE["steps"]), "phase two legs", len(STATE["phase_two"]), flush=True)


def build_tables(replay, directory):
    replay.tables(argparse.Namespace(command="tables", out=directory))


TABLE_FILES = ("legs_by_mode.csv", "changed_legs.csv", "chains_by_type_and_mode_class.csv", "leave_home_vs_srv.csv",
               "repair_outcomes.csv")
TIMING_COLUMNS = ("plan_build_seconds", "solve_seconds")
REPORT_KEYS = ("checks", "w12_emd", "chain_repair", "region_counts", "failed_chains", "n_chains", "n_direct_round_trips",
               "config_changes", "limits_m", "scorer")


def null_case(args):
    """The control arm against the second replay's hybrid arm and the committed tables; exit 1 on any difference."""
    replay = load_replay(args.replay)
    problems = []
    mine = pd.read_pickle(os.path.join(args.variant_out, "placed_%s.pkl" % REPAIR_ARM))
    theirs = pd.read_pickle(os.path.join(args.base_out, "placed_%s.pkl" % REPAIR_ARM))
    if not mine.equals(theirs):
        problems.append("placed_%s.pkl differs" % REPAIR_ARM)
    with open(os.path.join(args.variant_out, "arm_%s.json" % REPAIR_ARM), encoding="utf-8") as stream:
        report_mine = json.load(stream)
    with open(os.path.join(args.base_out, "arm_%s.json" % REPAIR_ARM), encoding="utf-8") as stream:
        report_theirs = json.load(stream)
    for key in REPORT_KEYS:
        if report_mine.get(key) != report_theirs.get(key):
            problems.append("arm json key %s differs" % key)
    build_tables(replay, args.variant_out)
    committed = args.committed
    for name in TABLE_FILES:
        a, b = pd.read_csv(os.path.join(args.variant_out, name)), pd.read_csv(os.path.join(committed, name))
        if not a.equals(b):
            problems.append("%s differs from the committed table" % name)
    a = pd.read_csv(os.path.join(args.variant_out, "arms.csv")).drop(columns=list(TIMING_COLUMNS))
    b = pd.read_csv(os.path.join(committed, "arms.csv")).drop(columns=list(TIMING_COLUMNS))
    if not a.equals(b):
        problems.append("arms.csv differs from the committed table (timing columns apart)")
    print("NULL CASE", "PASSED" if not problems else "FAILED: " + "; ".join(problems), flush=True)
    return 0 if not problems else 1


def arm_rows(label, directory, arm):
    with open(os.path.join(directory, "arm_%s.json" % arm), encoding="utf-8") as stream:
        report = json.load(stream)
    placed = pd.read_pickle(os.path.join(directory, "placed_%s.pkl" % arm))
    chains = placed.loc[placed["kind"] != "direct_round_trip"]
    walk, bicycle = chains.loc[chains["mode"] == "walk"], chains.loc[chains["mode"] == "bicycle"]
    limits_km = {mode: value / 1e3 for mode, value in report["limits_m"].items()}
    repair = report.get("chain_repair") or {}
    outcomes = repair.get("outcomes") or {}
    n_chains = report["n_chains"]
    row = collections.OrderedDict(arm=label)
    row.update(seed_equal_base=report["checks"]["seed_equal_base"],
               feasible_chains_unchanged=report["checks"]["feasible_chains_unchanged"],
               n_infeasible_end=report["checks"]["n_infeasible_beyond_tolerance"])
    for group in ("shop", "leisure", "other", "escort"):
        row["w12_emd_" + group] = report["w12_emd"].get(group)
    row.update(walk_mean_gap_km=walk["gap_km"].mean(), walk_share_placed_beyond_limit=walk["beyond_limit"].mean(),
               clamped_share=outcomes.get("clamped", 0) / n_chains if outcomes else 0.0,
               walk_desired_beyond_5km=int((walk["desired_km"] > limits_km["walk"]).sum()),
               walk_desired_km_beyond_5km=float(np.clip(walk["desired_km"] - limits_km["walk"], 0.0, None).sum()),
               walk_placed_beyond_5km=int(walk["beyond_limit"].sum()),
               bicycle_desired_beyond_30km=int((bicycle["desired_km"] > limits_km["bicycle"]).sum()),
               bicycle_placed_beyond_30km=int(bicycle["beyond_limit"].sum()))
    for mode in ("walk", "bicycle", "car", "car_passenger", "pt"):
        legs = chains.loc[chains["mode"] == mode]
        row["mean_desired_km_" + mode] = legs["desired_km"].mean()
        row["mean_gap_km_" + mode] = legs["gap_km"].mean()
    for outcome in ("feasible", "redraw", "longest_leg", "clamped", "left"):
        row["outcome_" + outcome] = outcomes.get(outcome, 0)
    for level in ("by_mode_class", "by_chain_type"):
        for group, counts in (repair.get(level) or {}).items():
            total = sum(counts.values())
            row["clamped_share_%s" % group] = counts.get("clamped", 0) / total if total else float("nan")
    row["plan_build_seconds"] = report["plan_build_seconds"]
    leave = pd.read_csv(os.path.join(directory, "leave_home_%s.csv" % arm))
    return row, leave


def closer_counts(leave, reference):
    merged = leave.merge(reference, on=["activity_group", "home_area"], suffixes=("", "_ref"))
    merged = merged.loc[merged["comparable"] & merged["comparable_ref"]]
    mine = (merged["model_leave_share"] - merged["srv_leave_share"]).abs()
    theirs = (merged["model_leave_share_ref"] - merged["srv_leave_share_ref"]).abs()
    return int((mine < theirs).sum()), int((mine > theirs).sum()), int(len(merged))


def compare(args):
    replay = load_replay(args.replay)
    arms = collections.OrderedDict([("off", (args.base_out, "off"))])
    for variant in VARIANTS:
        directory = os.path.join(args.variants_out, variant)
        if variant != "control":
            build_tables(replay, directory)
        arms[variant] = (directory, REPAIR_ARM)
    rows, leaves = collections.OrderedDict(), {}
    for label, (directory, arm) in arms.items():
        rows[label], leaves[label] = arm_rows(label, directory, arm)
    off, control = rows["off"], rows["control"]
    for label, row in rows.items():
        row["closer_than_control"], row["farther_than_control"], row["cells_vs_control"] = closer_counts(
            leaves[label], leaves["control"])
        row["closer_than_off"], row["farther_than_off"], row["cells_vs_off"] = closer_counts(leaves[label], leaves["off"])
        if label == "off":
            continue
        guards = collections.OrderedDict(
            g1_seed_and_feasible_chains=bool(row["seed_equal_base"] and row["feasible_chains_unchanged"]),
            g2_no_infeasible_chain=row["n_infeasible_end"] == 0,
            g3_w12_not_above_off=all(row["w12_emd_" + g] <= off["w12_emd_" + g] for g in ("shop", "leisure", "other")),
            g4_walk_not_worse_than_off=bool(row["walk_mean_gap_km"] <= off["walk_mean_gap_km"]
                                            and row["walk_share_placed_beyond_limit"] <= off["walk_share_placed_beyond_limit"]),
            g5_clamped_at_most_5_percent=row["clamped_share"] <= 0.05)
        row.update(guards)
        row["all_guards"] = all(guards.values())
        row["n5_change_vs_control"] = row["walk_desired_beyond_5km"] / control["walk_desired_beyond_5km"] - 1.0
        row["e5_change_vs_control"] = row["walk_desired_km_beyond_5km"] / control["walk_desired_km_beyond_5km"] - 1.0
        row["gain"] = label != "control" and (row["n5_change_vs_control"] <= -0.10 or row["e5_change_vs_control"] <= -0.10)
        row["proposed"] = bool(row["all_guards"] and row["gain"])
    table = pd.DataFrame(list(rows.values())).set_index("arm").T
    table.to_csv(os.path.join(args.variants_out, "variants_summary.csv"))
    phase_two = []
    for variant in VARIANTS:
        frame = pd.read_csv(os.path.join(args.variants_out, variant, "phase_two_legs.csv"))
        phase_two.append(frame.assign(variant=variant))
        with open(os.path.join(args.variants_out, variant, "variant.json"), encoding="utf-8") as stream:
            print("STEPS", variant, json.load(stream)["steps"])
    pd.concat(phase_two).to_csv(os.path.join(args.variants_out, "phase_two_legs_all.csv"), index=False)
    with pd.option_context("display.width", 250, "display.max_rows", 200, "display.max_columns", 20):
        print(table.to_string())
        print(pd.concat(phase_two).round(2).to_string(index=False))
    return 0


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--variant", required=True, choices=VARIANTS)
    one.add_argument("--replay", required=True)
    one.add_argument("--tree", required=True)
    one.add_argument("--cache", required=True)
    one.add_argument("--trips", required=True)
    one.add_argument("--workers", type=int, default=20)
    one.add_argument("--out", required=True)
    null = commands.add_parser("null-case")
    null.add_argument("--replay", required=True)
    null.add_argument("--base-out", required=True)
    null.add_argument("--variant-out", required=True)
    null.add_argument("--committed", required=True)
    every = commands.add_parser("compare")
    every.add_argument("--replay", required=True)
    every.add_argument("--base-out", required=True)
    every.add_argument("--variants-out", required=True)
    args = parser.parse_args()
    if args.command == "run":
        run(args)
        return 0
    return null_case(args) if args.command == "null-case" else compare(args)


if __name__ == "__main__":
    sys.exit(main())
