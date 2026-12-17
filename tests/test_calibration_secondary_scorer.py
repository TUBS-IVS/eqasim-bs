"""Calibration of the secondary-location scorer (issue #78, per activity group since #748).

The pure optimiser and selection rules live in ``braunschweig.calibration.secondary``; the
tool ``scripts/calibrate_secondary_scorer.py`` measures the stage's own plans and solver. The
smoke run at the end solves a tiny synthetic region with the real chainsolvers solver, so the
plumbing from the plans to the written YAML is exercised before a server run.
"""
import itertools
import pickle
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely.geometry as geo
import yaml

from braunschweig.calibration.secondary import (
    CALIBRATION_GROUPS,
    acceptance_verdict,
    build_secondary_loss,
    coordinate_descent,
    group_measures,
    leave_home_comparison,
    select_by_coordinate_descent,
    select_dist_dev_weight,
    size_induced_deviation,
)
from braunschweig.calibration.srv_secondary_destinations import DESTINATION_SHARE_COLUMNS, DESTINATION_CATEGORIES

REPO = Path(__file__).resolve().parents[1]


def test_descent_finds_min_of_toy_objective():
    # min at pot=2.0, dist_dev=1.0
    def obj(w):
        return (w["pot_weight"] - 2.0) ** 2 + (w["dist_dev_weight"] - 1.0) ** 2
    out = coordinate_descent(
        obj, init={"pot_weight": 0.0, "dist_dev_weight": 0.0},
        grid={"pot_weight": [0.0, 1.0, 2.0, 3.0], "dist_dev_weight": [0.0, 1.0, 2.0]})
    assert abs(out["weights"]["pot_weight"] - 2.0) < 1e-9
    assert abs(out["weights"]["dist_dev_weight"] - 1.0) < 1e-9
    assert out["loss"] < 1e-9


def test_loss_sums_per_purpose_emd_and_prefers_lower():
    targets = {"shop": [0.5, 0.5], "leisure": [0.5, 0.5], "other": [0.5, 0.5]}
    # realised fn: a perfect match for weights A, a skewed one for weights B
    def realised(weights):
        if weights["pot_weight"] == 1.0:
            return {"shop": [0.5, 0.5], "leisure": [0.5, 0.5], "other": [0.5, 0.5]}
        return {"shop": [0.9, 0.1], "leisure": [0.9, 0.1], "other": [0.9, 0.1]}
    loss = build_secondary_loss(realised, targets)
    assert loss({"pot_weight": 1.0, "dist_dev_weight": 1.0, "attr_transform": "log1p"}) == 0.0
    assert loss({"pot_weight": 5.0, "dist_dev_weight": 1.0, "attr_transform": "log1p"}) > 0.0


def test_loss_includes_concentration_penalty():
    targets = {"shop": [0.5, 0.5], "leisure": [0.5, 0.5], "other": [0.5, 0.5]}

    def realised(weights):
        return {"shop": [0.5, 0.5], "leisure": [0.5, 0.5], "other": [0.5, 0.5]}

    def concentration(weights):
        return weights.get("pot_weight", 1.0)

    loss_no_conc = build_secondary_loss(realised, targets)
    loss_with_conc = build_secondary_loss(realised, targets,
                                          concentration_fn=concentration, conc_weight=1.0)
    # EMD is 0 for perfect match; concentration penalty = pot_weight
    w = {"pot_weight": 2.0, "dist_dev_weight": 1.0, "attr_transform": "linear"}
    assert loss_no_conc(w) == 0.0
    assert abs(loss_with_conc(w) - 2.0) < 1e-9


def test_loss_ignores_missing_purpose():
    """If realised omits a purpose, that purpose contributes 0 to the total."""
    targets = {"shop": [0.5, 0.5], "leisure": [0.5, 0.5]}

    def realised(weights):
        return {"shop": [0.9, 0.1]}  # no leisure key

    loss = build_secondary_loss(realised, targets)
    w = {"pot_weight": 1.0, "dist_dev_weight": 1.0, "attr_transform": "linear"}
    # only shop EMD counts; leisure missing -> 0
    result = loss(w)
    assert result > 0.0   # shop EMD > 0
    # if leisure had been included, loss would be higher
    def realised_full(weights):
        return {"shop": [0.9, 0.1], "leisure": [0.9, 0.1]}
    loss_full = build_secondary_loss(realised_full, targets)
    assert loss_full(w) > result


def test_descent_records_history():
    def obj(w):
        return w["pot_weight"] ** 2 + w["dist_dev_weight"] ** 2
    out = coordinate_descent(
        obj, init={"pot_weight": 3.0, "dist_dev_weight": 3.0},
        grid={"pot_weight": [0.0, 1.0, 3.0], "dist_dev_weight": [0.0, 1.0, 3.0]})
    assert out["weights"]["pot_weight"] == 0.0
    assert out["weights"]["dist_dev_weight"] == 0.0
    assert out["loss"] < 1e-9
    assert len(out["history"]) >= 2                       # init + >=1 improvement
    assert out["history"][-1]["loss"] == out["loss"]      # history tail consistent with return


# ---------------------------------------------------------------------------------------------
# Per-group calibration (issue #748, Task 9)
# ---------------------------------------------------------------------------------------------

def _tool():
    from scripts import calibrate_secondary_scorer
    return calibrate_secondary_scorer


