"""Subtype distance layers take the travel-time classes of their purpose layer (issue #818).

``braunschweig.popsim.distance_distributions.run(..., class_refinement=True)``: an own class of a
subtype layer (``shop_non_daily``, ``leisure_visit``, ...) that holds a bound of its purpose layer
is cut at those bounds. Each piece draws from the purpose layer's band of its end, its distances
scaled by one factor per own class, so the subtype's own legs keep the mean distance of every own
class. A class that cannot be cut stays as it is and is counted with its reason. Switched off,
every layer is byte-identical to the builder before the switch existed.
"""
import copy
import hashlib
import json
import logging
import types

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import distance_distributions as dd
from braunschweig.synthesis.locations.secondary_chainsolvers.distance_sampling import _sample_leg_distance
from tests.test_distance_distributions_by_purpose import _layer_digest
from tests.test_distance_distributions_subtypes import _make_subtype_wege, _serialise
from tests.test_secondary_distance_region_factors import _mid_wege

INF = np.inf
CITY, VILLAGE = 72, 77


# --- hand-built mode entries ---------------------------------------------------------------------

def _legs(*rows):
    """Legs of one mode from ``(travel_time_s, distance_m, weight)`` rows."""
    return pd.DataFrame(list(rows), columns=["travel_time", "distance", "weight"], dtype=float)


def _entry(legs, bounds):
    """The mode entry of ``legs`` in the given classes (upper bounds in s, the last inf).

    One cell per class as ``_build_mode_distributions`` writes it: sorted distances, their weights
    and the cumulative weight share.
    """
    band = np.searchsorted(bounds, legs["travel_time"].to_numpy())
    cells = []
    for j in range(len(bounds)):
        values = legs["distance"].to_numpy()[band == j]
        weights = legs["weight"].to_numpy()[band == j]
        order = np.argsort(values)
        cdf = np.cumsum(weights[order])
        cells.append({"cdf": cdf / cdf[-1] if len(cdf) and cdf[-1] > 0 else cdf,
                      "values": values[order], "weights": weights[order]})
    return {"bounds": np.asarray(bounds, dtype=float), "distributions": cells}


def _expected_draw(entry, travel_time_s):
    """Mean of the sampler's draw for a leg of this travel time: its cell, weighted by the cdf steps."""
    cell = entry["distributions"][int(np.count_nonzero(travel_time_s > entry["bounds"]))]
    return float(np.sum(cell["values"] * np.diff(cell["cdf"], prepend=0.0)))


def _counts(**nonzero):
    keys = ("classes", "refined", "kept_no_inner_bound", "kept_empty_parent_band", "kept_no_factor", "sub_classes")
    return {key: nonzero.get(key, 0) for key in keys}


#: Purpose legs; band means 600, 1000, 2500, 5000 and 11250 m in the classes ending at 60, 120, 300, 600 s, inf.
PARENT_LEGS = _legs((30, 500, 1), (50, 700, 1), (90, 1000, 2), (200, 2000, 1), (250, 3000, 1), (400, 5000, 1),
                    (900, 9000, 1), (1200, 12000, 3))
PARENT_BOUNDS = [60, 120, 300, 600, INF]
#: Subtype legs, two in each own class (ending at 300 s and inf).
OWN_LEGS = _legs((50, 800, 1), (200, 2600, 2), (400, 6000, 1), (900, 10000, 1))
OWN_BOUNDS = [300, INF]
#: By hand: 800 + 2 x 2600 = 6000 m over 600 + 2 x 2500 = 5600 m; 6000 + 10000 m over 5000 + 11250 m.
OWN_FACTORS = (6000 / 5600, 16000 / 16250)


