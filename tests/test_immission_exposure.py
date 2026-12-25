"""Annual-mean NOx field and home exposure by person group (#760, ADR-0297 P6-P8) on synthetic stand-ins.

The dispersion and building results are stand-ins that follow the stage interfaces. Defects these tests catch:
groups averaged instead of summed, a north-south flip, building cells mixed up between two grid sizes, a home
that keeps a value beside a wall or is silently dropped, border-strip homes that get a value, income quintile
limits taken from the domain residents only, and a high share of homes without value that passes.
All numbers are synthetic; expected values are computed by hand in the comments.
"""
from __future__ import annotations

import gzip
import json

import numpy as np
import pandas as pd
import pytest

from braunschweig.immission import annual_mean, concentration, exposure, home_exposure
from braunschweig.immission.domain import Domain
from braunschweig.indicators import compute


class _Context:
    """Declares like synpp (defaults), then serves ``config(key)``, ``stage`` and ``path``."""

    def __init__(self, root, stage, values, results):
        self.root, self.values, self.results = root, dict(values), results
        self.current = stage.__name__
        stage.configure(self)

    def config(self, key, *default):
        if default:
            self.values.setdefault(key, default[0])
        return self.values.get(key)

    def stage(self, name):
        return self.results.get(name)

    def path(self, name=None):
        folder = self.root / (name or self.current)
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)


# 40 m x 40 m in 4 m cells: 10 x 10 cells; the evaluation area starts 8 m inside.
DOMAIN = Domain(0.0, 0.0, 40.0, 40.0, flow_cell=4.0, concentration_cell=4.0, evaluation_buffer=8.0)
DOMAIN_VALUES = {"immission_domain_bounds_meters": [0.0, 0.0, 40.0, 40.0], "immission_flow_cell_size_meters": 4.0,
                 "immission_concentration_cell_size_meters": 4.0, "immission_evaluation_buffer_meters": 8.0}


def _field_with_building():
    """Value 100 * row + column; building in rows 4-5, columns 4-5 (x and y 16 to 24 m)."""
    field = np.add.outer(100.0 * np.arange(10), np.arange(10)).astype(np.float32)
    field[4:6, 4:6] = np.nan
    return field


def test_annual_mean_is_the_sum_of_the_source_groups():
    accumulated = np.zeros((2, 10, 10))
    accumulated[0, 0, 0], accumulated[1, 0, 0], accumulated[1, 9, 9] = 1.5, 2.25, 4.0
    field = annual_mean.annual_mean_field(accumulated, DOMAIN, 2)
    assert field[0, 0] == pytest.approx(3.75) and field[9, 9] == pytest.approx(4.0) and field[0, 1] == 0.0
    with pytest.raises(ValueError, match="shape"):
        annual_mean.annual_mean_field(accumulated, DOMAIN, 3)


def test_building_cells_follow_the_cell_centre_when_the_grids_differ():
    # Concentration cells 4 m on a 2 m flow grid: the centre (2, 2) lies in flow cell row 1, column 1.
    coarse = Domain(0.0, 0.0, 16.0, 8.0, flow_cell=2.0, concentration_cell=4.0, evaluation_buffer=0.0)
    heights = np.zeros((4, 8))
    heights[1, 1] = 10.0
    heights[2, 2] = 10.0   # covers x 4-6, y 4-6: not the centre (6, 6) of concentration cell (1, 1)
    built = annual_mean.building_cells(heights, coarse)
    assert np.argwhere(built).tolist() == [[0, 0]]
    # Concentration cells 2 m on a 4 m flow grid: one flow cell covers four concentration cells.
    fine = Domain(0.0, 0.0, 16.0, 8.0, flow_cell=4.0, concentration_cell=2.0, evaluation_buffer=0.0)
    heights = np.zeros((2, 4))
    heights[1, 0] = 10.0   # the north-west flow cell
    assert np.argwhere(annual_mean.building_cells(heights, fine)).tolist() == [[2, 0], [2, 1], [3, 0], [3, 1]]


