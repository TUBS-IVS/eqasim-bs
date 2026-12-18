"""Trip history, collapsed intermediate ways and exceptions in OSM turn rules."""

import gzip
import json
from xml.etree import ElementTree as ET

import pytest

from braunschweig.matsim.scenario import sumo_roads
from tests.test_sumo_roads import _inputs, _read, _write


def _rule(paths, kind, members, exceptions=None):
    osm = _read(paths["osm_path"])
    rule = ET.SubElement(osm, "relation", id="107")
    ET.SubElement(rule, "tag", k="restriction", v=kind)
    ET.SubElement(rule, "tag", k="type", v="restriction")
    if exceptions is not None:
        ET.SubElement(rule, "tag", k="except", v=exceptions)
    for role, element, ref in members:
        ET.SubElement(rule, "member", role=role, type=element, ref=str(ref))
    _write(paths["osm_path"], osm)


def _check(paths):
    data = sumo_roads.prepare(**paths)
    bans = {}
    for link in _read(paths["output_path"]).iter("link"):
        text = link.findtext("attributes/attribute[@name='disallowedNextLinks']")
        if text:
            bans[link.get("id")] = json.loads(text)
    return bans, data


def test_via_way_requires_prior_approach_and_checks_access_on_each_leg(tmp_path):
    paths = _inputs(tmp_path)
    _rule(paths, "no_straight_on", [("from", "way", 10), ("via", "way", 11), ("to", "way", 12)], "bicycle;psv")
    bans, report = _check(paths)
    assert bans == {"10": {"car": [["-11", "12"]], "car_passenger": [["-11", "12"]]}}
    assert report["turn_relations"]["107"] == "matched_via_way"


@pytest.mark.parametrize("bypass", [None, "parallel", "reverse", "conditional", "detour"])
def test_contracted_via_way_must_be_the_only_internal_route(tmp_path, bypass):
    paths = _inputs(tmp_path)
    # SUMO has removed the short way 11 entirely. The proven endpoints
    # of 10 and 13 are inside a single routing junction.
    network = _read(paths["network_path"])
    for link_id, side, node in (("10", "to", "2"), ("13", "from", "3")):
        link = network.find(f"links/link[@id='{link_id}']")
        link.set(side, "cluster_2_3")
        ET.SubElement(link.find("attributes"), "attribute", name="sumo:orig" + side.title()).text = node
    ET.SubElement(network.find("nodes"), "node", id="cluster_2_3")
    network.find("links").remove(network.find("links/link[@id='-11']"))
    _write(paths["network_path"], network)
    features = gzip.decompress(paths["features_path"].read_bytes()).splitlines(keepends=True)
    paths["features_path"].write_bytes(gzip.compress(b"".join(row for row in features if not row.startswith(b"-11,"))))
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path).getroot()
    for element in list(net):
        if "-11" in element.attrib.values():
            net.remove(element)
    junction = ET.SubElement(net, "junction", id="cluster_2_3")
    ET.SubElement(junction, "param", key="origId", value="2 3 7" if bypass == "detour" else "2 3")
    ET.ElementTree(net).write(path)
    if bypass is not None:
        osm = _read(paths["osm_path"])
        for i, (start, end) in enumerate([(2, 7), (7, 3)] if bypass == "detour" else [(2, 3)]):
            way = ET.SubElement(osm, "way", id=str(70 + i))
            ET.SubElement(way, "nd", ref=str(start))
            ET.SubElement(way, "nd", ref=str(end))
            ET.SubElement(way, "tag", k="highway", v="primary")
            ET.SubElement(way, "tag", k="oneway", v="-1" if bypass == "reverse" else "yes")
            if bypass == "conditional":
                ET.SubElement(way, "tag", k="oneway:conditional", v="-1 @ (08:00-10:00)")
        _write(paths["osm_path"], osm)
    _rule(paths, "no_right_turn", [("from", "way", 10), ("via", "way", 11), ("to", "way", 13)])
    bans, report = _check(paths)
    if bypass in {"parallel", "detour", "conditional"}:
        assert not bans
        expected = "uncertain_internal_direction" if bypass == "conditional" else "alternative_internal_path"
        assert report["turn_relations"]["107"] == expected
        return
    assert bans == {"10": {mode: [["13"]] for mode in ("car", "car_passenger", "truck")}}
    assert report["turn_relations"]["107"] == "matched_contracted_via_way"


@pytest.mark.parametrize("exception", ["bicycle", "psv", "psv;taxi"])
def test_exceptions_for_other_modes_keep_proven_car_and_truck_bans(tmp_path, exception):
    paths = _inputs(tmp_path)
    _rule(paths, "no_right_turn", [("from", "way", 11), ("via", "node", 3), ("to", "way", 13)], exception)
    bans, report = _check(paths)
    assert bans == {"-11": {mode: [["13"]] for mode in ("car", "car_passenger", "truck")}}
    assert len(report["turn_relations"]) == 1


def test_no_entry_applies_only_to_the_listed_approaches(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    osm.find("way[@id='10']/nd[2]").set("ref", "3")
    _write(paths["osm_path"], osm)
    network = _read(paths["network_path"])
    network.find("links/link[@id='10']").set("to", "3")
    _write(paths["network_path"], network)
    _rule(paths, "no_entry", [("from", "way", 11), ("from", "way", 10), ("via", "node", 3),
                              ("to", "way", 13)], "bicycle")
    bans, report = _check(paths)
    assert bans == {key: {mode: [["13"]] for mode in ("car", "car_passenger", "truck")}
                    for key in ("-11", "10")}
    assert report["turn_relations"]["107"] == "matched_no_entry"


def test_missing_relation_member_is_audited_without_inventing_a_turn(tmp_path):
    paths = _inputs(tmp_path)
    _rule(paths, "no_straight_on", [("from", "way", 10), ("via", "way", 44), ("to", "way", 12)])
    bans, report = _check(paths)
    assert bans == {}
    assert report["turn_relations"] == {"107": "incomplete_relation"}
    assert report["counts"]["osm_turn_relations_unsupported"] == 1


def test_disconnected_via_way_does_not_create_a_direct_prohibition(tmp_path):
    paths = _inputs(tmp_path)
    _rule(paths, "no_right_turn", [("from", "way", 10), ("via", "way", 11), ("to", "way", 13)])
    network = _read(paths["network_path"])
    ET.SubElement(network.find("nodes"), "node", id="cluster_3_7")
    link = network.find("links/link[@id='13']")
    link.set("from", "cluster_3_7")
    ET.SubElement(link.find("attributes"), "attribute", name="sumo:origFrom").text = "3"
    _write(paths["network_path"], network)
    bans, report = _check(paths)
    assert bans == {}
    assert report["turn_relations"]["107"] == "unresolved_via_sequence"


def test_motor_exemption_is_preserved_instead_of_applying_a_general_truck_ban(tmp_path):
    paths = _inputs(tmp_path)
    _rule(paths, "no_right_turn", [("from", "way", 11), ("via", "node", 3), ("to", "way", 13)], "psv;hgv")
    bans, report = _check(paths)
    assert bans == {}
    assert report["turn_relations"]["107"] == "conditional_or_mode_specific"
