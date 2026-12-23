"""Tests for the leisure/other subtype chainsolvers wiring (issue #127, Task 4).

TDD: written BEFORE the implementation. Mirrors the existing shop_daily_split
tests in tests/test_secondary_chainsolvers.py (same fixture style, same
"stub distributions + stub decider" pattern for _build_plans_df, same
_build_locations_df / _extract_locations coverage), extended for the leisure
(4-group) and other (errand_short/errand_long/escort/rest) subtype splits.

Scenarios covered:
    (a) leisure legs get group-conditioned distances; a leisure_excursion leg
        draws from the DISTINCT leisure_excursion CDF, not the aggregate one.
    (b) other_rest legs keep the plain "other" placement AND distance (the
        aggregate behaviour, unchanged from the OFF path).
    (c) OFF path (both flags False / deciders None) stays byte-identical.
    (d) internal -> eqasim purpose back-mapping (LEISURE_SUBTYPE_ACTIVITIES /
        OTHER_SUBTYPE_ACTIVITIES / _ACTIVITY_POTENTIAL_COLUMN) is complete and
        consistent.
    (e) decider determinism: two deciders built from the same seed produce the
        identical sequence of per-leg outcomes.
"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely import geometry as geo

from braunschweig.synthesis.locations import secondary_chainsolvers as sc

# ---------------------------------------------------------------------------
# Shared fixtures (mirrors tests/test_secondary_chainsolvers.py style).
# ---------------------------------------------------------------------------


def _flat_distribution():
    """Minimal mode-conditional distribution: one bound bucket, a uniform-step
    CDF over a few candidate distance values (metres)."""
    values = np.array([800.0, 1000.0, 1200.0, 1500.0])
    cdf = np.array([0.25, 0.5, 0.75, 1.0])
    return {
        mode: {
            "bounds": np.array([], dtype=float),
            "distributions": [{"values": values.copy(), "cdf": cdf.copy()}],
        }
        for mode in ("car", "car_passenger", "pt", "bicycle", "walk")
    }


def _single_value_distribution(value: float):
    """A degenerate one-value CDF: every draw returns exactly ``value``."""
    return {
        mode: {
            "bounds": np.array([], dtype=float),
            "distributions": [{"values": np.array([value]), "cdf": np.array([1.0])}],
        }
        for mode in ("car", "car_passenger", "pt", "bicycle", "walk")
    }


def _leisure_problem():
    """One bounded problem, single leisure leg between two fixed anchors."""
    return [{
        "person_id": 200, "activity_index": 2, "size": 1,
        "purposes": ["leisure"], "modes": ["car", "car"],
        "travel_times": np.array([600.0, 600.0]),
        "origin": np.array([[0.0, 0.0]]),
        "destination": np.array([[1000.0, 1000.0]]),
    }]


def _other_problem():
    """One bounded problem, single "other" leg between two fixed anchors."""
    return [{
        "person_id": 300, "activity_index": 2, "size": 1,
        "purposes": ["other"], "modes": ["car", "car"],
        "travel_times": np.array([600.0, 600.0]),
        "origin": np.array([[0.0, 0.0]]),
        "destination": np.array([[1000.0, 1000.0]]),
    }]


def _bounded_problems_mixed():
    """A small deterministic set of shop/leisure/other bounded problems, used
    for the OFF-path byte-identical check."""
    rng = np.random.RandomState(11)
    problems = []
    for i, purpose in enumerate(["shop", "leisure", "other", "leisure", "other"]):
        problems.append({
            "person_id": 2000 + i,
            "activity_index": int(rng.randint(0, 5)),
            "size": 1,
            "purposes": [purpose],
            "modes": ["car", "car"],
            "travel_times": rng.uniform(120.0, 1200.0, size=2),
            "origin": rng.uniform(0.0, 2000.0, size=(1, 2)),
            "destination": rng.uniform(0.0, 2000.0, size=(1, 2)),
        })
    return problems


# ---------------------------------------------------------------------------
# (d) internal <-> eqasim purpose back-mapping: structural consistency.
# ---------------------------------------------------------------------------


def test_leisure_subtype_activities_match_the_full_leisure_vocabulary():
    """The chainsolver vocabulary must carry EVERY name the widest leisure spec
    can label -- the four W_ZWD groups plus the W_ZWECK-defined
    "leisure_unspecified" group (issue #373, ADR-0115). A name missing here is
    silently dropped by _extract_locations and never counted in subtype_stats."""
    from braunschweig.popsim.purpose_subtype import LEISURE_GROUPS, leisure_spec
    assert set(sc.LEISURE_SUBTYPE_ACTIVITIES) == set(leisure_spec(True, True).group_names)
    assert set(LEISURE_GROUPS) < set(sc.LEISURE_SUBTYPE_ACTIVITIES)


def test_other_subtype_activities_match_errand_groups_plus_escort():
    from braunschweig.popsim.purpose_subtype import OTHER_ERRAND_GROUPS
    assert set(sc.OTHER_SUBTYPE_ACTIVITIES) == set(OTHER_ERRAND_GROUPS) | {"other_escort"}
    assert "other_rest" not in sc.OTHER_SUBTYPE_ACTIVITIES


def test_activity_potential_column_covers_all_subtype_activities():
    for name in sc.LEISURE_SUBTYPE_ACTIVITIES:
        assert sc._ACTIVITY_POTENTIAL_COLUMN[name] == "pot_leisure"
    for name in sc.OTHER_SUBTYPE_ACTIVITIES:
        assert sc._ACTIVITY_POTENTIAL_COLUMN[name] == "pot_other"
    # other_rest is never a chainsolver activity name -> no potential-column entry.
    assert "other_rest" not in sc._ACTIVITY_POTENTIAL_COLUMN


def test_extract_locations_secondary_acts_includes_all_new_subtypes():
    """_extract_locations must not silently drop a subtype-tagged leg."""
    rdf = pd.DataFrame({
        "unique_person_id": ["9#0"] * 6,
        "unique_leg_id": [f"9#0#{i}" for i in range(6)],
        "to_act_type": [
            "leisure_local", "leisure_excursion", "leisure_unspecified",
            "other_errand_short", "other_escort", "other",
        ],
        "to_x": [0.0, 10.0, 20.0, 30.0, 40.0, 50.0],
        "to_y": [0.0, 10.0, 20.0, 30.0, 40.0, 50.0],
        "to_act_identifier": ["L1", "L2", "L3", "L4", "L5", "L6"],
    })
    meta = [{"problem_idx": 0, "person_id": 9, "activity_index": 6, "n_secondary": 6}]
    secondary = gpd.GeoDataFrame(
        {"location_id": ["L1", "L2", "L3", "L4", "L5", "L6"]},
        geometry=[geo.Point(x, x) for x in (0, 10, 20, 30, 40, 50)],
        crs="EPSG:25832",
    )
    df_loc, df_conv = sc._extract_locations(rdf, meta, secondary, crs="EPSG:25832")
    assert list(df_loc["person_id"]) == [9] * 6
    assert "to_act_type" not in df_loc.columns
    assert list(df_conv["valid"]) == [True]


def test_extract_locations_maps_leisure_unspecified_back_to_leisure():
    """A frame of ONLY leisure_unspecified legs must survive intact: the fifth
    subtype is a chainsolver-internal placement activity that maps back to the
    eqasim "leisure" purpose exactly like the other four (issue #373)."""
    rdf = pd.DataFrame({
        "unique_person_id": ["7#0"] * 2,
        "unique_leg_id": ["7#0#0", "7#0#1"],
        "to_act_type": ["leisure_unspecified", "leisure_unspecified"],
        "to_x": [0.0, 10.0],
        "to_y": [0.0, 10.0],
        "to_act_identifier": ["L1", "L2"],
    })
    meta = [{"problem_idx": 0, "person_id": 7, "activity_index": 2, "n_secondary": 2}]
    secondary = gpd.GeoDataFrame(
        {"location_id": ["L1", "L2"]},
        geometry=[geo.Point(x, x) for x in (0, 10)],
        crs="EPSG:25832",
    )
    df_loc, df_conv = sc._extract_locations(rdf, meta, secondary, crs="EPSG:25832")
    assert list(df_loc["person_id"]) == [7, 7]
    assert "to_act_type" not in df_loc.columns
    assert list(df_conv["valid"]) == [True]


# ---------------------------------------------------------------------------
# _inverse_cdf_choice: pure inverse-CDF selection helper.
# ---------------------------------------------------------------------------


def test_inverse_cdf_choice_selects_the_only_positive_group():
    probs = {"a": 0.0, "b": 1.0, "c": 0.0}
    names = ("a", "b", "c")
    for draw in (0.0, 0.3, 0.999):
        assert sc._inverse_cdf_choice(probs, names, draw) == "b"


def test_inverse_cdf_choice_walks_cumulative_boundaries():
    probs = {"a": 0.25, "b": 0.25, "c": 0.5}
    names = ("a", "b", "c")
    assert sc._inverse_cdf_choice(probs, names, 0.1) == "a"
    assert sc._inverse_cdf_choice(probs, names, 0.3) == "b"
    assert sc._inverse_cdf_choice(probs, names, 0.9) == "c"


def test_inverse_cdf_choice_missing_name_defaults_to_zero_probability():
    # A name absent from `probs` is treated as probability 0 (no KeyError).
    probs = {"only": 1.0}
    assert sc._inverse_cdf_choice(probs, ("only", "absent"), 0.5) == "only"


# ---------------------------------------------------------------------------
# (a) leisure legs: group-conditioned distance, excursion draws its own CDF.
# ---------------------------------------------------------------------------


def test_build_plans_df_leisure_decider_tags_leg_and_uses_subtype_distance():
    layered = {
        "leisure_excursion": _single_value_distribution(99000.0),  # distinct value
        "leisure": _single_value_distribution(1000.0),             # aggregate
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _leisure_problem(), layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_excursion",
    )
    rows = df[df["to_act_type"] == "leisure_excursion"]
    assert len(rows) == 1
    # Drawn from the DISTINCT leisure_excursion CDF, not the aggregate leisure one.
    assert rows.iloc[0]["distance_meters"] == 99000.0
    assert stats["leisure_excursion"] == 1
    assert stats["leisure_local"] == 0 and stats["leisure_visit"] == 0 and stats["leisure_activity"] == 0
    assert stats["leisure_distance_layer_fallback"] == 0


def test_build_plans_df_leisure_subtype_distance_layer_fallback_counted():
    # The subtype layer is ABSENT -> distance falls back to the aggregate
    # "leisure" layer; the placement activity still carries the subtype.
    layered = {
        "leisure": _single_value_distribution(1234.0),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _leisure_problem(), layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_visit",
    )
    row = df[df["to_act_type"] == "leisure_visit"].iloc[0]
    assert row["distance_meters"] == 1234.0
    assert stats["leisure_visit"] == 1
    assert stats["leisure_distance_layer_fallback"] == 1


# ---------------------------------------------------------------------------
# (b) other_rest: keeps the plain "other" placement AND distance.
# ---------------------------------------------------------------------------


def test_build_plans_df_other_rest_keeps_aggregate_placement_and_distance():
    layered = {
        "other": _single_value_distribution(4321.0),
        "shop": _flat_distribution(),
        "leisure": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _other_problem(), layered, 2.0, np.random.RandomState(2),
        other_subtype_decider=lambda mode, tt: "other_rest",
    )
    row = df[df["to_act_type"] == "other"].iloc[0]
    assert row["distance_meters"] == 4321.0  # aggregate "other" CDF, unchanged
    assert stats["other_rest"] == 1
    # No subtype activity counters incremented, and no distance-layer fallback
    # (the rest outcome never even attempts the subtype lookup).
    for name in sc.OTHER_SUBTYPE_ACTIVITIES:
        assert stats[name] == 0
    assert stats["other_distance_layer_fallback"] == 0


def test_build_plans_df_other_errand_short_tags_leg_and_uses_subtype_distance():
    layered = {
        "other_errand_short": _single_value_distribution(555.0),
        "other": _single_value_distribution(4321.0),
        "shop": _flat_distribution(),
        "leisure": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _other_problem(), layered, 2.0, np.random.RandomState(2),
        other_subtype_decider=lambda mode, tt: "other_errand_short",
    )
    row = df[df["to_act_type"] == "other_errand_short"].iloc[0]
    assert row["distance_meters"] == 555.0
    assert stats["other_errand_short"] == 1
    assert stats["other_distance_layer_fallback"] == 0


def test_build_plans_df_other_subtype_distance_layer_fallback_counted():
    layered = {
        "other": _single_value_distribution(4321.0),
        "shop": _flat_distribution(),
        "leisure": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _other_problem(), layered, 2.0, np.random.RandomState(2),
        other_subtype_decider=lambda mode, tt: "other_escort",
    )
    row = df[df["to_act_type"] == "other_escort"].iloc[0]
    assert row["distance_meters"] == 4321.0  # fell back to aggregate "other"
    assert stats["other_escort"] == 1
    assert stats["other_distance_layer_fallback"] == 1


# ---------------------------------------------------------------------------
# (c) OFF path: byte-identical when both deciders are None (default).
# ---------------------------------------------------------------------------


def test_build_plans_df_off_path_byte_identical_leisure_and_other_deciders_none():
    problems = _bounded_problems_mixed()
    distributions = _flat_distribution()

    explicit_off_df, explicit_meta, explicit_unbounded, explicit_stats, _desired_by_category = sc._build_plans_df(
        problems, distributions, 2.0, np.random.RandomState(5),
        leisure_subtype_decider=None, other_subtype_decider=None,
    )
    default_df, default_meta, default_unbounded, default_stats, _desired_by_category = sc._build_plans_df(
        problems, distributions, 2.0, np.random.RandomState(5),
    )

    pd.testing.assert_frame_equal(explicit_off_df, default_df)
    assert explicit_meta == default_meta
    assert explicit_unbounded == default_unbounded
    assert explicit_stats == default_stats == {}


def test_build_locations_df_off_path_byte_identical_with_leisure_other_flags_false():
    candidates = gpd.GeoDataFrame(
        {
            "location_id": ["sec_0", "sec_1"],
            "offers_shop": [False, False],
            "offers_leisure": [True, False],
            "offers_other": [False, True],
            "pot_shop": [0.0, 0.0],
            "pot_shop_daily": [0.0, 0.0],
            "pot_shop_non_daily": [0.0, 0.0],
            "pot_leisure": [4.0, 0.0],
            "pot_other": [0.0, 6.0],
        },
        geometry=[geo.Point(0, 0), geo.Point(100, 100)],
        crs="EPSG:25832",
    )
    explicit_off = sc._build_locations_df(
        candidates, with_potentials=True,
        leisure_subtype_split=False, other_subtype_split=False,
    )
    default = sc._build_locations_df(candidates, with_potentials=True)
    pd.testing.assert_frame_equal(explicit_off, default)
    assert explicit_off.loc[0, "activities"] == "leisure"
    assert explicit_off.loc[1, "activities"] == "other"


# ---------------------------------------------------------------------------
# _build_locations_df: leisure/other subtype offer emission (candidate side).
# ---------------------------------------------------------------------------


def _leisure_other_split_candidates():
    return gpd.GeoDataFrame(
        {
            "location_id": ["sec_0", "sec_1"],
            "offers_shop": [False, False],
            "offers_leisure": [True, False],
            "offers_other": [False, True],
            "pot_shop": [0.0, 0.0],
            "pot_shop_daily": [0.0, 0.0],
            "pot_shop_non_daily": [0.0, 0.0],
            "pot_leisure": [4.0, 0.0],
            "pot_other": [0.0, 6.0],
        },
        geometry=[geo.Point(0, 0), geo.Point(50, 50)],
        crs="EPSG:25832",
    )


def test_build_locations_df_leisure_subtype_split_emits_every_subtype_activity():
    out = sc._build_locations_df(
        _leisure_other_split_candidates(), with_potentials=True,
        leisure_subtype_split=True,
    )
    assert out.loc[0, "activities"] == (
        "leisure_local; leisure_visit; leisure_activity; leisure_excursion; "
        "leisure_unspecified"
    )
    # All five subtypes share the SAME pot_leisure value (no per-subtype
    # potential yet) -- this is also a regression check for the duplicate
    # "pot_leisure" column selection bug (see _build_locations_df docstring).
    assert out.loc[0, "potentials"] == "4.0; 4.0; 4.0; 4.0; 4.0"
    # sec_1 offers only "other" (unaffected by leisure_subtype_split).
    assert out.loc[1, "activities"] == "other"


def test_build_locations_df_other_subtype_split_emits_subtypes_plus_aggregate():
    out = sc._build_locations_df(
        _leisure_other_split_candidates(), with_potentials=True,
        other_subtype_split=True,
    )
    # sec_0 offers only leisure (unaffected).
    assert out.loc[0, "activities"] == "leisure"
    # sec_1: three subtypes PLUS the aggregate "other" (kept for other_rest).
    assert out.loc[1, "activities"] == "other_errand_short; other_errand_long; other_escort; other"
    assert out.loc[1, "potentials"] == "6.0; 6.0; 6.0; 6.0"


def test_build_locations_df_leisure_and_other_split_together():
    out = sc._build_locations_df(
        _leisure_other_split_candidates(), with_potentials=True,
        leisure_subtype_split=True, other_subtype_split=True,
    )
    assert out.loc[0, "activities"] == (
        "leisure_local; leisure_visit; leisure_activity; leisure_excursion; "
        "leisure_unspecified"
    )
    assert out.loc[1, "activities"] == "other_errand_short; other_errand_long; other_escort; other"


def test_build_locations_df_leisure_split_requires_potentials():
    with pytest.raises(ValueError, match="requires with_potentials"):
        sc._build_locations_df(
            _leisure_other_split_candidates(), with_potentials=False,
            leisure_subtype_split=True,
        )


def test_build_locations_df_other_split_requires_potentials():
    with pytest.raises(ValueError, match="requires with_potentials"):
        sc._build_locations_df(
            _leisure_other_split_candidates(), with_potentials=False,
            other_subtype_split=True,
        )


# ---------------------------------------------------------------------------
# carla smoke: the internal leisure/other subtype activities must be
# accepted and placed by the real chainsolvers carla solver (no KeyError on
# an unknown activity name; validates the offer_specs wiring end-to-end).
# ---------------------------------------------------------------------------


def test_carla_accepts_leisure_subtype_activities_smoke():
    cs = pytest.importorskip("chainsolvers")
    candidates = gpd.GeoDataFrame(
        {
            "location_id": ["sec_0", "sec_1"],
            "offers_shop": [False, False],
            "offers_leisure": [True, True],
            "offers_other": [False, False],
            "pot_shop": [0.0, 0.0],
            "pot_shop_daily": [0.0, 0.0],
            "pot_shop_non_daily": [0.0, 0.0],
            "pot_leisure": [4.0, 4.0],
            "pot_other": [0.0, 0.0],
        },
        geometry=[geo.Point(0, 0), geo.Point(100, 100)],
        crs="EPSG:25832",
    )
    locations_df = sc._build_locations_df(
        candidates, with_potentials=True, leisure_subtype_split=True)
    layered = {
        "leisure_excursion": _flat_distribution(),
        "leisure": _flat_distribution(),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    plans_df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _leisure_problem(), layered, 2.0, np.random.RandomState(3),
        leisure_subtype_decider=lambda mode, tt: "leisure_excursion",
    )
    plans_for_cs = plans_df.drop(columns=["_leg_index", "_problem_idx"])
    ctx = cs.setup(locations_df=locations_df, solver="carla", rng_seed=7)
    res_df, _seg, _v = cs.solve(ctx=ctx, plans_df=plans_for_cs)
    placed = res_df[res_df["to_act_type"] == "leisure_excursion"]
    assert len(placed) == 1


def test_carla_accepts_other_subtype_activities_smoke():
    cs = pytest.importorskip("chainsolvers")
    candidates = gpd.GeoDataFrame(
        {
            "location_id": ["sec_0", "sec_1"],
            "offers_shop": [False, False],
            "offers_leisure": [False, False],
            "offers_other": [True, True],
            "pot_shop": [0.0, 0.0],
            "pot_shop_daily": [0.0, 0.0],
            "pot_shop_non_daily": [0.0, 0.0],
            "pot_leisure": [0.0, 0.0],
            "pot_other": [6.0, 6.0],
        },
        geometry=[geo.Point(0, 0), geo.Point(100, 100)],
        crs="EPSG:25832",
    )
    locations_df = sc._build_locations_df(
        candidates, with_potentials=True, other_subtype_split=True)
    layered = {
        "other_escort": _flat_distribution(),
        "other": _flat_distribution(),
        "shop": _flat_distribution(),
        "leisure": _flat_distribution(),
    }
    plans_df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _other_problem(), layered, 2.0, np.random.RandomState(4),
        other_subtype_decider=lambda mode, tt: "other_escort",
    )
    plans_for_cs = plans_df.drop(columns=["_leg_index", "_problem_idx"])
    ctx = cs.setup(locations_df=locations_df, solver="carla", rng_seed=8)
    res_df, _seg, _v = cs.solve(ctx=ctx, plans_df=plans_for_cs)
    placed = res_df[res_df["to_act_type"] == "other_escort"]
    assert len(placed) == 1


# ---------------------------------------------------------------------------
# configure(): new flags declared, mid_dir required only when needed.
# ---------------------------------------------------------------------------


class _FakeContext:
    def __init__(self, overrides=None):
        self.overrides = overrides or {}
        self.registered = {}
        self.staged = []

    def config(self, key, default=None, volatile=False):
        # Mirror real synpp semantics: a key's value is resolved ONCE (from an
        # override or the first-seen default) and stays fixed for subsequent
        # re-reads of the same key without a default -- exactly how
        # configure() re-reads "secondary_shop_daily_split" after declaring it.
        if key in self.registered:
            return self.registered[key]
        value = self.overrides.get(key, default)
        self.registered[key] = value
        return value

    def stage(self, name, *a, **k):
        self.staged.append(name)
        return None


def test_configure_declares_leisure_and_other_flags_default_false():
    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered["secondary_leisure_subtype_split"] is False
    assert ctx.registered["secondary_other_subtype_split"] is False


def test_configure_does_not_require_mid_dir_when_all_flags_off():
    ctx = _FakeContext()
    sc.configure(ctx)
    assert "braunschweig.population.popsim.mid_dir" not in ctx.registered


def test_configure_requires_mid_dir_when_leisure_subtype_split_on():
    ctx = _FakeContext({"secondary_leisure_subtype_split": True})
    sc.configure(ctx)
    assert "braunschweig.population.popsim.mid_dir" in ctx.registered


def test_configure_requires_mid_dir_when_other_subtype_split_on():
    ctx = _FakeContext({"secondary_other_subtype_split": True})
    sc.configure(ctx)
    assert "braunschweig.population.popsim.mid_dir" in ctx.registered


def test_configure_declares_codeplan_sentinels_default_true():
    # Issue #242 Task 5: declared UNCONDITIONALLY, default True (project rule:
    # new features default on).
    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered["purpose_subtype_codeplan_sentinels"] is True


def test_purpose_subtype_codeplan_sentinels_default_agrees_across_its_two_homes():
    """The key/default lives ONCE in config_keys
    (KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS / DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS);
    this stage's configure() and braunschweig.popsim.distance_distributions.configure()
    both import and declare it with that SAME constant (issue #242 Task 5 fix round 1,
    plan Global Constraint "config keys ... single home") -- mirrors
    tests/test_popsim_trips.py::test_passive_pair_gap_default_agrees_across_its_three_homes
    for the analogous passive-pair-gap key. Pin that BOTH configure() calls actually
    resolve to the imported constant (key string AND default value), not a re-typed
    literal that only happens to match today."""
    from braunschweig.popsim import distance_distributions
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS, KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
    )

    chainsolvers_ctx = _FakeContext()
    sc.configure(chainsolvers_ctx)
    distance_ctx = _FakeContext()
    distance_distributions.configure(distance_ctx)

    assert chainsolvers_ctx.registered[KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS] == \
        DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS
    assert distance_ctx.registered[KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS] == \
        DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS
    assert chainsolvers_ctx.registered[KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS] == \
        distance_ctx.registered[KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS]


