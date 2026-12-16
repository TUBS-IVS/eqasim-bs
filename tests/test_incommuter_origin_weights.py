"""Tests for scripts/build_incommuter_origin_weights.py and the committed home-Gemeinde weight table."""
import importlib.util
import sys
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.calibration.srv_distance_targets import ZGB_KREISE
from braunschweig.data.cordon.incommuter_home_choice import load_weights

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "build_incommuter_origin_weights.py"
FLOWS = REPO / "eqasim-data" / "data" / "braunschweig" / "pendler" / "pendlerrechnung2024_external_flows.csv"
WEIGHTS = REPO / "eqasim-data" / "data" / "braunschweig" / "pendler" / "incommuter_origin_weights_2024.csv"
_spec = importlib.util.spec_from_file_location("build_incommuter_origin_weights", SCRIPT)
B = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = B
_spec.loader.exec_module(B)

upper_bounds, fit_rule, combine = B.upper_bounds, B.fit_rule, B.combine


def simulated_pairs(exp_slope, power, seed):
    """Four external Kreise x two destination Kreise with negative binomial flows; both sides disclose their top ten."""
    rng = np.random.default_rng(seed)
    origins = pd.DataFrame({"kreis": np.repeat(["K1", "K2", "K3", "K4"], 40),
                            "population": rng.lognormal(8.5, 0.8, 160).round(),
                            "x": rng.uniform(20, 70, 160), "y": rng.uniform(0, 60, 160)})
    origins["origin_ags"] = ["o%03d" % i for i in range(160)]
    destinations = pd.DataFrame({"dest_kreis": np.repeat(["Z1", "Z2"], 25),
                                 "inbound_total": rng.lognormal(7.0, 1.0, 50).round(),
                                 "u": rng.uniform(0, 20, 50), "v": rng.uniform(0, 60, 50)})
    destinations["dest_ags"] = ["d%02d" % i for i in range(50)]
    pairs = origins.merge(destinations, how="cross")
    pairs["km"] = np.hypot(pairs.x - pairs.u, pairs.y - pairs.v).clip(lower=2.0)
    pairs["pair_total"] = 6000.0
    size = pairs.population * pairs.inbound_total * np.exp(-exp_slope * pairs.km) * pairs.km ** -power
    mean = 6000.0 * size / size.groupby([pairs.kreis, pairs.dest_kreis]).transform("sum")
    flows = pd.DataFrame({"o": pairs.origin_ags, "d": pairs.dest_ags, "f": rng.negative_binomial(2.0, 2.0 / (2.0 + mean))})
    listed = flows[flows.f >= 10].sort_values("f", ascending=False, kind="stable")
    inbound, outbound = listed.groupby("d").head(10), listed.groupby("o").head(10)
    bound_in, bound_out = upper_bounds(inbound, outbound)
    disclosed = flows.index.isin(inbound.index.union(outbound.index))
    pairs["official"] = flows.f.where(disclosed)
    pairs["bound"] = np.minimum(pairs.dest_ags.map(bound_in).fillna(9), pairs.origin_ags.map(bound_out).fillna(9))
    return pairs


def read_weights():
    return pd.read_csv(WEIGHTS, comment="#", dtype={"dest_ags": str, "origin_ags": str})


def test_inbound_and_outbound_lists_keep_their_direction(tmp_path):
    """Both lists of one row belong to the row's municipality: ARS_WO is a home of its workers, ARS_AO a workplace."""
    (tmp_path / "flows.csv").write_text(
        "Rang;ARS;ARS_AO;AUSP_AO;AUSP_km;ARS_WO;EIP_WO;EIP_km\n"
        "1;031585406030;031010000000;650;10.2;032410001001;40;50.1\n"
        "2;031585406030;;;;;;\n", encoding="utf-8")
    inbound, outbound = B.read_flow_lists([tmp_path / "flows.csv"])
    assert inbound.to_dict("records") == [{"o": "03241001", "d": "03158030", "f": 40.0}]
    assert outbound.to_dict("records") == [{"o": "03158030", "d": "03101000", "f": 650.0}]


