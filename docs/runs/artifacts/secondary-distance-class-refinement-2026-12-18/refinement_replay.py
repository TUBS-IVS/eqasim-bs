"""Replay of the class refinement of the distance layers on the archived 100 % run (issue #818). Committed as
the evidence of the run of the manifest secondary-distance-class-refinement-2026-12-18; it is not part of the
pipeline.

Wraps the committed replay script (``secondary-chain-repair-2026-12-16/replay.py``) the way ``mixed_replay.py`` of
PR 823 does: it overlays the key ``secondary_distance_class_refinement`` (arm ``off`` false, arm ``on`` true) on the
replay's configuration, runs the replay's arm ``redraw_then_longest_leg`` with one solve, and adds to the arm report
what the criteria of the design need (docs/superpowers/specs/2026-12-17-distance-class-refinement-design.md,
"Criteria, fixed before any run"): the count of legs that do not fit their travel time of the first plan build, the
mean desired length per mode, the class-refinement counts of the rebuilt layers, the walk legs beyond the plan-check
limit, and the settings, tree commit and wrapper hash that make a stale arm detectable.

    PYTHONPATH=<tree> python refinement_replay.py run --arm off|on --replay <replay.py> --tree <tree> \
        --cache <cache> --trips <trips.pkl> --workers <n> --out <dir>
    python refinement_replay.py check --off <dir> --on <dir> --reference-arm <dir> --out <dir>

``check`` needs no server and no package: it reads the two arm folders and the folder of the committed arm
``motorised_legs`` of PR 823 and writes ``criteria.csv``.

Limits, stated once: the replay builds the first placement pass only; the first draws the replay compares with
(``base.pkl``) are those of the code before the chain repair, so for the arm ``on`` the replay's own columns
``first_draw_km`` and ``infeasible_first`` and its checks ``feasible_chains_unchanged`` and ``distances_equal_base``
describe the old layers; no criterion uses them.

Premise of the measurement, asserted by ``check``: both arms solve with the same solver seed. The chain repair draws
from its own per-chain generator (ADR-0263), not from the plan builder's shared stream, and the class refinement
changes the values of the layer cells, not the number of random numbers drawn per leg (one per leg). The shared
stream after the build, and with it the solver seed, are therefore equal in ``off`` and ``on``. A difference would
put solver noise into the on-off difference (the solver-seed spread of the W12 distance in the manifest of PR 823 is
larger than the W12 guard), so ``check`` fails the arm check instead of absorbing it.
"""
import argparse
import hashlib
import importlib.util
import json
import logging
import math
import os
import subprocess
import sys

import numpy as np
import pandas as pd

#: The key Task 2 adds as ``KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT`` in braunschweig/popsim/stage/config_keys.py. A
#: literal here so that this script imports no name that a tree without the key does not have; the arm check
#: refuses an ``on`` arm in which no class was refined, so a tree that ignores the key cannot pass unseen.
KEY = "secondary_distance_class_refinement"
KEY_REPAIR = "secondary_chain_repair"
KEY_MIXED = "secondary_chain_repair_mixed_chains"
#: The replay's arm of the chain repair that both refinement arms run, and the rule of the reference arm (PR 823).
ARM = "redraw_then_longest_leg"
MIXED_RULE = "motorised_legs"
ARMS = ("off", "on")
#: Where the rebuilt layers' report lands: the replay's scratch folder of its arm, and the stage report's file name
#: (``REPORT_FILE`` of braunschweig.popsim.distance_distributions, repeated so that ``check`` imports nothing).
LAYER_REPORT = os.path.join("layers_" + ARM, "distance_distributions_report.json")

# --- The criteria of the design, fixed before any run --------------------------------------------------------
#: ASSUMPTION (design of 17 December 2026, "the 50 % line"): the excess X must fall by at least this share.
GAIN_MIN_REDUCTION = 0.5
#: The owner's W12 tolerance of 16 December 2026 (absolute EMD).
W12_TOLERANCE = 0.0001
#: ASSUMPTION: the share of clamped chains may rise by at most this many percentage points.
CLAMPED_SHARE_TOLERANCE_PP = 0.10
#: ASSUMPTION: the walk legs with a desired length above the plan-check limit may rise by at most this share.
LONG_WALK_TOLERANCE = 0.02
#: ASSUMPTION: the mean desired length of every mode stays within this share of the ``off`` arm.
MEAN_LENGTH_TOLERANCE = 0.01
#: The design: the walk excess does not rise by more than twice the square root of its off count (the legs of the
#: off arm above the 99 % reference, at least 1).
WALK_EXCESS_SIGMAS = 2.0
#: The plan-check limit of walk legs the design calls "5 km" (``braunschweig.plan_check.walk_max_distance_m``).
WALK_LIMIT_M = 5000.0
#: Float noise of the comparisons at a bound (a bound is "holds"), far below any real difference.
EPSILON = 1e-9
BICYCLE_MODES = ("bicycle",)
MOTORISED_MODES = ("car", "car_passenger", "pt")
W12_PURPOSES = ("shop", "leisure", "other", "escort")
CRITERIA_COLUMNS = ["criterion", "kind", "off", "on", "bound", "holds", "reason"]


