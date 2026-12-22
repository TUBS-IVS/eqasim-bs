"""The ticket comparison of issue #308 weights the SrV Kreis shares with the model's population."""
from __future__ import annotations

import pandas as pd
import pytest

from scripts.compare_pt_ticket_groups_with_srv import REGION_CODE, compare


def _controls(counts: dict[str, dict[str, int]]) -> pd.DataFrame:
    return pd.DataFrame([
        {"control": "pt_ticket_type", "geo_id": kreis, "category": category,
         "synthetic_count": count, "target_count": count}
        for kreis, row in counts.items() for category, count in row.items()])


def _srv(shares: dict[str, list[float]]) -> pd.DataFrame:
    groups = ["deutschlandticket", "job_or_semester_ticket", "vrb_pass", "occasional_ticket", "never_pt"]
    return pd.DataFrame([
        {"resolution": "tariff_group", "level": "kreis", "code": kreis, "category": group,
         "share": share, "n_category": 50}
        for kreis, row in shares.items() for group, share in zip(groups, row)])


def test_region_uses_model_population_and_season_tickets_are_split():
    controls = _controls({
        "03101": {"deutschlandticket": 10, "job_or_semester_ticket": 20,
                  "weekly_monthly_no_subscription": 5, "monthly_or_annual_subscription": 5,
                  "single_ticket": 30, "multi_ride_ticket": 10, "other_ticket": 10, "never_pt": 10},
        "03102": {"deutschlandticket": 0, "job_or_semester_ticket": 0,
                  "weekly_monthly_no_subscription": 0, "monthly_or_annual_subscription": 30,
                  "single_ticket": 0, "multi_ride_ticket": 0, "other_ticket": 0, "never_pt": 270},
        "03103": {"deutschlandticket": 1000},  # Wolfsburg: not in the SrV, must not enter the region
    })
    srv = _srv({"03101": [0.1, 0.2, 0.2, 0.4, 0.1], "03102": [0.0, 0.0, 0.0, 0.0, 1.0]})

    out = compare(controls, srv).set_index(["code", "group"])

    assert out.loc[("03101", "vrb_pass"), "model_pct"] == 10.0
    assert out.loc[("03101", "occasional_ticket"), "model_pct"] == 50.0
    # 100 of the 400 covered model persons live in 03101, so its 20 % SrV share counts a quarter.
    assert out.loc[(REGION_CODE, "vrb_pass"), "srv_pct"] == 5.0
    assert out.loc[(REGION_CODE, "vrb_pass"), "model_pct"] == 10.0
    assert "03103" not in out.index.get_level_values("code")


def test_srv_kreis_without_model_rows_is_rejected():
    controls = _controls({"03101": {"never_pt": 1}})
    with pytest.raises(ValueError, match="03102"):
        compare(controls, _srv({"03102": [0.0, 0.0, 0.0, 0.0, 1.0]}))
