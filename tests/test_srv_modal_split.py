"""SrV 2023 modal split over all trips (eqasim-bs#23, ADR-0317): builder on a hand-computed survey, and the committed table.

The synthetic survey: households 1-12 in Braunschweig (trip weight 1) and 13-24 in Salzgitter (weight 3), one person
each. Seven car trips per person, one in each distance band, and an eighth trip without a valid GIS length, home from
a business trip: on foot in Braunschweig, as a car passenger in Salzgitter.
"""
import importlib.util
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_modal_split as M
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE

REPO = Path(__file__).resolve().parents[1]
SRV_DIR = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
#: Same variable as the other data-gated SrV tests; the raw files are local-only, so the test skips in CI.
RAW_SRV = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(SRV_DIR.parent))) / "srv" / "srv2023_raw"
BAND_KM = (2.5, 7.5, 12.5, 17.5, 25.0, 37.5, 60.0)
PURPOSES = (1, 1, 1, 4, 4, 8, 8)


def _survey(n_salzgitter=12):
    trips, persons, households = [], [], []
    for household in range(1, 13 + n_salzgitter):
        braunschweig = household <= 12
        ags = 3101000 if braunschweig else 3102000
        weight = 1.0 if braunschweig else 3.0
        households.append((household, 97 if braunschweig else 98, ags, 1))
        persons.append((household, 1, 5 if household <= 2 else 40))
        for number, (km, purpose) in enumerate(zip(BAND_KM, PURPOSES), start=1):
            destination = 3241001 if (household, number) == (1, 7) else ags      # one trip leaves the region
            trips.append((household, 1, number, purpose, 19, 3, km * 1.3, km * 1.3, weight, 1, "WAHR", ags,
                          destination, 1.0))
        trips.append((household, 1, 8, 19, 2, 1 if braunschweig else 4, -7.0, -7.0, weight, 1, "FALSCH", ags, ags, 1.0))
    trips[14] = (*trips[14][:11], -9, *trips[14][12:])                # household 2, trip 7: start municipality unknown
    for household in range(12):                # Braunschweig, trips 1 to 3: work to business, back, work to work
        for index, destination, origin in ((0, 2, 1), (1, 1, 2), (2, 1, 1)):
            index += household * 8
            trips[index] = (*trips[index][:3], destination, origin, *trips[index][5:])
    trips.append((1, 1, 9, 8, 19, -7, 1.0, 1.0, 1.0, 1, "WAHR", 3101000, 3101000, 1.0))      # main mode unknown
    return (pd.DataFrame(trips, columns=M.TRIP_COLUMNS + ["plain_weight"]),
            pd.DataFrame(persons, columns=M.PERSON_COLUMNS), pd.DataFrame(households, columns=M.HOUSEHOLD_COLUMNS))


def _cells(table):
    return table.set_index(["dimension", "category", "mode"]).sort_index()


def test_build_table_counts_every_trip_and_splits_by_each_definition():
    table, log = M.build_table(*_survey(), ZGB_KREISE)
    cells = _cells(table)
    share, trips = cells["share"], cells["n_trips"]
    # 12 x 8 x 1 + 12 x 8 x 3 = 384 weighted trips: 12 on foot, 36 as passenger, 336 by car
    region = share["region", "all"]
    assert region.to_dict() == pytest.approx({"walk": 12 / 384, "bicycle": 0.0, "car": 336 / 384,
                                              "car_passenger": 36 / 384, "pt": 0.0, "car_combined": 372 / 384})
    assert share["kreis", "03101", "walk"] == pytest.approx(1 / 8)
    assert share["distance_band", "no_valid_length", "walk"] == pytest.approx(0.25)
    # home from a business trip is a work trip: 3 x 12 x 4 = 144 car trips and the 48 weighted trips home
    assert share["purpose_group", "work", "car"] == pytest.approx(144 / 192)
    assert share["variant", "plain_weight", "walk"] == pytest.approx(1 / 16)
    n = {key: int(trips[(*key, "car")]) for key in {(d, c) for d, c, _ in cells.index}}
    assert n["region", "all"] == 192 and n["distance_band", "0_5"] == 24
    assert n["variant", "valid_gis_length"] == n["variant", "srv_valid_trip"] == 168
    # the 24 trips home from business, and in Braunschweig 12 trips to a business place and 12 back to work
    assert n["variant", "business_only"] == 48 and n["variant", "without_business"] == 144
    assert n["variant", "both_ends_in_region"] == 190
    assert n["variant", "age_6_plus"] == 22 * 8
    # Braunschweig: work to business and back leave, work to work stays
    assert n["variant", "without_business_between_work"] == 168 and log["n_business_between_work"] == 24
    for dimension in ("kreis", "purpose_group", "distance_band"):
        assert sum(value for (d, _), value in n.items() if d == dimension) == 192
    assert log["n_end_municipality_unknown"] == 1
    assert log["n_mode_unknown"] == 1 and log["n_no_valid_length"] == 24 and log["n_purpose_unknown"] == 0
    # from 10 km on walking and cycling are one value
    assert set(share["distance_band", "10_15"].index) == {"walk_bicycle", "car", "car_passenger", "pt", "car_combined"}


def test_a_value_on_fewer_than_ten_households_stops_the_extraction():
    with pytest.raises(ValueError, match="car_passenger in the cell region/all"):      # nine passengers among 21 households
        M.build_table(*_survey(n_salzgitter=9), ZGB_KREISE)
    trips, persons, households = _survey(n_salzgitter=9)
    trips.loc[trips["E_HVM_5"] == 4, "E_HVM_5"] = 3
    with pytest.raises(ValueError, match="the cell kreis/03102"):
        M.build_table(trips, persons, households, ZGB_KREISE)


