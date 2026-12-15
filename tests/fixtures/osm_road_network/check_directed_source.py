"""Verify source identity through the normal Osmosis and pt2matsim stages."""

import argparse
import gzip
import hashlib
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
from shapely.geometry import box

from braunschweig.matsim.scenario.osm_road_source import (
    DirectedIdentity,
    RestrictionMember,
    iter_link_sources,
    read_osm_source,
)
from data.osm import cleaned
from matsim.scenario.supply import osm
from run_off import CRS, LINK_MODES, FixtureContext


FIXTURE = Path(__file__).with_name("ordered_source.osm.xml")


def verify(root, pt2matsim_jar, java, osmosis, eqasim_source_path):
    raw = root / "raw"
    raw.mkdir(parents=True)
    shutil.copyfile(FIXTURE, raw / FIXTURE.name)
    runtime = root / "runtime"
    jar_path = runtime / "pt2matsim" / "target" / "pt2matsim-22.3-shaded.jar"
    jar_path.parent.mkdir(parents=True)
    shutil.copyfile(pt2matsim_jar, jar_path)
    area = gpd.GeoDataFrame(geometry=[box(10.499, 52.299, 10.502, 52.3005)], crs="EPSG:4326")
    inputs = {
        "data.osm.osmosis": (None, None),
        "data.spatial.municipalities": (None, area),
        "matsim.runtime.git": (None, None),
        "matsim.runtime.java": (None, None),
        "matsim.runtime.maven": (None, None),
        "matsim.runtime.pt2matsim": (runtime, None),
        "data.spatial.iris": (None, SimpleNamespace(crs=CRS)),
    }

    clip_path = root / "clip"
    clip = FixtureContext(clip_path, inputs, java)
    clip.options.update(data_path=str(root), osm_path="raw", osmosis_binary=osmosis)
    cleaned.configure(clip)
    osm_file = clip_path / cleaned.execute(clip)
    inputs["data.osm.cleaned"] = (clip_path, osm_file.name)

    networks = {}
    for label, enabled in (("legacy", False), ("captured", True)):
        network_path = root / label
        converter = FixtureContext(network_path, inputs, java)
        converter.options.update({
            osm.CAR_MAX_FREESPEED_KEY: None,
            osm.OSM_ROAD_ENRICHMENT_KEY: enabled,
            "eqasim_source_path": eqasim_source_path,
        })
        osm.configure(converter)
        networks[label] = network_path / osm.execute(converter)

    source = read_osm_source(osm_file)
    assert set(source.ways) == {101, 102, 103, 105, 106}
    assert source.nodes[13].tags["traffic_signals:direction"] == "backward"
    assert source.ways[103].tags["bus"] == "yes"
    assert source.restrictions[202].missing_members == (RestrictionMember("way", 104, "to"),)
    assert [rule.relation_id for rule in source.complete_restrictions()] == [201]
    legacy = list(iter_link_sources(source, networks["legacy"], require_captured=False))
    assert [link.status for link in legacy if link.osm_way_id == 106] == ["ambiguous_segment"] * 2
    links = list(iter_link_sources(source, networks["captured"]))
    assert len(links) == 9 and all(link.match_method == "converter" for link in links)
    by_identity = {link.segment.identity: link.segment for link in links}
    assert by_identity[DirectedIdentity(101, 11, 13, "forward")].node_ids == (11, 12, 13)
    backward = by_identity[DirectedIdentity(101, 13, 11, "backward")]
    assert backward.node_ids == (13, 12, 11)
    assert backward.directional_tag("maxspeed") == "50"
    assert DirectedIdentity(101, 13, 14, "forward") in by_identity
    assert DirectedIdentity(102, 13, 15, "backward") in by_identity
    for direction, speed in (("forward", "30"), ("backward", "20")):
        assert by_identity[DirectedIdentity(106, 14, 14, direction)].directional_tag("maxspeed") == speed

    def normalized_network(path):
        xml = gzip.decompress(path.read_bytes())
        xml = b"".join(line for line in xml.splitlines(keepends=True)
                       if b'name="osm:way:startIndex"' not in line and b'name="osm:way:endIndex"' not in line)
        return LINK_MODES.sub(lambda match: match[1] + b",".join(sorted(match[2].split(b","))) + match[3], xml)

    assert normalized_network(networks["legacy"]) == normalized_network(networks["captured"])
    print(json.dumps({
        "links": [list(identity) for identity in sorted(by_identity)],
        "complete_restrictions": [201],
        "incomplete_restrictions": [202],
        "common_network_sha256": hashlib.sha256(normalized_network(networks["captured"])).hexdigest(),
        "decompressed_sha256": {
            label: hashlib.sha256(gzip.decompress(path.read_bytes())).hexdigest()
            for label, path in {"clip": osm_file, **networks}.items()
        },
    }, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New directory for all outputs")
    parser.add_argument("--pt2matsim-jar", type=Path, required=True)
    parser.add_argument("--eqasim-source-path", type=Path, required=True)
    parser.add_argument("--java", default="java")
    parser.add_argument("--osmosis", default="osmosis")
    args = parser.parse_args()
    verify(args.out.resolve(), args.pt2matsim_jar, args.java, args.osmosis, args.eqasim_source_path.resolve())
