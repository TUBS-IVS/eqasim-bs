"""The vocational school list (BBS) is read from every edition LSN has published."""
import importlib.util
from pathlib import Path

import openpyxl
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "extract_nds_schools.py"

HEADER = ["Schul-\nnummer", "Schulbezeichnung (Teil 1)", "Straße", "PLZ", "Ort",
          "Allgemeiner Gemeinde-\nschlüssel", "Schulform BS 2)", "Anzahl der Schüler/\n-innen",
          "Schulform F1 10)", "Anzahl \nder \nSchüler/\n-innen"]


@pytest.fixture(scope="module")
def schools():
    spec = importlib.util.spec_from_file_location("extract_nds_schools", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _workbook(path, sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name in sheets:
        sheet = book.create_sheet(name)
        sheet.append(["Landesamt"])
        sheet.append(["Berufsbildende Schulen"])
        sheet.append(HEADER)
        sheet.append([12345, "BBS Test", "Weg 1", 38100, "Braunschweig", 101000, "BS", 100, "F1", 20])
    book.save(path)
    return path


@pytest.mark.parametrize("sheets", [["Verzeichnis BBS 2024"], ["Tabelle1"],
                                    ["Hinweise", "Verzeichnis BBS 2024"]])
def test_reads_the_school_sheet_of_each_edition(schools, tmp_path, sheets):
    raw, pupil_cols = schools.read_bbs_raw(_workbook(tmp_path / "bbs.xlsx", sheets))
    assert raw["Kreis"].tolist() == ["101"]
    assert raw["Schulnummer"].tolist() == [12345]
    assert raw[pupil_cols].sum(axis=1).tolist() == [120]


def test_refuses_an_unknown_layout(schools, tmp_path):
    with pytest.raises(ValueError, match="which sheet"):
        schools.read_bbs_raw(_workbook(tmp_path / "bbs.xlsx", ["Teil A", "Teil B"]))
