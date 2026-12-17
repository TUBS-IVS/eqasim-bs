"""General OSM turn restrictions must survive SUMO's native road cleanup."""

from collections import Counter
import json
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import osm_road_source as osm, sumo_roads, sumo_turns
from tests.test_sumo_roads import _inputs, _read, _write


def _case(tmp_path, rule, target="13", extra=()):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    restriction = ET.SubElement(osm, "relation", id="42")
    for role, kind, ref in (("from", "way", "11"), ("via", "node", "3"), ("to", "way", target)):
        ET.SubElement(restriction, "member", role=role, type=kind, ref=ref)
    for k, v in (("type", "restriction"), ("restriction", rule), *extra):
        ET.SubElement(restriction, "tag", k=k, v=v)
    _write(paths["osm_path"], osm)
    return paths


def _turns(paths):
    result = sumo_roads.prepare(**paths)
    network = _read(paths["output_path"])
    attr = network.find("links/link[@id='-11']/attributes/attribute[@name='disallowedNextLinks']")
    return result["counts"], attr


def test_only_turn_restores_missing_bans_but_preserves_the_permitted_exit(tmp_path):
    paths = _case(tmp_path, "only_straight_on", "12")
    counts, attr = _turns(paths)
    assert attr.get("class") == "org.matsim.core.network.turnRestrictions.DisallowedNextLinks"
    assert json.loads(attr.text) == {mode: [["13"]] for mode in ("car", "car_passenger", "truck")}
    assert counts["osm_turn_relations_matched"] == 1


def test_existing_car_ban_is_deduplicated_and_general_rule_applies_to_trucks(tmp_path):
    paths = _case(tmp_path, "no_right_turn")
    network = _read(paths["network_path"])
    attrs = network.find("links/link[@id='-11']/attributes")
    attr = ET.SubElement(attrs, "attribute", name="disallowedNextLinks", attrib={
        "class": "org.matsim.core.network.turnRestrictions.DisallowedNextLinks"})
    attr.text = '{"car":[["13"],["12"]]}'
    _write(paths["network_path"], network)
    counts, attr = _turns(paths)
    assert json.loads(attr.text) == {"car": [["13"], ["12"]], "truck": [["13"]], "car_passenger": [["13"]]}
    assert counts["osm_turns_added_truck"] == 1


@pytest.mark.parametrize("extra", [
    (("except", "hgv"),), (("restriction:conditional", "no_right_turn @ (08:00-10:00)"),),
])
def test_conditional_and_exempt_rules_are_not_copied_to_trucks(tmp_path, extra):
    counts, attr = _turns(_case(tmp_path, "no_right_turn", extra=extra))
    assert attr is None
    assert counts["osm_turn_relations_unsupported"] == 1


def test_unresolved_only_target_never_blocks_all_exits(tmp_path):
    paths = _case(tmp_path, "only_straight_on", "18")
    counts, attr = _turns(paths)
    assert attr is None
    assert counts["osm_turn_relations_unmatched"] == 1


def test_only_turn_excludes_other_exits_from_the_same_joined_junction(tmp_path):
    paths = _case(tmp_path, "only_straight_on", "12")
    # SUMO merges 3 and 7. The mandatory movement starts at 3. Exit 13 is
    # reachable from that routing junction but originally started at 7.
    osm = _read(paths["osm_path"])
    osm.find("way[@id='13']/nd").set("ref", "7")
    _write(paths["osm_path"], osm)
    network = _read(paths["network_path"])
    network.find("nodes/node[@id='3']").set("id", "cluster_3_7")
    for link in network.iter("link"):
        for endpoint in ("from", "to"):
            if link.get(endpoint) == "3":
                link.set(endpoint, "cluster_3_7")
                original = "7" if link.get("id") == "13" else "3"
                ET.SubElement(link.find("attributes"), "attribute", name="sumo:orig" + endpoint.title()).text = original
    _write(paths["network_path"], network)

    counts, attr = _turns(paths)
    assert counts["osm_turn_relations_matched"] == 1
    assert json.loads(attr.text) == {mode: [["13"]] for mode in ("car", "car_passenger", "truck")}


def _joined(tmp_path, rule, ways, links, members, *, tags=None):
    source_ways = {
        key: osm.OsmWay(key, nodes, {"highway": "residential", "oneway": oneway})
        for key, (nodes, oneway) in ways.items()
    }
    for key, values in (tags or {}).items():
        source_ways[key].tags.update(values)
    relation = osm.OsmRestriction(42, (
        osm.RestrictionMember("way", 11, "from"), osm.RestrictionMember("node", 3, "via"),
        osm.RestrictionMember("way", 12, "to"),
    ), {"type": "restriction", "restriction": rule}, ())
    nodes = {n: osm.OsmNode(10.5, 52.3, {}) for way in source_ways.values() for n in way.node_ids}
    source = osm.OsmSource(nodes, source_ways, {42: relation})
    path = tmp_path / "sumo.net.xml"
    path.write_text(f'<net><type id="highway.path" allow="bicycle pedestrian"/>'
                    f'<junction id="joined"><param key="origId" value="{members}"/></junction></net>',
                    encoding="utf-8")
    counts = Counter()
    turns = sumo_turns.ViaNodeTurns(source, counts, sumo_path=path)
    for key, way, start, end, incoming in links:
        segment = osm.DirectedSegment(source_ways[way], start, end)
        first, last = segment.identity.start_osm_node, segment.identity.end_osm_node
        turns.observe(osm.LinkSource(key, str(first) if incoming else "joined",
                                     "joined" if incoming else str(last), way, "resolved", segment))
    bans = turns.resolve(counts)
    return turns.audit[42], bans


