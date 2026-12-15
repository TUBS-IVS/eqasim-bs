from pathlib import Path

import pandas as pd
import pytest

from braunschweig.analysis.synthesis import home_office_references as reference


MID_PATH = (Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig/mid"
            / "mid2023_regional_home_office.csv")


def test_margins_preserve_the_survey_questions():
    ref = reference.read_mid_reference(MID_PATH).set_index(["table_id", "day_scope", "measure"]).sort_index()
    expected = {
        ("P34.3", "mon_fri", "worked"): (0.74, 2252),
        ("P34.3", "tue_thu", "worked"): (0.78, 1340),
        ("P35", "mon_fri", "any_home"): (0.20, 828),
        ("P35", "tue_thu", "any_home"): (0.17, 499),
        ("P35", "tue_thu", "usual"): (0.81, 499),
        ("P35", "mon_fri", "other_place"): (0.04, 828),
        ("P35", "tue_thu", "other_place"): (0.02, 499),
        ("P35", "mon_fri", "business_trip"): (0.02, 828),
        ("P35", "tue_thu", "business_trip"): (0.03, 499),
        ("P35", "mon_fri", "no_fixed_workplace"): (0.02, 828),
        ("P35", "tue_thu", "no_fixed_workplace"): (0.01, 499),
        ("P14.1", "usual", "whole_days"): (0.35, 1583),
        ("P14.1", "usual", "parts_of_days"): (0.04, 1583),
        ("P14.1", "usual", "never"): (0.55, 1583),
        ("P14.1", "usual", "varies"): (0.08, 1583),
    }
    for key, values in expected.items():
        assert tuple(ref.loc[key, ["share", "n_unweighted"]]) == values
    assert ref.loc["P35", "multiple_response"].all()
    assert not ref.loc["P34.3", "multiple_response"].any()
    weekly = ref.loc["P14.2"]
    assert tuple(weekly.loc[("usual", "mean_days_per_week"), ["mean_days", "n_unweighted"]]) == (
        2.7, 812,
    )
    assert pd.isna(weekly.loc[("usual", "mean_days_per_week"), "share"])
    assert not ref.loc[["P14.1", "P14.2"], "role"].eq("daily_target").any()


def test_margins_reject_invalid_mid_share(tmp_path):
    bad = tmp_path / "mid.csv"
    bad.write_text(MID_PATH.read_text(encoding="utf-8").replace(",0.74,", ",74,"), encoding="utf-8")
    with pytest.raises(ValueError, match="share"):
        reference.read_mid_reference(bad)


@pytest.fixture
def srv_inputs(tmp_path):
    # Two distinct respondents in scope, one excluded weekday and one outside correction ages.
    persons = pd.DataFrame({
        "HHNR": [1, 2, 3, 4], "PNR": [1, 1, 1, 1], "V_ALTER": [35, 38, 40, 71],
        "V_ERW": [1, 1, 1, 1], "E_ANZ_WEGE": [0, 2, 0, 0],
        "GEWICHT_P_ZENSUS": [1, 1, 100, 4], "MITTL_WERKTAG": [1, 1, 0, 1],
        "V_GESCHLECHT": [1, 1, 1, 1], "V_SCHULAB": [3, 2, 3, 2],
        "V_WOHNUNG_HO": [1, 2, 1, 2],
    })
    trips = pd.DataFrame({"HHNR": [2, 2], "PNR": [1, 1], "V_ZWECK": [1, 1]})
    households = pd.DataFrame({"HHNR": [1, 2, 3, 4], "AGS": [3101000, 3101000, 3101000, 3151001]})
    for stem, data in [("Personen", persons), ("Wege", trips), ("Haushalte", households)]:
        data.to_csv(tmp_path / f"SrV2023_{stem}.csv", sep=";", index=False, encoding="cp1252")
    factors = tmp_path / "factors.csv"
    factors.write_text(
        "kreis,age_band,sex,school_class,factor,n_persons\n"
        "03101,30_39,m,with,1.0,1\n"
        "03101,30_39,m,without,3.0,1\n"
        "03101,40_49,m,with,1.0,1\n",
        encoding="utf-8",
    )
    return tmp_path, factors


def test_margins_same_people_two_weights(srv_inputs):
    result = reference.read_srv_reference(*srv_inputs)
    cube = result.set_index(["weight_variant", "geography", "age_band", "school_class", "measure"]).sort_index()
    assert cube.index.is_unique
    for variant, shares, kish, base in [
        ("plain", [0.50, 0.50, 0], 2.0, 2.0),
        ("school_corrected", [0.25, 0.75, 0], 1.6, 4.0),
    ]:
        district = cube.loc[(variant, "03101", "all", "all"), :]
        assert list(district.loc[["full_home", "own_trip", "neither"], "share"]) == shares
        assert district["n_persons"].eq(2).all()
        assert district["n_households"].eq(2).all()
        assert district["kish_persons"].eq(kish).all()
        assert district["weighted_base"].eq(base).all()
        outside = cube.loc[(variant, "zgb", "outside_20_69", "all", "neither")]
        assert outside["n_persons"] == 1
        assert outside["weighted_base"] == 4.0
        empty = cube.loc[(variant, "03103", "all", "all", "full_home")]
        assert empty["n_persons"] == 0
        assert pd.isna(empty["share"])
        degree = cube.loc[(variant, "zgb", "20_69", "with", "full_home")]
        assert degree["n_persons"] == 1
        assert degree["share"] == 1.0
    assert result.attrs["covered_municipalities"] == ["03101000", "03151001"]
    assert set(result.attrs["input_sha256"]) == {
        "persons", "trips", "households", "school_weight_factors",
    }


def test_margins_missing_factor_fails(srv_inputs):
    raw_dir, factors = srv_inputs
    factors.write_text(
        factors.read_text(encoding="utf-8").replace("03101,30_39,m,without,3.0,1\n", ""),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no factor row"):
        reference.read_srv_reference(raw_dir, factors)


def test_margins_duplicate_person_fails(srv_inputs):
    raw_dir, _ = srv_inputs
    path = raw_dir / "SrV2023_Personen.csv"
    with path.open("a", encoding="cp1252") as stream:
        stream.write("1;1;35;1;0;1;1;1;3;1\n")
    with pytest.raises(ValueError, match="duplicate.*person"):
        reference.read_srv_reference(*srv_inputs)
