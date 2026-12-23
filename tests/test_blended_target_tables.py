"""Pin tests for the committed blended per-Kreis target tables. The expected
`source` values below are the worked-through outcome of the 2026-07-08
decision rules on the committed inputs — if a pin fails after an input table
changed, re-derive the expectation, do not blindly update it."""
import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from scripts.build_blended_kreis_targets import (  # noqa: E402
    REGISTER_DISTRICTS, BlendConfig, build_has_ebike, build_number_of_bicycles,
    build_number_of_cars, build_pt_ticket_group, build_pt_ticket_group4, main,
    number_of_cars_mix)

TARGETS = (Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
           / "braunschweig" / "targets")
DATA = TARGETS.parent
ALL_KREISE = {"03101", "03102", "03103", "03151", "03153", "03154",
              "03157", "03158"}
CAR_CATS = ["cars_0", "cars_1", "cars_2", "cars_3plus"]
BIKE_CATS = ["bikes_0", "bikes_1", "bikes_2", "bikes_3", "bikes_4plus"]


def load(name: str) -> pd.DataFrame:
    return pd.read_csv(TARGETS / name, comment="#", dtype={"ars5": str})


@pytest.mark.parametrize("name,cats", [
    ("target2026_economic_status_by_kreis.csv",
     ["very_low", "low", "medium", "high", "very_high"]),
    ("target2026_number_of_cars_by_kreis.csv",
     ["cars_0", "cars_1", "cars_2", "cars_3plus"]),
    ("target2026_has_ebike_by_kreis.csv", ["ebike_yes", "ebike_no"]),
    ("target2026_number_of_bicycles_by_kreis.csv",
     ["bikes_0", "bikes_1", "bikes_2", "bikes_3", "bikes_4plus"]),
    ("target2026_pt_ticket_group_by_kreis.csv",
     ["deutschlandticket", "other_flatrate", "not_flatrate"]),
    ("target2026_pt_ticket_group4_by_kreis.csv",
     ["deutschlandticket", "other_flatrate", "never_pt", "occasional_ticket"]),
])
def test_structure(name, cats):
    t = load(name)
    assert set(t["ars5"]) == ALL_KREISE | {"Gesamt"}
    # Shares are stored rounded to 4 decimals, so a row summing to 1.0 in float
    # can land at 0.9999/1.0001; tolerate the rounding, still catch real errors.
    assert ((t[cats].sum(axis=1) - 1.0).abs() < 1e-3).all()
    # Wolfsburg has no SrV coverage -> its row is MiD, except has_ebike: the SrV region
    # total moved by the MiD H12.1 odds ratio (ADR-0205; the plain region total before).
    expected_wob = "srv_region_total_mid_h12_1_odds" if "ebike" in name else "mid"
    assert t.set_index("ars5").loc["03103", "source"] == expected_wob


def test_status_salzgitter_is_srv_arbitrated():
    t = load("target2026_economic_status_by_kreis.csv").set_index("ars5")
    # LSN register: SZ poorest Kreis -> SrV ranking wins over the thin MiD cell.
    assert t.loc["03102", "source"] == "srv_arbitrated"
    assert t.loc["03102", "high"] == pytest.approx(0.243, abs=0.01)
    # Braunschweig: under ZENSUS weights, the SrV rebuild agrees with MiD H4
    # within the precision-blend tolerance -> blend (was mid_arbitrated under
    # the stratum-internal standard weights, fixed 2026-07-08).
    assert t.loc["03101", "source"] == "blend"


# Hand-checked 2026-12-23 (ADR-0286): MiD H7 / SrV cars mixed by sample size, e.g. 03101 cars_0
# = (1105 x 0.25 + 2079 x 0.215) / 3184 = 0.2272; in the register districts the mean number of
# cars (3+ counted as 3) is then moved half way to the KBA registrations per household.
CARS_PINNED = {
    "03101": ("blend", 3184, (.2272, .5651, .1826, .0252)),
    "03102": ("blend", 1583, (.1215, .5653, .2482, .0650)),
    "03153": ("blend_register", 2064, (.1821, .5304, .2394, .0481)),
    "03154": ("blend_register", 1444, (.1079, .5394, .2849, .0678)),
    "03158": ("blend_register", 1349, (.1046, .5567, .2730, .0657)),
}
BIKES_PINNED = {
    "03101": (3176, (.1533, .2765, .2532, .1263, .1908)),
    "03102": (1581, (.2565, .2292, .2504, .1065, .1574)),
    "03153": (2061, (.3216, .2312, .1972, .0889, .1612)),
    "03154": (1444, (.2387, .1896, .2789, .1341, .1587)),
    "03157": (1670, (.1329, .2034, .2792, .1657, .2188)),
    "03158": (1349, (.1886, .2586, .2315, .1220, .1993)),
}