def test_an_own_class_is_cut_at_the_purpose_bounds_inside_it_and_scaled_by_its_factor():
    own = _entry(OWN_LEGS, OWN_BOUNDS)
    own["implied_speed_reference"] = {"p99_kmh": [42.0]}
    parent = _entry(PARENT_LEGS, PARENT_BOUNDS)
    own_before = copy.deepcopy(own)

    refined, counts = dd._refine_mode_classes(own, parent, OWN_LEGS, PARENT_LEGS)

    np.testing.assert_array_equal(refined["bounds"], PARENT_BOUNDS)
    factors = [OWN_FACTORS[0]] * 3 + [OWN_FACTORS[1]] * 2
    for cell, band, factor in zip(refined["distributions"], parent["distributions"], factors):
        np.testing.assert_allclose(cell["values"], band["values"] * factor, rtol=1e-12)
        for key in ("weights", "cdf"):
            np.testing.assert_array_equal(cell[key], band[key])
            assert not np.shares_memory(cell[key], band[key])
    assert counts == _counts(classes=2, refined=2, sub_classes=5)
    assert refined["implied_speed_reference"] == {"p99_kmh": [42.0]}
    assert _serialise(own) == _serialise(own_before)


@pytest.mark.parametrize("own_class", [0, 1])
def test_the_subtype_legs_of_every_own_class_keep_their_mean_distance(own_class):
    refined, _ = dd._refine_mode_classes(_entry(OWN_LEGS, OWN_BOUNDS), _entry(PARENT_LEGS, PARENT_BOUNDS),
                                         OWN_LEGS, PARENT_LEGS)
    legs = OWN_LEGS[np.searchsorted(OWN_BOUNDS, OWN_LEGS["travel_time"].to_numpy()) == own_class]
    draws = [_expected_draw(refined, travel_time) for travel_time in legs["travel_time"]]
    assert np.average(draws, weights=legs["weight"]) == pytest.approx(
        np.average(legs["distance"], weights=legs["weight"]), rel=1e-12)


def test_the_factor_weighs_each_subtype_leg_against_the_purpose_mean_of_its_band():
    """(1 x 2000 + 3 x 4000) / (1 x 1000 + 3 x 2000) = 2 for legs in purpose bands with means 1000 and 2000 m."""
    own_legs = _legs((100, 2000, 1), (200, 4000, 3))
    parent_legs = _legs((100, 1000, 1), (200, 2000, 1), (400, 3000, 1))

    refined, counts = dd._refine_mode_classes(_entry(own_legs, [INF]), _entry(parent_legs, [120, 300, INF]),
                                              own_legs, parent_legs)

    assert [cell["values"].tolist() for cell in refined["distributions"]] == [[2000.0], [4000.0], [6000.0]]
    assert counts == _counts(classes=1, refined=1, sub_classes=3)


def test_a_purpose_bound_on_an_own_bound_cuts_nothing():
    own_legs = _legs((50, 900, 1), (100, 1100, 1), (200, 2200, 1), (500, 4400, 1))
    parent_legs = _legs((30, 800, 1), (90, 1200, 1), (200, 2000, 1), (500, 4000, 1))
    own = _entry(own_legs, [120, 300, INF])

    refined, counts = dd._refine_mode_classes(own, _entry(parent_legs, [60, 120, 300, INF]), own_legs, parent_legs)

    # (-inf, 120] holds the purpose bound 60; (120, 300] and (300, inf] hold none strictly inside
    np.testing.assert_array_equal(refined["bounds"], [60, 120, 300, INF])
    for kept, original in zip(refined["distributions"][2:], own["distributions"][1:]):
        for key in ("values", "weights", "cdf"):
            assert kept[key].dtype == original[key].dtype and kept[key].tobytes() == original[key].tobytes()
    assert counts == _counts(classes=3, refined=1, kept_no_inner_bound=2, sub_classes=2)


def test_an_own_bound_inside_a_purpose_band_ends_a_piece_that_draws_from_that_band():
    own_legs = _legs((30, 1500, 1), (100, 3000, 1), (250, 2000, 1), (500, 8000, 1))
    parent_legs = _legs((30, 1000, 1), (100, 2000, 1), (250, 2000, 1), (500, 4000, 1))
    parent = _entry(parent_legs, [60, 300, INF])

    refined, counts = dd._refine_mode_classes(_entry(own_legs, [200, INF]), parent, own_legs, parent_legs)

    np.testing.assert_array_equal(refined["bounds"], [60, 200, 300, INF])
    # by hand: (1500 + 3000) / (1000 + 2000) = 1.5 below 200 s, (2000 + 8000) / (2000 + 4000) = 5/3 above
    expected = [[1500.0], [3000.0, 3000.0], [2000.0 * 5 / 3] * 2, [4000.0 * 5 / 3]]
    for cell, values, band in zip(refined["distributions"], expected, [0, 1, 1, 2]):
        np.testing.assert_allclose(cell["values"], values, rtol=1e-12)
        np.testing.assert_array_equal(cell["cdf"], parent["distributions"][band]["cdf"])
    assert counts == _counts(classes=2, refined=2, sub_classes=4)


