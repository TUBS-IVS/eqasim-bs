"""Tests for braunschweig.synthesis.shift_days.place_fit and scripts/estimate_shift_place_weight.py
(issue #709, shift-days part 1, task 3b)."""
import importlib.util
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.shift_days import place_fit as F

REPO = Path(__file__).resolve().parents[1]
TYPES_CSV = REPO / "eqasim-data" / "data" / "braunschweig" / "svb" / "shift_place_types.csv"


def _units(intercept, slope, shares=(0.0, 0.1, 0.2, 0.4, 0.6, 0.8), noise=None, shift_class="early"):
    """Units on the line share = intercept + slope x shift_weight_share (optionally with fixed noise)."""
    x = np.array(shares, dtype=float)
    y = intercept + slope * x
    if noise is not None:
        y = y + np.array(noise, dtype=float)
    return pd.DataFrame({"unit": ["u%d" % i for i in range(len(x))], "shift_class": shift_class,
                         "n_effective": 100.0, "share": y, "shift_weight_share": x})


SHARES = (0.0, 0.1, 0.2, 0.4, 0.6, 0.8)


def _noise(scale, shares=SHARES):
    """Fixed noise orthogonal to a constant and to x: the fitted line stays the true one, only its errors grow."""
    x = np.array(shares, dtype=float)
    design = np.column_stack([np.ones_like(x), x])
    raw = np.random.default_rng(3).normal(size=len(x))
    raw = raw - design @ np.linalg.lstsq(design, raw, rcond=None)[0]
    return scale * raw / np.sqrt((raw ** 2).mean())


def _row(fit, shift_class="early"):
    return fit[fit["shift_class"] == shift_class].iloc[0]


# ------------------------------------------------------------------------------ the rule
def test_a_rising_line_with_a_positive_ordinary_rate_gives_the_point_ratio():
    row = _row(F.fit_place_rates(_units(0.04, 0.20)))
    assert row["status"] == F.OK
    assert row["rate_ordinary"] == pytest.approx(0.04)
    assert row["rate_shift"] == pytest.approx(0.24)
    assert row["weight"] == pytest.approx(6.0)
    assert not row["bound_in_force"]
    # so much noise that the intercept cannot be told from zero: the point ratio still stands
    noisy = F.fit_place_rates(_units(0.04, 0.20, noise=_noise(0.03)))
    row = _row(noisy)
    assert row["rate_ordinary"] - 1.96 * row["se_ordinary"] < 0
    assert row["status"] == F.OK
    assert row["weight"] == pytest.approx(row["rate_shift"] / row["rate_ordinary"])
    assert not row["bound_in_force"]


def test_a_rising_line_that_meets_zero_early_takes_the_bound():
    row = _row(F.fit_place_rates(_units(-0.01, 0.14)))
    assert row["status"] == F.BOUND == "ordinary_rate_not_positive"
    assert row["weight"] == 50.0
    assert row["bound_in_force"]
    assert row["rate_ordinary"] == pytest.approx(-0.01)  # the raw fit stays readable


def test_the_bound_is_configurable_and_a_point_ratio_above_it_is_cut():
    assert _row(F.fit_place_rates(_units(-0.01, 0.14), max_weight=20.0))["weight"] == 20.0
    assert _row(F.fit_place_rates(_units(0.001, 0.2), max_weight=50.0))["weight"] == 50.0


def test_the_weight_is_never_below_one():
    # rate at shift places 0.04 + (-0.0) is flat; build a rising line whose ratio is just above one
    row = _row(F.fit_place_rates(_units(0.30, 0.05)))
    assert row["status"] == F.OK
    assert row["weight"] >= 1.0


def test_a_flat_line_is_no_evidence_and_gets_no_weight():
    row = _row(F.fit_place_rates(_units(0.02, 0.0, noise=_noise(0.004))))
    assert row["status"] == F.NO_EVIDENCE
    assert np.isnan(row["weight"])
    assert not row["bound_in_force"]


def test_a_falling_line_is_no_evidence():
    row = _row(F.fit_place_rates(_units(0.10, -0.08)))
    assert row["status"] == F.NO_EVIDENCE
    assert np.isnan(row["weight"])


