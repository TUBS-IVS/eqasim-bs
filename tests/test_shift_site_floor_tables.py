"""The two committed tables behind the shift-work floor at documented sites (issue #709): the national
shift and night work shares by WZ 2008 division and the table that names the division of each site.

The tables are hand-assembled from a public paper, so the realistic defects are a site that is no longer in
the pinned-sites table (or no longer applied), a division without a statistics row, a share outside (0, 100),
a night share above the shift share (the floor rule reads night workers as part of the shift workers) and a
duplicated key. All of them break the consumer silently, hence one test over the committed files.
"""
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
SVB = REPO / "eqasim-data" / "data" / "braunschweig" / "svb"
SHARES_CSV = SVB / "mikrozensus_shift_work_by_division.csv"
SITE_SECTORS_CSV = SVB / "shift_site_sectors.csv"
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
