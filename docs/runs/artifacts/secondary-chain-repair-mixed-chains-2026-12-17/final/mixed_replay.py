"""Replay of the mixed-chain rule of the chain repair on the final code (issue #818). Committed as the evidence of the run of the
manifest secondary-chain-repair-mixed-chains-2026-12-17; it is not part of the pipeline.

Runs the arm ``redraw_then_longest_leg`` of the committed replay script with the tree's production keys and
``secondary_chain_repair_mixed_chains`` set by ``--rule``; ``--seed-offset`` shifts only the solver seed (plans,
first draws and repairs stay those of offset 0). Also writes the W12 band shares of the four purposes per arm.

    PYTHONPATH=<tree> python mixed_replay.py run --rule motorised_legs --seed-offset 0 --replay ... --out <dir>
    PYTHONPATH=<tree> python mixed_replay.py check --replay ... --base-out <out> --prototype-strict <dir> --arms-out <dir>
"""
import argparse
import dataclasses
import importlib.util
import json
import logging
import os
import sys

import numpy as np
import pandas as pd

KEY = "secondary_chain_repair_mixed_chains"
ARM = "redraw_then_longest_leg"
NEW_REPORT_KEYS = ("chains_repaired_on_motorised_legs", "mixed_chains", "mixed_chains_without_motorised_leg",
                   "chains_with_unknown_mode")


def load_replay(path):
    spec = importlib.util.spec_from_file_location("replay_818", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(args):
    replay = load_replay(args.replay)
    from scripts import calibrate_secondary_scorer as cal

    original_config = replay.run_config

    def run_config(cache, tree):
        run_cfg, changes = original_config(cache, tree)
        run_cfg["config"][KEY] = args.rule
        changes[KEY] = ["<absent>", args.rule]
        if args.seed_offset:
            # Not a config key: recorded here so the arm report names the solver-seed shift of this arm.
            changes["solver_seed_offset"] = [0, args.seed_offset]
        return run_cfg, changes

    replay.run_config = run_config
    # Always wrapped: the seeds are recorded at the solve call, where they are known, not derived from the offset.
    solver_seeds = []
    original_solve = cal.solve_plans

    def solve_plans(inputs, spec):
        shifted = dataclasses.replace(inputs, base_seed=inputs.base_seed + args.seed_offset) if args.seed_offset else inputs
        solver_seeds.append((int(inputs.base_seed), int(shifted.base_seed)))
        return original_solve(shifted, spec)

    cal.solve_plans = solve_plans
    original_w12 = cal.w12_emd_by_purpose

    def w12(legs, targets):
        result = original_w12(legs, targets)
        rows = []
        for purpose in cal.SECONDARY_MAIN_PURPOSES:
            selected = legs.loc[legs["main_purpose"] == purpose]
            euclidean = selected["realised_km"].to_numpy(dtype=float)
            routed = np.empty(len(selected))
            networks = selected["mode"].map(cal.mode_to_network).to_numpy()
            for network in np.unique(networks):
                mask = networks == network
                routed[mask] = cal.circuity.euclidean_to_routed(euclidean[mask], network, mode="constant")
            for band, (model, mid) in enumerate(zip(cal.w12_band_shares(routed), targets[purpose])):
                rows.append(dict(purpose=purpose, band=band, n_legs=len(selected), model_share=float(model),
                                 mid_share=float(mid)))
        pd.DataFrame(rows).to_csv(os.path.join(args.out, "w12_bands.csv"), index=False)
        return result

    cal.w12_emd_by_purpose = w12
    namespace = argparse.Namespace(command="arm", arm=ARM, tree=args.tree, cache=args.cache, trips=args.trips,
                                   workers=args.workers, out=args.out)
    os.makedirs(args.out, exist_ok=True)
    replay.run_arm(namespace)
    # The replay's seed_equal_base compares the plan builder's seed; this arm solves with base_seed + offset.
    if len(solver_seeds) != 1:
        raise RuntimeError("expected one call of solve_plans, saw %d" % len(solver_seeds))
    base_seed, effective_seed = solver_seeds[0]
    path = os.path.join(args.out, "arm_%s.json" % ARM)
    with open(path, encoding="utf-8") as stream:
        report = json.load(stream)
    report["solver_seed_offset"] = args.seed_offset
    report["solver_seed_base"] = base_seed
    report["solver_seed_effective"] = effective_seed
    report["checks"]["solver_seed_equal_base"] = effective_seed == base_seed
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=1, default=str)
    with open(os.path.join(args.out, "mixed_replay.json"), "w", encoding="utf-8") as stream:
        json.dump(dict(rule=args.rule, seed_offset=args.seed_offset), stream)
    return 0


def _report(directory):
    with open(os.path.join(directory, "arm_%s.json" % ARM), encoding="utf-8") as stream:
        return json.load(stream)


def _without_new_keys(block):
    return {key: value for key, value in (block or {}).items() if key not in NEW_REPORT_KEYS}


