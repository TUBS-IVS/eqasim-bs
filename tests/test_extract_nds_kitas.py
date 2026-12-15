from scripts.extract_nds_kitas import parse_kita_rows, filter_zgb_units


def test_parse_kita_rows_extracts_code_name_plaetze():
    rows = [
        ["101     Braunschweig,Stadt", "211", "-", "57", "56", "98", "13112", "2772"],
        ["151401  Boldecker Land, SG", "13", "-", "7", "2", "4", "656", "160"],
        ["", ""],
    ]
    out = parse_kita_rows(rows)
    assert {"lsn_code": "101", "name": "Braunschweig,Stadt",
            "einrichtungen": 211.0, "plaetze": 13112.0} in out
    boldeck = [r for r in out if r["lsn_code"] == "151401"][0]
    assert boldeck["plaetze"] == 656.0


def test_filter_zgb_units_keeps_kreisfrei_3digit_and_landkreis_6digit():
    rows = [
        {"lsn_code": "101", "name": "BS", "einrichtungen": 1.0, "plaetze": 13112.0},
        {"lsn_code": "151", "name": "Gifhorn (Kreis total)", "einrichtungen": 1.0, "plaetze": 9453.0},
        {"lsn_code": "151009", "name": "Gifhorn Stadt", "einrichtungen": 1.0, "plaetze": 2240.0},
        {"lsn_code": "241001", "name": "Hannover (out)", "einrichtungen": 1.0, "plaetze": 99.0},
    ]
    out = filter_zgb_units(rows)
    codes = {r["lsn_code"] for r in out}
    assert codes == {"101", "151009"}


def test_kita_audit_reconciles_types_and_preserves_unknowns():
    import pandas as pd
    import pytest
    from scripts.extract_nds_kitas import parse_kita_controls

    data = [["101 City", "7", "1", "2", "1", "3", "350"],
            ["102 City", "2", "-", ".", "1", "1", "80"],
            ["151 District", "9", "2", "2", "2", "3", "510"]]
    result = parse_kita_controls(data)
    assert result.index.tolist() == ["101", "102"]
    assert result.loc["101", "facilities"] == 7
    assert result.loc["102", "u3_only"] == 0
    assert pd.isna(result.loc["102", "preschool"])
    data[0][1] = "6"
    with pytest.raises(ValueError, match="101"):
        parse_kita_controls(data)
