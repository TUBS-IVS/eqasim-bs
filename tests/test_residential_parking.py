"""Household, vehicle and plug-in boundaries of the residential parking model."""

import logging
from pathlib import Path
from shutil import copyfile

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.vehicles.residential_parking import (
    ACCESS, ACCESS_KEYS, KBA_SUBDIR, PARKING_FILES, apply_home_parking, parking_joint,
)
from scripts.build_mid_residential_parking import distributions, mid_samples, srv_samples


def test_mid_separate_bases_and_missing_parking():
    h = pd.DataFrame(dict(H_ID=[1, 2, 3, 4], H_GEW=[2., 3., 1., 1.],
                          H_ANZAUTO=[2, 1, 1, 0], A_LADEN=[4, 2, 1, 502],
                          RegioStaR7=73, oek_status=3, haustyp=[1, 3, 95, 4]))
    c = pd.DataFrame(dict(H_ID=[1, 1, 2, 3], A_ID=[1, 2, 1, 1], A_GEW=[1., 2., 3., 1.],
                          A_ANTRIEB=[4, 5, 1, 5], A_HALTER=[1, 2, 3, 9],
                          A_STELL=[3, 4, 9, 1], A_LADEN=[4, 4, 2, 1], anzladen=95))
    cars, households, audit = mid_samples(c, h)
    assert cars.weight.sum() == 4
    assert set(cars.outcome) == {"garage_facility", "private", "street"}
    assert households.weight.sum() == 6
    assert households.set_index("hh").loc[1, ["drive", "parking", "outcome"]].tolist() == [
        "bev", "private", "planned"]
    assert households.set_index("hh").loc[2, ["housing", "parking"]].tolist() == [
        "mehrfamilienhaus", "unknown"]
    assert audit["anzladen_unclassified"] == 4
    c.loc[1, "A_LADEN"] = 1
    with pytest.raises(ValueError, match="A_LADEN"):
        mid_samples(c, h)
    with pytest.raises(ValueError, match="A_GEW"):
        mid_samples(c.assign(A_GEW=0), h)


def test_pair_scaling_preserves_both_margins_and_neutral_classes():
    a = np.array([.15, .05, .2, .4, .2])
    b = np.array([.3, .2, .25, .25, 0.])
    joint = parking_joint(a, b, np.array([[3., .2], [.2, 2.]]))
    np.testing.assert_allclose(joint.sum(axis=1), a, atol=1e-10)
    np.testing.assert_allclose(joint.sum(axis=0), b, atol=1e-10)
    assert joint[3, 3] > .1
    # Garage facilities and other are both neutral, as are both street subtypes
    # relative to each other. Neither becomes private by recoding.
    np.testing.assert_allclose(joint[2], joint[4])
    np.testing.assert_allclose(joint[0], 3 * joint[1])
    np.testing.assert_allclose(parking_joint(a, b, np.ones((2, 2))), np.outer(a, b))


def _fleet(n):
    return pd.DataFrame(dict(
        household_id=np.repeat(np.arange(n), 3), car_slot=np.tile([0, 1, 2], n),
        vehicle_id=np.arange(n * 3), powertrain=np.tile(["bev", "petrol", "phev"], n),
        holder_type=np.tile(["private", "other", "company"], n),
        economic_status="high", raumtyp=73, kreis_ags5="03101",
        building_type_3class="ein_zweifamilienhaus", destination_tariff=8.5))


def test_committed_fleet_household_access_and_stable_slots(caplog):
    cars = _fleet(1500)
    with caplog.at_level(logging.INFO):
        result = apply_home_parking(cars, "eqasim-data/data", 1234)
    pd.testing.assert_frame_equal(cars, result[cars.columns])
    assert result.groupby("household_id").home_charging_access.nunique().eq(1).all()
    assert {"planned", "socket", "station", "none"} == set(result.home_charging_access)
    home = result.main_charging_location.eq("home_station")
    assert home.any() and result.loc[home, "home_charging_access"].eq("station").all()
    # SrV active plug-ins: company 55.63%, private 83.03%. In this fixture
    # access lies between the targets. Only the private target binds.
    shares = home.groupby(result.holder_type).mean()
    assert shares["company"] == pytest.approx(.5563, abs=.04)
    assert shares["private"] == result.home_charging_access.eq("station").mean()
    assert result.main_charging_location.eq("not_applicable").equals(cars.powertrain.eq("petrol"))
    assert "unmet" in caplog.text
    pd.testing.assert_frame_equal(
        result, apply_home_parking(cars.sample(frac=1, random_state=5),
                                   "eqasim-data/data", 1234).sort_index())
    with pytest.raises(ValueError, match="car_slot"):
        apply_home_parking(cars.assign(car_slot=0), "eqasim-data/data", 1234)


