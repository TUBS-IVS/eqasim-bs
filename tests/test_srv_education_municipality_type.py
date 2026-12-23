"""SrV 2023 school distances by municipality type with the support of each cell (issue #357, #279).

Covers ``braunschweig/calibration/srv_education_municipality_type.py`` and
``scripts/extract_srv_education_distance_by_municipality_type.py``. The decisive check ties the single-type
rows of the committed table to the ``rs7`` rows of the committed education target table (both files are
committed, so it runs in CI); both carry the school-corrected weight (ADR-0285), which only the university rows
feel. The raw SrV files are local-only, so the two regeneration tests skip in CI and in a fresh worktree;
``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name another ``eqasim-data/data/braunschweig`` folder that holds them (the
variable the other data-gated SrV tests read).
"""
import hashlib
import importlib.util
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_distance_targets as T
from braunschweig.calibration import srv_education_municipality_type as M

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"

# SHA256 of the data rows (comment lines excluded, LF) of a plain-weight run: the rows of the table at commit 942c885e6,
# with the cells below ten households withheld and the column values_withheld added
# (ADR-0285); every other value is the one of that commit.
PLAIN_DATA_ROWS_SHA256 = "962a14b66a993e2dab48c89a87a3d75c24e476f6a184fd342c88f445b7d1b250"

GRUNDSCHULE_PURPOSE, GRUNDSCHULE_AGE = 4, 7
MUNICIPALITY_A, MUNICIPALITY_B = 3151009, 3151002


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _obs(rows):
    """Primary-school observations from (household, type code, distance km, weight)."""
    return pd.DataFrame({"hhnr": [r[0] for r in rows], "pnr": 1, "kreis": "03151",
                         "regiostar7": [r[1] for r in rows], "purpose_code": GRUNDSCHULE_PURPOSE,
                         "age": float(GRUNDSCHULE_AGE), "distance_km": [float(r[2]) for r in rows],
                         "weight": [float(r[3]) for r in rows]})


def _household_ags(obs, municipality_of=lambda hhnr: MUNICIPALITY_A):
    return pd.Series({hhnr: municipality_of(hhnr) for hhnr in sorted(set(obs["hhnr"]))})


def _table(obs, household_ags=None, **kwargs):
    kwargs.setdefault("n_bootstrap", 20)
    return M.build_municipality_type_table(
        obs, _household_ags(obs) if household_ags is None else household_ags, **kwargs)


def _cell(table, group, level="grundschule"):
    selected = table[(table["education_level"] == level) & (table["type_group"] == group)]
    assert len(selected) == 1
    return selected.iloc[0]


def _publish_every_cell(monkeypatch):
    """Switch the ten-household rule off for a test of the arithmetic on a handful of households."""
    monkeypatch.setattr(M, "MIN_DISCLOSURE_HOUSEHOLDS", 1)


def _type_rows(households_per_type, persons_per_household=1):
    """One observation per person: ``households_per_type`` maps a type code to its number of households."""
    rows = []
    for code, count in households_per_type.items():
        for h in range(count):
            rows += [(code * 1000 + h, code, 1.0 + h % 7, 1.0)] * persons_per_household
    return rows


def test_cell_below_ten_households_keeps_its_counts_and_withholds_every_value():
    # type 72: 9 households with 18 persons; type 75: 10 households with 20 persons
    table = _table(_obs(_type_rows({72: 9, 75: 10}, persons_per_household=2)))
    counts = ["education_level", "type_group", "n_persons", "n_households", "meets_person_floor", "values_withheld"]
    values = [column for column in M.COLUMNS if column not in counts]

    withheld = _cell(table, "72")
    assert (withheld["n_persons"], withheld["n_households"], withheld["values_withheld"]) == (18, 9, True)
    assert withheld[values].isna().all()
    published = _cell(table, "75")
    assert (published["n_persons"], published["n_households"], published["values_withheld"]) == (20, 10, False)
    assert published[values].notna().all()
    # no respondents is another state than withheld
    empty = _cell(table, "73")
    assert (empty["n_persons"], empty["values_withheld"]) == (0, False)


