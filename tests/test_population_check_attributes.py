"""The population check table: written beside ``persons.csv``, joined back by the PopulationSim validation (#771).

``persons.csv`` lacks the columns the PopulationSim validators compare with their targets. The writer
(``braunschweig.population.check_attributes``) saves them in a separate Parquet table; the reader
(``population_source.with_check_attributes``) joins it back. A join of the wrong table would silently corrupt every
later check, so most of what is tested here is the refusal of a table that does not belong to the persons.
"""
from __future__ import annotations

import dataclasses
import logging

import geopandas as gpd
import pandas as pd
import pytest

from braunschweig.analysis.population_validation import population_source as ps
from braunschweig.population import check_attributes as check

PREFIX = "bs_"
ARS = "031010000000"


def _source_persons():
    """The enriched persons as the producer holds them: three persons in two households, every check column set."""
    return pd.DataFrame({
        "person_id": [1, 2, 3], "household_id": [10, 10, 11],
        "H_ID": [9001, 9001, 9002], "P_ID": [8001, 8002, 8003],
        "hh_type5": ["couple_children", "couple_children", "single"],
        "building_type_3class": ["multi_family", "multi_family", "single_family"],
        "P_TAET": [1, 4, 7], "bildung1": [3, 5, 2], "bildung2": [1, 2, 4],
        "RegionalSchlussel_ARS": [ARS, ARS, ARS],
    })


def _households():
    return pd.DataFrame({"household_id": [10, 11], "household_size": [2, 1], "housing_tenure": ["owner", "renter"]})


def _frames(tmp_path, persons=None, households=None):
    """What ``load_population`` hands over for a run folder: persons.csv columns only, in their own row order."""
    if persons is None:
        persons = _source_persons()[["person_id", "household_id"]].assign(age=[40, 38, 71])
        persons.index = [5, 6, 7]  # a non-default index, which the join must keep
    homes = gpd.GeoDataFrame({"household_id": pd.Series([], dtype="int64")}, geometry=[], crs="EPSG:25832")
    return ps.PopulationFrames(
        persons, _households() if households is None else households, homes, None, "run_output", str(tmp_path),
        PREFIX)