# --- Pure functions: the criteria and the checks of an arm ---------------------------------------------------
def _excess(arm, modes):
    """The legs above the 99 % reference minus 1 % of the rated legs, summed over ``modes`` (a missing mode is 0)."""
    by_mode = (arm.get("speed_fit") or {}).get("by_mode") or {}
    return float(sum((by_mode.get(mode) or {}).get("excess", 0.0) for mode in modes))


def _row(criterion, kind, off, on, bound, holds, reason=""):
    return dict(criterion=criterion, kind=kind, off=off, on=on, bound=bound, holds=bool(holds), reason=reason)


def _clamped_share_pp(arm):
    outcomes = (arm.get("chain_repair") or {}).get("outcomes") or {}
    chains = sum(outcomes.values())
    return 100.0 * outcomes.get("clamped", 0) / chains if chains else float("nan")


def criteria_table(off, on):
    """One row per criterion of the design: name, kind, off value, on value, bound, holds, reason.

    ``off`` and ``on`` are the arm reports as :func:`run` writes them. ``bound`` is the largest ``on`` value that
    still holds (for the gain the largest excess that is a 50 % cut, for the mean length the upper limit; the lower
    limit of the mean length is the mirror image and is applied in ``holds``).
    """
    rows = []
    for name, modes in (("gain_bicycle", BICYCLE_MODES), ("gain_motorised", MOTORISED_MODES)):
        before, after = _excess(off, modes), _excess(on, modes)
        if not before > 0.0:
            rows.append(_row(name, "gain", before, after, float("nan"), False, "no excess to reduce"))
            continue
        bound = before * (1.0 - GAIN_MIN_REDUCTION)
        rows.append(_row(name, "gain", before, after, bound, after <= bound + EPSILON))

    walk_off = (off.get("speed_fit", {}).get("by_mode") or {}).get("walk") or {}
    walk_before, walk_after = _excess(off, ("walk",)), _excess(on, ("walk",))
    # The design: "twice the square root of its off count", on the count of walk legs above the 99 % reference.
    bound = walk_before + WALK_EXCESS_SIGMAS * math.sqrt(max(walk_off.get("n_above_p99", 0), 1))
    rows.append(_row("guard_walk_excess", "guard", walk_before, walk_after, bound, walk_after <= bound + EPSILON))

    for purpose in W12_PURPOSES:
        before, after = (arm.get("w12_emd", {}).get(purpose) for arm in (off, on))
        if before is None or after is None:
            rows.append(_row("guard_w12_" + purpose, "guard", before, after, float("nan"), False, "purpose missing"))
            continue
        bound = before + W12_TOLERANCE
        rows.append(_row("guard_w12_" + purpose, "guard", before, after, bound, after <= bound + EPSILON))

    before, after = _clamped_share_pp(off), _clamped_share_pp(on)
    bound = before + CLAMPED_SHARE_TOLERANCE_PP
    rows.append(_row("guard_clamped_share", "guard", before, after, bound, after <= bound + EPSILON,
                     "percent of the chains of the repair report; the bound is in percentage points"))

    infeasible = [(arm.get("checks") or {}).get("n_infeasible_beyond_tolerance") for arm in (off, on)]
    rows.append(_row("guard_infeasible_chains", "guard", infeasible[0], infeasible[1], 0, infeasible[1] == 0))

    walk = [(arm.get("walk_legs_beyond_limit") or {}).get("n_desired_beyond_limit") for arm in (off, on)]
    if None in walk:
        rows.append(_row("guard_long_walk_legs", "guard", walk[0], walk[1], float("nan"), False, "count missing"))
    else:
        bound = walk[0] * (1.0 + LONG_WALK_TOLERANCE)
        rows.append(_row("guard_long_walk_legs", "guard", walk[0], walk[1], bound,
                         walk[1] <= bound * (1.0 + 1e-12)))

    means = [arm.get("mean_desired_km_by_mode") or {} for arm in (off, on)]
    for mode in sorted(set(means[0]) | set(means[1])):
        before, after = means[0].get(mode), means[1].get(mode)
        name = "guard_mean_length_" + mode
        if before is None or after is None or not before > 0.0:
            rows.append(_row(name, "guard", before, after, float("nan"), False, "mode missing or without length"))
            continue
        bound = before * (1.0 + MEAN_LENGTH_TOLERANCE)
        rows.append(_row(name, "guard", before, after, bound,
                         abs(after / before - 1.0) <= MEAN_LENGTH_TOLERANCE + 1e-12,
                         "within the tolerance either way"))
    return pd.DataFrame(rows, columns=CRITERIA_COLUMNS)


