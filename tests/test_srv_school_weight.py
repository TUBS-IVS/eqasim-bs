"""Tests for braunschweig.calibration.srv_school_weight (issue #709, shift-days part 1, task 2)."""
import pandas as pd
import pytest

from braunschweig.calibration import srv_participation_universe as U
from braunschweig.calibration import srv_school_weight as S


def _persons():
    # one district, one age band: 6 women (4 with), 4 men (3 with), weight 1 each -> 70 % with
    rows = [("03101", 35, "f", "with")] * 4 + [("03101", 35, "f", "without")] * 2 \
         + [("03101", 35, "m", "with")] * 3 + [("03101", 35, "m", "without")] * 1
    frame = pd.DataFrame(rows, columns=["kreis", "age", "sex", "school_class"])
    frame["weight"] = 1.0
    return frame


def _census(share=0.4):
    return pd.DataFrame({"kreis": ["03101"], "age_band": ["30_39"], "share_with": [share]})


# ----------------------------------------------------------------------------- raking
def test_raking_meets_the_census_share_and_keeps_the_totals_by_sex():
    persons = _persons()
    factors = S.rake_school_weight(persons, _census(0.4))
    weight = S.apply_school_weight(persons, factors)
    assert weight[persons.school_class.eq("with")].sum() / weight.sum() == pytest.approx(0.4, abs=1e-6)
    assert weight[persons.sex.eq("f")].sum() == pytest.approx(6.0, abs=1e-6)
    assert weight[persons.sex.eq("m")].sum() == pytest.approx(4.0, abs=1e-6)


def test_persons_outside_the_bands_and_without_a_completed_degree_keep_their_weight():
    persons = pd.concat([_persons(), pd.DataFrame({
        "kreis": ["03101", "03101"], "age": [17, 35], "sex": ["f", "m"],
        "school_class": ["with", "other"], "weight": [2.0, 3.0]})], ignore_index=True)
    weight = S.apply_school_weight(persons, S.rake_school_weight(persons, _census(0.4)))
    assert weight.iloc[-2:].tolist() == [2.0, 3.0]


def test_a_cell_with_one_school_class_only_raises_and_names_the_cell():
    persons = _persons()[lambda f: f.school_class.eq("with")]
    with pytest.raises(ValueError, match="03101.*30_39"):
        S.rake_school_weight(persons, _census(0.4))


def test_a_cell_where_sex_and_school_class_coincide_raises():
    rows = [("03101", 35, "f", "with")] * 3 + [("03101", 35, "m", "without")] * 2
    persons = pd.DataFrame(rows, columns=["kreis", "age", "sex", "school_class"]).assign(weight=1.0)
    with pytest.raises(ValueError, match="03101.*30_39"):
        S.rake_school_weight(persons, _census(0.4))


def test_the_factor_table_has_one_row_per_cell_and_counts_its_persons():
    factors = S.rake_school_weight(_persons(), _census(0.4))
    assert list(factors.columns) == ["kreis", "age_band", "sex", "school_class", "factor", "n_persons"]
    counts = factors.set_index(["sex", "school_class"])["n_persons"].to_dict()
    assert counts == {("f", "with"): 4, ("f", "without"): 2, ("m", "with"): 3, ("m", "without"): 1}


def test_persons_with_a_missing_or_zero_weight_are_counted():
    persons = _persons()
    persons.loc[0, "weight"] = 0.0
    persons.loc[1, "weight"] = float("nan")
    factors = S.rake_school_weight(persons, _census(0.4))
    assert factors.attrs["n_missing_or_zero_weight"] == 2


def test_an_eligible_cell_without_a_census_row_raises_and_names_it():
    persons = _persons().assign(age=45)
    with pytest.raises(ValueError, match="03101.*40_49"):
        S.rake_school_weight(persons, _census(0.4))


def test_an_eligible_person_whose_cell_has_no_factor_row_raises():
    persons = _persons()
    factors = S.rake_school_weight(persons, _census(0.4))
    stranger = persons.iloc[[0]].assign(kreis="03102")
    with pytest.raises(ValueError, match="03102.*30_39"):
        S.school_weight_factor(stranger, factors)


def _mixed():
    """Two eligible persons and three that keep factor 1 (age 70, class other, missing age)."""
    return pd.DataFrame({"kreis": ["03101"] * 5, "age": [35, 35, 70, 35, float("nan")],
                         "sex": ["f", "m", "f", "m", "f"],
                         "school_class": ["with", "without", "with", "other", "without"]})


