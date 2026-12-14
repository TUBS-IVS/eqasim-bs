"""Household, vehicle and plug-in boundaries of the residential parking model."""

import logging
from pathlib import Path
from shutil import copyfile

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.vehicles import residential_parking as parking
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


def test_regional_margins_distinguish_vehicle_and_household_weights():
    # 100 BEV vehicles in 70 homes, 60 PHEVs including 10 in mixed homes.
    # Shared responses must satisfy A9 before H10 uses each household once.
    from braunschweig.synthesis.vehicles.residential_parking import regional_probabilities

    baseline = np.array([[.25, .25, .4, .1], [.70, .10, .15, .05]])
    indices = np.arange(1000) % 2
    bev = np.zeros(1000, dtype=int)
    phev = np.zeros_like(bev)
    bev[:30], bev[30:70] = 2, 1
    phev[60:120] = 1
    fitted, slot = regional_probabilities(baseline, indices, bev, phev,
                                         [(.92, .06), (.59, .27), (.19, .18)])
    answers = fitted[slot]
    for weights, expected in [(bev, [.92, .06]), (phev, [.59, .27]), (np.ones_like(bev), [.19, .18])]:
        np.testing.assert_allclose(np.average(answers[:, :2], weights=weights, axis=0), expected, atol=1e-10)
    np.testing.assert_allclose(answers.sum(axis=1), 1)
    assert (answers >= 0).all() and answers[0, 0] < answers[1, 0]
    assert len(fitted) <= 3 * len(baseline)


DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
PRIVATE = [.53, .64, .65, .90, .76, .82, .85, .84]
PLUG_RATE = (63*.92 + 23*.89)/86


def test_district_parking_joint_margins(caplog):
    rates = parking._district_controls(Path("eqasim-data/data") / KBA_SUBDIR / parking.DISTRICT_FILE)
    probs = np.array([[.2, .1, 0, .7, 0], [.4, .2, .1, .3, 0]])
    positions = np.arange(80) % 2
    plug = np.arange(80) % 10 == 0
    with caplog.at_level(logging.INFO):
        fitted, slots = parking._district_parking(
            probs, positions, plug, np.repeat(DISTRICTS, 10), rates, PLUG_RATE)
    prior = probs[positions]
    fitted = fitted[slots]
    expected = fitted[:, 3]
    by_district = expected.reshape(8, 10).mean(axis=1)
    np.testing.assert_allclose(by_district, PRIVATE, atol=1e-8, rtol=0)
    assert expected[plug].mean() == pytest.approx(PLUG_RATE, abs=1e-8)
    np.testing.assert_array_equal(fitted[prior == 0], 0)
    np.testing.assert_allclose(fitted.sum(axis=1), 1)
    np.testing.assert_allclose(fitted[:, 0], 2 * fitted[:, 1])
    assert "diagnostic" in caplog.text


def test_district_parking_missing_keys(caplog):
    probs = np.array([[.3, .1, 0, .6, 0]])
    with caplog.at_level(logging.INFO):
        fitted, slots = parking._district_parking(
            probs, np.zeros(3, dtype=int), np.ones(3, dtype=bool),
            ["03101", pd.NA, "09999"], dict(zip(DISTRICTS, PRIVATE)), PLUG_RATE)
    assert fitted[slots[0], 3] == pytest.approx(.53)
    np.testing.assert_array_equal(fitted[slots[1:]], probs[[0, 0]])
    assert "fallback=2/3" in caplog.text


def test_district_parking_one_district(caplog):
    with caplog.at_level(logging.INFO):
        fitted, slots = parking._district_parking(
            np.array([[.4, 0, 0, .6, 0]]), np.zeros(10, dtype=int), np.arange(10) == 0,
            ["03151"] * 10, dict(zip(DISTRICTS, PRIVATE)), PLUG_RATE)
    np.testing.assert_allclose(fitted[slots, 3], .90)
    assert "diagnostic" not in caplog.text