def _legs(groups):
    return pd.DataFrame([
        {"calibration_group": group, "desired_km": 2.0, "realised_km": 2.5,
         "location_id": "b%d" % i, "x_m": 100.0 * i, "y_m": 0.0}
        for i, group in enumerate(groups)])


def test_a_group_without_legs_raises():
    legs = _legs([g for g in CALIBRATION_GROUPS if g != "pot_visit"] * 3)
    with pytest.raises(ValueError, match="pot_visit"):
        group_measures(legs, concentration_cell_m=1000.0)


def test_subtype_legs_are_counted_in_their_group():
    tool = _tool()
    expected = {  # activity type -> (calibration group, SrV activity group, potential column)
        "shop_daily": ("pot_shop_daily", "shop_daily", "pot_shop_daily"),
        "shop_non_daily": ("pot_shop_non_daily", "shop_non_daily", "pot_shop_non_daily"),
        "leisure": ("pot_leisure", "leisure", "pot_leisure"),
        "leisure_culture": ("pot_leisure", "leisure", "pot_leisure_culture"),
        "leisure_sports": ("pot_leisure", "leisure", "pot_leisure_sports"),
        "leisure_visit": ("pot_visit", "visit", "pot_visit"),
        "other": ("pot_other", "errand", "pot_other"),
        "errand_service": ("pot_other", "errand", "pot_errand_service"),
        "errand_authority_medical": ("pot_other", "errand", "pot_errand_authority_medical"),
        "escort_edu_kindergarten": ("pot_escort_edu", "escort", "pot_escort_edu"),
        "escort_edu_school": ("pot_escort_edu", "escort", "pot_escort_edu"),
        "escort_residential": ("pot_visit", "escort", "pot_visit"),
        "escort_leisure": ("pot_leisure", "escort", "pot_leisure"),
        "escort_other": ("pot_other", "escort", "pot_other"),
        # escort to a shop is scored on the summed retail potential, which no group calibrates:
        # it keeps the global pair and is counted as such, never merged into a shop group
        "escort_shop": (None, "escort", "pot_shop"),
    }
    out = tool.classify_activity_types(pd.Series(list(expected)), leisure_visit_building_potential=True,
                                       srv_location_types=True)
    for (activity, (group, srv_group, column)), (_, row) in zip(expected.items(), out.iterrows()):
        assert (row["calibration_group"] if pd.notna(row["calibration_group"]) else None) == group, activity
        assert row["srv_activity_group"] == srv_group, activity
        assert row["potential_column"] == column, activity
    with pytest.raises(ValueError, match="secondary_shop_daily_split"):
        tool.classify_activity_types(pd.Series(["shop"]), leisure_visit_building_potential=True,
                                     srv_location_types=True)
    with pytest.raises(ValueError, match="leisure_typo"):
        tool.classify_activity_types(pd.Series(["leisure_typo"]), leisure_visit_building_potential=True,
                                     srv_location_types=True)


def test_descent_changes_one_group_at_a_time():
    grid = (1.0, 0.1, 0.01)
    target = {"a": 0.01, "b": 0.1, "c": 1.0}
    evaluated = []

    def evaluate(state):
        evaluated.append(dict(state))
        return dict(state)

    def select(group, measured):
        assert set(measured) == set(grid)
        assert all(state[group] == weight for weight, state in measured.items())
        return {"dist_dev_weight": target[group]}

    out = select_by_coordinate_descent(evaluate, init={g: 1.0 for g in target}, grid=grid, select=select,
                                       max_rounds=5)
    assert out["weights"] == target
    assert out["converged"]
    for sweep in out["sweeps"]:
        for state in sweep["evaluated_states"]:
            assert {g for g in state if state[g] != sweep["start_state"][g]} <= {sweep["group"]}
    # a state is solved once; later sweeps reuse it
    assert len(evaluated) == len({tuple(sorted(s.items())) for s in evaluated})


def _points(rows, model_n_trips=10_000):
    return pd.DataFrame([{"dist_dev_weight": w, "size_induced_deviation_km": s, "model_leave_share": m,
                          "model_leave_se": 0.0, "model_n_trips": model_n_trips} for w, s, m in rows])


def test_selection_takes_the_grid_point_closest_to_srv_inside_the_bound():
    # 1/300 is closest to the SrV share but moves legs 0.15 km, beyond the bound of 0.1 x 1 km
    points = _points([(1.0, 0.0, 0.10), (0.01, 0.05, 0.15), (1 / 300, 0.15, 0.19), (0.001, 0.40, 0.30)])
    out = select_dist_dev_weight(points, srv={"leave_share": 0.20, "se": 0.001, "n_trips": 10_000},
                                 size_deviation_share=0.10, mean_desired_km=1.0)
    assert out["dist_dev_weight"] == 0.01
    assert not out["assumption"]


def test_grid_points_within_two_standard_errors_count_as_equal():
    # 0.19 and 0.20 lie within two standard errors (2 x 0.02) of the SrV share 0.20, 0.14 does
    # not; of the two equal ones the one with the smaller size-induced deviation wins
    points = _points([(1.0, 0.0, 0.14), (0.01, 0.03, 0.19), (0.001, 0.08, 0.20)])
    out = select_dist_dev_weight(points, srv={"leave_share": 0.20, "se": 0.02, "n_trips": 500},
                                 size_deviation_share=0.10, mean_desired_km=1.0)
    assert out["dist_dev_weight"] == 0.01
    # a sampling zero has a bootstrap error of 0; the default floor (one trip of the cell,
    # 1/20 = 0.05) makes both points equal, so the smaller size-induced deviation wins
    points = _points([(1.0, 0.0, 0.08), (0.01, 0.02, 0.01)])
    zero = {"leave_share": 0.0, "se": 0.0, "n_trips": 20}
    assert select_dist_dev_weight(points, srv=zero, size_deviation_share=0.10,
                                  mean_desired_km=1.0)["dist_dev_weight"] == 1.0
    # with a tiny explicit floor only the closer point is equal to the SrV share
    assert select_dist_dev_weight(points, srv=zero, size_deviation_share=0.10, mean_desired_km=1.0,
                                  se_floor=1e-6)["dist_dev_weight"] == 0.01