# ---------------------------------------------------------------------------
# Decider construction: synthetic (non-MiD-file) Wege frames via a
# monkeypatched braunschweig.popsim.mid.donor.load_mid_wege, mirroring the synthetic
# Wege builder in tests/test_distance_distributions_subtypes.py. Never touches
# real MiD data (local-only, not committed).
# ---------------------------------------------------------------------------


def _add_rows(rows, row_id_start, *, w_zweck, w_zwd, wegkm, n=15, kernwo=2, w_rbw=0,
              hvm_imp=4):
    """Append n synthetic Wege rows; return the next row id.

    ``kernwo`` / ``w_rbw`` carry the two columns the weekday diary universe reads
    (``braunschweig.popsim.trips.weekday_diary_leg_mask``, issue #373 / ADR-0116); the
    defaults put every row INSIDE that universe, so a fixture that does not mention them
    estimates the same table whether ``secondary_mid_weekday_legs_only`` is on or off.
    ``hvm_imp`` is the MiD main mode (``trips.MODE_BY_HVM``); the default 4 is car.
    """
    row_id = row_id_start
    for _ in range(n):
        rows.append({
            "H_ID": row_id, "P_ID": 0, "W_ID": 0,
            "W_ZWECK": w_zweck, "W_ZWD": w_zwd,
            "hvm_imp": hvm_imp,
            "wegkm_imp": wegkm,
            "W_SZS": 8, "W_SZM": 0, "W_AZS": 8, "W_AZM": 10,
            "W_GEW": 1.0,
            "kernwo": kernwo, "W_RBW": w_rbw,
        })
        row_id += 1
    return row_id