@pytest.mark.parametrize("own_legs,parent_legs,parent_bounds,reason", [
    (_legs((30, 1000, 1), (500, 4000, 1)), _legs((30, 1000, 1), (500, 4000, 1)), [60, 300, INF],
     "kept_empty_parent_band"),                                        # no purpose leg between 60 and 300 s
    (_legs((30, 1000, 0), (500, 4000, 0)), _legs((30, 1000, 1), (500, 4000, 1)), [60, INF],
     "kept_no_factor"),                                                # 0 m over 0 m
    (_legs((30, 0, 1), (500, 0, 1)), _legs((30, 1000, 1), (500, 4000, 1)), [60, INF],
     "kept_no_factor"),                                                # a factor of 0
], ids=["empty purpose band", "zero weights", "zero factor"])
def test_a_class_without_a_usable_purpose_band_or_factor_stays_as_it_is_and_is_counted(
        own_legs, parent_legs, parent_bounds, reason):
    own = _entry(own_legs, [INF])

    refined, counts = dd._refine_mode_classes(own, _entry(parent_legs, parent_bounds), own_legs, parent_legs)

    assert _serialise(refined) == _serialise(own)
    assert counts == _counts(classes=1, **{reason: 1})


def test_only_subtype_layers_with_their_legs_are_refined_and_the_input_is_left_alone():
    own_walk = _legs((50, 300, 1), (400, 900, 1)).assign(mode="walk")
    out = {"shop": {"car": _entry(PARENT_LEGS, PARENT_BOUNDS)},
           "shop_non_daily": {"car": _entry(OWN_LEGS, OWN_BOUNDS), "walk": _entry(own_walk, [INF])},
           "shop_daily": {"car": _entry(OWN_LEGS, OWN_BOUNDS)}}
    before = _serialise(out)
    layer_legs = {"shop_non_daily": pd.concat([OWN_LEGS.assign(mode="car"), own_walk], ignore_index=True)}

    refined, counts = dd._refine_subtype_layers(out, layer_legs, PARENT_LEGS.assign(following_purpose="shop",
                                                                                    mode="car"))

    assert _serialise(out) == before
    np.testing.assert_array_equal(refined["shop_non_daily"]["car"]["bounds"], PARENT_BOUNDS)
    # walk is missing in the purpose layer: kept; the purpose layer and the subtype without legs are untouched
    for layer, mode in (("shop_non_daily", "walk"), ("shop", "car"), ("shop_daily", "car")):
        assert _serialise(refined[layer][mode]) == _serialise(out[layer][mode])
    assert counts["untouched_layers"] == {"shop": "purpose_layer", "shop_daily": "no_legs_frame"}
    assert counts["by_layer"]["shop_non_daily"] == {
        "car": {**_counts(classes=2, refined=2, sub_classes=5), "kept_mode_missing_in_purpose": 0},
        "walk": {**_counts(classes=1), "kept_mode_missing_in_purpose": 1}}
    assert {key: counts[key] for key in ("classes", "refined", "sub_classes", "kept_mode_missing_in_purpose")} == {
        "classes": 3, "refined": 2, "sub_classes": 5, "kept_mode_missing_in_purpose": 1}


# --- the builder ---------------------------------------------------------------------------------