def test_district_parking_all_plug_infeasible(caplog):
    # One fixed private car and one fixed street car per district.
    probs = np.array([[.4, 0, 0, .6, 0], [1., 0, 0, 0, 0], [0, 0, 0, 1., 0]])
    positions = np.tile([1, 2] + [0] * 18, 8)
    fitted, slots = parking._district_parking(
        probs, positions, np.ones(160, dtype=bool), np.repeat(DISTRICTS, 20),
        dict(zip(DISTRICTS, PRIVATE)), PLUG_RATE)
    np.testing.assert_allclose(fitted[slots, 3].reshape(8, 20).mean(axis=1), PRIVATE, atol=1e-8)
    np.testing.assert_array_equal(fitted[slots[positions != 0]], probs[positions[positions != 0]])
    assert "district-only" in caplog.text and "residual" in caplog.text


def test_district_parking_plug_ins_with_fixed_street_parking(caplog):
    # Half of all plug-ins cannot park privately. Even 100% among the rest
    # would miss the plug-in target, while every district remains feasible.
    probs = np.array([[.4, 0, 0, .6, 0], [1., 0, 0, 0, 0]])
    positions = np.tile([1] + [0] * 19, 8)
    fitted, slots = parking._district_parking(
        probs, positions, np.arange(160) % 20 < 2, np.repeat(DISTRICTS, 20),
        dict(zip(DISTRICTS, PRIVATE)), PLUG_RATE)
    expected = fitted[slots, 3].reshape(8, 20)
    np.testing.assert_array_equal(expected[:, 0], 0)
    np.testing.assert_allclose(expected[:, 1], expected[:, 2])
    np.testing.assert_allclose(expected.mean(axis=1), PRIVATE)
    assert "district-only" in caplog.text


def test_district_parking_draw_order_and_switches():
    cars = _fleet(800)
    cars["kreis_ags5"] = np.repeat(DISTRICTS, 300)
    cars.loc[cars.household_id.mod(10).ne(0), "powertrain"] = "petrol"

    def draw(frame, regional=True, district=True):
        return apply_home_parking(frame, "eqasim-data/data", 1234, regional_targets=regional,
                                  district_targets=district, socket_unknown=True).sort_index()

    result = draw(cars)
    pd.testing.assert_frame_equal(result, draw(cars.iloc[::-1]))
    pd.testing.assert_frame_equal(result, draw(cars.sample(frac=1, random_state=5)))
    private = result.home_parking_type.eq("private")
    assert private[cars.kreis_ags5.eq("03101")].mean() < .62
    assert private[cars.kreis_ags5.eq("03151")].mean() > .83
    pd.testing.assert_frame_equal(draw(cars, False), draw(cars, False, False))
    missing = draw(cars.drop(columns="kreis_ags5"))
    pd.testing.assert_series_equal(missing.home_parking_type, draw(cars, False).home_parking_type)


def test_district_parking_invalid_controls(tmp_path):
    source = Path("eqasim-data/data") / KBA_SUBDIR / parking.DISTRICT_FILE
    data = pd.read_csv(source, comment="#", dtype={"kreis_ags5": str})
    for bad in (data.iloc[:-1], pd.concat([data, data.iloc[:1]]),
                data.assign(private_parking_pct=101), data.assign(company_holder_pct=-1)):
        bad.to_csv(tmp_path / source.name, index=False)
        with pytest.raises(ValueError):
            parking._district_controls(tmp_path / source.name)


def test_regional_parking_before_pair_draws_and_one_answer_per_home():
    # Same housing and area across both groups. Only the regional margins
    # distinguish their parking probabilities.
    cars = _fleet(6000)
    cars.loc[cars.household_id.ge(600), "powertrain"] = "petrol"
    result = apply_home_parking(cars, "eqasim-data/data", 1234, regional_targets=True,
                                district_targets=False)
    plug = result.powertrain.isin(["bev", "phev"])
    private = result.home_parking_type.eq("private")
    assert private[plug].mean() == pytest.approx((63*.92 + 23*.89)/86, abs=.03)
    assert private.mean() == pytest.approx(.76, abs=.015)
    assert result.groupby("household_id").home_charging_access.nunique().eq(1).all()
    homes = result.drop_duplicates("household_id")
    assert homes.home_charging_access.eq("station").mean() == pytest.approx(.19, abs=.02)
    assert result.loc[result.main_charging_location.eq("home_station"), "home_charging_access"].eq("station").all()
    pd.testing.assert_frame_equal(
        result, apply_home_parking(cars.sample(frac=1, random_state=5),
                                   "eqasim-data/data", 1234, regional_targets=True).sort_index())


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