def test_no_variation_in_the_shift_share_is_not_identified():
    row = _row(F.fit_place_rates(_units(0.04, 0.2, shares=(0.3,) * 5)))
    assert row["status"] == F.NOT_IDENTIFIED
    assert np.isnan(row["weight"])
    # fewer than three units
    row = _row(F.fit_place_rates(_units(0.04, 0.2, shares=(0.1, 0.5))))
    assert row["status"] == F.NOT_IDENTIFIED


def test_a_shift_rate_above_one_is_not_identified():
    row = _row(F.fit_place_rates(_units(0.5, 0.8)))  # rate at shift places 1.3
    assert row["status"] == F.NOT_IDENTIFIED
    assert np.isnan(row["weight"])


def test_the_intercept_flag_is_set_only_when_it_is_clearly_negative():
    clear = _row(F.fit_place_rates(_units(-0.05, 0.3, noise=_noise(0.001))))
    assert clear["status"] == F.BOUND and clear["intercept_significantly_negative"]
    marginal = _row(F.fit_place_rates(_units(-0.01, 0.14, noise=_noise(0.01))))
    assert marginal["status"] == F.BOUND and not marginal["intercept_significantly_negative"]


def test_each_class_is_fitted_on_its_own_rows():
    both = pd.concat([_units(0.04, 0.2, shift_class="early"), _units(-0.01, 0.14, shift_class="late")])
    fit = F.fit_place_rates(both)
    assert fit["shift_class"].tolist() == ["early", "late"]
    assert _row(fit, "early")["status"] == F.OK and _row(fit, "late")["status"] == F.BOUND


# ------------------------------------------------------------------------------ the weights table
def _fit(early_status_line, late_status_line):
    return F.fit_place_rates(pd.concat([_units(*early_status_line, shift_class="early"),
                                        _units(*late_status_line, shift_class="late")]))


def test_evening_copies_the_late_row_and_has_no_weight_when_late_has_none():
    weights = F.weights_table(_fit((0.04, 0.2), (-0.01, 0.14))).set_index("shift_class")
    assert weights.loc["evening", "weight"] == weights.loc["late", "weight"] == 50.0
    assert weights.loc["evening", "source"] == "late weight (ASSUMPTION)"
    none_late = F.weights_table(_fit((0.04, 0.2), (0.10, -0.08))).set_index("shift_class")
    assert np.isnan(none_late.loc["late", "weight"]) and np.isnan(none_late.loc["evening", "weight"])
    assert none_late.loc["evening", "status"] == F.NO_EVIDENCE


def test_a_capped_class_has_the_source_assumption_at_cap():
    weights = F.weights_table(_fit((0.04, 0.2), (-0.01, 0.14))).set_index("shift_class")
    assert weights.loc["early", "source"] == "fit"
    assert weights.loc["late", "source"] == "assumption_at_cap"
    assert weights.loc["late", "rate_ordinary"] == pytest.approx(-0.01)


def test_leave_one_out_refits_each_class_without_each_unit():
    early = _units(0.05, 0.2, shares=(0.0, 0.2, 0.4, 0.6))                      # four units, an exact line
    late = _units(0.02, 0.1, shares=(0.0, 0.3, 0.6), shift_class="late")       # three units: two left after one is out
    table = F.leave_one_out(pd.concat([early, late], ignore_index=True), max_weight=50.0)
    assert list(table.columns) == F.LEAVE_ONE_OUT_COLUMNS
    assert sorted(map(tuple, table[["left_out_unit", "shift_class"]].values.tolist())) == [
        ("u0", "early"), ("u0", "late"), ("u1", "early"), ("u1", "late"), ("u2", "early"), ("u2", "late"),
        ("u3", "early")]
    early_rows = table[table["shift_class"] == "early"]
    assert (early_rows["status"] == F.OK).all()
    assert early_rows["weight"].to_numpy() == pytest.approx([5.0] * 4)
    assert (table.loc[table["shift_class"] == "late", "status"] == F.NOT_IDENTIFIED).all()


