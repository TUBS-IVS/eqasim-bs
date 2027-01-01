"""Full population: car tours whose way outside starts or ends directly at home (aggregates, read only).

    python home_at_border.py OUTPUT_FOLDER

Such a home lies inside the area, but the whole route of the trip runs outside. The scenario cut then writes a trip of mode
"outside" between the home and an activity outside.
"""
import sys

import pandas as pd

base = sys.argv[1]
persons = pd.read_csv(f"{base}/matsim_output/output_persons.csv.gz", sep=";", dtype=str, keep_default_na=False,
                      usecols=["person", "subpopulation", "householdId", "age", "hasLicense", "carAvailability"])
persons = persons[persons.subpopulation.eq("")].set_index("person")
drives = persons.hasLicense.eq("yes") & persons.carAvailability.isin(["some", "all"]) & (pd.to_numeric(persons.age) >= 18)
parts = []
for chunk in pd.read_csv(f"{base}/matsim_output/output_trips.csv.gz", sep=";", chunksize=1_000_000, dtype={"person": str},
                         usecols=["person", "modes", "start_activity_type", "end_activity_type"]):
    parts.append(chunk[chunk.person.isin(persons.index)])
trips = pd.concat(parts, ignore_index=True)
modes = trips.modes.fillna("").str.split("-")
trips["car"] = modes.apply(lambda m: "car" in m)
trips["way_outside"] = modes.apply(lambda m: set(m) == {"outside"})
first = trips.person.ne(trips.person.shift())
trips["tour"] = (trips.start_activity_type.eq("home") | first).cumsum()
trips["from_home"] = trips.way_outside & trips.start_activity_type.eq("home")
trips["to_home"] = trips.way_outside & trips.end_activity_type.eq("home")
tours = trips.groupby("tour").agg(person=("person", "first"), car=("car", "any"), leaves=("from_home", "any"),
                                  comes=("to_home", "any"))
tours["household"] = tours.person.map(persons.householdId)
tours["drives"] = tours.person.map(drives)
with_car = tours[tours.car]
print("car tours", len(with_car), "households with a car tour", with_car.household.nunique())
for name, chosen in (("leaves home on a way outside", with_car[with_car.leaves]), ("comes home on a way outside", with_car[with_car.comes]),
                     ("either", with_car[with_car.leaves | with_car.comes])):
    print(f"{name}: tours {len(chosen)}, of persons who may drive {int(chosen.drives.sum())}, households {chosen.household.nunique()}")
drivers = with_car.groupby("household").person.nunique()
comes = with_car[with_car.comes].household.unique()
print("households that come home that way and have a second driver", int((drivers.reindex(comes) > 1).sum()))
print("ways outside that start or end at home without a car leg in the tour", int((tours.leaves | tours.comes).sum() - (with_car.leaves | with_car.comes).sum()))
