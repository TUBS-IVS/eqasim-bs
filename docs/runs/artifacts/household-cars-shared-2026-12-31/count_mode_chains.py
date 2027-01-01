"""Combinations of modes for the tours that the mode choice decides on: all, those the vehicle rule leaves, the lawful ones.

    python count_mode_chains.py output_plans.xml.gz

Tours of residents from home to home. Left out are tours over the border and tours of more than 11 trips. The rule of a vehicle
is that of VehicleTourConstraint. A leisure loop at one place and a stroll allow only walking and cycling.
"""
import gzip
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

MAX_LENGTH = 11
totals = Counter()
by_length = defaultdict(Counter)


def valid_vehicle_sets(tour, home, mode_allowed):
    """Bit masks of the trips on which one vehicle may be used, by the rule of VehicleTourConstraint."""
    n, result = len(tour), []
    for mask in range(1 << n):
        used = [i for i in range(n) if mask >> i & 1]
        if any(not mode_allowed[i] for i in used):
            continue
        if used:
            if tour[used[0]][0] != home and used[0] > 0:
                continue
            if tour[used[-1]][1] != home and used[-1] < n - 1:
                continue
            if any(tour[b][0] != tour[a][1] for a, b in zip(used, used[1:])):
                continue
        result.append(mask)
    return result


for _, person in ET.iterparse(gzip.open(sys.argv[1])):
    if person.tag != "person":
        continue
    attributes = {a.get("name"): a.text for a in person.findall("attributes/attribute")}
    plan = next(p for p in person.findall("plan") if p.get("selected") == "yes")
    if attributes.get("subpopulation") is None:
        modes = 2 + (attributes.get("carPassengerAvailability") != "none")
        car = attributes.get("carAvailability") != "none" and attributes.get("hasLicense") == "yes"
        bicycle = attributes.get("bicycleAvailability", attributes.get("bikeAvailability")) not in (None, "none")
        outside = attributes.get("isOutside") == "true"
        activities, leg_modes, routing = [], [], None
        for element in plan:
            if element.tag == "activity" and not element.get("type").endswith("interaction"):
                stroll = any(a.get("name") == "outAndBackStroll" and a.text == "true" for a in element.findall("attributes/attribute"))
                activities.append((element.get("type"), element.get("facility") or element.get("link"), stroll))
        trips = list(zip(activities, activities[1:]))
        home = next((a[1] for a in activities if a[0] == "home"), None)
        tour = []
        for index, (origin, destination) in enumerate(trips):
            tour.append((origin, destination))
            if destination[0] not in ("home", "outside") and index < len(trips) - 1:
                continue
            if any("outside" in (o[0], d[0]) for o, d in tour):
                totals["tours over the border"] += 1
            elif len(tour) >= MAX_LENGTH + 1:
                totals["tours too long"] += 1
            else:
                n = len(tour)
                free = modes + car + bicycle
                soft = [o[1] == d[1] and "leisure" in (o[0], d[0]) or d[2] for o, d in tour]
                full = (free + outside) ** n
                single = 1
                for s in soft:
                    single *= 1 + bicycle if s else free
                spots = [(o[1], d[1]) for o, d in tour]
                cars = valid_vehicle_sets(spots, home, [car and not s for s in soft]) if car else [0]
                bikes = valid_vehicle_sets(spots, home, [bicycle] * n) if bicycle else [0]
                rest = [1 if s else modes for s in soft]
                cars_only = valid_vehicle_sets(spots, home, [car] * n) if car else [0]
                vehicle = sum((modes + outside) ** (n - bin(c | b).count("1"))
                              for c in cars_only for b in bikes if not c & b)
                valid = 0
                for c in cars:
                    for b in bikes:
                        if not c & b:
                            product = 1
                            for i in range(n):
                                if not (c | b) >> i & 1:
                                    product *= rest[i]
                            valid += product
                for key, value in (("tours", 1), ("all", full), ("single", single), ("vehicle", vehicle), ("valid", valid), ("trip checks", full * n)):
                    totals[key] += value
                    by_length[n][key] += value
            tour = []
    person.clear()

print(dict(totals))
for n in sorted(by_length):
    r = by_length[n]
    print(f"{n:2d} trips: {r['tours']:6d} tours, all {r['all']:14,d}, after rules on single trips {r['single']:13,d}, after the vehicle rule {r['vehicle']:12,d}, lawful {r['valid']:12,d}")
