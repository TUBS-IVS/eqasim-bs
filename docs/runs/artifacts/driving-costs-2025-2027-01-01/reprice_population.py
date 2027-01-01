"""Copy a prepared population with other energy prices in ``drivingCostPerKm`` of the residents (issue #930).

Usage: python reprice_population.py OUTPUT_FOLDER PREFIX DATA_PATH SEED POPULATION_IN POPULATION_OUT ENERGY_FACTOR

OUTPUT_FOLDER holds the synthesis tables ``<prefix>persons.csv`` and ``<prefix>vehicles.csv`` of the run. The costs come from
``braunschweig.costs`` itself. Before writing, the costs computed with factor 1 must equal those in POPULATION_IN for
every resident. Only the attribute of the residents is replaced; persons from outside keep theirs, because their modes are fixed.
"""
import gzip
import re
import sys

import pandas as pd

from braunschweig.costs import attach, driving_costs

folder, prefix, data_path, seed, source, target, factor = sys.argv[1:]
persons = pd.read_csv(f"{folder}/{prefix}persons.csv", sep=";").rename(columns={"has_driving_license": "has_license"})
vehicles = pd.read_csv(f"{folder}/{prefix}vehicles.csv", sep=";", low_memory=False)
vehicles = vehicles[vehicles["owner_id"].isin(persons["person_id"])].reset_index(drop=True)
table = driving_costs.read_table(data_path)


def costs(energy_factor):
    car = vehicles["mode"] == "car"
    priced = vehicles.assign(**{attach.COST_COLUMN: driving_costs.cost_per_km(
        vehicles[car], table, int(seed), energy_factor=energy_factor).reindex(vehicles.index)})
    with_cost = attach.attach_driving_cost(persons, priced)
    return dict(zip(with_cost["person_id"].astype(str), with_cost[attach.COST_COLUMN]))


today, dearer = costs(1.0), costs(float(factor))
person_line = re.compile(r'<person id="([^"]+)"')
cost_line = re.compile(r'(<attribute name="drivingCostPerKm" class="java.lang.Double">)([^<]+)(</attribute>)')
replaced, kept, person = 0, 0, None
with gzip.open(source, "rt", encoding="utf-8") as reader, gzip.open(target, "wt", encoding="utf-8") as writer:
    for line in reader:
        found = person_line.search(line)
        if found:
            person = found.group(1)
        cost = cost_line.search(line)
        if cost and person in today:
            if abs(float(cost.group(2)) - today[person]) > 1e-9:
                raise ValueError(f"person {person}: {cost.group(2)} in the population, {today[person]} computed")
            line = cost_line.sub(lambda m: m.group(1) + repr(float(dearer[person])) + m.group(3), line)
            replaced += 1
        elif cost:
            kept += 1
        writer.write(line)
if replaced != len(today):
    raise ValueError(f"{replaced} residents with a cost in the population, {len(today)} in the table")
print(f"replaced {replaced} residents, kept {kept} persons from outside; mean {sum(today.values()) / len(today):.4f} -> "
      f"{sum(dearer.values()) / len(dearer):.4f} EUR per km")
