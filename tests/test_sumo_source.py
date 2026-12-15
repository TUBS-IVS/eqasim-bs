"""Directed SUMO provenance must survive a junction join and MATSim renumbering."""

import gzip
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from braunschweig.matsim.scenario import osm_road_runtime as runtime
from braunschweig.matsim.scenario import sumo_source
from braunschweig.matsim.scenario.osm_road_source import iter_link_sources, read_osm_source


FIXTURE = Path(__file__).parent / "fixtures" / "osm_road_network" / "ordered_source.osm.xml"


def _inputs(tmp_path, edges, osm=FIXTURE.read_bytes()):
    paths = dict(osm_path=tmp_path / "roads.osm.gz", sumo_path=tmp_path / "sumo.net.xml",
                 network_path=tmp_path / "native.xml.gz", output_path=tmp_path / "annotated.xml.gz")
    paths["osm_path"].write_bytes(gzip.compress(osm))
    paths["sumo_path"].write_text(f'<net><type id="limited" disallow="bus"/>{edges}</net>', encoding="utf-8")
    network = ET.Element("network")
    nodes = ET.SubElement(network, "nodes")
    links = ET.SubElement(network, "links")
    for edge in reversed(ET.parse(paths["sumo_path"]).findall("edge")):
        for endpoint in ("from", "to"):
            if nodes.find(f"node[@id='{edge.get(endpoint)}']") is None:
                ET.SubElement(nodes, "node", id=edge.get(endpoint))
        link = ET.SubElement(links, "link", {key: edge.attrib[key] for key in ("id", "from", "to")},
                             length="100", modes="car")
        attrs = ET.SubElement(link, "attributes")
        ET.SubElement(attrs, "attribute", name="disallowedNextLinks").text = '{"car":[["105"]]}'
    paths["network_path"].write_bytes(gzip.compress(ET.tostring(network)))
    return paths


def _annotate(paths):
    report = sumo_source.annotate(**paths)
    json.dumps(report)
    network = ET.fromstring(gzip.decompress(paths["output_path"].read_bytes()))
    source = read_osm_source(paths["osm_path"])
    bindings = {r.link_id: r for r in iter_link_sources(source, paths["output_path"])}
    return report, network, bindings


def test_joined_split_loop_and_reverse_oneway_rebind_by_original_positions(tmp_path):
    # SUMO joins nodes 13 and 14. Both halves of loop 106 now share routing endpoints.
    paths = _inputs(tmp_path, """
        <edge id="101#0" from="11" to="cluster" type="limited">
            <lane><param key="origId" value="101"/></lane><param key="origTo" value="13"/>
        </edge>
        <edge id="-102" from="cluster" to="15" disallow="bus">
            <lane allow="passenger"/><lane allow="bus bicycle"/>
            <param key="origId" value="102"/><param key="origFrom" value="13"/>
        </edge>
        <edge id="106#0" from="cluster" to="20" type="limited" allow="bus">
            <lane/><param key="origId" value="106"/><param key="origFrom" value="14"/>
        </edge>
        <edge id="-106#1" from="cluster" to="20" allow="bus">
            <lane disallow="bus"/><param key="origId" value="106"/><param key="origFrom" value="14"/>
        </edge>
        <junction id="cluster"><param key="origId" value="13 14"/></junction>
    """)
    report, network, records = _annotate(paths)
    assert report["counts"]["resolved_links"] == report["counts"]["joined_links"] == 4
    assert report["shares"]["unresolved_links"] == 0
    assert records["101#0"].segment.node_ids == (11, 12, 13)
    assert records["101#0"].to_node == records["-102"].from_node == "cluster"
    assert records["-102"].segment.identity == (102, 13, 15, "backward")
    assert records["106#0"].segment.node_ids == (14, 19, 20)
    assert records["-106#1"].segment.node_ids == (14, 20)
    bus = {}
    for link in network.iter("link"):
        attrs = {a.get("name"): a for a in link.iter("attribute")}
        highway = attrs["osm:way:highway"]
        assert highway.get("class") == "java.lang.String"
        assert highway.text == records[link.get("id")].segment.way.tags["highway"]
        assert attrs["disallowedNextLinks"].text == '{"car":[["105"]]}'
        assert attrs["sumo:allowsBus"].get("class") == "java.lang.Boolean"
        bus[link.get("id")] = attrs["sumo:allowsBus"].text
        link.set("id", "new_" + link.get("id"))
    assert bus == {"101#0": "false", "-102": "true", "106#0": "true", "-106#1": "false"}

    converted = runtime.read_network_links(paths["output_path"])
    prepared = tmp_path / "prepared.xml"
    ET.ElementTree(network).write(prepared)
    actual = runtime.read_network_links(prepared)
    bound, missing = runtime.rebind_links(converted, actual)
    assert not missing and bound == {key: "new_" + key for key in records}
    assert actual["new_101#0"].to_node == "cluster"
    change = dict(source=dict(osm_way_id=101, start_osm_node=11, end_osm_node=13, start_index=0, end_index=2),
                  quantity="freespeed_ms", time_s=60, value=10)
    assert runtime.bind_speed_changes([change], runtime.index_source_links(converted), bound) == [
        ("new_101#0", 60, "freespeed_m_s", 10)
    ]