def test_cars_table_mixes_both_surveys_and_moves_three_districts_to_the_register():
    t = load("target2026_number_of_cars_by_kreis.csv").set_index("ars5")
    for ars5, (source, n, shares) in CARS_PINNED.items():
        assert t.loc[ars5, "source"] == source, ars5
        assert t.loc[ars5, "n_effective"] == n, ars5
        assert t.loc[ars5, CAR_CATS].to_numpy(dtype=float) == pytest.approx(shares, abs=1e-4), ars5
    # unchanged rows: Wolfsburg and Gesamt are MiD, Gifhorn and Peine agreed within 5 pp before
    assert t.loc["03103", "source"] == "mid"
    assert t.loc["Gesamt", "source"] == "mid"
    assert (t.loc["03151", "source"], t.loc["03151", "n_effective"]) == ("blend", 2227)
    assert (t.loc["03157", "source"], t.loc["03157", "n_effective"]) == ("blend", 1671)
    assert t.loc["03151", CAR_CATS].to_numpy(dtype=float) == pytest.approx(
        (.0431, .5296, .3427, .0846), abs=1e-4)
    assert t.loc["03157", CAR_CATS].to_numpy(dtype=float) == pytest.approx(
        (.0709, .4517, .3889, .0886), abs=1e-4)
    assert set(t.index[t["source"] == "blend_register"]) == set(REGISTER_DISTRICTS)


def test_bicycles_table_mixes_both_surveys_in_every_covered_district():
    t = load("target2026_number_of_bicycles_by_kreis.csv").set_index("ars5")
    for ars5, (n, shares) in BIKES_PINNED.items():
        assert t.loc[ars5, "source"] == "blend", ars5
        assert t.loc[ars5, "n_effective"] == n, ars5
        assert t.loc[ars5, BIKE_CATS].to_numpy(dtype=float) == pytest.approx(shares, abs=1e-4), ars5
    assert (t.loc["03151", "source"], t.loc["03151", "n_effective"]) == ("blend", 2227)
    assert t.loc["03103", "source"] == "mid"
    assert t.loc["Gesamt", "source"] == "mid"


def _normalised_survey_tables(mid_name, srv_name, mid_cols, srv_cols):
    mid = pd.read_csv(DATA / "mid" / mid_name, comment="#", dtype={"ars5": str}).set_index("ars5")
    mid = mid[mid_cols]
    srv = pd.read_csv(DATA / "srv" / srv_name, comment="#", dtype={"code": str})
    srv = srv[srv["level"] == "kreis"].set_index("code")[srv_cols]
    mid.columns = srv.columns = range(len(mid_cols))
    mid = mid.loc[srv.index]
    return mid.div(mid.sum(axis=1), axis=0), srv.div(srv.sum(axis=1), axis=0)


@pytest.mark.parametrize("which", ["cars", "bicycles"])
def test_mix_lies_between_the_two_surveys_in_every_category(which):
    if which == "cars":
        mid, srv = _normalised_survey_tables(
            "mid2023_H7_cars_by_kreis.csv", "srv2023_cars_by_kreis.csv",
            ["0", "1", "2", "3"], CAR_CATS)
        mix = number_of_cars_mix(DATA, BlendConfig())
        cats = CAR_CATS
    else:
        mid, srv = _normalised_survey_tables(
            "mid2023_H12_3_bikes_by_kreis.csv", "srv2023_bikes_incl_ebikes_by_kreis.csv",
            ["0", "1", "2", "3", "4"], BIKE_CATS)
        mix = build_number_of_bicycles(DATA, BlendConfig())
        cats = BIKE_CATS
    mix = mix.set_index("ars5").loc[srv.index, cats]
    mix.columns = range(len(cats))
    assert len(mix) == 7
    # 1e-4: the committed survey shares are rounded
    assert ((mix >= pd.concat([mid, srv]).groupby(level=0).min() - 1e-4).all().all())
    assert ((mix <= pd.concat([mid, srv]).groupby(level=0).max() + 1e-4).all().all())