def test_pool_that_would_reveal_a_withheld_type_is_withheld_too():
    # 73 (9 households) is small; 73_74 minus 74 and 72_73_74 minus 72 minus 74 would each give it back.
    # 75 and 77 are small, but 75_76_77 minus 76 leaves both together (16 households), which reveals neither.
    table = _table(_obs(_type_rows({72: 20, 73: 9, 74: 20, 75: 8, 76: 12, 77: 8})))
    withheld = set(table.loc[(table["education_level"] == "grundschule") & table["values_withheld"], "type_group"])
    assert withheld == {"73", "73_74", "72_73_74", "75", "77"}
    assert table.attrs["diagnostics"]["n_cells_withheld_small"] == 3
    assert table.attrs["diagnostics"]["n_pools_withheld_recoverable"] == 2


def test_pool_holds_exactly_the_persons_of_its_types(monkeypatch):
    _publish_every_cell(monkeypatch)
    # persons per type 72..77: 3, 2, 4, 1, 5, 2 with distinct distances and weights
    rows, hhnr = [], 0
    for code, count in zip(range(72, 78), (3, 2, 4, 1, 5, 2)):
        for i in range(count):
            hhnr += 1
            rows.append((hhnr, code, 1.0 + 3.0 * (code - 72) + i, 1.0 + i))
    table = _table(_obs(rows))

    assert [int(_cell(table, group)["n_persons"]) for group in M.TYPE_POOLS] == [6, 9, 8]
    # 73 (distances 4, 5; weights 1, 2) and 74 (7, 8, 9, 10; weights 1 to 4): weighted mean by hand
    pool = _cell(table, "73_74")
    assert pool["mean_km"] == pytest.approx((4 * 1 + 5 * 2 + 7 * 1 + 8 * 2 + 9 * 3 + 10 * 4) / 13)
    # the shares of a pool count its own persons only: 4 km (weight 1) falls in 2_5, 5 km (the lower edge of
    # 5_10, with 7 to 9 km: weights 2 + 1 + 2 + 3), 10 km (weight 4, the lower edge of 10_20) in 10_20
    assert pool["share_2_5"] == pytest.approx(1 / 13) and pool["share_5_10"] == pytest.approx(8 / 13)
    assert pool["share_10_20"] == pytest.approx(4 / 13)
    assert _cell(table, "75_76_77")["n_persons"] == 1 + 5 + 2
    assert _cell(table, "75")["n_persons"] == 1


def test_floor_is_met_at_200_persons_and_not_at_199():
    def floor(n_persons):
        table = _table(_obs([(h, 72, 1.0, 1.0) for h in range(n_persons)]))
        return bool(_cell(table, "72")["meets_person_floor"])

    assert floor(200) and not floor(199)
    with pytest.raises(ValueError, match="min_persons"):
        _table(_obs([(1, 72, 1.0, 1.0)]), min_persons=0)


def test_largest_municipality_share_is_unweighted(monkeypatch):
    _publish_every_cell(monkeypatch)
    # three persons live in municipality A (one with a huge weight), one in B: 3/4 of the persons, not of the weight
    rows = [(1, 73, 1.0, 1.0), (2, 73, 2.0, 1.0), (3, 73, 3.0, 1.0), (4, 73, 4.0, 1000.0)]
    obs = _obs(rows)
    table = _table(obs, _household_ags(obs, lambda hhnr: MUNICIPALITY_B if hhnr == 4 else MUNICIPALITY_A))

    cell = _cell(table, "73")
    assert cell["largest_municipality_share"] == pytest.approx(3 / 4)
    assert (cell["n_municipalities"], cell["n_households"], cell["n_persons"]) == (2, 4, 4)
    assert cell["n_effective_kish"] == pytest.approx((1003.0 ** 2) / (3 + 1000.0 ** 2))