def _decider_context(overrides, monkeypatch, wege_df):
    from braunschweig.popsim.mid import donor as mid_donor
    monkeypatch.setattr(mid_donor, "load_mid_wege", lambda mid_dir: wege_df)
    base = {
        "secondary_distance_min_obs": 30,
        "braunschweig.population.popsim.mid_dir": "unused_dummy_dir",
    }
    base.update(overrides)
    return _FakeContext(base)


def test_build_leisure_subtype_decider_returns_none_when_off():
    ctx = _FakeContext({"secondary_leisure_subtype_split": False})
    assert sc._build_leisure_subtype_decider(ctx, 1) is None


def test_build_other_subtype_decider_returns_none_when_off():
    ctx = _FakeContext({"secondary_other_subtype_split": False})
    assert sc._build_other_subtype_decider(ctx, 1) is None


def test_build_leisure_subtype_decider_deterministic_single_group(monkeypatch):
    # All leisure (W_ZWECK=7) rows are W_ZWD=708 -> leisure_excursion marginal
    # is 1.0, every other group is 0.0 -> the decider is fully deterministic
    # regardless of the random draw.
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=708, wegkm=80.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    for tt in (100.0, 500.0, 900.0, 2000.0):
        assert decide("car", tt) == "leisure_excursion"


def test_build_leisure_subtype_decider_reproducible_across_builds(monkeypatch, capsys):
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=706, wegkm=5.0, n=20)   # leisure_local
    _add_rows(rows, 100, w_zweck=7, w_zwd=701, wegkm=19.0, n=20)  # leisure_visit
    _add_rows(rows, 200, w_zweck=7, w_zwd=702, wegkm=15.0, n=20)  # leisure_activity
    _add_rows(rows, 300, w_zweck=7, w_zwd=708, wegkm=80.0, n=20)  # leisure_excursion
    wege = pd.DataFrame(rows)
    ctx1 = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)
    ctx2 = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)

    decide1 = sc._build_leisure_subtype_decider(ctx1, random_seed=42)
    decide2 = sc._build_leisure_subtype_decider(ctx2, random_seed=42)

    calls = [("car", float(t)) for t in range(100, 2000, 137)]
    seq1 = [decide1(mode, tt) for mode, tt in calls]
    seq2 = [decide2(mode, tt) for mode, tt in calls]
    assert seq1 == seq2
    # Every outcome must be one of the declared leisure groups.
    assert set(seq1) <= set(sc.LEISURE_SUBTYPE_ACTIVITIES)

    out = capsys.readouterr().out
    assert "leisure subtype: marginal shares" in out


def test_build_other_subtype_decider_deterministic_errand_short_only(monkeypatch):
    # All "other" rows are errand (W_ZWECK=5) with W_ZWD=601 (errand_short) ->
    # coarse marginal errand=1.0 (escort=rest=0.0), errand marginal
    # other_errand_short=1.0 -> composed probability other_errand_short=1.0,
    # fully deterministic regardless of the random draw.
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=601, wegkm=6.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_other_subtype_split": True}, monkeypatch, wege)

    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    for tt in (100.0, 500.0, 900.0, 2000.0):
        assert decide("car", tt) == "other_errand_short"


def test_build_other_subtype_decider_reproducible_across_builds(monkeypatch, capsys):
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=601, wegkm=6.0, n=15)     # errand_short
    _add_rows(rows, 100, w_zweck=5, w_zwd=603, wegkm=12.0, n=15)  # errand_long
    _add_rows(rows, 200, w_zweck=6, w_zwd=7704, wegkm=3.0, n=15)  # escort (W_ZWD irrelevant)
    _add_rows(rows, 300, w_zweck=10, w_zwd=999, wegkm=2.0, n=15)  # rest
    wege = pd.DataFrame(rows)
    ctx1 = _decider_context({"secondary_other_subtype_split": True}, monkeypatch, wege)
    ctx2 = _decider_context({"secondary_other_subtype_split": True}, monkeypatch, wege)

    decide1 = sc._build_other_subtype_decider(ctx1, random_seed=42)
    decide2 = sc._build_other_subtype_decider(ctx2, random_seed=42)

    calls = [("car", float(t)) for t in range(100, 2000, 137)]
    seq1 = [decide1(mode, tt) for mode, tt in calls]
    seq2 = [decide2(mode, tt) for mode, tt in calls]
    assert seq1 == seq2
    assert set(seq1) <= (set(sc.OTHER_SUBTYPE_ACTIVITIES) | {"other_rest"})

    out = capsys.readouterr().out
    assert "other subtype: coarse marginal shares" in out
    assert "errand marginal shares" in out