def test_ascii_grid_starts_with_the_north_row(tmp_path):
    field = np.zeros((10, 10), dtype=np.float32)
    field[0, 0] = 7.0          # south-west
    field[9, 9] = np.nan       # north-east, a building
    path = tmp_path / "field.asc"
    annual_mean.write_esri_ascii(path, field, DOMAIN)
    lines = path.read_text().splitlines()
    header = dict(line.split() for line in lines[:6])
    assert (header["xllcorner"], header["yllcorner"], header["cellsize"]) == ("0.0", "0.0", "4.0")
    assert lines[6].split()[-1] == "-9999" and lines[-1].split()[0] == "7"
    assert "25832" in (tmp_path / "field.prj").read_text() or "UTM" in (tmp_path / "field.prj").read_text()


def test_facade_rule_moves_homes_to_a_clear_cell_and_counts_those_out_of_reach():
    field = _field_with_building()
    # (9, 29): open space, own cell (row 7, column 2). (17, 18): in the building; the nearest cell with an
    # outdoor neighbourhood is (row 4, column 2), centre (10, 18), 7 m. (4, 20): border strip, not evaluated.
    values = home_exposure.home_values([9.0, 17.0, 4.0], [29.0, 18.0, 20.0], field, DOMAIN, clearance_cells=1,
                                       maximum_distance_meters=50.0)
    assert values["value_ug_m3"].iloc[:2].tolist() == [702.0, 402.0]
    assert values["shifted"].tolist() == [False, True, False]
    assert values["shift_distance_meters"].iloc[:2].tolist() == [0.0, 7.0]
    assert values["in_evaluation_area"].tolist() == [True, True, False]
    assert np.isnan(values["value_ug_m3"].iloc[2])
    near_only = home_exposure.home_values([17.0], [18.0], field, DOMAIN, clearance_cells=1,
                                          maximum_distance_meters=5.0)
    assert np.isnan(near_only["value_ug_m3"].iloc[0]) and near_only["shifted"].iloc[0]


def test_group_statistics_and_the_minimum_group_size():
    groups = pd.DataFrame({dimension: ["all"] * 5 for dimension in home_exposure._groups.GROUP_DIMENSIONS})
    groups["sex"] = ["f", "f", "f", "m", "f"]
    values = pd.DataFrame({"in_evaluation_area": [True, True, True, True, False],
                           "value_ug_m3": [1.0, 2.0, 6.0, np.nan, np.nan],
                           "shifted": [False, True, True, False, False],
                           "shift_distance_meters": [0.0, 3.0, 9.0, np.nan, np.nan]})
    table = home_exposure.group_table(groups, values, minimum_group_persons=2).set_index(["dimension", "group"])
    women = table.loc[("sex", "f")]
    assert (women["persons_study_area"], women["persons_evaluation_area"], women["persons_with_value"]) == (4, 3, 3)
    # values 1, 2, 6: mean 3, median 2, p10 = 1 + 0.2 * 1, p90 = 2 + 0.8 * 4; shift (0 + 3 + 9) / 3
    assert women[["mean_increment_ug_m3", "p10_ug_m3", "p50_ug_m3", "p90_ug_m3"]].tolist() == pytest.approx(
        [3.0, 1.2, 2.0, 5.2])
    assert women["mean_shift_distance_meters"] == pytest.approx(4.0) and not women["below_minimum_group_size"]
    men = table.loc[("sex", "m")]
    assert (men["persons_evaluation_area"], men["persons_without_value"]) == (1, 1)
    assert men["below_minimum_group_size"] and np.isnan(men["mean_increment_ug_m3"])


def _receptors():
    return pd.DataFrame({"receptor_id": ["DENI075"] * 2, "x": [10.0] * 2, "y": [10.0] * 2,
                         "height_meters": [3.0] * 2, "source_group": [1, 2], "concentration": [2.0, 3.0],
                         "relative_error": [np.nan] * 2})


