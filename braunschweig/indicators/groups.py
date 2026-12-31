"""Residents of the study area, their home location and the person groups of the breakdowns.

Residents are the persons of the synthetic population who live in the study area: the persons
without a ``subpopulation``. Everyone else carries one (``freight``, ``incommuter``,
``student_incommuter``). ``isOutside`` is no part of the definition: eqasim's PopulationCutter sets
it for every person whose plan holds an ``outside`` activity, so also for a resident with a trip
across the area border (ADR-0221). Per-capita indicators divide by residents only; trips
of non-residents still count in the network-based indicators (vehicle-km, emissions), which follow
the territorial principle.

Groups:

* ``income_quintile``: quintile of the equivalised household income per person. The equivalence
  scale is the modified OECD scale (1.0 for the first member, 0.5 for every further member aged
  ``indicators_child_age_limit_years`` or over, 0.3 for every younger one); it is applied to
  ``householdIncomeEur`` (monthly household net income in EUR, a synthetic attribute drawn from
  the travel survey's income class). Quintile limits are computed over the residents, so every
  quintile holds a fifth of the residents (ties at a limit may shift that slightly).
* ``age_band``: bands from ``indicators_age_band_limits_years``.
* ``sex``, ``employed``, ``car_availability`` (``none``/``some``/``all``),
  ``pt_subscription`` (``ptSubscriptionType``).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

GROUP_DIMENSIONS = ("all", "income_quintile", "age_band", "sex", "employed", "car_availability", "pt_subscription")


def resident_mask(persons: pd.DataFrame) -> pd.Series:
    return persons["subpopulation"].isna() | (persons["subpopulation"].astype(str) == "")


def cross_border_mask(persons: pd.DataFrame) -> pd.Series:
    """Persons whose plan crosses the area border (``isOutside``); their trips are cut there."""
    return persons["isOutside"].astype(str).str.lower() == "true"


def home_locations(activities: pd.DataFrame, residents: pd.DataFrame) -> tuple:
    """Home of every resident: ``person, home_x, home_y``, and how each home was found.

    Source 1: the first ``home`` row of ``output_activities``. Persons who stay at home all day have
    no row there at all (measured on the 100 % archive of 2026-09-25: 183,529 of 1,051,724
    residents, all with ``first_act_type`` home and no trip), so source 2 is the first activity of
    the plan as ``output_persons`` records it, used only when it is a ``home`` activity. Both are
    the same plan's home coordinate, so source 2 is not a degraded estimate. Residents with neither
    are absent (counted by the caller).
    """
    ids = set(residents["person"])
    from_activities = activities[(activities["activity_type"] == "home") & activities["person"].isin(ids)]
    from_activities = from_activities.drop_duplicates("person").rename(
        columns={"coord_x": "home_x", "coord_y": "home_y"})[["person", "home_x", "home_y"]]
    rest = residents[~residents["person"].isin(set(from_activities["person"]))]
    from_plan = rest[(rest["first_act_type"] == "home") & rest["first_act_x"].notna()].rename(
        columns={"first_act_x": "home_x", "first_act_y": "home_y"})[["person", "home_x", "home_y"]]
    counts = {"homes_from_activities": int(len(from_activities)), "homes_from_plan_first_activity": int(len(from_plan))}
    return pd.concat([from_activities, from_plan], ignore_index=True), counts


def equivalised_income(persons: pd.DataFrame, child_age_limit_years: int) -> pd.Series:
    """Modified-OECD equivalised household income per person (EUR per month)."""
    members = persons[["householdId", "age"]].copy()
    members["is_adult"] = members["age"] >= child_age_limit_years
    per_household = members.groupby("householdId").agg(adults=("is_adult", "sum"), size=("age", "size"))
    children = per_household["size"] - per_household["adults"]
    # The first member weighs 1.0 whatever the age (a household of children only is not expected).
    further_adults = (per_household["adults"] - 1).clip(lower=0)
    first_is_child = per_household["adults"] == 0
    weights = 1.0 + 0.5 * further_adults + 0.3 * (children - first_is_child.astype(int))
    scale = persons["householdId"].map(weights)
    return persons["householdIncomeEur"] / scale


def income_quintiles(equivalised: pd.Series) -> pd.Series:
    """Quintile by value thresholds (20/40/60/80 % quantiles over the residents).

    Thresholds on the VALUE, not on row ranks: persons with equal equivalised income (all members
    of one household, and every household of the same income class and composition) always land in
    the same quintile, independent of file order. The price is that tied values at a threshold make
    the realised quintile sizes differ from 20 %; the compute stage reports the realised shares.
    A person without a household income (NaN: the synthesis could not classify the household) is
    ``unknown``, never put into a quintile; the thresholds are computed over the known incomes.
    """
    values = equivalised.to_numpy(dtype=float)
    known = ~np.isnan(values)
    thresholds = np.quantile(values[known], [0.2, 0.4, 0.6, 0.8]) if known.any() else np.zeros(4)
    index = np.searchsorted(thresholds, np.where(known, values, 0.0), side="right")
    labels = np.array(["q1", "q2", "q3", "q4", "q5"])[index]
    return pd.Series(np.where(known, labels, "unknown"), index=equivalised.index)


def age_bands(age: pd.Series, limits_years) -> pd.Series:
    limits = sorted(int(limit) for limit in limits_years)
    if not limits or limits[0] <= 0:
        raise ValueError(f"indicators_age_band_limits_years must be positive ages, got {limits_years!r}")
    edges = [0, *limits, np.inf]
    labels = [f"{low}-{high - 1}" for low, high in zip(edges[:-2], edges[1:-1])] + [f"{limits[-1]}+"]
    return pd.cut(age, bins=edges, right=False, labels=labels).astype(str)


def person_groups(residents: pd.DataFrame, *, child_age_limit_years: int, age_band_limits_years) -> pd.DataFrame:
    """One row per resident with its value in every group dimension."""
    frame = pd.DataFrame({"person": residents["person"].to_numpy()})
    frame["all"] = "all"
    frame["income_quintile"] = income_quintiles(
        equivalised_income(residents, child_age_limit_years)).to_numpy()
    frame["age_band"] = age_bands(residents["age"], age_band_limits_years).to_numpy()
    frame["sex"] = residents["sex"].astype(str).to_numpy()
    frame["employed"] = residents["employed"].astype(str).str.lower().to_numpy()
    frame["car_availability"] = residents["carAvailability"].astype(str).to_numpy()
    frame["pt_subscription"] = residents["ptSubscriptionType"].astype(str).to_numpy()
    return frame
