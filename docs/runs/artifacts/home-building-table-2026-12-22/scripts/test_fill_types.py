"""Run: python -m pytest test_fill_types.py (in this folder)."""
import zipfile

import numpy as np
import pandas as pd
import pytest

from fill_types import DWELLINGS_PER_BUILDING, fill_from_dwellings, published_classes, read_official

TYPES = list(DWELLINGS_PER_BUILDING)


def _table(rows):
    return pd.DataFrame(rows).T.reindex(columns=["total", *TYPES]).astype(float)


def test_gaps_are_filled_from_the_dwellings_of_the_cell():
    buildings = _table({
        "complete": {"total": 10, "FreiEFH": 7, "MFH_3bis6Wohnungen": 3},
        "no_type": {"total": 5},
        "partial": {"total": 9, "FreiEFH": 4},
        "no_row_for_dwellings": {"total": 3},
    })
    dwellings = _table({
        # Published buildings win, whatever the dwellings say.
        "complete": {"FreiEFH": 7, "MFH_3bis6Wohnungen": 60},
        # 8.6 / 4.3 = 2 buildings, the other 3 are one- or two-family buildings.
        "no_type": {"MFH_3bis6Wohnungen": 8.6},
        # 3 dwellings / 22.3 is less than one building, 60 / 8.4 more than two, 3 / 2.66 = 1.128. Rest: 0.872.
        "partial": {"FreiEFH": 4, "MFH_13undmehrWohnungen": 3, "MFH_7bis12Wohnungen": 60, "AndererGebaeudetyp": 3},
        # No building total: the dwellings alone, 3 / 2 = 1.5 buildings.
        "no_building_row": {"Freist_ZFH": 3},
    })

    filled = fill_from_dwellings(buildings, dwellings)

    expected = {"complete": [7, 3, 0], "no_type": [3, 2, 0], "partial": [4 + 9 - 7 - 3 / 2.66, 3, 3 / 2.66],
                "no_row_for_dwellings": [3, 0, 0], "no_building_row": [1.5, 0, 0]}
    assert set(filled.index) == set(expected) and list(filled) == ["geb_efh_zfh", "geb_mfh", "geb_sonst"]
    for cell, counts in expected.items():
        np.testing.assert_allclose(filled.loc[cell], counts, rtol=0, atol=1e-12, err_msg=cell)
    assert published_classes(buildings).loc["partial"].tolist() == [4, 0, 0]


def test_types_that_exceed_the_total_leave_no_negative_rest():
    buildings = _table({"cell": {"total": 3, "FreiEFH": 3}})
    dwellings = _table({"cell": {"FreiEFH": 3, "MFH_3bis6Wohnungen": 6}})
    assert fill_from_dwellings(buildings, dwellings).loc["cell"].tolist() == [3, pytest.approx(6 / 4.3), 0]


def test_official_file_is_read_with_its_gaps(tmp_path):
    header = ";".join(["GITTER_ID_100m", "x_mp_100m", "y_mp_100m", "Insgesamt_Gebaeude", *TYPES, "Zeichen"])
    lines = [header, "A;1;2;5;4" + ";–" * 9 + ";", "B;1;2;3" + ";–" * 10 + ";KLAMMERN", "C;1;2;9" + ";3" * 10 + ";"]
    with zipfile.ZipFile(tmp_path / "table.zip", "w") as archive:
        archive.writestr("Zensus2022_Gebaeude_100m-Gitter.csv", "\n".join(lines))
        archive.writestr("Zensus2022_Gebaeude_1km-Gitter.csv", "\n".join([header, "A;1;2;50" + ";5" * 10 + ";"]))
    table = read_official(tmp_path / "table.zip", ["A", "B"])
    assert table.index.tolist() == ["A", "B"] and table.total.tolist() == [5, 3]
    assert table.loc["A", "FreiEFH"] == 4 and table[TYPES].isna().sum(axis=1).tolist() == [9, 10]
    assert read_official(tmp_path / "table.zip", ["A", "B"], grid="1km").total.to_dict() == {"A": 50}