def test_station_difference_needs_both_stations_in_the_domain():
    observed = pd.DataFrame(
        [["DENI075", "a", "traffic", 10.0, 10.0, 2024, "NOx", 40.0, "s"],
         ["DENI011", "b", "background", 30.0, 30.0, 2024, "NOx", 15.0, "s"],
         ["DENI075", "a", "traffic", 10.0, 10.0, 2024, "NO2", 30.0, "s"]], columns=annual_mean.OBSERVED_COLUMNS)
    receptors = pd.concat([_receptors(), _receptors().assign(receptor_id="DENI011", x=30.0, y=34.0,
                                                             concentration=[0.5, 0.5])])  # 4 m off the station
    table, counts = annual_mean.station_table(receptors, observed, DOMAIN)
    assert counts["observed_rows_other_pollutant"] == 1
    difference, = annual_mean.traffic_background_differences(table)
    assert (difference["observed_difference_ug_m3"], difference["modelled_difference_ug_m3"]) == (25.0, 4.0)
    observed.loc[1, "x"] = 500.0   # background outside the domain
    with pytest.raises(ValueError, match="DENI011 lies 470 m"):  # a receptor at another place with the same code
        annual_mean.station_table(receptors, observed, DOMAIN)
    receptors.loc[receptors["receptor_id"] == "DENI011", "x"] = 500.0
    table, _ = annual_mean.station_table(receptors, observed, DOMAIN)
    assert annual_mean.traffic_background_differences(table) == []


def test_concentration_stage_masks_buildings_and_says_when_there_is_no_observed_file(tmp_path):
    accumulated = np.ones((2, 10, 10), dtype=np.float32)
    heights = np.zeros((10, 10), dtype=np.float32)
    heights[4, 6] = 12.0
    context = _Context(tmp_path, concentration, {**DOMAIN_VALUES, "data_path": str(tmp_path / "data")}, {
        concentration.DISPERSION_STAGE: {"accumulated_path": "a.npz", "groups": [1, 2], "receptors": _receptors()},
        concentration.BUILDINGS_STAGE: {"height_path": "h.npz", "enabled": True}})
    np.savez(f"{context.path(concentration.DISPERSION_STAGE)}/a.npz", concentration=accumulated)
    np.savez(f"{context.path(concentration.BUILDINGS_STAGE)}/h.npz", height_meters=heights)
    assert concentration.validate(context)["files"] == {"observed": None}
    result = concentration.execute(context)
    with np.load(f"{context.path()}/{result['field_path']}") as data:
        field = data["annual_mean"]
    assert np.isnan(field[4, 6]) and np.nansum(field) == pytest.approx(2.0 * 99)
    report = json.loads(open(f"{context.path()}/{concentration.REPORT_FILE_NAME}").read())
    assert report["building_cells"] == 1
    assert report["stations"]["observed_file_status"] == "no observed file"
    assert report["stations"]["counts"]["receptors_without_observation"] == 1
    table = pd.read_csv(f"{context.path()}/{result['station_table_path']}")
    assert table["modelled_nox_increment_ug_m3"].tolist() == [5.0] and table["note"].tolist() == ["no observed file"]
    context.values[concentration.KEY_OBSERVED_PATH] = "typo.csv"
    with pytest.raises(ValueError, match="does not exist"):
        concentration.execute(context)


def _write_archive(output_path, homes_and_incomes):
    """One single-person household per resident (age 40); ``home`` None = no home recorded anywhere."""
    archive = output_path / "matsim_output"
    archive.mkdir(parents=True)
    persons = ["person;age;sex;employed;carAvailability;hasPtSubscription;ptSubscriptionType;householdId;"
               "householdIncomeEur;isOutside;subpopulation;first_act_type;first_act_x;first_act_y"]
    activities = ["person;activity_type;facility_id;coord_x;coord_y"]
    for index, (home, income) in enumerate(homes_and_incomes):
        persons.append(f"p{index};40;m;True;all;false;never_pt;h{index};{income};false;;work;;")
        if home is not None:
            activities.append(f"p{index};home;f{index};{home[0]};{home[1]}")
    for name, lines in (("output_persons.csv.gz", persons), ("output_activities.csv.gz", activities),
                        ("output_events.xml.gz", ["<events/>"])):
        with gzip.open(archive / name, "wt") as handle:
            handle.write("\n".join(lines) + "\n")
    (archive / "output_config.xml").write_text(
        '<config><module name="eqasim"><param name="sampleSize" value="0.5" /></module></config>')


