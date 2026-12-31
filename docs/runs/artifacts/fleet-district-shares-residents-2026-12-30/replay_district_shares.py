"""Replay the household vehicle stage for the arms of issue #913.

Same method, arguments and output as part ``arm`` of ``replay_household_stage.py`` of the run manifest
``fleet-holder-first-residents-2026-12-30``, which this script runs with other arms. They set the two switches of ADR-0304;
``old_order_ab`` also switches the holder drawn first and the marques of the work sites off.
"""

import importlib.util
from pathlib import Path

REPLAY = (Path(__file__).resolve().parents[1]
          / "fleet-holder-first-residents-2026-12-30/replay_household_stage.py")
DISTRICT_SHARES = "fleet_district_shares_after_place_factors_enabled"
NO_GRID_IN_CITIES = "fleet_grid_tilt_skips_company_fleet_cities_enabled"
BOTH = {DISTRICT_SHARES: True, NO_GRID_IN_CITIES: True}

if __name__ == "__main__":
    spec = importlib.util.spec_from_file_location("replay_household_stage", REPLAY)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    replay.ARMS = {
        "base": {DISTRICT_SHARES: False, NO_GRID_IN_CITIES: False},
        "a": {DISTRICT_SHARES: True, NO_GRID_IN_CITIES: False},
        "ab": BOTH,
        "ab_again": BOTH,
        "old_order_ab": {**BOTH, replay.HOLDER_FIRST: False, replay.SITE_MARQUES: False},
    }
    replay.main()