def test_do_not_guess_way_or_occurrence_from_edge_id_or_cluster_name(tmp_path):
    osm = FIXTURE.read_bytes().replace(b'<nd ref="11"/><nd ref="12"/>',
                                       b'<nd ref="11"/><nd ref="13"/><nd ref="11"/><nd ref="12"/>')
    paths = _inputs(tmp_path, """
        <edge id="101#0" from="11" to="13"><lane><param key="origId" value="101"/></lane></edge>
        <edge id="102" from="15" to="13"><lane/><param key="origId" value="102"/></edge>
        <edge id="103" from="15" to="16"><lane/></edge>
        <edge id="104" from="17" to="18"><lane><param key="origId" value="104"/></lane>
            <lane><param key="origId" value="103"/></lane></edge>
        <edge id="105" from="15" to="cluster_13_14"><lane/><param key="origId" value="105"/>
            <param key="origTo" value="14"/></edge>
        <junction id="cluster_13_14"><param key="origId" value="13 19"/></junction>
    """, osm)
    report, network, records = _annotate(paths)
    assert report["shares"]["unresolved_links"] == 1
    assert {key: r.status for key, r in records.items()} == {
        "101#0": "ambiguous_segment", "102": "direction_conflict", "103": "missing_orig_id",
        "104": "ambiguous_orig_id", "105": "endpoint_conflict",
    }
    assert records["101#0"].osm_way_id == 101
    assert records["104"].osm_way_id is None
    # Facility placement must exclude highway ramps, even if the lane direction is unresolved.
    assert network.findtext("./links/link[@id='102']/attributes/attribute[@name='osm:way:highway']") == "primary_link"
    assert network.find("./links/link[@id='104']/attributes/attribute[@name='osm:way:highway']") is None
    origins = network.findtext("./links/link[@id='104']/attributes/attribute[@name='sumo:origId']")
    assert set(origins.split()) == {"103", "104"}
    assert not any(r.segment for r in records.values())
    assert not runtime.index_source_links(runtime.read_network_links(paths["output_path"]))


def test_native_topology_mismatch_is_an_input_error(tmp_path):
    paths = _inputs(tmp_path, '<edge id="105" from="15" to="14"><lane/><param key="origId" value="105"/></edge>')
    paths["sumo_path"].write_text('<net><edge id="105" from="14" to="15"><lane/></edge></net>', encoding="utf-8")
    with pytest.raises(ValueError, match="105"):
        sumo_source.annotate(**paths)


def test_join_membership_requires_one_way_node_and_one_rebindable_link(tmp_path):
    paths = _inputs(tmp_path, """
        <edge id="105" from="15" to="joined"><lane/><param key="origId" value="105"/></edge>
        <edge id="101#0" from="11" to="joined"><lane/><param key="origId" value="101"/></edge>
        <edge id="103#0" from="15" to="16"><lane/><param key="origId" value="103"/></edge>
        <edge id="103#1" from="15" to="16"><lane/><param key="origId" value="103"/></edge>
        <junction id="joined"><param key="origId" value="13 14"/></junction>
    """)
    report, network, records = _annotate(paths)
    assert records["105"].segment.identity == (105, 15, 14, "forward")
    assert report["counts"]["junction_membership_links"] == 1
    assert report["shares"]["junction_membership_links"] == 0.25
    assert report["unresolved_reasons"] == {"ambiguous_endpoint": 1, "duplicate_segment": 2}
    assert all(records[key].segment is None for key in ("101#0", "103#0", "103#1"))
    # A missing original endpoint in a later network must not bind by link ID alone.
    attrs = network.find("./links/link[@id='105']/attributes")
    attrs.remove(attrs.find("attribute[@name='sumo:origTo']"))
    prepared = tmp_path / "prepared.xml"
    ET.ElementTree(network).write(prepared)
    converted = runtime.read_network_links(paths["output_path"])
    assert runtime.rebind_links(converted, runtime.read_network_links(prepared)) == ({}, {"105": "missing"})


@pytest.mark.parametrize("lane,allowed", [('allow="tram bus"', "true"), ('allow="bus"', "false")])
def test_shared_transit_track_retains_original_ends_and_lane_rights(tmp_path, lane, allowed):
    osm = FIXTURE.read_bytes().replace(b'k="highway" v="residential"', b'k="railway" v="tram"')
    paths = _inputs(tmp_path, f"""
        <edge id="105" type="railway.tram" from="joined" to="14">
            <lane {lane}/><param key="origId" value="105"/><param key="origFrom" value="15"/>
        </edge>
        <junction id="joined"><param key="origId" value="15 18"/></junction>
    """, osm)
    _, network, records = _annotate(paths)
    assert records["105"].status == "not_road"
    attrs = {a.get("name"): a.text for a in network.find("./links/link").iter("attribute")}
    assert attrs["sumo:origFrom"] == "15"
    assert attrs["sumo:allowsTram"] == allowed
    assert attrs["sumo:allowsBus"] == "true"
    assert "osm:way:startIndex" not in attrs
    assert "osm:way:highway" not in attrs
