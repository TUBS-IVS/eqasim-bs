"""Tests for the joint age x household-size IPF margin (Zensus 1000A-3082).

Verify the scientifically critical properties: the raked joint matches both the
population age-group marginal and the size marginal exactly (so it is consistent
with the existing IPF margins and cannot make the IPF infeasible), and it
preserves the observed age x size correlation from the Zensus seed.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.census import households_size_age
from braunschweig.ipf import joint_age_size as jas
from braunschweig.ipf import prepare


class TestAgeGroupLower:
    def test_maps_ages_to_group_lower_bounds(self) -> None:
        # Default bounds (15, 30, 40, 50, 65): the middle band [30,65) is split
        # at the native ALTKL2 edges 40 and 50 so family-size buckets receive
        # specifically young parents (see DEFAULT_AGE_GROUP_BOUNDS rationale).
        assert jas.age_group_lower(0) == 0
        assert jas.age_group_lower(8) == 0
        assert jas.age_group_lower(14) == 0
        assert jas.age_group_lower(15) == 15
        assert jas.age_group_lower(29) == 15
        assert jas.age_group_lower(30) == 30
        assert jas.age_group_lower(39) == 30
        assert jas.age_group_lower(40) == 40
        assert jas.age_group_lower(49) == 40
        assert jas.age_group_lower(50) == 50
        assert jas.age_group_lower(64) == 50
        assert jas.age_group_lower(65) == 65
        assert jas.age_group_lower(95) == 65

    def test_default_bounds_are_edges_of_the_table(self) -> None:
        # 60 is no edge: the table has the bands 50-64 and 65-74.
        assert jas.DEFAULT_AGE_GROUP_BOUNDS == (15, 30, 40, 50, 65)
        edges = {lower for lower, _ in households_size_age.ALTKL2_AGE_BOUNDS.values()}
        assert set(jas.DEFAULT_AGE_GROUP_BOUNDS) <= edges

    def test_group_lowers_prepends_zero(self) -> None:
        assert jas.group_lowers((15, 30, 60)) == [0, 15, 30, 60]
        assert jas.group_lowers() == [0, 15, 30, 40, 50, 65]


class TestRake2d:
    def test_matches_both_marginals(self) -> None:
        seed = np.array([[1.0, 2.0], [3.0, 4.0]])
        row = np.array([100.0, 200.0])
        col = np.array([120.0, 180.0])
        fitted = jas.rake_2d(seed, row, col)
        assert fitted.sum(axis=1) == pytest.approx(row, rel=1e-6)
        assert fitted.sum(axis=0) == pytest.approx(col, rel=1e-6)

    def test_preserves_correlation_structure(self) -> None:
        # Seed concentrates mass on the diagonal -> after raking to uniform
        # marginals the diagonal must still dominate the off-diagonal.
        seed = np.array([[9.0, 1.0], [1.0, 9.0]])
        row = np.array([100.0, 100.0])
        col = np.array([100.0, 100.0])
        fitted = jas.rake_2d(seed, row, col)
        assert fitted[0, 0] > fitted[0, 1]
        assert fitted[1, 1] > fitted[1, 0]

    def test_zero_seed_cell_does_not_block_positive_targets(self) -> None:
        seed = np.array([[0.0, 0.0], [0.0, 0.0]])
        row = np.array([50.0, 50.0])
        col = np.array([50.0, 50.0])
        fitted = jas.rake_2d(seed, row, col)
        assert fitted.sum(axis=1) == pytest.approx(row, rel=1e-6)
        assert fitted.sum(axis=0) == pytest.approx(col, rel=1e-6)


class TestBuildJointAgeSizeMargin:
    def _inputs(self):
        # One Kreis "03101", two communes. Children (age 6 -> group 0) live in
        # size-5; elderly (age 75 -> group 65) in size-1 and size-5. The size
        # margin keeps size-1 within the adult total so it is feasible under the
        # structural zero (no children in 1-person households).
        df_joint = pd.DataFrame([
            # commune, sex, lower_age, upper_age, hh_size, weight
            ["031010000001", "male", 6, 15, "5", 80.0],
            ["031010000001", "male", 75, 150, "1", 50.0],
            ["031010000001", "male", 75, 150, "5", 10.0],
            ["031010000002", "female", 6, 15, "5", 20.0],
            ["031010000002", "female", 75, 150, "1", 10.0],
            ["031010000002", "female", 75, 150, "5", 20.0],
        ], columns=["commune_id", "sex", "lower_age", "upper_age", "hh_size", "weight"])
        # Population: 100 children (age 6) + 90 elderly (age 75) = 190.
        df_population = pd.DataFrame([
            ["031010000001", 6, 70.0],
            ["031010000002", 6, 30.0],
            ["031010000001", 75, 60.0],
            ["031010000002", 75, 30.0],
        ], columns=["commune_id", "age_class", "weight"])
        # Size margin: size-1 total = 60 (<= 90 adults), size-5 total = 130; 190.
        df_size = pd.DataFrame([
            ["031010000001", "1", 40.0],
            ["031010000001", "5", 90.0],
            ["031010000002", "1", 20.0],
            ["031010000002", "5", 40.0],
        ], columns=["commune_id", "hh_size", "weight"])
        return df_joint, df_population, df_size

    def test_row_and_col_marginals_match_existing_margins(self) -> None:
        df_joint, df_population, df_size = self._inputs()
        out = jas.build_joint_age_size_margin(df_joint, df_population, df_size)

        children = out[out["age_group_lower"] == 0]["weight"].sum()
        elderly = out[out["age_group_lower"] == 65]["weight"].sum()
        assert children == pytest.approx(100.0, rel=1e-4)
        assert elderly == pytest.approx(90.0, rel=1e-4)

        size1 = out[out["hh_size"] == "1"]["weight"].sum()
        size5 = out[out["hh_size"] == "5"]["weight"].sum()
        assert size1 == pytest.approx(60.0, rel=1e-4)
        assert size5 == pytest.approx(130.0, rel=1e-4)

    def test_children_not_in_one_person_households(self) -> None:
        # Structural zero consistent with the IPF hard zero: the children group
        # x size-1 cell must be exactly zero.
        df_joint, df_population, df_size = self._inputs()
        out = jas.build_joint_age_size_margin(df_joint, df_population, df_size)
        cell = out[(out["age_group_lower"] == 0) & (out["hh_size"] == "1")]
        assert float(cell["weight"].iloc[0]) == pytest.approx(0.0, abs=1e-6)

    def test_preserves_observed_age_size_correlation(self) -> None:
        df_joint, df_population, df_size = self._inputs()
        out = jas.build_joint_age_size_margin(df_joint, df_population, df_size)

        def cell(group, size):
            m = out[(out["age_group_lower"] == group) & (out["hh_size"] == size)]
            return float(m["weight"].iloc[0])

        # Children are in size-5 (not size-1); among the elderly, size-1 carries
        # the whole 1-person column.
        assert cell(0, "5") > cell(0, "1")
        assert cell(65, "1") > 0.0

    def test_a_band_across_a_group_bound_is_refused(self) -> None:
        # With 60 as a bound the band 50-64 would count its persons of 60 to 64 years as 50 to 59.
        df_joint, df_population, df_size = self._inputs()
        df_joint.loc[len(df_joint)] = ["031010000001", "male", 50, 65, "2", 10.0]
        with pytest.raises(RuntimeError, match="50-64"):
            jas.build_joint_age_size_margin(df_joint, df_population, df_size, bounds=(15, 30, 40, 50, 60))
        jas.build_joint_age_size_margin(df_joint, df_population, df_size)

    @pytest.mark.parametrize("gap, named", [
        pytest.param("another_kreis", "03101", id="only_another_kreis"),
        pytest.param("no_elderly", "age 65 and more", id="nobody_of_75_and_more")])
    def test_a_kreis_without_observations_is_refused(self, gap, named) -> None:
        # The rake would start from a constant, and the result would still match both marginals.
        df_joint, df_population, df_size = self._inputs()
        if gap == "another_kreis":
            df_joint["commune_id"] = "03102" + df_joint["commune_id"].str[5:]
        else:
            df_joint = df_joint[df_joint["lower_age"] < 75]
        with pytest.raises(RuntimeError, match="03101") as error:
            jas.build_joint_age_size_margin(df_joint, df_population, df_size)
        assert named in str(error.value)

    def test_total_equals_population_total(self) -> None:
        df_joint, df_population, df_size = self._inputs()
        out = jas.build_joint_age_size_margin(df_joint, df_population, df_size)
        assert out["weight"].sum() == pytest.approx(190.0, rel=1e-4)

    def test_zero_marginal_kreis_is_skipped_with_warning_and_others_unaffected(
        self, capsys
    ) -> None:
        """A Kreis with a zero population row total is silently 'continue'-d out of
        the joint margin (legacy path); this must now be surfaced as a warning
        naming the skipped Kreis, while every OTHER Kreis stays unaffected."""
        df_joint, df_population, df_size = self._inputs()
        # Kreis "03102" has a size margin but ZERO population weight -> row_total <= 0.
        df_population_with_zero = pd.concat([
            df_population,
            pd.DataFrame([["031020000001", 6, 0.0]],
                         columns=["commune_id", "age_class", "weight"]),
        ], ignore_index=True)
        df_size_with_zero_dep = pd.concat([
            df_size,
            pd.DataFrame([["031020000001", "1", 5.0]],
                         columns=["commune_id", "hh_size", "weight"]),
        ], ignore_index=True)

        out = jas.build_joint_age_size_margin(
            df_joint, df_population_with_zero, df_size_with_zero_dep
        )

        # "03102" produced no rows; "03101" is unaffected (same totals as before).
        assert "03102" not in set(out["departement_id"])
        children = out[out["age_group_lower"] == 0]["weight"].sum()
        assert children == pytest.approx(100.0, rel=1e-4)

        captured = capsys.readouterr()
        assert "joint_age_size" in captured.out
        assert "03102" in captured.out


class _Context:
    """The inputs of braunschweig.ipf.prepare for one municipality with 720 persons and one without any.

    ``persons_per_size``: persons of each municipality in every household size of table 1000A-2081. Without
    ``df_joint``, only the household-size margin is on.
    """

    def __init__(self, folder, persons_per_size, df_joint=None):
        ages = [6, 20, 35, 45, 55, 70]
        population = [["031010000000", sex, age, 60.0] for sex in ("male", "female") for age in ages]
        population += [["031010000001", "male", 6, 0.0]]
        self._folder = str(folder)
        self._stages = {
            "population": pd.DataFrame(population, columns=["commune_id", "sex", "age_class", "weight"]),
            "employment": pd.DataFrame({"departement_id": ["03101"], "sex": ["male"], "age_class": [20], "weight": [50.0]}),
            "licenses": (
                pd.DataFrame({"sex": ["male", "female"], "age_class": [20, 20], "relative_weight": [0.5, 0.5]}), None,
                pd.DataFrame({"departement_id": ["03101"], "weight": [100.0]})),
            "households_type": pd.DataFrame(
                [[commune, size, "any", persons] for commune, persons in persons_per_size.items()
                 for size in jas.HH_SIZE_BINS],
                columns=["commune_id", "hh_size", "hh_type", "weight"]),
            "households_size_age": df_joint,
        }
        self._config = {
            "braunschweig.ipf.use_household_size_margin": True,
            "braunschweig.ipf.use_joint_age_size_margin": df_joint is not None,
            "braunschweig.minimum_age.one_person_household": 16,
            "braunschweig.ipf.joint_age_group_bounds": list(jas.DEFAULT_AGE_GROUP_BOUNDS),
        }

    def stage(self, name):
        return self._stages[name.removeprefix("braunschweig.data.census.")]

    def config(self, key):
        return self._config[key]

    def path(self):
        return self._folder


#: Persons per household size: the populated municipality, the one without population, and one of another region.
TABLE_1000A_2081 = {"031010000000": 100.0, "031010000001": 5.0, "150030000000": 70.0}
SIZE_MARGIN_REPORT = {"rows_read": 18, "rows_outside_the_region": 6, "rows_of_communes_without_population": 6,
                      "rows_in_the_margin": 6}


def test_the_stage_reports_the_cells_without_persons_in_the_table(tmp_path) -> None:
    # Persons in every cell but two: children living alone, which is forbidden, and 18 to 24 years in households of
    # six or more, which starts from the seed floor. A rate counted after the floor would never show such a cell.
    empty = {(6, "1"), (18, "6+")}
    df_joint = pd.DataFrame(
        [["031010000000", "male", lower, upper, size, 0.0 if (lower, size) in empty else 10.0]
         for lower, upper in [(6, 15), (18, 25), (30, 40), (40, 50), (50, 65), (65, 75)] for size in jas.HH_SIZE_BINS],
        columns=["commune_id", "sex", "lower_age", "upper_age", "hh_size", "weight"])

    prepare.execute(_Context(tmp_path, TABLE_1000A_2081, df_joint))

    report = json.loads((tmp_path / prepare.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report == {"household_size_margin": SIZE_MARGIN_REPORT, "joint_age_size_margin": {
        "kreise": 1, "kreise_skipped_without_positive_total": 0,
        "cells_allowed": 35, "cells_with_persons_in_the_table": 34, "cells_on_the_seed_floor": 1}}


def test_the_household_size_margin_alone_is_reported_and_scaled_to_the_population(tmp_path) -> None:
    df_household_size = prepare.execute(_Context(tmp_path, TABLE_1000A_2081))[4]

    assert df_household_size["commune_id"].unique().tolist() == ["031010000000"]
    assert df_household_size["weight"].tolist() == [pytest.approx(720.0 / 6)] * 6
    report = json.loads((tmp_path / prepare.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report == {"household_size_margin": SIZE_MARGIN_REPORT}


@pytest.mark.parametrize("persons_per_size", [
    pytest.param({"150030000000": 70.0}, id="not_in_the_table"),
    pytest.param({"031010000000": 0.0, "150030000000": 70.0}, id="in_the_table_without_persons")])
def test_a_municipality_with_a_population_but_without_household_sizes_stops_the_run(tmp_path, persons_per_size) -> None:
    # The IPF would get the target zero for all its household sizes and end after all iterations without a cause.
    with pytest.raises(RuntimeError, match="031010000000"):
        prepare.execute(_Context(tmp_path, persons_per_size))