def test_the_factor_is_one_outside_the_bands_and_for_class_other_and_the_rate_is_logged(caplog):
    factors = S.rake_school_weight(_persons(), _census(0.4))
    with caplog.at_level("INFO", logger=S.__name__):
        factor = S.school_weight_factor(_mixed(), factors, min_eligible_share=0.0)
    assert factor.iloc[2:].tolist() == [1.0, 1.0, 1.0]
    assert factor.iloc[0] != 1.0 and factor.iloc[1] != 1.0
    assert "2/5 (40.0%)" in caplog.text


def test_the_factor_lookup_raises_below_the_eligible_floor_and_without_eligible_persons():
    factors = S.rake_school_weight(_persons(), _census(0.4))
    with pytest.raises(ValueError, match="2/5"):
        S.school_weight_factor(_mixed(), factors, min_eligible_share=0.5)
    with pytest.raises(ValueError, match="none of the 3 persons is eligible"):
        S.school_weight_factor(_mixed().iloc[2:], factors, min_eligible_share=0.0)


def test_raking_raises_without_any_cell_and_on_a_negative_weight():
    with pytest.raises(ValueError, match="no cell to rake"):
        S.rake_school_weight(_persons().assign(age=75), _census(0.4))
    persons = _persons()
    persons.loc[0, "weight"] = -1.0
    with pytest.raises(ValueError, match="1 of 10 persons have a negative weight"):
        S.rake_school_weight(persons, _census(0.4))


# ----------------------------------------------------------------------------- SrV school class
def test_srv_school_class_follows_the_codebook():
    codes = pd.Series([3, 1, 2, 4, -9, -10])
    assert S.srv_school_class(codes).tolist() == ["with", "without", "without", "other", "other", "other"]


def test_an_unknown_school_code_raises():
    with pytest.raises(ValueError, match="V_SCHULAB"):
        S.srv_school_class(pd.Series([3, 7]))


# ----------------------------------------------------------------------------- census
_BILSA4 = ["ABSCH-HAUPT", "ABSCH-REAL-01", "ABSCH-POS", "ABSCH-FHRABI",
           "ABSCH-SCHUL-X§2", "ABSCH-X-02§2"]
_BILSA3 = ["%TOTAL%", "ABSCH-ALLG", "ABSCH-SCHUL-X§1", "ABSCH-X-02§1"]


def _dataset(variable, categories, ages, kreise, cell):
    """One census dataset in the layout of the census database (row-major over ``id``)."""
    ids = ["STAG", "statistic", "content", variable, "ALTGR2", "GEOLK4"]
    dims = [["2022-05-15"], ["2000S"], ["PRS006$ID0004"], categories, ages, kreise]
    values, status = [], []
    for category in categories:
        for age in ages:
            for kreis in kreise:
                value, flag = cell(category, age, kreis)
                values.append(float(value))
                status.append(flag)
    return {"code": "DS", "id": ids, "size": [len(d) for d in dims],
            "dimension": {name: {"category": {"index": {c: i for i, c in enumerate(d)}}}
                          for name, d in zip(ids, dims)},
            "value": values, "status": status}


_ALL_AGES = ("ALT020B029", "ALT030B039", "ALT040B049", "ALT050B059", "ALT060B069")


def _document(bilsa4, bilsa3, ages=_ALL_AGES, kreise=("03101",)):
    return {"data": [
        _dataset("BILSA3", _BILSA3, list(ages), list(kreise), bilsa3),
        _dataset("BILSA4", _BILSA4, list(ages), list(kreise), bilsa4)]}


_PARTS4 = {"ABSCH-HAUPT": 40, "ABSCH-REAL-01": 30, "ABSCH-POS": 0, "ABSCH-FHRABI": 30,
           "ABSCH-SCHUL-X§2": 20, "ABSCH-X-02§2": 10}
_PARTS3 = {"%TOTAL%": 130, "ABSCH-ALLG": 100, "ABSCH-SCHUL-X§1": 20, "ABSCH-X-02§1": 10}


def _published(table):
    return lambda category, age, kreis: (table[category], "/" if table[category] == 0 else "e")


def test_census_shares_use_completed_degrees_only():
    shares = S.census_school_shares(_document(_published(_PARTS4), _published(_PARTS3)), ["03101"])
    assert list(shares.columns) == ["kreis", "age_band", "n_with", "n_completed", "share_with"]
    row = shares.set_index(["kreis", "age_band"]).loc[("03101", "30_39")]
    assert (row["n_with"], row["n_completed"]) == (30.0, 100.0)
    assert row["share_with"] == pytest.approx(0.30)


