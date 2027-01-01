# tests/test_configs_composed.py
"""Contract tests on the composed production configs (base + each overlay).

Guards against the two failure classes that motivated the composition redesign:
(1) a stale PopulationSim settings file (the float-seed ~20x slowdown, ADR-0056)
being wired into any scale again, and (2) feature blocks drifting apart between
scales (the 100pct config once silently lost the smart-'other' block).
"""
from pathlib import Path

import pytest

from braunschweig.config_compose import compose

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = REPO_ROOT / "configs" / "base_bs.yml"
OVERLAYS = REPO_ROOT / "configs" / "overlays"

ALL_OVERLAYS = ["test.yml", "test_matsim.yml", "test_1pct.yml", "test_25pct.yml",
                "test_100pct.yml", "escort_reuse_5pct.yml", "test_household_sharing.yml"]
SCALE_OVERLAYS = ["test_1pct.yml", "test_25pct.yml", "test_100pct.yml"]

# Every feature flag the base must switch ON for every scale (drift guard).
FEATURE_FLAGS_ON = [
    "freight_enabled", "work_building_potentials", "secondary_building_potentials",
    "secondary_distance_by_purpose",
    "secondary_distance_class_refinement",  # code default False: ON only through base_bs.yml (ADR-0268)
    "secondary_shop_daily_split", "secondary_leisure_subtype_split",
    "secondary_other_subtype_split", "leisure_visit_building_potential",
    "education_building_distribution", "kita_service_areas", "kita_capacity_limits", "kita_estimated_limits",
    "education_gravity_enabled", "education_adult_venues_enabled",
    "fleet_model_enabled", "fleet_model_brands", "fleet_hsn_tsn_attributes",
    # Fleet realism upgrade (issue #277, ADR-0081..ADR-0086). Guarded here so a
    # production-enabled feature can never quietly disappear from the resolved
    # config again -- the defect class ADR-0078/#253 removed.
    "fleet_ev_income_tilt", "fleet_euro6_substage", "fleet_wohnmobile_age_tilt",
    "fleet_gemeinde_bev_composition_tilt",
    "fleet_holder_enabled",
    "household_vehicle_sharing_enabled",  # code default False: ON only through base_bs.yml (ADR-0311)
    "driving_cost_per_car_enabled",  # code default False: ON only through base_bs.yml (ADR-0313)
    "fleet_area_age_enabled",
    "fleet_variant_age_power_enabled",
    "fleet_model_age_matching_enabled",
    "fleet_adac_catalogue_enabled",
    "fleet_kba_emissions_enabled",
    "fleet_euro_cross_age_enabled",
    "fleet_euro_variant_exchange_enabled",
    "fleet_joint_age_power_euro_enabled",
    "fleet_hbefa_detail_enabled",
    "fleet_power_age_margins_enabled",
    "fleet_power_conditioning_enabled",
    "fleet_home_parking_charging_enabled",
    "fleet_regional_parking_charging_enabled",
    "fleet_regional_power_enabled",
    "fleet_strict_engine_matching_enabled",
    "fleet_kba_bev_only_enabled",
    "fleet_household_margins_enabled",
    "fleet_powertrain_first_enabled",
    "fleet_district_shares_after_place_factors_enabled",
    "fleet_grid_tilt_skips_company_fleet_cities_enabled",
    "fleet_euro_by_registration_year_enabled",
    "fleet_registered_proportions_enabled",
    "fleet_holder_first_enabled",
    "fleet_site_marques_enabled",
    "fleet_holder_first_incommuters_enabled",
    "fleet_car_matching_enabled",
    "fleet_district_parking_enabled",
    "fleet_socket_location_unknown_enabled",
    # Zone-based parking costs replace the legacy 8 km ring (ADR-0139, issue #436);
    # enable_urban_parking is pinned OFF below (test_legacy_parking_ring_off_everywhere).
    "cordon_enabled", "parking_zones_enabled", "remode_carless_car_legs",
    "braunschweig.home_density_weighting",
    "braunschweig.population.popsim.income_spatial_tilt",
    "braunschweig.population.popsim.income_kreis_control",
    # Code default False: ON only through base_bs.yml, and only for the census date (ADR-0312).
    "braunschweig.population.popsim.private_households_only",
    "escort_purpose", "escort_household_link", "escort_distance_by_type",
    "escort_passive_education",
    "secondary_srv_location_types",
    # MiD purpose correctness and the secondary leg universe (issues #373/#372/#242,
    # ADR-0111..ADR-0113, ADR-0115, ADR-0116). Guarded here for the same reason as the
    # fleet block above: each is production-enabled ONLY through its base_bs.yml line
    # (three of them have a code default of False or depend on a sibling flag), so a
    # dropped line would silently ship a different purpose taxonomy or a different
    # estimation universe while every test stayed green.
    "w_zweck_10_as_leisure", "escort_passive_from_adult",
    "escort_passive_joint_location", "escort_passive_joint_surrogate",
    "purpose_subtype_codeplan_sentinels", "leisure_unspecified_subtype",
    "secondary_mid_weekday_legs_only", "exclude_no_answer_purpose_legs",
    # Run resource recorder (issue #350). Guarded here because a run without its
    # resource series cannot answer afterwards what it peaked at -- the datum the
    # 2026-08-24 run lost with its processes.
    "monitoring_enabled",
]