def test_clustered_share_uses_households_not_trips():
    strata = pd.Series(1, index=[1, 2, 3])
    share, se, _, _ = M.clustered_share([1, 1, 0, 0], np.ones(4), np.array([1, 1, 2, 2]), strata)
    # household residuals 0.25, -0.25 and 0 (no trip): 3 x 0.0625 = 0.1875. Independent trips would give 1/12.
    assert (share, se) == pytest.approx((0.5, np.sqrt(0.1875)))
    # two strata: the variances add, each around its own mean (household residuals 0.125 and -0.125 in both)
    _, se, _, _ = M.clustered_share([1, 0, 1, 0], [1, 1, 1, 1], np.array([1, 2, 3, 4]), pd.Series([1, 1, 2, 2], [1, 2, 3, 4]))
    assert se == pytest.approx(np.sqrt(2 * 2 * 0.03125))


def test_the_interval_is_clopper_pearson_on_the_effective_sample():
    # Four households with one car trip and one walk, two with a single trip: the effective size exceeds the ten trips and is
    # capped there. Textbook Clopper-Pearson interval for 5 of 10: 0.1871 to 0.8129.
    households = np.array([1, 1, 2, 2, 3, 3, 4, 4, 5, 6])
    _, _, low, high = M.clustered_share([1, 0] * 5, np.ones(10), households, pd.Series(1, index=range(1, 7)))
    assert (low, high) == pytest.approx((0.1871, 0.8129), abs=5e-5)


def test_a_mode_nobody_uses_keeps_an_interval():
    households = np.repeat(np.arange(10), 2)          # two trips each: ten independent units, not twenty
    share, se, low, high = M.clustered_share(np.zeros(20), np.ones(20), households, pd.Series(1, index=range(10)))
    assert (share, se, low) == (0.0, 0.0, 0.0)
    assert high == pytest.approx(1 - 0.025 ** (1 / 10))


@pytest.mark.parametrize("damage, message", [
    (lambda t, p, h: t.__setitem__("MITTL_WERKTAG", 2), "average weekday"),
    (lambda t, p, h: t.__setitem__("WNR", 1), "duplicate"),
    (lambda t, p, h: t.__setitem__("GEWICHT_W_ZENSUS", -6.0), "weights"),
    (lambda t, p, h: h.__setitem__("AGS", -9), "municipality"),
    (lambda t, p, h: t.__setitem__("E_WEG_GUELTIG", "x"), "E_WEG_GUELTIG"),
])
def test_invalid_survey_input_stops_the_extraction(damage, message):
    survey = _survey()
    damage(*survey)
    with pytest.raises(ValueError, match=message):
        M.build_table(*survey, ZGB_KREISE)


def test_load_table_rejects_shares_that_do_not_add_up(tmp_path):
    table, _ = M.build_table(*_survey(), ZGB_KREISE)
    table.loc[0, "share"] += 0.01
    table.to_csv(tmp_path / M.TABLE_FILE_NAME, index=False)
    with pytest.raises(ValueError, match="add up"):
        M.load_table(tmp_path)


def test_committed_table_pins():
    """Values of the table written on 2027-01-02; a change here says that the committed reference changed."""
    table = M.load_table(SRV_DIR)
    cells = _cells(table)
    region = cells.loc[("region", "all")]
    assert region["share"].round(4).to_dict() == {"walk": 0.2568, "bicycle": 0.1528, "car": 0.4174,
                                                  "car_passenger": 0.1074, "pt": 0.0656, "car_combined": 0.5248}
    assert region["se"].round(4).to_dict() == {"walk": 0.0049, "bicycle": 0.0047, "car": 0.0055,
                                               "car_passenger": 0.0030, "pt": 0.0026, "car_combined": 0.0060}
    assert region.loc["car_combined", ["ci95_low", "ci95_high"]].tolist() == pytest.approx([0.5130, 0.5365], abs=5e-5)
    assert (region["n_trips"] == 58101).all() and (region["n_households"] == 7355).all()
    # the 51.69 % quoted for the run of 5 December 2026 is the plain expansion weight, all five modes of it
    assert cells.loc[("variant", "plain_weight")]["share"].round(4).to_dict() == {
        "walk": 0.2588, "bicycle": 0.1582, "car": 0.4129, "car_passenger": 0.1039, "pt": 0.0660, "car_combined": 0.5169}
    assert set(table.loc[table["dimension"] == "kreis", "category"]) == set(ZGB_KREISE) - {"03103"}
    one_mode = table[table["mode"] == "car"].groupby("dimension")["n_trips"].sum()
    assert one_mode[["kreis", "distance_band"]].tolist() == [58101] * 2
    assert cells.loc[("variant", "without_business_between_work", "car_combined"), "share"] == pytest.approx(0.5235, abs=5e-5)


def _extractor():
    spec = importlib.util.spec_from_file_location("extract_srv_modal_split", REPO / "scripts" / "extract_srv_modal_split.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_plain_weight_run_cannot_overwrite_the_committed_table(tmp_path):
    with pytest.raises(SystemExit):
        _extractor().main(["--raw", str(tmp_path), "--plain-weight"])


@pytest.mark.skipif(not (RAW_SRV / "SrV2023_Wege.csv").is_file(), reason="the SrV raw microdata is local-only")
def test_the_committed_table_is_what_the_extractor_makes_of_the_raw_data(tmp_path):
    assert _extractor().main(["--raw", str(RAW_SRV), "--out-dir", str(tmp_path)]) == 0
    written, committed = [(folder / M.TABLE_FILE_NAME).read_text(encoding="utf-8").splitlines()[1:]
                          for folder in (tmp_path, SRV_DIR)]          # line 1 carries the date
    assert written == committed
