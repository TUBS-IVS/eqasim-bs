"""Holder enrichment must leave sampled stock intact and respect survey coverage."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, ZGB_KREISE_AGS5
from braunschweig.synthesis.vehicles.holder import adjust_company, apply_holder
from braunschweig.synthesis.vehicles.residential_parking import DISTRICT_FILE
from scripts.build_mid_holder import (
    _national, build, district_company_comparison, mid_cars, regional_targets, srv_cars,
)

DATA = Path(__file__).resolve().parents[1] / "eqasim-data/data"
DERIVED = DATA / "braunschweig/kba/derived"


def test_intercept_preserves_other_and_odds_ratios():
    q = np.array([0.1, 0.4])
    other = np.array([0.05, 0.5])
    adjusted = adjust_company(q, other, 0.6)
    assert np.average(adjusted, weights=1 - other) == pytest.approx(0.6)
    odds = adjusted / (1 - adjusted)
    assert odds[1] / odds[0] == pytest.approx(6)
    with pytest.raises(ValueError):
        adjust_company(q, other, 1)


def test_mid_denominators_and_invalid_input():
    cars = pd.DataFrame(dict(H_ID=[1, 1, 2, 3, 4, 5], A_ID=[1, 2, 1, 1, 1, 1],
                             A_HALTER=[1, 2, 3, 9, 101, 202], A_GEW=[1, 2, 3, 4, 5, 6],
                             A_ANTRIEB=[1, 4, 5, 6, 1, 2], seg_kba=7,
                             oek_status=4, RegioStaR7=73))
    hh = pd.DataFrame(dict(H_ID=[1, 2, 3, 4, 5, 6], H_GEW=1, H_ANZAUTO=[2, 1, 1, 1, 1, 1]))
    valid, audit = mid_cars(cars, hh)
    assert valid.groupby("powertrain").weight.sum().to_dict() == {"petrol": 1, "phev": 2, "bev": 3}
    assert audit["unmatched_households"] == 1
    assert audit["item_missing"] == 1 and audit["structural"] == 2
    with pytest.raises(ValueError, match="weight"):
        mid_cars(cars.assign(A_GEW=np.inf), hh)
    with pytest.raises(ValueError, match="duplicate"):
        mid_cars(pd.concat([cars, cars.iloc[:1]]), hh)


def test_unsupported_refinements_leave_a_usable_national_parent():
    frame = pd.DataFrame(dict(hh=np.arange(90), weight=1., powertrain="petrol",
                              segment="suv", economic_status="high", raumtyp=72,
                              holder=["company", "private", "other"] * 30))
    result = _national(frame, {})
    assert result.level.tolist() == ["national"]
    assert result.raumtyp.tolist() == ["all"]


def test_srv_reshaping_keeps_weights_and_excludes_inactive_and_unknown():
    households = pd.DataFrame(dict(HHNR=[10, 11], AGS=3101000, ST_CODE=173,
                                   REGIOSTAR7=72, GEWICHT_HH_ZENSUS=[4., 7.],
                                   V_ANZ_PKW=[4, 2], E_ANZ_PKW_DIENST=[2, 1],
                                   E_ANZ_PKW_PRIV=[2, 1], V_ANZ_PKW_EANTRIEB=[0, 1],
                                   V_PKWART1=[1, 2], V_PKWART2=[2, 1], V_PKWART3=[2, -8],
                                   V_ZUL1=[1, 2], V_ZUL2=[3, 1], V_ZUL3=[-8, -8],
                                   V_ANTRIEB1=[1, 6], V_ANTRIEB2=[1, 5], V_ANTRIEB3=[1, -8]))
    cars, audit = srv_cars(households)
    assert audit["reported"] == 6 and audit["detailed"] == 5
    assert audit["deregistered"] == audit["unknown_registration"] == 1
    assert cars.groupby("powertrain").weight.sum().to_dict() == {"petrol": 4, "bev": 7, "hybrid": 7}
    assert cars.loc[cars.elsewhere, "holder"].tolist() == ["company"]


def test_company_comparison_common_base():
    households = pd.DataFrame(dict(HHNR=[10, 11], AGS=["03102000", "3102000"], ST_CODE=173,
                                   REGIOSTAR7=72, GEWICHT_HH_ZENSUS=[2., 1.],
                                   V_ANZ_PKW=[2, 2], E_ANZ_PKW_DIENST=[1, 1],
                                   E_ANZ_PKW_PRIV=1, V_ANZ_PKW_EANTRIEB=0,
                                   V_PKWART1=1, V_PKWART2=2, V_PKWART3=-8,
                                   V_ZUL1=1, V_ZUL2=[2, 3], V_ZUL3=-8,
                                   V_ANTRIEB1=1, V_ANTRIEB2=1, V_ANTRIEB3=-8))
    districts = pd.DataFrame(dict(kreis_ags5=["03102", "03103"], weighted_n=[66, 56],
                                  raw_n=[371, 226], private_holder_pct=[84, 94],
                                  company_holder_pct=[11, 5]))
    active, _ = srv_cars(households)
    report = district_company_comparison(active, households, districts)
    row = report.loc["03102"]
    assert row.srv_share == pytest.approx(2 / 5)
    assert row.mid_share == pytest.approx(11 / 95)
    assert row.effective_households == pytest.approx(25 / 17)
    assert pd.isna(report.loc["03103", "srv_share"])
    assert row.srv_raw_n == 3 and row.srv_weighted_n == 5
    assert row.mid_raw_n == 371 and row.mid_weighted_n == 66
    assert row.srv_minus_mid_pp == pytest.approx(100 * (2 / 5 - 11 / 95))
    assert pd.isna(report.loc["03103", "srv_minus_mid_pp"])


@pytest.mark.parametrize("duplicate", [False, True], ids=["missing", "duplicate"])
def test_offline_builder_rejects_incomplete_district_controls(tmp_path, duplicate):
    districts = pd.DataFrame(dict(kreis_ags5=ZGB_KREISE_AGS5, weighted_n=66, raw_n=371,
                                  private_parking_pct=75, private_holder_pct=84, company_holder_pct=11))
    districts = pd.concat([districts, districts.iloc[:1]]) if duplicate else districts.iloc[1:]
    controls = tmp_path / KBA_SUBDIR / DISTRICT_FILE
    controls.parent.mkdir(parents=True)
    districts.to_csv(controls, index=False)
    with pytest.raises(ValueError, match="Invalid published district car controls"):
        build(tmp_path / "mid", tmp_path / "srv", tmp_path)


def test_regional_parent_only_uses_unassigned_observations():
    # 40 independent households in stratum 1. Two thin strata can pool.
    frame = pd.DataFrame(dict(hh=np.arange(80), weight=1., powertrain="petrol",
                              stratum=[1] * 40 + [2] * 20 + [3] * 20, area=72,
                              holder=["company"] * 30 + ["private"] * 10
                              + (["company"] * 4 + ["private"] * 16) * 2))
    targets = regional_targets(frame, ["stratum", "area"])
    assert [row["share"] for row in targets] == pytest.approx([0.75, 0.2])
    assert [row["n"] for row in targets] == [40, 40]
    # 40 households with one very large weight also fail effective support.
    skewed = frame.copy()
    skewed.loc[79, "weight"] = 100
    assert len(regional_targets(skewed, ["stratum", "area"])) == 1
    # The remaining 40 vehicles only represent 20 independent households.
    frame.loc[60:, "hh"] -= 20
    assert len(regional_targets(frame, ["stratum", "area"])) == 1


def test_real_aggregates_enrich_only_holders_and_reproduce_under_permutation():
    n = 4000
    cars = pd.DataFrame(dict(household_id=np.arange(n) // 2, car_slot=np.arange(n) % 2,
                             ags8=["03101000"] * (n // 2) + ["03103000"] * (n // 2),
                             economic_status="high", raumtyp=72, segment="suv",
                             powertrain=["petrol", "diesel"] * (n // 2)))
    state = np.random.get_state()
    out = apply_holder(cars, DATA, 1234)
    np.testing.assert_equal(state, np.random.get_state())
    pd.testing.assert_frame_equal(out[cars.columns], cars)
    assert set(out.columns) - set(cars.columns) == {"holder_type", "holder_source_level"}
    assert set(out.holder_type) == {"private", "company", "other"}
    assert out.iloc[:n // 2].holder_source_level.str.contains("srv").all()
    assert not out.iloc[n // 2:].holder_source_level.str.contains("srv").any()
    assert not out.holder_source_level.str.startswith("national").any()
    summary = out.attrs["holder_summary"]
    assert summary["covered"] == n // 2
    assert summary["expected"]["other"] == pytest.approx(summary["mid_other"])
    neutral = apply_holder(cars.assign(ags8="03103000"), DATA, 1234)
    assert (out.holder_type.eq("other") == neutral.holder_type.eq("other")).all()
    targets = json.loads((DERIVED / "srv2023_holder.json").read_text())["targets"]
    for cell in summary["regional_cells"]:
        target = next(r for r in targets if r["powertrain"] == cell["powertrain"])
        assert cell["expected_rate"] == pytest.approx(target["share"])
        assert cell["n"] == n // 4
        assert 0 < cell["sampled_rate"] < 1
    assert len(summary["regional_cells"]) == 2
    assert 0 < summary["registration"]["expected_elsewhere"] < n // 2
    assert summary["registration"]["unestimated"] >= n // 2
    assert sum(summary["sampled"].values()) == n
    pd.testing.assert_frame_equal(out, apply_holder(cars.sample(frac=1, random_state=8),
                                                   DATA, 1234).sort_index())
    with pytest.raises(ValueError, match="slot"):
        apply_holder(cars.assign(car_slot=1), DATA, 1234)
    with pytest.raises(FileNotFoundError, match="mid2023_holder"):
        apply_holder(cars, DATA / "absent", 1234)


def test_unobserved_drive_and_conflicting_targets(tmp_path):
    cars = pd.DataFrame(dict(household_id=[10, 11], car_slot=1, ags8="03101000",
                             economic_status="low", raumtyp=72, segment="suv",
                             powertrain=["hydrogen", "petrol"]))
    result = apply_holder(cars, DATA, 1234)
    assert result.holder_source_level.iloc[0] == "national"
    assert result.attrs["holder_summary"]["unsupported"] == 1
    dest = tmp_path / "braunschweig/kba/derived"
    dest.mkdir(parents=True)
    (dest / "mid2023_holder.csv").write_bytes((DERIVED / "mid2023_holder.csv").read_bytes())
    srv = json.loads((DERIVED / "srv2023_holder.json").read_text())
    srv["targets"].append(dict(srv["targets"][0], share=.5))
    (dest / "srv2023_holder.json").write_text(json.dumps(srv))
    with pytest.raises(ValueError, match="SrV holder target"):
        apply_holder(cars, tmp_path, 1234)
    srv["targets"].pop()
    srv["registration"].append(dict(srv["registration"][0], share=.1))
    (dest / "srv2023_holder.json").write_text(json.dumps(srv))
    with pytest.raises(ValueError, match="SrV registration"):
        apply_holder(cars, tmp_path, 1234)


def test_real_sources_reconcile_with_release_totals():
    national = pd.read_csv(DERIVED / "mid2023_holder.csv", comment="#").query("level == 'national'").iloc[0]
    assert national.n == 94217
    assert national.n_eff_hh <= national.n_hh <= national.n
    assert 0 < national.other < 1 and 0 < national.company < 1
    srv = json.loads((DERIVED / "srv2023_holder.json").read_text())
    assert len(srv["coverage"]) == 44 and "03103000" not in srv["coverage"]
    assert srv["audit"]["deregistered"] == 20
    pooled = {row["holder"]: row for row in srv["registration"] if row["area"] == "all"}
    assert pooled["company"]["n"] == 997
    assert pooled["private"]["n"] == 10665
    assert pooled["company"]["share"] == pytest.approx(.6768, abs=.0001)
    assert pooled["private"]["share"] == pytest.approx(.0552, abs=.0001)
