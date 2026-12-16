"""Tests for braunschweig.data.cordon.incommuter_home_choice.

Geometry: the region is the square 0..1000 m, the ring is 45 km wide, so a Gemeinde point is drawable when it lies
within x, y in [-45000, 46000]. Gemeinden are 100 m squares, their representative point is the centre. Workplace
coordinates are free numbers, which lets each test set the distances it needs.
"""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon, box

from braunschweig.data.cordon.incommuter_home_choice import (
    OriginWeights, draw_gates, draw_homes, load_weights)

RING_M = 45000.0
REGION = box(0, 0, 1000, 1000)
REAL_TABLE = (Path(__file__).resolve().parents[1]
              / "eqasim-data/data/braunschweig/pendler/incommuter_origin_weights_2024.csv")


def _gem(ars5: str, ags: str, ewz: float, cx: float, cy: float = 500.0) -> dict:
    return {"ars5": ars5, "gem_ags": ags, "ewz": ewz,
            "geometry": Polygon([(cx - 50, cy - 50), (cx + 50, cy - 50), (cx + 50, cy + 50), (cx - 50, cy + 50)])}


def _gemeinden(rows: list[dict]) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:25832")


def _table(rows: list[tuple]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["dest_ags", "origin_ags", "weight", "source"])


def _weights(rows: list[tuple] | None = None, buffer_m: float = RING_M, slope: float = 0.05,
             power: float = 1.6) -> OriginWeights:
    return OriginWeights(table=_table(rows or []), exp_slope_per_km=slope, power_exponent=power, floor_km=2.0,
                         source_buffer_m=buffer_m)


def _draw(ars, work_ags, work_x, work_y, gemeinden, weights, seed=0, buffer_m=RING_M):
    return draw_homes(ars, work_ags, np.asarray(work_x, float), np.asarray(work_y, float), gemeinden, REGION,
                      buffer_m, weights, np.random.default_rng(seed))


def test_home_follows_the_workplace():
    near_a, far_a = 20000.0, -30000.0  # Gemeinde 1 sits east, Gemeinde 2 west of the region
    gemeinden = _gemeinden([_gem("03155", "03155001", 5000, near_a), _gem("03155", "03155002", 5000, far_a)])
    weights = _weights([("03101000", "03155001", 0.9, "official"), ("03101000", "03155002", 0.1, "official"),
                        ("03102000", "03155001", 0.1, "fitted"), ("03102000", "03155002", 0.9, "fitted")])
    n = 4000
    for dest, work_x, near_x in (("03101000", near_a + 5000, near_a), ("03102000", far_a - 5000, far_a)):
        x, y, in_ring, counts = _draw(["03155"] * n, [dest] * n, [work_x] * n, [500.0] * n, gemeinden, weights)
        assert in_ring.all()
        assert abs(np.mean(x == near_x) - 0.9) < 0.02
    assert counts["official"] == 0 and counts["fitted"] == n


def test_kreis_outside_the_table_uses_population_times_rule():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("03155", "03155002", 1000, 40000)])
    n = 4000
    x, _, in_ring, counts = _draw(["03155"] * n, ["03101000"] * n, [0.0] * n, [500.0] * n, gemeinden, _weights())
    w10, w40 = (np.exp(-0.05 * km) * km ** -1.6 for km in (10.0, 40.0))
    assert in_ring.all()
    assert abs(np.mean(x == 10000) - w10 / (w10 + w40)) < 0.02
    assert counts == {"official": 0, "fitted": 0, "rule_only": n, "far": 0}


def test_far_kreis_stays_far_and_other_persons_are_unaffected():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("15999", "15999001", 1000, 1.0e6)])
    x, y, in_ring, counts = _draw(["03155", "15999", "03155"], ["03101000"] * 3, [0.0] * 3, [500.0] * 3,
                                  gemeinden, _weights())
    assert in_ring.tolist() == [True, False, True]
    assert np.isnan(x[1]) and np.isnan(y[1])
    assert x[0] == x[2] == 10000.0
    assert counts == {"official": 0, "fitted": 0, "rule_only": 2, "far": 1}


def test_workplace_without_table_rows_is_rule_only_while_others_use_the_table():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("03155", "03155002", 1000, 40000)])
    weights = _weights([("03101000", "03155001", 1.0, "official"), ("03101000", "03155002", 0.0, "official")])
    _, _, _, counts = _draw(["03155"] * 4, ["03101000", "03101000", "99999999", "99999999"], [0.0] * 4, [500.0] * 4,
                            gemeinden, weights)
    assert counts == {"official": 2, "fitted": 0, "rule_only": 2, "far": 0}