def _check_seed_arm(control_dir, seed_dir):
    """Problems of the solver-seed arm ``all_legs_seed1`` against ``all_legs``, before the W12 spread is used.

    The spread of the two arms measures the solver seed only if everything before the solve is equal and
    the seeds are what they claim: the plan builder's seed is the base seed in both, the first draws and
    desired distances of the placed legs and the repair and region counts are equal, and the solver seed of the
    seed arm is that of the control plus one while the control solves with the base seed.
    """
    problems = []
    control, shifted = _report(control_dir), _report(seed_dir)
    for name, report in (("all_legs", control), ("all_legs_seed1", shifted)):
        if (report.get("checks") or {}).get("seed_equal_base") is not True:
            problems.append("%s: checks.seed_equal_base is not true" % name)
    mine = pd.read_pickle(os.path.join(seed_dir, "placed_%s.pkl" % ARM))
    theirs = pd.read_pickle(os.path.join(control_dir, "placed_%s.pkl" % ARM))
    columns = ["row", "first_draw_km", "desired_km"]
    if not mine[columns].equals(theirs[columns]):
        problems.append("all_legs_seed1: placed legs differ from all_legs in row, first_draw_km or desired_km")
    for key in ("chain_repair", "region_counts"):
        if control.get(key) != shifted.get(key):
            problems.append("all_legs_seed1: %s differs from all_legs" % key)
    base, effective = control.get("solver_seed_base"), control.get("solver_seed_effective")
    if base is None or effective != base:
        problems.append("all_legs: solver_seed_effective %r is not its solver_seed_base %r" % (effective, base))
    elif shifted.get("solver_seed_effective") != effective + 1:
        problems.append("all_legs_seed1: solver_seed_effective %r is not that of all_legs + 1 (%r)" % (
            shifted.get("solver_seed_effective"), effective + 1))
    return problems


def check(args):
    replay = load_replay(args.replay)
    problems, lines = [], []
    arms = {name: os.path.join(args.arms_out, name) for name in ("motorised_legs", "all_legs", "all_legs_seed1")}
    references = {"all_legs": args.base_out, "motorised_legs": args.prototype_strict}
    for name, reference in references.items():
        mine = pd.read_pickle(os.path.join(arms[name], "placed_%s.pkl" % ARM))
        theirs = pd.read_pickle(os.path.join(reference, "placed_%s.pkl" % ARM))
        if not mine.equals(theirs):
            problems.append("%s: placed legs differ from %s" % (name, reference))
        a, b = _report(arms[name]), _report(reference)
        for key in ("checks", "w12_emd", "region_counts", "failed_chains", "n_chains", "n_direct_round_trips"):
            mine_value, theirs_value = a.get(key), b.get(key)
            if key == "checks":  # solver_seed_equal_base is written by this wrapper only
                mine_value = {k: v for k, v in (mine_value or {}).items() if k != "solver_seed_equal_base"}
                theirs_value = {k: v for k, v in (theirs_value or {}).items() if k != "solver_seed_equal_base"}
            if mine_value != theirs_value:
                problems.append("%s: arm json key %s differs" % (name, key))
        if _without_new_keys(a.get("chain_repair")) != _without_new_keys(b.get("chain_repair")):
            problems.append("%s: chain_repair block differs (new keys apart)" % name)
        lines.append("%s chains_repaired_on_motorised_legs %s" % (
            name, (a.get("chain_repair") or {}).get("chains_repaired_on_motorised_legs")))
    problems.extend(_check_seed_arm(arms["all_legs"], arms["all_legs_seed1"]))
    for name, directory in arms.items():
        replay.tables(argparse.Namespace(command="tables", out=directory))
    w12 = {name: _report(directory)["w12_emd"] for name, directory in arms.items()}
    lines.append("W12 EMD by arm: %s" % json.dumps(w12))
    bands = {name: pd.read_csv(os.path.join(directory, "w12_bands.csv")) for name, directory in arms.items()}
    merged = bands["all_legs"][["purpose", "band", "mid_share", "model_share"]].rename(columns={"model_share": "all_legs"})
    merged["all_legs_seed1"] = bands["all_legs_seed1"]["model_share"].to_numpy()
    merged["motorised_legs"] = bands["motorised_legs"]["model_share"].to_numpy()
    merged["rule_minus_control"] = merged["motorised_legs"] - merged["all_legs"]
    merged["seed1_minus_seed0"] = merged["all_legs_seed1"] - merged["all_legs"]
    merged.to_csv(os.path.join(args.arms_out, "w12_bands_by_arm.csv"), index=False)
    lines.append(merged.loc[merged["purpose"] == "leisure"].round(5).to_string(index=False))
    print("\n".join(lines))
    print("REFERENCE CHECK", "PASSED" if not problems else "FAILED: " + "; ".join(problems), flush=True)
    return 0 if not problems else 1


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--rule", required=True, choices=("motorised_legs", "all_legs"))
    one.add_argument("--seed-offset", type=int, default=0)
    for name in ("--replay", "--tree", "--cache", "--trips", "--out"):
        one.add_argument(name, required=True)
    one.add_argument("--workers", type=int, default=20)
    both = commands.add_parser("check")
    for name in ("--replay", "--base-out", "--prototype-strict", "--arms-out"):
        both.add_argument(name, required=True)
    args = parser.parse_args()
    return run(args) if args.command == "run" else check(args)


if __name__ == "__main__":
    sys.exit(main())