# ---------------------------------------------------------------------------
# Issue #242 Task 5: purpose_subtype_codeplan_sentinels threaded into both
# deciders. 799 ("Freizeit k.A.") and 699 ("Erledigung k.A.") are NO-DETAIL
# codes; OFF (default False at the code level; True in configure()) keeps
# counting them as genuine group members (today's behaviour), ON excludes them
# from ESTIMATION entirely.
# ---------------------------------------------------------------------------


def test_build_leisure_subtype_decider_codeplan_sentinels_off_labels_799_as_activity(monkeypatch):
    # Every leisure leg carries ONLY the NO-DETAIL code 799; with the flag OFF
    # it is still a leisure_activity group member (marginal = 1.0), so the
    # decider is fully deterministic -- exactly the pre-Task-5 behaviour.
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=799, wegkm=15.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_leisure_subtype_split": True, "purpose_subtype_codeplan_sentinels": False},
        monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    for tt in (100.0, 500.0, 900.0):
        assert decide("car", tt) == "leisure_activity"


def test_build_leisure_subtype_decider_codeplan_sentinels_on_excludes_799(monkeypatch):
    # Same fixture, flag ON: 799 is excluded from every group -> zero labelled
    # leisure legs remain -> estimate_group_probabilities raises loudly
    # (CLAUDE.md: no invented reference values / no silent empty-marginal
    # fallback) instead of building a decider from zero observations.
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=799, wegkm=15.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_leisure_subtype_split": True, "purpose_subtype_codeplan_sentinels": True},
        monkeypatch, wege)

    with pytest.raises(ValueError, match="no legs with a known"):
        sc._build_leisure_subtype_decider(ctx, random_seed=1)


def test_build_leisure_subtype_decider_flag_omitted_defaults_to_off_path(monkeypatch):
    # A test double that never sets purpose_subtype_codeplan_sentinels (the
    # _FakeContext default is None -> bool(None) is False) must reproduce the
    # explicit-OFF behaviour above.
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=799, wegkm=15.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert decide("car", 100.0) == "leisure_activity"


def test_build_other_subtype_decider_codeplan_sentinels_off_labels_699_as_long(monkeypatch):
    # Every errand leg carries ONLY the NO-DETAIL code 699; OFF keeps it a
    # other_errand_long group member (errand marginal other_errand_long=1.0),
    # so composed with the coarse errand=1.0 share the decider is deterministic.
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=699, wegkm=12.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_other_subtype_split": True, "purpose_subtype_codeplan_sentinels": False},
        monkeypatch, wege)

    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    for tt in (100.0, 500.0, 900.0):
        assert decide("car", tt) == "other_errand_long"


def test_build_other_subtype_decider_codeplan_sentinels_on_excludes_699(monkeypatch):
    # Same fixture, flag ON: 699 is excluded from other_errand_long -> Stage 2
    # (the W_ZWD-based short/long split, estimated on W_ZWECK=5 legs only) has
    # zero labelled legs -> estimate_group_probabilities raises loudly.
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=699, wegkm=12.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_other_subtype_split": True, "purpose_subtype_codeplan_sentinels": True},
        monkeypatch, wege)

    with pytest.raises(ValueError, match="no legs with a known"):
        sc._build_other_subtype_decider(ctx, random_seed=1)


def test_build_other_subtype_decider_flag_omitted_defaults_to_off_path(monkeypatch):
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=699, wegkm=12.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_other_subtype_split": True}, monkeypatch, wege)

    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert decide("car", 100.0) == "other_errand_long"


# ---------------------------------------------------------------------------
# Task 5, issue #127: residential pot_visit placement for leisure_visit legs.
#
# (a) flag ON -> leisure_visit targets rows with pot_visit > 0 only.
# (b) flag ON + residential source absent -> ValueError mentioning the flag.
# (c) flag OFF -> locations frame byte-identical to the Task-4 state.
# (d) growth-guard WARN fires above VISIT_CANDIDATE_WARN_FACTOR.
# ---------------------------------------------------------------------------


def _residential_buildings(n=2, weight=9.0, start_id=0):
    return gpd.GeoDataFrame(
        {
            "building_id": list(range(start_id, start_id + n)),
            "weight": [weight] * n,
            "commune_id": ["03101000"] * n,
            "iris_id": ["03101000"] * n,
        },
        geometry=[geo.Point(10.0 * i, 10.0 * i) for i in range(n)],
        crs="EPSG:25832",
    )


def test_append_residential_visit_candidates_adds_pot_visit_rows(capsys):
    candidates = _leisure_other_split_candidates()
    residential = _residential_buildings(n=1, weight=9.0, start_id=5)

    out = sc.append_residential_visit_candidates(candidates, residential)

    assert len(out) == len(candidates) + 1
    # Pre-existing rows: offers_visit / pot_visit added with neutral defaults.
    assert list(out.loc[[0, 1], "offers_visit"]) == [False, False]
    assert list(out.loc[[0, 1], "pot_visit"]) == [0.0, 0.0]
    # The appended residential row offers ONLY "visit", with pot_visit = weight,
    # and 0.0/False for every other purpose.
    res_row = out.iloc[-1]
    assert res_row["location_id"] == "sec_res_5"
    assert bool(res_row["offers_visit"]) is True
    assert float(res_row["pot_visit"]) == 9.0
    for col in ("offers_shop", "offers_leisure", "offers_other"):
        assert bool(res_row[col]) is False
    for col in ("pot_shop", "pot_shop_daily", "pot_shop_non_daily", "pot_leisure", "pot_other"):
        assert float(res_row[col]) == 0.0

    out_log = capsys.readouterr().out
    assert "leisure_visit_building_potential" in out_log


def test_append_residential_visit_candidates_missing_column_raises():
    candidates = _leisure_other_split_candidates()
    residential = _residential_buildings(n=1).drop(columns=["weight"])
    with pytest.raises(ValueError, match="leisure_visit_building_potential"):
        sc.append_residential_visit_candidates(candidates, residential)


def test_append_residential_visit_candidates_growth_guard_warns(capsys):
    # 2 base candidates + 10 residential rows -> 12 total, growth x6.0 > 3.0.
    candidates = _leisure_other_split_candidates()
    residential = _residential_buildings(n=10, weight=5.0)

    sc.append_residential_visit_candidates(candidates, residential)

    out = capsys.readouterr().out
    assert "WARNING" in out
    assert "VISIT_CANDIDATE_WARN_FACTOR" in out


def test_append_residential_visit_candidates_below_threshold_no_warning(capsys):
    # 2 base candidates + 1 residential row -> 3 total, growth x1.5 < 3.0.
    candidates = _leisure_other_split_candidates()
    residential = _residential_buildings(n=1, weight=5.0)

    sc.append_residential_visit_candidates(candidates, residential)

    out = capsys.readouterr().out
    assert "WARNING" not in out


def _post_append_visit_candidates():
    """Three-row candidate frame mimicking the output of
    ``append_residential_visit_candidates``: sec_0 offers leisure (pot_leisure),
    sec_1 offers other (pot_other), sec_res_2 offers ONLY visit (pot_visit)."""
    base = _leisure_other_split_candidates()
    base["offers_visit"] = [False, False]
    base["pot_visit"] = [0.0, 0.0]
    residential_row = gpd.GeoDataFrame(
        {
            "location_id": ["sec_res_2"],
            "offers_shop": [False],
            "offers_leisure": [False],
            "offers_other": [False],
            "offers_visit": [True],
            "pot_shop": [0.0],
            "pot_shop_daily": [0.0],
            "pot_shop_non_daily": [0.0],
            "pot_leisure": [0.0],
            "pot_other": [0.0],
            "pot_visit": [9.0],
        },
        geometry=[geo.Point(25, 25)],
        crs="EPSG:25832",
    )
    return gpd.GeoDataFrame(pd.concat([base, residential_row], ignore_index=True), crs=base.crs)


def test_build_locations_df_leisure_visit_building_potential_targets_pot_visit_rows_only():
    out = sc._build_locations_df(
        _post_append_visit_candidates(), with_potentials=True,
        leisure_subtype_split=True, leisure_visit_building_potential=True,
    )
    # sec_0: leisure_visit dropped (offers_visit is False there); the other
    # leisure groups are unaffected (still keyed on offers_leisure).
    assert out.loc[0, "activities"] == (
        "leisure_local; leisure_activity; leisure_excursion; leisure_unspecified"
    )
    assert out.loc[0, "potentials"] == "4.0; 4.0; 4.0; 4.0"
    # sec_1: unaffected ("other" only).
    assert out.loc[1, "activities"] == "other"
    # sec_res_2: the ONLY row offering leisure_visit, at its pot_visit value.
    assert out.loc[2, "activities"] == "leisure_visit"
    assert out.loc[2, "potentials"] == "9.0"


def test_build_locations_df_leisure_visit_building_potential_requires_leisure_split():
    with pytest.raises(ValueError, match="leisure_visit_building_potential"):
        sc._build_locations_df(
            _post_append_visit_candidates(), with_potentials=True,
            leisure_subtype_split=False, leisure_visit_building_potential=True,
        )


def test_build_locations_df_leisure_visit_building_potential_requires_pot_visit_column():
    # Candidates WITHOUT the pot_visit column (residential source absent) ->
    # fail-fast ValueError naming the flag, no silent fallback to pot_leisure.
    with pytest.raises(ValueError, match="leisure_visit_building_potential"):
        sc._build_locations_df(
            _leisure_other_split_candidates(), with_potentials=True,
            leisure_subtype_split=True, leisure_visit_building_potential=True,
        )


def test_build_locations_df_leisure_visit_building_potential_off_byte_identical():
    candidates = _leisure_other_split_candidates()
    explicit_off = sc._build_locations_df(
        candidates, with_potentials=True, leisure_subtype_split=True,
        leisure_visit_building_potential=False,
    )
    default = sc._build_locations_df(
        candidates, with_potentials=True, leisure_subtype_split=True,
    )
    pd.testing.assert_frame_equal(explicit_off, default)
    # Task-4 behaviour preserved: leisure_visit still shares pot_leisure.
    assert explicit_off.loc[0, "activities"] == (
        "leisure_local; leisure_visit; leisure_activity; leisure_excursion; "
        "leisure_unspecified"
    )
    assert explicit_off.loc[0, "potentials"] == "4.0; 4.0; 4.0; 4.0; 4.0"