def test_car_shares_outside_both_surveys_are_exactly_those_named_in_adr_0286():
    # Only the register step can leave the range of the surveys. The ADR lists where it does, so a
    # new entry here has to be added there.
    mid, srv = _normalised_survey_tables(
        "mid2023_H7_cars_by_kreis.csv", "srv2023_cars_by_kreis.csv", ["0", "1", "2", "3"], CAR_CATS)
    target = load("target2026_number_of_cars_by_kreis.csv").set_index("ars5").loc[srv.index, CAR_CATS]
    target.columns = range(len(CAR_CATS))
    surveys = pd.concat([mid, srv]).groupby(level=0)
    # 1e-4: the committed shares are rounded
    outside = (target < surveys.min() - 1e-4) | (target > surveys.max() + 1e-4)
    assert {(ars5, CAR_CATS[i]) for ars5 in outside.index for i in outside.columns
            if outside.loc[ars5, i]} == {
        ("03153", "cars_1"), ("03154", "cars_1"), ("03154", "cars_3plus"), ("03158", "cars_1")}


def test_register_districts_are_the_rural_districts_where_the_surveys_differ_by_over_5_pp():
    mid, srv = _normalised_survey_tables(
        "mid2023_H7_cars_by_kreis.csv", "srv2023_cars_by_kreis.csv", ["0", "1", "2", "3"], CAR_CATS)
    gap_pp = (mid - srv).abs().max(axis=1) * 100.0
    rural = [k for k in gap_pp.index if k >= "03151"]
    assert tuple(sorted(k for k in rural if gap_pp[k] > 5.0)) == tuple(REGISTER_DISTRICTS)


def _replace_row(text: str, prefix: str, new_row: str | None) -> str:
    lines = text.splitlines()
    kept = [new_row if line.startswith(prefix) and new_row is not None else line
            for line in lines if not (line.startswith(prefix) and new_row is None)]
    assert kept != lines, prefix
    return "\n".join(kept) + "\n"


@pytest.mark.parametrize("table,prefix,new_row,district", [
    # a register district without its row in the register table
    ("register", "03154,", None, "03154"),
    # a register value that cannot be a mean number of cars
    ("register", "03153,", "03153,74780,67942,1.100645,0.979365,0.000000", "03153"),
    ("register", "03153,", "03153,74780,67942,1.100645,0.979365,nan", "03153"),
    # a register district without an SrV row would be tilted from MiD alone
    ("srv", "kreis,03158,", None, "03158"),
])
def test_register_step_raises_instead_of_falling_back(tmp_path, table, prefix, new_row, district):
    # Single files, never the folders: srv/ also holds the restricted SrV records in a checkout
    # with raw data, and they must not end up in a temporary folder.
    for name in ("mid/mid2023_H7_cars_by_kreis.csv", "mid/mid2023_H4_status_by_kreis.csv",
                 "srv/srv2023_cars_by_kreis.csv", "kba/derived/kba_private_cars_per_household.csv"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DATA / name, tmp_path / name)
    name = ("kba/derived/kba_private_cars_per_household.csv" if table == "register"
            else "srv/srv2023_cars_by_kreis.csv")
    (tmp_path / name).write_text(
        _replace_row((DATA / name).read_text(encoding="utf-8"), prefix, new_row), encoding="utf-8")
    with pytest.raises(ValueError, match=district):
        build_number_of_cars(tmp_path, BlendConfig())


def test_main_reproduces_all_seven_committed_tables(tmp_path):
    # Runs the whole builder on the committed inputs (a few seconds: seven tables, no cheaper
    # way to prove that the committed files are exactly what the code writes).
    assert main(["--out-dir", str(tmp_path)]) == 0
    committed = [f"target2026_{t}_by_kreis.csv" for t in (
        "economic_status", "number_of_cars", "has_ebike", "number_of_bicycles",
        "pt_ticket_group", "employment_status", "pt_ticket_group4")]
    for name in committed:
        # text mode: a Windows checkout may hold CRLF, the builder writes LF
        assert (tmp_path / name).read_text(encoding="utf-8") == \
            (TARGETS / name).read_text(encoding="utf-8"), name


