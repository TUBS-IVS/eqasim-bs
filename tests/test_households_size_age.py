"""Tests for the reader of the Zensus 2022 table 1000A-3082 (persons by Gemeinde, age, sex and household size).

The table has its own eleven age classes (0-2, 3-5, 6-14, ...) and codes women as ``GESW``. Until
2026-12-23 the reader expected other codes, and its filter dropped every row it did not know (issue #874;
ADR-0078, amendment of that day). The codes below are written out as the published flat file has them, not
taken from the reader.
"""
from __future__ import annotations

import itertools
import json
import zipfile

import pytest

from braunschweig.data.census import households_size_age

#: Code and label of the published table, and the ages the label names (upper bound exclusive).
PUBLISHED_AGE_CLASSES = [
    ("ALT000B002", "Unter 3 Jahre", 0, 3),
    ("ALT003B005", "3 bis 5 Jahre", 3, 6),
    ("ALT006B014", "6 bis 14 Jahre", 6, 15),
    ("ALT015B017", "15 bis 17 Jahre", 15, 18),
    ("ALT018B024", "18 bis 24 Jahre", 18, 25),
    ("ALT025B029", "25 bis 29 Jahre", 25, 30),
    ("ALT030B039", "30 bis 39 Jahre", 30, 40),
    ("ALT040B049", "40 bis 49 Jahre", 40, 50),
    ("ALT050B064", "50 bis 64 Jahre", 50, 65),
    ("ALT065B074", "65 bis 74 Jahre", 65, 75),
    ("ALT075BXXX", "75 Jahre und älter", 75, 150),
]
PUBLISHED_SEXES = [("GESM", "male"), ("GESW", "female")]
PUBLISHED_SIZES = [("PERSON01", "1"), ("PERSON02", "2"), ("PERSON03", "3"),
                   ("PERSON04", "4"), ("PERSON05", "5"), ("PERSON06UM", "6+")]
COMMUNES = ["031010000000", "031510009009"]
HEADER = ["1_variable_attribute_code", "2_variable_attribute_code", "3_variable_attribute_code",
          "4_variable_attribute_code", "value", "value_q"]


def _table_rows() -> list[list[str]]:
    """Every cell with its own number of persons, plus the total rows (empty code) the published table has."""
    ages = [code for code, _, _, _ in PUBLISHED_AGE_CLASSES]
    sexes = [code for code, _ in PUBLISHED_SEXES]
    sizes = [code for code, _ in PUBLISHED_SIZES]
    rows = [[commune, age, sex, size, str(number + 1), "e"]
            for number, (commune, age, sex, size) in enumerate(itertools.product(COMMUNES, ages, sexes, sizes))]
    rows += [[commune, "", "", "", str(sum(int(row[4]) for row in rows if row[0] == commune)), "e"]
             for commune in COMMUNES]
    # A partial total (age only) is neither a cell nor a total row; its wrong number must not matter.
    rows += [[COMMUNES[0], ages[0], "", "", "999999", "e"]]
    return rows


class _Context:
    """The two config values the reader asks for, and the folder for its report."""

    def __init__(self, data_path):
        self._folder = str(data_path)
        self._values = {"data_path": str(data_path), "braunschweig.households_size_age_path": "table.zip"}

    def config(self, key):
        return self._values[key]

    def path(self):
        return self._folder


def _read(tmp_path, rows):
    text = "\n".join(";".join(row) for row in [HEADER, *rows]) + "\n"
    with zipfile.ZipFile(tmp_path / "table.zip", "w") as archive:
        archive.writestr("1000A-3082_de_flat.csv", text)
    return households_size_age.execute(_Context(tmp_path))


def test_every_person_of_the_published_table_is_read(tmp_path):
    rows = _table_rows()
    cells = [row for row in rows if "" not in row[1:4]]

    df = _read(tmp_path, rows)

    assert len(df) == len(cells) == 2 * 11 * 2 * 6
    assert df["weight"].sum() == sum(int(row[4]) for row in cells)
    classes = df[["lower_age", "upper_age"]].drop_duplicates().sort_values("lower_age")
    assert classes.values.tolist() == [[lower, upper] for _, _, lower, upper in PUBLISHED_AGE_CLASSES]
    # One cell checked by its labels: women of 6 to 14 years in households of six or more persons.
    value = next(int(row[4]) for row in rows if row[:4] == [COMMUNES[1], "ALT006B014", "GESW", "PERSON06UM"])
    cell = df[(df["commune_id"] == COMMUNES[1]) & (df["sex"] == "female") & (df["lower_age"] == 6)
              & (df["hh_size"] == "6+")]
    assert cell["weight"].tolist() == [value]


def test_the_report_counts_what_is_left_out_or_counted_as_zero(tmp_path):
    rows = _table_rows()
    persons = sum(int(row[4]) for row in rows if "" not in row[1:4])
    rows[0][4], rows[1][4], rows[2][4] = "-", ".", "."  # had 1, 2 and 3 persons; the total rows still have them

    _read(tmp_path, rows)

    report = json.loads((tmp_path / households_size_age.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report == {
        "rows_read": 264 + 2 + 1, "rows_left_out_totals_and_subtotals": 2 + 1, "cells": 264, "cells_with_a_number": 261,
        "cells_published_as_zero": 1, "cells_not_published_counted_as_zero": 2,
        "persons_in_cells": persons - 6, "persons_in_total_rows": persons}


@pytest.mark.parametrize("column, published, other", [
    (1, "ALT000B002", "ALT000B005"), (2, "GESW", "GESF"), (3, "PERSON06UM", "PERSON06")])
def test_a_table_with_another_code_stops_the_reader(tmp_path, column, published, other):
    # Dropping the rows would take their persons out of the population without a word.
    rows = [[other if index == column and value == published else value for index, value in enumerate(row)]
            for row in _table_rows()]
    with pytest.raises(RuntimeError) as error:
        _read(tmp_path, rows)
    assert other in str(error.value) and published in str(error.value)
    assert "table.zip" in str(error.value)


@pytest.mark.parametrize("damage, named", [
    pytest.param("text_in_a_cell", "1 234", id="cell_with_a_separator"),
    pytest.param("larger_totals", "03101", id="totals_2_percent_above_the_cells"),
    pytest.param("no_totals", "03101", id="no_total_rows")])
def test_a_table_that_loses_persons_stops_the_reader(tmp_path, damage, named):
    rows = _table_rows()
    totals = [row for row in rows if row[1:4] == ["", "", ""]]
    if damage == "text_in_a_cell":
        rows[0][4] = "1 234"
    elif damage == "larger_totals":
        for row in totals:
            row[4] = str(round(int(row[4]) * 1.02))
    else:
        rows = [row for row in rows if row not in totals]
    with pytest.raises(RuntimeError) as error:
        _read(tmp_path, rows)
    assert named in str(error.value)


def test_a_table_without_one_age_class_stops_the_reader(tmp_path):
    rows = [row for row in _table_rows() if row[1] != "ALT075BXXX"]
    with pytest.raises(RuntimeError, match="ALT075BXXX"):
        _read(tmp_path, rows)