def summary_line(table):
    """``CRITERIA: GAIN <holds|fails>; GUARDS <holds|fails>``: every row of the kind must hold."""
    def verdict(kind):
        return "holds" if table.loc[table["kind"] == kind, "holds"].all() else "fails"
    return "CRITERIA: GAIN %s; GUARDS %s" % (verdict("gain"), verdict("guard"))


def _refined(arm):
    return (arm.get("class_refinement") or {}).get("refined") or 0


def arm_problems(off, on):
    """What makes the two arm reports unfit to be compared: a stale arm, a wrong setting, a key that had no effect.

    The reports carry the settings the arm ran with, so a folder left over from another tree, another code state or
    another key value is refused here instead of being compared silently.
    """
    problems = []
    for name, arm in (("off", off), ("on", on)):
        if arm.get("refinement_arm") != name:
            problems.append("%s: arm name is %r" % (name, arm.get("refinement_arm")))
        if arm.get("arm") != ARM:
            problems.append("%s: replay arm is %r, not %s" % (name, arm.get("arm"), ARM))
        if arm.get("tree_dirty") is not False:
            problems.append("%s: tree_dirty is %r, the tree must be a clean checkout" % (name, arm.get("tree_dirty")))
        if not arm.get("tree_commit"):
            problems.append("%s: no tree_commit recorded" % name)
        if arm.get("n_plan_builds") != 1:
            problems.append("%s: %r plan builds, expected exactly one" % (name, arm.get("n_plan_builds")))
        settings = arm.get("settings") or {}
        if settings.get(KEY) is not (name == "on"):
            problems.append("%s: setting %s is %r" % (name, KEY, settings.get(KEY)))
        if settings.get(KEY_REPAIR) != ARM:
            problems.append("%s: setting %s is %r, not %s" % (name, KEY_REPAIR, settings.get(KEY_REPAIR), ARM))
        if settings.get(KEY_MIXED) != MIXED_RULE:
            problems.append("%s: setting %s is %r, not %s (the rule of the reference arm)" % (
                name, KEY_MIXED, settings.get(KEY_MIXED), MIXED_RULE))
        if (arm.get("walk_legs_beyond_limit") or {}).get("limit_m") != WALK_LIMIT_M:
            problems.append("%s: walk limit is not %d m, the 5 km of the criteria" % (name, WALK_LIMIT_M))
    if off.get("tree_commit") != on.get("tree_commit"):
        problems.append("tree_commit differs: off %s, on %s" % (off.get("tree_commit"), on.get("tree_commit")))
    if off.get("wrapper_sha256") != on.get("wrapper_sha256"):
        problems.append("the wrapper differs between the arms (wrapper_sha256)")
    keep = lambda arm: {k: v for k, v in ((arm.get("settings") or {}).get("effective_config") or {}).items()
                        if k != KEY}
    if keep(off) != keep(on):
        problems.append("effective_config differs between the arms in a key other than %s" % KEY)
    if not _refined(on) > 0:
        problems.append("on: no class was refined (class_refinement.refined = %r): the key had no effect" % _refined(on))
    if _refined(off) != 0:
        problems.append("off: %r refined classes, the key is off" % _refined(off))
    for name, arm in (("off", off), ("on", on)):
        if (arm.get("checks") or {}).get("seed_equal_base") is not True:
            problems.append("%s: checks.seed_equal_base is not true (the plan builder's seed is not that of the base "
                            "run: a premise of the measurement is broken)" % name)
    if off.get("solver_seed") is None or off.get("solver_seed") != on.get("solver_seed"):
        problems.append("solver seed differs: off %r, on %r (the arms must solve with the same seed: a premise of the "
                        "measurement is broken, investigate it)" % (off.get("solver_seed"), on.get("solver_seed")))
    return problems