def test_a_full_list_bounds_the_missing_flows_by_its_tenth_value():
    inbound = pd.DataFrame({"d": ["A"] * 10, "o": list("abcdefghij"), "f": range(20, 120, 10)})
    bound_in, _ = upper_bounds(inbound, inbound.iloc[:0])
    assert bound_in["A"] == 20


def test_a_short_list_bounds_the_missing_flows_by_the_disclosure_limit():
    inbound = pd.DataFrame({"d": ["A"] * 3, "o": list("abc"), "f": [50, 40, 30]})
    bound_in, _ = upper_bounds(inbound, inbound.iloc[:0])
    assert bound_in["A"] == 9   # flows below 10 persons are not published


def test_build_pairs_bounds_ring_and_dropped_kreis_pairs():
    """Inbound bound by workplace, outbound bound by home, disclosure limit without lists, ring flag, no BA Kreis pair."""
    spots = [("03101001", "03101", 5000), ("03101002", "03101", 6000),    # workplaces inside the region
             ("03251001", "03251", 20000), ("03251003", "03251", 21000),   # home Kreis, in the ring, bound listed / not
             ("03251002", "03251", 200000),                                # same Kreis, outside the 45 km ring
             ("03252001", "03252", 20000)]                                 # Kreis without BA commuters
    gemeinden = gpd.GeoDataFrame({"gem_ags": [a for a, _, _ in spots], "ars5": [k for _, k, _ in spots], "ewz": 1000.0,
                                  "geometry": [Point(x, 5000) for _, _, x in spots]}, crs="EPSG:25832")
    flows = pd.DataFrame({"origin_ags": ["03251001"], "dest_ags": ["03101001"], "persons": [40]})
    bounds = (pd.Series({"03101001": 30.0}), pd.Series({"03251001": 20.0, "03251002": 50.0}))
    listed = pd.Series([a for a, _, _ in spots])
    kreis_flows = pd.DataFrame({"orig_ars": ["03251"], "dest_ars": ["03101"], "flow": [100.0]})
    pairs = B.build_pairs(gemeinden, box(0, 0, 10000, 10000), flows, bounds, listed,
                          pd.Series({"03101001": 100.0, "03101002": 50.0}), kreis_flows, 45000.0)
    by_pair = pairs.set_index(["origin_ags", "dest_ags"])
    assert len(pairs) == 6 and not (pairs.origin_ags == "03252001").any()   # Kreis pair without BA commuters dropped
    assert by_pair.bound.to_dict() == {
        ("03251001", "03101001"): 20.0,   # min(inbound 30 of the workplace, outbound 20 of the home)
        ("03251002", "03101001"): 30.0,   # min(inbound 30, outbound 50): a swap of the two maps would differ
        ("03251003", "03101001"): 9.0,    # home in the lists without a listed flow
        ("03251001", "03101002"): 9.0,    # workplace without listed flows
        ("03251002", "03101002"): 9.0,
        ("03251003", "03101002"): 9.0}
    assert by_pair.in_ring.to_dict() == {key: key[0] != "03251002" for key in by_pair.index}
    assert by_pair.official.dropna().to_dict() == {("03251001", "03101001"): 40.0}


def test_combine_keeps_official_flows_and_caps_estimates():
    pairs = pd.DataFrame({"dest_ags": ["A"] * 3, "kreis": ["K"] * 3, "origin_ags": list("abc"),
                          "official": [80.0, np.nan, np.nan], "estimate": [5.0, 40.0, 10.0], "bound": [np.inf, 10.0, 10.0]})
    out = combine(pairs, rule=None).set_index("origin_ags")
    assert out.weight.round(3).to_dict() == {"a": 0.8, "b": 0.1, "c": 0.1}
    assert out.source.to_dict() == {"a": "official", "b": "fitted", "c": "fitted"}


