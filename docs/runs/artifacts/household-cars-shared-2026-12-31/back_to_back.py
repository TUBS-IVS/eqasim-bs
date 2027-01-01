"""Full population: households whose fixed car tours need one car back to back by two drivers (aggregates, read only)."""
import sys
from collections import Counter
import numpy as np, pandas as pd
base, prefix = sys.argv[1], sys.argv[2]
persons = pd.read_csv(base + "/matsim_output/output_persons.csv.gz", sep=";", dtype=str, keep_default_na=False,
                      usecols=["person", "subpopulation", "householdId", "age", "hasLicense", "carAvailability"])
persons = persons[persons.subpopulation.eq("")].set_index("person")
drives = persons.hasLicense.eq("yes") & persons.carAvailability.isin(["some", "all"]) & (pd.to_numeric(persons.age) >= 18)
vehicles = pd.read_csv(base + f"/{prefix}vehicles.csv", sep=";", dtype=str, usecols=["owner_id", "mode", "type_id"])
own = vehicles[vehicles["mode"].eq("car") & vehicles.type_id.ne("default_car") & vehicles.owner_id.isin(persons.index)]
stock = own.owner_id.map(persons.householdId).value_counts()
parts = []
for c in pd.read_csv(base + "/matsim_output/output_trips.csv.gz", sep=";", chunksize=1_000_000, dtype={"person": str},
                     usecols=["person", "dep_time", "trav_time", "modes", "start_activity_type", "end_activity_type"]):
    parts.append(c[c.person.isin(persons.index)])
t = pd.concat(parts, ignore_index=True)
t["car"] = t.modes.str.split("-").apply(lambda m: "car" in m)
first = t.person.ne(t.person.shift())
t["tour"] = (t.start_activity_type.eq("home") | first).cumsum()
t["out"] = t.start_activity_type.eq("outside") | t.end_activity_type.eq("outside")
t["dep"] = pd.to_timedelta(t.dep_time).dt.total_seconds(); t["arr"] = t.dep + pd.to_timedelta(t.trav_time).dt.total_seconds()
g = t.groupby("tour").agg(person=("person", "first"), car=("car", "any"), out=("out", "any"), n=("car", "size"), start=("dep", "first"),
                          end=("arr", "last"), a=("start_activity_type", "first"), b=("end_activity_type", "last"))
g = g[g.car & (g.out | (g.n > 11))]
g.loc[g.a != "home", "start"] = -np.inf; g.loc[g.b != "home", "end"] = np.inf
g["household"] = g.person.map(persons.householdId); g = g[g.person.map(drives)]
print("fixed car tours of eligible drivers", len(g), "households", g.household.nunique())
c, gaps = Counter(), []
multi = g.groupby("household").person.transform("nunique") > 1
for home, part in g[multi].groupby("household"):
    c["two or more fixed drivers"] += 1
    cars = [(-np.inf, None)] * int(stock.get(home, 0)); handed = False
    for r in part.sort_values(["start", "person"]).itertuples():
        free = [k for k, (back, _) in enumerate(cars) if back <= r.start]
        if not free: c["tours without a free car (become lifts)"] += 1; continue
        same = [k for k in free if cars[k][1] in (None, r.person)]
        k = same[0] if same else min(free, key=lambda i: cars[i][0])
        if cars[k][1] not in (None, r.person): handed = True; gaps.append((r.start - cars[k][0]) / 60)
        cars[k] = (r.end, r.person)
    c["one car from one fixed driver to another"] += handed
print(dict(c)); gaps = np.array(gaps)
print("minutes between return and next departure:", {f"under {m}": int((gaps < m).sum()) for m in (15, 30, 60, 120, 240, 10000)})