def test_an_unpublished_census_cell_raises_and_names_it():
    def bilsa3(category, age, kreis):
        if category == "ABSCH-ALLG" and age == "ALT030B039":
            return 0, "/"
        return _published(_PARTS3)(category, age, kreis)
    with pytest.raises(ValueError, match=r"ALT030B039.*03101.*age band 30_39"):
        S.census_school_shares(_document(_published(_PARTS4), bilsa3), ["03101"])


def test_an_absent_district_raises_and_names_it():
    with pytest.raises(ValueError, match="03999"):
        S.census_school_shares(_document(_published(_PARTS4), _published(_PARTS3)), ["03999"])


def test_a_share_over_several_age_bands_comes_from_summed_counts():
    census = pd.DataFrame({"kreis": ["03103", "03103"], "age_band": ["20_29", "30_39"],
                           "n_with": [10.0, 180.0], "n_completed": [100.0, 200.0]})
    census["share_with"] = census["n_with"] / census["n_completed"]
    pooled = S.pooled_share_with(census, "03103", ["20_29", "30_39"])
    assert pooled == pytest.approx(190 / 300)
    assert pooled != pytest.approx(census["share_with"].mean())


# ----------------------------------------------------------------------------- SrV reader
def _write_raw(raw_dir):
    persons = pd.DataFrame({
        "HHNR": [1, 1, 2, 2], "PNR": [1, 2, 1, 2], "V_ALTER": [35, 33, 36, 12],
        "V_GESCHLECHT": [2, 1, 2, 1], "V_SCHULAB": [3, 1, 2, 4],
        "V_ERW": [9, 10, 9, -8], "E_ANZ_WEGE": [3, 2, -7, 4], "MITTL_WERKTAG": [1, 1, 1, 1],
        "GEWICHT_P_ZENSUS": ["10,5", "20,0", "-6", "5,0"]})
    persons.to_csv(raw_dir / "SrV2023_Personen.csv", sep=";", index=False, encoding="cp1252")
    pd.DataFrame({"HHNR": [1, 2], "AGS": [3101000, 3101000]}).to_csv(
        raw_dir / "SrV2023_Haushalte.csv", sep=";", index=False, encoding="cp1252")


def test_read_srv_persons_drops_negative_weights_and_carries_the_universe_columns(tmp_path):
    _write_raw(tmp_path)
    persons = S.read_srv_persons(tmp_path)
    assert persons.attrs["n_negative_weight"] == 1
    assert len(persons) == 3
    for column in ["HHNR", "PNR", "kreis", "age", "sex", "school_class", "weight_plain", "weight"]:
        assert column in persons.columns
    for column in U.PERSON_COLUMNS:
        assert column in persons.columns
    assert persons["kreis"].tolist() == ["03101"] * 3
    assert persons["sex"].tolist() == ["f", "m", "m"]
    assert persons["school_class"].tolist() == ["with", "without", "other"]
    assert persons["weight"].tolist() == persons["weight_plain"].tolist() == [10.5, 20.0, 5.0]


def test_read_srv_persons_applies_the_factor_file(tmp_path):
    _write_raw(tmp_path)
    factors = pd.DataFrame({"kreis": ["03101", "03101"], "age_band": ["30_39", "30_39"],
                            "sex": ["f", "m"], "school_class": ["with", "without"],
                            "factor": [0.5, 2.0], "n_persons": [1, 1]})
    path = tmp_path / "factors.csv"
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write("# a comment header\n")
        factors.to_csv(handle, index=False)
    persons = S.read_srv_persons(tmp_path, path)
    assert persons["weight"].tolist() == [5.25, 40.0, 5.0]
    assert persons["weight_plain"].tolist() == [10.5, 20.0, 5.0]


# ----------------------------------------------------------------------------- builder script
def test_work_control_shares_compare_plain_and_corrected_weight_on_the_work_universe():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "build_srv_school_weight", Path(__file__).resolve().parents[1] / "scripts" / "build_srv_school_weight.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    # P1 employed with a work trip, P2 employed without, P3 not employed without; P4 aged 10 is outside the universe
    persons = pd.DataFrame({"HHNR": [1, 1, 1, 1], "PNR": [1, 2, 3, 4], "V_ALTER": [40, 40, 40, 10],
                            "V_ERW": [10, 10, 1, -8], "E_ANZ_WEGE": [2, 0, 0, 2], "GEWICHT_P_ZENSUS": 1.0,
                            "MITTL_WERKTAG": 1, "weight_plain": 1.0})
    corrected = pd.Series([2.0, 1.0, 1.0, 5.0])
    households = pd.DataFrame({"HHNR": [1], "AGS": [3101000]})
    legs = pd.DataFrame({"HHNR": [1, 1, 1, 1], "PNR": [1, 1, 4, 4], "E_ZWECK_9": [1, 8, 1, 8]})
    shares = script.work_control_shares(persons, corrected, households, legs)
    assert shares.attrs["n_persons"] == 3
    assert shares["plain"].to_dict() == pytest.approx(
        {"employed_share": 2 / 3, "work_trip_share": 1 / 3, "work_trip_share_among_employed": 1 / 2})
    assert shares["corrected"].to_dict() == pytest.approx(
        {"employed_share": 3 / 4, "work_trip_share": 2 / 4, "work_trip_share_among_employed": 2 / 3})


