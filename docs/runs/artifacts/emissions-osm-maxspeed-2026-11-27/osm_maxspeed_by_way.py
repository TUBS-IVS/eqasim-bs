"""Read the OSM speed tags of every way the model network was built from (issue #688, ADR-0209 A4).

pt2matsim sets a link's freespeed from the OSM ``maxspeed`` tag when it can parse one and from a
class default otherwise, and does not keep the tag. The network keeps ``osm:way:id`` on every link,
so the tag can be read back from the OSM extract the network was built from, without changing the
network. This script does that and answers two questions:

* how many links usable by the emitting network modes come from a way WITH a ``maxspeed`` tag, and
  of which kind the tag is;
* how the links whose freespeed equals the pt2matsim class default split by that kind (the exact
  version of the upper bound in ``class_default_freespeed.py`` of run manifest
  ``emissions-road-type-parity-2026-11-26``).

It writes a side table (one row per way id used by such a link, with the raw tag values) and a
JSON summary of counts. It OBSERVES tags; it does not interpret them. In particular it does not
turn an implicit code (``DE:urban``) or ``none`` into a speed: that would be a method decision.

Tag kinds (``maxspeed_kind``), decided on the raw value only:

* ``absent``            the way has no ``maxspeed`` tag;
* ``numeric_kmh``       digits only (OSM convention: km/h without a unit);
* ``numeric_other_unit`` a number followed by a unit (``30 mph``);
* ``none``              the literal ``none`` (no limit);
* ``implicit_code``     a country code and a zone name (``DE:urban``) or ``walk``;
* ``other``             anything else (``signals``, ``variable``, lists).

A way id of the network that the extract does not hold is counted as ``way_not_in_extract`` and
reported; it is never treated as ``absent``.

Standard library only. Reads only; refuses to overwrite its two output files.
"""
from __future__ import annotations

import argparse
import bz2
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import xml.etree.ElementTree as ElementTree
from collections import Counter, defaultdict
from pathlib import Path

OSM_HIGHWAY_ATTRIBUTE = "osm:way:highway"
OSM_WAY_ID_ATTRIBUTE = "osm:way:id"
#: A freespeed within this distance of a reference speed counts as equal (metres per second).
SPEED_TOLERANCE_METERS_PER_SECOND = 1e-6
#: OSM way tags copied to the side table, in column order.
SPEED_TAGS = (
    "maxspeed",
    "maxspeed:forward",
    "maxspeed:backward",
    "maxspeed:type",
    "source:maxspeed",
    "zone:maxspeed",
    "zone:traffic",
)
WAY_NOT_IN_EXTRACT = "way_not_in_extract"
NO_WAY_ID = "link_without_way_id"
NO_CLASS = "<none>"

_HEAD_ATTRIBUTE = re.compile(r'([\w:]+)="([^"]*)"')
_ATTRIBUTE_LINE = re.compile(r'<attribute name="([^"]+)"[^>]*>([^<]*)</attribute>')
_NUMERIC = re.compile(r"\d+(\.\d+)?")
_NUMERIC_WITH_UNIT = re.compile(r"\d+(\.\d+)?\s*[A-Za-z/]+")
_IMPLICIT_CODE = re.compile(r"[A-Za-z]{2}:[\w:.-]+")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def maxspeed_kind(value: str | None) -> str:
    """Kind of a raw ``maxspeed`` value; see the module docstring."""
    if value is None:
        return "absent"
    text = value.strip()
    if _NUMERIC.fullmatch(text):
        return "numeric_kmh"
    if _NUMERIC_WITH_UNIT.fullmatch(text):
        return "numeric_other_unit"
    if text == "none":
        return "none"
    if text == "walk" or _IMPLICIT_CODE.fullmatch(text):
        return "implicit_code"
    return "other"


def read_class_defaults(path: Path) -> dict[str, float]:
    """``highway`` class -> pt2matsim default freespeed in m/s (default times ``freespeedFactor``).

    Same reading as ``class_default_freespeed.py`` of run manifest
    ``emissions-road-type-parity-2026-11-26``; run artifacts are self-contained on purpose.
    """
    defaults: dict[str, float] = {}
    for parameter_set in ElementTree.parse(path).getroot().iter("parameterset"):
        if parameter_set.get("type") != "wayDefaultParams":
            continue
        values = {param.get("name"): param.get("value") for param in parameter_set.findall("param")}
        if values.get("osmKey") != "highway":
            continue
        osm_class = values["osmValue"]
        if osm_class in defaults:
            raise ValueError(f"{path}: highway class {osm_class!r} has two wayDefaultParams")
        defaults[osm_class] = float(values["freespeed"]) * float(values.get("freespeedFactor", "1.0"))
    if not defaults:
        raise ValueError(f"{path} holds no wayDefaultParams for highway classes")
    return defaults


