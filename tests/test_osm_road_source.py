import gzip
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from braunschweig.matsim.scenario.osm_road_source import (
    DirectedIdentity,
    RestrictionMember,
    iter_link_sources,
    read_osm_source,
)
from matsim.scenario.supply import osm as osm_stage


FIXTURE = Path(__file__).parent / "fixtures" / "osm_road_network" / "ordered_source.osm.xml"


def _network(path, nodes, links, positions=None):
    root = ET.Element("network")
    node_list = ET.SubElement(root, "nodes")
    for node in nodes:
        ET.SubElement(node_list, "node", id=str(node))
    link_list = ET.SubElement(root, "links")
    for link_id, start, end, way_id in links:
        link = ET.SubElement(link_list, "link", {"id": link_id, "from": str(start), "to": str(end)})
        if way_id is not None:
            attributes = ET.SubElement(link, "attributes")
            ET.SubElement(attributes, "attribute", name="osm:way:id").text = str(way_id)
            for name, value in (positions or {}).get(link_id, {}).items():
                ET.SubElement(attributes, "attribute", name=f"osm:way:{name}").text = str(value)
    with gzip.open(path, "wb") as stream:
        ET.ElementTree(root).write(stream)
    return path


def test_directed_associations_survive_link_renumbering(tmp_path):
    source = read_osm_source(FIXTURE)
    links = [
        ("a", 11, 13, 101),
        ("b", 13, 11, 101),
        ("c", 13, 14, 101),
        ("d", 13, 15, 102),
    ]
    network = _network(tmp_path / "converter.xml.gz", [11, 13, 14, 15], links)
    renumbered = _network(
        tmp_path / "renumbered.xml.gz", [11, 13, 14, 15],
        [(str(index + 900), *link[1:]) for index, link in enumerate(reversed(links))],
    )
    records = list(iter_link_sources(source, network, require_captured=False))
    assert [record.status for record in records] == ["resolved"] * 4
    segments = [record.segment for record in records]
    reversed_records = reversed(list(iter_link_sources(source, renumbered, require_captured=False)))
    assert segments == [record.segment for record in reversed_records]
    assert [segment.identity for segment in segments] == [
        DirectedIdentity(101, 11, 13, "forward"),
        DirectedIdentity(101, 13, 11, "backward"),
        DirectedIdentity(101, 13, 14, "forward"),
        DirectedIdentity(102, 13, 15, "backward"),
    ]
    assert segments[0].node_ids == (11, 12, 13)
    assert segments[1].node_ids == (13, 12, 11)
    assert segments[1].directional_tag("maxspeed") == "50"
    assert source.nodes[13].tags["traffic_signals:direction"] == "backward"
    assert source.ways[103].tags["bus"] == "yes"


def test_repeated_nodes_and_unresolved_provenance_are_explicit(tmp_path):
    osm = tmp_path / "repeats.xml"
    raw = FIXTURE.read_text(encoding="utf-8").replace(
        '<nd ref="11"/><nd ref="12"/><nd ref="13"/><nd ref="14"/>',
        '<nd ref="11"/><nd ref="11"/><nd ref="12"/><nd ref="13"/>'
        '<nd ref="11"/><nd ref="13"/><nd ref="14"/>',
    )
    osm.write_text(raw, encoding="utf-8")
    network = _network(tmp_path / "converter.xml.gz", [11, 13, 14, 15], [
        ("ambiguous", 11, 13, 101),
        ("split", 13, 14, 101),
        ("skips_junction", 11, 14, 101),
        ("wrong_direction", 15, 13, 102),
        ("missing_way", 11, 13, 999),
        ("no_way_attribute", 11, 13, None),
        ("no_osm_node", "synthetic", 13, 101),
    ])
    records = {
        record.link_id: record for record in iter_link_sources(read_osm_source(osm), network, require_captured=False)
    }
    assert records["ambiguous"].status == "ambiguous_segment"
    assert records["ambiguous"].segment is None
    assert [(candidate.start_index, candidate.end_index)
            for candidate in records["ambiguous"].candidates] == [(0, 3), (4, 3), (4, 5)]
    assert records["split"].segment.node_ids == (13, 14)
    assert records["skips_junction"].status == "no_segment"
    assert records["wrong_direction"].status == "direction_conflict"
    assert records["missing_way"].status == "missing_way"
    assert records["no_way_attribute"].status == "missing_way_id"
    assert records["no_osm_node"].status == "missing_endpoint"


