"""The MiD P38 tables hold regular business trips (made as part of the job), not commuting.

They were committed as "commute distance" and "commute mode" and served as a commuting reference of the population
validation until 2026-12-23. The committed header must say what a table measures, and the extraction script must
write the same text, so that a new extraction cannot bring the old reading back.
"""
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MID = REPO / "eqasim-data" / "data" / "braunschweig" / "mid"


@pytest.fixture(scope="module")
def extractor():
    spec = importlib.util.spec_from_file_location(
        "extract_mid_zgb_trip_tables", REPO / "scripts" / "extract_mid_zgb_trip_tables.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("file_name, header_constant, official_title", [
    ("mid2023_P38_2_regular_business_trip_distance_by_kreis.csv", "P38_2_HEADER",
     "Gesamtstrecke der regelmäßigen beruflichen Wege am Stichtag"),
    ("mid2023_P38_4_regular_business_trip_mode_by_kreis.csv", "P38_4_HEADER",
     "Überwiegend genutztes Verkehrsmittel auf regelmäßigen beruflichen Wegen am Stichtag"),
])
def test_p38_table_says_that_it_holds_business_trips(extractor, file_name, header_constant, official_title):
    header = (MID / file_name).read_text(encoding="utf-8").splitlines()[0]
    assert header == "# " + getattr(extractor, header_constant)
    assert official_title in header
    assert "NOT commuting" in header
