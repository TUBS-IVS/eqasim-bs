"""An unchanged own-visit total alone does not establish a stable weekday denominator."""
from pathlib import Path
import runpy

import pandas as pd
import pytest


def test_changing_only_the_non_visit_calendar_invalidates_the_comparison():
    proof = runpy.run_path(str(Path(__file__).with_name("verify.py")))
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
