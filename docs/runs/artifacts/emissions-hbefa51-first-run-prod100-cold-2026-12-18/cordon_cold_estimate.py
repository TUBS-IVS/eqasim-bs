"""#688: estimated cold-start mass of the cordon first departures (no factor is printed, only totals).

Each first departure of a vehicle gets the >12 h parking class from the contrib; a trip longer than
1 km gets the 1-2km factor in total (0-1km at the start, the difference after 1 km). Cordon trips
average far beyond 2 km, so one start = EFA(vehcat, >12h, 1-2km), g per start, from the converted
cold AVERAGE table. ASSUMPTION for cars: the vehicle-category average stands for the detailed fleet
types of the in-commuting cars (the run looks them up per type). Usage: <cold average table> <starts json>
"""
import csv, json, sys
table, starts_path = sys.argv[1], sys.argv[2]
starts = json.load(open(starts_path))
counts = {"HGV": 0, "pass. car": 0}
for row in starts["by_group_and_class"]:
    if row["start_class"] == "first_freight_cordon":
        counts["HGV"] += row["departures"]
    if row["vehicle_group"] == "car" and row["start_class"] == "first_from_outside":
        counts["pass. car"] += row["departures"]
factors = {}
with open(table, encoding="utf-8") as handle:
    for row in csv.DictReader(handle, delimiter=";"):
        if row["AmbientCondPattern"].endswith(",>12h,1-2km") and row["VehCat"] in counts:
            factors[(row["VehCat"], row["Component"])] = float(row["EFA_weighted"])
vehcats = sorted({v for v, _ in factors})
print("starts", counts, "vehcats in table", vehcats)
out = {}
for (vehcat, component), grams in sorted(factors.items()):
    out.setdefault(component, {})[vehcat] = grams * counts[vehcat] / 1000.0  # kg (or table unit / 1000)
for component, per in out.items():
    print(f"{component:28s} " + "  ".join(f"{v}={kg:,.1f}" for v, kg in per.items()))
json.dump({"starts": counts, "estimated_cold_start_kg_by_component": out,
           "note": "tool unit / 1000 per start x starts; FC_MJ in GJ, PN in thousand particles"},
          open("cordon_cold_estimate_prod100_cold_20261205.json", "w"), indent=2)
