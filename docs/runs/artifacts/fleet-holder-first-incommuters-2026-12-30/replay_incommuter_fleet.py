"""Replay the cars of the in-commuters on the stored results of a full run, one process per arm (#917).

``agents``  Reads the in-commuters of the stored run once for all arms: mode, origin district, age, district and site of the
            workplace, the economic status of the survey donor and the routed length of the commute, which the function of the
            stage computes from the stored places. Writes ``agents.pkl`` and ``agents_meta.json``.
``arm``     Calls ``build_incommuter_fleet`` of ``braunschweig.synthesis.incommuters`` of one code state on these agents, with
            the settings that ``configure`` of the stage reads from the production config and a generator of the same seed in
            every arm. The code of the arm stands first in ``sys.path``. Writes the vehicles, the vehicle types,
            ``fleet_report.json`` and ``arm_meta.json``.

The stored results hold restricted records. Nothing this script writes may leave the server except the JSON files and the log.
``compare_incommuter_fleet.py`` makes the aggregate tables.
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

LOG = logging.getLogger("incommuter_fleet_replay")

SWITCH = "fleet_holder_first_incommuters_enabled"
#: Arm -> what the draw of the holder gets. ``None``: ``main``, the code of origin/main, which does not know the switch.
#: ``on_again`` repeats ``on``.
ARMS = {
    "main": None,
    "off": dict(holder_first=False),
    "on_no_marques": dict(holder_first=True, marques=False, area_age=True),
    "on_no_age_step": dict(holder_first=True, marques=True, area_age=False),
    "on": dict(holder_first=True, marques=True, area_age=True),
    "on_again": dict(holder_first=True, marques=True, area_age=True),
}
#: The stage adds this number to the seed of the run for its generator.
STAGE_SEED_OFFSET = 100000
RESIDENTS_REPLAY = (Path(__file__).resolve().parents[1]
                    / "fleet-holder-first-residents-2026-12-30/replay_household_stage.py")


def residents_replay():
    """The replay of the residents' cars, for its context double and its code of the arm."""
    spec = importlib.util.spec_from_file_location("replay_household_stage", RESIDENTS_REPLAY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepared(args, arm: str):
    """The stage module and a context that went through ``configure`` with the production config."""
    shared = residents_replay()
    code_dir = shared.activate_code(args.code_dir)
    from braunschweig.config_compose import compose
    from braunschweig.synthesis import incommuters

    composed = compose(str(code_dir / "configs/base_bs.yml"), str(code_dir / "configs/overlays/test_100pct.yml"))
    config = dict(composed["config"], data_path=str(code_dir / "eqasim-data/data"), random_seed=args.seed)
    if arm == "main" and SWITCH in config:
        raise ValueError(f"The code of origin/main must not know {SWITCH}")
    if arm == "off":
        config[SWITCH] = False

    class StoredContext(shared.StoredContext):
        """Takes the two arguments of synpp that ``configure`` of this stage uses beyond those of the residents' stage."""

        def config(self, key, default=..., volatile=False):
            return super().config(key, default)

        def stage(self, name, alias=None):
            return super().stage(name)

    context = StoredContext(config, composed.get("aliases", {}), args.cache, args.output)
    incommuters.configure(context)
    return incommuters, context, code_dir, shared


def run_agents(args) -> None:
    incommuters, context, _, shared = prepared(args, "on")
    # Not requested by the stage under its own name, so that it is read apart.
    context.requested += ["braunschweig.synthesis.incommuters", "braunschweig.data.hts.mid_donor"]
    context = context.executing()
    frames = context.stage("braunschweig.synthesis.incommuters")
    donors = context.stage("braunschweig.data.hts.mid_donor")[1].drop_duplicates("person_id").set_index("person_id")
    places = context.stage(incommuters.WORKPLACE_PLACES_STAGE).drop_duplicates("location_id").set_index("location_id")
    persons, validation = frames["persons"].reset_index(drop=True), frames["validation"].reset_index(drop=True)
    times = frames["gate_times"].set_index("person_id").reindex(persons["person_id"]).reset_index(drop=True)
    if not (len(persons) == len(validation) == len(times)) or times["work_x"].isna().any():
        raise ValueError("The frames of the stored in-commuters do not have the same agents")
    real_home = validation["entry_kind"].eq("real_origin").to_numpy()
    # Without a real home the origin is the population centre of the district, so that the entry point only stands in.
    commute_km, n_fallback = incommuters._agent_commute_km(
        times["home_x"].where(real_home, validation["entry_x"]).to_numpy(float),
        times["home_y"].where(real_home, validation["entry_y"]).to_numpy(float),
        times["work_x"].to_numpy(float), times["work_y"].to_numpy(float), real_home, validation["ars5"].to_numpy(),
        context.stage("braunschweig.data.cordon_gemeinden"), incommuters.ROUTED_DETOUR_FACTOR)
    agents = pd.DataFrame({
        "person_id": persons["person_id"], "mode": validation["mode"], "orig_ars": validation["ars5"].astype(str),
        "age": persons["age"].astype(float), "economic_status": persons["hts_id"].map(donors["economic_status"]),
        "work_district": times["realised_district"].astype(str), "commute_km": commute_km,
        "work_site_id": persons["work_location_id"].map(places["site_id"])})
    missing = agents.isna().sum()
    if missing.any() or n_fallback:
        raise ValueError(f"Agents without a value: {missing[missing > 0].to_dict()}, without a commute length: {n_fallback}")
    agents.to_pickle(args.output / "agents.pkl")
    meta = dict(agents=len(agents), modes=agents["mode"].value_counts().to_dict(), real_homes=int(real_home.sum()),
                stored_results=context.files)
    (args.output / "agents_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    LOG.info("[agents] %s", meta)


def run_arm(args) -> None:
    started = time.perf_counter()
    incommuters, context, code_dir, shared = prepared(args, args.arm)
    from braunschweig import synpp_tokens
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis.vehicles import registered_proportions

    agents, config, arm = pd.read_pickle(args.agents), context.config, ARMS[args.arm]
    settings = dict(
        kba_bev_only=config("fleet_kba_bev_only_enabled"), household_margins=bool(config("fleet_household_margins_enabled")),
        powertrain_first=bool(config("fleet_powertrain_first_enabled")),
        euro_by_registration_year=bool(config("fleet_euro_by_registration_year_enabled")),
        max_ratio_to_registered=registered_proportions.limit_or_none(
            config("fleet_registered_proportions_enabled"), config("fleet_registered_proportions_max_ratio")))
    if arm is not None:
        settings["holder_first"] = arm["holder_first"]
    if arm and arm["holder_first"]:
        settings.update(
            work_districts=agents["work_district"].to_numpy(), commute_km=agents["commute_km"].to_numpy(),
            work_sites=agents["work_site_id"].to_numpy(), area_age=arm["area_age"],
            site_marque_share=config("fleet_site_marque_share") if arm["marques"] else None)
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
        registered_ages=settings["max_ratio_to_registered"] is not None,
        **({"holder_first": True} if settings.get("holder_first") else {}))
    folder = Path(config("data_path")) / fleet_tables.KBA_SUBDIR
    paths.update({name: folder / name for name in report.get("holder_first", {}).get("tables", [])})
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
    run_arm(args) if args.part == "arm" else run_agents(args)


if __name__ == "__main__":
    main()