def _share_table(groups, pooled=()):
    rows = []
    for group in groups:
        for area in ("all", "03101"):
            row = {"activity_group": group, "home_area": area, "n_trips": 400, "n_households": 300,
                   "pooled": group in pooled and area == "all", "structural_zero": "none"}
            own = 0.8 if area == "all" else 0.9
            shares = dict(zip(DESTINATION_CATEGORIES, (own, 1 - own, 0.0, 0.0, 0.0, 0.0)))
            row.update({"share_%s" % c: v for c, v in shares.items()})
            row.update({"share_%s_se" % c: 0.01 for c in DESTINATION_CATEGORIES})
            rows.append(row)
    return pd.DataFrame(rows)[DESTINATION_SHARE_COLUMNS]


def test_group_without_srv_row_is_marked_assumption():
    points = _points([(1.0, 0.0, 0.1), (0.01, 0.05, 0.2), (0.001, 0.5, 0.3)])
    out = select_dist_dev_weight(points, srv=None, size_deviation_share=0.10, mean_desired_km=1.0)
    assert out["dist_dev_weight"] == 0.01   # the smallest weight whose size effect stays inside the bound
    assert out["assumption"] and "ASSUMPTION" in out["reason"]
    # an SrV row that is pooled or missing gives no reference; a comparable one gives 1 - own share
    srv = _share_table(["leisure", "escort"], pooled=("escort",))
    model = _share_table(["leisure", "escort", "visit"])
    comparison = leave_home_comparison(srv, model).set_index(["activity_group", "home_area"])
    assert not comparison.loc[("escort", "all"), "comparable"]
    assert not comparison.loc[("visit", "all"), "comparable"]
    assert comparison.loc[("leisure", "all"), "comparable"]
    assert comparison.loc[("leisure", "all"), "srv_leave_share"] == pytest.approx(0.2)
    assert comparison.loc[("visit", "all"), "model_leave_share"] == pytest.approx(0.2)


def test_size_induced_deviation_subtracts_the_strictest_grid_point():
    out = size_induced_deviation({1.0: 0.5, 0.01: 0.7, 0.001: 1.2}, strictest_weight=1.0)
    assert out == pytest.approx({1.0: 0.0, 0.01: 0.2, 0.001: 0.7})
    with pytest.raises(ValueError, match="strictest"):
        size_induced_deviation({0.01: 0.7, 0.001: 1.2}, strictest_weight=1.0)


# ---------------------------------------------------------------------------------------------
# Smoke run on a tiny synthetic region: the stage's plans builder and the real solver
# ---------------------------------------------------------------------------------------------

#: Homes and destinations in two SrV sample municipalities 10 km apart (ARS -> AGS 03101000, 03151009).
_MUNICIPALITIES = {"031010000000": 0.0, "031515401009": 10_000.0}
#: An external candidate outside the region (Hannover, AGS 03241001).
_EXTERNAL_ID = "EXT03241001"
#: Problems the fixture shapes: person 0's problem fails in every solve, person 3's single
#: escort leg desires 60 km (only the external candidate is that far), person 84 is unbounded.
_FAILED_PROBLEM, _LONG_LEG_PROBLEM, _UNBOUNDED_PERSON = 0, 3, 84

#: Config values the stage's scorer spec reads, as in the production configuration.
_SCORER_CONFIG = {
    "secondary_scorer_selection": "top_n",
    "secondary_scorer_mode": "combined",
    "secondary_scorer_pot_weight": 1.0,
    "secondary_scorer_dist_dev_weight": 1.0,
    "secondary_scorer_attr_transform": "linear",
    "secondary_scorer_weights_by_potential": None,  # no map, as configs/base_bs.yml
    "secondary_shop_daily_split": True,
    "secondary_leisure_subtype_split": True,
    "secondary_other_subtype_split": True,
    "escort_purpose": True,
    "leisure_visit_building_potential": True,
    "secondary_srv_location_types": True,
}


def _distribution(values):
    values = np.asarray(values, dtype=float)
    return {mode: {"bounds": np.array([], dtype=float),
                   "distributions": [{"values": values.copy(),
                                      "cdf": np.arange(1, len(values) + 1) / len(values)}]}
            for mode in ("car", "car_passenger", "pt", "bicycle", "walk")}


