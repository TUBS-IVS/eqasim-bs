"""Model-internal gradient check of urban structure against travel behaviour (UCFL task MOB-06).

For every hypothesis of ``catalogue.yml`` (``hypotheses``: explanatory indicator, outcome
indicator, expected sign, literature) the Spearman rank correlation across municipalities is
computed from the long table (zone system ``gemeinde``, group ``all``; cells flagged
``low_sample`` are left out). The result is DESCRIPTIVE and ECOLOGICAL: it shows whether the model
reproduces the direction the literature reports, not a causal effect, and municipalities differ
in size by orders of magnitude. Mode and destination choice are model mechanisms (some partly
calibrated by region type), so a matching sign is a plausibility check, never a confirmation of
the literature; the hypotheses are collinear along the urban-rural axis and count as ONE check.
No p-values are reported (spatial autocorrelation, multiple tests); fewer than
``MIN_MUNICIPALITIES`` usable municipalities give ``too_few_municipalities``.

A hypothesis whose indicators are not in the table (e.g. climate indicators before HBEFA tables
exist) is listed with ``status = indicator_missing``, never dropped.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

COLUMNS = ["hypothesis_id", "explanatory", "outcome", "expected_sign", "mechanism", "spearman_rho",
           "n_municipalities", "observed_sign_matches", "status"]
MIN_MUNICIPALITIES = 20


def _series(long: pd.DataFrame, reference: str) -> pd.Series:
    indicator_id, _, qualifier = reference.partition(":")
    rows = long[(long["zone_system"] == "gemeinde") & (long["group_dimension"] == "all")
                & (long["indicator_id"] == indicator_id) & (long["qualifier"].fillna("") == qualifier)
                & (~long["low_sample"].astype(bool)) & (long["zone_id"] != "unassigned")]
    return rows.set_index("zone_id")["value"].astype(float)


def gemeinde_correlations(long: pd.DataFrame, catalogue: dict) -> pd.DataFrame:
    rows = []
    for hypothesis in catalogue.get("hypotheses", []):
        explanatory, outcome = _series(long, hypothesis["explanatory"]), _series(long, hypothesis["outcome"])
        base = {"hypothesis_id": hypothesis["id"], "explanatory": hypothesis["explanatory"],
                "outcome": hypothesis["outcome"], "expected_sign": hypothesis["expected_sign"],
                "mechanism": hypothesis.get("mechanism", "")}
        joined = pd.concat([explanatory, outcome], axis=1, join="inner").dropna()
        if explanatory.empty or outcome.empty:
            rows.append({**base, "spearman_rho": np.nan, "n_municipalities": 0,
                         "observed_sign_matches": None, "status": "indicator_missing"})
            continue
        if len(joined) < MIN_MUNICIPALITIES:
            rows.append({**base, "spearman_rho": np.nan, "n_municipalities": len(joined),
                         "observed_sign_matches": None, "status": "too_few_municipalities"})
            continue
        rho = spearmanr(joined.iloc[:, 0], joined.iloc[:, 1])[0]
        expected = {"+": 1, "-": -1}.get(hypothesis["expected_sign"])
        matches = None if expected is None or np.isnan(rho) else bool(np.sign(rho) == expected)
        rows.append({**base, "spearman_rho": float(rho),
                     "n_municipalities": int(len(joined)), "observed_sign_matches": matches, "status": "computed"})
    return pd.DataFrame(rows, columns=COLUMNS)
