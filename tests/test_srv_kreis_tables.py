"""Unit tests for the pure ``build_*_table`` functions in
``scripts/extract_srv_kreis_tables.py`` that are not otherwise covered by the
committed-CSV structural tests in ``test_srv_reference_tables.py``.

Covers the four-group PT-ticket table (issue #329): ``build_ticket_groups4_table``
splits the three-group ``not_flatrate`` collapse into ``never_pt`` (E_OEV_FK code
-8 only) and ``occasional_ticket`` (codes 1, 2, 70, 60). Also covers the VRB ticket
types (issue #308): ``build_vrb_ticket_types_table`` and the committed table it writes.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from scripts.extract_srv_kreis_tables import build_ticket_groups4_table, build_vrb_ticket_types_table

SRV = Path(__file__).resolve().parents[1] / "eqasim-data" / "data" / "braunschweig" / "srv"

# _iter_levels (scripts/extract_srv_kreis_tables.py) enumerates ALL 7 ZGB Kreise
# (EXPECTED_KREIS_CODES) and every ST_CODE/ST_CODE_NAME stratum present in the
# universe, regardless of whether the fixture actually has data for them; a
# Kreis with zero rows would give build_ticket_groups4_table a zero-weight
# group and a division by zero. The filler rows below give every OTHER Kreis
# exactly one valid, in-universe, known-code (E_OEV_FK == 1) respondent so the
# function can iterate all levels without crashing, while all of the actual
# test data lives in Braunschweig (03101), the one Kreis the assertions read.
_OTHER_KREIS_CODES = ["03102", "03151", "03153", "03154", "03157", "03158"]


def _filler_rows_for_kreise(codes: list[str]) -> pd.DataFrame:
    n = len(codes)
    return pd.DataFrame({
        "E_OEV_FK": [1] * n,
        "V_ALTER": [30] * n,
        "GEWICHT_P_ZENSUS": [1.0] * n,
        "ST_CODE": [173] * n,
        "ST_CODE_NAME": ["staedtisch"] * n,
        "kreis": codes,
    })


def _filler_rows_for_other_kreise() -> pd.DataFrame:
    return _filler_rows_for_kreise(_OTHER_KREIS_CODES)


def test_build_ticket_groups4_table_splits_never_pt():
    # 6 persons aged >= 14 in Braunschweig (03101): codes 50 (D-Ticket), 3
    # (other flatrate), -8 (no PT use in 12 months -> never_pt), 1, 60, 70
    # (-> occasional_ticket); plus one under-14 respondent that must be
    # excluded from the universe entirely.
    braunschweig = pd.DataFrame({
        "E_OEV_FK": [50, 3, -8, 1, 60, 70, 1],
        "V_ALTER": [30, 30, 30, 30, 30, 30, 10],
        "GEWICHT_P_ZENSUS": [1.0] * 7,
        "ST_CODE": [173] * 7,
        "ST_CODE_NAME": ["staedtisch"] * 7,
        "kreis": ["03101"] * 7,
    })
    persons = pd.concat(
        [braunschweig, _filler_rows_for_other_kreise()], ignore_index=True)

    out = build_ticket_groups4_table(persons)
    kreis_row = out[(out["level"] == "kreis") & (out["code"] == "03101")].iloc[0]

    # The under-14 respondent is excluded: only 6 of the 7 Braunschweig rows count.
    # Shares are rounded to 4 decimals by build_ticket_groups4_table, so the
    # tolerance must exceed the rounding step, not just floating-point noise.
    assert int(kreis_row["n_unweighted"]) == 6
    assert abs(kreis_row["deutschlandticket"] - 1 / 6) < 1e-4
    assert abs(kreis_row["other_flatrate"] - 1 / 6) < 1e-4
    assert abs(kreis_row["never_pt"] - 1 / 6) < 1e-4
    assert abs(kreis_row["occasional_ticket"] - 3 / 6) < 1e-4


def test_build_ticket_groups4_table_raises_on_unmapped_code():
    persons = pd.DataFrame({
        "E_OEV_FK": [99], "V_ALTER": [30], "GEWICHT_P_ZENSUS": [1.0],
        "ST_CODE": [173], "ST_CODE_NAME": ["staedtisch"], "kreis": ["03101"],
    })
    with pytest.raises(RuntimeError):
        build_ticket_groups4_table(persons)


def test_build_ticket_groups4_table_raises_on_zero_total_weight_group():
    """A Kreis whose only respondents are under 14 has zero total weight in the
    universe (the age filter removes them before ``_iter_levels`` groups by
    Kreis); this must raise RuntimeError naming the level and code, not divide
    by zero (mirrors the guard in build_ticket_groups_table)."""
    braunschweig = pd.DataFrame({
        "E_OEV_FK": [50, 3, -8, 1, 60, 70],
        "V_ALTER": [30] * 6,
        "GEWICHT_P_ZENSUS": [1.0] * 6,
        "ST_CODE": [173] * 6,
        "ST_CODE_NAME": ["staedtisch"] * 6,
        "kreis": ["03101"] * 6,
    })
    # Salzgitter (03102) has respondents, but all under 14 -> excluded from the
    # universe entirely -> zero total weight for that Kreis's group.
    salzgitter_under_14 = pd.DataFrame({
        "E_OEV_FK": [1, 1],
        "V_ALTER": [10, 12],
        "GEWICHT_P_ZENSUS": [1.0, 1.0],
        "ST_CODE": [100, 100],
        "ST_CODE_NAME": ["regiopole"] * 2,
        "kreis": ["03102", "03102"],
    })
    other_kreise = [c for c in _OTHER_KREIS_CODES if c != "03102"]
    persons = pd.concat(
        [braunschweig, salzgitter_under_14, _filler_rows_for_kreise(other_kreise)],
        ignore_index=True)

    with pytest.raises(RuntimeError, match=r"\[ticket_groups4\] kreis 03102: zero total weight"):
        build_ticket_groups4_table(persons)


# ---------------------------------------------------------------------------
# VRB ticket types (issue #308): build_vrb_ticket_types_table
# ---------------------------------------------------------------------------

def _persons(rows: list[tuple[str, int, int, int, float]]) -> pd.DataFrame:
    """Persons from ``(kreis, E_OEV_FK, V_OEV_FK_VRB, age, weight)`` tuples."""
    frame = pd.DataFrame(
        rows, columns=["kreis", "E_OEV_FK", "V_OEV_FK_VRB", "V_ALTER", "GEWICHT_P_ZENSUS"])
    return frame.assign(ST_CODE=173, ST_CODE_NAME="staedtisch")


# One single-ticket holder in every Kreis but Braunschweig, so that every level has a universe.
_VRB_FILLER = [(code, 1, 2, 30, 1.0) for code in _OTHER_KREIS_CODES]


def test_vrb_ticket_types_separate_job_and_semester_tickets_from_vrb_passes():
    out = build_vrb_ticket_types_table(_persons([
        ("03101", 50, 50, 30, 2.0),   # Deutschlandticket
        ("03101", 3, 12, 30, 1.0),    # Job-Abo
        ("03101", 3, 13, 22, 1.0),    # Semesterkarte
        ("03101", 3, 9, 70, 1.0),     # adult VRB subscription
        ("03101", 3, 11, 15, 1.0),    # pupil pass
        ("03101", 2, 4, 30, 1.0),     # day ticket
        ("03101", 60, 60, 30, 1.0),   # free travel entitlement
        ("03101", -8, -8, 30, 2.0),   # no PT use in the past 12 months
        ("03101", 3, 11, 13, 50.0),   # under 14: outside the universe
        ("03101", -10, -10, 30, 50.0),  # implausible: outside the universe
    ] + [("03101", 1, 2, 30, 0.0)] * 30 + _VRB_FILLER))  # 30 respondents, no weight: large sample

    def shares(level, code, resolution):
        rows = out[(out["level"] == level) & (out["code"] == code) & (out["resolution"] == resolution)]
        assert rows["share"].sum() == pytest.approx(1.0, abs=1e-3)
        return rows[rows["share"] > 0].set_index("category")["share"].to_dict()

    assert shares("kreis", "03101", "tariff_group") == pytest.approx({
        "deutschlandticket": 0.2, "job_or_semester_ticket": 0.2, "vrb_pass": 0.2,
        "occasional_ticket": 0.2, "never_pt": 0.2})
    assert shares("kreis", "03101", "ticket_type") == pytest.approx({
        "deutschlandticket": 0.2, "job_ticket": 0.1, "semester_ticket": 0.1, "vrb_adult_pass": 0.1,
        "vrb_pupil_youth_pass": 0.1, "day_ticket": 0.1, "free_travel_entitlement": 0.1, "never_pt": 0.2})
    assert shares("area", "region_without_03101", "ticket_type") == pytest.approx({"single_ticket": 1.0})
    braunschweig = out[(out["level"] == "kreis") & (out["code"] == "03101")
                       & (out["resolution"] == "tariff_group")].set_index("category")
    assert braunschweig.loc["vrb_pass", ["n_category", "small_sample"]].tolist() == [2, True]
    assert braunschweig.loc["occasional_ticket", ["n_category", "small_sample"]].tolist() == [32, False]
    # The eleven types are published for Braunschweig and the rest of the region only.
    assert set(out.loc[out["resolution"] == "ticket_type", "code"]) == {
        "total", "03101", "region_without_03101"}


@pytest.mark.parametrize("e_code,vrb_code", [
    (3, 99),    # a VRB code without a mapping
    (3, 2),     # the general variable says season ticket, the VRB variable says single ticket
    (1, -10),   # implausible in the VRB variable only
])
def test_vrb_ticket_types_reject_codes_that_contradict_the_general_ticket_variable(e_code, vrb_code):
    with pytest.raises(RuntimeError, match="V_OEV_FK_VRB"):
        build_vrb_ticket_types_table(_persons([("03101", e_code, vrb_code, 30, 1.0)] + _VRB_FILLER))


def test_committed_vrb_ticket_types_refine_the_committed_four_groups():
    """The finer table must split ``other_flatrate`` and leave the three other groups unchanged."""
    fine = pd.read_csv(SRV / "srv2023_vrb_ticket_types_14plus.csv", comment="#")
    fine = fine[(fine["resolution"] == "tariff_group") & (fine["level"] != "area")]
    fine = fine.pivot(index=["level", "code"], columns="category", values="share")
    groups4 = pd.read_csv(
        SRV / "srv2023_ticket_groups4_14plus_by_kreis.csv", comment="#").set_index(["level", "code"])
    assert set(fine.index) == set(groups4.index)
    fine["other_flatrate"] = fine["job_or_semester_ticket"] + fine["vrb_pass"]
    for group in ("deutschlandticket", "other_flatrate", "never_pt", "occasional_ticket"):
        assert (fine[group] - groups4[group].reindex(fine.index)).abs().max() < 2e-4, group