def test_socket_only_location_by_drive_and_holder(caplog):
    cars = _fleet(200)
    cars.loc[cars.household_id.mod(2).eq(0), "holder_type"] = "other"
    prior = apply_home_parking(cars, "eqasim-data/data", 1234)
    with caplog.at_level(logging.INFO):
        result = apply_home_parking(cars, "eqasim-data/data", 1234, socket_unknown=True)
    pd.testing.assert_frame_equal(
        prior, apply_home_parking(cars, "eqasim-data/data", 1234, socket_unknown=False))

    socket = prior.home_charging_access.eq("socket")
    plug = cars.powertrain.isin(["bev", "phev"])
    assert prior.loc[socket & plug, "main_charging_location"].isin(
        ["public_near_home", "employer", "retail", "charging_park", "other_non_home"]).all()
    assert result.loc[socket & plug, "main_charging_location"].eq("unknown").all()
    pd.testing.assert_frame_equal(result.loc[~(socket & plug)], prior.loc[~(socket & plug)])
    pd.testing.assert_series_equal(result.home_charging_access, prior.home_charging_access)
    pd.testing.assert_series_equal(result.home_parking_type, prior.home_parking_type)
    assert result.loc[~plug, "main_charging_location"].eq("not_applicable").all()
    assert result.groupby("household_id").home_charging_access.nunique().max() == 1

    private = prior.home_parking_type.eq("private")
    assert (socket & plug & private).any() and (socket & plug & ~private).any()
    for (holder, drive), group in result.loc[plug].groupby(["holder_type", "powertrain"]):
        n = len(group)
        h = group.main_charging_location.eq("home_station").sum()
        s = socket.loc[group.index].sum()
        s_private = (socket & private).loc[group.index].sum()
        assert s > 0
        assert (f"socket sensitivity holder={holder} drive={drive} N={n} H={h} S={s} "
                f"S_private={s_private} additional=0.0%–{s / n:.1%} "
                f"scenario={h / n:.1%}–{(h + s) / n:.1%}") in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO):
        all_socket = apply_home_parking(cars.loc[socket], "eqasim-data/data", 1234,
                                       socket_unknown=True)
    assert all_socket.home_charging_access.eq("socket").all()
    assert all_socket.loc[plug.loc[socket], "main_charging_location"].eq("unknown").all()
    assert "SrV non-home" not in caplog.text


def test_socket_sensitivity_when_srv_home_use_is_unsupported(caplog):
    cars = pd.DataFrame(dict(holder="private", drive=["bev", "bev", "bev", "petrol"],
                             private_parking=[True, False, True, True], household_id=range(4), car_slot=1))
    access = np.array(["socket", "socket", "station", "socket"])
    regional = {"use": []}
    with caplog.at_level(logging.INFO):
        result = parking._locations(cars, access, regional, 1234, socket_unknown=True)
    assert result.tolist() == ["unknown", "unknown", "unknown", "not_applicable"]
    assert ("socket sensitivity holder=private drive=bev N=3 H=unknown S=2 S_private=1 "
            "additional=0.0%–66.7% scenario=unknown") in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO):
        off = parking._locations(cars, access, regional, 1234, socket_unknown=False)
    np.testing.assert_array_equal(off, result)
    assert "socket sensitivity" not in caplog.text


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
    # Structural zeros stay zero even if a published margin cannot be attained.
    from braunschweig.synthesis.vehicles.residential_parking import REGIONAL_FILE
    copyfile(Path("eqasim-data/data") / KBA_SUBDIR / REGIONAL_FILE, dest / REGIONAL_FILE)
    fitted = apply_home_parking(cars, tmp_path, 42, regional_targets=True)
    assert fitted.home_charging_access.eq("planned").all()
    assert "infeasible" in caplog.text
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
