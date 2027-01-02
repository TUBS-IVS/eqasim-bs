"""The emissions view of a run with the real road types: does a twin link change its road type? No Java, no table.

Usage: python view_with_real_road_types.py CODE MATSIM_OUTPUT NEW_VIEW_FOLDER
"""
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from braunschweig.emissions import road_types, view  # noqa: E402

tagger = road_types.RoadTypeTagger(frozenset({"car", "truck"}), "URB/Local/50", 0.0)
tagged = {}


def tag(link):
    tagged[link.link_id] = (link.attributes.get("osm:way:highway"), link.freespeed_meters_per_second * 3.6, tagger(link))
    return tagged[link.link_id][2]


report = view.build_emissions_view(Path(sys.argv[2]), Path(sys.argv[3]), view.EmissionsViewSettings(
    tables=dict.fromkeys(view.TABLE_KEYS, "not-read.csv"), lookup_behavior="not-read", consistency_check_level="not-read",
    computation_method="AverageSpeed", handle_high_average_speeds=False, coordinate_system="EPSG:25832"), tag)
changes = collections.Counter()
for twin, link in report.speed_period_links.items():
    (osm_class, before, road_type), (_, after, twin_type) = tagged[link], tagged[twin]
    changes[f"{osm_class} {before:.0f} -> {after:.0f} km/h: {road_type} -> {twin_type}"] += 1
print(json.dumps({"run_speeds": report.run_speeds, "twin_links": dict(changes.most_common())}, indent=1))