def _refinement_wege():
    """Shop legs by car, one per person (home to shop), counts and lengths chosen for hand values.

    Daily (W_ZWD 501): 150 legs per cell; at 5 min 2 km (city home) and 4 km (village home), at
    30 min 10 km and 20 km. Non-daily (502): 10 legs per cell, 6 km at 5 min, 30 km at 30 min.
    The shop and the daily layer get the classes ending at 300 s and inf (``calculate_bounds``,
    200 legs per class); the 40 non-daily legs get one class, which the shop bound at 300 s cuts.
    Lengths are routed km; the layers hold the straight line (km x 1000 / 1.3 m).
    """
    cells = [(501, 5, CITY, 2.0, 150), (501, 5, VILLAGE, 4.0, 150), (501, 30, CITY, 10.0, 150),
             (501, 30, VILLAGE, 20.0, 150), (502, 5, CITY, 6.0, 10), (502, 5, VILLAGE, 6.0, 10),
             (502, 30, CITY, 30.0, 10), (502, 30, VILLAGE, 30.0, 10)]
    wege = pd.DataFrame([{"W_ZWD": zwd, "W_AZM": minutes, "RegioStaR7": region, "wegkm_imp": km}
                         for zwd, minutes, region, km, n in cells for _ in range(n)])
    return wege.assign(H_ID=np.arange(len(wege)), P_ID=1, W_ID=1, W_ZWECK=4, hvm_imp=4, W_SZS=9, W_SZM=0,
                       W_AZS=9, W_GEW=1.0, kernwo=2, W_RBW=0)


#: Shop band means 3.1875 km (5 min: 300 x 2 or 4 km, 20 x 6 km) and 15.9375 km (30 min); the non-daily
#: legs: (20 x 6 + 20 x 30) / (20 x 3.1875 + 20 x 15.9375) = 32/17.
NON_DAILY_FACTOR = 32 / 17
#: Region factors of the shop layer: city 2160 / 3060 km, village 3960 / 3060 km (legs against the band means).
REGION_FACTORS = {CITY: 12 / 17, VILLAGE: 22 / 17}
MAX_DISTANCE_M = 25000.0
REFINEMENT_RUN = dict(by_purpose=True, shop_daily_split=True, region_factors=True, region_factor_modes=("car",),
                      max_distance_m=MAX_DISTANCE_M)
SUBTYPE_RUN = dict(by_purpose=True, shop_daily_split=True, leisure_subtype_split=True, other_subtype_split=True,
                   leisure_unspecified_subtype=True, w_zweck_10_as_leisure=True)
PINNED_RUNS = {
    "subtypes": (lambda: _make_subtype_wege(include_code_10=True, include_weekend_and_rbw=True), SUBTYPE_RUN),
    "region_factors": (_mid_wege, dict(by_purpose=True, shop_daily_split=True, region_factors=True,
                                       region_factor_modes=("car",))),
    "refinement": (_refinement_wege, REFINEMENT_RUN),
}
#: Digests of every layer (``_layer_digest``: bounds, values, weights, cdf) and of the region factor report,
#: pinned on the builder before the class refinement existed.
PINNED_OFF = {
    "subtypes": ("93153b9b1a156e402e3ab285fff08fa1ee3221b7b7ea15042d577c8c71b2fcc1",
                 "74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b"),   # no region factors
    "region_factors": ("d4f4674a4dad25454bba704d6f67b8431df6e05bac38dfb011aa0f488ef2bc34",
                       "96d911e9aaa0bf9bd0cd0ef2c61cab3b0926b08a7e30c70d3791fffdf19f4757"),
    "refinement": ("5d6764757d727c77ac337b33a49bc83995cee4a8aeeccea4511bae9d40070ffc",
                   "f22d87db4b35f3c917f08163f70a46b3bd8ecd874c03566428e3da09a7874dc0"),
}


def _region_factor_digest(report):
    return hashlib.sha256(json.dumps(report.get("region_factors"), sort_keys=True).encode()).hexdigest()


@pytest.mark.parametrize("name", sorted(PINNED_RUNS))
def test_switched_off_every_layer_and_region_factor_is_byte_identical_to_the_builder_before(name):
    wege, kwargs = PINNED_RUNS[name]
    report = {}
    layers = dd.run(wege(), class_refinement=False, report=report, **kwargs)
    assert (_layer_digest(layers), _region_factor_digest(report)) == PINNED_OFF[name]
    assert "class_refinement" not in report


