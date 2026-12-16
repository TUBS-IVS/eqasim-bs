"""Tests for scripts/build_incommuter_origin_weights.py and the committed home-Gemeinde weight table."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_distance_targets import ZGB_KREISE

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "build_incommuter_origin_weights.py"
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


def test_combine_keeps_official_flows_and_caps_estimates():
    pairs = pd.DataFrame({"dest_ags": ["A"] * 3, "kreis": ["K"] * 3, "origin_ags": list("abc"),
                          "official": [80.0, np.nan, np.nan], "estimate": [5.0, 40.0, 10.0], "bound": [np.inf, 10.0, 10.0]})
    out = combine(pairs, rule=None).set_index("origin_ags")
    assert out.weight.round(3).to_dict() == {"a": 0.8, "b": 0.1, "c": 0.1}
    assert out.source.to_dict() == {"a": "official", "b": "fitted", "c": "fitted"}


def test_fit_recovers_a_known_distance_rule():
    # pairs simulated with exp slope 0.05 and power 1.6, seed 1, top ten disclosed per side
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
