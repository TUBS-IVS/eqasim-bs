"""Who takes the mean cost of the residents' cars, and can they choose the car at all (issue #930, check 3)? Aggregates only.

Usage: python mean_cost_persons.py POPULATION VEHICLES PERSONS_CSV
"""
import gzip, json, re, sys
from collections import Counter
from xml.etree import ElementTree as ET
import pandas as pd

population, vehicles, persons_csv = sys.argv[1:]
cost_of_car = {}
with gzip.open(vehicles) as f:
    for _, e in ET.iterparse(f):
        if e.tag.endswith("}vehicle") or e.tag == "vehicle":
            a = {x.get("name"): x.text for x in e.iter() if x.tag.endswith("attribute")}
            if "driving_cost_eur_per_km" in a:
                cost_of_car[e.get("id")] = float(a["driving_cost_eur_per_km"])
            e.clear()
persons = {}
with gzip.open(population) as f:
    for _, e in ET.iterparse(f):
        if e.tag == "person":
            a = {x.get("name"): x.text for x in e.find("attributes")}
            modes = [l.get("mode") for p in e.findall("plan") if p.get("selected") == "yes" for l in p.findall("leg")]
            persons[e.get("id")] = (a, modes)
            e.clear()
table = pd.read_csv(persons_csv, sep=";", dtype={"person_id": str, "household_id": str})
owners = {i.rsplit(":car", 1)[0] for i in cost_of_car}
with_car = set(table.loc[table.person_id.isin(owners), "household_id"])
res = table[table.person_id.isin(persons)]
out = {"licence": {}, "no_licence": {}}
for lic, part in res.groupby(res.has_driving_license.astype(bool)):
    nocar = part[~part.household_id.isin(with_car)]
    may_choose = sum(persons[p][0].get("carAvailability") != "none" for p in part.person_id) if lic else 0
    c, car_legs, drivers, of_mean = Counter(), 0, 0, set()
    for pid in nocar.person_id:
        a, modes = persons[pid]
        c[a.get("carAvailability")] += 1
        n = modes.count("car"); car_legs += n; drivers += n > 0
        of_mean.add(a.get("drivingCostPerKm"))
    out["licence" if lic else "no_licence"] = {"residents": len(part), "household_without_car": len(nocar),
        "may_choose_the_car": may_choose,
        "car_availability": dict(c), "with_car_leg": drivers, "car_legs": car_legs, "distinct_costs": len(of_mean)}
hh = table.household_id.nunique()
out["households"] = hh; out["households_without_car"] = hh - len(with_car)
out["all_car_legs_residents"] = sum(persons[p][1].count("car") for p in res.person_id)
print(json.dumps(out, indent=1))