def test_committed_housing_signal_and_missing_holder_parents():
    cars = _fleet(3000).iloc[::3].drop(columns="holder_type")

    def draw(housing):
        return apply_home_parking(cars.assign(building_type_3class=housing),
                                  "eqasim-data/data", 1234)

    low = draw("ein_zweifamilienhaus")
    high = draw("mehrfamilienhaus")
    assert low.home_parking_type.eq("private").mean() > high.home_parking_type.eq("private").mean()
    assert not low.home_charging_access.equals(high.home_charging_access)
    pd.testing.assert_frame_equal(draw("sonstiges").iloc[:, -3:], draw(pd.NA).iloc[:, -3:])


def test_srv_active_pairs_one_weight_per_household_and_plugin_only():
    h = pd.DataFrame(dict(HHNR=[1, 2, 3], V_ANZ_PKW=[2, 2, 1], ST_CODE=10,
                          E_ANZ_PKW_PRIV=[2, 2, 1], E_ANZ_PKW_DIENST=0,
                          GEWICHT_HH_ZENSUS=[2., 4., 5.], V_ANZ_PKW_EANTRIEB=[1, 0, 0]))
    for slot in (1, 2, 3):
        h[f"V_PKWART{slot}"] = 1
        h[f"V_ZUL{slot}"] = 1
        h[f"V_STELLPL{slot}"] = slot
        h[f"V_ANTRIEB{slot}"] = 1
        h[f"V_LADEORT{slot}"] = -8
    h["V_ANTRIEB1"] = [6, 4, 1]
    h["V_ZUL1"] = [2, 3, 1]
    h["V_LADEORT1"] = [3, 1, -8]
    pairs, plugs, audit = srv_samples(h)
    assert audit["detailed"] == 5 and audit["deregistered"] == 1
    assert pairs.weight.tolist() == [2.]
    assert plugs[["drive", "outcome"]].values.tolist() == [["bev", "employer"]]


def test_measured_housing_split_keeps_plain_parent():
    # An unstratified area is informative even if housing is an even better
    # predictor. Excluding that parent would pool all missing building types.
    base = pd.DataFrame([
        (area, home, "station" if n < threshold else "planned")
        for area, thresholds in [("73", (95, 55)), ("74", (45, 5))]
        for home, threshold in zip(("ein_zweifamilienhaus", "mehrfamilienhaus"), thresholds)
        for n in range(100)
    ], columns=["area", "housing", "outcome"])
    base = pd.concat([base] * 5, ignore_index=True)
    table = distributions(base.assign(hh=base.index, weight=1., drive="bev",
                                      parking="private", status="high"), ACCESS_KEYS, ACCESS, {})
    plain = table.loc[table.housing.eq("all") & table.area.eq("73")]
    assert .75 in plain.station.values
    assert .95 in table.loc[table.housing.eq("ein_zweifamilienhaus"), "station"].values


def test_no_station_no_home_use(tmp_path, caplog):
    dest = tmp_path / KBA_SUBDIR
    dest.mkdir(parents=True)
    for name in PARKING_FILES:
        copyfile(Path("eqasim-data/data") / KBA_SUBDIR / name, dest / name)
    path = dest / "mid2023_home_charging.csv"
    cells = pd.read_csv(path, comment="#")
    for outcome in ("station", "planned", "socket", "none"):
        cells[outcome] = float(outcome == "planned")
        cells[outcome + "_mass"] = cells[outcome] * cells.sum_w
    cells.to_csv(path, index=False)
    cars = _fleet(20)
    with caplog.at_level(logging.INFO):
        result = apply_home_parking(cars, tmp_path, 42)
    assert result.home_charging_access.eq("planned").all()
    assert not result.main_charging_location.isin(["home_station", "unknown"]).any()
    assert "unmet" in caplog.text
    cells.loc[0, "station"] = .1
    cells.to_csv(path, index=False)
    with pytest.raises(ValueError, match="charging"):
        apply_home_parking(cars, tmp_path, 42)


def test_two_cars_with_nullable_inputs_use_pair_dependence():
    cars = _fleet(4000)
    cars = cars[cars.car_slot != 2].drop(columns="holder_type").convert_dtypes()
    cars["building_type_3class"] = pd.NA
    result = apply_home_parking(cars, "eqasim-data/data", 1234)
    parking = result.home_parking_type.eq("private").to_numpy().reshape(-1, 2)
    assert parking.all(axis=1).mean() > parking.mean(axis=0).prod() + .01
    assert result.groupby("household_id").home_charging_access.nunique().eq(1).all()