def test_visit_column_constants():
    assert sc.VISIT_OFFER_COLUMN == "offers_visit"
    assert sc.VISIT_POTENTIAL_COLUMN == "pot_visit"
    assert sc.VISIT_CANDIDATE_WARN_FACTOR == 3.0


def test_configure_declares_leisure_visit_building_potential_default_false():
    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered["leisure_visit_building_potential"] is False
    assert "braunschweig.data.buildings" not in ctx.staged


def test_configure_does_not_stage_buildings_when_leisure_visit_building_potential_on():
    # Ownership moved (commit ce85d5e): the residential candidate rows are
    # appended by the shared braunschweig.synthesis.locations.secondary_candidates
    # stage, which owns the braunschweig.data.buildings dependency (its
    # configure() stages it when the flag is ON -- covered in
    # tests/test_secondary_candidates_stage.py). The chainsolvers stage itself
    # only reads the flag for its fail-fast guards and must NOT re-stage the
    # buildings dependency.
    ctx = _FakeContext({"leisure_visit_building_potential": True})
    sc.configure(ctx)
    assert "braunschweig.data.buildings" not in ctx.staged
    # The shared candidate stage itself is staged under the
    # secondary_building_potentials flag (the candidate-set owner), covered by
    # its own tests; nothing more to assert here.


# ---------------------------------------------------------------------------
# Excursion boundary-clip transparency (issue #127, Task 6).
#
# TDD: written BEFORE the implementation. Covers the three pure helpers wired
# into solve_secondary_locations (_excursion_desired_distances_and_anchors_m,
# _candidate_reach_ceiling_m, _excursion_boundary_clip_summary) with
# hand-built, synthetic data only -- no MiD/ALKIS data. Together they
# reproduce, outside the full stage context, exactly what the production
# wiring computes.
# ---------------------------------------------------------------------------


def test_excursion_desired_distances_and_anchors_extracts_only_excursion_legs():
    layered = {
        "leisure_excursion": _single_value_distribution(77_000.0),
        "leisure": _single_value_distribution(1_000.0),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    problems = _leisure_problem()  # origin=(0,0), destination=(1000,1000)
    plans_df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        problems, layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_excursion",
    )
    desired_m, anchors_xy = sc._excursion_desired_distances_and_anchors_m(plans_df, problems)
    assert desired_m.tolist() == [77_000.0]
    assert anchors_xy.shape == (1, 2)
    # The anchor is the problem's fixed origin (0, 0), not the destination.
    assert anchors_xy[0].tolist() == [0.0, 0.0]


def test_excursion_desired_distances_and_anchors_empty_when_no_excursion_legs():
    layered = {
        "leisure": _single_value_distribution(1_000.0),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    problems = _leisure_problem()
    plans_df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        problems, layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_local",
    )
    desired_m, anchors_xy = sc._excursion_desired_distances_and_anchors_m(plans_df, problems)
    assert desired_m.shape == (0,)
    assert anchors_xy.shape == (0, 2)


def test_excursion_desired_distances_and_anchors_empty_plans_df():
    empty = pd.DataFrame.from_records([])
    desired_m, anchors_xy = sc._excursion_desired_distances_and_anchors_m(empty, [])
    assert desired_m.shape == (0,)
    assert anchors_xy.shape == (0, 2)


def test_candidate_reach_ceiling_matches_hand_computed_max_distance():
    # One anchor at the origin, three candidates at known distances (3-4-5
    # triangle + a farther point) -> the ceiling is the max, 100.0.
    anchors_xy = np.array([[0.0, 0.0]])
    candidate_xy = np.array([[3.0, 4.0], [6.0, 8.0], [60.0, 80.0]])  # dist 5, 10, 100
    ceilings = sc._candidate_reach_ceiling_m(anchors_xy, candidate_xy)
    assert ceilings.shape == (1,)
    assert ceilings[0] == pytest.approx(100.0)


def test_candidate_reach_ceiling_per_anchor_independent():
    anchors_xy = np.array([[0.0, 0.0], [100.0, 0.0]])
    candidate_xy = np.array([[10.0, 0.0], [90.0, 0.0]])
    ceilings = sc._candidate_reach_ceiling_m(anchors_xy, candidate_xy)
    # Anchor 0 (x=0): farthest candidate is x=90 -> distance 90.
    # Anchor 1 (x=100): farthest candidate is x=10 -> distance 90.
    assert ceilings.tolist() == pytest.approx([90.0, 90.0])


def test_candidate_reach_ceiling_empty_candidates_raises():
    with pytest.raises(ValueError, match="empty"):
        sc._candidate_reach_ceiling_m(np.array([[0.0, 0.0]]), np.empty((0, 2)))


def test_excursion_boundary_clip_summary_zero_total():
    message = sc._excursion_boundary_clip_summary(0, 0)
    assert "0 bounded 'leisure_excursion' legs" in message
    assert "WARNING" not in message


def test_excursion_boundary_clip_summary_below_warning_threshold():
    message = sc._excursion_boundary_clip_summary(1, 10)
    assert "1/10" in message
    assert "(10.0%)" in message
    assert "WARNING" not in message


def test_excursion_boundary_clip_summary_at_or_above_warning_threshold():
    message = sc._excursion_boundary_clip_summary(6, 10, warning_share=0.5)
    assert "WARNING: " in message
    assert "6/10" in message
    assert "(60.0%)" in message


def test_excursion_boundary_clip_summary_all_clipped_is_100_percent():
    message = sc._excursion_boundary_clip_summary(5, 5)
    assert "5/5" in message
    assert "(100.0%)" in message
    assert "WARNING: " in message


def test_excursion_boundary_clip_end_to_end_on_synthetic_scenario():
    """Assembles the three helpers exactly as solve_secondary_locations does,
    on a small synthetic scenario with a known, hand-computable clip share."""
    layered = {
        "leisure_excursion": _flat_distribution(),
        "leisure": _flat_distribution(),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    # Two bounded excursion problems, both anchored at the origin. Desired
    # distances are drawn from _flat_distribution's values (800/1000/1200/1500 m).
    problems = [
        {
            "person_id": 1, "activity_index": 1, "size": 1,
            "purposes": ["leisure"], "modes": ["car", "car"],
            "travel_times": np.array([600.0, 600.0]),
            "origin": np.array([[0.0, 0.0]]),
            "destination": np.array([[10.0, 10.0]]),
        },
        {
            "person_id": 2, "activity_index": 1, "size": 1,
            "purposes": ["leisure"], "modes": ["car", "car"],
            "travel_times": np.array([600.0, 600.0]),
            "origin": np.array([[0.0, 0.0]]),
            "destination": np.array([[10.0, 10.0]]),
        },
    ]
    plans_df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        problems, layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_excursion",
    )
    desired_m, anchors_xy = sc._excursion_desired_distances_and_anchors_m(plans_df, problems)
    assert desired_m.shape == (2,)
    # A single candidate only 500 m away from the anchor -- every desired
    # distance (>= 800 m, see _flat_distribution) exceeds this ceiling, so
    # both legs must clip.
    candidate_xy = np.array([[500.0, 0.0]])
    ceilings = sc._candidate_reach_ceiling_m(anchors_xy, candidate_xy)
    from braunschweig.calibration.secondary_measurement import boundary_clip_share
    share, n_clipped, n_total = boundary_clip_share(desired_m, ceilings)
    assert n_total == 2
    assert n_clipped == 2
    assert share == pytest.approx(1.0)
    message = sc._excursion_boundary_clip_summary(n_clipped, n_total)
    assert "2/2" in message and "WARNING: " in message


# ---------------------------------------------------------------------------
# Issue #373 / ADR-0115: leisure_unspecified, the fifth leisure subtype.
#
# MiD W_ZWECK 10 legs are leisure under w_zweck_10_as_leisure but carry no
# leisure W_ZWD detail code, so the four-group decider could only impute one of
# the W_ZWD groups onto them. leisure_unspecified_subtype makes them their own
# group with their own distance layer; the flag REQUIRES the fold (both
# configure() calls raise otherwise).
# ---------------------------------------------------------------------------


