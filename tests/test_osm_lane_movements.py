"""Movement derivation on a branching road approach."""

import gzip
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import osm_lane_movements as movements
from braunschweig.matsim.scenario.osm_road_attributes import enrich_network
from braunschweig.matsim.scenario.osm_road_source import read_osm_source


def test_shared_arrow_reaches_both_connected_successors():
    # Travel north. The order of network entries differs from the lane order.
    angles = {"east": -90.0, "north": 0.0, "west": 90.0}
    assert movements.match_lane_arrows("left|through;right", angles) == (
        ("west",), ("north", "east"),
    )


@pytest.mark.parametrize(("markings", "angles", "reason"), [
    ("none|right", {"north": 0, "east": -90}, "unmarked_lane"),
    ("through|right", {"north": 0, "east": -81, "second": -94}, "ambiguous_successor"),
    ("left|through|through;right", {"north": 0, "east": -90}, "missing_successor"),
    ("through|right", {"north": 0, "west": 90, "east": -90}, "uncovered_successor"),
])
def test_insufficient_evidence_retains_the_approach(markings, angles, reason):
    with pytest.raises(movements.UnresolvedMovement, match=reason):
        movements.match_lane_arrows(markings, angles)


def pocket_files(tmp_path, *, renumber=False, upstream_lanes="1", ambiguous=False,
                 restriction=None, prohibit_bus=False, exit_tags=None, extra_exit_tags=None, root=None):
    """Use a west-to-east pocket recorded backwards, with a northbound bus exit."""
    # The source line widens roughly 14 m before the node. Network lengths
    # are deliberately longer, so using the entire model link would fail.
    if root is None:
        root = ET.parse(Path(__file__).parent / "fixtures/osm_road_network/marked_pocket.osm.xml").getroot()
    root.find("way[@id='10']/tag[@k='lanes']").set("v", upstream_lanes)
    for key, value in (exit_tags or {}).items():
        ET.SubElement(root.find("way[@id='13']"), "tag", k=key, v=value)
    if prohibit_bus:
        root.find("way[@id='11']/tag[@k='turn:lanes:backward']").set("v", "through|through;right")
    if ambiguous:
        extra = ET.fromstring(ET.tostring(root.find("way[@id='13']")))
        extra.set("id", "15")
        extra.findall("nd")[1].set("ref", "7")
        for key, value in (extra_exit_tags or {}).items():
            ET.SubElement(extra, "tag", k=key, v=value)
        root.append(extra)
    network = ET.Element("network")
    node_list = ET.SubElement(network, "nodes")
    links = ET.SubElement(network, "links", capperiod="01:00:00")
    for node in root.findall("node"):
        ET.SubElement(node_list, "node", id=node.get("id"))
    for way in root.findall("way"):
        way_id = int(way.get("id"))
        refs = [node.get("ref") for node in way.findall("nd")]
        tags = {tag.get("k"): tag.get("v") for tag in way.findall("tag")}
        first, last = (1, 0) if way_id == 11 else (0, 1)
        link = ET.SubElement(links, "link", {
            "id": str(900 - way_id if renumber else way_id),
            "from": refs[first], "to": refs[last], "length": "90",
            "modes": "bus" if way_id == 14 else "bus,car,truck",
            "permlanes": tags.get("lanes", "1"), "capacity": "900", "freespeed": "10",
        })
        attrs = ET.SubElement(link, "attributes")
        for key, value in (("id", way_id), ("startIndex", first), ("endIndex", last)):
            ET.SubElement(attrs, "attribute", name="osm:way:" + key).text = str(value)
    if restriction:
        members, tags = restriction
        relation = ET.SubElement(root, "relation", id="70")
        for kind, ref, role in members:
            ET.SubElement(relation, "member", type=kind, ref=str(ref), role=role)
        for k, v in {"type": "restriction", **tags}.items():
            ET.SubElement(relation, "tag", k=k, v=v)
    osm = tmp_path / "pocket.osm"
    net = tmp_path / "network.xml.gz"
    ET.ElementTree(root).write(osm)
    raw_net = tmp_path / "converter.xml.gz"
    with gzip.open(raw_net, "wb") as stream:
        ET.ElementTree(network).write(stream)
    config = ET.Element("config")
    module = ET.SubElement(config, "module", name="OsmConverter")
    for highway in sorted({tag.get("v") for tag in root.findall("way/tag[@k='highway']")}):
        row = ET.SubElement(module, "parameterset", type="wayDefaultParams")
        for key, value in {"osmKey": "highway", "osmValue": highway, "lanes": "1", "freespeed": "10",
                           "laneCapacity": "900", "oneway": "false"}.items():
            ET.SubElement(row, "param", name=key, value=value)
    config_path = tmp_path / "config.xml"
    ET.ElementTree(config).write(config_path)
    audit = tmp_path / "audit.jsonl.gz"
    enrich_network(osm, config_path, raw_net, net, audit, None)
    return read_osm_source(osm), net, audit


