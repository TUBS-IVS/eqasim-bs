"""Age-specific school targets must count only classified degrees, at the right age."""
import pandas as pd
import pytest

from braunschweig.popsim import control_spec as cs
from braunschweig.popsim import school_age
from braunschweig.popsim.control_groups import evaluate_expression
from braunschweig.popsim.stage import controls_builder

DATA = "eqasim-data/data"


def test_school_age_control_counts_and_apportionment():
    districts = pd.DataFrame({"ARS_kreis": ["03103", "03101"]})
    targets = school_age.add_targets(districts, DATA)
    controls = school_age.controls()
    frame = cs.render_catalog_csv(controls, "mid")
    assert len(frame) == 10
    assert targets["ARS_kreis"].tolist() == ["03103", "03101"]
    persons = pd.DataFrame({"HP_ALTER": [19, 20, 29, 30, 60, 69, 70, 32, 33, 45],
                            "bildung1": [4, 4, 2, 3, 4, 3, 4, 1, 5, 9]})
    hits = pd.DataFrame({r.control_field: evaluate_expression(r.expression, persons)
                         for r in frame.itertuples()})
    assert hits.sum(axis=1).tolist() == [0, 1, 1, 1, 1, 1, 0, 0, 0, 0]
    assert hits.loc[1, "school_age_high_20_29_KREIS"]
    assert hits.loc[2, "school_age_other_completed_20_29_KREIS"]
    assert hits.loc[3, "school_age_other_completed_30_39_KREIS"]
    src = pd.read_csv(school_age.path(DATA), comment="#", dtype={"kreis": str})
    selected = src.loc[src.kreis.isin(districts.ARS_kreis), ["kreis", "age_band", "n_with", "n_completed"]]
    for district, band, n_high, n_completed in selected.itertuples(index=False):
        row = targets.set_index("ARS_kreis").loc[district]
        assert row["school_age_high_" + band] == n_high
        assert row["school_age_other_completed_" + band] == n_completed - n_high
    keys = list(controls_builder._kreis_controls_map(controls)) + ["employed_KREIS"]
    univ = controls_builder.apportion_universes([], keys)
    assert (20, 29) in univ and (60, 69) in univ and (15, None) in univ
    cols = controls_builder.apportion_weight_columns([], keys, {u: u for u in univ})
    assert cols["school_age_high_20_29_KREIS"] == (20, 29)
    assert cols["school_age_other_completed_60_69_KREIS"] == (60, 69)
    assert cols["employed_KREIS"] == (15, None)


def test_missing_district_never_borrows_a_share():
    with pytest.raises(ValueError, match="09999"):
        school_age.add_targets(pd.DataFrame({"ARS_kreis": ["09999"]}), DATA)