# ------------------------------------------------------------------------------ the fit frame
def _destination(rows):
    return pd.DataFrame(rows, columns=["unit_kind", "unit_id", "n_effective", "share_early", "share_late",
                                       "share_evening"])


def test_only_municipality_and_district_rest_rows_enter_the_fit():
    table = _destination([
        ("group", "wolfsburg", 234.0, 0.1, 0.1, 0.0),
        ("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
        ("district_rest", "03151_rest", 72.0, 0.2, 0.1, 0.0),
        ("business_only", "business_only", 67.0, 0.3, 0.1, 0.0),
        ("outside", "outside", 158.0, 0.3, 0.1, 0.0),
        ("unknown", "unknown", 19.0, 0.3, 0.1, 0.0)])
    shares = pd.DataFrame({"unit_kind": ["municipality", "district_rest"], "unit_id": ["03103000", "03151_rest"],
                           "shift_weight_share": [0.5, 0.1]})
    frame = F.fit_frame(table, shares, classes=("early", "late"))
    assert sorted(frame["unit"].unique()) == ["03103000", "03151_rest"]
    assert sorted(frame["shift_class"].unique()) == ["early", "late"]
    assert len(frame) == 4


def test_units_left_out_are_recorded_per_class_with_the_reason(caplog):
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("district_rest", "03101_rest", 0.0, np.nan, np.nan, np.nan),
                          ("district_rest", "03151_rest", 72.0, 0.2, 0.1, 0.0),
                          ("district_rest", "03153_rest", 50.0, 0.2, np.nan, 0.0)])
    shares = pd.DataFrame({"unit_kind": ["municipality", "district_rest", "district_rest", "district_rest"],
                           "unit_id": ["03103000", "03101_rest", "03151_rest", "03153_rest"],
                           "shift_weight_share": [0.5, 0.3, np.nan, 0.2]})
    with caplog.at_level(logging.WARNING):
        frame = F.fit_frame(table, shares, classes=("early", "late"))
    assert sorted(map(tuple, frame[["unit", "shift_class"]].values.tolist())) == [
        ("03103000", "early"), ("03103000", "late"), ("03153_rest", "early")]
    assert frame.attrs["left_out"] == [
        {"unit": "03101_rest", "shift_class": "early", "reason": F.REASON_NO_RESPONDENTS},
        {"unit": "03101_rest", "shift_class": "late", "reason": F.REASON_NO_RESPONDENTS},
        {"unit": "03151_rest", "shift_class": "early", "reason": F.REASON_NO_BUILDING_WEIGHT},
        {"unit": "03151_rest", "shift_class": "late", "reason": F.REASON_NO_BUILDING_WEIGHT},
        {"unit": "03153_rest", "shift_class": "late", "reason": F.REASON_NO_CLASS_SHARE}]
    assert "03101_rest" in caplog.text and "03153_rest" in caplog.text


def test_excluded_units_are_dropped_by_id():
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("municipality", "03102000", 290.0, 0.1, 0.1, 0.0),
                          ("municipality", "03101000", 650.0, 0.1, 0.1, 0.0)])
    shares = pd.DataFrame({"unit_kind": "municipality", "unit_id": ["03103000", "03102000", "03101000"],
                           "shift_weight_share": [0.5, 0.4, 0.3]})
    frame = F.fit_frame(table, shares, classes=("early",), exclude_units=("03103000", "03102000"))
    assert frame["unit"].tolist() == ["03101000"]


# ------------------------------------------------------------------------------ the weight share
PLACE_TYPES = pd.DataFrame({"bosserhof_class": ["industrial operations production", "hospitals", "normal office",
                                                "retail small scale"],
                            "place_type": ["production", "care", "other", "other"]})
UNITS = pd.DataFrame({"unit_kind": ["municipality", "district_rest", "district_rest"],
                      "unit_id": ["03103000", "03151_rest", "03101_rest"]})


def _buildings(rows):
    return pd.DataFrame(rows, columns=["bosserhof_class", "municipality", "work_weight"])