def signed_motorway(tmp_path, *, left=False, explicit_through=False, exit_ref="", conflict=None,
                    upstream_lanes="3", name_signs_only=False):
    root = ET.parse(Path(__file__).parent / "fixtures/osm_road_network/marked_pocket.osm.xml").getroot()
    root.remove(root.find("way[@id='14']"))
    ramp_node = root.find("node[@id='5']")
    ramp_node.attrib.update(lon="10.5012", lat="52.3001" if left else "52.2999")
    markings = "slight_left|slight_left|none" if left else "none|none|slight_right"
    if explicit_through:
        markings = markings.replace("none", "through")
    refs = f"{exit_ref}|{exit_ref}|M 7" if left else f"M 7|M 7|{exit_ref}"
    labels = "Harbour|Airport|North" if left else "North|Centre|Airport"
    for way_id in (10, 11, 12, 13):
        way = root.find(f"way[@id='{way_id}']")
        tags = {t.get("k"): t.get("v") for t in way.findall("tag")}
        tags.update(highway="motorway_link" if way_id == 13 else "motorway")
        if way_id != 13:
            tags["ref"] = "M 7"
        if way_id in (10, 11):
            suffix = ":backward" if way_id == 11 else ""
            tags.update(lanes="3")
            if way_id == 11 or upstream_lanes == "3":
                tags["turn:lanes" + suffix] = markings
                tags["destination:lanes" + suffix] = labels
                if not name_signs_only:
                    tags["destination:ref:lanes" + suffix] = refs
        elif way_id == 13:
            tags.update(lanes="2" if left else "1", destination="Airport;Harbour")
        else:
            tags["lanes"] = "1" if left else "2"
            tags["destination"] = "North;Centre"
        if conflict and way_id == conflict[0]:
            tags.update(conflict[1])
        for tag in way.findall("tag"):
            way.remove(tag)
        for k, v in tags.items():
            ET.SubElement(way, "tag", k=k, v=v)
    inputs = pocket_files(tmp_path, root=root, upstream_lanes=upstream_lanes, renumber=True)
    report = movements.derive_lane_movements(*inputs)
    return next(r for r in report["approaches"] if r["osm_way_id"] == 11)


@pytest.mark.parametrize(("left", "explicit_through", "exit_ref"), [
    (False, False, ""), (True, False, ""), (False, True, ""), (False, False, "none"),
])
def test_signed_motorway_keeps_lane_order_and_capacity_on_reverse_digitization(tmp_path, left, explicit_through, exit_ref):
    record = signed_motorway(tmp_path, left=left, explicit_through=explicit_through, exit_ref=exit_ref)
    assert record["status"] == "generated"
    assert record["method"] == "signed_motorway_exit"
    assert record["starts_at_meter_from_link_end"] == pytest.approx(13.64, abs=0.1)
    assert record["upstream_source"]["osm_way_id"] == 10
    lanes = record["lanes"]
    assert [l["represented_lanes"] for l in lanes] == [2, 1]
    assert [l["capacity_veh_per_hour"] for l in lanes] == [1800, 900]
    assert [l["successors"][0]["osm_way_id"] for l in lanes] == ([13, 12] if left else [12, 13])


@pytest.mark.parametrize(("way", "tags", "reason"), [
    (11, {"destination:ref:lanes:backward": "M 7||"}, "conflicting_lane_signage"),
    (13, {"destination": "North;Airport"}, "conflicting_lane_signage"),
    (11, {"turn:lanes:backward": "none|none|through;slight_right"}, "conflicting_lane_signage"),
    (10, {"destination:lanes": "North|Centre|Harbour"}, "unconfirmed_signed_length"),
    (13, {"lanes": "2"}, "signed_exit_lane_count_mismatch"),
    (13, {"hgv:conditional": "no @ (22:00-05:00)"}, "conditional_or_lane_specific_access"),
])
def test_signed_motorway_requires_consistent_evidence(tmp_path, way, tags, reason):
    record = signed_motorway(tmp_path, conflict=(way, tags))
    assert record["status"] == "unresolved"
    assert record["reason"] == reason
    assert "lanes" not in record