def test_converter_positions_distinguish_same_endpoint_loop_directions(tmp_path):
    source = read_osm_source(FIXTURE)
    network = _network(tmp_path / "captured.xml.gz", [14], [
        ("arbitrary-first", 14, 14, 106),
        ("arbitrary-second", 14, 14, 106),
        ("incomplete", 14, 14, 106),
        ("missing", 14, 14, 106),
    ], positions={
        "arbitrary-first": {"startIndex": 3, "endIndex": 0},
        "arbitrary-second": {"startIndex": 0, "endIndex": 3},
        "incomplete": {"startIndex": 0},
    })
    backward, forward, incomplete, missing = iter_link_sources(source, network)
    assert backward.match_method == forward.match_method == "converter"
    assert backward.segment.node_ids == (14, 20, 19, 14)
    assert forward.segment.node_ids == (14, 19, 20, 14)
    assert backward.segment.directional_tag("maxspeed") == "20"
    assert forward.segment.directional_tag("maxspeed") == "30"
    assert incomplete.status == "invalid_source_positions"
    assert missing.status == "missing_source_positions"


def test_gzip_clip_with_missing_restriction_member_cannot_supply_a_rule(tmp_path):
    # Osmosis keeps the reference to an outside member when clipIncompleteEntities is false.
    root = ET.parse(FIXTURE).getroot()
    root.remove(root.find("way[@id='104']"))
    clipped = tmp_path / "output.osm.gz"
    with gzip.open(clipped, "wb") as stream:
        ET.ElementTree(root).write(stream)

    source = read_osm_source(clipped)
    assert source.restrictions[201].is_complete
    assert source.restrictions[202].missing_members == (RestrictionMember("way", 104, "to"),)
    assert source.restrictions[202].members == (
        RestrictionMember("way", 101, "from"),
        RestrictionMember("node", 13, "via"),
        RestrictionMember("way", 104, "to"),
    )
    assert not source.restrictions[202].is_complete
    assert [restriction.relation_id for restriction in source.complete_restrictions()] == [201]


def test_via_ways_keep_member_order_and_missing_roles_are_incomplete(tmp_path):
    root = ET.parse(FIXTURE).getroot()
    relation = root.find("relation[@id='201']")
    relation.remove(relation.find("member[@role='via']"))
    relation.remove(relation.find("member[@role='to']"))
    relation.insert(1, ET.Element("member", type="way", ref="102", role="via"))
    relation.insert(2, ET.Element("member", type="way", ref="105", role="via"))
    relation.insert(3, ET.Element("member", type="way", ref="103", role="to"))
    root.find("relation[@id='202']").remove(root.find("relation[@id='202']/member[@role='to']"))
    osm = tmp_path / "via_ways.osm"
    ET.ElementTree(root).write(osm)

    source = read_osm_source(osm)
    complete, = source.complete_restrictions()
    assert complete.relation_id == 201
    assert [member.ref for member in complete.members if member.role == "via"] == [102, 105]
    assert not source.restrictions[202].is_complete


def test_directed_converter_source_invalidates_only_the_enabled_path(tmp_path):
    settings = {osm_stage.OSM_ROAD_ENRICHMENT_KEY: False, "eqasim_source_path": tmp_path,
                "road_network_builder": "pt2matsim"}
    context = SimpleNamespace(config=settings.__getitem__)
    disabled = osm_stage.validate(context)
    settings[osm_stage.OSM_ROAD_ENRICHMENT_KEY] = True
    with pytest.raises(RuntimeError, match="converter source not found"):
        osm_stage.validate(context)

    java = tmp_path / "tools" / "pt2matsim" / "DirectedOsmNetworkConverter.java"
    java.parent.mkdir(parents=True)
    java.write_text("// first version\n", encoding="utf-8")
    first = osm_stage.validate(context)
    java.write_text("// edited version\n", encoding="utf-8")
    assert osm_stage.validate(context)["directed_converter"] != first["directed_converter"]
    settings[osm_stage.OSM_ROAD_ENRICHMENT_KEY] = False
    assert osm_stage.validate(context) == disabled
