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
    "secondary_srv_location_types": True,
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


def test_empty_weights_by_potential_preserves_explicit_linear_scoring():
    spec = _build_scorer_spec(_Ctx(), True)
    assert not spec["activity_weights"]
    scorer = build_scorer(**{k: v for k, v in spec.items() if k != "_cs_parameters"})
    assert not getattr(scorer, "activity_weights", {})
    # The former global pair still scores as 1*pot - 1*ddev.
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
    # the SrV placement categories place leisure and errands: the aggregate leisure (for
    # leisure_misc) is offered, the MiD leisure subtypes only pick distance layers and get no entry
    assert expanded["leisure"] == expanded["escort_leisure"] == _pair(0.5, 0.002)
    assert not {"leisure_local", "leisure_activity", "leisure_excursion"} & set(expanded)
    # visit potential is on: leisure_visit is scored on pot_visit, not pot_leisure
    assert expanded["leisure_visit"] == expanded["escort_residential"] == _pair(0.7, 0.003)
    assert expanded["other"] == expanded["escort_other"] == _pair(0.9, 0.004)
    assert not {"other_errand_short", "other_errand_long", "other_escort"} & set(expanded)
    assert {k for k in expanded if k.startswith("escort_edu")} == {
        "escort_edu_kindergarten", "escort_edu_school", "escort_edu_university"}
    # a column without a configured pair contributes nothing, the SrV category columns included
    assert "shop" not in expanded and "shop_non_daily" not in expanded
    assert "leisure_culture" not in expanded and "errand_service" not in expanded
    # and the real Scorer carries exactly this map
    scorer = build_scorer(**{k: v for k, v in spec.items() if k != "_cs_parameters"})
    assert scorer.activity_weights == expanded


def test_visit_flag_off_keeps_leisure_visit_on_the_leisure_potential():
    weights = {"pot_leisure": _pair(0.5, 0.002), "pot_visit": _pair(0.7, 0.003)}
    # (the SrV placement categories require the visit potential, so they are off here too)
    spec = _build_scorer_spec(
        _Ctx(weights, leisure_visit_building_potential=False, secondary_srv_location_types=False), True)
    assert spec["activity_weights"]["leisure_visit"] == _pair(0.5, 0.002)
    # residential escort stays on pot_visit whatever the visit flag says
    assert spec["activity_weights"]["escort_residential"] == _pair(0.7, 0.003)


def test_srv_category_columns_weight_their_categories_and_mid_subtypes_their_splits():
    weights = {"pot_leisure": _pair(0.5, 0.002), "pot_leisure_culture": _pair(0.4, 0.006),
               "pot_errand_service": _pair(0.3, 0.007), "pot_other": _pair(0.9, 0.004)}
    expanded = _build_scorer_spec(_Ctx(weights), True)["activity_weights"]
    assert expanded["leisure_culture"] == _pair(0.4, 0.006)
    assert expanded["errand_service"] == _pair(0.3, 0.007)
    # without the SrV placement the MiD subtypes place, the replaced aggregate leisure does not
    expanded = _build_scorer_spec(_Ctx(weights, secondary_srv_location_types=False), True)["activity_weights"]
    assert expanded["leisure_local"] == expanded["leisure_excursion"] == _pair(0.5, 0.002)
    assert expanded["other_errand_short"] == expanded["other"] == _pair(0.9, 0.004)
    assert "leisure" not in expanded and "leisure_culture" not in expanded