def null_case_problems(off, off_placed, reference, reference_placed):
    """The ``off`` arm must reproduce the reference arm: placed legs and the chain-repair block.

    ``off`` and ``reference`` are arm reports, the placed frames those the replay pickles per arm.
    """
    problems = []
    if not off_placed.equals(reference_placed):
        problems.append("placed legs of the off arm differ from the reference arm (shape %s against %s)" % (
            off_placed.shape, reference_placed.shape))
    if off.get("chain_repair") != reference.get("chain_repair"):
        problems.append("chain_repair block of the off arm differs from the reference arm")
    return problems


# --- check ---------------------------------------------------------------------------------------------------
def _read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _placed_path(directory):
    return os.path.join(directory, "placed_%s.pkl" % ARM)


def check(args):
    off = _read_json(os.path.join(args.off, "arm_off.json"))
    on = _read_json(os.path.join(args.on, "arm_on.json"))
    reference = _read_json(os.path.join(args.reference_arm, "arm_%s.json" % ARM))
    arm_issues = arm_problems(off, on)
    print("ARM CHECK", "PASSED" if not arm_issues else "FAILED: " + "; ".join(arm_issues), flush=True)
    null_issues = null_case_problems(off, pd.read_pickle(_placed_path(args.off)), reference,
                                     pd.read_pickle(_placed_path(args.reference_arm)))
    print("NULL CASE", "PASSED" if not null_issues else "FAILED: " + "; ".join(null_issues), flush=True)
    if not arm_issues:
        table = criteria_table(off, on)
        os.makedirs(args.out, exist_ok=True)
        table.to_csv(os.path.join(args.out, "criteria.csv"), index=False)
        print(table.to_string(index=False), flush=True)
        print(summary_line(table), flush=True)
    # A failed criterion is a result, not an error: only the arm check and the null case decide the exit code.
    return 0 if not arm_issues and not null_issues else 1