def test_pt_ticket_group_blends_mid_and_srv_on_a_matched_universe():
    """MiD P24.1 x SrV E_OEV_FK, both on the 14+ base (issue #321).

    The blend rules must be VISIBLE in the source column, because which rule fired is the
    scientific content of this table: the two surveys agree within the tolerance for
    Braunschweig / Peine / Wolfenbuettel (-> blend), disagree by up to 8pp for Salzgitter /
    Gifhorn / Helmstedt / Goslar (-> MiD shrunk toward Gesamt, no arbiter exists), and
    Wolfsburg has no SrV coverage at all (-> MiD).
    """
    t = load("target2026_pt_ticket_group_by_kreis.csv").set_index("ars5")
    assert t.loc["03101", "source"] == "blend"
    assert t.loc["03157", "source"] == "blend"
    assert t.loc["03158", "source"] == "blend"
    for ars5 in ("03102", "03151", "03153", "03154"):
        assert t.loc[ars5, "source"] == "mid_shrunk", ars5
    # Wolfsburg is documented as outside the SrV survey area, and the region row is the
    # shrinkage prior, so both stay pure MiD.
    assert t.loc["03103", "source"] == "mid"
    assert t.loc["Gesamt", "source"] == "mid"


def test_pt_ticket_group4_sources_differ_from_the_three_group_table():
    """The four-group split moves TWO rows off the precision blend (issue #329).

    Mirrors the three-group pin above, and pins the DIFFERENCE, which is the scientific
    content: splitting not_flatrate into never_pt / occasional_ticket exposes a per-Kreis
    MiD-vs-SrV disagreement above the 5pp tolerance that the collapse averaged away, so
    Peine (03157) and Wolfenbuettel (03158) fall from `blend` to `mid_shrunk` -- SIX
    mid_shrunk rows here against FOUR in the three-group table. Because that flip also
    changes the flatrate level those rows carry (ADR-0099, Consequences), a silent
    regeneration that moved rows between rules must fail here rather than pass unnoticed.
    """
    t = load("target2026_pt_ticket_group4_by_kreis.csv").set_index("ars5")
    assert t.loc["03101", "source"] == "blend"
    shrunk = {"03102", "03151", "03153", "03154", "03157", "03158"}
    for ars5 in sorted(shrunk):
        assert t.loc[ars5, "source"] == "mid_shrunk", ars5
    # Wolfsburg has no SrV coverage and Gesamt is the shrinkage prior -> pure MiD.
    assert t.loc["03103", "source"] == "mid"
    assert t.loc["Gesamt", "source"] == "mid"
    # Exactly six, so a NEW mid_shrunk row cannot slip in unnoticed either.
    assert set(t.index[t["source"] == "mid_shrunk"]) == shrunk
    # The two rows that FLIPPED must still be blend in the three-group table, or the
    # documented difference between the two tables has silently disappeared.
    three = load("target2026_pt_ticket_group_by_kreis.csv").set_index("ars5")
    assert three.loc["03157", "source"] == "blend"
    assert three.loc["03158", "source"] == "blend"


def test_pt_ticket_group_flatrate_level_stays_between_the_two_surveys():
    """The blended flatrate share must lie between the two measured levels, not outside.

    Measured on the matched 14+ universe (2026-08-18): Braunschweig SrV 25.65% vs MiD
    26.00%; region SrV 17.38% vs MiD 19.00%. The blend is a precision-weighted mean, so a
    value outside that interval would mean the collapse or the weighting broke. The
    Gesamt row is pure MiD by construction and therefore pinned to the MiD level.
    """
    t = load("target2026_pt_ticket_group_by_kreis.csv").set_index("ars5")
    flatrate = t["deutschlandticket"] + t["other_flatrate"]
    assert 0.2565 - 1e-3 <= flatrate.loc["03101"] <= 0.26 + 1e-3
    assert abs(flatrate.loc["Gesamt"] - 0.19) < 1e-3
    # The Deutschlandticket disagreement must survive in the record: MiD reads 10.0% for the
    # region against SrV's 6.93% on the same 14+ base. The region row keeps the MiD level,
    # so a later "harmonisation" toward SrV cannot pass unnoticed.
    assert abs(t.loc["Gesamt", "deutschlandticket"] - 0.10) < 1e-3