def _candidates(sc):
    rng = np.random.default_rng(5)
    offers = ["offers_shop", "offers_leisure", "offers_other", "offers_visit", "offers_escort_residential",
              *sc.ESCORT_EDU_OFFER_BY_TYPE.values(),
              *(sc.srv_category_offer_column(c) for c in sc.SRV_PLACEMENT_CATEGORIES)]
    potentials = ["pot_shop_daily", "pot_shop_non_daily", "pot_leisure", "pot_other", "pot_visit",
                  "pot_escort_edu", *(sc.srv_category_potential_column(c) for c in sc.SRV_PLACEMENT_CATEGORIES)]
    rows = []
    for ars, x0 in _MUNICIPALITIES.items():
        for i in range(12):
            row = {"location_id": "sec_b_%s_%d" % (ars[-3:], i), "commune_id": ars}
            row.update({column: True for column in offers})
            row.update({column: float(rng.uniform(1.0, 500.0)) for column in potentials})
            row["geometry"] = geo.Point(x0 + rng.uniform(0, 3000), rng.uniform(0, 3000))
            rows.append(row)
    # an external Gemeinde centroid (braunschweig.data.external_secondary_points: commune_id and
    # location_id "EXT" + AGS), 60 km east of the region, where the forced long leg must end
    external = {"location_id": _EXTERNAL_ID, "commune_id": _EXTERNAL_ID, "geometry": geo.Point(72_000.0, 1500.0)}
    external.update({column: True for column in offers})
    external.update({column: 250.0 for column in potentials})
    frame = pd.DataFrame(rows + [external])
    frame["pot_shop"] = frame["pot_shop_daily"] + frame["pot_shop_non_daily"]
    return gpd.GeoDataFrame(frame, geometry="geometry", crs="EPSG:25832")


def _problems():
    rng = np.random.default_rng(9)
    chains = itertools.cycle([["shop", "leisure"], ["shop"], ["leisure", "other"], ["escort"],
                              ["leisure"], ["other", "shop"], ["escort", "leisure"]])
    problems, households, homes = [], {}, {}
    for person_id in range(84):
        household_id = person_id // 2
        ars = list(_MUNICIPALITIES)[household_id % 2]
        if household_id not in homes:
            homes[household_id] = (ars, np.array([[_MUNICIPALITIES[ars] + rng.uniform(0, 3000),
                                                   rng.uniform(0, 3000)]]))
        households[person_id] = household_id
        purposes = next(chains)
        n_legs = len(purposes) + 1
        problems.append({"person_id": person_id, "activity_index": 1, "size": len(purposes), "purposes": purposes,
                         "modes": ["car"] * n_legs, "travel_times": np.full(n_legs, 900.0),
                         "origin": homes[household_id][1], "destination": homes[household_id][1]})
    # a chain without a fixed origin: the stage's fallback places it, the scorer never does
    households[_UNBOUNDED_PERSON] = 0
    problems.append({"person_id": _UNBOUNDED_PERSON, "activity_index": 0, "size": 2, "purposes": ["shop", "leisure"],
                     "modes": ["car"] * 2, "travel_times": np.full(2, 900.0), "origin": None,
                     "destination": homes[0][1]})
    return problems, pd.Series(households), pd.Series({h: ars for h, (ars, _) in homes.items()})


def _fixed_legs(plans_df, person_households):
    """Legs the solver never places: two collapsed strolls (one from home, one copying a solved
    leg's place) and one household-linked escort at a school in Gifhorn."""
    copied_leg = plans_df.loc[plans_df["_problem_idx"] == 1, "unique_leg_id"].iloc[0]
    return pd.DataFrame({
        "person_id": [1, 2, 5],
        "household_id": [person_households[p] for p in (1, 2, 5)],
        "kind": ["loop", "loop", "linked_escort"],
        "srv_activity_group": ["leisure", "leisure", "escort"],
        "reported_group": ["pot_leisure", "pot_leisure", "pot_escort_edu"],
        "destination_municipality": [np.nan, np.nan, "03151009"],
        "origin_leg_id": [None, copied_leg, None],
    }).assign(destination_municipality=lambda f: f["destination_municipality"].where(
        f.index != 0, "03101000"))