def _exposure_context(tmp_path, homes_and_incomes, **values):
    _write_archive(tmp_path / "output", homes_and_incomes)
    context = _Context(tmp_path / "cache", exposure,
                       {**DOMAIN_VALUES, "output_path": str(tmp_path / "output"),
                        "immission_minimum_group_persons": 1, **values},
                       {exposure.CONCENTRATION_STAGE: {"field_path": "field.npz"}})
    np.savez(f"{context.path(exposure.CONCENTRATION_STAGE)}/field.npz", annual_mean=_field_with_building())
    return context


# Two residents in the domain (incomes 1000, 2000), eight outside it (3000 ... 10000), one without home.
_RESIDENTS = ([((9.0, 29.0), 1000), ((17.0, 18.0), 2000)]
              + [((500.0, 500.0), 1000 * income) for income in range(3, 11)] + [(None, 50000)])


def test_exposure_takes_income_quintile_limits_from_all_residents(tmp_path):
    context = _exposure_context(tmp_path, _RESIDENTS)
    exposure.validate(context)
    result = exposure.execute(context)
    table = pd.read_csv(f"{context.path()}/{result['table_path']}").set_index(["dimension", "group"])
    # The 20 % limit over the ten residents is 2800 EUR, so both domain residents are q1; limits from the domain
    # residents alone would put the second one into q5.
    first = table.loc[("income_quintile", "q1")]
    assert (first["persons_study_area"], first["persons_with_value"]) == (2, 2)
    assert first["mean_increment_ug_m3"] == pytest.approx((702.0 + 402.0) / 2)
    assert table.loc[("income_quintile", "q5"), "persons_evaluation_area"] == 0
    assert table.loc[("all", "all"), "persons_study_area"] == 10
    report = json.loads(open(f"{context.path()}/{result['report_path']}").read())
    assert report["sample_size"] == 0.5 and report["counts"]["residents_without_home"] == 1
    assert report["counts"]["residents_with_value_own_cell"] == 1
    assert report["counts"]["residents_with_value_shifted"] == 1
    assert report["homes_without_value_share"] == 0.0


def test_exposure_raises_above_the_share_of_homes_without_value(tmp_path):
    context = _exposure_context(tmp_path, _RESIDENTS, immission_maximum_facade_distance_meters=5.0)
    with pytest.raises(ValueError, match="50.00% of the residents"):
        exposure.execute(context)
    report = json.loads(open(f"{context.path()}/{exposure.REPORT_FILE_NAME}").read())
    assert report["counts"]["residents_without_value"] == 1


def test_exposure_raises_when_one_group_lacks_values_although_the_whole_does_not(tmp_path):
    """Two residents in the domain: q1 has a value, q5 none. Half of all is within the bound, all of q5 is not."""
    residents = ([((9.0, 29.0), 1000), ((17.0, 18.0), 10000)]
                 + [((500.0, 500.0), 1000 * income) for income in range(2, 10)])
    values = {"immission_maximum_facade_distance_meters": 5.0, "immission_maximum_homes_without_value_share": 0.5}
    context = _exposure_context(tmp_path, residents, **values)
    with pytest.raises(ValueError, match="income_quintile=q5"):
        exposure.execute(context)
    report = json.loads(open(f"{context.path()}/{exposure.REPORT_FILE_NAME}").read())
    assert report["groups_above_the_share_without_value"] == {"income_quintile=q5": 1.0}
    context.values["immission_minimum_group_persons"] = 2  # the group is too small to be compared
    exposure.execute(context)


def test_exposure_settings_reuse_the_indicator_defaults_and_reject_wrong_types(tmp_path):
    for key in ("indicators_child_age_limit_years", "indicators_age_band_limits_years"):
        assert exposure.DEFAULTS[key] == compute.DEFAULTS[key]
    context = _exposure_context(tmp_path, _RESIDENTS, immission_facade_clearance_cells=True)
    with pytest.raises(ValueError, match="immission_facade_clearance_cells"):
        exposure.execute(context)
