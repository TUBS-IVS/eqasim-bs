"""Home-based car tours per resident and day in a finished run (aggregates only)."""
import sys
from collections import Counter
import numpy as np
import pandas as pd
archive = sys.argv[1]
persons = pd.read_csv(archive + "/output_persons.csv.gz", sep=";", usecols=["person", "subpopulation", "householdId"], dtype=str, keep_default_na=False)
residents = persons.loc[persons.subpopulation.eq("")].set_index("person")["householdId"]
parts = []
for chunk in pd.read_csv(archive + "/output_trips.csv.gz", sep=";", usecols=["person", "trip_number", "modes", "start_activity_type"], dtype={"person": str}, chunksize=1_000_000):
    parts.append(chunk.loc[chunk.person.isin(residents.index)])
trips = pd.concat(parts, ignore_index=True)
trips["car"] = trips["modes"].str.split("-").apply(lambda modes: "car" in modes)
first = trips["person"].ne(trips["person"].shift())
trips["tour"] = (trips["start_activity_type"].eq("home") | first).cumsum()
tours = trips.groupby(["person", "tour"], sort=False)["car"].any()
per_person = tours.groupby(level=0).sum()
print("residents", len(residents), "with a car trip", int((per_person > 0).sum()))
print("car tours per person:", dict(sorted(Counter(per_person[per_person > 0]).items())))
household = pd.DataFrame({"tours": per_person, "household": residents.reindex(per_person.index)})
household = household[household.tours > 0]
grouped = household.groupby("household")["tours"]
print("drivers per household:", dict(sorted(Counter(grouped.size()).items())))
two = household[household.household.map(grouped.size()) > 1]
print("in households with two or more drivers, car tours per person:", dict(sorted(Counter(two.tours).items())))
bound = two.assign(n=2.0 ** two.tours).groupby("household")["n"].sum()
print("upper bound of day choices without price classes per household: sum", int(bound.sum()), "max", int(bound.max()), "quantiles", bound.quantile([.5, .9, .99, .999, .9999]).round().astype(int).to_dict())
