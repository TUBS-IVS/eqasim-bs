"""Replay the household vehicle stage on the stored results of a full run, one process per arm (#929).

``--arm``  Runs ``configure``, ``validate`` and ``execute`` of ``braunschweig.synthesis.vehicles.cars.household`` of one code
           state. A context double hands the stage the stored results of its parents, unchanged. The code of the arm stands
           first in ``sys.path``. ``main`` is the code of origin/main, which does not know the switch. Writes the vehicles, the
           vehicle types, ``household_report.json`` and ``arm_meta.json``.

With the exchange on, three functions of the stage are wrapped, without a change to them, and the arm also writes

* ``exchange_check.json``: the cars before and after the exchange, compared per stratum over all car columns (check 2), and
  the columns of the frame before the draw (the columns of the place);
* ``places.pkl``: per household car its stratum and what the exchange knew about the place (day, kind of house, persons,
  cars, distance of the day of the car's person).

The stored results, ``vehicles.pkl`` and ``places.pkl`` hold restricted records. Nothing this script writes may leave the
server except ``household_report.json``, ``exchange_check.json``, ``arm_meta.json`` and the log. ``compare_car_matching.py``
makes the aggregate tables. The check inside the arm is not counted in ``execute_seconds`` but does add to the peak memory.

The context double and the checks of the code are those of the replay of the residents' cars of 2026-12-30.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
from pathlib import Path
import platform
import sys
import time

import numpy as np
import pandas as pd

LOG = logging.getLogger("car_matching_replay")

SWITCH, ROUNDS = "fleet_car_matching_enabled", "fleet_car_matching_rounds"
#: Arm -> the settings it puts over the production config. ``main`` is the code of origin/main. ``on_again`` repeats ``on``.
ARMS = {
    "main": {},
    "off": {SWITCH: False},
    "on": {SWITCH: True},
    "on_again": {SWITCH: True},
    "on_80_rounds": {SWITCH: True, ROUNDS: 80},
}
EARLIER_REPLAY = (Path(__file__).resolve().parents[1]
                  / "fleet-holder-first-residents-2026-12-30/replay_household_stage.py")


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record_exchange(household, compare) -> dict:
    """Wrap the exchange, the traits of the places and the home parking of the stage module; returns what they saw.

    The wrapped functions return what the stage's functions return. The dictionary is filled while ``execute`` runs.
    """
    record = {"check_seconds": 0.0}
    match_cars, place_traits, home_parking = household._match_cars, household._place_traits, household._draw_home_parking

    def traits_of(places, is_main, days, df_persons, building_type):
        traits, without_day = place_traits(places, is_main, days, df_persons, building_type)
        km = days["day_km"].reindex(places["owner_id"]).to_numpy(dtype=float)
        record["places"] = traits.assign(
            household_id=places["household_id"].to_numpy(), car_slot=places["car_slot"].to_numpy(),
            day_km=np.where(is_main & np.isfinite(km), km, 0.0), without_day=without_day)
        return traits, without_day

    def matched(df_spec, df_cars, *arguments):
        begin = time.perf_counter()
        places = df_cars.sort_values(["household_id", "car_slot"], ignore_index=True)
        before = df_spec.iloc[pd.Index(df_spec["vehicle_id"]).get_indexer(places["vehicle_id"])].reset_index(drop=True)
        spent = time.perf_counter() - begin
        cars, is_main, report = match_cars(df_spec, df_cars, *arguments)
        begin = time.perf_counter()
        columns = [name for name in cars.columns if name not in places.columns]
        stratum = compare.strata_codes(places, household.STRATUM_COLUMNS)
        record["check"] = compare.same_cars_per_stratum(before, stratum, cars, stratum, columns)
        record["place_columns"] = list(places.columns)
        record["places"] = record["places"].assign(stratum=stratum)
        record["check_seconds"] = spent + time.perf_counter() - begin
        LOG.info("[exchange check] %s", record["check"])
        return cars, is_main, report

    def parked(context, df_spec, *arguments):
        columns = set(df_spec.columns)
        result, report = home_parking(context, df_spec, *arguments)
        record["parking_columns"] = sorted(set(result.columns) - columns - {"building_type_3class"})
        return result, report

    household._match_cars, household._place_traits, household._draw_home_parking = matched, traits_of, parked
    return record


def run_arm(args) -> None:
    import resource  # not there on Windows, where only the wrappers are tried

    started = time.perf_counter()
    shared, compare = load_module(EARLIER_REPLAY), load_module(Path(__file__).with_name("compare_car_matching.py"))
    code_dir = shared.activate_code(args.code_dir)
    from braunschweig.config_compose import compose
    from braunschweig.synthesis.vehicles.cars import household

    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    config = dict(composed["config"], data_path=str(code_dir / "eqasim-data/data"), random_seed=args.seed)
    if args.arm == "main" and SWITCH in config:
        raise ValueError(f"The code of origin/main must not know {SWITCH}")
    config.update(ARMS[args.arm])
    context = shared.StoredContext(config, composed.get("aliases", {}), args.cache, args.output)
    household.configure(context)
    token = household.validate(context)
    record = record_exchange(household, compare) if ARMS[args.arm].get(SWITCH) else None
    context = context.executing()
    commit = shared.git(code_dir, "rev-parse", "HEAD")
    LOG.info("[arm %s] code %s, seed %d, stages %s", args.arm, commit, args.seed, context.requested)

    begin = time.perf_counter()
    types, vehicles = household.execute(context)
    seconds = time.perf_counter() - begin
    vehicles.to_pickle(args.output / "vehicles.pkl")
    types.to_pickle(args.output / "types.pkl")
    if record is not None:
        if "check" not in record:
            raise RuntimeError(f"Arm {args.arm}: the stage did not run the exchange")
        seconds -= record["check_seconds"]
        record["places"].to_pickle(args.output / "places.pkl")
        found = dict(record["check"], place_columns=record["place_columns"],
                     parking_columns=record.get("parking_columns", []))
        (args.output / "exchange_check.json").write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    meta = dict(
        arm=args.arm, code_commit=commit,
        changed_tracked_files=shared.git(code_dir, "status", "--porcelain", "--untracked-files=no").splitlines(),
        seed=args.seed, requested_stages=context.requested, stored_results=context.files,
        fleet_settings={key: value for key, value in sorted(context.values.items())
                        if key.startswith("fleet_") or key == "hbefa_segment_size_map"},
        input_sha256=token["fleet_inputs"], vehicles=len(vehicles),
        household_cars=int(vehicles["type_id"].ne("default_car").sum()), execute_seconds=round(seconds, 1),
        check_seconds=round(record["check_seconds"], 1) if record else 0.0,
        process_seconds=round(time.perf_counter() - started, 1),
        peak_memory_gb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2),
        python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__)
    (args.output / "arm_meta.json").write_text(json.dumps(meta, indent=2, default=str) + "\n", encoding="utf-8")
    LOG.info("[arm %s] done: %d vehicles, execute %.1f s, peak %.2f GB", args.arm, len(vehicles), seconds, meta["peak_memory_gb"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the arm, with the local-only input tables")
    parser.add_argument("--cache", type=Path, required=True, help="folder of the stored stage results, only read")
    parser.add_argument("--output", type=Path, required=True, help="new folder")
    parser.add_argument("--seed", type=int, default=1234)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    args.output.mkdir(parents=True, exist_ok=False)
    run_arm(args)


if __name__ == "__main__":
    main()