def test_unknown_type_raises_and_missing_type_is_excluded_and_counted():
    rows = [(1, 72, 1.0, 1.0), (2, 73, 2.0, 1.0), (3, -1, 3.0, 1.0)]
    table = _table(_obs(rows), max_unknown_type_share=0.5)
    # the person without a type (-1) is in no cell and is counted with its rate
    assert _cell(table, "72_73_74")["n_persons"] == 2
    assert table.attrs["diagnostics"]["n_type_unknown"] == 1
    assert table.attrs["diagnostics"]["n_persons_with_level"] == 3
    # a mostly unreadable type column is a broken read, not a result
    with pytest.raises(ValueError, match="unknown"):
        _table(_obs(rows), max_unknown_type_share=0.2)
    # any other code outside 72 to 77 must not fall out of a pool silently
    for code in (71, 78, 0):
        with pytest.raises(ValueError, match=str(code)):
            _table(_obs(rows + [(4, code, 4.0, 1.0)]))
    with pytest.raises(ValueError, match="household"):
        _table(_obs(rows), _household_ags(_obs(rows)).iloc[:2])


def test_committed_table_ties_to_the_committed_education_table():
    table = M.load_municipality_type_table(COMMITTED)
    education = T.load_education_targets(COMMITTED)

    assert list(table.columns) == M.COLUMNS
    assert table.groupby("education_level").size().to_dict() == {level: 9 for level in T.COMPARABLE_LEVELS}
    rs7 = education[(education["level_geo"] == "rs7")].set_index(["education_level", "code"])
    n_compared = 0
    for level in T.COMPARABLE_LEVELS:
        singles = table[(table["education_level"] == level) & table["type_group"].isin([str(t) for t in range(72, 78)])]
        for _, row in singles.iterrows():
            reference = rs7.loc[(level, row["type_group"])]
            assert row["n_persons"] == reference["n_persons"], (level, row["type_group"])
            # the same household rule on the same persons, so both tables withhold the same single-type cells
            assert row["values_withheld"] == reference["values_withheld"], (level, row["type_group"])
            if row["values_withheld"]:
                continue
            n_compared += 1
            for column in ["mean_km", "median_km", "emd_noise_95"] + [f"share_{b}" for b in T.EDUCATION_BAND_LABELS]:
                assert row[column] == pytest.approx(reference[column], rel=1e-9), (level, row["type_group"], column)
        # the pools add up over their types
        persons = singles.set_index("type_group")["n_persons"]
        for group, types in M.TYPE_POOLS.items():
            pool = table[(table["education_level"] == level) & (table["type_group"] == group)].iloc[0]
            assert pool["n_persons"] == sum(persons[str(t)] for t in types)
    assert n_compared == 25                # of the 30 single-type cells
    small = table["n_households"].between(1, M.MIN_DISCLOSURE_HOUSEHOLDS - 1)
    assert (table["values_withheld"] == small).all() and int(small.sum()) == 6
    value_columns = M.COLUMNS[M.COLUMNS.index("n_municipalities"):M.COLUMNS.index("meets_person_floor")]
    assert table.loc[small, value_columns].isna().all(axis=None)
    assert table.loc[~small, value_columns].notna().all(axis=None)
    assert (table["meets_person_floor"] == (table["n_persons"] >= M.DEFAULT_MIN_PERSONS)).all()
    assert table["largest_municipality_share"].dropna().between(0, 1).all()