def test_only_turn_keeps_branches_after_the_required_internal_section(tmp_path):
    # Like 1607229 and 1607230, the target starts inside the joined junction.
    # Both the continuation and the side street at 4 are legitimate exits.
    status, bans = _joined(tmp_path, "only_straight_on", {
        11: ((1, 3), "no"), 12: ((3, 4, 5), "no"), 13: ((3, 6), "no"), 14: ((4, 7), "no"),
    }, [("in", 11, 0, 1, True), ("back", 11, 1, 0, False), ("ahead", 12, 1, 2, False),
        ("wrong", 13, 0, 1, False), ("side", 14, 0, 1, False)], "3 4")
    assert status == "matched_joined"
    assert bans == {"in": {"back", "wrong"}}


def test_reverse_approach_through_shape_point_does_not_block_an_earlier_exit(tmp_path):
    status, bans = _joined(tmp_path, "only_straight_on", {
        11: ((3, 8, 2, 1), "-1"), 12: ((3, 4), "yes"), 13: ((3, 5), "yes"),
        14: ((2, 6), "yes"), 15: ((7, 3), "yes"),
    }, [("in", 11, 3, 2, True), ("ahead", 12, 0, 1, False), ("wrong", 13, 0, 1, False),
        ("early", 14, 0, 1, False), ("other", 15, 0, 1, True)], "2 3")
    assert status == "matched_joined"
    assert bans == {"in": {"wrong"}}


@pytest.mark.parametrize("bypass,expected", [("yes", {}), ("-1", {"in": {"exit"}})])
def test_hidden_ways_require_a_proven_directed_movement_without_a_legal_bypass(tmp_path, bypass, expected):
    status, bans = _joined(tmp_path, "no_left_turn", {
        10: ((1, 2), "yes"), 11: ((2, 3), "yes"), 12: ((3, 4), "yes"),
        13: ((4, 5), "yes"), 14: ((2, 4), bypass),
    }, [("in", 10, 0, 1, True), ("exit", 13, 0, 1, False)], "2 3 4")
    assert status == ("matched_joined" if expected else "alternative_internal_path")
    assert bans == expected


def test_unproven_join_never_connects_two_sections_by_way_id_alone(tmp_path):
    status, bans = _joined(tmp_path, "only_straight_on", {
        11: ((1, 3), "yes"), 12: ((3, 4, 5), "yes"), 13: ((3, 6), "yes"),
    }, [("in", 11, 0, 1, True), ("ahead", 12, 1, 2, False), ("wrong", 13, 0, 1, False)], "3 7")
    assert not status.startswith("matched_") and not bans


def test_mandatory_approach_cannot_take_a_reversed_oneway_after_the_join(tmp_path):
    # Like 1077460: the opposite carriageway has an exit but no directed
    # continuation to it from the via node. An earlier exit remains legal.
    status, bans = _joined(tmp_path, "only_right_turn", {
        11: ((1, 2, 3), "no"), 12: ((3, 5), "yes"), 13: ((4, 3), "yes"),
        14: ((4, 6), "yes"), 15: ((2, 7), "yes"),
    }, [("in", 11, 0, 1, True), ("right", 12, 0, 1, False), ("wrong", 14, 0, 1, False),
        ("early", 15, 0, 1, False)], "2 3 4")
    assert status == "matched_joined" and bans == {"in": {"wrong"}}


@pytest.mark.parametrize("access", [{}, {"motor_vehicle": "yes"}])
def test_pedestrian_path_is_not_a_motor_bypass_unless_access_is_overridden(tmp_path, access):
    status, bans = _joined(tmp_path, "only_right_turn", {
        11: ((1, 2, 3), "yes"), 12: ((3, 5), "yes"), 13: ((3, 4), "yes"),
        14: ((4, 6), "yes"), 15: ((2, 4), "yes"),
    }, [("in", 11, 0, 1, True), ("right", 12, 0, 1, False), ("other", 14, 0, 1, False)],
        "2 3 4", tags={15: {"highway": "path", **access}})
    assert bans == ({} if access else {"in": {"other"}})
    assert status == ("alternative_internal_path" if access else "matched_joined")


def test_reconverging_paths_only_ban_the_exit_exclusive_to_the_prohibited_turn(tmp_path):
    status, bans = _joined(tmp_path, "no_left_turn", {
        11: ((1, 3), "yes"), 12: ((3, 4), "yes"), 13: ((4, 5), "yes"),
        14: ((3, 6), "yes"), 15: ((4, 6), "yes"), 16: ((6, 7), "yes"),
    }, [("in", 11, 0, 1, True), ("exclusive", 13, 0, 1, False), ("shared", 16, 0, 1, False)], "3 4 6")
    assert status == "matched_joined_partial"
    assert bans == {"in": {"exclusive"}}


def test_reversible_hidden_approach_is_not_evidence_for_a_static_prohibition(tmp_path):
    status, bans = _joined(tmp_path, "only_right_turn", {
        11: ((1, 2, 3), "reversible"), 12: ((3, 5), "yes"), 13: ((3, 6), "yes"),
    }, [("in", 11, 0, 1, True), ("right", 12, 0, 1, False), ("other", 13, 0, 1, False)], "2 3")
    assert status == "uncertain_internal_section" and not bans