@pytest.fixture(scope="module")
def smoke_run(tmp_path_factory):
    """One calibration over the synthetic region with the real solver; shared by the tests below.

    About 30 tiny solves (three grid values, six groups, up to three rounds): a few seconds, the
    price of running the real chainsolvers path once instead of a stub.
    """
    pytest.importorskip("chainsolvers")
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    from braunschweig.calibration.targets import load_w12_band_shares
    tool = _tool()

    candidates = _candidates(sc)
    locations_df = sc._build_locations_df(
        candidates, with_potentials=True, shop_daily_split=True, leisure_subtype_split=True,
        other_subtype_split=True, leisure_visit_building_potential=True, escort_purpose=True,
        srv_location_types=True)
    problems, person_households, household_homes = _problems()
    cycles = {"shop": itertools.cycle(["shop_daily", "shop_non_daily"]),
              "leisure": itertools.cycle(["leisure_culture", "leisure_visit", "leisure_misc", "leisure_sports"]),
              "other": itertools.cycle(["errand_service", "other_misc", "errand_authority_medical"]),
              "escort": itertools.cycle(["escort_edu_school", "escort_residential", "escort_edu_kindergarten",
                                         "escort_shop", "escort_leisure"])}
    distribution = _distribution([400.0, 1500.0, 4000.0, 11_000.0])
    plans_df, _meta, unbounded, _stats, _desired = sc._build_plans_df(
        problems, {p: distribution for p in ("shop", "shop_daily", "shop_non_daily", "leisure", "other", "escort")},
        2.0, np.random.RandomState(11),
        shop_subtype_decider=lambda mode, travel_time: next(cycles["shop"]),
        escort_location_decider=lambda: next(cycles["escort"]),
        srv_location_decider=lambda purpose, mode, distance: (next(cycles[purpose]), False))
    assert unbounded == [_UNBOUNDED_PERSON]
    plans_df.loc[plans_df["_problem_idx"] == _LONG_LEG_PROBLEM, "distance_meters"] = 60_000.0
    inputs = tool.assemble_inputs(
        problems, plans_df, locations_df=locations_df, candidates=candidates,
        person_households=person_households, household_homes=household_homes,
        scorer_config=dict(_SCORER_CONFIG),
        solver_settings=tool.SolverSettings(solver_name="carla_sample", parallel=False, n_shards=1,
                                            configured_procs=1, worker_memory_gb=1.0, shard_attempts=1),
        base_seed=12345, fixed_legs=_fixed_legs(plans_df, person_households))
    options = tool.CalibrationOptions(grid=(1.0, 0.01, 0.001), max_rounds=3, min_cell_trips=2,
                                      model_bootstrap_replicates=20)
    calls = []

    def recording_solve(solve_inputs, scorer_spec):
        calls.append(SimpleNamespace(plans_df=solve_inputs.plans_df, base_seed=solve_inputs.base_seed,
                                     scorer_spec=dict(scorer_spec)))
        result_df, failed = tool.solve_plans(solve_inputs, scorer_spec)
        # one problem fails in every solve, as a problem carla raises on goes to the fallback
        in_failed = result_df["unique_person_id"].str.endswith("#%d" % _FAILED_PROBLEM)
        return result_df.loc[~in_failed], failed + [_FAILED_PROBLEM]

    report = tool.run_calibration(
        inputs,
        srv_shares=tool.load_srv_destination_shares(REPO / tool.DEFAULT_SRV_DESTINATION_SHARES),
        covered_municipalities=tool.load_covered_municipalities(REPO / tool.DEFAULT_SRV_COVERED_MUNICIPALITIES),
        w12_targets=load_w12_band_shares(str(REPO / "eqasim-data" / "data" / "braunschweig" / "mid")),
        options=options, solve=recording_solve)
    output_dir = tmp_path_factory.mktemp("calibration")
    paths = tool.write_outputs(report, output_dir)
    return SimpleNamespace(inputs=inputs, report=report, calls=calls, paths=paths, options=options)


def test_baseline_is_remeasured_on_the_same_inputs(smoke_run):
    baseline = [c for c in smoke_run.calls if c.scorer_spec["attr_transform"] == "linear"]
    assert len(baseline) == 1
    assert baseline[0].scorer_spec["pot_weight"] == 1.0 and baseline[0].scorer_spec["dist_dev_weight"] == 1.0
    assert not baseline[0].scorer_spec["activity_weights"]
    # every solve, the baseline included, runs on the one plans frame and the one solver seed
    assert all(c.plans_df is smoke_run.inputs.plans_df for c in smoke_run.calls)
    assert {c.base_seed for c in smoke_run.calls} == {smoke_run.inputs.base_seed}
    # the verdict compares the selection with that re-measured baseline
    acceptance = smoke_run.report["acceptance"]
    assert acceptance["baseline_emd"] == smoke_run.report["baseline"]["emd_by_purpose"]
    assert acceptance["baseline_concentration"] == smoke_run.report["baseline"]["concentration_by_group"]
    # the #78 tolerance on the W12 distance fit, and no group more concentrated than today
    base = {"emd_by_purpose": {"shop": 0.05, "leisure": 0.06, "other": 0.02},
            "concentration_by_group": {g: 0.3 for g in CALIBRATION_GROUPS}}
    within = {"emd_by_purpose": {"shop": 0.05 + 0.5e-4, "leisure": 0.03, "other": 0.02},
              "concentration_by_group": {g: 0.2 for g in CALIBRATION_GROUPS}}
    assert acceptance_verdict(base, within)["verdict"] == "ACCEPT"
    worse_fit = {**within, "emd_by_purpose": {**within["emd_by_purpose"], "shop": 0.0502}}
    assert acceptance_verdict(base, worse_fit)["verdict"] == "REJECT"
    more_concentrated = {**within, "concentration_by_group": {**within["concentration_by_group"], "pot_visit": 0.31}}
    assert acceptance_verdict(base, more_concentrated)["verdict"] == "REJECT"


class _ConfigView:
    """A synpp execute context as the stage's scorer spec sees it: ``config(name)`` only."""

    def __init__(self, values):
        self.values = values

    def config(self, name):
        return self.values[name]


def test_output_yaml_round_trips_into_the_stage_config(smoke_run):
    from braunschweig.synthesis.locations.secondary_chainsolvers import _build_scorer_spec
    tool = _tool()
    with open(smoke_run.paths["selected_yaml"], encoding="utf-8") as fh:
        selected = yaml.safe_load(fh)
    assert set(selected) == {"secondary_scorer_attr_transform", "secondary_scorer_pot_weight",
                             "secondary_scorer_weights_by_potential"}
    spec = _build_scorer_spec(_ConfigView({**_SCORER_CONFIG, **selected}), True)
    assert spec["attr_transform"] == "log" and spec["pot_weight"] == 1.0
    # the stage builds exactly the scorer the calibration measured for its selection
    assert spec["activity_weights"] == smoke_run.report["selected"]["scorer_spec"]["activity_weights"]
    # every activity type of a calibrated group carries its group's weights, SrV categories included
    chosen = smoke_run.report["selected_group_weights"]
    activities = pd.Series(sorted(tool.placement_activity_types(_SCORER_CONFIG)))
    classes = tool.classify_activity_types(activities, leisure_visit_building_potential=True,
                                           srv_location_types=True)
    for activity, group in zip(activities, classes["calibration_group"]):
        if pd.notna(group):
            assert spec["activity_weights"][activity] == {"pot_weight": 1.0, "dist_dev_weight": chosen[group]}
        else:
            # escort to a shop (pot_shop, no group of its own) takes the non-daily shop group's pair,
            # an ASSUMPTION named in the report, instead of the distance-only global pair
            assert activity == "escort_shop"
            assert spec["activity_weights"][activity] == {"pot_weight": 1.0,
                                                          "dist_dev_weight": chosen["pot_shop_non_daily"]}
    assert any("pot_shop" in line and "ASSUMPTION" in line for line in smoke_run.report["assumptions"])