def test_length_limit_dropouts_count_persons_whose_every_education_trip_is_invalid_beyond_the_limit():
    # Each person has one home->education trip. Person 1 (age 22, purpose 6 = university): routed 140 km, flagged
    # invalid, so dropped. Person 2 (age 7, grundschule): 140 km but another, valid trip home->education: kept.
    # Person 3 (age 22): invalid without a recorded length: dropped for another reason, not counted. Person 4: valid.
    def trip(hhnr, purpose, length, flag):
        return {"HHNR": hhnr, "PNR": 1, "V_START_LAGE": 1, "V_ZIEL_LAGE": 2, "V_ZWECK": purpose, "E_START_ZWECK": 0,
                "GIS_LAENGE": length, "GIS_LAENGE_GUELTIG": flag}
    trips = pd.DataFrame([trip(1, 6, 140.0, -7), trip(2, 4, 140.0, -7), trip(2, 4, 3.0, 1), trip(3, 6, -9.0, -7),
                          trip(4, 6, 60.0, 1)])
    persons = pd.DataFrame({"HHNR": [1, 2, 3, 4], "PNR": 1, "V_ALTER": [22, 7, 22, 22]})
    found = M.length_limit_dropouts(trips, persons, T.EDUCATION_PURPOSES, 100.0)
    assert found["n_trips_beyond_limit"] == 2 and found["n_valid_beyond_limit"] == 0
    assert found["longest_valid_km"] == 60.0
    assert found["n_persons_dropped_beyond_limit_by_level"] == {"university": 1}


def _header_date(path):
    """The ISO date of the ``generated by ... on <date>.`` header line."""
    text = Path(path).read_text(encoding="utf-8")
    found = re.search(
        r"generated by\s+#\s+scripts/extract_srv_education_distance_by_municipality_type\.py on (\d{4}-\d{2}-\d{2})\.",
        text)
    assert found, "the header names no generation date"
    return found.group(1)


@pytest.mark.parametrize("explicit_out_dir", [False, True], ids=["default_out_dir", "committed_out_dir"])
def test_plain_weight_run_refuses_the_committed_output_folder(explicit_out_dir, tmp_path, capsys):
    # The plain table carries the name of the committed school-corrected one, so the guard must fire before
    # anything is read or written (the raw folder here is empty, which would raise another error).
    extract = _load("extract_srv_education_distance_by_municipality_type")
    out_dir = ["--out-dir", str(extract.OUT_DEFAULT)] if explicit_out_dir else []
    with pytest.raises(SystemExit) as stop:
        extract.main(["--raw", str(tmp_path), "--plain-weight", *out_dir])
    assert stop.value.code == 2
    assert "would overwrite the committed school-corrected table" in capsys.readouterr().err


@pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                    reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")
def test_committed_table_is_reproduced(tmp_path):
    # Reads the full raw SrV files and selects the education observations (a few seconds); no fixture can
    # show that the committed table is what the committed code makes of the raw data. The date is the
    # committed header's, so the bytes can match.
    extract = _load("extract_srv_education_distance_by_municipality_type")
    assert extract.main(["--raw", str(RAW_SRV), "--out-dir", str(tmp_path),
                         "--generated-on", _header_date(COMMITTED / M.MUNICIPALITY_TYPE_TABLE)]) == 0
    # a Windows checkout with core.autocrlf turns the committed file's LF into CRLF; the index holds LF
    committed = (COMMITTED / M.MUNICIPALITY_TYPE_TABLE).read_bytes().replace(b"\r\n", b"\n")
    assert (tmp_path / M.MUNICIPALITY_TYPE_TABLE).read_bytes() == committed


@pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                    reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")
def test_plain_weight_run_reproduces_the_data_rows_of_the_earlier_table(tmp_path):
    extract = _load("extract_srv_education_distance_by_municipality_type")
    assert extract.main(["--raw", str(RAW_SRV), "--out-dir", str(tmp_path), "--plain-weight",
                         "--generated-on", _header_date(COMMITTED / M.MUNICIPALITY_TYPE_TABLE)]) == 0
    text = (tmp_path / M.MUNICIPALITY_TYPE_TABLE).read_bytes().replace(b"\r\n", b"\n")
    rows = b"".join(line for line in text.splitlines(keepends=True) if not line.startswith(b"#"))
    assert hashlib.sha256(rows).hexdigest() == PLAIN_DATA_ROWS_SHA256
