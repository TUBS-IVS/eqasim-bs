import json
from hashlib import sha256

import pytest

from braunschweig.data.kba import vehicle_emissions
from scripts import build_fleet_emissions


def _page(*rows):
    return "\n".join((
        "HSN Fahrzeughersteller TSN Handelsname",
        "Kraftstoff", "code", "Leistung", "kW", "Emissionscode",
        "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18",
        "Fahrzeugklasse",
        "Verzeichnis des KBA, Schadstoff-Typprüfwerte - Klasse M1 - SV 2.2.1, "
        "Stand: 15. September 2026 1",
        *rows,
    ))


def test_snapshot_preserves_fuels_and_distinct_codes(tmp_path, monkeypatch):
    counts = {
        "source_rows": 8, "rows_without_code": 2, "unmatched_rows": 0,
        "distinct_coded_combinations": 5, "coded_type_pairs": 2, "technical_keys": 3,
    }
    monkeypatch.setattr(vehicle_emissions, "EXPECTED_COUNTS", counts)
    output = tmp_path / vehicle_emissions.TABLE
    page = _page(
        "0603 VOLKSWAGEN-VW CJB M1 TOURAN 0001 110 36AG 487.2 35.1",
        "0603 VOLKSWAGEN-VW CJB M1 TOURAN 0001 110 36AG 488.2 35.1",
        "0603 VOLKSWAGEN-VW CJB M1 TOURAN 0001 110 36DG 26.0 0.0400",
        "0603 VOLKSWAGEN-VW CJB M1 TOURAN 0001 110 36AP",
        "0603 VOLKSWAGEN-VW CJB M1 TOURAN 0006 110 36AP",
        "0588 AUDI CAL M1G SQ8 e-tron 0004 226",
        "8566 FORD (D) BMO M1 Kuga 0001 134 297.6 8.4 3.45 36.3 29.1",
        "8566 FORD (D) BMO M1 Kuga\ufffe 0001 134 36EA 297.6 8.4",
    )
    source_files = {}
    for source, provenance in vehicle_emissions.SOURCES.items():
        data = source.encode()
        source_files[source] = tmp_path / f"{source}.pdf"
        source_files[source].write_bytes(data)
        monkeypatch.setitem(provenance, "sha256", sha256(data).hexdigest())
    monkeypatch.setattr(build_fleet_emissions, "_table_pages", lambda _source: [page])
    build_fleet_emissions.build(source_files["sv221"], source_files["sv1"], output)

    snapshot = json.loads(output.read_text(encoding="utf-8"))
    assert snapshot["counts"] == counts
    assert snapshot["stages"] == vehicle_emissions.stage_metadata()
    assert vehicle_emissions.read(output) == {
        ("0588", "CAL", 226): {"0004": ()},
        ("0603", "CJB", 110): {"0001": ("36AG", "36AP", "36DG"), "0006": ("36AP",)},
        ("8566", "BMO", 134): {"0001": ("36EA",)},
    }

    snapshot["rows"].append(snapshot["rows"][0])
    output.write_text(json.dumps(snapshot), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate KBA snapshot key"):
        vehicle_emissions.read(output)

    snapshot["rows"].pop()
    snapshot["sources"]["sv1"]["sha256"] = "0" * 64
    output.write_text(json.dumps(snapshot), encoding="utf-8")
    with pytest.raises(ValueError, match="source provenance"):
        vehicle_emissions.read(output)


@pytest.mark.parametrize("page, message", [
    (_page().replace("Emissionscode", "Andere Spalte"), "SV 2.2.1 header"),
    (_page("0603 VOLKSWAGEN-VW CJB N1 TOURAN 0001 110 36AG"), "SV 2.2.1 row"),
])
def test_rejects_unexpected_pdf_layout(page, message):
    with pytest.raises(ValueError, match=message):
        build_fleet_emissions.parse_pages([page])


@pytest.mark.parametrize("source_name, edition", [("sv221", "SV 2.2.1"), ("sv1", "SV 1")])
def test_builder_rejects_unreviewed_pdf(tmp_path, monkeypatch, source_name, edition):
    source = tmp_path / "other-edition.pdf"
    source.write_bytes(b"not the reviewed source")
    output = tmp_path / vehicle_emissions.TABLE
    if source_name == "sv1":
        monkeypatch.setitem(vehicle_emissions.SOURCES["sv221"], "sha256", sha256(source.read_bytes()).hexdigest())

    with pytest.raises(ValueError, match=f"SHA-256.*{edition}"):
        build_fleet_emissions.build(source, source, output)
    assert not output.exists()


def test_codes_keep_reviewed_substage_and_ordinary_registration_cutoff():
    stages = vehicle_emissions.STAGES
    assert stages["0447"] == ("euro3", 2006)
    assert stages["0469"] == ("euro4", 2010)
    assert stages["36W0"] == ("euro6ab", 2018)
    assert stages["36BA"] == ("euro6ab", 2018)
    assert stages["36ZA"] == ("euro6c", 2018)
    assert stages["36ZD"] == ("euro6c", 2018)
    assert stages["36AA"] == ("euro6c", 2018)
    assert stages["36AD"] == ("euro6c", 2019)
    assert stages["36AG"] == ("euro6dtemp", 2019)
    assert stages["36AJ"] == ("euro6d", 2019)
    assert stages["36DG"] == ("euro6dtemp", 2020)
    assert stages["36AP"] == ("euro6d", 2024)
    assert stages["36EA"] == ("euro6e", 2025)
    assert stages["36EB"] == ("euro6e", 2027)
    assert stages["36EC"] == ("euro6e", None)
    assert "36AR" not in stages  # N1 class III and N2
    assert "35B0" not in stages  # special social needs, not ordinary registrations
