"""An unchanged own-visit total alone does not establish a stable weekday denominator."""
from pathlib import Path
import runpy

import pandas as pd
import pytest


ARTIFACT = Path(__file__).resolve().parents[1] / "docs/runs/artifacts/own-work-weekday-100pct-2026-12-16/verify.py"


def test_changing_only_the_non_visit_calendar_invalidates_the_comparison(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    proof = runpy.run_path(str(ARTIFACT))
    n = proof["checks"]["N_PARTS"]
    c = pd.DataFrame({"employment_status_geringfuegig_KREIS": [10.] * n,
                      "own_work_by_status_marginal_own_KREIS": 5.,
                      "own_work_by_status_other_KREIS": 40.})
    d = c.drop(columns="own_work_by_status_marginal_own_KREIS").assign(
        own_work_by_status_marginal_core_own_KREIS=3.,
        own_work_by_status_marginal_edge_own_KREIS=2.,
        own_work_by_status_marginal_core_other_KREIS=3.,
        own_work_by_status_marginal_edge_other_KREIS=2.,
        own_work_by_status_other_KREIS=35.,
    )
    proof["check_parts"](c, d, .6)
    d.loc[0, "own_work_by_status_marginal_core_other_KREIS"] += 1
    d.loc[0, "own_work_by_status_marginal_edge_other_KREIS"] -= 1
    with pytest.raises(AssertionError):
        proof["check_parts"](c, d, .6)