def test_leisure_unspecified_leg_draws_from_its_own_distance_layer():
    layered = {
        "leisure_unspecified": _single_value_distribution(77000.0),  # distinct value
        "leisure": _single_value_distribution(1000.0),               # aggregate
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    df, meta, unbounded, stats, _desired_by_category = sc._build_plans_df(
        _leisure_problem(), layered, 2.0, np.random.RandomState(1),
        leisure_subtype_decider=lambda mode, tt: "leisure_unspecified",
    )
    rows = df[df["to_act_type"] == "leisure_unspecified"]
    assert len(rows) == 1
    # Drawn from the DISTINCT leisure_unspecified CDF, not the aggregate one.
    assert rows.iloc[0]["distance_meters"] == 77000.0
    assert stats["leisure_unspecified"] == 1
    assert stats["leisure_distance_layer_fallback"] == 0


def test_leisure_decider_returns_the_fifth_group_when_the_flag_is_on(monkeypatch):
    # Every leisure leg is a W_ZWECK-10 leg (W_ZWD 2202 is the design sentinel
    # such legs carry) -> the leisure_unspecified marginal is 1.0 and the
    # decider is deterministic regardless of the draw.
    rows = []
    _add_rows(rows, 0, w_zweck=10, w_zwd=2202, wegkm=3.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_leisure_subtype_split": True, "leisure_unspecified_subtype": True},
        monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    for tt in (100.0, 500.0, 900.0, 2000.0):
        assert decide("car", tt) == "leisure_unspecified"


def test_leisure_decider_ignores_code_10_legs_when_the_flag_is_off(monkeypatch):
    # Same code-10 legs plus ordinary W_ZWD-708 excursion legs. With the flag
    # OFF the spec's W_ZWECK universe is {7} only, so the code-10 legs are not
    # part of the estimation at all and leisure_excursion keeps a 1.0 marginal.
    rows = []
    _add_rows(rows, 0, w_zweck=10, w_zwd=2202, wegkm=3.0, n=40)
    _add_rows(rows, 100, w_zweck=7, w_zwd=708, wegkm=80.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_leisure_subtype_split": True, "leisure_unspecified_subtype": False},
        monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    for tt in (100.0, 500.0, 900.0, 2000.0):
        assert decide("car", tt) == "leisure_excursion"


def test_leisure_decider_log_line_names_both_spec_flags(monkeypatch, capsys):
    rows = []
    _add_rows(rows, 0, w_zweck=10, w_zwd=2202, wegkm=3.0, n=40)
    wege = pd.DataFrame(rows)
    ctx = _decider_context(
        {"secondary_leisure_subtype_split": True, "leisure_unspecified_subtype": True},
        monkeypatch, wege)

    sc._build_leisure_subtype_decider(ctx, random_seed=1)
    out = capsys.readouterr().out
    assert "leisure subtype: marginal shares" in out
    assert "codeplan no-detail sentinels: off" in out
    assert "unspecified subtype: on" in out


def test_leisure_decider_raises_on_an_unknown_w_zwd_code(monkeypatch):
    """Final review M-4 (ruling R14): the decider runs
    ``purpose_subtype.code_coverage_guard`` on the prepared frame before estimating.

    A W_ZWD code the leisure spec knows neither as a group member nor as a sentinel would
    otherwise be dropped into the unlabelled share -- the estimated mix would silently rest on
    fewer legs than the data has, and the labelled-share log line is the only trace. The guard
    turns that into a stage-time error naming the code."""
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=706, wegkm=5.0, n=40)    # leisure_local, a known code
    _add_rows(rows, 100, w_zweck=7, w_zwd=123, wegkm=5.0, n=5)   # neither a group nor a sentinel
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)

    with pytest.raises(ValueError, match="123"):
        sc._build_leisure_subtype_decider(ctx, random_seed=1)


def test_leisure_decider_builds_when_every_leisure_code_is_covered(monkeypatch):
    """The other side of the guard: a frame whose leisure W_ZWD codes are all group members or
    sentinels (2202 is a design sentinel of every leisure spec) still builds a decider."""
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=706, wegkm=5.0, n=40)     # leisure_local
    _add_rows(rows, 100, w_zweck=7, w_zwd=2202, wegkm=5.0, n=5)   # sentinel, unlabelled by design
    wege = pd.DataFrame(rows)
    ctx = _decider_context({"secondary_leisure_subtype_split": True}, monkeypatch, wege)

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert decide("car", 600.0) == "leisure_local"


def test_configure_declares_leisure_unspecified_subtype_default_true():
    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered["leisure_unspecified_subtype"] is True


def test_leisure_unspecified_subtype_default_agrees_across_its_two_homes():
    """Key and default live ONCE in config_keys; both consuming stages import
    that pair rather than retyping it, so they can never resolve different
    values (the decider's estimation vocabulary and the distance layer built
    for it must describe the same legs)."""
    from braunschweig.popsim import distance_distributions
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE, KEY_LEISURE_UNSPECIFIED_SUBTYPE,
    )

    chainsolvers_ctx = _FakeContext()
    sc.configure(chainsolvers_ctx)
    distance_ctx = _FakeContext()
    distance_distributions.configure(distance_ctx)

    assert chainsolvers_ctx.registered[KEY_LEISURE_UNSPECIFIED_SUBTYPE] == \
        DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE
    assert distance_ctx.registered[KEY_LEISURE_UNSPECIFIED_SUBTYPE] == \
        DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE


def test_configure_raises_for_unspecified_on_without_the_fold():
    """Both stages must refuse the contradiction at CONFIGURE time: with the
    leisure subtype split ON and the fold off, no W_ZWECK-10 leg is leisure, so
    the leisure_unspecified class would be estimated but never realised."""
    from braunschweig.popsim import distance_distributions

    for configure in (distance_distributions.configure, sc.configure):
        ctx = _FakeContext({
            "secondary_leisure_subtype_split": True,
            "leisure_unspecified_subtype": True,
            "w_zweck_10_as_leisure": False,
        })
        with pytest.raises(ValueError, match="w_zweck_10_as_leisure"):
            configure(ctx)


def test_configure_guard_is_scoped_to_the_leisure_subtype_split():
    """Ruling R8: with the split OFF the flag is inert (no leisure subtype is
    estimated and no subtype layer is built), so its value cannot contradict the
    fold and neither stage may refuse the configuration. This is the case the
    two popsim_open fixtures are in: they set w_zweck_10_as_leisure false and
    never set the split, so they must resolve without touching the new key."""
    from braunschweig.popsim import distance_distributions

    for configure in (distance_distributions.configure, sc.configure):
        ctx = _FakeContext({
            "secondary_leisure_subtype_split": False,
            "leisure_unspecified_subtype": True,
            "w_zweck_10_as_leisure": False,
        })
        configure(ctx)
        assert ctx.registered["leisure_unspecified_subtype"] is True


def test_configure_accepts_unspecified_off_without_the_fold():
    """The OFF value must stay compatible with a fold-off configuration, split
    on or off."""
    from braunschweig.popsim import distance_distributions

    for split in (False, True):
        for configure in (distance_distributions.configure, sc.configure):
            ctx = _FakeContext({
                "secondary_leisure_subtype_split": split,
                "leisure_unspecified_subtype": False,
                "w_zweck_10_as_leisure": False,
            })
            configure(ctx)
            assert ctx.registered["leisure_unspecified_subtype"] is False


# ---------------------------------------------------------------------------
# Issue #679: the leisure subtype decider estimated without the loop legs (strolls and dog walks
# on foot or by bicycle), behind secondary_leisure_estimates_without_loops.
# ---------------------------------------------------------------------------

_KEY_WITHOUT_LOOPS = "secondary_leisure_estimates_without_loops"


def _loop_decider_draws(monkeypatch, overrides):
    """Walk: 40 strolls/dog walks (710/711) and 40 visits (701); car: 40 strolls (710).

    With the loops in, P(leisure_local | walk) is 0.5; without them the walk cell holds only
    visits (the non-loop local share is 0), while a car stroll is no loop and stays local. The
    coverage guard sees 710/711 on the frame in both cases.
    """
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=710, wegkm=3.0, n=20, hvm_imp=1)
    _add_rows(rows, 100, w_zweck=7, w_zwd=711, wegkm=3.0, n=20, hvm_imp=1)
    _add_rows(rows, 200, w_zweck=7, w_zwd=701, wegkm=3.0, n=40, hvm_imp=1)
    _add_rows(rows, 300, w_zweck=7, w_zwd=710, wegkm=9.0, n=40, hvm_imp=4)
    ctx = _decider_context({"secondary_leisure_subtype_split": True, **overrides},
                           monkeypatch, pd.DataFrame(rows))
    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    return ({decide("walk", 600.0) for _ in range(200)},
            {decide("car", 600.0) for _ in range(200)}, decide.loop_legs_left_out)


def test_leisure_decider_estimates_without_the_loop_legs_when_the_switch_is_on(monkeypatch):
    from braunschweig.popsim import purpose_subtype
    from braunschweig.synthesis.locations.secondary_chainsolvers import loops

    # One owner of the loop definition: the loop module re-exports it, it does not retype it.
    assert loops.LOOP_CODES is purpose_subtype.LOOP_CODES
    assert loops.LOOP_MODES is purpose_subtype.LOOP_MODES

    walk_on, car_on, left_out_on = _loop_decider_draws(monkeypatch, {_KEY_WITHOUT_LOOPS: True})
    assert walk_on == {"leisure_visit"}
    assert car_on == {"leisure_local"}
    # The counts the stage writes to the loops block of its report: the leisure legs only.
    assert left_out_on == {"bicycle": {"legs": 0, "left_out": 0, "kept": 0, "out_and_back_kept": 0},
                           "walk": {"legs": 80, "left_out": 40, "kept": 40,
                                    "out_and_back_kept": 0}}
    walk_off, car_off, left_out_off = _loop_decider_draws(monkeypatch, {_KEY_WITHOUT_LOOPS: False})
    assert walk_off == {"leisure_local", "leisure_visit"}
    assert car_off == {"leisure_local"}
    assert left_out_off is None


def test_leisure_decider_keeps_out_and_back_strolls_in_the_loop_free_estimate(monkeypatch):
    """40 visits and 40 walk strolls from home, each followed by its own way home in the diary:
    the strolls are out-and-back, stay in the estimate and keep leisure_local drawable. The way
    home is no leisure leg, so the marks must be read before the purpose filter."""
    rows = []
    _add_rows(rows, 0, w_zweck=7, w_zwd=701, wegkm=3.0, n=40, hvm_imp=1)
    _add_rows(rows, 100, w_zweck=7, w_zwd=710, wegkm=3.0, n=40, hvm_imp=1)
    _add_rows(rows, 100, w_zweck=8, w_zwd=2202, wegkm=3.0, n=40, hvm_imp=1)
    for row in rows[80:]:
        row["W_ID"] = 1                                 # the way home after each stroll
    ctx = _decider_context({"secondary_leisure_subtype_split": True, _KEY_WITHOUT_LOOPS: True},
                           monkeypatch, pd.DataFrame(rows))

    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)

    assert {decide("walk", 600.0) for _ in range(200)} == {"leisure_local", "leisure_visit"}
    assert decide.loop_legs_left_out["walk"] == {"legs": 80, "left_out": 0, "kept": 80,
                                                 "out_and_back_kept": 40}


@pytest.mark.parametrize("missing", ["secondary_leisure_subtype_split",
                                     "secondary_loop_zero_displacement"])
def test_configure_refuses_loop_free_estimates_without_their_prerequisites(missing):
    """The switch only means something with the leisure subtype split (the estimates it changes)
    and the loop placement (the loops it leaves out are placed there); both stages refuse it
    otherwise, naming the missing key, and accept it with both on."""
    from braunschweig.popsim import distance_distributions

    settings = {"secondary_leisure_subtype_split": True,
                "secondary_loop_zero_displacement": True,
                "w_zweck_10_as_leisure": True,
                _KEY_WITHOUT_LOOPS: True}
    for configure in (distance_distributions.configure, sc.configure):
        accepted = _FakeContext(dict(settings))
        configure(accepted)
        assert accepted.registered[_KEY_WITHOUT_LOOPS] is True
        with pytest.raises(ValueError, match=missing):
            configure(_FakeContext({**settings, missing: False}))


