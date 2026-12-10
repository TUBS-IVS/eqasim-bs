"""The three committed tables behind the shift-work floor at documented sites (issue #709): the national
shift and night work shares by WZ 2008 division, the table that names the division of each site, and the
site-specific shares of the sites whose division has no statistics row.

The tables are hand-assembled from public documents, so the realistic defects are a site that is no longer in
the pinned-sites table (or no longer applied), a division without a statistics row, a share outside (0, 100),
a night share above the shift share (the floor rule reads night workers as part of the shift workers), a
duplicated key, a site in both the division and the site table, and a site share that does not follow from its
persons. All of them break the consumer silently, hence one test over the committed files.
"""
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
SVB = REPO / "eqasim-data" / "data" / "braunschweig" / "svb"
SHARES_CSV = SVB / "mikrozensus_shift_work_by_division.csv"
SITE_SECTORS_CSV = SVB / "shift_site_sectors.csv"
SITE_SHIFT_SHARES_CSV = SVB / "shift_site_shift_shares.csv"
PINNED_SITES_CSV = SVB / "workplace_pinned_sites.csv"


def test_committed_floor_tables_fit_each_other():
    shares = pd.read_csv(SHARES_CSV, comment="#", dtype={"wz_division": str})
    sectors = pd.read_csv(SITE_SECTORS_CSV, comment="#", dtype={"wz_division": str})
    pinned = pd.read_csv(PINNED_SITES_CSV, comment="#")

    assert shares.columns.tolist() == ["wz_division", "label", "survey_year", "employees_thousand",
                                       "share_shift_work_percent", "share_night_work_percent"]
    assert sectors.columns.tolist() == ["site_id", "wz_division", "sector_source"]
    assert not shares["wz_division"].duplicated().any()
    assert not sectors["site_id"].duplicated().any()
    assert "total" in shares["wz_division"].tolist()

    for column in ("share_shift_work_percent", "share_night_work_percent"):
        assert shares[column].between(0, 100, inclusive="neither").all(), column
    assert (shares["share_night_work_percent"] <= shares["share_shift_work_percent"]).all()
    assert (shares["employees_thousand"] > 0).all()

    applied = set(pinned.loc[pinned["status"] == "apply", "site_id"])
    assert set(sectors["site_id"]) <= applied, sorted(set(sectors["site_id"]) - applied)
    assert set(sectors["wz_division"]) <= set(shares["wz_division"]), \
        sorted(set(sectors["wz_division"]) - set(shares["wz_division"]))
    assert "total" not in set(sectors["wz_division"])
    assert sectors["sector_source"].str.strip().str.len().gt(0).all()


def test_committed_site_shift_shares_fit_the_other_tables():
    site_shares = pd.read_csv(SITE_SHIFT_SHARES_CSV, comment="#", dtype={"site_id": str})
    sectors = pd.read_csv(SITE_SECTORS_CSV, comment="#", dtype={"wz_division": str})
    pinned = pd.read_csv(PINNED_SITES_CSV, comment="#")

    assert site_shares.columns.tolist() == [
        "site_id", "persons_in_shift_systems", "persons_in_night_shift_systems", "denominator_persons",
        "share_shift_work_percent", "share_night_work_percent", "reference_year_shift_systems",
        "reference_year_denominator", "source"]
    assert len(site_shares) > 0 and not site_shares["site_id"].duplicated().any()
    applied = set(pinned.loc[pinned["status"] == "apply", "site_id"])
    assert set(site_shares["site_id"]) <= applied, sorted(set(site_shares["site_id"]) - applied)
    # one fact, one place: a site takes its shares from its division or from its own counts, never both
    assert not set(site_shares["site_id"]) & set(sectors["site_id"])
    shift, night = site_shares["persons_in_shift_systems"], site_shares["persons_in_night_shift_systems"]
    denominator = site_shares["denominator_persons"]
    assert ((0 <= night) & (night <= shift) & (shift <= denominator) & (denominator > 0)).all()
    for share, persons in (("share_shift_work_percent", shift), ("share_night_work_percent", night)):
        assert (site_shares[share] - 100.0 * persons / denominator).abs().max() < 5e-5, share  # 4 decimals
        assert site_shares[share].between(0, 100, inclusive="right").all(), share
    assert site_shares["source"].str.strip().str.len().gt(0).all()
