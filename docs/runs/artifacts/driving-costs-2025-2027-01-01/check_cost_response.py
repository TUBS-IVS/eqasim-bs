"""Is the response of the mode choice to dearer energy the one its formula gives (issue #930)?

Usage: python check_cost_response.py BEFORE_PASS AFTER_PASS POPULATION_BEFORE POPULATION_AFTER PERSONS_CSV OUT_JSON

Two quick passes that differ only in ``drivingCostPerKm``. All figures are for the residents.
1. End to end: for every person whose modes are the same in both passes, the change of the utility of the day must equal the sum
   over the car trips of beta_cost x (distance / 4.4 km)^-0.257501 x (income / 3200)^-0.8169 x change of cost per km x km, the
   constants of BraunschweigModeParameters.
2. Placebo: persons of households in which no cost changes must keep their modes.
3. Where the kilometres change, and what share of them a cost change reaches at all.
"""
import gzip
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BETA, LAMBDA_DISTANCE, REFERENCE_KM, LAMBDA_INCOME, REFERENCE_INCOME = -0.310998, -0.257501, 4.4, -0.8169, 3200.0
ATTRIBUTE = re.compile(r'name="(drivingCostPerKm|householdIncomeEur|carAvailability|hasLicense|utility)"[^>]*>([^<]*)<')


def persons_of(path):
    rows, person = {}, None
    with gzip.open(path, "rt", encoding="utf-8") as reader:
        for line in reader:
            if "<person id=" in line:
                person = re.search(r'id="([^"]+)"', line).group(1)
                rows[person] = {}
            for name, value in ATTRIBUTE.findall(line):
                if name == "utility":
                    rows[person]["utility"] = rows[person].get("utility", 0.0) + float(value)
                else:
                    rows[person][name] = value
    return pd.DataFrame.from_dict(rows, orient="index")


def trips_of(folder):
    trips = pd.read_csv(Path(folder, "output_trips.csv.gz"), sep=";", dtype={"person_id": str})
    return trips.set_index(["person_id", "person_trip_id"])


before, after, population_before, population_after, persons_csv, out = sys.argv[1:]
table = pd.read_csv(persons_csv, sep=";", dtype={"person_id": str, "household_id": str}).set_index("person_id")
people = persons_of(Path(before, "output_plans.xml.gz")).loc[table.index]
people["utility_after"] = persons_of(Path(after, "output_plans.xml.gz")).loc[table.index, "utility"]
people["cost"] = persons_of(population_before).loc[table.index, "drivingCostPerKm"].astype(float)
people["cost_after"] = persons_of(population_after).loc[table.index, "drivingCostPerKm"].astype(float)
people["change"] = people["cost_after"] - people["cost"]
people["household"] = table["household_id"]
income = people["householdIncomeEur"].astype(float).clip(lower=1e-3)
people["weight"] = BETA * (income / REFERENCE_INCOME) ** LAMBDA_INCOME

a, b = trips_of(before), trips_of(after)
a, b = a[a.index.get_level_values(0).isin(table.index)], b[b.index.get_level_values(0).isin(table.index)]
assert a.index.equals(b.index)
person = a.index.get_level_values(0)
trips = pd.DataFrame({"person": person, "mode": a["mode"].to_numpy(), "after": b["mode"].to_numpy(),
                      "km": a["vehicle_distance"].to_numpy() / 1000.0, "km_after": b["vehicle_distance"].to_numpy() / 1000.0,
                      "air": a["euclidean_distance"].to_numpy() / 1000.0,
                      "fixed": a[["mode", "preceding_purpose", "following_purpose"]].eq("outside").any(axis=1).to_numpy()})
trips["change"] = people["change"].reindex(person).to_numpy()
trips["du"] = (people["weight"].reindex(person).to_numpy() * (trips["air"].clip(lower=1e-3) / REFERENCE_KM) ** LAMBDA_DISTANCE
               * trips["change"] * trips["km"]).where(trips["mode"].eq("car"), 0.0)
switched = trips["mode"] != trips["after"]
same = ~trips.groupby("person")["mode"].transform("size").isna() & ~switched.groupby(trips["person"]).transform("any")

predicted = trips[same].groupby("person")["du"].sum()
observed = (people["utility_after"].astype(float) - people["utility"].astype(float)).reindex(predicted.index)
known = observed.notna() & (predicted.abs() > 1e-9)
error = (observed - predicted)[known]

no_change = people.groupby("household")["change"].transform(lambda c: c.abs().max() < 1e-12).reindex(trips["person"]).to_numpy()
car, car_after = trips["mode"].eq("car"), trips["after"].eq("car")
free = ~trips["fixed"]
chooser = (people["carAvailability"].ne("none") & people["hasLicense"].eq("yes")).reindex(trips["person"]).to_numpy()
bands = pd.cut(trips["air"], [-1, 2, 5, 10, 20, 50, np.inf], labels=["0-2", "2-5", "5-10", "10-20", "20-50", "50+"])
by_band = {}
for band, part in trips[free & chooser].groupby(bands[free & chooser], observed=True):
    share = float(part["mode"].eq("car").mean())
    cars = part[part["mode"].eq("car")]
    km, km_after = cars["km"].sum(), part.loc[part["after"].eq("car"), "km_after"].sum()
    by_band[str(band)] = {"trips": len(part), "car_share_percent": 100 * share, "car_km": float(km),
                          "car_km_change_percent": float(100 * (km_after / km - 1)) if km else None,
                          "mean_change_of_utility": float((cars["du"] * cars["km"]).sum() / km) if km else None}
result = {
    "end_to_end": {"persons_compared": int(known.sum()), "largest_difference": float(error.abs().max()),
                   "persons_off_by_more_than_0.001": int((error.abs() > 1e-3).sum()),
                   "mean_observed": float(observed[known].mean()), "mean_formula": float(predicted[known].mean())},
    "placebo": {"trips": int(no_change.sum()), "trips_with_another_mode": int((switched & no_change).sum()),
                "trips_with_a_changed_cost": int((~no_change).sum()),
                "of_them_with_another_mode": int((switched & ~no_change).sum())},
    "car_km": {"all": float(trips.loc[car, "km"].sum()), "fixed": float(trips.loc[car & ~free, "km"].sum()),
               "free_without_cost_change": float(trips.loc[car & free & trips["change"].eq(0), "km"].sum()),
               "mean_cost_per_km_driven": float((trips["km"] * people["cost"].reindex(person).to_numpy())[car & free].sum()
                                                / trips.loc[car & free, "km"].sum()),
               "mean_cost_change_per_km_driven": float((trips["km"] * trips["change"])[car & free].sum()
                                                       / trips.loc[car & free, "km"].sum())},
    "car_lost_trips": int((car & ~car_after).sum()), "car_won_trips": int((~car & car_after).sum()),
    "who_may_choose_the_car_by_km": by_band,
}
Path(out).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
print(json.dumps(result, indent=1))
