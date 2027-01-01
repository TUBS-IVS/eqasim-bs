"""Copy a prepared population with a travel time on every lift that has none (issue #930), for the quick choice passes.

Usage: python complete_leg_times.py POPULATION_IN POPULATION_OUT

After the initial mode choice the preparation turns some walks and rides of tours with fixed modes into lifts (``liftedFrom``,
``braunschweig.matsim.simulation.frozen_pt_walk_lift``) without a route and a travel time. The traffic simulation routes them
before it starts. A further standalone mode choice does not, and the household coordinator then cannot add up the day.
The travel time is the time from the departure to the start of the next activity, at least 0, which the preparation writes
in the same line. Nothing else changes.
"""
import gzip
import re
import sys

LIFT = re.compile(r'(<leg mode="[^"]+" dep_time="([^"]+)")(>.*name="liftedFrom".*</leg><activity [^>]*start_time="([^"]+)")')


def seconds(text):
    hours, minutes, rest = text.split(":")
    return 3600 * int(hours) + 60 * int(minutes) + int(float(rest))


def with_time(match):
    duration = max(0, seconds(match.group(4)) - seconds(match.group(2)))
    return f'{match.group(1)} trav_time="{duration // 3600:02d}:{duration // 60 % 60:02d}:{duration % 60:02d}"{match.group(3)}'


lifts, completed = 0, 0
with gzip.open(sys.argv[1], "rt", encoding="utf-8") as reader, gzip.open(sys.argv[2], "wt", encoding="utf-8") as writer:
    for line in reader:
        lifts += 'name="liftedFrom"' in line
        line, count = LIFT.subn(with_time, line)
        completed += count
        writer.write(line)
if completed != lifts:
    raise ValueError(f"travel time set on {completed} of {lifts} lifts")
print(f"travel time set on {completed} lifts")
