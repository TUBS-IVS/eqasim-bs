"""Derive the neutral household income of the cost term in the mode choice from a full population.

    python -B derive.py STAGE_PICKLE OUT_JSON

The cost term is multiplied by (income / reference) ** LAMBDA. The neutral reference is the income at which the mean of this
factor over all residents is 1, so that income shifts the weight of costs between residents but not its mean level:
reference = mean(income ** LAMBDA) ** (1 / LAMBDA). Each resident counts once with the income of the household. Writes sums only.
"""
import hashlib
import json
import sys

import numpy as np
import pandas as pd

LAMBDA = -0.8169  # lambdaCostIncome of BraunschweigModeParameters
REFERENCES_EUR = (3200.0, 3220.0)  # the provisional reference before this derivation and the adopted one


def neutral_reference(income):
    return float(np.mean(income ** LAMBDA) ** (1.0 / LAMBDA))


def mean_factor(income, reference):
    return float(np.mean((income / reference) ** LAMBDA))


def summary(income):
    return {"count": int(len(income)), "mean_eur": round(float(income.mean()), 2), "median_eur": round(float(np.median(income)), 2),
            "neutral_reference_eur": round(neutral_reference(income), 2), "mean_factor_at_reference": {f"{r:.0f}": round(mean_factor(income, r), 4) for r in REFERENCES_EUR}}


def main(source, target):
    persons = pd.read_pickle(source)
    persons = persons[0] if isinstance(persons, tuple) else persons
    income = persons["household_income_eur"].astype(float)
    if income.isna().any() or (income <= 0).any():
        raise ValueError(f"{int(income.isna().sum())} residents without and {int((income <= 0).sum())} with an income of 0 or less")
    if (persons.groupby("household_id")["household_income_eur"].nunique() != 1).any():
        raise ValueError("residents of one household have different household incomes")
    households = ~persons["household_id"].duplicated()
    result = {"source": source.split("/runs/")[-1], "sha256": hashlib.sha256(open(source, "rb").read()).hexdigest(), "lambda": LAMBDA,
              "min_eur": float(income.min()), "max_eur": float(income.max()), "residents": summary(income.to_numpy()),
              "households": summary(income[households].to_numpy()),
              "residents_from_18": summary(income[persons["age"] >= 18].to_numpy())}
    county = persons["commune_id"].astype(str).str.zfill(12).str[:5] if "commune_id" in persons else persons["departement_id"].astype(str)
    result["neutral_reference_by_county_eur"] = {k: round(neutral_reference(g.to_numpy()), 1) for k, g in income.groupby(county)}
    with open(target, "w", newline="\n") as handle:
        json.dump(result, handle, indent=1)
        handle.write("\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
