#!/usr/bin/env python3
"""Run the in-commuter stage of this checkout on the cached inputs of an earlier run, without writing into that cache.

Derived from docs/runs/artifacts/student-synthesis-smoke-20261127/scripts/run_stages_readonly.py. Difference: the
configuration of some upstream stages changed since the archived run, so their synpp ids differ. Both arms of the
comparison must read the SAME inputs, so a dependency is matched by its stage name and the one archived entry is linked
under the id this checkout asks for. Every such match is written to ``inputs.json`` (exact id or by name).

    python replay_incommuters.py --overlay RUN.yml --source-cache CACHE --view-dir NEW_DIR [--set KEY=VALUE ...]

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

STAGE = "braunschweig.synthesis.incommuters"


def stage_name(stage_id):
    return re.sub(r"__[0-9a-f]{32}$", "", stage_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--source-cache", required=True)
    parser.add_argument("--view-dir", required=True)
    parser.add_argument("--set", action="append", default=[], help="KEY=VALUE, applied to the config; true and false become booleans, the rest stays text")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logger = logging.getLogger("replay_incommuters")
    sys.path.insert(0, os.getcwd())
    from braunschweig.synpp_fork import registry
    from synpp.pipeline import ExecuteContext

    source, view = Path(args.source_cache).resolve(), Path(args.view_dir).resolve()
    if view == source or source in view.parents or view in source.parents:
        raise SystemExit("--view-dir must lie outside the source cache")
    view.mkdir(parents=True)                                    # refuses an existing directory

    settings = registry.load_settings("configs/base_bs.yml", args.overlay)
    config = settings["config"]
    for item in args.set:
        key, value = item.split("=")
        config[key] = {"true": True, "false": False}.get(value, value)
    stages = registry.build_registry_from_settings(settings)
    stage_id, = [i for i, s in stages.items() if str(s["descriptor"]) == STAGE]
    stage = stages[stage_id]

    archived = [p.name[:-2] for p in source.glob("*.p")]
    inputs = {}
    for wanted in sorted(stage["dependencies"]):
        matches = [wanted] if wanted in archived else [a for a in archived if stage_name(a) == stage_name(wanted)]
        if len(matches) != 1:
            raise SystemExit("%s: %d archived entries, expected 1" % (wanted, len(matches)))
        for suffix in (".p", ".cache"):
            target = source / (matches[0] + suffix)
            if target.exists():
                os.symlink(target, view / (wanted + suffix), target_is_directory=target.is_dir())
        inputs[wanted] = {"archived": matches[0], "match": "exact id" if matches[0] == wanted else "stage name"}
    with open(view / "inputs.json", "w", encoding="utf-8") as handle:
        json.dump({"stage": stage_id, "set": args.set, "inputs": inputs}, handle, indent=2, sort_keys=True)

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