def test_the_weight_share_counts_positive_building_weight_only():
    buildings = _buildings([
        ("industrial operations production", "03103000", 30.0),
        ("normal office", "03103000", 70.0),
        ("hospitals", "03103000", 0.0),             # zero weight: no part of the share
        ("industrial operations production", "03103000", -5.0),  # non-positive: no part of the share
        ("hospitals", "03151040", 10.0),            # a municipality of the district rest 03151
        ("retail small scale", "03151012", 30.0)])
    out = F.shift_weight_share_by_unit(buildings, PLACE_TYPES, UNITS).set_index("unit_id")
    assert out.loc["03103000", "shift_weight_share"] == pytest.approx(0.30)
    assert out.loc["03151_rest", "shift_weight_share"] == pytest.approx(0.25)
    assert out.loc["03151_rest", "positive_weight"] == pytest.approx(40.0)
    assert np.isnan(out.loc["03101_rest", "shift_weight_share"])  # no weight at all in the unit


def test_a_use_class_missing_from_the_type_table_raises_and_names_it():
    buildings = _buildings([("some new class", "03103000", 5.0), ("normal office", "03103000", 5.0)])
    with pytest.raises(ValueError, match="some new class"):
        F.shift_weight_share_by_unit(buildings, PLACE_TYPES, UNITS)


def test_a_place_type_outside_the_four_raises_and_names_the_use_class(tmp_path):
    path = tmp_path / "types.csv"
    path.write_text("# header\nbosserhof_class,place_type\nhospitals,care\nwholesale,logistic\n", encoding="utf-8")
    with pytest.raises(ValueError, match="wholesale"):
        F.read_place_types(path)


def test_buildings_without_a_municipality_raise_above_the_configured_rate():
    rows = [("normal office", "03103000", 10.0)] * 9 + [("normal office", None, 10.0)]
    out = F.shift_weight_share_by_unit(_buildings(rows), PLACE_TYPES, UNITS, max_unmapped_rate=0.2)
    assert out.attrs["n_unmapped"] == 1
    with pytest.raises(ValueError, match="without a municipality"):
        F.shift_weight_share_by_unit(_buildings(rows), PLACE_TYPES, UNITS, max_unmapped_rate=0.05)


def test_the_committed_type_table_maps_exactly_the_shift_use_classes_to_shift_places():
    types = F.read_place_types(TYPES_CSV)
    assert types["bosserhof_class"].is_unique
    shift = types[types["place_type"].isin(F.SHIFT_PLACE_TYPES)].set_index("bosserhof_class")["place_type"].to_dict()
    assert shift == {
        "industrial operations production": "production", "highly productive industries machine material or space intensive": "production",
        "yards depots storage areas construction yards": "logistics", "transport": "logistics", "wholesale": "logistics",
        "hospitals": "care", "nursing homes": "care"}
    # the owner's decision of 2 December 2026: retail and hospitality are ordinary places
    others = types.set_index("bosserhof_class")["place_type"]
    for name in ("retail small scale", "hotels", "restaurants gastronomy", "hypermarkets superstores"):
        assert others[name] == "other"