def _cfg(overlay_name):
    return compose(str(BASE), str(OVERLAYS / overlay_name))


# Global ceiling that keeps the per-batch PopulationSim pipeline.h5 under HDF5's VLArray
# write limit. A single dense Kreis (03101) at 3000 cells/batch produced a ~23 GB h5 that
# raised "OverflowError: value too large to convert to int". 750 is the value the 100% run
# proved safe on every Kreis (~9 GB h5, smaller still under the int-seed regime). This guard
# fails CI if any overlay re-introduces a too-large max_cells, so the overflow cannot recur.
MAX_CELLS_H5_SAFE_CEILING = 750


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_max_cells_within_h5_overflow_ceiling(overlay):
    mc = _cfg(overlay)["config"].get("braunschweig.population.popsim.max_cells")
    assert mc is not None, f"{overlay} must set max_cells (per-scale key)"
    assert mc <= MAX_CELLS_H5_SAFE_CEILING, (
        f"{overlay} max_cells={mc} exceeds the {MAX_CELLS_H5_SAFE_CEILING} pipeline.h5 "
        f"VLArray-overflow ceiling (a dense Kreis at 3000 overflowed at ~23 GB). Lower it, "
        f"or re-validate the per-batch h5 size on the densest Kreis before raising this.")


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_settings_path_is_the_intseed_numba_regime(overlay):
    cfg = _cfg(overlay)["config"]
    assert cfg["braunschweig.population.popsim.settings_path"].endswith(
        "settings_tier3_mef100_intseed_numba.yaml"), (
        "ADR-0056 regime not wired -- the float-seed trap must never recur")


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_all_feature_flags_on_everywhere(overlay):
    cfg = _cfg(overlay)["config"]
    for flag in FEATURE_FLAGS_ON:
        assert cfg.get(flag) is True, f"{flag} not ON in composed {overlay}"
    assert cfg["braunschweig.population.method"] == "popsim_mid"
    assert cfg["braunschweig.population.popsim.control_tiers"] == "tier0,tier1,tier2,tier3"
    assert cfg["braunschweig.population.popsim.employment_grid"] == "on"
    # the control definitions of ADR-0309 (#927)
    assert cfg["braunschweig.population.popsim.building_type_control"] == "surroundings"
    assert cfg["braunschweig.population.popsim.seed_resolve_vocational_degree"] is True
    assert cfg["braunschweig.population.popsim.lone_parent_further_adult_share"] == 0.27
    assert cfg["vehicles_method"] == "household"
    # Grid mode since issue #277: the sub-communal 5 km EV tilt input
    # (kba_ev_grid.csv, 714 cells) is committed, so the Gemeinde-only legacy mode is
    # no longer the production choice. ADR-0081 declared the grid tilt default-ON
    # with a logged fallback to Gemeinde-only when the CSV or the home geometry is
    # missing, which is what makes arming it safe.
    assert cfg["fleet_electric_calibration"] == "kreis_mix_gemeinde_grid_bev_tilt"


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_legacy_parking_ring_off_everywhere(overlay):
    """The zone tariffs (parking_zones_enabled, pinned ON in FEATURE_FLAGS_ON) and the legacy
    ring fees price the same stays, so the plans writer rejects both flags on (ADR-0139).
    Pinned here so a scale can never re-enable the ring next to the zones: that would only
    fail at configure time of a run."""
    cfg = _cfg(overlay)["config"]
    assert cfg.get("enable_urban_parking") is False, (
        f"legacy 8 km parking ring not OFF in composed {overlay}; it is mutually exclusive "
        "with parking_zones_enabled")


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_every_overlay_has_distinct_working_and_output_dirs(overlay):
    doc = _cfg(overlay)
    assert doc["working_directory"]
    assert doc["config"]["output_path"]


def test_working_directories_are_pairwise_distinct():
    dirs = [_cfg(o)["working_directory"] for o in ALL_OVERLAYS]
    assert len(set(dirs)) == len(dirs)


@pytest.mark.parametrize("overlay", SCALE_OVERLAYS)
def test_scale_overlays_run_full_pipeline_with_zero_iterations(overlay):
    doc = _cfg(overlay)
    for stage in ["synthesis.output", "matsim.output",
                  "braunschweig.analysis.cordon_validation",
                  "braunschweig.analysis.simwrapper_export",
                  "braunschweig.analysis.analysis_suite",
                  "braunschweig.analysis.verbindungen_validation"]:
        assert stage in doc["run"], f"{stage} missing from {overlay}"
    assert doc["config"]["matsim_last_iteration"] == 0