def test_smoke_run_writes_the_report_per_group_and_grid_point(smoke_run):
    report = smoke_run.report
    assert set(report["selected_group_weights"]) == set(CALIBRATION_GROUPS)
    grid_points = pd.read_csv(smoke_run.paths["grid_points_csv"])
    assert set(grid_points["calibration_group"]) == set(CALIBRATION_GROUPS)
    assert set(grid_points["dist_dev_weight"]) == set(smoke_run.options.grid)
    assert (grid_points["solve_seconds"] >= 0).all()
    assert grid_points.groupby(["round", "calibration_group"])["selected"].sum().eq(1).all()
    by_kreis = pd.read_csv(smoke_run.paths["leave_home_by_kreis_csv"], dtype={"home_area": str})
    assert {"all", "03101", "03151"} <= set(by_kreis["home_area"])
    with open(smoke_run.paths["report_json"], encoding="utf-8") as fh:
        text = fh.read()
    assert "ASSUMPTION" in text and "district" in text


def test_fixed_loops_and_linked_escorts_join_the_model_trips():
    """Collapsed strolls and household-linked escorts are fixed legs: the solver never places them,
    but SrV leisure (V_ZWECK 16) and escort (12) include them, so the model trips must too. A loop
    is where its origin activity is: home, the workplace, a solved leg's place or a linked escort's
    place; an origin without a known place stays unresolved (NaN, dropped and counted later)."""
    tool = _tool()
    loop_table = pd.DataFrame({"person_id": [1, 1, 2, 3, 4], "activity_index": [2, 5, 1, 3, 2],
                               "origin_purpose": ["home", "secondary", "work", "secondary", "secondary"],
                               "origin_activity_index": [1, 4, 0, 2, 1]})
    index_map = pd.DataFrame({"person_id": [1, 1, 3, 4], "local_activity_index": [3, 2, 1, 1],
                              "activity_index": [4, 3, 2, 1]})
    linked = pd.DataFrame({"person_id": [3], "activity_index": [1], "destination_municipality": ["03151009"]})
    fixed = tool.build_fixed_legs(
        loop_table, index_map, linked, person_households=pd.Series({1: 10, 2: 20, 3: 30, 4: 40}),
        home_ags_by_household=pd.Series({10: "03101000", 20: "03101000", 30: "03151009", 40: "03158037"}),
        primary_ags_by_person={"work": pd.Series({2: "03103000"}), "education": pd.Series(dtype=object)},
        leg_id_by_activity={(1, 3): "1#0#2"})
    rows = {(r.kind, r.person_id, r.destination_municipality if isinstance(r.destination_municipality, str) else None,
             r.origin_leg_id) for r in fixed.itertuples()}
    assert rows == {("loop", 1, "03101000", None), ("loop", 1, None, "1#0#2"), ("loop", 2, "03103000", None),
                    ("loop", 3, "03151009", None), ("loop", 4, None, None), ("linked_escort", 3, "03151009", None)}
    assert set(fixed.loc[fixed["kind"] == "loop", "reported_group"]) == {"pot_leisure"}
    assert fixed.loc[fixed["kind"] == "linked_escort", "srv_activity_group"].tolist() == ["escort"]

    legs = pd.DataFrame({"unique_leg_id": ["1#0#2"], "household_id": [10], "srv_activity_group": ["shop_daily"],
                         "home_municipality": ["03101000"], "destination_municipality": ["03241001"]})
    trips = tool.model_trips(legs, frozenset({"03101000", "03151009", "03103000"}), fixed,
                             home_ags_by_household=pd.Series({10: "03101000", 20: "03101000", 30: "03151009",
                                                              40: "03158037"}))
    loops = trips.loc[trips["activity_group"] == "leisure"]
    # the loop copying the solved leg goes where that leg went; household 40 lives outside the sample area
    assert sorted(loops["destination_municipality"]) == sorted(["03101000", "03241001", "03103000", "03151009"])
    assert trips.loc[trips["activity_group"] == "escort", "destination_municipality"].tolist() == ["03151009"]
    assert len(trips) == 6


def test_model_municipality_ids_are_cut_from_ars_to_ags():
    tool = _tool()
    out = tool.ags_from_ars(pd.Series(["031010000000", "031535401009", "EXT03241001", None]))
    assert out.iloc[:3].tolist() == ["03101000", "03153009", "03241001"]
    assert pd.isna(out.iloc[3])
    for malformed in ("03101000", "EXT3241001", "EXT"):
        with pytest.raises(ValueError, match="12-digit"):
            tool.ags_from_ars(pd.Series([malformed]))