def test_missing_table_gemeinde_raises():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000)])
    weights = _weights([("03101000", "03155001", 0.5, "official"), ("03101000", "03155777", 0.5, "official")])
    with pytest.raises(ValueError, match="03155777"):
        _draw(["03155"], ["03101000"], [0.0], [500.0], gemeinden, weights)


def test_table_gemeinde_outside_the_ring_raises():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("03155", "03155002", 1000, 1.0e6)])
    weights = _weights([("03101000", "03155001", 0.5, "official"), ("03101000", "03155002", 0.5, "official")])
    with pytest.raises(ValueError, match="03155002"):
        _draw(["03155"], ["03101000"], [0.0], [500.0], gemeinden, weights)


def test_changed_ring_raises():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000)])
    with pytest.raises(ValueError, match="source_buffer_m"):
        _draw(["03155"], ["03101000"], [0.0], [500.0], gemeinden, _weights(buffer_m=30000.0))


def test_gate_minimises_the_detour():
    # Home and workplace at the same point, gates 15 and 35 km away: the way home - gate - workplace is 30 and 70 km.
    gates = gpd.GeoDataFrame({"gate_id": ["near", "far"], "capacity": [100.0, 100.0],
                              "geometry": [Point(15000, 0), Point(-35000, 0)]}, crs="EPSG:25832")
    xy = np.zeros(4000)
    gate_id = draw_gates(xy, xy, xy, xy, gates, -0.05, 1.0, np.random.default_rng(1))
    assert abs(np.mean(gate_id == "near") - 1 / (1 + np.exp(-2.0))) < 0.02


def test_gate_weights_survive_very_long_ways_and_zero_capacity_counts_as_one():
    # Ways of 20,000 km: exp(-0.05 * way) is 0.0 in float64 unless the row maximum is subtracted first.
    gates = gpd.GeoDataFrame({"gate_id": ["a", "b"], "capacity": [0.0, 1.0],
                              "geometry": [Point(1.0e7, 0), Point(1.0e7 + 10000, 0)]}, crs="EPSG:25832")
    xy = np.zeros(4000)
    gate_id = draw_gates(xy, xy, xy, xy, gates, -0.05, 1.0, np.random.default_rng(1))
    assert abs(np.mean(gate_id == "a") - 1 / (1 + np.exp(-1.0))) < 0.03  # b is 2 x 10 km farther


def test_draws_are_reproducible_and_empty_input_works():
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("03155", "03155002", 3000, 40000)])
    args = (["03155"] * 50, ["03101000"] * 50, [0.0] * 50, [500.0] * 50, gemeinden, _weights())
    first, second = _draw(*args, seed=7), _draw(*args, seed=7)
    for a, b in zip(first[:3], second[:3]):
        np.testing.assert_array_equal(a, b)
    x, y, in_ring, counts = _draw([], [], [], [], gemeinden, _weights())
    assert len(x) == len(y) == len(in_ring) == 0
    assert counts == {"official": 0, "fitted": 0, "rule_only": 0, "far": 0}
    gates = gpd.GeoDataFrame({"gate_id": ["a"], "capacity": [1.0], "geometry": [Point(0, 0)]}, crs="EPSG:25832")
    empty = np.array([], dtype=float)
    assert len(draw_gates(empty, empty, empty, empty, gates, -0.05, 1.0, np.random.default_rng(0))) == 0
    a = draw_gates(np.zeros(20), np.zeros(20), np.zeros(20), np.zeros(20), gates, -0.05, 1.0, np.random.default_rng(3))
    assert (a == "a").all()