def read_drivable_links(network: Path, modes: frozenset[str]) -> tuple[int, list[dict]]:
    """All links of ``network`` usable by ``modes``: way id, OSM class, freespeed, length."""
    links = 0
    drivable: list[dict] = []
    head: dict[str, str] | None = None
    attributes: dict[str, str] = {}
    with gzip.open(network, "rt", encoding="utf-8") as reader:
        for line in reader:
            if "<link " in line:
                head = dict(_HEAD_ATTRIBUTE.findall(line))
                attributes = {}
                links += 1
            if head is not None and "<attribute " in line:
                match = _ATTRIBUTE_LINE.search(line)
                if match and match.group(1) in (OSM_HIGHWAY_ATTRIBUTE, OSM_WAY_ID_ATTRIBUTE):
                    attributes[match.group(1)] = match.group(2)
            if head is not None and ("</link>" in line or line.rstrip().endswith("/>") and "<link " in line):
                if modes.intersection(head.get("modes", "").split(",")):
                    drivable.append({
                        "way_id": attributes.get(OSM_WAY_ID_ATTRIBUTE),
                        "osm_class": attributes.get(OSM_HIGHWAY_ATTRIBUTE) or NO_CLASS,
                        "freespeed": float(head["freespeed"]),
                        "length_km": float(head["length"]) / 1000.0,
                    })
                head = None
    if links == 0 or not drivable:
        raise ValueError(f"{network}: {links} links, {len(drivable)} usable by {sorted(modes)}")
    return links, drivable


def _open_osm(path: Path):
    name = path.name.lower()
    if name.endswith(".pbf"):
        raise ValueError(f"{path} is a PBF file; this script reads OSM XML (.osm, .osm.gz, .osm.bz2) only")
    if name.endswith(".gz"):
        return gzip.open(path, "rb")
    if name.endswith(".bz2"):
        return bz2.open(path, "rb")
    return path.open("rb")


def read_way_tags(osm: Path, wanted: frozenset[str]) -> tuple[int, dict[str, dict[str, str]]]:
    """Tags of every way in ``wanted``; also the number of ways the extract holds."""
    ways_in_extract = 0
    found: dict[str, dict[str, str]] = {}
    with _open_osm(osm) as handle:
        context = ElementTree.iterparse(handle, events=("start", "end"))
        _, root = next(context)
        for event, element in context:
            if event != "end" or element.tag not in ("node", "way", "relation"):
                continue
            if element.tag == "way":
                ways_in_extract += 1
                way_id = element.get("id")
                if way_id in wanted:
                    if way_id in found:
                        raise ValueError(f"{osm}: way {way_id} occurs twice")
                    found[way_id] = {tag.get("k"): tag.get("v") for tag in element.findall("tag")}
            # Drop the finished element so memory stays flat on a multi-GB extract.
            root.clear()
    if ways_in_extract == 0:
        raise ValueError(f"{osm} holds no way")
    return ways_in_extract, found


def _new_cell() -> dict:
    return {"links": 0, "length_km": 0.0}