def test_a_leg_to_an_external_candidate_leaves_for_its_municipality(smoke_run):
    tool = _tool()
    spec = tool.scorer_spec_for(smoke_run.inputs, tool.selected_scorer_config(smoke_run.report["selected_group_weights"]))
    legs = tool.measure_legs(smoke_run.inputs, *tool.solve_plans(smoke_run.inputs, spec))
    external = legs.loc[legs["location_id"] == _EXTERNAL_ID]
    assert len(external) and (external["problem_idx"] == _LONG_LEG_PROBLEM).all()
    assert (external["destination_municipality"] == "03241001").all()


def test_fallback_legs_are_counted_by_purpose_and_reported_per_group(smoke_run, caplog):
    import logging
    tool = _tool()
    secondary = smoke_run.inputs.legs.loc[smoke_run.inputs.legs["is_secondary"]]
    failed = secondary.loc[secondary["problem_idx"] == _FAILED_PROBLEM]
    for summary in (smoke_run.report["baseline"], smoke_run.report["selected"]):
        by_purpose = summary["fallback_by_purpose"]
        # the unbounded chain's shop and leisure legs and the failed problem's legs are counted
        assert by_purpose["shop"]["n_unbounded"] == 1 and by_purpose["leisure"]["n_unbounded"] == 1
        assert by_purpose["all"]["n_in_failed_problems"] == len(failed)
        assert by_purpose["all"]["n_secondary_legs"] == len(secondary) + 2
        assert by_purpose["all"]["fallback_share"] == pytest.approx((len(failed) + 2) / (len(secondary) + 2))
        by_group = summary["fallback_by_group"]
        for group, row in failed.groupby("calibration_group").size().items():
            assert by_group[group]["n_in_failed_problems"] == row
        assert by_group["pot_shop_daily"]["purpose_fallback_share"] == by_purpose["shop"]["fallback_share"]
        # the fixed legs enter the comparison every time, and none is unresolved here
        assert summary["fixed_legs"] == {"n_fixed_legs": 3, "n_unresolved": 0}
    assert smoke_run.report["inputs"]["fixed_legs_by_group"] == {"pot_leisure": {"loop": 2},
                                                                 "pot_escort_edu": {"linked_escort": 1}}
    with caplog.at_level(logging.WARNING):
        table = tool.fallback_accounting({"shop": 7, "leisure": 50}, {"shop": 3}, {}, {"shop": 1})
    assert table.loc["shop", "fallback_share"] == pytest.approx(4 / 11)
    assert "WARNING" in caplog.text and "shop" in caplog.text and "leisure" not in caplog.text


def test_bound_uses_the_desired_distance_of_the_measured_legs(smoke_run):
    legs = smoke_run.inputs.legs
    secondary = legs.loc[legs["is_secondary"]]
    measured = secondary.loc[secondary["problem_idx"] != _FAILED_PROBLEM]
    expected = measured.groupby("calibration_group")["desired_km"].mean()
    grid_points = pd.read_csv(smoke_run.paths["grid_points_csv"])
    for _, row in grid_points.iterrows():
        assert row["mean_desired_km"] == pytest.approx(expected[row["calibration_group"]])
        assert row["bound_km"] == pytest.approx(smoke_run.options.size_deviation_share * row["mean_desired_km"])
    # the failed problem's leg would have changed the denominator
    group = secondary.loc[secondary["problem_idx"] == _FAILED_PROBLEM, "calibration_group"].iloc[0]
    assert expected[group] != pytest.approx(secondary.groupby("calibration_group")["desired_km"].mean()[group])


def test_cached_stage_context_reads_aliases_and_configure_defaults(tmp_path):
    tool = _tool()
    frame = pd.DataFrame({"a": [1, 2]})
    with open(tmp_path / "real.stage__0123.p", "wb") as fh:
        pickle.dump(frame, fh)

    def configure(context):
        context.config("random_seed")
        context.config("leisure_correction_factor", 2.0)
        context.config("secondary_scorer_weights_by_potential", None, volatile=False)
        context.stage("alias.stage")

    context = tool.CachedStageContext(
        str(tmp_path), {"config": {"random_seed": 7}, "aliases": {"alias.stage": "real.stage"}}, configure)
    assert context.config("random_seed") == 7
    assert context.config("leisure_correction_factor") == 2.0
    assert context.config("secondary_scorer_weights_by_potential") is None
    assert context.stage("alias.stage").equals(frame)
    with pytest.raises(KeyError, match="undeclared"):
        context.config("undeclared")
    # the stage's own configure answers every key the tool reads, from the production config
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    with open(REPO / "configs" / "base_bs.yml", encoding="utf-8") as fh:
        production = tool.CachedStageContext(str(tmp_path), yaml.safe_load(fh), sc.configure)
    scorer_config = {key: production.config(key) for key in tool.SCORER_CONFIG_KEYS}
    assert tool.placement_activity_types(scorer_config)
    for key in ("secondary_building_potentials", sc.loops.KEY_ENABLED, "escort_passive_joint_location", "random_seed"):
        production.config(key)


def test_cached_stage_context_keeps_a_default_when_configure_reads_the_key_again(tmp_path):
    """synpp keeps a declared default on a bare re-read; the stage reads ``escort_purpose`` twice that way."""
    tool = _tool()
    reads = []

    def configure(context):
        context.config("escort_purpose", False)
        reads.append(context.config("escort_purpose"))

    context = tool.CachedStageContext(str(tmp_path), {"config": {}}, configure)
    assert reads == [False]
    assert context.config("escort_purpose") is False

    def conflicting(context):
        context.config("escort_purpose", False)
        context.config("escort_purpose", True)

    with pytest.raises(ValueError, match="multiple default values"):
        tool.CachedStageContext(str(tmp_path), {"config": {}}, conflicting)