@pytest.mark.parametrize(("left", "upstream_lanes", "name_signs_only", "conflict", "expected"), [
    (False, "2", False, None, "mapped_widening"),
    (True, "1", True, None, "mapped_widening"),
    (False, "3", True, None, "repeated_signs"),
    (False, "1", False, None, "unconfirmed_signed_length"),
    (False, "2", False, (10, {"ref": "M 6"}), "unconfirmed_signed_length"),
    (False, "2", True, (12, {"destination": "North;Centre;Airport"}), "conflicting_lane_signage"),
    (False, "3", True, (11, {"destination:ref:lanes:backward": "M 7|"}), "incomplete_lane_signage"),
])
def test_signed_exit_storage_and_destination_evidence(tmp_path, left, upstream_lanes, name_signs_only,
                                                     conflict, expected):
    record = signed_motorway(tmp_path, left=left, upstream_lanes=upstream_lanes,
                             name_signs_only=name_signs_only, conflict=conflict)
    if expected in {"mapped_widening", "repeated_signs"}:
        assert record["status"] == "generated"
        assert record["storage_evidence"] == expected
        assert record["starts_at_meter_from_link_end"] == pytest.approx(13.64, abs=0.1)
        assert [l["successors"][0]["osm_way_id"] for l in record["lanes"]] == ([13, 12] if left else [12, 13])
        assert sum(l["capacity_veh_per_hour"] for l in record["lanes"]) == 2700
    else:
        assert record["reason"] == expected
        assert "lanes" not in record


@pytest.mark.parametrize("renumber", [False, True])
def test_directed_pocket_conserves_storage_discharge_and_mode_access(tmp_path, renumber):
    result = movements.derive_lane_movements(*pocket_files(tmp_path, renumber=renumber))
    record, = result["approaches"]
    assert record["status"] == "generated"
    assert record["source"]["direction"] == "backward"
    assert record["starts_at_meter_from_link_end"] == pytest.approx(13.64, abs=0.1)
    assert record["widening_node"] == 2
    lanes = record["lanes"]
    assert [lane["represented_lanes"] for lane in lanes] == [1, 1]
    assert [lane["capacity_veh_per_hour"] for lane in lanes] == [900, 900]
    successors = [[(s["osm_way_id"], s["modes"]) for s in lane["successors"]] for lane in lanes]
    common = ["bus", "car", "truck"]
    assert successors == [[(14, ["bus"]), (12, common)], [(12, common), (13, common)]]
    assert result["summary"]["generated"] == 1


@pytest.mark.parametrize(("changes", "reason"), [
    ({"upstream_lanes": "2"}, "unknown_separation_length"),
    ({"ambiguous": True}, "ambiguous_successor"),
])
def test_unresolved_pocket_has_no_lane_definition(tmp_path, changes, reason):
    report = movements.derive_lane_movements(*pocket_files(tmp_path, **changes))
    record, = report["approaches"]
    assert record["reason"] == reason
    assert "lanes" not in record
    assert report["summary"]["unresolved"] == 1


@pytest.mark.parametrize("fallback_exit", [False, True])
def test_node_relation_does_not_open_a_prohibited_turn(tmp_path, fallback_exit):
    members = [("way", 11, "from"), ("node", 3, "via"), ("way", 14, "to")]
    inputs = pocket_files(tmp_path, prohibit_bus=True,
                         restriction=(members, {"restriction": "no_left_turn"}))
    if fallback_exit:
        # A pt2matsim exit can retain its unique way ID and junction but lack captured positions.
        original = tmp_path / "converter.xml.gz"
        network = ET.fromstring(gzip.decompress(original.read_bytes()))
        attrs = network.find("links/link[@id='14']/attributes")
        for key in ("startIndex", "endIndex"):
            attrs.remove(attrs.find(f"attribute[@name='osm:way:{key}']"))
        original.write_bytes(gzip.compress(ET.tostring(network)))
        report = enrich_network(tmp_path / "pocket.osm", tmp_path / "config.xml", original, *inputs[1:], None)
        assert report["counts"]["legacy_road_links"] == 1
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["restriction_ids"] == [70]
    if fallback_exit:
        # As on the reference path, unresolved access takes precedence over turn selection.
        assert record["reason"] == "unresolved_static_attributes"
        assert record["static_issues"] == {"14": {"source": "missing_source_positions"}}
        assert "lanes" not in record
        return
    assert record["status"] == "generated"
    assert {s["osm_way_id"] for lane in record["lanes"] for s in lane["successors"]} == {12, 13}


@pytest.mark.parametrize(("via", "reason"), [
    (12, "via_way_history"), (13, "disconnected_via_way"), (888, "incomplete_restriction"),
])
def test_whole_via_way_sequence_must_be_accounted_for(tmp_path, via, reason):
    members = [("way", 10, "from"), ("way", 11, "via"), ("way", via, "via"), ("way", 16, "to")]
    inputs = pocket_files(tmp_path, restriction=(members, {"restriction": "no_straight_on"}))
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == reason
    assert record["restriction_ids"] == [70]

def test_conditional_successor_access_cannot_be_frozen_into_a_static_lane(tmp_path):
    inputs = pocket_files(tmp_path, exit_tags={"hgv:conditional": "no @ (22:00-05:00)"})
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "conditional_or_lane_specific_access"


