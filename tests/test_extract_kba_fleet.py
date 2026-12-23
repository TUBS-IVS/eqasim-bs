"""Tests for ``scripts/extract_kba_fleet.py`` and its committed derived CSVs.

These tests read the *real* committed derived CSVs under
``eqasim-data/data/braunschweig/kba/derived/`` and assert their schema,
dtypes, non-emptiness, canonical labels, ZGB coverage and share
normalisation.  The raw xlsx are local-only; tests that need to re-run the
extraction (coercion-count logging) are guarded with skip-if-missing on the
raw inputs.  The pure-helper tests (symbol coercion, label maps) run
unconditionally.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts import extract_kba_fleet as ekf

DERIVED = Path("eqasim-data/data/braunschweig/kba/derived")

RAW_INPUTS_PRESENT = all(
    path.exists() for path in (
        ekf.FZ27_PATH, ekf.FZ12_PATH,
        ekf.MID_BUNDESLAND_PATH, ekf.MID_RAUMTYP_PATH,
    )
)


def _read(name: str) -> pd.DataFrame:
    path = DERIVED / name
    assert path.exists(), f"derived CSV missing (run scripts/extract_kba_fleet.py): {path}"
    frame = pd.read_csv(path, dtype={"kreis_ags5": str})
    assert len(frame) > 0, f"derived CSV is empty: {path}"
    return frame


# --------------------------------------------------------------------------- #
# Symbol coercion (pure helper, no xlsx needed)
# --------------------------------------------------------------------------- #
def test_coerce_count_maps_placeholders_explicitly():
    counter = ekf.CoercionCounter("unit")
    assert ekf._coerce_count("-", counter) == 0.0
    assert ekf._coerce_count("0", counter) == 0.0
    assert np.isnan(ekf._coerce_count(".", counter))
    assert np.isnan(ekf._coerce_count("/", counter))
    assert np.isnan(ekf._coerce_count("()", counter))
    assert np.isnan(ekf._coerce_count("", counter))
    assert np.isnan(ekf._coerce_count(None, counter))
    assert ekf._coerce_count(1234, counter) == 1234.0
    assert ekf._coerce_count("1.234", counter) == 1234.0  # German thousands sep
    # Two "-> 0" ("-", "0") and five "-> NaN" (".", "/", "()", "", None).
    assert counter.to_zero == 2
    assert counter.to_nan == 5


def test_coerce_count_genuine_zero_is_not_a_placeholder():
    counter = ekf.CoercionCounter("unit")
    assert ekf._coerce_count(0, counter) == 0.0
    assert counter.to_zero == 0  # a real numeric 0 must not be counted as coerced


def test_coerce_percent_parses_mid_percent_cells():
    counter = ekf.CoercionCounter("unit")
    assert ekf._coerce_percent("7 %", counter) == 7.0
    assert ekf._coerce_percent("100 %", counter) == 100.0
    assert np.isnan(ekf._coerce_percent("-", counter))


def test_coercion_counter_logs_count(caplog):
    counter = ekf.CoercionCounter("file_x")
    ekf._coerce_count("-", counter)
    ekf._coerce_count(".", counter)
    with caplog.at_level(logging.INFO, logger="extract_kba_fleet"):
        counter.log()
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "file_x" in messages
    assert "coerced placeholders=2" in messages


# --------------------------------------------------------------------------- #
# kba_segment_powertrain.csv (FZ 27.10)
# --------------------------------------------------------------------------- #
def test_segment_powertrain_schema_and_canonical_labels():
    frame = _read("kba_segment_powertrain.csv")
    expected = {"segment", "total", "bev", "phev", "hybrid", "gas", "hydrogen",
                "alt_total", "segment_share", "bev_share"}
    assert expected.issubset(frame.columns)
    assert set(frame["segment"]).issubset(set(ekf.SEGMENT_LABELS))
    assert len(frame) == len(ekf.SEGMENT_LABELS)
    for column in ("total", "bev", "phev", "hybrid", "gas", "segment_share"):
        assert pd.api.types.is_numeric_dtype(frame[column])
    assert frame["total"].gt(0).all()


def test_segment_powertrain_segment_share_sums_to_one():
    frame = _read("kba_segment_powertrain.csv")
    assert frame["segment_share"].sum() == pytest.approx(1.0, abs=1e-6)


def test_segment_powertrain_suppressed_alt_drive_cell_does_not_propagate_nan(monkeypatch):
    """F9: a KBA-suppressed alt-drive cell (placeholder "." / "()") must not
    leave a NaN in bev/phev/hybrid/gas/alt_total (np.nan_to_num guard)."""
    header = [None, "1. Januar 2025"] + [None] * 13
    row = [None] * 15
    row[1] = "Minis"          # col1 = segment label (KBA_SEGMENT_MAP key)
    row[2] = 1000             # col2 = total
    row[7] = "."              # col7 = BEV, KBA-suppressed -> NaN pre-guard
    row[8] = 0                # col8 = fuel cell
    row[9] = 5                # col9 = PHEV
    row[10] = 10              # col10 = hybrid total
    row[13] = "()"            # col13 = gas, KBA-suppressed -> NaN pre-guard
    row[14] = 0               # col14 = hydrogen (Wasserstoff)
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet: [header, row])

    frame = ekf.extract_segment_powertrain()

    assert len(frame) == 1
    for column in ("bev", "phev", "hybrid", "gas", "alt_total"):
        assert not frame[column].isna().any(), f"{column} leaked a NaN"
    assert frame.loc[0, "bev"] == 0.0
    assert frame.loc[0, "gas"] == 0.0
    assert np.isfinite(frame.loc[0, "bev_share"])
    assert np.isfinite(frame.loc[0, "gas_share"])


# --------------------------------------------------------------------------- #
# kba_kreis_powertrain.csv (FZ 27.15)
# --------------------------------------------------------------------------- #
def test_kreis_powertrain_covers_all_zgb_kreise():
    frame = _read("kba_kreis_powertrain.csv")
    expected = {"kreis_ags5", "total", "bev", "phev", "hybrid", "gas",
                "alt_total", "bev_share"}
    assert expected.issubset(frame.columns)
    assert set(frame["kreis_ags5"]) == set(ekf.ZGB_KREISE)
    assert frame["kreis_ags5"].str.startswith("03").all()  # "03" + Kreis3
    assert frame["total"].gt(0).all()
    # BEV share is a plausible registration share (0..30 %).
    assert frame["bev_share"].between(0, 0.30).all()


def test_kreis_powertrain_suppressed_alt_drive_cell_does_not_propagate_nan(monkeypatch):
    """F9: a KBA-suppressed alt-drive cell must not leave a NaN in
    bev/phev/hybrid/gas/alt_total (np.nan_to_num guard)."""
    kreis_code = next(iter(ekf.ZGB_KREISE))
    row = [None] * 15
    row[2] = kreis_code       # col2 = Kennziffer (Kreis AGS-5)
    row[3] = ekf.ZGB_KREISE[kreis_code]
    row[4] = 100000           # col4 = total
    row[5] = 8000             # col5 = alt total
    row[9] = "."              # col9 = BEV, KBA-suppressed -> NaN pre-guard
    row[10] = "()"            # col10 = PHEV, KBA-suppressed -> NaN pre-guard
    row[11] = 500             # col11 = hybrid total
    row[14] = 200             # col14 = gas insgesamt
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet: [row])

    frame = ekf.extract_kreis_powertrain()

    assert len(frame) == 1
    for column in ("bev", "phev", "hybrid", "gas", "alt_total"):
        assert not frame[column].isna().any(), f"{column} leaked a NaN"
    assert frame.loc[0, "bev"] == 0.0
    assert frame.loc[0, "phev"] == 0.0
    assert np.isfinite(frame.loc[0, "bev_share"])
    assert np.isfinite(frame.loc[0, "phev_share"])


# --------------------------------------------------------------------------- #
# kba_gemeinde_private_bev.csv (FZ 27.17)
# --------------------------------------------------------------------------- #
def test_gemeinde_private_bev_covers_zgb_kreise():
    frame = _read("kba_gemeinde_private_bev.csv")
    expected = {"kreis_ags5", "gemeinde", "private_total", "private_bev",
                "private_phev"}
    assert expected.issubset(frame.columns)
    assert set(frame["kreis_ags5"]) == set(ekf.ZGB_KREISE)
    assert frame["private_total"].gt(0).all()
    # Private BEV must not exceed the private total (NaN = KBA-suppressed cell
    # "." coerced to NaN; those are legitimately absent and skipped here).
    observed = frame.dropna(subset=["private_bev"])
    assert (observed["private_bev"] <= observed["private_total"]).all()
    # The suppression rate must stay low (no-silent-fallback sanity bound).
    assert frame["private_bev"].isna().mean() < 0.2


@pytest.mark.parametrize("bezirk, first, repeat", [
    pytest.param("03151 GIFHORN", "ADENBUETTEL", "ADENBUETTEL", id="same_spelling"),
    pytest.param("03151 GIFHORN", "ADENBUETTEL", "ADENBUETTEL,ST.", id="other_spelling"),
    pytest.param("03153 GOSLAR", "HARZ (LANDKREIS GOSLAR),GEMFR.GEB.",
                 "HARZ (LANDKREIS GOSLAR),GEMFR.GEB.", id="unnamed_area_same_spelling"),
])
def test_gemeinde_private_bev_refuses_a_gemeinde_that_appears_twice(monkeypatch, bezirk, first,
                                                                    repeat):
    """A Gemeinde listed twice must stop the extraction, also under another spelling of its name.

    The downstream consumers key a Gemeinde on ``(kreis_ags5, normalised name)`` and keep one
    value per key, so a repeat would be resolved silently instead of showing up as the source
    defect it is. A row whose name normalises to "" (a gemeindefreies Gebiet) takes part in no
    join, yet the loader refuses its exact repeat, so the extractor must refuse it too: a table
    the extractor writes must never be one the loader refuses.
    """
    def _row(bezirk, gemeinde):
        row = [None] * 10
        row[2], row[3] = bezirk, gemeinde      # col2 Zulassungsbezirk, col3 Gemeinde
        row[7], row[8], row[9] = 1154, 64, 7   # private total, BEV, PHEV
        return row

    sheet = [_row(bezirk, first), _row(None, repeat)]
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: sheet)

    with pytest.raises(RuntimeError, match="duplicate"):
        ekf.extract_gemeinde_private_bev()


# --------------------------------------------------------------------------- #
# kba_fuel_euro_nds.csv (FZ 27.4)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("table, first_column, second_column, count_column", [
    pytest.param("kba_fuel_euro_nds.csv", "fuel", "euro_class", "count", id="fuel_euro_nds"),
    pytest.param("kba_age_fuel.csv", "age_band", "fuel", "pkw_count", id="age_fuel"),
])
def test_per_fuel_share_tables_schema_and_shares(table, first_column, second_column, count_column):
    frame = _read(table)
    assert {first_column, second_column, count_column, "share"}.issubset(frame.columns)
    assert set(frame["fuel"]).issubset(set(ekf.POWERTRAIN_LABELS))
    # Per-fuel shares sum to ~1 (for fuels with a positive total).
    per_fuel = frame.groupby("fuel")["share"].sum()
    for fuel, total in per_fuel.items():
        assert total == pytest.approx(1.0, abs=1e-6), f"fuel {fuel} shares sum to {total}"


# --------------------------------------------------------------------------- #
# kba_age_fuel.csv (FZ 27.7)
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# kba_brand_powertrain.csv (FZ 27.11)
# --------------------------------------------------------------------------- #
def test_brand_powertrain_schema():
    frame = _read("kba_brand_powertrain.csv")
    assert {"brand", "total", "bev", "phev", "hybrid", "gas", "brand_share"}.issubset(frame.columns)
    assert frame["total"].gt(0).all()
    assert frame["brand_share"].sum() == pytest.approx(1.0, abs=1e-6)
    # A few well-known German brands must be present.
    brands = set(frame["brand"].str.upper())
    assert {"VW", "AUDI", "BMW", "MERCEDES"}.issubset(brands)


# --------------------------------------------------------------------------- #
# kba_segment_model.csv (FZ 12.1)
# --------------------------------------------------------------------------- #
def test_segment_model_schema_and_within_segment_shares():
    frame = _read("kba_segment_model.csv")
    assert {"segment", "model", "count", "share"}.issubset(frame.columns)
    assert set(frame["segment"]).issubset(set(ekf.SEGMENT_LABELS))
    per_segment = frame.groupby("segment")["share"].sum()
    for segment, total in per_segment.items():
        assert total == pytest.approx(1.0, abs=1e-6), f"segment {segment} shares sum to {total}"


# --------------------------------------------------------------------------- #
# MiD segment x status (Bundesland / Raumtyp)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name", [
    "mid2023_segment_by_status_bundesland.csv",
    "mid2023_segment_by_status_raumtyp.csv",
])
def test_mid_segment_by_status_schema_and_canonical_labels(name):
    frame = _read(name)
    assert {"region", "segment", "status", "share_pct", "base_weighted"}.issubset(frame.columns)
    assert set(frame["segment"]).issubset(set(ekf.SEGMENT_LABELS))
    assert set(frame["status"]).issubset(set(ekf.STATUS_LABELS))
    # Each (region, segment) block is a column-% over the 5 status classes and
    # sums to ~100 % (ignoring rounding / the rare suppressed cell).
    grouped = frame.groupby(["region", "segment"])["share_pct"].sum()
    valid = grouped.dropna()
    assert (valid.between(95, 105)).mean() > 0.9, "most status blocks should sum to ~100 %"


def test_mid_bundesland_includes_niedersachsen():
    frame = _read("mid2023_segment_by_status_bundesland.csv")
    assert "Niedersachsen" in set(frame["region"])
    # 16 Bundeslaender x 13 MiD segments x 5 status classes.
    assert frame["region"].nunique() == 16
    assert frame["status"].nunique() == 5


def test_mid_raumtyp_has_seven_raumtypen():
    frame = _read("mid2023_segment_by_status_raumtyp.csv")
    assert frame["region"].nunique() == 7


# --------------------------------------------------------------------------- #
# Re-extraction logs the coercion count (primary-path / no-silent-fallback)
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not RAW_INPUTS_PRESENT,
                    reason="raw KBA/MiD xlsx are local-only; not present here")
def test_segment_powertrain_extraction_logs_coercion_count(caplog):
    with caplog.at_level(logging.INFO, logger="extract_kba_fleet"):
        frame = ekf.extract_segment_powertrain()
    assert len(frame) == len(ekf.SEGMENT_LABELS)
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "coerced placeholders=" in messages
    assert "numeric cells=" in messages


@pytest.mark.skipif(not RAW_INPUTS_PRESENT,
                    reason="raw KBA/MiD xlsx are local-only; not present here")
def test_extraction_is_idempotent_for_kreis_powertrain():
    # Re-running the parser on the unchanged xlsx reproduces the committed CSV.
    fresh = ekf.extract_kreis_powertrain()
    committed = pd.read_csv(DERIVED / "kba_kreis_powertrain.csv", dtype={"kreis_ags5": str})
    fresh_sorted = fresh.sort_values("kreis_ags5").reset_index(drop=True)
    committed_sorted = committed.sort_values("kreis_ags5").reset_index(drop=True)
    pd.testing.assert_series_equal(
        fresh_sorted["total"].astype(float),
        committed_sorted["total"].astype(float),
        check_names=False,
    )
    pd.testing.assert_series_equal(
        fresh_sorted["bev"].astype(float),
        committed_sorted["bev"].astype(float),
        check_names=False,
    )


# --------------------------------------------------------------------------- #
# kba_kreis_holder.csv, kba_state_holder_fuel.csv, kba_state_fuel_euro.csv
# (FZ 27.17 / 27.16, FZ 27.5, FZ 27.4)
# --------------------------------------------------------------------------- #
def _read_with_codes(name: str) -> pd.DataFrame:
    path = DERIVED / name
    assert path.exists(), f"derived CSV missing (run scripts/extract_kba_fleet.py): {path}"
    return pd.read_csv(path, dtype={"kreis_ags5": str, "state_ags2": str})


def test_kreis_holder_table_totals_and_hidden_electric_counts():
    frame = _read_with_codes("kba_kreis_holder.csv")
    assert list(frame.columns) == [
        "kreis_ags5", "kreis_name", "stichtag", "private_total", "commercial_total",
        "private_bev", "private_bev_base", "private_phev", "private_phev_base",
        "electric_source",
    ]
    assert frame["kreis_ags5"].is_unique and len(frame) == 399
    # Hand totals of the workbook: the 399 districts hold 43,585,417.5 private cars, the half
    # car being Neuenkirchen (13075); the district cell of the last district (16077) must not
    # also take the trailing "Sonstige" and "Deutschland insgesamt" rows.
    assert frame["private_total"].sum() == pytest.approx(43585417.5)
    indexed = frame.set_index("kreis_ags5")
    assert indexed.loc["16077", "private_total"] == 47596
    # Wolfsburg hides its battery-electric count in FZ 27.17; the five postcodes of FZ 27.16
    # give it.
    wolfsburg = indexed.loc["03103"]
    assert (wolfsburg["private_total"], wolfsburg["private_bev"], wolfsburg["private_phev"]) == (
        57779, 1804, 528)
    assert wolfsburg["private_bev_base"] == wolfsburg["private_phev_base"] == 57779
    assert wolfsburg["electric_source"] == "postcode"
    assert (indexed.drop(index="03103")["electric_source"] == "municipality").all()
    # Three Helmstedt municipalities hide their plug-in count; Wolfenbuettel hides both counts.
    assert indexed.loc["03154", "private_phev_base"] < indexed.loc["03154", "private_total"]
    assert indexed.loc["03158", "private_bev_base"] < indexed.loc["03158", "private_total"]
    assert indexed.loc["03158", "private_phev_base"] < indexed.loc["03158", "private_total"]
    # A base never exceeds the private cars of its district.
    assert (frame["private_bev_base"] <= frame["private_total"]).all()
    assert (frame["private_phev_base"] <= frame["private_total"]).all()


def test_kreis_holder_private_total_agrees_with_the_municipality_table_of_the_zgb_districts():
    kreis = _read_with_codes("kba_kreis_holder.csv").set_index("kreis_ags5")
    municipalities = _read_with_codes("kba_gemeinde_private_bev.csv")
    by_district = municipalities.groupby("kreis_ags5")["private_total"].sum()
    assert set(by_district.index) == set(ekf.ZGB_KREISE)
    for ags5, total in by_district.items():
        assert kreis.loc[ags5, "private_total"] == total, ags5


def _fz27_17_row(district, municipality, commercial, private, state=None):
    """One FZ 27.17 data row: cells 4-6 commercial, 7-9 private (total, BEV, PHEV)."""
    return [None, state, district, municipality, *commercial, *private]


def _kreis_holder_sheets(wolfsburg_private_total=60):
    """Small FZ 27.17 and FZ 27.16 sheets with every trap the extractor handles."""
    fz27_17 = [
        [None, "Land", "Zulassungsbezirk", "Gemeinde", "gewerblich", None, None, "privat", None, None],
        # Text numbers ("1.000", "-"), a hidden count, a half car and a hidden commercial row.
        _fz27_17_row("01001 ALPHA", "M1", (100, 10, 5), ("1.000", "-", 20), state="Land A"),
        _fz27_17_row(None, "M2", (".", ".", "."), (500, ".", 7)),
        _fz27_17_row(None, "M3", (50, 1, 1), (250.5, 4, ".")),
        _fz27_17_row("03103 WOLFSBURG,STADT", "WOLFSBURG", (900, ".", 30), (300, ".", 20)),
        # Rows after the last municipality: the district cell is empty, not missing.
        [None, "Sonstige", "", "", 218, 11, 5, 41854, 1685, 902],
        [None, "Deutschland insgesamt", None, "", 5711111, 665184, 484482, 43628055, 986459, 482941],
        [None, None, None, None, None, None, None, None, None, None],
        [None, "Hinweis:", None, None, None, None, None, None, None, None],
    ]
    postcodes = ("38440", "38442", "38444", "38446", "38448")
    fz27_16 = [[None, "Postleitzahl", "gewerblich", None, None, "privat", None, None]]
    fz27_16.append([None, "01067", 3017, 285, 270, 3944, 89, 51])
    totals = [wolfsburg_private_total, 60, 60, 60, 60]
    for postcode, total in zip(postcodes, totals):
        fz27_16.append([None, postcode, ".", ".", ".", total, 10, 4])
    return {"FZ 27.17": fz27_17, "FZ 27.16": fz27_16}


def test_kreis_holder_extraction_handles_hidden_cells_text_numbers_and_trailing_rows(monkeypatch):
    sheets = _kreis_holder_sheets()
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: sheets[sheet_name])

    frame = ekf.extract_kreis_holder().set_index("kreis_ags5")

    assert list(frame.index) == ["01001", "03103"]
    alpha = frame.loc["01001"]
    assert alpha["private_total"] == 1750.5
    assert alpha["commercial_total"] == 150          # only the published commercial totals
    assert alpha["private_bev"] == 4                  # "-" is 0, "." is skipped
    assert alpha["private_bev_base"] == 1250.5        # private cars of M1 and M3 only
    assert alpha["private_phev"] == 27
    assert alpha["private_phev_base"] == 1500         # M3 hides its plug-in count
    assert alpha["electric_source"] == "municipality"
    wolfsburg = frame.loc["03103"]
    assert wolfsburg["private_total"] == 300          # "Sonstige" did not join the last district
    assert (wolfsburg["private_bev"], wolfsburg["private_bev_base"]) == (50, 300)
    assert (wolfsburg["private_phev"], wolfsburg["private_phev_base"]) == (20, 300)
    assert wolfsburg["electric_source"] == "postcode"


def test_kreis_holder_extraction_refuses_postcodes_that_do_not_add_up_to_wolfsburg(monkeypatch):
    sheets = _kreis_holder_sheets(wolfsburg_private_total=61)
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: sheets[sheet_name])

    with pytest.raises(ValueError, match="Wolfsburg"):
        ekf.extract_kreis_holder()


def test_state_holder_fuel_table_covers_16_states_and_agrees_with_the_euro_table():
    holder = _read_with_codes("kba_state_holder_fuel.csv")
    euro = _read_with_codes("kba_state_fuel_euro.csv")
    assert list(holder.columns) == [
        "state_ags2", "state_name", "stichtag", "holder", "petrol", "diesel", "gas", "bev",
        "phev", "hybrid", "other", "total",
    ]
    assert len(holder) == 32 and set(holder["holder"]) == {"private", "commercial"}
    assert holder.groupby("state_ags2").size().eq(2).all()
    lower_saxony = holder[(holder["state_ags2"] == "03") & (holder["holder"] == "private")]
    assert lower_saxony["total"].item() == 4475896
    # Both holder groups together cover the state fleet up to the cars without a holder group.
    state_total = euro[euro["fuel"] != "phev"].groupby("state_ags2")["total"].sum()
    holder_total = holder.groupby("state_ags2")["total"].sum()
    assert ((state_total - holder_total).abs() / state_total).max() < 0.001
    assert (holder_total <= state_total).all()


def test_state_fuel_euro_table_euro_6e_of_lower_saxony():
    frame = _read_with_codes("kba_state_fuel_euro.csv")
    assert list(frame.columns) == [
        "state_ags2", "state_name", "stichtag", "fuel", "euro1", "euro2", "euro3", "euro4",
        "euro5", "euro6", "euro6dtemp", "euro6d", "euro6e", "other", "total",
    ]
    assert len(frame) == 112
    assert set(frame["fuel"]) == {
        "petrol", "diesel", "gas", "bev", "hybrid_total", "phev", "other"}
    lower_saxony = frame[(frame["state_ags2"] == "03")
                         & frame["fuel"].isin(["petrol", "diesel", "gas", "hybrid_total", "other"])]
    assert lower_saxony["euro6e"].sum() == 130957


def _state_sheet(header, blocks):
    return [[None] * len(header), header, *blocks, [None] * len(header),
            ["Hinweise:"] + [None] * (len(header) - 1)]


def test_state_holder_fuel_extraction_skips_non_state_groups_and_splits_the_plug_in_hybrids(
        monkeypatch):
    header = [None, "Land", "Haltergruppe", "Benzin", "Diesel", "Gas", "BEV", "Hybrid", "PHEV",
              "Sonstige", "Insgesamt"]
    rows = _state_sheet(header, [
        [None, "Niedersachsen", "Gewerbliche Halterinnen und Halter", 10, 20, 1, 2, 9, 4, "-", 42],
        [None, None, "Private Halterinnen und Halter", "1.000", 500, "-", 30, 100, 40, ".", 1630],
        [None, "Niedersachsen zusammen", None, 1010, 520, 1, 32, 109, 44, 0, 1672],
        [None, "Sonstige", "Gewerbliche Halterinnen und Halter", 1, 1, 1, 1, 1, 1, 1, 6],
        [None, "Deutschland", "Private Halterinnen und Halter", 9, 9, 9, 9, 9, 9, 9, 54],
        [None, "Deutschland insgesamt", None, 9, 9, 9, 9, 9, 9, 9, 54],
    ])
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: rows)

    frame = ekf.extract_state_holder_fuel().set_index("holder")

    assert list(frame.index) == ["commercial", "private"]
    assert set(frame["state_ags2"]) == {"03"}
    commercial, private = frame.loc["commercial"], frame.loc["private"]
    assert commercial["hybrid"] == 5 and commercial["phev"] == 4    # 9 hybrids, 4 of them plug-in
    assert commercial["other"] == 0                                   # "-" is none
    assert private["petrol"] == 1000 and private["hybrid"] == 60
    assert np.isnan(private["other"])                                 # "." stays hidden


def test_state_fuel_euro_extraction_skips_non_state_groups_and_checks_the_state_sum(monkeypatch):
    header = [None, "Land", "Kraftstoffart"] + [None] * 11
    fuels = ("Benzin", "Diesel", "Gas insgesamt", "Elektro (BEV)", "Hybrid insgesamt",
             "  darunter Plug-in", "Sonstige")

    def block(state, scale):
        rows = []
        for number, fuel in enumerate(fuels):
            # Euro 1 to 5, Euro 6 total, of which 6d-temp, 6d, 6e, other, total.
            cells = [scale * (number + 1), "-", "-", "-", "-", 7, 7, "-", 7, "-",
                     scale * (number + 1) + 7]
            rows.append([None, state if number == 0 else None, fuel, *cells])
        return rows

    def build(published_state_total):
        zusammen = [None, "Niedersachsen zusammen", None] + [None] * 10 + [published_state_total]
        return _state_sheet(header, [
            *block("Niedersachsen", 1), zusammen,
            *block("Sonstige", 5), [None, "Sonstige zusammen", None] + [None] * 11,
            *block("Deutschland", 9), [None, "Deutschland insgesamt", None] + [None] * 11,
        ])

    # The six fuels without the plug-in line (a part of the hybrids) add up to 64.
    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: build(64))
    frame = ekf.extract_state_fuel_euro().set_index("fuel")

    assert len(frame) == 7 and set(frame["state_ags2"]) == {"03"}
    assert frame.loc["diesel", "euro1"] == 2 and frame.loc["diesel", "euro4"] == 0
    assert frame.loc["phev", "euro6e"] == 7 and frame.loc["hybrid_total", "total"] == 12
    assert frame.loc["gas", "other"] == 0 and frame.loc["gas", "euro6dtemp"] == 7

    monkeypatch.setattr(ekf, "_read_sheet", lambda path, sheet_name: build(65))
    with pytest.raises(ValueError, match="Niedersachsen"):
        ekf.extract_state_fuel_euro()
