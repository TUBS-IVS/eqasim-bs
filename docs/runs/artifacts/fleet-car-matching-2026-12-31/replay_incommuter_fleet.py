"""Replay the cars of the commuters from outside on the stored results of a full run, one process per arm (#929).

``agents``  Reads the commuters of the stored run once for all arms (the part ``agents`` of the replay of 2026-12-30, by import).
            Writes ``agents.pkl`` and ``agents_meta.json``.
``arm``     Calls ``build_incommuter_fleet`` of ``braunschweig.synthesis.incommuters`` of one code state on these agents, with the
            settings that the stage reads from the production config and a generator of the same seed in every arm. The code
            of the arm stands first in ``sys.path``. ``main`` is the code of origin/main, which does not know the switch.
            Writes the vehicles, the vehicle types, ``fleet_report.json`` and ``arm_meta.json``.

The stored results and ``agents.pkl`` hold restricted records. Nothing this script writes may leave the server except the
JSON files and the log. ``compare_car_matching.py`` makes the aggregate tables.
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

LOG = logging.getLogger("car_matching_commuter_replay")

SWITCH = "fleet_car_matching_enabled"
#: Arm -> the settings it puts over the production config.
ARMS = {"main": {}, "off": {SWITCH: False}, "on": {SWITCH: True}}
#: The stage adds this number to the seed of the run for its generator.
STAGE_SEED_OFFSET = 100000
ARTIFACTS = Path(__file__).resolve().parents[1]
EARLIER_AGENTS_REPLAY = ARTIFACTS / "fleet-holder-first-incommuters-2026-12-30/replay_incommuter_fleet.py"
RESIDENTS_REPLAY = ARTIFACTS / "fleet-holder-first-residents-2026-12-30/replay_household_stage.py"


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_arm(args) -> None:
    started = time.perf_counter()
    shared = load_module(RESIDENTS_REPLAY)
    code_dir = shared.activate_code(args.code_dir)
    from braunschweig import synpp_tokens
    from braunschweig.config_compose import compose
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis import incommuters
    from braunschweig.synthesis.vehicles import registered_proportions

    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    values = dict(composed["config"], data_path=str(code_dir / "eqasim-data/data"), random_seed=args.seed)
    if args.arm == "main" and SWITCH in values:
        raise ValueError(f"The code of origin/main must not know {SWITCH}")
    values.update(ARMS[args.arm])

    class StoredContext(shared.StoredContext):
        """Takes the two arguments of synpp that ``configure`` of this stage uses beyond those of the residents' stage."""

        def config(self, key, default=..., volatile=False):
            return super().config(key, default)

        def stage(self, name, alias=None):
            return super().stage(name)

    context = StoredContext(values, composed.get("aliases", {}), args.cache, args.output)
    incommuters.configure(context)
    agents, config = pd.read_pickle(args.agents), context.config
    holder_first = bool(config("fleet_holder_first_incommuters_enabled"))
    if not holder_first:
        raise ValueError("The production config has no holder for commuters, so there is nothing to compare")
    marques = bool(config("fleet_site_marques_enabled"))
    settings = dict(
        kba_bev_only=config("fleet_kba_bev_only_enabled"), household_margins=bool(config("fleet_household_margins_enabled")),
        powertrain_first=bool(config("fleet_powertrain_first_enabled")),
        euro_by_registration_year=bool(config("fleet_euro_by_registration_year_enabled")),
        max_ratio_to_registered=registered_proportions.limit_or_none(
            config("fleet_registered_proportions_enabled"), config("fleet_registered_proportions_max_ratio")),
        holder_first=holder_first, work_districts=agents["work_district"].to_numpy(),
        commute_km=agents["commute_km"].to_numpy(), work_sites=agents["work_site_id"].to_numpy(),
        area_age=bool(config("fleet_area_age_enabled")),
        site_marque_share=float(config("fleet_site_marque_share")) if marques else None)
    car_matching = args.arm != "main" and bool(config(SWITCH))
    if args.arm != "main":
        settings["car_matching"] = car_matching
    commit = shared.git(code_dir, "rev-parse", "HEAD")
    LOG.info("[arm %s] code %s, seed %d, %d agents", args.arm, commit, args.seed, len(agents))

    rng, report, begin = np.random.default_rng(args.seed + STAGE_SEED_OFFSET), {}, time.perf_counter()
    types, vehicles = incommuters.build_incommuter_fleet(
        agents["person_id"].to_numpy(), agents["mode"].to_numpy(), agents["orig_ars"].to_numpy(),
        agents["economic_status"].to_numpy(), agents["age"].to_numpy(), config("data_path"), rng, report=report, **settings)
    seconds = time.perf_counter() - begin
    vehicles.to_pickle(args.output / "vehicles.pkl")
    types.to_pickle(args.output / "types.pkl")
    (args.output / "fleet_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths = fleet_tables.draw_paths(
        config("data_path"), household_margins=settings["household_margins"], powertrain_first=settings["powertrain_first"],
        registered_ages=settings["max_ratio_to_registered"] is not None, holder_first=True)
    folder = Path(config("data_path")) / fleet_tables.KBA_SUBDIR
    tables = list(report.get("holder_first", {}).get("tables", []))
    if car_matching:
        from braunschweig.synthesis.vehicles.car_matching import WORK_LIFTS_FILE
        tables.append(WORK_LIFTS_FILE)
    paths.update({name: folder / name for name in tables})
    meta = dict(
        arm=args.arm, code_commit=commit,
        changed_tracked_files=shared.git(code_dir, "status", "--porcelain", "--untracked-files=no").splitlines(),
        seed=args.seed, requested_stages=context.requested,
        fleet_settings={key: value for key, value in sorted(context.values.items()) if key.startswith("fleet_")},
        settings={key: value for key, value in settings.items() if not isinstance(value, np.ndarray)},
        # Equal in two arms: the draw has taken the same numbers from the generator of the stage.
        generator_after=str(rng.bit_generator.state["state"]["state"]),
        input_sha256={name: synpp_tokens.text_file_sha256(path) for name, path in sorted(paths.items())},
        cars=len(vehicles), draw_seconds=round(seconds, 1), process_seconds=round(time.perf_counter() - started, 1),
        python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__)
    try:
        import resource
        meta["peak_memory_gb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2)
    except ImportError:  # Windows
        LOG.warning("[arm %s] peak memory not measured: no module resource", args.arm)
    (args.output / "arm_meta.json").write_text(json.dumps(meta, indent=2, default=str) + "\n", encoding="utf-8")
    LOG.info("[arm %s] done: %d cars, draw %.1f s", args.arm, len(vehicles), seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=["agents", "arm"])
    parser.add_argument("--arm", choices=ARMS, help="for part arm")
    parser.add_argument("--agents", type=Path, help="for part arm: agents.pkl of part agents")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the arm, with the local-only input tables")
    parser.add_argument("--cache", type=Path, required=True, help="folder of the stored stage results, only read")
    parser.add_argument("--output", type=Path, required=True, help="new folder")
    parser.add_argument("--seed", type=int, default=1234)
    args = parser.parse_args()
    if args.part == "arm" and not (args.arm and args.agents):
        parser.error("part arm needs --arm and --agents")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    args.output.mkdir(parents=True, exist_ok=False)
    if args.part == "agents":
        load_module(EARLIER_AGENTS_REPLAY).run_agents(args)
    else:
        run_arm(args)


if __name__ == "__main__":
    main()
