"""Per-potential scorer weights of the secondary-location stage (#748, Task 8).

``secondary_scorer_weights_by_potential`` maps a potential column to its own
``{pot_weight, dist_dev_weight}``; ``_build_scorer_spec`` validates it and expands each
column to the internal activity types scored on it, and ``build_scorer`` forwards the
result to ``chainsolvers.Scorer(activity_weights=...)``. The tests drive the stage's own
spec builder with a configuration double and check the forwarding on a real Scorer.
"""
import pytest

from braunschweig.synthesis.locations.secondary_chainsolvers import (
    _build_scorer_spec, build_scorer)

# Flags of the production configuration relevant to which activity types exist.
_ALL_ON = {
    "secondary_shop_daily_split": True,
    "secondary_leisure_subtype_split": True,
    "secondary_other_subtype_split": True,
    "escort_purpose": True,
    "leisure_visit_building_potential": True,
}


class _Ctx:
    """Configuration double (a real synpp context answers ``config(name)``)."""

    def __init__(self, weights=None, attr_transform="linear", **flags):
        self.values = {
            "secondary_scorer_selection": "top_n",
            "secondary_scorer_mode": "combined",
            "secondary_scorer_pot_weight": 1.0,
            "secondary_scorer_dist_dev_weight": 1.0,
            "secondary_scorer_attr_transform": attr_transform,
            "secondary_scorer_weights_by_potential": {} if weights is None else weights,
            **_ALL_ON,
            **flags,
        }

    def config(self, name, *args, **kwargs):
        return self.values[name]


def _pair(pot, dist):
    return {"pot_weight": pot, "dist_dev_weight": dist}


def test_empty_weights_by_potential_builds_todays_scorer():
    spec = _build_scorer_spec(_Ctx(), True)
    assert not spec["activity_weights"]
    scorer = build_scorer(**{k: v for k, v in spec.items() if k != "_cs_parameters"})
    assert not getattr(scorer, "activity_weights", {})
    # today's global pair still scores: 1*pot - 1*ddev
    out = scorer.score(potentials=[10.0, 0.0], dist_deviations=[1.0, 1.0])
    assert list(out) == [9.0, -1.0]


def test_weights_by_potential_expand_to_every_activity_of_that_column():
    weights = {
        "pot_shop_daily": _pair(1.0, 0.001),
        "pot_leisure": _pair(0.5, 0.002),
        "pot_visit": _pair(0.7, 0.003),
        "pot_other": _pair(0.9, 0.004),
        "pot_escort_edu": _pair(0.2, 0.005),
    }
    spec = _build_scorer_spec(_Ctx(weights), True)
    expanded = spec["activity_weights"]
    assert expanded["shop_daily"] == _pair(1.0, 0.001)
    assert expanded["leisure"] == expanded["leisure_local"] == _pair(0.5, 0.002)
    assert expanded["leisure_activity"] == expanded["leisure_excursion"] == _pair(0.5, 0.002)
    assert expanded["escort_leisure"] == _pair(0.5, 0.002)
    # visit potential is on: leisure_visit is scored on pot_visit, not pot_leisure
    assert expanded["leisure_visit"] == expanded["escort_residential"] == _pair(0.7, 0.003)
    assert expanded["other"] == expanded["other_errand_short"] == _pair(0.9, 0.004)
    assert expanded["other_errand_long"] == expanded["escort_other"] == _pair(0.9, 0.004)
    assert {k for k in expanded if k.startswith("escort_edu")} == {
        "escort_edu_kindergarten", "escort_edu_school", "escort_edu_university"}
    # a column without a configured pair contributes nothing
    assert "shop" not in expanded and "shop_non_daily" not in expanded
    # and the real Scorer carries exactly this map
    scorer = build_scorer(**{k: v for k, v in spec.items() if k != "_cs_parameters"})
    assert scorer.activity_weights == expanded


def test_visit_flag_off_keeps_leisure_visit_on_the_leisure_potential():
    weights = {"pot_leisure": _pair(0.5, 0.002), "pot_visit": _pair(0.7, 0.003)}
    spec = _build_scorer_spec(
        _Ctx(weights, leisure_visit_building_potential=False), True)
    assert spec["activity_weights"]["leisure_visit"] == _pair(0.5, 0.002)
    # residential escort stays on pot_visit whatever the visit flag says
    assert spec["activity_weights"]["escort_residential"] == _pair(0.7, 0.003)


def test_known_column_whose_activities_are_all_off_adds_no_entry():
    weights = {"pot_shop_daily": _pair(1.0, 0.001), "pot_shop": _pair(1.0, 0.001)}
    spec = _build_scorer_spec(
        _Ctx(weights, secondary_shop_daily_split=False, escort_purpose=False), True)
    assert set(spec["activity_weights"]) == {"shop"}


def test_unknown_potential_column_raises():
    with pytest.raises(ValueError, match="pot_shopping"):
        _build_scorer_spec(_Ctx({"pot_shopping": _pair(1.0, 0.001)}), True)


@pytest.mark.parametrize("entry", [
    {"pot_weight": 1.0},                                     # dist_dev_weight missing
    {"pot_weight": 1.0, "dist_dev_weight": 1.0, "x": 1.0},   # unknown key
    {"pot_weight": -1.0, "dist_dev_weight": 1.0},            # negative
])
def test_malformed_weight_entry_raises(entry):
    with pytest.raises(ValueError, match="pot_leisure"):
        _build_scorer_spec(_Ctx({"pot_leisure": entry}), True)


@pytest.mark.parametrize("transform", ["linear", "log1p", "log"])
def test_attr_transform_accepts_the_three_values(transform):
    assert _build_scorer_spec(_Ctx(attr_transform=transform), True)["attr_transform"] == transform


def test_attr_transform_outside_the_three_values_raises():
    with pytest.raises(ValueError, match="secondary_scorer_attr_transform"):
        _build_scorer_spec(_Ctx(attr_transform="sqrt"), True)


def test_potentials_off_builds_no_scorer_spec():
    assert _build_scorer_spec(_Ctx({"pot_leisure": _pair(1.0, 1.0)}), False) is None