def test_real_table_loads_and_draws():
    weights = load_weights(REAL_TABLE)
    assert weights.exp_slope_per_km > 0 and weights.power_exponent > 0 and weights.floor_km > 0
    assert weights.source_buffer_m > 0
    assert set(weights.table["source"]) <= {"official", "fitted"}
    assert (weights.table["weight"] >= 0).all()
    assert not weights.table.duplicated(["dest_ags", "origin_ags"]).any()

    # Synthetic Gemeinden for every table origin, spread inside the ring, one Kreis per five-digit prefix.
    origins = sorted(weights.table["origin_ags"].unique())
    rows = [_gem(ags[:5], ags, 1000 + i, -40000 + 100 * (i % 800), 500 + 100 * (i // 800))
            for i, ags in enumerate(origins)]
    dest = weights.table["dest_ags"].iloc[0]
    kreis = weights.table.loc[weights.table["dest_ags"] == dest, "origin_ags"].iloc[0][:5]
    n = 200
    x, _, in_ring, counts = _draw([kreis] * n, [dest] * n, [0.0] * n, [500.0] * n, _gemeinden(rows), weights,
                                  buffer_m=weights.source_buffer_m)
    assert in_ring.all()
    assert counts["official"] + counts["fitted"] == n


# -- the share of homes drawn without table rows is the sign of a broken key --------------------------------------------

_LIMIT = "braunschweig.incommuters.home_rule_only_max_share"


def _draw_with_rule_only(n_table, n_rule, n_far=0, rule_kreis="03155", **kwargs):
    """``n_table`` persons with table rows, ``n_rule`` without (an unknown workplace key), ``n_far`` outside the ring."""
    gemeinden = _gemeinden([_gem("03155", "03155001", 1000, 10000), _gem("03102", "03102000", 1000, 20000),
                            _gem("15999", "15999001", 1000, 1.0e6)])
    n = n_table + n_rule + n_far
    return draw_homes(["03155"] * n_table + [rule_kreis] * n_rule + ["15999"] * n_far,
                      ["03101000"] * n_table + ["03151999"] * n_rule + ["03101000"] * n_far, np.zeros(n), np.zeros(n),
                      gemeinden, REGION, RING_M, _weights([("03101000", "03155001", 1.0, "official")]),
                      np.random.default_rng(0), **kwargs)[3]


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]


def test_the_rule_only_share_warns_above_five_percent_and_raises_above_the_limit(caplog):
    with caplog.at_level("INFO"):
        _draw_with_rule_only(95, 5, max_rule_only_share=0.25)
    assert not _warnings(caplog)
    _draw_with_rule_only(94, 6, max_rule_only_share=0.25)
    assert len(_warnings(caplog)) == 1 and "6/100 (6.0%)" in _warnings(caplog)[0]
    assert _draw_with_rule_only(75, 25, max_rule_only_share=0.25)["rule_only"] == 25
    with pytest.raises(RuntimeError, match=r"26/100.*" + _LIMIT):
        _draw_with_rule_only(74, 26, max_rule_only_share=0.25)
    assert _draw_with_rule_only(74, 26)["rule_only"] == 26      # no limit given


def test_ring_gemeinden_missing_in_the_table_are_named_and_count_each_draw_once(caplog):
    gemeinden = _gemeinden([_gem("03155", "0315500%d" % i, 1000, 10000 * i) for i in (1, 2, 3, 4)])
    weights = _weights([("03101000", "03155001", 1.0, "official"), ("03102000", "03155001", 0.5, "official"),
                        ("03102000", "03155002", 0.5, "official")])
    with caplog.at_level("WARNING"):
        _draw(["03155"] * 10, ["03101000"] * 6 + ["03102000"] * 4, [0.0] * 10, [500.0] * 10, gemeinden, weights)
    warnings = _warnings(caplog)
    assert len(warnings) == 1 and "10/10 homes" in warnings[0] and "lack 3 ring" in warnings[0]
    assert all(ags in warnings[0] for ags in ("03155002", "03155003", "03155004")) and "03155001" not in warnings[0]


def test_persons_without_a_ring_gemeinde_do_not_dilute_the_rule_only_share(caplog):
    # 30 of 1000 persons are 3 %, but 30 of the 100 with a Gemeinde in the ring are 30 %.
    with pytest.raises(RuntimeError, match="30/100"):
        _draw_with_rule_only(70, 30, n_far=900, max_rule_only_share=0.25)
    caplog.clear()
    with caplog.at_level("INFO"):
        assert _draw_with_rule_only(0, 0, n_far=200, max_rule_only_share=0.25)["far"] == 200
    assert not _warnings(caplog) and any("far" in r.getMessage() and "200/200" in r.getMessage() for r in caplog.records)


def test_the_limit_spares_small_samples_and_home_kreise_the_table_cannot_cover(caplog):
    assert _draw_with_rule_only(10, 89, max_rule_only_share=0.25)["rule_only"] == 89       # 99 persons: no rate yet
    # A region cut to some of its Kreise: 03102 is a workplace Kreis of the table, so it has no rows as a home Kreis.
    spared = dict(rule_kreis="03102", max_rule_only_share=0.25, kreise_without_rows={"03102"})
    caplog.clear()
    assert _draw_with_rule_only(100, 200, **spared)["rule_only"] == 200
    assert len(_warnings(caplog)) == 1                          # spared from the error, still reported
    with pytest.raises(RuntimeError, match="200/300"):
        _draw_with_rule_only(100, 200, **{**spared, "kreise_without_rows": {"03103"}})