def _warnings(caplog):
    return [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_round_trip_joins_every_check_column(tmp_path):
    source = _source_persons()
    # The producer's row order is not the order of persons.csv: the join must go by person id.
    check.write_check_table(source.iloc[::-1], tmp_path, PREFIX)
    frames = _frames(tmp_path)
    persons_before = frames.persons.copy()

    joined = ps.with_check_attributes(frames).persons

    pd.testing.assert_frame_equal(frames.persons, persons_before)  # the input is not modified
    assert list(joined.index) == [5, 6, 7]
    assert list(joined["person_id"]) == [1, 2, 3]
    expected = source.set_index("person_id")
    for column in check.CHECK_ATTRIBUTE_COLUMNS:
        assert list(joined[column]) == list(expected.loc[joined["person_id"], column]), column
    assert list(joined["household_size"]) == [2, 2, 1]
    assert list(joined["housing_tenure"]) == ["owner", "owner", "renter"]
    assert list(joined["RegionalSchlussel_ARS"]) == [ARS] * 3  # the key stays text, no leading zero lost


def test_table_holds_no_survey_ids(tmp_path):
    path = check.write_check_table(_source_persons(), tmp_path, PREFIX)
    assert path == check.check_table_path(tmp_path, PREFIX)
    assert path.name == f"{PREFIX}population_check_attributes.parquet"
    assert list(pd.read_parquet(path).columns) == ["person_id", "household_id", *check.CHECK_ATTRIBUTE_COLUMNS]


def _another_population(variant):
    table = _source_persons()
    if variant == "missing_person":
        return table[table["person_id"] != 3]
    if variant == "extra_person":
        return pd.concat([table, table.iloc[[2]].assign(person_id=4)], ignore_index=True)
    if variant == "duplicated_person":
        return pd.concat([table, table.iloc[[1]]], ignore_index=True)
    return table.assign(household_id=[10, 11, 11])  # person 2 lives in another household


@pytest.mark.parametrize("variant", ["missing_person", "extra_person", "duplicated_person", "changed_household"])
def test_table_of_another_population_is_refused(tmp_path, variant):
    # Written directly: the writer itself would refuse a duplicated person id.
    _another_population(variant).to_parquet(check.check_table_path(tmp_path, PREFIX), index=False)
    with pytest.raises(ValueError, match="population_check_attributes"):
        ps.with_check_attributes(_frames(tmp_path))


@pytest.mark.parametrize("with_person_id", [True, False])
def test_older_archive_without_table_still_gets_the_household_columns(tmp_path, caplog, with_person_id):
    # Persons without person_id are the frames of earlier stubs: no table file, so the reader needs no person key.
    persons = pd.DataFrame({"person_id": [1, 2, 3], "household_id": [10, 10, 11]})
    if not with_person_id:
        persons = persons.drop(columns="person_id")
    with caplog.at_level(logging.INFO):
        joined = ps.with_check_attributes(_frames(tmp_path, persons=persons)).persons
    assert list(joined["household_size"]) == [2, 2, 1]
    assert list(joined["housing_tenure"]) == ["owner", "owner", "renter"]
    assert not set(check.CHECK_ATTRIBUTE_COLUMNS) & set(joined.columns)
    # The warning names the missing file, so a report that lists controls as not measured can be traced to it.
    assert any("population_check_attributes" in record.getMessage() for record in _warnings(caplog))


def test_missing_table_of_a_synthesis_cache_says_the_cache_never_has_one(tmp_path, caplog):
    frames = dataclasses.replace(_frames(tmp_path), source_kind="sim_cache")
    with caplog.at_level(logging.INFO):
        ps.with_check_attributes(frames)
    assert any("synthesis cache" in record.getMessage() for record in _warnings(caplog))


def test_columns_already_on_persons_are_kept(tmp_path):
    check.write_check_table(_source_persons(), tmp_path, PREFIX)
    frames = _frames(tmp_path)
    own = frames.persons.assign(hh_type5=["own_1", "own_2", "own_3"], household_size=[7, 8, 9])
    joined = ps.with_check_attributes(ps.PopulationFrames(
        own, frames.households, frames.homes, None, "run_output", str(tmp_path), PREFIX)).persons
    assert list(joined["hh_type5"]) == ["own_1", "own_2", "own_3"]
    assert list(joined["household_size"]) == [7, 8, 9]
    assert list(joined["bildung1"]) == [3, 5, 2]  # the columns persons lack still come from the table


def test_producer_without_any_check_column_writes_nothing(tmp_path):
    persons = _source_persons().drop(columns=list(check.CHECK_ATTRIBUTE_COLUMNS))
    assert check.write_check_table(persons, tmp_path, PREFIX) is None
    assert list(tmp_path.iterdir()) == []


def test_partial_columns_are_written_and_named(tmp_path, caplog):
    with caplog.at_level(logging.INFO):
        path = check.write_check_table(_source_persons().drop(columns="bildung2"), tmp_path, PREFIX)
    assert list(pd.read_parquet(path).columns) == [
        "person_id", "household_id", *[c for c in check.CHECK_ATTRIBUTE_COLUMNS if c != "bildung2"]]
    assert any("bildung2" in record.getMessage() for record in _warnings(caplog))


def test_duplicated_household_ids_in_households_are_refused(tmp_path):
    # A duplicated household row would double a person's row or pick one of two sizes: never guessed.
    households = pd.concat([_households(), _households().iloc[[0]].assign(household_size=5)], ignore_index=True)
    with pytest.raises(ValueError, match="household_id"):
        ps.with_check_attributes(_frames(tmp_path, households=households))


def test_person_of_an_unknown_household_is_refused(tmp_path):
    with pytest.raises(ValueError, match="household"):
        ps.with_check_attributes(_frames(tmp_path, households=_households().iloc[:1]))


@pytest.mark.parametrize("lacking", ["housing_tenure_in_households", "household_id_in_households",
                                     "household_id_in_persons"])
def test_a_household_column_without_its_source_is_skipped_with_a_log_line(tmp_path, caplog, lacking):
    persons = pd.DataFrame({"person_id": [1, 2, 3], "household_id": [10, 10, 11]})
    households = _households()
    if lacking == "housing_tenure_in_households":
        households = households.drop(columns="housing_tenure")
    elif lacking == "household_id_in_households":
        households = households.drop(columns="household_id")
    else:
        persons = persons.drop(columns="household_id")
    with caplog.at_level(logging.INFO):
        joined = ps.with_check_attributes(_frames(tmp_path, persons=persons, households=households)).persons
    assert ("household_size" in joined.columns) == (lacking == "housing_tenure_in_households")
    assert "housing_tenure" not in joined.columns
    # The skip names what is missing, so a validator that then reports "not measured" can be traced to it.
    missing_name = "housing_tenure" if lacking == "housing_tenure_in_households" else "household_id"
    assert any(missing_name in record.getMessage() for record in caplog.records)
