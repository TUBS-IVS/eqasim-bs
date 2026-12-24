#!/usr/bin/env python3
"""Run one synpp stage of this checkout on the cached inputs of an earlier run, without writing into that cache.

Derived from docs/runs/artifacts/incommuter-homes-2026-12-16/scripts/replay_incommuters.py (itself derived from
docs/runs/artifacts/student-synthesis-smoke-20261127/scripts/run_stages_readonly.py); the stage is now an option. The
configuration of some upstream stages may have changed since the archived run, so their synpp ids differ. All arms of a
comparison must read the SAME inputs, so a dependency is matched by its stage name and the one archived entry is linked
under the id this checkout asks for. Every such match is written to ``inputs.json`` (exact id or by name).

Capture (issue #875): the student stage does not export the direct travel time of its drivers, the shift that moved a
day earlier or which days the timetable check switched to the car. When the replayed stage module has
``_direct_times`` / ``_depart_by_direct_way``, and for ``braunschweig.matsim.scenario.day_end_margin.late_day_shift_s``
as the stage calls it, what these return (or which drivers they got) is recorded and saved as ``captured.p``
in the view directory. The wrappers only record: they hand back the very object the original returned. A stage module
without these functions (``origin/main``) gives an empty record.

    python replay_stage.py --stage braunschweig.synthesis.student_incommuters --overlay RUN.yml --source-cache CACHE \\
        --view-dir NEW_DIR [--set KEY=VALUE ...]

Run from the repository root of the code state to test, in the eqasim environment (Linux: symlinks, ``resource``).
"""
import argparse
import copy
import importlib
import json
import logging
import os
import pickle
import re
import sys
import time
from pathlib import Path

import numpy as np


def stage_name(stage_id):
    return re.sub(r"__[0-9a-f]{32}$", "", stage_id)


def record_calls(owner, name, store, summarise):
    """Replace ``owner.name`` by a wrapper that appends ``summarise(result, args, kwargs)`` to ``store`` and returns the
    original result unchanged. Returns False (nothing wrapped) when ``owner`` has no ``name``."""
    original = getattr(owner, name, None)
    if original is None:
        return False

    def wrapper(*args, **kwargs):
        result = original(*args, **kwargs)
        store.append(summarise(result, args, kwargs))
        return result

    wrapper.__wrapped__ = original
    setattr(owner, name, wrapper)
    return True


def install_capture(stage_module):
    """Wrap the functions named in the module docstring; returns the record dict that ``captured.p`` is written from."""
    from braunschweig.matsim.scenario import day_end_margin

    captured = {"direct_times": [], "late_day_shift": [], "depart_by_direct_way_drivers": [], "wrapped": []}
    plan = (
        (stage_module, "_direct_times", "direct_times", lambda result, args, kwargs: copy.deepcopy(result)),
        # the shift of the stage's own call (move_s, late, unresolved), made as ``day_end_margin.late_day_shift_s(...)``
        (day_end_margin, "late_day_shift_s", "late_day_shift",
         lambda result, args, kwargs: tuple(np.array(part, copy=True) for part in result)),
        # which drivers each call replaced: the first all drivers, the second the days the timetable check made car days
        (stage_module, "_depart_by_direct_way", "depart_by_direct_way_drivers",
         lambda result, args, kwargs: np.array(args[1] if len(args) > 1 else kwargs["drivers"], dtype=bool)),
    )
    for owner, name, key, summarise in plan:
        if record_calls(owner, name, captured[key], summarise):
            captured["wrapped"].append("%s.%s" % (owner.__name__, name))
    return captured


def peak_gib(logger):
    """Peak resident memory in GiB; ``None`` (logged) where the Linux-only module ``resource`` is missing."""
    try:
        import resource
    except ImportError:
        logger.warning("module resource is missing (not Linux): the peak memory is not reported")
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 ** 2


def parse_settings(items):
    """``KEY=VALUE`` items to a dict; ``true`` and ``false`` become booleans, the rest stays text."""
    parsed = {}
    for item in items:
        if "=" not in item:
            raise SystemExit("--set needs KEY=VALUE, got %r" % item)
        key, value = item.split("=", 1)
        parsed[key] = {"true": True, "false": False}.get(value, value)
    return parsed


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", required=True, help="descriptor of the stage, e.g. braunschweig.synthesis.student_incommuters")
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--source-cache", required=True)
    parser.add_argument("--view-dir", required=True)
    parser.add_argument("--set", action="append", default=[], help="KEY=VALUE, applied to the config; true and false become booleans, the rest stays text")
    return parser


def main():
    args = build_parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logger = logging.getLogger("replay_stage")
    sys.path.insert(0, os.getcwd())
    from braunschweig.synpp_fork import registry
    from synpp.pipeline import ExecuteContext

    source, view = Path(args.source_cache).resolve(), Path(args.view_dir).resolve()
    if view == source or source in view.parents or view in source.parents:
        raise SystemExit("--view-dir must lie outside the source cache")
    settings_by_key = parse_settings(args.set)
    view.mkdir(parents=True)                                    # refuses an existing directory

    settings = registry.load_settings("configs/base_bs.yml", args.overlay)
    config = settings["config"]
    config.update(settings_by_key)
    stages = registry.build_registry_from_settings(settings)
    stage_id, = [i for i, s in stages.items() if str(s["descriptor"]) == args.stage]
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

    captured = install_capture(importlib.import_module(args.stage))
    logger.info("capture wraps: %s", captured["wrapped"] or "nothing (the stage module has none of them)")

    out = view / ("%s.cache" % stage_id)
    out.mkdir()
    context = ExecuteContext(stage["config"], stage["required_stages"], stage["aliases"], str(view),
                             stage["dependencies"], str(out), {}, logger, {}, {})
    start = time.time()
    result = stage["wrapper"].execute(context)
    with open(view / "result.p", "wb") as handle:
        pickle.dump(result, handle, protocol=4)
    with open(view / "captured.p", "wb") as handle:
        pickle.dump(captured, handle, protocol=4)
    os.symlink(out, view / "stage_output", target_is_directory=True)
    peak = peak_gib(logger)
    logger.info("REPLAY DONE in %.0f s, peak %s GiB", time.time() - start, "n/a" if peak is None else "%.1f" % peak)


if __name__ == "__main__":
    main()
