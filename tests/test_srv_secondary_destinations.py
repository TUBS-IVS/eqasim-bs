"""SrV 2023 destination shares of secondary activities (issue #748, Task 9b).

Covers ``braunschweig/calibration/srv_secondary_destinations.py`` (the purpose mapping, the SrV
harmonisation to the shared trip contract, :func:`destination_shares` and
:func:`braunschweig_district_shares`) and ``scripts/extract_srv_secondary_destinations.py``. Every
expected share below is computed by hand from the tiny frames. The raw SrV files are local-only, so
the regeneration test skips in CI and in a fresh worktree; ``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name
another ``eqasim-data/data/braunschweig`` folder that holds them (the variable the other data-gated
SrV tests read).
"""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_secondary_destinations as D

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"

BRAUNSCHWEIG = "03101000"
SALZGITTER = "03102000"
WOLFSBURG = "03103000"
GIFHORN = "03151009"
WOLFENBUETTEL = "03158037"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _trips(rows, group="leisure"):
    """Contract frame from (household, home, destination, weight[, home_district, destination_district])."""
    records = []
    for row in rows:
        household, home, destination, weight = row[:4]
        home_district, destination_district = (row[4], row[5]) if len(row) > 4 else (np.nan, np.nan)
        records.append({"household_id": household, "activity_group": group, "home_municipality": home,
                        "destination_municipality": destination, "home_district": home_district,
                        "destination_district": destination_district, "weight": weight})
    return pd.DataFrame(records)