def test_fit_recovers_a_known_distance_rule():
    # pairs simulated with exp slope 0.05 and power 1.6, seed 1, top ten disclosed per side
    # The 15 % tolerance holds for the fixed seed 1; other seeds can miss it, because slope and exponent trade off
    # against each other (read them as one curve), so do not change the seed without re-checking the bound.
    # about 6 s: half the pairs leave the two correlated parameters too noisy for the 15 % bound
    rule = fit_rule(simulated_pairs(exp_slope=0.05, power=1.6, seed=1))
    km = np.array([5.0, 20.0, 50.0])
    expected = np.exp(-0.05 * km) * km ** -1.6
    fitted = np.exp(-rule["exp_slope_per_km"] * km) * km ** -rule["power_exponent"]
    np.testing.assert_allclose(fitted / fitted[0], expected / expected[0], rtol=0.15)


def test_committed_table_is_complete_and_normalised():
    w = read_weights()   # the committed file
    assert w.groupby(["dest_ags", w.origin_ags.str[:5]]).weight.sum().sub(1).abs().max() < 1e-6
    assert w.origin_ags.str.len().eq(8).all() and w.dest_ags.str.len().eq(8).all()
    assert not w.origin_ags.str[:5].isin(ZGB_KREISE).any()
    assert w.dest_ags.str[:5].isin(ZGB_KREISE).all()
    assert w.weight.gt(0).all() and not w.duplicated(["dest_ags", "origin_ags"]).any()
    # every workplace lists the same Gemeinden of a Kreis, so a missing one is an error for the reader, never a zero
    origins_per_workplace = w.groupby([w.origin_ags.str[:5], "dest_ags"]).origin_ags.nunique()
    assert origins_per_workplace.groupby(level=0).nunique().eq(1).all()
    header = dict(line[2:].strip().split("=", 1) for line in WEIGHTS.read_text(encoding="utf-8").splitlines()
                  if line.startswith("# ") and "=" in line)
    assert all(float(header[key]) > 0
               for key in ("exp_slope_per_km", "power_exponent", "floor_km", "source_buffer_m"))


@pytest.mark.parametrize("ring_m, text", [(45000.0, "45000"), (42500.123, None)])
def test_the_stage_reads_back_the_ring_width_the_table_was_built_for(tmp_path, ring_m, text):
    table = pd.DataFrame([("03101000", "03241001", 1.0, "fitted")], columns=["dest_ags", "origin_ags", "weight", "source"])
    facts = {"exp_slope_per_km": 0.0480312345, "power_exponent": 1.6, "floor_km": 2.0, "source_buffer_m": ring_m}
    path = tmp_path / "weights.csv"
    B.write_table(path, "Title", [], facts, table, published=date(2027, 1, 2), retrieved=date(2027, 3, 4))
    assert load_weights(path).source_buffer_m == ring_m
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "# exp_slope_per_km=0.0480312" in lines
    assert any("Published 2027-01-02" in line and "retrieved 2027-03-04" in line for line in lines)
    if text:
        assert "# source_buffer_m=" + text in lines     # a rebuild for the default ring keeps the committed header


def test_committed_official_rows_equal_the_flows_and_split_in_proportion():
    w = read_weights()
    flows = pd.read_csv(FLOWS, comment="#", dtype={"dest_ags": str, "origin_ags": str})
    in_table = flows.merge(w[["dest_ags", "origin_ags"]], on=["dest_ags", "origin_ags"])
    official = w[w.source == "official"].merge(flows, on=["dest_ags", "origin_ags"], how="outer", indicator=True)
    official = official[official.source == "official"]
    assert official["_merge"].eq("both").all()
    # the official rows are exactly the published flows whose pair is in the weight table
    assert len(official) == len(in_table)
    # within a (workplace, home Kreis) group the official weights are proportional to the persons
    ratio = (official.weight / official.persons).groupby([official.dest_ags, official.origin_ags.str[:5]])
    assert ((ratio.max() - ratio.min()) / ratio.max()).max() < 1e-5
