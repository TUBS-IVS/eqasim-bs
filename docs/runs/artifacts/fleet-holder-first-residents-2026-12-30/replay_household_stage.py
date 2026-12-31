"""Replay the household vehicle stage on the stored results of a full run, one process per arm (#910).

``arm``    Runs ``configure``, ``validate`` and ``execute`` of ``braunschweig.synthesis.vehicles.cars.household`` of one code
           state. A context double hands the stage the stored results of its parents, unchanged. The code of the arm stands
           first in ``sys.path``. Writes the vehicles, the vehicle types, ``household_report.json`` and ``arm_meta.json``.
``order``  Draws the holders and owners of arm ``on`` once more from persons, homes and register in a random row order, and
           writes the holder and the owner per household and slot (check 9 of the design).

The stored results hold restricted records. Nothing this script writes may leave the server except ``household_report.json``,
``arm_meta.json`` and the log. ``compare_holder_first.py`` makes the aggregate tables.
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import pickle
import platform
import resource
import subprocess
import sys
import time

import numpy as np
import pandas as pd

LOG = logging.getLogger("holder_first_replay")

HOLDER_FIRST, SITE_MARQUES = "fleet_holder_first_enabled", "fleet_site_marques_enabled"
#: Arm -> the switches it sets. ``main`` is the code of origin/main, which knows neither. ``on_again`` repeats ``on``.
ARMS = {
    "main": {},
    "off": {HOLDER_FIRST: False, SITE_MARQUES: False},
    "on_no_marques": {HOLDER_FIRST: True, SITE_MARQUES: False},
    "on": {HOLDER_FIRST: True, SITE_MARQUES: True},
    "on_again": {HOLDER_FIRST: True, SITE_MARQUES: True},
}


class StoredContext:
    """The part of the synpp context the stage uses. Records the requested stages; loads a stored result on first use."""

    def __init__(self, config: dict, aliases: dict, cache: Path, output: Path):
        self.values, self.aliases, self.cache, self.output = dict(config), aliases, cache, output
        self.requested, self.files, self.loaded = [], {}, {}

    def config(self, key, default=...):
        if default is not ...:
            self.values.setdefault(key, default)
        return self.values[key]

    def stage(self, name):
        if name not in self.requested:
            self.requested.append(name)
        return name  # configure only declares the stage

    def path(self):
        return str(self.output)

    def executing(self) -> "StoredContext":
        self.stage = self._result
        return self

    def _result(self, name):
        if name not in self.requested:
            raise ValueError(f"{name} was not requested in configure")
        if name not in self.loaded:
            stored = self.aliases.get(name, name)
            files = sorted(self.cache.glob(f"{stored}__*.p"))
            if len(files) != 1:
                raise ValueError(f"Expected one stored result of {stored}, found {[path.name for path in files]}")
            with files[0].open("rb") as handle:
                self.loaded[name] = pickle.load(handle)
            self.files[name] = files[0].name
            LOG.info("[stored] %s <- %s", name, files[0].name)
        return self.loaded[name]


def activate_code(code_dir: Path) -> Path:
    code_dir = code_dir.resolve()
    sys.path.insert(0, str(code_dir))
    import braunschweig

    if code_dir not in Path(braunschweig.__file__).resolve().parents:
        raise RuntimeError(f"braunschweig was imported from {braunschweig.__file__}, not from the code of the arm")
    return code_dir


def git(code_dir: Path, *command) -> str:
    return subprocess.run(["git", "-C", str(code_dir), *command], capture_output=True, text=True, check=True).stdout.strip()


def prepared(args, arm: str):
    """The stage module and a context that went through ``configure`` and ``validate``."""
    code_dir = activate_code(args.code_dir)
    from braunschweig.config_compose import compose
    from braunschweig.synthesis.vehicles.cars import household

    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    config = dict(composed["config"], data_path=str(code_dir / "eqasim-data/data"), random_seed=args.seed)
    if arm == "main" and {HOLDER_FIRST, SITE_MARQUES} & set(config):
        raise ValueError("The code of origin/main must not know the switches")
    config.update(ARMS[arm])
    context = StoredContext(config, composed.get("aliases", {}), args.cache, args.output)
    household.configure(context)
    token = household.validate(context)
    return household, context.executing(), code_dir, token


def run_arm(args) -> None:
    started = time.perf_counter()
    household, context, code_dir, token = prepared(args, args.arm)
    LOG.info("[arm %s] code %s, seed %d, stages %s", args.arm, git(code_dir, "rev-parse", "HEAD"), args.seed, context.requested)
    begin = time.perf_counter()
    types, vehicles = household.execute(context)
    seconds = time.perf_counter() - begin
    vehicles.to_pickle(args.output / "vehicles.pkl")
    types.to_pickle(args.output / "types.pkl")
    meta = dict(
        arm=args.arm, code_commit=git(code_dir, "rev-parse", "HEAD"),
        changed_tracked_files=git(code_dir, "status", "--porcelain", "--untracked-files=no").splitlines(), seed=args.seed,
        requested_stages=context.requested, stored_results=context.files,
        fleet_settings={key: value for key, value in sorted(context.values.items())
                        if key.startswith("fleet_") or key == "hbefa_segment_size_map"},
        input_sha256=token["fleet_inputs"], vehicles=len(vehicles),
        household_cars=int(vehicles["type_id"].ne("default_car").sum()), execute_seconds=round(seconds, 1),
        process_seconds=round(time.perf_counter() - started, 1),
        peak_memory_gb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2),
        python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__)
    (args.output / "arm_meta.json").write_text(json.dumps(meta, indent=2, default=str) + "\n", encoding="utf-8")
    LOG.info("[arm %s] done: %d vehicles, execute %.1f s, peak %.2f GB", args.arm, len(vehicles), seconds, meta["peak_memory_gb"])


def run_order(args) -> None:
    household, context, _, _ = prepared(args, "on")
    random = np.random.default_rng(args.shuffle_seed)

    def shuffled(frame):
        return frame.iloc[random.permutation(len(frame))].reset_index(drop=True)

    persons = shuffled(context.stage("synthesis.population.enriched"))
    homes = shuffled(context.stage("synthesis.population.spatial.home.zones"))
    register = shuffled(context.stage(household.REGISTER_STAGE)["register"])
    cars = household.build_household_car_frame(
        persons, homes, context.stage("braunschweig.data.bbsr.regiostar"), include_ags=True)
    cars["car_slot"] = cars.groupby("household_id", sort=False).cumcount()
    cars, _, _ = household._draw_holders(shuffled(cars), persons, register, context.config("data_path"), args.seed,
                                         context.config("fleet_site_marque_share"))
    cars[["household_id", "car_slot", "owner_id", "holder_type"]].to_pickle(args.output / "holders.pkl")
    LOG.info("[order] %d cars drawn from shuffled rows", len(cars))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=["arm", "order"])
    parser.add_argument("--arm", choices=ARMS, help="for part arm")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the arm, with the local-only input tables")
    parser.add_argument("--cache", type=Path, required=True, help="folder of the stored stage results, only read")
    parser.add_argument("--output", type=Path, required=True, help="new folder")
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--shuffle-seed", type=int, default=1, help="for part order")
    args = parser.parse_args()
    if args.part == "arm" and not args.arm:
        parser.error("part arm needs --arm")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    args.output.mkdir(parents=True, exist_ok=False)
    run_arm(args) if args.part == "arm" else run_order(args)


if __name__ == "__main__":
    main()
