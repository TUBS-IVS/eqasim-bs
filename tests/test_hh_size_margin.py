"""Tests for the Zensus 2022 1000A-2081 household-type loader helpers
(``braunschweig.data.census.households_type``).

The cache-level invariants that used to live here (household-type loader and
IPF ``hh_size`` margin, read from synpp pickles of the legacy local fixture run)
were removed on 2026-09-25: no checkout generates that cache any more, so they
had skipped on every machine since the popsim workflow became production.
"""

from __future__ import annotations

import pathlib
import sys

import pandas as pd
import pytest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

ZGB_KREISE = ["03101", "03102", "03103", "03151",
              "03153", "03154", "03157", "03158"]
HH_SIZE_BINS = {"1", "2", "3", "4", "5", "6+"}


# ---------------------------------------------------------------------------
# Loader: braunschweig.data.census.households_type (Zensus 1000A-2081)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# IPF: braunschweig.ipf.model with hh_size margin
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Pure-function unit tests (independent of caches)
# ---------------------------------------------------------------------------

class TestParseValueEFlag:
    """A number keeps its value with and without ``value_q``; ``-`` and ``.`` count as zero persons."""

    @staticmethod
    def _call(values, qs):
        from braunschweig.data.census.households_size_age import _parse_value
        return _parse_value(pd.Series(values), pd.Series(qs)).tolist()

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