def test_build_pt_ticket_group_reads_the_raw_german_p24_1_headers(tmp_path):
    # PT_RAW_FIXTURE_OK: mid2023_P24_1.csv is the committed raw-CSV boundary
    # (codebook-German column headers, see
    # braunschweig.data.mid.reference_tables.P24_RAW_COLUMN_BY_CATEGORY); this
    # fixture reproduces that EXACT header row (hardcoded, not derived from the
    # boundary dict, so the test would also catch a bug in the dict itself) to
    # prove build_pt_ticket_group reads the real committed layout without
    # raising KeyError (issue #329 -- this exact bug class was found twice
    # elsewhere: scripts/extract_mid_p24_by_car_availability.py and
    # tests/test_key_matching_leading_zeros.py).
    mid_dir = tmp_path / "mid"
    srv_dir = tmp_path / "srv"
    mid_dir.mkdir()
    srv_dir.mkdir()
    (mid_dir / "mid2023_P24_1.csv").write_text(
        "kreis,ars5,n_weighted,n_unweighted,einzelfahrschein,mehrfachkarte,"
        "deutschlandticket,wochen_monat_ohne_abo,monat_abo_jahreskarte,"
        "jobticket_semesterticket,anderes,fahre_nie,keine_angabe\n"
        "Gesamt,03ZGB,4719.0,9642.0,37.0,5.0,10.0,3.0,2.0,4.0,3.0,36.0,0.0\n"
        "Braunschweig,03101,949.0,1774.0,42.0,15.0,13.0,4.0,3.0,6.0,3.0,14.0,0.0\n",
        encoding="utf-8",
    )
    (srv_dir / "srv2023_ticket_groups_14plus_by_kreis.csv").write_text(
        "level,code,name,n_unweighted,n_weighted,deutschlandticket,"
        "other_flatrate,not_flatrate\n"
        "kreis,03101,Braunschweig,3844,223111.43,0.099,0.1575,0.7435\n",
        encoding="utf-8",
    )
    out = build_pt_ticket_group(tmp_path, BlendConfig()).set_index("ars5")
    assert set(out.index) == {"Gesamt", "03101"}
    cats = ["deutschlandticket", "other_flatrate", "not_flatrate"]
    assert ((out[cats].sum(axis=1) - 1.0).abs() < 1e-6).all()


def test_build_pt_ticket_group4_renormalizes_no_answer_and_splits(tmp_path):
    # PT_RAW_FIXTURE_OK: same reason as
    # test_build_pt_ticket_group_reads_the_raw_german_p24_1_headers above --
    # this fixture reproduces the committed raw-CSV boundary (codebook-German
    # column headers) hardcoded (not derived from P24_RAW_COLUMN_BY_CATEGORY)
    # so a bug in that dict itself would also be caught (issue #329).
    #
    # MiD P24.1 fixture (raw German columns), Gesamt + one Kreis (Braunschweig)
    # + Wolfsburg: integer percents 10 DT / 10 other-flatrate-total / 20 never /
    # 50 occasional-total / 10 no-answer for Gesamt and Braunschweig (identical,
    # so the SrV side can be built to agree exactly with Braunschweig). Expected
    # after renormalization over the 8 producible categories (total 90): dt
    # 10/90, other_flatrate 10/90, never_pt 20/90, occasional_ticket 50/90.
    root = tmp_path / "braunschweig"
    mid_dir = root / "mid"
    srv_dir = root / "srv"
    mid_dir.mkdir(parents=True)
    srv_dir.mkdir(parents=True)
    (mid_dir / "mid2023_P24_1.csv").write_text(
        "kreis,ars5,n_weighted,n_unweighted,einzelfahrschein,mehrfachkarte,"
        "deutschlandticket,wochen_monat_ohne_abo,monat_abo_jahreskarte,"
        "jobticket_semesterticket,anderes,fahre_nie,keine_angabe\n"
        "Gesamt,03ZGB,4719.0,9642.0,30.0,10.0,10.0,10.0,0.0,0.0,10.0,20.0,10.0\n"
        "Braunschweig,03101,949.0,1774.0,30.0,10.0,10.0,10.0,0.0,0.0,10.0,20.0,10.0\n"
        "Wolfsburg,03103,512.0,988.0,25.0,15.0,5.0,5.0,0.0,0.0,10.0,30.0,10.0\n",
        encoding="utf-8",
    )
    (srv_dir / "srv2023_ticket_groups4_14plus_by_kreis.csv").write_text(
        "level,code,name,n_unweighted,n_weighted,deutschlandticket,"
        "other_flatrate,never_pt,occasional_ticket\n"
        "kreis,03101,Braunschweig,1000,100000.0,0.1111,0.1111,0.2222,0.5556\n",
        encoding="utf-8",
    )
    out = build_pt_ticket_group4(root, BlendConfig())
    row = out[out["ars5"] == "03101"].iloc[0]
    # SrV agrees exactly in this fixture -> precision blend keeps the shares.
    assert abs(row["never_pt"] - 20.0 / 90.0) < 1e-3
    assert abs(sum(row[c] for c in
               ("deutschlandticket", "other_flatrate", "never_pt",
                "occasional_ticket")) - 1.0) < 1e-6
    # Wolfsburg (absent from SrV) must fall back to MiD-only.
    assert out[out["ars5"] == "03103"]["source"].iloc[0].startswith("mid")


