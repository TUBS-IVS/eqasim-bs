#!/usr/bin/env python3
"""Run the gate time stage and the in-commuter stage of this checkout on the cached inputs of an earlier run (#829).

Derived from docs/runs/artifacts/incommuter-homes-2026-12-16/scripts/replay_incommuters.py: inputs are linked into a view,
by exact synpp id or, where the configuration changed since, by stage name (written to ``inputs.json``). The source cache
is only read. ``times`` runs ``braunschweig.data.cordon_gate_times`` once, ``straight_line`` and ``travel_time`` are the
two arms of the in-commuter stage.

    python replay_gate_choice.py --overlay RUN.yml --source-cache CACHE --view-dir NEW_DIR --step times|straight_line|travel_time
        [--gate-times VIEW_OF_times] [--set KEY=VALUE ...]

Run from the repository root of the code state to test, in the eqasim environment.
"""
import argparse
import json
import logging
import os
import pickle
import re
import resource
import sys
import time
from pathlib import Path

TIMES_STAGE, COMMUTER_STAGE = "braunschweig.data.cordon_gate_times", "braunschweig.synthesis.incommuters"


def stage_name(stage_id):
    return re.sub(r"__[0-9a-f]{32}$", "", stage_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--source-cache", required=True)
    parser.add_argument("--view-dir", required=True)
    parser.add_argument("--step", required=True, choices=["times", "straight_line", "travel_time"])
    parser.add_argument("--gate-times", help="view directory of the step 'times', needed by the arm travel_time")
    parser.add_argument("--set", action="append", default=[])
    parser.add_argument("--without-fleet", action="store_true", help="skip the draw of the cars, which no gate depends on")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logger = logging.getLogger("replay_gate_choice")
    sys.path.insert(0, os.getcwd())
    from braunschweig.synpp_fork import registry
    from synpp.pipeline import ExecuteContext

    source, view = Path(args.source_cache).resolve(), Path(args.view_dir).resolve()
    if view == source or source in view.parents or view in source.parents:
        raise SystemExit("--view-dir must lie outside the source cache")
    view.mkdir(parents=True)                                    # refuses an existing directory

    settings = registry.load_settings("configs/base_bs.yml", args.overlay)
    config = settings["config"]
    config["cordon_gate_choice"] = "travel_time" if args.step == "times" else args.step
    for item in args.set:
        key, value = item.split("=")
        config[key] = {"true": True, "false": False}.get(value, value)
    stages = registry.build_registry_from_settings(settings)
    target = TIMES_STAGE if args.step == "times" else COMMUTER_STAGE
    stage_id, = [i for i, s in stages.items() if str(s["descriptor"]) == target]
    stage = stages[stage_id]

    archived = [p.name[:-2] for p in source.glob("*.p")]
    inputs = {}
    for wanted in sorted(stage["dependencies"]):
        if stage_name(wanted) == TIMES_STAGE:
            os.symlink(Path(args.gate_times).resolve() / "result.p", view / (wanted + ".p"))
            inputs[wanted] = {"match": "step times of this replay"}
            continue
        matches = [wanted] if wanted in archived else [a for a in archived if stage_name(a) == stage_name(wanted)]
        if len(matches) != 1:
            raise SystemExit("%s: %d archived entries, expected 1" % (wanted, len(matches)))
        for suffix in (".p", ".cache"):
            entry = source / (matches[0] + suffix)
            if entry.exists():
                os.symlink(entry, view / (wanted + suffix), target_is_directory=entry.is_dir())
        inputs[wanted] = {"archived": matches[0], "match": "exact id" if matches[0] == wanted else "stage name"}
    with open(view / "inputs.json", "w", encoding="utf-8") as handle:
        json.dump({"stage": stage_id, "step": args.step, "set": args.set, "without_fleet": args.without_fleet, "inputs": inputs}, handle, indent=2, sort_keys=True)

    if args.without_fleet:                                      # default cars instead of the fleet draw (about 15 minutes)
        stage["config"]["vehicles_method"] = "default"
    out = view / ("%s.cache" % stage_id)
    out.mkdir()
    context = ExecuteContext(stage["config"], stage["required_stages"], stage["aliases"], str(view),
                             stage["dependencies"], str(out), {}, logger, {}, {})
    start = time.time()
    result = stage["wrapper"].execute(context)
    with open(view / "result.p", "wb") as handle:
        pickle.dump(result, handle, protocol=4)
    os.symlink(out, view / "stage_output", target_is_directory=True)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2
    logger.info("REPLAY DONE in %.0f s, peak %.1f GiB", time.time() - start, peak)


if __name__ == "__main__":
    main()