def _counted_header_lines(path):
    """The header lines that carry measured counts (the rest is fixed text, the date or the code state)."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    counted = [line for line in lines if line.startswith(("# SrV harmonisation:", "# Exclusions:",
                                                          "# School-weight correction:"))]
    assert counted, path
    return counted


def _row(table, group, area):
    selected = table[(table["activity_group"] == group) & (table["home_area"] == area)]
    assert len(selected) == 1
    return selected.iloc[0]


def test_purpose_mapping_covers_every_code_once():
    # The codebook's V_ZWECK code list (SrV2023_Datenkodierung_SciUse.xlsx, transcribed in srv_fine_purpose).
    assert set(D.V_ZWECK_LABELS) == set(range(1, 20)) | {-10, 70}
    in_scope, out_of_scope = set(D.ACTIVITY_GROUP_BY_V_ZWECK), set(D.OUT_OF_SCOPE_V_ZWECK)
    assert not in_scope & out_of_scope
    assert in_scope | out_of_scope == set(D.V_ZWECK_LABELS)
    # Step 0 of the task: daily and other shopping are separate codes, a private visit is its own code.
    assert D.ACTIVITY_GROUP_BY_V_ZWECK == {8: "shop_daily", 9: "shop_non_daily", 10: "errand", 11: "errand",
                                           12: "escort", 13: "leisure", 14: "leisure", 15: "visit",
                                           16: "leisure", 17: "leisure", 18: "leisure"}
    groups = D.activity_group_of(pd.Series([8, 15, 12, 19, -10, 1]))
    assert groups.iloc[:3].tolist() == ["shop_daily", "visit", "escort"] and groups.iloc[3:].isna().all()
    with pytest.raises(ValueError, match="99"):
        D.activity_group_of(pd.Series([8, 99]))


def test_srv_trips_are_harmonised_to_the_shared_contract():
    raw_trips = pd.DataFrame({
        "HHNR": [1, 1, 1, 1, 2, 2],
        "PNR": [1, 1, 2, 1, 1, 1],
        "WNR": [1, 2, 1, 3, 1, 2],
        "V_ZWECK": [8, 19, 15, 12, 16, 9],
        "V_ZIEL_AGS": [3101000, 3101000, 3102000, -8, 3101000, 3101000],
        "V_ZIEL_OBERBEZIRK": [3, 1, 1, -7, -7, 2],
        "MITTL_WERKTAG": [1] * 6,
    })
    households = pd.DataFrame({"HHNR": [1, 2], "AGS": [3101000, 3102000], "OBERBEZIRK": [4, 1]})
    # the corrected weight of trip (1, 1, 1) differs from every raw weight: it must be the one joined
    weighted = pd.DataFrame({"pid": ["1_1", "1_1", "1_2", "1_1", "2_1"], "seq": [1, 2, 1, 3, 1],
                             "weight": [7.5, 1.0, 2.0, 3.0, 4.0]})
    out = D.harmonise_srv_trips(raw_trips, households, weighted).sort_values("weight").reset_index(drop=True)

    nan = float("nan")
    assert out["activity_group"].tolist() == ["visit", "escort", "leisure", "shop_daily", "shop_non_daily"]
    assert out["weight"].tolist() == pytest.approx([2.0, 3.0, 4.0, 7.5, nan], nan_ok=True)
    assert out["home_municipality"].tolist() == [BRAUNSCHWEIG, BRAUNSCHWEIG, SALZGITTER, BRAUNSCHWEIG, SALZGITTER]
    assert out["destination_municipality"].where(out["destination_municipality"].notna(), None).tolist() == [
        SALZGITTER, None, BRAUNSCHWEIG, BRAUNSCHWEIG, BRAUNSCHWEIG]  # -8 is an unknown destination
    # the district is read for Braunschweig homes and Braunschweig destinations only; -7 is unknown
    assert out["home_district"].tolist() == pytest.approx([4, 4, nan, 4, nan], nan_ok=True)
    assert out["destination_district"].tolist() == pytest.approx([nan, nan, nan, 3, 2], nan_ok=True)
    assert out.attrs["diagnostics"]["n_trips_out_of_scope"] == 1
    assert out.attrs["diagnostics"]["n_trips_without_weight"] == 1

    with pytest.raises(ValueError, match="MITTL_WERKTAG"):
        D.harmonise_srv_trips(raw_trips.assign(MITTL_WERKTAG=[1, 1, 1, 1, 1, 0]), households, weighted)


def test_negative_weights_are_dropped_and_counted():
    rows = [(h, GIFHORN, GIFHORN, 1.0) for h in range(18)] + [(h, GIFHORN, BRAUNSCHWEIG, 3.0) for h in range(18)]
    rows += [(90, GIFHORN, BRAUNSCHWEIG, -6.0), (91, GIFHORN, BRAUNSCHWEIG, -1.0), (92, GIFHORN, BRAUNSCHWEIG, np.nan)]
    rows += [(93, GIFHORN, np.nan, 5.0), (94, GIFHORN, np.nan, 5.0)]
    table = D.destination_shares(_trips(rows), "weight", n_replicates=20)

    row = _row(table, "leisure", "03151")
    assert row["n_trips"] == 36 and not row["pooled"]
    assert row["share_own_municipality"] == pytest.approx(18 / 72) and row["share_braunschweig"] == pytest.approx(54 / 72)
    diagnostics = table.attrs["diagnostics"]
    assert diagnostics["n_trips_input"] == 41
    assert diagnostics["n_trips_invalid_weight"] == 3
    assert diagnostics["n_trips_unknown_destination"] == 2
    assert diagnostics["n_trips_used"] == 36


def test_small_cells_are_pooled_and_marked():
    rows = ([(h, GIFHORN, GIFHORN, 1.0) for h in range(30)] + [(h, GIFHORN, BRAUNSCHWEIG, 1.0) for h in range(30, 40)]
            + [(h, WOLFENBUETTEL, BRAUNSCHWEIG, 1.0) for h in range(40, 50)])
    table = D.destination_shares(_trips(rows), "weight", n_replicates=20)

    gifhorn, wolfenbuettel, pooled = (_row(table, "leisure", area) for area in ("03151", "03158", "all"))
    assert not gifhorn["pooled"] and gifhorn["share_own_municipality"] == pytest.approx(0.75)
    assert not pooled["pooled"] and pooled["n_trips"] == 50
    assert pooled["share_own_municipality"] == pytest.approx(0.6) and pooled["share_braunschweig"] == pytest.approx(0.4)
    # ten trips: below the 30-trip floor, so the row carries the pooled shares and their errors, and says so
    assert wolfenbuettel["pooled"] and wolfenbuettel["n_trips"] == 10
    share_columns = [c for c in table.columns if c.startswith("share_")]
    assert wolfenbuettel[share_columns].tolist() == pooled[share_columns].tolist()
    assert table.attrs["diagnostics"]["n_cells_pooled"] == 1


def test_cells_without_trips_are_not_counted_as_pooled():
    """Two groups in disjoint Kreise: the (group, Kreis) cells without a trip are no table row and
    were never pooled, so the pooled count stays 0."""
    leisure = _trips([(h, GIFHORN, GIFHORN, 1.0) for h in range(40)], group="leisure")
    visit = _trips([(100 + h, WOLFENBUETTEL, BRAUNSCHWEIG, 1.0) for h in range(40)], group="visit")
    table = D.destination_shares(pd.concat([leisure, visit], ignore_index=True), "weight", n_replicates=20,
                                 min_cell_trips=5)
    assert len(table) == 4 and not table["pooled"].any()
    assert table.attrs["diagnostics"]["n_cells_pooled"] == 0


def test_shares_sum_to_one_per_row():
    rows = [(1, BRAUNSCHWEIG, BRAUNSCHWEIG, 2.0), (1, BRAUNSCHWEIG, WOLFSBURG, 1.0), (1, BRAUNSCHWEIG, SALZGITTER, 1.0),
            (2, GIFHORN, GIFHORN, 1.0), (2, GIFHORN, BRAUNSCHWEIG, 1.0), (2, GIFHORN, "03151002", 1.0),
            (2, GIFHORN, "03154028", 1.0), (2, GIFHORN, "03241001", 2.0), (2, GIFHORN, WOLFSBURG, 2.0)]
    table = D.destination_shares(_trips(rows), "weight", min_cell_trips=1, n_replicates=20)

    expected = {  # own municipality first: a Braunschweig resident's trip inside the city is own, not braunschweig
        "03101": dict(own_municipality=2 / 4, braunschweig=0, wolfsburg=1 / 4, salzgitter=1 / 4, other_region=0,
                      outside_region=0),
        "03151": dict(own_municipality=1 / 8, braunschweig=1 / 8, wolfsburg=2 / 8, salzgitter=0, other_region=2 / 8,
                      outside_region=2 / 8),
        "all": dict(own_municipality=3 / 12, braunschweig=1 / 12, wolfsburg=3 / 12, salzgitter=1 / 12,
                    other_region=2 / 12, outside_region=2 / 12),
    }
    assert sorted(table["home_area"]) == sorted(expected)
    for area, shares in expected.items():
        row = _row(table, "leisure", area)
        assert {key: row["share_" + key] for key in shares} == pytest.approx(shares)
    share_columns = ["share_" + key for key in D.DESTINATION_CATEGORIES]
    assert np.allclose(table[share_columns].sum(axis=1), 1.0)
    # Braunschweig's 0 for its own residents is structural; Gifhorn's 0 for Salzgitter is a sampling zero.
    assert table.set_index("home_area")["structural_zero"].to_dict() == {"03101": "braunschweig", "03151": "none",
                                                                         "all": "none"}


def test_comparable_rows_leave_out_pooled_and_unmatched_cells():
    def table(rows):
        return pd.DataFrame(rows, columns=["activity_group", "home_area", "pooled", "share_own_municipality"])

    srv = table([("leisure", "all", False, 0.8), ("leisure", "03158", True, 0.8), ("leisure", "03151", False, 0.7),
                 ("visit", "03151", False, 0.6)])
    model = table([("leisure", "03151", False, 0.75), ("leisure", "all", False, 0.85), ("leisure", "03158", False, 0.9),
                   ("leisure", "03157", False, 0.5), ("visit", "03151", True, 0.65)])
    srv_rows, model_rows = D.comparable_rows(srv, model)

    # 03158 is pooled in the SrV, visit 03151 on the model side, 03157 has no SrV row: none of them is compared
    expected = [("leisure", "all"), ("leisure", "03151")]
    assert list(zip(srv_rows["activity_group"], srv_rows["home_area"])) == expected
    assert list(zip(model_rows["activity_group"], model_rows["home_area"])) == expected
    assert model_rows["share_own_municipality"].tolist() == [0.85, 0.75]


def test_district_block_only_for_braunschweig_residents():
    rows = [(1, BRAUNSCHWEIG, BRAUNSCHWEIG, 1.0, 1, 1), (1, BRAUNSCHWEIG, BRAUNSCHWEIG, 1.0, 1, 3),
            (1, BRAUNSCHWEIG, SALZGITTER, 2.0, 1, np.nan), (1, BRAUNSCHWEIG, BRAUNSCHWEIG, 5.0, 1, np.nan),
            (2, BRAUNSCHWEIG, BRAUNSCHWEIG, 1.0, 4, 4),
            # a Salzgitter resident whose SrV Oberbezirk is also 1: never part of the Braunschweig block
            (3, SALZGITTER, BRAUNSCHWEIG, 10.0, 1, 1)]
    table = D.braunschweig_district_shares(_trips(rows), "weight", min_cell_trips=1, n_replicates=20)

    assert set(table["home_district"]) == {"1", "4", "all"}
    shares = table.set_index(["home_district", "destination_district"])["share"]
    assert shares.loc["1"].to_dict() == pytest.approx({"1": 0.25, "2": 0, "3": 0.25, "4": 0, "5": 0, "6": 0,
                                                       "outside_braunschweig": 0.5})
    assert shares.loc["all"].to_dict() == pytest.approx({"1": 0.2, "2": 0, "3": 0.2, "4": 0.2, "5": 0, "6": 0,
                                                         "outside_braunschweig": 0.4})
    assert np.allclose(table.groupby(["activity_group", "home_district"])["share"].sum(), 1.0)
    assert table.set_index("home_district")["n_trips"].loc["all"].unique().tolist() == [4]
    assert table.attrs["diagnostics"]["n_trips_unknown_destination_district"] == 1
    assert table.attrs["diagnostics"]["n_trips_not_braunschweig_resident"] == 1


def test_standard_error_is_seeded_and_reproducible():
    # 40 households of two trips each, both to the same place: half stay in Gifhorn, half go to Braunschweig.
    rows = [(h, GIFHORN, GIFHORN if h % 2 else BRAUNSCHWEIG, 1.0) for h in range(40) for _ in range(2)]
    trips = _trips(rows)
    first = D.destination_shares(trips, "weight", seed=7)
    again = D.destination_shares(trips.sample(frac=1.0, random_state=3), "weight", seed=7)
    other = D.destination_shares(trips, "weight", seed=8)

    se = _row(first, "leisure", "all")["share_own_municipality_se"]
    assert _row(again, "leisure", "all")["share_own_municipality_se"] == pytest.approx(se, rel=1e-12)
    assert _row(other, "leisure", "all")["share_own_municipality_se"] != se
    # Households are the clusters: the bootstrap error of a half share over 40 households is
    # sqrt(0.25 / 40) = 0.079; resampling the 80 trips instead would give sqrt(0.25 / 80) = 0.056.
    # 200 replicates estimate it to about 5 %, so the band is about three and a half of those wide.
    assert 0.065 < se < 0.093


def test_bootstrap_in_replicate_chunks_gives_the_same_table(monkeypatch):
    """The replicate sums are built in chunks to bound the memory of large model tables; a chunk
    boundary must not change a single value (each replicate column sums the same rows in order)."""
    rows = ([(h, GIFHORN, GIFHORN if h % 3 else BRAUNSCHWEIG, 1.0 + h % 4) for h in range(60) for _ in range(2)]
            + [(100 + h, WOLFENBUETTEL, WOLFSBURG if h % 2 else WOLFENBUETTEL, 2.0) for h in range(40)])
    trips = _trips(rows)
    whole = D.destination_shares(trips, "weight", min_cell_trips=5, n_replicates=23, seed=7)
    monkeypatch.setattr(D, "BOOTSTRAP_CHUNK_ELEMENTS", 50)  # a few replicates per chunk, chunks of uneven size
    chunked = D.destination_shares(trips, "weight", min_cell_trips=5, n_replicates=23, seed=7)
    pd.testing.assert_frame_equal(chunked, whole, check_exact=True)


@pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                    reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")
def test_committed_table_matches_a_fresh_extraction(tmp_path):
    # Reads the full raw SrV files and bootstraps 200 replicates (about five seconds); no fixture can
    # show that the committed tables are what the committed code makes of the raw data.
    extract = _load("extract_srv_secondary_destinations")
    out = tmp_path / D.DESTINATION_SHARES_TABLE
    assert extract.main(["--raw-dir", str(RAW_SRV), "--out", str(out)]) == 0
    for name in (D.DESTINATION_SHARES_TABLE, D.DISTRICT_SHARES_TABLE):
        # the counts in the header (harmonisation, drops, the school-weight effect) are measured data too
        assert _counted_header_lines(tmp_path / name) == _counted_header_lines(COMMITTED / name), name
        fresh = pd.read_csv(tmp_path / name, comment="#")
        committed = pd.read_csv(COMMITTED / name, comment="#")
        assert list(fresh.columns) == list(committed.columns) and len(fresh) == len(committed), name
        for column in fresh.columns:
            if pd.api.types.is_float_dtype(committed[column]):
                assert np.allclose(fresh[column], committed[column], rtol=1e-9, atol=1e-12, equal_nan=True), column
            else:
                assert fresh[column].astype(str).tolist() == committed[column].astype(str).tolist(), column