@pytest.fixture(scope="module")
def refinement_runs():
    """Switch off and on on the hand-value fixture: ``{False: (layers, report), True: (layers, report)}``."""
    runs = {}
    for switch in (False, True):
        report = {}
        runs[switch] = (dd.run(_refinement_wege(), class_refinement=switch, report=report, **REFINEMENT_RUN), report)
    return runs


def test_switched_on_the_purpose_layers_stay_and_the_small_subtype_takes_the_purpose_classes(refinement_runs):
    (off, report_off), (on, report_on) = refinement_runs[False], refinement_runs[True]

    unchanged = ("shop", "shop_daily")   # the purpose layer, and a subtype with the purpose's classes
    assert _layer_digest({k: on[k] for k in unchanged}) == _layer_digest({k: off[k] for k in unchanged})
    shop, non_daily = on["shop"]["car"], on["shop_non_daily"]["car"]
    np.testing.assert_array_equal(non_daily["bounds"], [300.0, INF])
    for cell, band in zip(non_daily["distributions"], shop["distributions"]):
        np.testing.assert_allclose(cell["values"], band["values"] * NON_DAILY_FACTOR, rtol=1e-12)
        np.testing.assert_array_equal(cell["weights"], band["weights"])
        np.testing.assert_array_equal(cell["cdf"], band["cdf"])
    assert non_daily["region_factors"] == shop["region_factors"] == pytest.approx(REGION_FACTORS, rel=1e-12)
    assert non_daily["max_distance_m"] == MAX_DISTANCE_M
    assert non_daily["implied_speed_reference"] == shop["implied_speed_reference"]
    assert report_on["region_factors"] == report_off["region_factors"]
    counts = report_on["class_refinement"]
    assert counts["by_layer"] == {
        "shop_daily": {"car": {**_counts(classes=2, kept_no_inner_bound=2), "kept_mode_missing_in_purpose": 0}},
        "shop_non_daily": {"car": {**_counts(classes=1, refined=1, sub_classes=2),
                                   "kept_mode_missing_in_purpose": 0}}}
    assert counts["untouched_layers"] == {"shop": "purpose_layer"}
    assert (counts["classes"], counts["refined"], counts["sub_classes"]) == (3, 1, 2)
    json.dumps(report_on)   # the stage writes this report as JSON


@pytest.mark.parametrize("travel_time_s,region,expected_m", [
    (1800.0, CITY, 20000 / 1.3 * NON_DAILY_FACTOR * 12 / 17),    # scaled down
    (300.0, VILLAGE, 4000 / 1.3 * NON_DAILY_FACTOR * 22 / 17),   # scaled up, below the bound
    (1800.0, VILLAGE, 20000 / 1.3 * NON_DAILY_FACTOR),           # above the bound already: never lengthened
])
def test_a_draw_from_a_refined_layer_is_scaled_by_the_home_region_as_today(refinement_runs, travel_time_s, region,
                                                                         expected_m):
    layers = refinement_runs[True][0]
    # 0.62 picks the 199th of the 320 sorted legs of the shop band: 4 km at 5 min, 20 km at 30 min (routed)
    fixed = types.SimpleNamespace(random_sample=lambda: 0.62)

    drawn = _sample_leg_distance(layers, "car", travel_time_s, "shop_non_daily", 1.0, fixed, region_type=region)

    assert drawn == pytest.approx(expected_m, rel=1e-12)


def test_every_subtype_layer_is_matched_to_its_purpose_and_a_run_without_a_cut_warns(caplog):
    """All legs last 10 minutes, so no class can be cut; every subtype layer must still have its legs."""
    report = {}
    with caplog.at_level(logging.WARNING, logger=dd.logger.name):
        layers = dd.run(_make_subtype_wege(include_code_10=True, include_weekend_and_rbw=True),
                        class_refinement=True, report=report, **SUBTYPE_RUN)

    counts = report["class_refinement"]
    purposes = {"shop", "leisure", "other"}
    assert counts["untouched_layers"] == dict.fromkeys(purposes, "purpose_layer")
    assert set(counts["by_layer"]) == set(layers) - purposes and len(counts["by_layer"]) == 10
    assert counts["refined"] == 0 and counts["kept_no_inner_bound"] == counts["classes"] == 10
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == dd.logger.name]
    assert any("secondary_distance_class_refinement" in message for message in warnings), warnings