def test_loop_free_estimates_default_off_in_both_stages():
    """Declared unconditionally with the one shared default (off: today's estimates)."""
    from braunschweig.popsim import distance_distributions
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS,
        KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS)

    assert KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS == _KEY_WITHOUT_LOOPS
    assert DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS is False
    for configure in (distance_distributions.configure, sc.configure):
        ctx = _FakeContext()
        configure(ctx)
        assert ctx.registered[_KEY_WITHOUT_LOOPS] is False


def _strip_activity_from_locations(locations_df, activity_name: str):
    """Test-only: drop one activity (and its aligned potential) from a
    chainsolver locations frame's "; "-joined ``activities``/``potentials``
    strings, leaving a frame identical to what _build_locations_df would have
    produced if that name were not in LEISURE_SUBTYPE_ACTIVITIES at all."""
    stripped = locations_df.copy()
    activities, potentials = [], []
    for activity_string, potential_string in zip(stripped["activities"], stripped["potentials"]):
        names = [name for name in str(activity_string).split("; ") if name]
        values = [value for value in str(potential_string).split("; ") if value]
        assert len(names) == len(values), "activities and potentials must stay aligned"
        kept = [(name, value) for name, value in zip(names, values) if name != activity_name]
        activities.append("; ".join(name for name, _ in kept))
        potentials.append("; ".join(value for _, value in kept))
    stripped["activities"] = activities
    stripped["potentials"] = potentials
    return stripped


def _inert_offer_candidates():
    """Four leisure-offering buildings at distinct distances and potentials, so
    the solver has a real choice to make between them."""
    return gpd.GeoDataFrame(
        {
            "location_id": [f"sec_{i}" for i in range(4)],
            "offers_shop": [False] * 4,
            "offers_leisure": [True] * 4,
            "offers_other": [False] * 4,
            "pot_shop": [0.0] * 4,
            "pot_shop_daily": [0.0] * 4,
            "pot_shop_non_daily": [0.0] * 4,
            "pot_leisure": [4.0, 2.0, 7.0, 5.0],
            "pot_other": [0.0] * 4,
        },
        geometry=[geo.Point(x, x) for x in (0, 400, 900, 1400)],
        crs="EPSG:25832",
    )


def test_leisure_unspecified_offer_is_inert_when_the_flag_is_off():
    """Ruling R9: LEISURE_SUBTYPE_ACTIVITIES carries the fifth name
    unconditionally, so with leisure_unspecified_subtype OFF every
    leisure-offering building still emits an extra ``leisure_unspecified`` offer
    at the shared pot_leisure value. No leg can be tagged with that name while
    the flag is off, so the offer must be unable to change any placement: solve
    the same problems against the frame WITH the extra offer and against the
    same frame with it stripped, and require identical placed locations,
    coordinates, potentials and distances."""
    cs = pytest.importorskip("chainsolvers")

    with_offer = sc._build_locations_df(
        _inert_offer_candidates(), with_potentials=True, leisure_subtype_split=True)
    assert "leisure_unspecified" in with_offer.loc[0, "activities"], (
        "the OFF path is expected to emit the inert fifth offer -- that is what "
        "this test exists to prove harmless"
    )
    without_offer = _strip_activity_from_locations(with_offer, "leisure_unspecified")
    assert "leisure_unspecified" not in without_offer.loc[0, "activities"]

    layered = {
        "leisure_excursion": _flat_distribution(),
        "leisure": _flat_distribution(),
        "shop": _flat_distribution(),
        "other": _flat_distribution(),
    }
    problems = [dict(problem, person_id=200 + i) for i, problem in enumerate(
        _leisure_problem() * 3)]

    def solve(locations_df):
        # The decider stands in for the flag-OFF decider: it can never return
        # the fifth name (leisure_spec(cp, False) does not define that group).
        plans_df, _meta, _unbounded, stats, _desired = sc._build_plans_df(
            problems, layered, 2.0, np.random.RandomState(3),
            leisure_subtype_decider=lambda mode, tt: "leisure_excursion",
        )
        assert stats["leisure_unspecified"] == 0
        ctx = cs.setup(locations_df=locations_df, solver="carla", rng_seed=7)
        return cs.solve(
            ctx=ctx, plans_df=plans_df.drop(columns=["_leg_index", "_problem_idx"]))[0]

    result_with = solve(with_offer)
    result_without = solve(without_offer)

    for column in ("to_act_identifier", "to_x", "to_y", "to_act_potential",
                   "distance_meters", "to_act_type"):
        # assert_series_equal, not list ==: the home legs carry NaN potentials
        # and NaN never compares equal to itself.
        pd.testing.assert_series_equal(
            result_with[column].reset_index(drop=True),
            result_without[column].reset_index(drop=True),
            check_names=False,
            obj=f"the inert leisure_unspecified offer changed {column!r}",
        )


# ---------------------------------------------------------------------------
# The WEEKDAY DIARY universe of the three MiD-based deciders (issue #373,
# ADR-0116): the synthetic population is a weekday, so P(group | mode, tt_band)
# must be estimated on the seed's weekday diaries without rbW summary records
# (trips.weekday_diary_leg_mask), not on every delivered Wege row. The flag
# (config_keys.KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY) is read one-argument inside
# each builder, so a _FakeContext override carries it here.
# ---------------------------------------------------------------------------

def _weekday_flag(value: bool) -> dict:
    from braunschweig.popsim.stage.config_keys import KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY
    return {KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY: value}


def _shop_weekday_vs_weekend_wege():
    """40 WEEKDAY daily-shop legs (W_ZWD 501) and 200 WEEKEND non-daily ones (502).

    With the weekday universe applied, P(daily) == 1.0 -> the decider is fully
    deterministic; without it the weekend legs dominate the marginal, so
    "shop_non_daily" appears in the drawn sequence.
    """
    rows = []
    row_id = _add_rows(rows, 0, w_zweck=4, w_zwd=501, wegkm=2.0, n=40)
    _add_rows(rows, row_id, w_zweck=4, w_zwd=502, wegkm=30.0, n=200, kernwo=6)
    return pd.DataFrame(rows)


def _leisure_weekday_vs_weekend_wege():
    """40 WEEKDAY excursion legs (W_ZWD 708) and 200 WEEKEND local ones (706)."""
    rows = []
    row_id = _add_rows(rows, 0, w_zweck=7, w_zwd=708, wegkm=80.0, n=40)
    _add_rows(rows, row_id, w_zweck=7, w_zwd=706, wegkm=5.0, n=200, kernwo=6)
    return pd.DataFrame(rows)


def _other_weekday_vs_rbw_wege():
    """40 WEEKDAY errand-short legs (W_ZWECK 5 / W_ZWD 601) and 200 rbW ESCORT
    summary records (W_ZWECK 6, W_RBW 1) -- the second drop reason of the
    universe, so the deciders are pinned against both halves of it."""
    rows = []
    row_id = _add_rows(rows, 0, w_zweck=5, w_zwd=601, wegkm=6.0, n=40)
    _add_rows(rows, row_id, w_zweck=6, w_zwd=7704, wegkm=3.0, n=200, w_rbw=1)
    return pd.DataFrame(rows)


_DECIDER_CALLS = [("car", float(tt)) for tt in range(100, 2000, 137)]


def test_shop_decider_estimates_on_the_weekday_universe_when_the_flag_is_on(monkeypatch):
    ctx = _decider_context({"secondary_shop_daily_split": True, **_weekday_flag(True)},
                           monkeypatch, _shop_weekday_vs_weekend_wege())
    decide = sc._build_shop_subtype_decider(ctx, random_seed=1)
    assert {decide(mode, tt) for mode, tt in _DECIDER_CALLS} == {"shop_daily"}


def test_shop_decider_uses_the_weekend_legs_when_the_flag_is_off(monkeypatch):
    ctx = _decider_context({"secondary_shop_daily_split": True, **_weekday_flag(False)},
                           monkeypatch, _shop_weekday_vs_weekend_wege())
    decide = sc._build_shop_subtype_decider(ctx, random_seed=1)
    assert "shop_non_daily" in {decide(mode, tt) for mode, tt in _DECIDER_CALLS}


def test_leisure_decider_estimates_on_the_weekday_universe_when_the_flag_is_on(monkeypatch):
    ctx = _decider_context({"secondary_leisure_subtype_split": True, **_weekday_flag(True)},
                           monkeypatch, _leisure_weekday_vs_weekend_wege())
    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert {decide(mode, tt) for mode, tt in _DECIDER_CALLS} == {"leisure_excursion"}


def test_leisure_decider_uses_the_weekend_legs_when_the_flag_is_off(monkeypatch):
    ctx = _decider_context({"secondary_leisure_subtype_split": True, **_weekday_flag(False)},
                           monkeypatch, _leisure_weekday_vs_weekend_wege())
    decide = sc._build_leisure_subtype_decider(ctx, random_seed=1)
    assert "leisure_local" in {decide(mode, tt) for mode, tt in _DECIDER_CALLS}


def test_other_decider_estimates_on_the_weekday_universe_when_the_flag_is_on(monkeypatch):
    ctx = _decider_context({"secondary_other_subtype_split": True, **_weekday_flag(True)},
                           monkeypatch, _other_weekday_vs_rbw_wege())
    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert {decide(mode, tt) for mode, tt in _DECIDER_CALLS} == {"other_errand_short"}


def test_other_decider_uses_the_rbw_legs_when_the_flag_is_off(monkeypatch):
    ctx = _decider_context({"secondary_other_subtype_split": True, **_weekday_flag(False)},
                           monkeypatch, _other_weekday_vs_rbw_wege())
    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert "other_escort" in {decide(mode, tt) for mode, tt in _DECIDER_CALLS}


