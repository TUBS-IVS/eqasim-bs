"""Tests for the reader of the Zensus 2022 table 1000A-2081 (persons by Gemeinde, size and type of the household,
``braunschweig.data.census.households_type``).

Until 2026-12-24 its filter dropped every row whose code it did not know (issue #874). The codes below are written
out as the published flat file has them, not taken from the reader.

The cache-level invariants that used to live here (household-type loader and
IPF ``hh_size`` margin, read from synpp pickles of the legacy local fixture run)
were removed on 2026-09-25: no checkout generates that cache any more, so they
had skipped on every machine since the popsim workflow became production.
"""

from __future__ import annotations

import itertools
import json
import pathlib
import sys
import zipfile

import pandas as pd
import pytest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from braunschweig.data.census import households_type  # noqa: E402

PUBLISHED_SIZES = ["PERSON01", "PERSON02", "PERSON03", "PERSON04", "PERSON05", "PERSON06UM"]
PUBLISHED_TYPES = ["HSH-EIN", "PAAR-KINDX", "PAAR-KIND", "ALLEINERZ", "HSH-MEHR"]
COMMUNES = ["031010000000", "031510009009"]
HEADER = ["1_variable_attribute_code", "2_variable_attribute_code", "3_variable_attribute_code", "value", "value_q"]


# ---------------------------------------------------------------------------
# Loader: braunschweig.data.census.households_type (Zensus 1000A-2081)
# ---------------------------------------------------------------------------

def _table_rows() -> list[list[str]]:
    """Every cell with its own number of persons (1 to 60), plus the total rows and one subtotal (empty codes)."""
    rows = [[*codes, str(number + 1), "e"]
            for number, codes in enumerate(itertools.product(COMMUNES, PUBLISHED_SIZES, PUBLISHED_TYPES))]
    rows += [[commune, "", "", str(sum(int(row[3]) for row in rows if row[0] == commune)), "e"] for commune in COMMUNES]
    rows += [[COMMUNES[0], PUBLISHED_SIZES[0], "", "999999", "e"]]  # its wrong number must not matter
    return rows


def _write_table(data_path, rows):
    path = data_path / "braunschweig" / "1000A-2081_de_flat.zip"
    path.parent.mkdir()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("1000A-2081_de_flat.csv", "\n".join(";".join(row) for row in [HEADER, *rows]) + "\n")


class _Context:
    """The two config values the reader asks for, and the folder for its report."""

    def __init__(self, data_path):
        self._folder = str(data_path)

    def config(self, key):
        return {"data_path": self._folder,
                "braunschweig.households_type_path": "braunschweig/1000A-2081_de_flat.zip"}[key]

    def path(self):
        return self._folder


def test_every_person_of_the_published_table_is_read_and_the_report_counts_the_rest(tmp_path):
    rows = _table_rows()
    persons = sum(int(row[3]) for row in rows if "" not in row[:3])
    rows[0][3], rows[1][3] = "-", "."  # had 1 and 2 persons; the total rows still have them
    _write_table(tmp_path, rows)

    df = households_type.execute(_Context(tmp_path))

    assert len(df) == 2 * 6 * 5 and df["weight"].sum() == persons - 3
    # One cell checked by its labels: couples with children in households of four persons.
    value = next(int(row[3]) for row in rows if row[:3] == [COMMUNES[1], "PERSON04", "PAAR-KIND"])
    cell = df[(df["commune_id"] == COMMUNES[1]) & (df["hh_size"] == "4") & (df["hh_type"] == "couple_with_children")]
    assert cell["weight"].tolist() == [value]
    report = json.loads((tmp_path / households_type.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report == {
        "rows_read": 60 + 2 + 1, "rows_left_out_totals_and_subtotals": 2 + 1, "cells": 60, "cells_with_a_number": 58,
        "cells_published_as_zero": 1, "cells_not_published_counted_as_zero": 1,
        "persons_in_cells": persons - 3, "persons_in_total_rows": persons}


@pytest.mark.parametrize("read", [
    pytest.param(lambda folder: households_type.execute(_Context(folder)), id="stage"),
    pytest.param(lambda folder: households_type.load_household_size_by_commune(str(folder), ["03101", "03151"]),
                 id="population_validation")])
@pytest.mark.parametrize("damage, named", [
    pytest.param("another_code", "HSH-PAAR-KIND", id="another_code"),
    pytest.param("text_in_a_cell", "1 234", id="cell_with_a_separator"),
    pytest.param("larger_totals", "03101", id="totals_2_percent_above_the_cells")])
def test_a_table_that_would_lose_persons_stops_both_readers(tmp_path, read, damage, named):
    # Dropping the rows would shift the household sizes without a word: the margin is scaled to the population later.
    rows = _table_rows()
    for row in rows:
        if damage == "another_code" and row[2] == "PAAR-KIND":
            row[2] = "HSH-PAAR-KIND"  # the spelling of the sister table 1000A-2087
        elif damage == "larger_totals" and row[1:3] == ["", ""]:
            row[3] = str(round(int(row[3]) * 1.02))
    if damage == "text_in_a_cell":
        rows[0][3] = "1 234"
    _write_table(tmp_path, rows)

    with pytest.raises(RuntimeError) as error:
        read(tmp_path)

    assert named in str(error.value) and "1000A-2081_de_flat.zip" in str(error.value)


# ---------------------------------------------------------------------------
# Pure-function unit tests (independent of caches)
# ---------------------------------------------------------------------------

class TestParseValueEFlag:
    """A number keeps its value with and without ``value_q``; ``-`` and ``.`` count as zero persons."""

    @staticmethod
    def _call(values, qs):
        from braunschweig.data.census.households_size_age import _parse_value
        return _parse_value(pd.Series(values), pd.Series(qs), "table.zip").tolist()

    @pytest.mark.parametrize("expected, value, flag", [
        pytest.param(123.0, "123", "e", id="e_flag_keeps_value"),
        pytest.param(0.0, "-", "", id="dash_returns_zero"),
        pytest.param(0.0, ".", "", id="dot_returns_zero"),
        pytest.param(42.0, "42", "", id="plain_numeric_keeps_value"),
    ])
    def test_parse_value(self, expected, value, flag):
        assert self._call([value], [flag]) == [expected]

    def test_mixed_batch(self):
        assert self._call(
            ["100", "-", ".", "55"], ["", "", "", "e"]
        ) == [100.0, 0.0, 0.0, 55.0]