def _rounded(cells: dict[str, dict]) -> dict[str, dict]:
    return {key: {"links": cell["links"], "length_km": round(cell["length_km"], 3)} for key, cell in sorted(cells.items())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--network", type=Path, required=True, help="output_network.xml.gz of the run archive")
    parser.add_argument("--osm", type=Path, required=True, help="OSM XML extract the network was built from")
    parser.add_argument("--osm-config", type=Path, required=True,
                        help="pt2matsim converter config.xml of the network stage (class defaults)")
    parser.add_argument("--out", type=Path, required=True, help="JSON summary (counts only)")
    parser.add_argument("--out-table", type=Path, required=True, help="side table, gzip CSV, one row per way id")
    parser.add_argument("--emitting-network-modes", default="car,truck")
    args = parser.parse_args(argv)
    for path in (args.network, args.osm, args.osm_config):
        if not path.is_file():
            parser.error(f"input file not found: {path}")
    for path in (args.out, args.out_table):
        if path.exists():
            parser.error(f"refusing to overwrite {path}")
    if not args.out_table.name.endswith(".csv.gz"):
        parser.error("--out-table must end with .csv.gz")
    modes = frozenset(mode for mode in args.emitting_network_modes.split(",") if mode)

    defaults = read_class_defaults(args.osm_config)
    links, drivable = read_drivable_links(args.network, modes)
    wanted = frozenset(link["way_id"] for link in drivable if link["way_id"])
    print(f"[osm-maxspeed] network: {links} links, {len(drivable)} usable by {sorted(modes)}, "
          f"{len(wanted)} distinct way ids", flush=True)
    ways_in_extract, tags_by_way = read_way_tags(args.osm, wanted)
    print(f"[osm-maxspeed] extract: {ways_in_extract} ways, {len(tags_by_way)} of {len(wanted)} wanted ways found",
          flush=True)

    total_length_km = sum(link["length_km"] for link in drivable)
    by_kind: dict[str, dict] = defaultdict(_new_cell)
    by_class: dict[str, dict[str, dict]] = defaultdict(lambda: defaultdict(_new_cell))
    on_default_by_kind: dict[str, dict[str, dict]] = {
        "on_class_default": defaultdict(_new_cell), "not_on_class_default": defaultdict(_new_cell)}
    numeric_agreement: dict[str, dict] = defaultdict(_new_cell)
    class_mismatch: Counter[str] = Counter()
    links_per_way: Counter[str] = Counter()
    for link in drivable:
        way_id = link["way_id"]
        if not way_id:
            kind = NO_WAY_ID
            tags = None
        elif way_id not in tags_by_way:
            kind = WAY_NOT_IN_EXTRACT
            tags = None
        else:
            tags = tags_by_way[way_id]
            kind = maxspeed_kind(tags.get("maxspeed"))
            links_per_way[way_id] += 1
            if (tags.get("highway") or NO_CLASS) != link["osm_class"]:
                class_mismatch[f"{link['osm_class']} (network) vs {tags.get('highway') or NO_CLASS} (extract)"] += 1
        for cell in (by_kind[kind], by_class[link["osm_class"]][kind]):
            cell["links"] += 1
            cell["length_km"] += link["length_km"]
        default = defaults.get(link["osm_class"])
        on_default = default is not None and abs(link["freespeed"] - default) <= SPEED_TOLERANCE_METERS_PER_SECOND
        cell = on_default_by_kind["on_class_default" if on_default else "not_on_class_default"][kind]
        cell["links"] += 1
        cell["length_km"] += link["length_km"]
        if kind == "numeric_kmh":
            tag_speed = float(tags["maxspeed"].strip()) / 3.6
            if abs(link["freespeed"] - tag_speed) <= SPEED_TOLERANCE_METERS_PER_SECOND:
                agreement = "freespeed_equals_tag"
            elif link["freespeed"] < tag_speed:
                agreement = "freespeed_below_tag"
            else:
                agreement = "freespeed_above_tag"
            cell = numeric_agreement[agreement]
            cell["links"] += 1
            cell["length_km"] += link["length_km"]

    missing = by_kind.get(WAY_NOT_IN_EXTRACT, _new_cell())["links"] + by_kind.get(NO_WAY_ID, _new_cell())["links"]
    print(f"[osm-maxspeed] tag read for {len(drivable) - missing} of {len(drivable)} usable links "
          f"({100.0 * (len(drivable) - missing) / len(drivable):.2f}%), not read for {missing} "
          f"({100.0 * missing / len(drivable):.2f}%)", flush=True)

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    columns = ["osm_way_id", "highway", "maxspeed_kind", *[tag.replace(":", "_") for tag in SPEED_TAGS],
               "usable_links"]
    writer.writerow(columns)
    for way_id in sorted(links_per_way, key=int):
        tags = tags_by_way[way_id]
        writer.writerow([way_id, tags.get("highway", ""), maxspeed_kind(tags.get("maxspeed")),
                         *[tags.get(tag, "") for tag in SPEED_TAGS], links_per_way[way_id]])
    with args.out_table.open("wb") as raw:
        # Fixed header timestamp and no file name: identical inputs give a byte-identical table.
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped:
            zipped.write(buffer.getvalue().encode("utf-8"))

    result = {
        "question": "which OSM maxspeed tag do the ways behind the usable network links carry",
        "inputs": {
            "network": {"path": str(args.network), "sha256": sha256_of(args.network)},
            "osm": {"path": str(args.osm), "sha256": sha256_of(args.osm)},
            "osm_config": {"path": str(args.osm_config), "sha256": sha256_of(args.osm_config)},
            "emitting_network_modes": sorted(modes),
            "speed_tolerance_meters_per_second": SPEED_TOLERANCE_METERS_PER_SECOND,
        },
        "note": "raw tag values are classified, never interpreted as a speed; see the script docstring",
        "links": links,
        "usable_links": len(drivable),
        "usable_length_km": round(total_length_km, 3),
        "distinct_way_ids_of_usable_links": len(wanted),
        "ways_in_extract": ways_in_extract,
        "wanted_ways_found_in_extract": len(tags_by_way),
        "usable_links_without_tag_reading": missing,
        "usable_links_by_maxspeed_kind": _rounded(by_kind),
        "usable_links_by_class_default_and_maxspeed_kind": {
            key: _rounded(cells) for key, cells in on_default_by_kind.items()},
        "numeric_kmh_tag_against_freespeed": _rounded(numeric_agreement),
        "usable_links_by_osm_class_and_maxspeed_kind": {
            name: _rounded(cells) for name, cells in sorted(by_class.items())},
        "highway_class_differs_between_network_and_extract": dict(sorted(class_mismatch.items())),
        "side_table": {"path": str(args.out_table), "sha256": sha256_of(args.out_table),
                       "rows": len(links_per_way), "columns": columns},
    }
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for kind, cell in sorted(by_kind.items()):
        print(f"[osm-maxspeed] {kind}: {cell['links']} of {len(drivable)} usable links "
              f"({100.0 * cell['links'] / len(drivable):.1f}%), "
              f"{100.0 * cell['length_km'] / total_length_km:.1f}% of length")
    return 0


if __name__ == "__main__":
    sys.exit(main())