def test_deciders_log_the_kept_rate_of_the_weekday_universe(monkeypatch, caplog):
    """Every one of the three builders must report the universe it estimated on
    (kept n/total plus both drop reasons) -- no silent filter."""
    import logging

    cases = (
        ({"secondary_shop_daily_split": True}, sc._build_shop_subtype_decider,
         _shop_weekday_vs_weekend_wege(), "shop subtype"),
        ({"secondary_leisure_subtype_split": True}, sc._build_leisure_subtype_decider,
         _leisure_weekday_vs_weekend_wege(), "leisure subtype"),
        ({"secondary_other_subtype_split": True}, sc._build_other_subtype_decider,
         _other_weekday_vs_rbw_wege(), "other subtype"),
    )
    for overrides, builder, wege, tag in cases:
        caplog.clear()
        ctx = _decider_context({**overrides, **_weekday_flag(True)}, monkeypatch, wege)
        with caplog.at_level(logging.INFO, logger="braunschweig.popsim.trips"):
            builder(ctx, random_seed=1)
        assert tag in caplog.text, tag
        assert "weekday diary universe: kept 40/240" in caplog.text, tag
        assert "non-weekday" in caplog.text and "rbW" in caplog.text, tag


def test_shop_decider_pinned_share_needs_no_mid_frame():
    """The pinned-share branch skips the MiD estimation entirely, so the weekday
    universe must not be applied there (it would demand a frame that is never
    loaded)."""
    ctx = _FakeContext({"secondary_shop_daily_split": True,
                        "secondary_shop_daily_share": 0.42,
                        "secondary_distance_min_obs": 30,
                        **_weekday_flag(True)})
    decide = sc._build_shop_subtype_decider(ctx, random_seed=1)
    assert decide("car", 600.0) in ("shop_daily", "shop_non_daily")
    assert "braunschweig.population.popsim.mid_dir" not in ctx.registered


def test_configure_declares_secondary_mid_weekday_legs_only_default_true():
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    )

    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered[KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY] is True
    assert DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY is True


def test_secondary_mid_weekday_legs_only_default_agrees_across_its_two_homes():
    """Both stages that estimate on MiD must resolve the SAME key and default: the
    distance layers and the deciders describe one universe, and a config in which
    they disagreed would label a leg from one universe and give it a donor pool
    from the other (mirrors the codeplan-sentinels parity test above)."""
    from braunschweig.popsim import distance_distributions
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    )

    chainsolvers_ctx = _FakeContext()
    sc.configure(chainsolvers_ctx)
    distance_ctx = _FakeContext()
    distance_distributions.configure(distance_ctx)

    assert chainsolvers_ctx.registered[KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY] == \
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY
    assert distance_ctx.registered[KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY] == \
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY


# ---------------------------------------------------------------------------
# exclude_no_answer_purpose_legs: MiD W_ZWECK 99 "keine Angabe" is not a purpose,
# so the coarse other-split must not estimate a "rest" share on it (ADR-0117).
# ---------------------------------------------------------------------------

def _other_wege_with_no_answer_legs():
    """Errand legs (W_ZWECK 5) plus the same number of no-answer legs (W_ZWECK 99).

    With the no-answer legs counted as "rest" the coarse marginal is 50/50; with them
    excluded, "errand" is the only answered outcome and takes the whole mass.
    """
    rows: list = []
    row_id = _add_rows(rows, 0, w_zweck=5, w_zwd=601, wegkm=6.0, n=40)
    _add_rows(rows, row_id, w_zweck=99, w_zwd=7704, wegkm=44.0, n=40)
    return pd.DataFrame(rows)


def test_other_coarse_split_excludes_the_no_answer_purpose_legs(monkeypatch):
    ctx = _decider_context({"secondary_other_subtype_split": True, "escort_purpose": True,
                            "exclude_no_answer_purpose_legs": True},
                           monkeypatch, _other_wege_with_no_answer_legs())
    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    assert decide is not None
    # Every "other" leg resolves to an errand subtype: "rest" was pure no-answer mass.
    for tt in (100.0, 500.0, 900.0, 2000.0):
        assert decide("car", tt).startswith("other_errand")


def test_other_coarse_split_keeps_the_no_answer_legs_when_the_flag_is_off(monkeypatch):
    ctx = _decider_context({"secondary_other_subtype_split": True, "escort_purpose": True,
                            "exclude_no_answer_purpose_legs": False},
                           monkeypatch, _other_wege_with_no_answer_legs())
    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    outcomes = {decide("car", tt) for tt in (100.0, 300.0, 500.0, 700.0, 900.0, 1500.0, 2000.0)}
    # The pre-feature behaviour: half the coarse mass is "rest", so it is reachable.
    assert "other_rest" in outcomes


def test_exclude_no_answer_purpose_default_agrees_across_its_two_homes():
    """Both consumer stages declare the key from the ONE constant pair in config_keys, so the
    coarse split estimated here and the donor pool built there can never disagree about which
    legs answered the purpose question (ADR-0117)."""
    import braunschweig.popsim.distance_distributions as dd
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS, KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS)

    assert DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS is True
    ctx = _FakeContext()
    sc.configure(ctx)
    assert ctx.registered[KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS] is DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS
    ctx_dd = _FakeContext()
    dd.configure(ctx_dd)
    assert ctx_dd.registered[KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS] is DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS


# ---------------------------------------------------------------------------
# Audit B1: legs whose MiD clock time is coded take their duration from wegmin_imp1 (the
# distance stage's rescue), and every marginal fallback of a decider is counted.
# ---------------------------------------------------------------------------


def _shop_coded_clock_time_wege():
    """40 daily legs with a coded clock time (W_SZS 99) but a valid wegmin_imp1 of 2 min,
    and 40 non-daily legs of 10 min with valid clock times."""
    rows = []
    row_id = _add_rows(rows, 0, w_zweck=4, w_zwd=501, wegkm=1.0, n=40)
    _add_rows(rows, row_id, w_zweck=4, w_zwd=502, wegkm=8.0, n=40)
    wege = pd.DataFrame(rows)
    wege["wegmin_imp1"] = 10.0
    wege.loc[:39, "W_SZS"] = 99
    wege.loc[:39, "wegmin_imp1"] = 2.0
    return wege


def test_shop_decider_bands_a_coded_clock_time_by_its_wegmin_duration_and_counts_fallbacks(monkeypatch):
    ctx = _decider_context({"secondary_shop_daily_split": True}, monkeypatch,
                           _shop_coded_clock_time_wege())
    decide = sc._build_shop_subtype_decider(ctx, random_seed=1)
    # The 2-minute daily legs form the shortest band on their own: every short leg is daily.
    assert {decide("car", 100.0) for _ in range(20)} == {"shop_daily"}
    assert (decide.n_legs, decide.n_marginal_fallback) == (20, 0)
    decide("car", 400.0)  # no (car, 300-600 s) cell -> marginal
    assert (decide.n_legs, decide.n_marginal_fallback) == (21, 1)


def test_other_decider_counts_a_leg_without_an_estimated_cell(monkeypatch):
    rows = []
    _add_rows(rows, 0, w_zweck=5, w_zwd=601, wegkm=6.0, n=40)  # 600 s legs only
    ctx = _decider_context({"secondary_other_subtype_split": True}, monkeypatch,
                           pd.DataFrame(rows))
    decide = sc._build_other_subtype_decider(ctx, random_seed=1)
    decide("car", 700.0)   # the estimated (car, 600-1200 s) cell
    decide("walk", 700.0)  # no walk cell -> marginal
    assert (decide.n_legs, decide.n_marginal_fallback) == (2, 1)


@pytest.mark.parametrize("weekday_only, escort_purpose, pinned_shop_share", [
    (True, False, None), (False, False, None), (True, True, None), (True, False, 0.4)])
def test_shared_mid_wege_loader_reads_once_and_deciders_are_identical(
        monkeypatch, weekday_only, escort_purpose, pinned_shop_share):
    """Audit 2026-11 package H (P5a-F7): the stage hands ONE lazy loader to the shop, leisure
    and other builders. The CSV is loaded once, every decider draws the same sequence as with
    a fresh load per builder (the pre-change behaviour), and no builder mutates the shared frame."""
    from braunschweig.popsim.mid import donor as mid_donor

    wege = pd.concat([_shop_weekday_vs_weekend_wege(), _leisure_weekday_vs_weekend_wege(),
                      _other_weekday_vs_rbw_wege()], ignore_index=True)
    overrides = {"secondary_shop_daily_split": True, "secondary_leisure_subtype_split": True,
                 "secondary_other_subtype_split": True, "escort_purpose": escort_purpose,
                 "secondary_shop_daily_share": pinned_shop_share,
                 **_weekday_flag(weekday_only)}
    builders = (sc._build_shop_subtype_decider, sc._build_leisure_subtype_decider,
                sc._build_other_subtype_decider)

    # Reference: each builder loads its own fresh copy.
    monkeypatch.setattr(mid_donor, "load_mid_wege", lambda mid_dir: wege.copy())
    ctx = _FakeContext({**overrides, "secondary_distance_min_obs": 30,
                        "braunschweig.population.popsim.mid_dir": "unused_dummy_dir"})
    reference = [[decide(mode, tt) for mode, tt in _DECIDER_CALLS]
                 for decide in (build(ctx, random_seed=7) for build in builders)]

    loads = []
    shared_frame = wege.copy()
    before = pd.util.hash_pandas_object(shared_frame, index=True).to_numpy().copy()
    columns_before = list(shared_frame.columns)

    def _counting_load(mid_dir):
        loads.append(mid_dir)
        return shared_frame
    monkeypatch.setattr(mid_donor, "load_mid_wege", _counting_load)
    ctx = _FakeContext({**overrides, "secondary_distance_min_obs": 30,
                        "braunschweig.population.popsim.mid_dir": "unused_dummy_dir"})
    loader = sc._shared_mid_wege_loader({})
    shared = [[decide(mode, tt) for mode, tt in _DECIDER_CALLS]
              for decide in (build(ctx, random_seed=7, mid_wege_loader=loader)
                             for build in builders)]

    assert loads == ["unused_dummy_dir"]
    assert shared == reference
    # Each decider drew more than one outcome kind somewhere, so equality is not vacuous.
    assert len({o for seq in reference for o in seq}) >= 3
    assert list(shared_frame.columns) == columns_before
    np.testing.assert_array_equal(
        pd.util.hash_pandas_object(shared_frame, index=True).to_numpy(), before)