def test_ebike_is_srv_with_wolfsburg_moved_by_the_mid_h12_1_odds_ratio():
    t = load("target2026_has_ebike_by_kreis.csv").set_index("ars5")
    assert t.loc["03151", "source"] == "srv"
    assert t.loc["03151", "ebike_yes"] == pytest.approx(0.3108, abs=0.005)
    # SrV region 0.245, moved by the MiD H12.1 odds ratio of Wolfsburg (19 of 100 answering
    # households) to the MiD region without Wolfsburg ((21/99 x 3013 - 0.19 x 155) / 2858
    # = 0.21332): hand-computed 0.21918 (n = Wolfsburg's 508 MiD households).
    assert t.loc["03103", "source"] == "srv_region_total_mid_h12_1_odds"
    assert t.loc["03103", "ebike_yes"] == pytest.approx(0.2192, abs=1e-4)
    assert t.loc["03103", "n_effective"] == 508
    assert t.loc["Gesamt", "source"] == "srv"
    assert t.loc["Gesamt", "ebike_yes"] == pytest.approx(0.2450, abs=0.005)


def _write_ebike_inputs(root: Path, mid_rows: str) -> None:
    (root / "srv").mkdir(parents=True)
    (root / "mid").mkdir(parents=True)
    (root / "srv" / "srv2023_ebike_household_by_kreis.csv").write_text(
        "level,code,name,n_unweighted,n_weighted,share_hh_with_ebike\n"
        "total,total,Gesamt,8094,402665.18,0.245\n"
        "kreis,03101,Braunschweig,2071,145485.24,0.1806\n",
        encoding="utf-8")
    (root / "mid" / "mid2023_H12_1.csv").write_text(
        "kreis,ars5,n_weighted,n_unweighted,ebikes_0,ebikes_1,ebikes_2,ebikes_3,"
        "ebikes_4plus,keine_angabe,mittel\n" + mid_rows, encoding="utf-8")


def test_build_has_ebike_moves_the_region_share_by_the_mid_odds_ratio(tmp_path):
    # Wolfsburg answers 70/15/8/1/1 with 5 % keine_angabe: 25 of the 95 answering
    # households own an e-bike (keine_angabe renormalized out). MiD region without
    # Wolfsburg: (21/99 x 3013 - 25/95 x 155) / 2858 = 0.209353. Odds transfer of the SrV
    # region 0.245: hand-computed 0.304438. The surveyed Kreis and Gesamt stay SrV.
    _write_ebike_inputs(tmp_path,
                        "Gesamt,03ZGB,3013.0,5924.0,78.0,13.0,8.0,0.0,0.0,0.0,0.3\n"
                        "Braunschweig,03101,648.0,1105.0,60.0,20.0,20.0,0.0,0.0,0.0,0.6\n"
                        "Wolfsburg,03103,155.0,508.0,70.0,15.0,8.0,1.0,1.0,5.0,0.4\n")
    out = build_has_ebike(tmp_path).set_index("ars5")
    assert set(out.index) == {"03101", "03103", "Gesamt"}
    assert out.loc["03103", "source"] == "srv_region_total_mid_h12_1_odds"
    assert out.loc["03103", "n_effective"] == 508
    assert out.loc["03103", "ebike_yes"] == pytest.approx(0.304438, abs=1e-6)
    assert out.loc["03103", "ebike_no"] == pytest.approx(1 - 0.304438, abs=1e-6)
    assert (out.loc["03101", "source"], out.loc["03101", "ebike_yes"]) == ("srv", 0.1806)
    assert (out.loc["Gesamt", "source"], out.loc["Gesamt", "ebike_yes"]) == ("srv", 0.245)


@pytest.mark.parametrize("missing,row", [
    ("03103", "Gesamt,03ZGB,3013.0,5924.0,78.0,13.0,8.0,0.0,0.0,0.0,0.3\n"),
    ("03ZGB", "Wolfsburg,03103,155.0,508.0,81.0,11.0,8.0,0.0,0.0,0.0,0.3\n"),
])
def test_build_has_ebike_fails_without_a_mid_row_it_needs(tmp_path, missing, row):
    # No silent fallback to the plain SrV region total when a MiD row is missing.
    _write_ebike_inputs(tmp_path, row)
    with pytest.raises(ValueError, match=missing):
        build_has_ebike(tmp_path)