# ----------------------------------------------------------------------------- harmonise with the corrected weight
def _school_pair():
    """Two persons of Braunschweig aged 35 (age band 30_39): a man with a university entrance qualification
    (V_SCHULAB 3, person weight 3, one trip of weight 5) and a woman with a lower degree (V_SCHULAB 1,
    person weight 3, one trip of weight 5); a third person with a negative weight is dropped by the harmonisation."""
    persons = pd.DataFrame({
        "HHNR": [1, 1, 1], "PNR": [1, 2, 3], "V_ALTER": [35, 35, 35], "V_ERW": [9, 9, 9], "V_GESCHLECHT": [1, 2, 1],
        "E_ANZ_WEGE": [1, 1, 1], "E_ANZ_WEGE2": [1, 1, 1], "GEWICHT_P_ZENSUS": [3.0, 3.0, -9.0],
        "STICHTAG_WTAG": [2, 2, 2], "GEWICHT_P_WERKTAG": [-6.0] * 3, "V_SCHULAB": [3, 1, 3],
    })
    trips = pd.DataFrame({
        "HHNR": [1, 1, 1], "PNR": [1, 2, 3], "WNR": [1, 1, 1], "V_ZWECK": [1, 1, 1], "E_START_ZWECK": [19] * 3,
        "E_BEGINN": [480] * 3, "E_ANKUNFT": [510] * 3, "GEWICHT_W_ZENSUS": [5.0, 5.0, 5.0],
    })
    households = pd.DataFrame({"HHNR": [1], "AGS": ["03101015"]})
    factors = pd.DataFrame({
        "kreis": ["03101"] * 2, "age_band": ["30_39"] * 2, "sex": ["m", "f"], "school_class": ["with", "without"],
        "factor": [2.0, 1.0], "n_persons": [1, 1]})
    return persons, trips, households, factors


def test_factors_scale_person_and_trip_weights_of_the_same_person():
    from braunschweig.calibration import srv_plan_structure as SRV
    persons, trips, households, factors = _school_pair()
    out_persons, out_trips = S.harmonise_srv_school_corrected(persons, trips, households, factors)
    # factor 2 for the man: person weight 3 -> 6 and trip weight 5 -> 10; the woman's stay as they are
    assert out_persons.set_index("pid")["weight"].to_dict() == {"1_1": 6.0, "1_2": 3.0}
    assert out_trips.set_index("pid")["weight"].to_dict() == {"1_1": 10.0, "1_2": 5.0}
    # nothing but the two weights differs from the plain frames, and a factor of 1 for everyone changes nothing
    plain_persons, plain_trips = SRV.harmonise_srv(persons, trips, households)
    pd.testing.assert_frame_equal(out_persons.drop(columns="weight"), plain_persons.drop(columns="weight"))
    pd.testing.assert_frame_equal(out_trips.drop(columns="weight"), plain_trips.drop(columns="weight"))
    ones = S.harmonise_srv_school_corrected(persons, trips, households, factors.assign(factor=1.0))
    pd.testing.assert_frame_equal(ones[0], plain_persons)
    pd.testing.assert_frame_equal(ones[1], plain_trips)


def test_the_corrected_harmonisation_raises_for_a_missing_factor_row_and_a_missing_school_degree():
    persons, trips, households, factors = _school_pair()
    with pytest.raises(ValueError, match="no factor row"):
        S.harmonise_srv_school_corrected(persons, trips, households, factors.iloc[:1])
    with pytest.raises(ValueError, match="V_SCHULAB"):
        S.harmonise_srv_school_corrected(persons.drop(columns=["V_SCHULAB"]), trips, households, factors)


def test_a_duplicated_person_id_stops_the_corrected_harmonisation_and_the_message_names_the_counts():
    persons, trips, households, factors = _school_pair()
    persons = pd.concat([persons, persons.iloc[[0]]], ignore_index=True)  # person 1_1 twice
    with pytest.raises(ValueError, match=r"duplicated person ids.*harmonised persons without a raw row"):
        S.harmonise_srv_school_corrected(persons, trips, households, factors)