@pytest.mark.parametrize("flags", [
    dict(_ALL_ON),
    {**_ALL_ON, "secondary_srv_location_types": False},
    {**_ALL_ON, "secondary_srv_location_types": False, "secondary_leisure_subtype_split": False,
     "secondary_other_subtype_split": False, "secondary_shop_daily_split": False, "escort_purpose": False,
     "leisure_visit_building_potential": False},
])
def test_weighted_activity_types_are_those_the_candidates_offer(flags):
    """chainsolvers' setup rejects a weight for an activity type no candidate offers: the
    expansion's activity set must be the one ``_build_locations_df`` emits for these flags."""
    import geopandas as gpd
    import shapely.geometry as geo
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc

    offers = ["offers_shop", "offers_leisure", "offers_other", "offers_visit", "offers_escort_residential",
              *sc.ESCORT_EDU_OFFER_BY_TYPE.values(), *(sc.srv_category_offer_column(c) for c in sc.SRV_PLACEMENT_CATEGORIES)]
    potentials = ["pot_shop", "pot_shop_daily", "pot_shop_non_daily", "pot_leisure", "pot_other", "pot_visit",
                  "pot_escort_edu", *(sc.srv_category_potential_column(c) for c in sc.SRV_PLACEMENT_CATEGORIES)]
    candidate = gpd.GeoDataFrame({"location_id": ["b0"], **{c: [True] for c in offers}, **{c: [5.0] for c in potentials}},
                                 geometry=[geo.Point(0, 0)], crs="EPSG:25832")
    emitted = sc._build_locations_df(
        candidate, with_potentials=True, shop_daily_split=flags["secondary_shop_daily_split"],
        leisure_subtype_split=flags["secondary_leisure_subtype_split"],
        other_subtype_split=flags["secondary_other_subtype_split"],
        leisure_visit_building_potential=flags["leisure_visit_building_potential"],
        escort_purpose=flags["escort_purpose"], srv_location_types=flags["secondary_srv_location_types"],
    )["activities"].iloc[0].split("; ")
    offered = sc.placement_activity_types(
        shop_daily_split=flags["secondary_shop_daily_split"], leisure_subtype_split=flags["secondary_leisure_subtype_split"],
        other_subtype_split=flags["secondary_other_subtype_split"], escort_purpose=flags["escort_purpose"],
        srv_location_types=flags["secondary_srv_location_types"])
    assert sorted(emitted) == sorted(offered)
    every_column = {c: _pair(1.0, 0.01) for c in sc.SCORER_WEIGHT_POTENTIAL_COLUMNS}
    assert set(_build_scorer_spec(_Ctx(every_column, **flags), True)["activity_weights"]) <= set(emitted)


def test_weights_for_activity_types_without_a_candidate_are_dropped_with_a_warning(caplog):
    import logging
    import pandas as pd
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc

    # a small region: no kindergarten and no university candidate, so no location offers them
    locations_df = pd.DataFrame({"activities": ["leisure; escort_leisure", "escort_edu_school", ""]})
    offered = sc.offered_activity_types(locations_df)
    assert offered == {"leisure", "escort_leisure", "escort_edu_school"}
    spec = _build_scorer_spec(_Ctx({"pot_escort_edu": _pair(1.0, 0.01), "pot_leisure": _pair(1.0, 0.02)}), True)
    with caplog.at_level(logging.WARNING):
        restricted = sc.restrict_activity_weights_to_candidates(spec, offered)
    assert restricted["activity_weights"] == {"leisure": _pair(1.0, 0.02), "escort_leisure": _pair(1.0, 0.02),
                                              "escort_edu_school": _pair(1.0, 0.01)}
    assert "escort_edu_kindergarten" in caplog.text and "escort_edu_university" in caplog.text
    # the default empty map comes back as it is, with no warning
    caplog.clear()
    default = _build_scorer_spec(_Ctx(), True)
    with caplog.at_level(logging.WARNING):
        assert sc.restrict_activity_weights_to_candidates(default, set()) is default
        assert sc.restrict_activity_weights_to_candidates(None, set()) is None
    # only warnings count: the scorer-spec info line may be captured depending on the platform's log level
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


class _Distribution:
    """An installed distribution as importlib.metadata returns it: a version and direct_url.json."""

    def __init__(self, version, direct_url):
        self.version, self._direct_url = version, direct_url

    def read_text(self, name):
        return self._direct_url if name == "direct_url.json" else None


def test_a_chainsolvers_pin_bump_changes_the_stage_token(monkeypatch, caplog):
    """The stage's cache token carries the installed chainsolvers version and VCS commit, so moving
    the pin recomputes the stage; without a direct_url.json the version alone is used, logged."""
    import logging
    from braunschweig.synthesis.locations import secondary_chainsolvers as sc

    def installed(version, commit=None):
        direct_url = None if commit is None else (
            '{"url": "https://github.com/TUBS-IVS/chainsolvers.git", "vcs_info": {"vcs": "git", "commit_id": "%s"}}'
            % commit)
        monkeypatch.setattr(sc._installed_metadata, "distribution", lambda name: _Distribution(version, direct_url))

    context = _Ctx(secondary_srv_location_types=False)
    installed("0.1.0", "fb958bd81cb86a1d70bcf70c2fb7f29692ebaf5d")
    before = sc.validate(context)
    installed("0.1.0", "0f4ee96ae4c780658ef38bf91e05c59ed331763e")
    after = sc.validate(context)
    assert before != after
    assert after["chainsolvers"] == {"version": "0.1.0", "commit": "0f4ee96ae4c780658ef38bf91e05c59ed331763e"}
    installed("0.2.0")
    with caplog.at_level(logging.INFO):
        assert sc.validate(context)["chainsolvers"] == {"version": "0.2.0", "commit": None}
    assert "chainsolvers" in caplog.text and "commit" in caplog.text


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