# --- run -----------------------------------------------------------------------------------------------------
def load_replay(path):
    spec = importlib.util.spec_from_file_location("replay_818", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(tree, *arguments):
    return subprocess.run(["git", "-C", tree, *arguments], check=True, capture_output=True, text=True).stdout.strip()


def _sha256(path):
    with open(path, "rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


def _leg_modes(plans_df, problems):
    problem_index, leg_index = plans_df["_problem_idx"].to_numpy(), plans_df["_leg_index"].to_numpy()
    return np.array([problems[p]["modes"][leg] for p, leg in zip(problem_index, leg_index)], dtype=object)


def mean_desired_km_by_mode(plans_df, problems):
    """Mean desired straight-line length (km) of the legs of a plan build, by mode of the leg."""
    if len(plans_df) == 0:
        return {}
    modes = _leg_modes(plans_df, problems)
    distance_km = plans_df["distance_meters"].to_numpy(dtype=float) / 1000.0
    return {str(mode): float(distance_km[modes == mode].mean()) for mode in sorted(set(modes))}


def refined_classes(block):
    """Sum of ``refined`` over a ``class_refinement`` report block of any nesting (a counts node is a dict whose
    ``refined`` is a number; the first such node on a path counts, nothing below it)."""
    if not isinstance(block, dict):
        return 0
    refined = block.get("refined")
    if isinstance(refined, (int, float)) and not isinstance(refined, bool):
        return int(refined)
    return sum(refined_classes(child) for child in block.values())


def run(args):
    replay = load_replay(args.replay)
    tree = os.path.realpath(args.tree)
    from braunschweig.popsim import speed_fit
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    from scripts import calibrate_secondary_scorer as cal

    refine = args.arm == "on"
    settings = {}
    original_config = replay.run_config

    def run_config(cache, tree_):
        run_cfg, changes = original_config(cache, tree_)
        changes[KEY] = [run_cfg["config"].get(KEY, "<absent>"), refine]
        run_cfg["config"][KEY] = refine
        settings.clear()
        config = run_cfg["config"]
        # The keys the replay overlays from the tree's production configuration, plus the two the arm sets itself
        # (the replay sets the repair arm after this function returns).
        effective = {key: value for key, value in config.items() if key.startswith(replay.OVERLAY_PREFIXES)}
        effective.update({KEY_REPAIR: ARM, KEY: refine})
        settings.update({KEY: refine, KEY_REPAIR: ARM, KEY_MIXED: config.get(KEY_MIXED), "effective_config": effective})
        return run_cfg, changes

    replay.run_config = run_config

    original_rebuild = replay.rebuild_layers

    def rebuild_layers(cal_, dd, cache, run_cfg, scratch):
        if not refine:
            return original_rebuild(cal_, dd, cache, run_cfg, scratch)
        # The replay's own rebuild compares every layer with the cached stage, which holds the layers of the old
        # code: that comparison belongs to the key off. Run it so with the key off (the cached stage is still
        # verified, in a scratch folder of its own), then build the layers of this arm.
        off_cfg = dict(run_cfg, config=dict(run_cfg["config"], **{KEY: False}))
        original_rebuild(cal_, dd, cache, off_cfg, scratch + "_key_off")
        context = cal_.CachedStageContext(cache, run_cfg, dd.configure)
        os.makedirs(scratch, exist_ok=True)
        context.path = lambda: scratch
        return dd.execute(context)

    replay.rebuild_layers = rebuild_layers

    first_build = {}
    original_build = sc._build_plans_for_pass

    def build_plans_for_pass(problems, shared):
        result = original_build(problems, shared)
        first_build["n"] = first_build.get("n", 0) + 1
        if first_build["n"] == 1:
            plans_df = result[0]
            first_build["speed_fit"] = speed_fit.speed_fit_counts(plans_df, problems, shared["distance_distributions"])
            first_build["mean_desired_km_by_mode"] = mean_desired_km_by_mode(plans_df, problems)
        return result

    # Installed before the replay's own timing wrapper, which wraps whatever is there when it builds the inputs.
    sc._build_plans_for_pass = build_plans_for_pass

    solver_seeds = []
    original_solve = cal.solve_plans

    def solve_plans(inputs, spec):
        solver_seeds.append(int(inputs.base_seed))
        return original_solve(inputs, spec)

    cal.solve_plans = solve_plans

    os.makedirs(args.out, exist_ok=True)
    replay.run_arm(argparse.Namespace(command="arm", arm=ARM, tree=args.tree, cache=args.cache, trips=args.trips,
                                      workers=args.workers, out=args.out))
    if len(solver_seeds) != 1:
        raise RuntimeError("expected one call of solve_plans, saw %d" % len(solver_seeds))

    report = _read_json(os.path.join(args.out, "arm_%s.json" % ARM))
    placed = pd.read_pickle(_placed_path(args.out))
    walk = placed.loc[placed["mode"] == "walk"]
    report.update(
        refinement_arm=args.arm,
        settings=settings,
        n_plan_builds=first_build.get("n", 0),
        speed_fit=first_build["speed_fit"],
        mean_desired_km_by_mode=first_build["mean_desired_km_by_mode"],
        walk_legs_beyond_limit=dict(
            limit_m=report["limits_m"]["walk"], n_walk_legs=int(len(walk)),
            n_desired_beyond_limit=int(walk["desired_beyond_limit"].sum())),
        solver_seed=solver_seeds[0],
        tree_commit=_git(tree, "rev-parse", "HEAD"),
        # Tracked files only: the data folders of a server tree are untracked on purpose.
        tree_dirty=bool(_git(tree, "status", "--porcelain", "--untracked-files=no")),
        wrapper_sha256=_sha256(os.path.abspath(__file__)))
    layer_report_path = os.path.join(args.out, LAYER_REPORT)
    block = _read_json(layer_report_path).get("class_refinement") if os.path.isfile(layer_report_path) else None
    # ``class_refinement`` is absent from the layer report when the key had no effect: counted as 0, never guessed.
    report["class_refinement"] = dict(refined=refined_classes(block), present=block is not None, raw=block)
    if refine and not report["class_refinement"]["refined"]:
        logging.getLogger(__name__).warning(
            "WARNING: arm on refined no class (class_refinement %s): the key had no effect on the layers",
            "present" if block is not None else "absent")
    with open(os.path.join(args.out, "arm_%s.json" % args.arm), "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=1, default=str)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--arm", required=True, choices=ARMS)
    for name in ("--replay", "--tree", "--cache", "--trips", "--out"):
        one.add_argument(name, required=True)
    one.add_argument("--workers", type=int, default=20)
    both = commands.add_parser("check")
    for name in ("--off", "--on", "--reference-arm", "--out"):
        both.add_argument(name, required=True)
    return parser


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = build_parser().parse_args()
    return run(args) if args.command == "run" else check(args)


if __name__ == "__main__":
    sys.exit(main())