@pytest.mark.parametrize("reason", ["kept_empty_parent_band", "kept_no_factor", "kept_mode_missing_in_purpose"])
def test_a_class_kept_because_its_legs_are_missing_in_the_purpose_layer_warns(caplog, reason):
    counts = {"classes": 10, "refined": 4, "sub_classes": 12, "kept_no_inner_bound": 5, "kept_empty_parent_band": 0,
              "kept_no_factor": 0, "kept_mode_missing_in_purpose": 0, "untouched_layers": {}}
    counts[reason] = 1
    counts["kept_no_inner_bound"] = 4
    with caplog.at_level(logging.WARNING, logger=dd.logger.name):
        dd._log_class_refinement(counts)
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name == dd.logger.name]
    assert len(warnings) == 1 and "missing in its purpose layer" in warnings[0], warnings

    caplog.clear()
    counts[reason] = 0
    counts["kept_no_inner_bound"] = 5
    with caplog.at_level(logging.WARNING, logger=dd.logger.name):
        dd._log_class_refinement(counts)
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]


def test_the_switch_needs_the_purpose_layers():
    with pytest.raises(ValueError, match="class_refinement=True requires by_purpose"):
        dd.run(_refinement_wege(), class_refinement=True)


class _DeclaredKeysOnlyContext:
    """synpp contract: ``execute()`` reads, with one argument, only keys ``configure()`` declared."""

    def __init__(self, values, stage_path):
        self.values, self.stage_path, self.declared, self.configuring = values, stage_path, {}, True

    def config(self, key, *default):
        if self.configuring:
            self.declared[key] = default[0] if default else None
            return self.values.get(key, self.declared[key])
        assert not default, f"execute() reads {key!r} with a default"
        if key not in self.declared:
            raise KeyError(f"execute() reads {key!r}, which configure() never declared")
        return self.values.get(key, self.declared[key])

    def stage(self, *args, **kwargs):
        return None

    def path(self):
        return self.stage_path


def _configured_context(monkeypatch, tmp_path, *, by_purpose):
    """configure() run on a strict context with the switch on; the context is then ready for execute()."""
    from braunschweig.popsim.mid import donor
    from braunschweig.popsim.stage import config_keys as keys

    monkeypatch.setattr(donor, "load_mid_wege", lambda mid_dir: _refinement_wege())
    context = _DeclaredKeysOnlyContext({
        "braunschweig.population.popsim.mid_dir": "unused", "random_seed": 0,
        "secondary_distance_by_purpose": by_purpose, "secondary_shop_daily_split": by_purpose,
        keys.KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES: ["car"],
        keys.KEY_DROP_LEADING_ARRIVE_HOME_LEG: False,   # the fixture has no start-place column (W_SO1)
        keys.KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT: True}, str(tmp_path))
    dd.configure(context)
    assert context.declared[keys.KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT] == \
        keys.DEFAULT_SECONDARY_DISTANCE_CLASS_REFINEMENT
    context.configuring = False
    return context


def test_the_switch_is_declared_in_configure_and_reaches_the_layers_through_execute(monkeypatch, tmp_path):
    layers = dd.execute(_configured_context(monkeypatch, tmp_path, by_purpose=True))

    report = json.loads((tmp_path / dd.REPORT_FILE).read_text(encoding="utf-8"))
    assert report["class_refinement"]["by_layer"]["shop_non_daily"]["car"]["refined"] == 1
    np.testing.assert_array_equal(layers["shop_non_daily"]["car"]["bounds"], layers["shop"]["car"]["bounds"])


def test_execute_refuses_the_switch_without_the_purpose_layers_instead_of_dropping_it(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="class_refinement=True requires by_purpose"):
        dd.execute(_configured_context(monkeypatch, tmp_path, by_purpose=False))
