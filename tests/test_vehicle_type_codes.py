"""The year and the displacement of every type code, read from the text of the KBA list SV 4.2 (ADR-0295)."""
import json
from hashlib import sha256

import pytest

from braunschweig.data.kba import vehicle_type_codes
from scripts import build_fleet_type_codes

#: Laid out like the list, with made-up types. After the rating stand the displacement, the axles, the driven axles and more.
LINES = [
    "HSN Hersteller TSN Handelsname Datum Klasse Aufbau Kraftstoff kW cm3 Achsen",
    "9998 AAA EXAMPLE (D) CAMPER 640 2020-03-01 M1 SA 0002 103 2184 2 1 4 3500",
    "9998 AAB EXAMPLE (D) CAMPER 640 E 2021-03-01 M1 SA 0004 90 2 1 4 3500",  # electric: no displacement
    "9997 363 OLD EXAMPLE (F) 23 1972-11-01 01 0001 81 2332 2 1 7 2075",  # an old type without a body code
    "9997 364 OLD EXAMPLE (F) 23 1972-11-01 01 0200 0001 85 2347 2 1 7 2075",
    "Stand: 15. August 2025",
]


@pytest.fixture
def build(tmp_path, monkeypatch):
    """The builder for a document with the given lines, which it takes for the reviewed edition with four types."""
    document, output = tmp_path / "sv42.pdf", tmp_path / vehicle_type_codes.TABLE
    document.write_bytes(b"document")
    monkeypatch.setitem(vehicle_type_codes.SOURCE, "sha256", sha256(b"document").hexdigest())
    monkeypatch.setattr(vehicle_type_codes, "EXPECTED_COUNTS", {"types": 4, "types_without_displacement": 1})

    def run(lines):
        monkeypatch.setattr(build_fleet_type_codes, "sv42_lines", lambda path: lines)
        build_fleet_type_codes.main(["--sv42", str(document), "--output", str(output)])
        return output

    return run


def test_the_table_holds_the_year_and_the_displacement_of_every_type_code(build):
    assert vehicle_type_codes.read(build(LINES)) == {
        ("9998", "AAA"): (2020, 2184), ("9998", "AAB"): (2021, None), ("9997", "363"): (1972, 2332), ("9997", "364"): (1972, 2347)}


@pytest.mark.parametrize("lines, message", [
    ([*LINES, LINES[1]], "Unreadable or repeated type"),
    ([*LINES[:-1], "9998 AAC EXAMPLE (D) CAMPER 2020-03-01 M1 SA 0002"], "Unreadable or repeated type"),
    (LINES[:-2], "Unexpected number of types"),
])
def test_an_unexpected_list_writes_no_table(build, tmp_path, lines, message):
    with pytest.raises(ValueError, match=message):
        build(lines)
    assert not (tmp_path / vehicle_type_codes.TABLE).exists()


def test_another_edition_of_the_list_is_refused(build, monkeypatch):
    monkeypatch.setitem(vehicle_type_codes.SOURCE, "sha256", "0" * 64)
    with pytest.raises(ValueError, match="unexpected SHA-256 for KBA SV 4.2"):
        build(LINES)


@pytest.mark.parametrize("change, message", [
    (lambda table: table["rows"].append(table["rows"][0]), "repeated, missing or unusable rows"),
    (lambda table: table["rows"].pop(), "repeated, missing or unusable rows"),
    (lambda table: table["rows"][0].__setitem__(3, 0), "repeated, missing or unusable rows"),
    (lambda table: table["rows"][0].__setitem__(3, None), "repeated, missing or unusable rows"),
    (lambda table: table["rows"][0].__setitem__(2, 2184), "repeated, missing or unusable rows"),
    (lambda table: table["source"].update(edition="SV 4.2, 15 August 2026"), "not the reviewed snapshot"),
    (lambda table: table.pop("rows"), "no snapshot of scripts/build_fleet_type_codes.py"),
])
def test_an_unusable_table_stops_the_run(build, change, message):
    path = build(LINES)
    table = json.loads(path.read_text(encoding="utf-8"))
    change(table)
    path.write_text(json.dumps(table), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        vehicle_type_codes.read(path)
