"""Average speed of every drive against the free speed of the network and of the run, independent of the pipeline code.

Usage: python measure_speeds.py MATSIM_OUTPUT. Written before the fix, to find the causes.
"""
import bisect
import collections
import gzip
import json
import re
import sys

folder = sys.argv[1]


def seconds(clock):
    hours, minutes, rest = clock.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + int(rest)


links = {}
for line in gzip.open(folder + "/output_network.xml.gz", "rt", encoding="utf-8"):
    match = re.search(r'<link id="([^"]+)".* length="([^"]+)" freespeed="([^"]+)"', line)
    if match:
        links[match[1]] = (float(match[2]), float(match[3]))
changes = collections.defaultdict(list)
text = gzip.open(folder + "/output_change_events.xml.gz", "rt", encoding="utf-8").read()
for start, body in re.findall(r'<networkChangeEvent startTime="([^"]+)">(.*?)</networkChangeEvent>', text, re.S):
    speed = float(re.search(r'freespeed type="absolute" value="([^"]+)', body)[1])
    for link in re.findall(r'refId="([^"]+)', body):
        changes[link].append((seconds(start), speed))
for periods in changes.values():
    periods.sort()
lanes = set(re.findall(r'linkIdRef="([^"]+)"', gzip.open(folder + "/output_lanes.xml.gz", "rt", encoding="utf-8").read()))


def speed_at(link, time):
    position = bisect.bisect_right(changes.get(link, ()), (time, float("inf"))) - 1
    return links[link][1] if position < 0 else changes[link][position][1]


event = re.compile(r'time="([^"]+)" type="(entered link|left link|vehicle leaves traffic)".*? link="([^"]+)" vehicle="([^"]+)"')
entered, count, kilometers = {}, collections.Counter(), collections.Counter()
for line in gzip.open(folder + "/output_events.xml.gz", "rt", encoding="utf-8"):
    match = event.search(line)
    if not match:
        continue
    time, kind, link, vehicle = float(match[1]), match[2], match[3], match[4]
    if kind == "entered link":
        entered[vehicle] = (link, time)
        continue
    entry = entered.pop(vehicle, None)
    if entry is None:
        continue
    length, network_speed = links[link]
    run_speed = speed_at(link, entry[1])
    parks = kind != "left link"
    travel_time = time - entry[1] + (1 if parks else 0)
    average = length / travel_time * 3.6 if travel_time > 0 else float("inf")
    label = ("parks" if parks else "drives through") + (" on a link with turn lanes" if link in lanes else "")
    count[label] += 1
    kilometers[label] += length / 1000
    if run_speed < network_speed - 1e-9:
        count["in a period with a lower free speed"] += 1
        kilometers["in a period with a lower free speed"] += length / 1000
    if average - network_speed * 3.6 > 1:
        count["above the free speed of the network: " + label] += 1
    if average - run_speed * 3.6 > 1:
        count["above the free speed of the run: " + label] += 1
print(json.dumps({
    "links_with_speed_changes": len(changes), "links_with_turn_lanes": len(lanes),
    "links_raised_at_any_time": sum(any(v > links[k][1] + 1e-9 for _, v in p) for k, p in changes.items()),
    "drives": dict(sorted(count.items())), "vehicle_km_sample": {k: round(v, 2) for k, v in sorted(kilometers.items())},
}, indent=1))