def test_the_2025_overlay_differs_from_the_census_run_only_in_its_input():
    """ADR-0305: a comparison of the two full runs must not mix in another setting or stage."""
    census, annual = _cfg("test_100pct.yml"), _cfg("bs_2025.yml")
    assert {key for key in census.keys() | annual.keys() if census.get(key) != annual.get(key)} == {
        "config", "working_directory"}
    census, annual = census["config"], annual["config"]
    popsim = "braunschweig.population.popsim."
    assert {key for key in census.keys() | annual.keys() if census.get(key) != annual.get(key)} == {
        "analysis_working_directory", "output_path", "output_prefix", "cache_share_enabled", "cache_share_export",
        *(popsim + key for key in ("cells_100m_path", "cells_1km_path", "kreis_controls_dir", "regional_release",
                                   "work_dir", "private_households_only"))}


@pytest.mark.parametrize("path", sorted(OVERLAYS.glob("*.yml")), ids=lambda path: path.name)
def test_only_an_overlay_with_its_own_private_households_grid_switches_the_rule_off(path):
    """Every run counts residents of private households only (ADR-0312). The 2025 grid holds no others, so the
    rule must not act a second time there: its overlay says so itself and does not rely on the base."""
    import yaml
    key = "braunschweig.population.popsim.private_households_only"
    own = yaml.safe_load(path.read_text(encoding="utf-8"))["config"]
    if "braunschweig.population.popsim.regional_release" in own:
        assert own[key] is False
    else:
        assert key not in own
        assert _cfg(path.name)["config"][key] is True


def test_scale_knobs_per_overlay():
    c1 = _cfg("test_1pct.yml")["config"]
    c25 = _cfg("test_25pct.yml")["config"]
    c100 = _cfg("test_100pct.yml")["config"]
    assert (c1["sampling_rate"], c25["sampling_rate"], c100["sampling_rate"]) == (0.01, 0.25, 1.0)
    assert c100["braunschweig.population.popsim.max_cells"] == 750
    # Ceiling of the batch workers since issue #656 (reasoning: the overlay's header comment).
    assert c100["braunschweig.population.popsim.num_workers"] == "auto"
    for scale in (c1, c25, c100):
        assert "braunschweig.population.popsim.regional_release" not in scale
    assert c100["braunschweig.population.popsim.work_dir"] == "eqasim-data/popsim_work_allfeat_opt"


@pytest.mark.parametrize("overlay", ["test.yml", "test_matsim.yml"])
def test_test_overlays_are_isolated_and_never_seed_the_store(overlay):
    cfg = _cfg(overlay)["config"]
    assert cfg["cache_share_export"] is False
    assert cfg["braunschweig.population.popsim.work_dir"] == "eqasim-data/popsim_work_test"
    assert cfg["braunschweig.political_prefix"] == ["03101"]   # list REPLACED, not merged


def test_test_overlay_is_synthesis_only():
    assert _cfg("test.yml")["run"] == ["synthesis.output"]


def test_test_matsim_overlay_runs_matsim_with_zero_iterations():
    doc = _cfg("test_matsim.yml")
    assert doc["run"] == ["matsim.output"]
    assert doc["config"]["matsim_last_iteration"] == 0


def test_household_sharing_check_runs_the_one_percent_pipeline_in_isolation():
    standard = _cfg("test_1pct.yml")
    sharing = _cfg("test_household_sharing.yml")
    cfg = sharing["config"]
    assert sharing["run"] == standard["run"]
    assert cfg["sampling_rate"] == standard["config"]["sampling_rate"]
    assert cfg["matsim_last_iteration"] == 2
    assert cfg["output_path"] != standard["config"]["output_path"]
    assert cfg["analysis_working_directory"] == sharing["working_directory"]
    assert cfg["cache_share_export"] is False


@pytest.mark.parametrize("overlay", ALL_OVERLAYS)
def test_aliases_present_in_composed_config(overlay):
    doc = _cfg(overlay)
    assert doc["aliases"]["data.census.filtered"] == "braunschweig.popsim.stage"
    assert doc["aliases"]["matsim.simulation.prepare"] == "braunschweig.matsim.simulation.prepare"


def test_base_config_is_free_of_per_scale_keys():
    """The base MUST NOT carry any per-scale key -- those live only in overlays.
    A per-scale key re-introduced into the base would let a scale silently inherit
    it (drift) instead of the overlay owning it; this locks the feature's anti-drift
    guarantee at the source, not just at the resolved (base+overlay) config."""
    import yaml
    with open(BASE, encoding="utf-8") as f:
        base = yaml.safe_load(f)
    assert "working_directory" not in base, "base must not set working_directory (overlay-only)"
    assert "run" not in base, "base must not set run (overlay-only)"
    cfg = base.get("config", {})
    # One owner for the per-scale key list: the documentation gate's SCALE_ONLY_KEYS (check K5).
    # `processes` is the one exception: overlays may override it, but the base pins it on purpose
    # (reported-only, result-affecting; see its comment in configs/base_bs.yml).
    from braunschweig.documentation.checks import SCALE_ONLY_KEYS
    per_scale_keys = sorted(SCALE_ONLY_KEYS - {"processes"})
    leaked = [k for k in per_scale_keys if k in cfg]
    assert not leaked, f"per-scale keys leaked into base_bs.yml (belong in overlays): {leaked}"