def _fake_cache(directory):
    """Pickles of every stage ``prepare_inputs`` reads, with all subtype splits off (no MiD table)."""
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    diaries = {0: ("home", "leisure", "home"), 1: ("home", "leisure", "other", "home"),
               2: ("home", "leisure", "work", "other", "leisure", "home"), 3: ("home", "leisure")}
    trips = pd.DataFrame([(person, index, *legs) for person, purposes in diaries.items()
                          for index, legs in enumerate(zip(purposes[:-1], purposes[1:]))],
                         columns=["person_id", "trip_index", "preceding_purpose", "following_purpose"])
    trips = trips.assign(mode="car", departure_time=3600.0 * trips["trip_index"],
                         arrival_time=3600.0 * trips["trip_index"] + 900.0)
    persons = pd.DataFrame({"person_id": list(diaries), "household_id": list(diaries)})

    def places(key, x_m, **columns):
        return gpd.GeoDataFrame({key: list(diaries), **columns}, geometry=[geo.Point(x_m, 1500.0)] * len(diaries),
                                crs="EPSG:25832")

    candidates = _candidates(sc)
    stages = {
        "synthesis.population.trips.final": trips,
        "synthesis.population.sampled": persons,
        "synthesis.population.spatial.home.locations": places("household_id", 1500.0, commune_id="031010000000"),
        "synthesis.population.spatial.primary.locations": (places("person_id", 11_500.0),) * 2,
        "synthesis.population.spatial.secondary.distance_distributions": {
            purpose: _distribution([400.0, 1500.0, 4000.0, 11_000.0])
            for purpose in ("leisure", "other", "home", "work")},
        "synthesis.locations.secondary": candidates,
        "braunschweig.synthesis.locations.secondary_candidates": candidates,
        "data.spatial.municipalities": None,  # read, but no fixed leg of this population needs a municipality
    }
    for name, value in stages.items():
        with open(directory / (name + ".p"), "wb") as fh:
            pickle.dump(value, fh)
    return {"random_seed": 7, "processes": 1, "secondary_distance_by_purpose": True, "braunschweig.portal.enabled": False,
            "secondary_shop_daily_split": False, "secondary_leisure_subtype_split": False,
            "secondary_other_subtype_split": False, "escort_purpose": False}


def test_tool_inputs_carry_the_repair_report_and_integer_draw_counters(tmp_path):
    pytest.importorskip("chainsolvers")
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    tool = _tool()
    config = _fake_cache(tmp_path)

    def diagnostics(**overrides):
        context = tool.CachedStageContext(str(tmp_path), {"config": {**config, **overrides}}, sc.configure)
        return tool.prepare_inputs(context).diagnostics

    on = diagnostics()  # the stage's default mode
    assert on["n_bounded_problems"] == 4 and on["n_unbounded_problems"] == 1
    assert on["subtype_draws"] and all(type(value) is int for value in on["subtype_draws"].values())
    repair = on["chain_repair"]
    assert repair["direct_round_trips"] == 1 and repair["chains"] == 3 == sum(repair["outcomes"].values())
    assert (repair["mode"], repair["max_draws"]) == ("redraw_then_longest_leg", 1000)
    off = diagnostics(secondary_chain_repair="off")
    assert off["chain_repair"]["mode"] == "off" and "chains" not in off["chain_repair"]
    assert off["subtype_draws"] == on["subtype_draws"]


def test_the_w12_table_is_read_before_the_input_preparation(tmp_path, monkeypatch):
    """A missing W12 table stops the tool before the long cache preparation (server rehearsal, 2026-12-11)."""
    tool = _tool()
    config = tmp_path / "merged.yml"
    config.write_text(yaml.safe_dump({"config": {"random_seed": 1}}), encoding="utf-8")

    def must_not_run(*args, **kwargs):
        raise AssertionError("the input preparation ran before the W12 table was checked")

    monkeypatch.setattr(tool, "prepare_inputs", must_not_run)
    monkeypatch.setattr(tool, "CachedStageContext", lambda *args, **kwargs: SimpleNamespace(config=lambda key: 1))
    missing = tmp_path / "mid" / "mid2023_W12_triplength_by_purpose.csv"
    with pytest.raises(FileNotFoundError):
        tool.calibrate(str(tmp_path), str(config), str(tmp_path / "out"), options=None, sample_share=1.0, sample_seed=1,
                       srv_destination_shares="unused", srv_covered_municipalities="unused", w12_table=str(missing))
    with pytest.raises(ValueError, match="must name"):
        tool.calibrate(str(tmp_path), str(config), str(tmp_path / "out"), options=None, sample_share=1.0, sample_seed=1,
                       srv_destination_shares="unused", srv_covered_municipalities="unused",
                       w12_table=str(tmp_path / "other.csv"))


def test_the_default_w12_table_is_the_committed_mid_table():
    tool = _tool()
    assert tool.DEFAULT_W12_TABLE.parts[-2:] == ("mid", "mid2023_W12_triplength_by_purpose.csv")
    assert (tool.REPOSITORY_ROOT / tool.DEFAULT_W12_TABLE).is_file()
