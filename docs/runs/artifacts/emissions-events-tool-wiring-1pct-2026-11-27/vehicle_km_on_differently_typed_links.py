"""Vehicle-km on the links the two road-type rules type differently (issue #692).

eqasim's ``RunComputeEmissionsEvents`` types links by its own rule (no OSM class and every
``*_link`` class become ``unclassified``; an unknown class gets ``URB/Access/30``), the emissions
stages by the port of ``OsmHbefaMapping``. This script replays both on a network, collects the
links usable by the emitting network modes on which they differ, and counts which share of the
link entries and of the vehicle-km of a run's events falls on them.

Vehicle-km is the full link length per ``entered link`` event, as in ``vkm_by_type.py`` of run
manifest ``emissions-wiring-1pct-2026-11-26``. Counts are sample counts of the archive, never
expanded. No emission value is involved. The pre-rule is repeated here from
``events_tool_wiring.py`` on purpose (run artifacts are self-contained); the number of differing
links it finds is printed so that it can be compared with that driver's result.

Standard library plus the repository's ``braunschweig.emissions.road_types``. Reads only; refuses
to overwrite ``--out``.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

EQASIM_DEFAULT_ROAD_TYPE = "URB/Access/30"
OSM_HIGHWAY_ATTRIBUTE = "osm:way:highway"

_HEAD_ATTRIBUTE = re.compile(r'([\w:]+)="([^"]*)"')
_ATTRIBUTE_LINE = re.compile(r'<attribute name="([^"]+)"[^>]*>([^<]*)</attribute>')
_LINK_OF_EVENT = re.compile(r' link="([^"]*)"')


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def differing_links(network: Path, modes: frozenset[str], road_types_module) -> tuple[dict, dict, Counter, Counter]:
    """Length of every usable link, the differing ones with their OSM class, and counts per class."""
    length_km: dict[str, float] = {}
    differing: dict[str, str] = {}
    link_class_links: Counter[str] = Counter()
    transitions: Counter[str] = Counter()
    head = None
    osm_class = None
    with gzip.open(network, "rt", encoding="utf-8") as reader:
        for line in reader:
            if "<link " in line:
                head = dict(_HEAD_ATTRIBUTE.findall(line))
                osm_class = None
            if head is not None and OSM_HIGHWAY_ATTRIBUTE in line:
                match = _ATTRIBUTE_LINE.search(line)
                if match and match.group(1) == OSM_HIGHWAY_ATTRIBUTE:
                    osm_class = match.group(2)
            if head is not None and ("</link>" in line or line.rstrip().endswith("/>") and "<link " in line):
                if modes.intersection(head.get("modes", "").split(",")):
                    speed = float(head["freespeed"])
                    length_km[head["id"]] = float(head["length"]) / 1000.0
                    # Pre-rule of RunComputeEmissionsEvents (eqasim-java-bs ae6a10a), in its order.
                    tool_class = osm_class if osm_class and osm_class.strip() else "unclassified"
                    if "_link" in tool_class:
                        tool_class = "unclassified"
                        link_class_links[osm_class] += 1
                    if tool_class == "living_street":
                        tool_class = "living"
                    try:
                        tool_type, _ = road_types_module.osm_hbefa_road_type(tool_class, speed)
                    except road_types_module.UnmappedRoadClass:
                        tool_type = EQASIM_DEFAULT_ROAD_TYPE
                    try:
                        port_type, _ = road_types_module.osm_hbefa_road_type(osm_class or "", speed)
                    except road_types_module.UnmappedRoadClass:
                        port_type = "<port: unmapped class>"
                    if tool_type != port_type:
                        differing[head["id"]] = osm_class or "<none>"
                        transitions[f"{port_type} -> {tool_type}"] += 1
                head = None
    return length_km, differing, link_class_links, transitions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, required=True, help="tree that holds the braunschweig package")
    parser.add_argument("--network", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--emitting-network-modes", default="car,truck")
    args = parser.parse_args(argv)
    for path in (args.network, args.events):
        if not path.is_file():
            parser.error(f"input file not found: {path}")
    if args.out.exists():
        parser.error(f"refusing to overwrite {args.out}")
    sys.path.insert(0, str(args.repo))
    from braunschweig.emissions import road_types as road_types_module  # noqa: E402

    modes = frozenset(mode for mode in args.emitting_network_modes.split(",") if mode)
    length_km, differing, link_class_links, transitions = differing_links(args.network, modes, road_types_module)
    differing_by_class = Counter(differing.values())
    print(f"[differing-links] {len(differing)} of {len(length_km)} usable links typed differently "
          f"({sum(link_class_links.values())} *_link links)", flush=True)

    entries = entries_differing = entries_off_usable = 0
    km = km_differing = 0.0
    km_by_class: Counter[str] = Counter()
    with gzip.open(args.events, "rt", encoding="utf-8") as reader:
        for line in reader:
            if 'type="entered link"' not in line:
                continue
            link_id = _LINK_OF_EVENT.search(line).group(1)
            length = length_km.get(link_id)
            if length is None:
                entries_off_usable += 1
                continue
            entries += 1
            km += length
            osm_class = differing.get(link_id)
            if osm_class is not None:
                entries_differing += 1
                km_differing += length
                km_by_class[osm_class] += length
    if entries == 0:
        raise ValueError(f"{args.events} holds no link entry on a usable link")

    result = {
        "question": "which share of the link entries and vehicle-km is on links the two road-type rules type differently",
        "inputs": {
            "network": {"path": str(args.network), "sha256": sha256_of(args.network)},
            "events": {"path": str(args.events), "bytes": args.events.stat().st_size},
            "road_types_module_sha256": sha256_of(Path(road_types_module.__file__)),
            "emitting_network_modes": sorted(modes),
        },
        "note": "sample counts of the archive, not expanded; vehicle-km = full link length per entered-link event",
        "usable_links": len(length_km),
        "usable_link_length_km": round(sum(length_km.values()), 3),
        "link_class_links_by_osm_class": dict(sorted(link_class_links.items())),
        "differently_typed_links": len(differing),
        "differently_typed_link_length_km": round(sum(length_km[link] for link in differing), 3),
        "differently_typed_links_by_osm_class": dict(sorted(differing_by_class.items())),
        "road_type_port_to_tool": dict(sorted(transitions.items())),
        "link_entries_on_usable_links": entries,
        "link_entries_on_other_links": entries_off_usable,
        "link_entries_on_differently_typed_links": entries_differing,
        "share_of_link_entries_on_differently_typed_links": round(entries_differing / entries, 6),
        "vehicle_km_sample": round(km, 3),
        "vehicle_km_sample_on_differently_typed_links": round(km_differing, 3),
        "share_of_vehicle_km_on_differently_typed_links": round(km_differing / km, 6),
        "vehicle_km_sample_on_differently_typed_links_by_osm_class": {
            name: round(value, 3) for name, value in sorted(km_by_class.items())},
    }
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[differing-links] {entries_differing} of {entries} link entries "
          f"({100.0 * entries_differing / entries:.2f}%), {100.0 * km_differing / km:.2f}% of vehicle-km")
    return 0


if __name__ == "__main__":
    sys.exit(main())