def test_restriction_exemption_does_not_remove_the_bus_movement(tmp_path):
    members = [("way", 11, "from"), ("node", 3, "via"), ("way", 14, "to")]
    inputs = pocket_files(tmp_path, restriction=(members, {"restriction": "no_left_turn", "except": "bus"}))
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "mode_or_time_specific_restriction"
    assert "lanes" not in record


def test_unresolved_static_permission_cannot_support_a_lane(tmp_path):
    inputs = pocket_files(tmp_path, exit_tags={"hgv": "destination"})
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "unresolved_static_attributes"
    assert record["static_issues"] == {"13": {"hgv": "access_requires_context"}}


def _sumo_pocket_with_bikes(tmp_path, *, exit_tags=None, bike_exit=False, markings=None):
    from braunschweig.matsim.scenario import sumo_roads
    from tests.test_sumo_roads import _finish, _inputs, _read, _tags, _write

    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "13", exit_tags or {})
    net = _read(paths["network_path"])
    for link in net.iter("link"):
        link.set("modes", link.get("modes") + ",bike")
    if bike_exit:
        # The northbound exit shares only bicycle rights with the approach.
        _tags(osm, "14", {"bus": "no", "bicycle": "yes"})
    if markings:
        _tags(osm, "11", {"turn:lanes:backward": markings})
    _write(paths["osm_path"], osm)
    _write(paths["network_path"], net)
    sumo_roads.prepare(**paths)
    return read_osm_source(paths["osm_path"]), paths["output_path"], _finish(paths)


@pytest.mark.parametrize("key", ["bicycle", "bicycle:forward"])
def test_sumo_bicycle_context_remains_audited_without_blocking_road_lanes(tmp_path, key):
    from tests.test_sumo_roads import _rows

    inputs = _sumo_pocket_with_bikes(tmp_path, exit_tags={key: "use_sidepath"})
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    exit_row = next(row for row in _rows(inputs[2]) if row["link_id"] == "13")
    assert exit_row["unresolved"][key] == {"value": "use_sidepath", "reason": "access_requires_context"}
    assert "bike" in exit_row["after"]["modes"].split(",")
    assert record["status"] == "generated"
    assert all("bike" not in s["modes"] for lane in record["lanes"] for s in lane["successors"])


def test_sumo_bicycle_exit_is_not_an_uncovered_motor_turn(tmp_path):
    inputs = _sumo_pocket_with_bikes(tmp_path, bike_exit=True, markings="through|through;right")
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["status"] == "generated"
    assert {s["osm_way_id"] for s in record["connected_successors"]} == {12, 13}


def test_sumo_bicycle_exit_cannot_complete_a_motor_turn(tmp_path):
    inputs = _sumo_pocket_with_bikes(tmp_path, bike_exit=True)
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "missing_successor"
    assert "lanes" not in record


def test_sumo_bicycle_permission_still_has_to_match_the_audit(tmp_path):
    from tests.test_sumo_roads import _read, _write

    inputs = _sumo_pocket_with_bikes(tmp_path)
    network = _read(inputs[1])
    link = network.find("links/link[@id='13']")
    link.set("modes", link.get("modes").replace("bike,", ""))
    _write(inputs[1], network)
    with pytest.raises(ValueError, match="disagrees with modes or lanes of link 13"):
        movements.derive_lane_movements(*inputs)


def test_bicycle_condition_only_excluded_for_sumo_lane_assignment(tmp_path):
    tags = {"bicycle:conditional": "no @ (22:00-05:00)"}
    standard, = movements.derive_lane_movements(*pocket_files(tmp_path, exit_tags=tags))["approaches"]
    assert standard["reason"] == "conditional_or_lane_specific_access"
    inputs = _sumo_pocket_with_bikes(tmp_path, exit_tags=tags)
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["status"] == "generated"


@pytest.mark.parametrize("key", ["hgv", "motor_vehicle", "vehicle", "access", "bus"])
def test_sumo_bicycle_context_does_not_hide_unresolved_motor_access(tmp_path, key):
    inputs = _sumo_pocket_with_bikes(tmp_path, exit_tags={"bicycle": "use_sidepath", key: "destination"})
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "unresolved_static_attributes"
    assert record["static_issues"] == {"13": {key: "access_requires_context"}}


def test_conditional_exit_removed_from_the_static_network_stays_unresolved(tmp_path):
    inputs = pocket_files(tmp_path, ambiguous=True, extra_exit_tags={
        "access": "no", "bus:conditional": "yes @ (07:00-09:00)",
    })
    record, = movements.derive_lane_movements(*inputs)["approaches"]
    assert record["reason"] == "conditional_or_lane_specific_access"
    assert "lanes" not in record