# ------------------------------------------------------------------------------ the script
def _script():
    spec = importlib.util.spec_from_file_location("estimate_shift_place_weight",
                                                  REPO / "scripts" / "estimate_shift_place_weight.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_refuses_to_run_without_a_named_building_file(tmp_path):
    script = _script()
    with pytest.raises(SystemExit):
        script.main(["--out-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        script.main(["--out-dir", str(tmp_path), "--buildings", str(tmp_path / "b.gpkg")])  # no ledger named


def test_a_class_without_a_single_usable_unit_is_not_identified_and_keeps_the_other_fit():
    # early has valid shares in every unit; late is missing everywhere (as after fit_frame drops them)
    early = _units(0.04, 0.2, shift_class="early")
    frame = pd.concat([early, early.iloc[:0].assign(shift_class="late")], ignore_index=True)
    weights = F.weights_table(F.fit_place_rates(frame)).set_index("shift_class")
    assert weights.loc["early", "status"] == F.OK and weights.loc["early", "source"] == "fit"
    assert weights.loc["late", "status"] == F.NOT_IDENTIFIED
    assert np.isnan(weights.loc["late", "weight"]) and np.isnan(weights.loc["evening", "weight"])
    assert weights.loc["evening", "status"] == F.NOT_IDENTIFIED


def test_the_fit_of_a_frame_with_no_late_share_in_any_unit_still_gives_every_class():
    table = _destination([("municipality", "03103000", 234.0, 0.1, np.nan, 0.0),
                          ("municipality", "03102000", 290.0, 0.2, np.nan, 0.0),
                          ("municipality", "03101000", 650.0, 0.3, np.nan, 0.0)])
    shares = pd.DataFrame({"unit_kind": "municipality", "unit_id": ["03103000", "03102000", "03101000"],
                           "shift_weight_share": [0.5, 0.4, 0.3]})
    frame = F.fit_frame(table, shares, classes=("early", "late"))
    weights = F.weights_table(F.fit_place_rates(frame))
    assert weights["shift_class"].tolist() == ["early", "late", "evening"]
    assert weights.set_index("shift_class").loc["late", "status"] == F.NOT_IDENTIFIED


# ------------------------------------------------------------------------------ plant cities
ALL_MUNICIPALITIES = ["03101000", "03102000", "03103000", "03151010"]


def test_the_plant_cities_are_excluded_by_municipality_id():
    script = _script()
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("municipality", "03102000", 290.0, 0.1, 0.1, 0.0),
                          ("district_rest", "03102_rest", 0.0, np.nan, np.nan, np.nan)])
    assert script.plant_city_exclusions(table, ALL_MUNICIPALITIES) == ("03102000", "03103000")


def test_a_plant_city_alone_in_its_rest_row_excludes_the_rest_row_and_the_fit_runs():
    # a high --min-municipality-workers folded Salzgitter into 03102_rest; the district has no other municipality
    script = _script()
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("municipality", "03101000", 650.0, 0.2, 0.2, 0.0),
                          ("municipality", "03151010", 300.0, 0.3, 0.3, 0.0),
                          ("municipality", "03154000", 280.0, 0.35, 0.3, 0.0),
                          ("district_rest", "03102_rest", 55.0, 0.15, 0.1, 0.0)])
    exclusions = script.plant_city_exclusions(table, ALL_MUNICIPALITIES + ["03154000"])
    assert exclusions == ("03102_rest", "03103000")
    shares = pd.DataFrame({"unit_kind": ["municipality"] * 4 + ["district_rest"],
                           "unit_id": ["03103000", "03101000", "03151010", "03154000", "03102_rest"],
                           "shift_weight_share": [0.5, 0.1, 0.2, 0.3, 0.4]})
    frame = F.fit_frame(table, shares, classes=("early", "late"), exclude_units=exclusions)
    assert sorted(frame["unit"].unique()) == ["03101000", "03151010", "03154000"]
    assert sorted(frame.attrs["excluded"]) == ["03102_rest", "03103000"]
    assert not F.weights_table(F.fit_place_rates(frame)).empty


def test_a_plant_city_in_a_rest_row_with_another_municipality_raises():
    script = _script()
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("district_rest", "03102_rest", 55.0, 0.1, 0.1, 0.0)])
    with pytest.raises(ValueError, match=r"no table was written.*03102000 sits in district rest row 03102_rest, "
                                         r"which also holds the municipalities \['03102999'\]"):
        script.plant_city_exclusions(table, ALL_MUNICIPALITIES + ["03102999"])


def test_a_plant_city_missing_from_the_destination_table_raises_with_its_own_message():
    script = _script()
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("district_rest", "03102_rest", 0.0, np.nan, np.nan, np.nan)])
    with pytest.raises(ValueError, match=r"no table was written.*03102000 is missing from the destination table"):
        script.plant_city_exclusions(table, ALL_MUNICIPALITIES)


def test_a_plant_city_in_a_rest_row_but_not_in_the_building_file_raises():
    script = _script()
    table = _destination([("municipality", "03103000", 234.0, 0.1, 0.1, 0.0),
                          ("district_rest", "03102_rest", 55.0, 0.1, 0.1, 0.0)])
    with pytest.raises(ValueError, match="03102000 sits in district rest row 03102_rest but is not in the municipality"):
        script.plant_city_exclusions(table, ["03101000", "03103000"])
