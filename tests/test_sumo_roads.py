"""OSM corrections on SUMO links before and after the network models."""

import csv
from datetime import date
import gzip
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import (
    network_speed_cap, osm_lane_movements, osm_road_conditions, osm_road_source, sumo_roads,
)


def _write(path, network):
    path.write_bytes(gzip.compress(ET.tostring(network)))


def _read(path):
    return ET.fromstring(gzip.decompress(path.read_bytes()))


def _rows(path):
    return [json.loads(line) for line in gzip.decompress(path.read_bytes()).splitlines()]


def _inputs(tmp_path, *, three_lanes=()):
    osm = ET.parse(Path(__file__).parent / "fixtures/osm_road_network/marked_pocket.osm.xml").getroot()
    network = ET.Element("network")
    nodes = ET.SubElement(network, "nodes")
    links = ET.SubElement(network, "links")
    for node in osm.findall("node"):
        ET.SubElement(nodes, "node", id=node.get("id"))
    for way in osm.findall("way"):
        key = way.get("id")
        first, last = (1, 0) if key == "11" else (0, 1)
        refs = [nd.get("ref") for nd in way.findall("nd")]
        link = ET.SubElement(links, "link", {
            "id": "-11" if key == "11" else key, "from": refs[first], "to": refs[last],
            "modes": "car,ride" if key == "12" else "car,truck,ride", "length": "90",
            "permlanes": "3" if key in three_lanes else "2", "capacity": "2800", "freespeed": "18",
        })
        attrs = ET.SubElement(link, "attributes")
        for name, value in (("id", key), ("startIndex", first), ("endIndex", last)):
            ET.SubElement(attrs, "attribute", name="osm:way:" + name).text = str(value)
        ET.SubElement(attrs, "attribute", {"name": "sumo:allowsBus", "class": "java.lang.Boolean"}).text = (
            "false" if key == "12" else "true")
        ET.SubElement(attrs, "attribute", {"name": "allowed_speed", "class": "java.lang.Double"}).text = "18"
    paths = dict(osm_path=tmp_path / "input.osm.gz", config_path=tmp_path / "config.xml",
                 network_path=tmp_path / "native.xml.gz", features_path=tmp_path / "native.csv.gz",
                 output_path=tmp_path / "roads.xml.gz", output_features_path=tmp_path / "roads.csv.gz",
                 audit_path=tmp_path / "draft.jsonl.gz")
    paths["config_path"].write_text("""<config><module name="OsmConverter">
        <parameterset type="wayDefaultParams"><param name="osmKey" value="highway"/>
        <param name="osmValue" value="primary"/><param name="oneway" value="false"/>
        <param name="lanes" value="1"/><param name="freespeed" value="10"/>
        <param name="laneCapacity" value="600"/></parameterset></module></config>""")
    with gzip.open(paths["features_path"], "wt", newline="") as stream:
        stream.write("linkId,num_lanes,speed,change_num_lanes,change_speed,junction_inc_lanes,length\n")
        for link in reversed(links):
            stream.write(f"{link.get('id')},{link.get('permlanes')},18,0,0,2,90\n")
    sumo = ET.fromstring("""<net>
        <connection from="10" to="-11" dir="s"/>
        <connection from="-11" to="12" dir="s"/>
        <connection from="-11" to="13" dir="r"/>
        <connection from="-11" to="14" dir="l"/>
        <connection from="18" to="13" dir="t"/>
    </net>""")
    for link in links:
        edge = ET.Element("edge", id=link.get("id"))
        for i in range(int(link.get("permlanes"))):
            ET.SubElement(edge, "lane", speed="18", index=str(i))
        sumo.insert(0, edge)
    ET.ElementTree(sumo).write(tmp_path / "sumo.net.xml")
    _write(paths["network_path"], network)
    _write(paths["osm_path"], osm)
    return paths


def _tags(osm, key, values):
    way = osm.find(f"way[@id='{key}']")
    for k, v in values.items():
        existing = way.find(f"tag[@k='{k}']")
        if existing is not None:
            way.remove(existing)
        ET.SubElement(way, "tag", k=k, v=v)


def _finish(paths, cap_kmh=None, supplemental=()):
    combined = paths["output_path"]
    pt = combined.with_name("pt.jsonl.gz")
    pt.write_bytes(gzip.compress("".join(json.dumps(r) + "\n" for r in supplemental).encode()))
    audit = combined.with_name("final.jsonl.gz")
    report = sumo_roads.finalize(network_path=combined, draft_path=paths["audit_path"],
                                 pt_audit_path=pt, audit_path=audit, cap_kmh=cap_kmh)
    json.dumps(report)
    return audit


def test_reused_osm_and_fast_temporary_compression_keep_turns_and_audit(tmp_path, monkeypatch):
    paths = _inputs(tmp_path)
    baseline = sumo_roads.prepare(**paths)
    files = ("output_path", "output_features_path", "audit_path")
    expected = [gzip.decompress(paths[name].read_bytes()) for name in files]
    source = osm_road_source.read_osm_source(paths["osm_path"])
    monkeypatch.setattr(osm_road_source, "read_osm_source", lambda *_: pytest.fail("OSM read twice"))
    assert sumo_roads.prepare(**paths, osm_source=source, compresslevel=1) == baseline
    assert [gzip.decompress(paths[name].read_bytes()) for name in files] == expected


def test_reverse_pocket_uses_model_capacity_and_real_bus_exit(tmp_path):
    paths = _inputs(tmp_path)
    report = sumo_roads.prepare(**paths)
    json.dumps(report)
    assert report["counts"]["derived_road_links"] == 9
    root = _read(paths["output_path"])
    links = {link.get("id"): link for link in root.iter("link")}
    assert links["12"].get("modes") == "car,car_passenger"
    assert links["14"].get("modes") == "bus"
    assert float(links["12"].get("capacity")) == 2800
    assert float(links["12"].get("permlanes")) == 2
    assert float(links["12"].get("freespeed")) == 18
    links["-11"].set("capacity", "2346")
    links["-11"].set("modes", "tram," + links["-11"].get("modes"))
    _write(paths["output_path"], root)
    audit = _finish(paths)
    source = osm_road_source.read_osm_source(paths["osm_path"])
    result = osm_lane_movements.derive_lane_movements(source, paths["output_path"], audit)
    approach, = result["approaches"]
    assert approach["source"]["direction"] == "backward"
    assert approach["status"] == "generated"
    assert [lane["capacity_veh_per_hour"] for lane in approach["lanes"]] == [1173, 1173]
    assert [[s["osm_way_id"] for s in lane["successors"]] for lane in approach["lanes"]] == [[14, 12], [12, 13]]


def test_features_follow_usable_lanes_and_allowed_speed_before_models(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "11", {"lanes": "3", "lanes:bus:backward": "1", "lanes:psv:backward": "1",
                      "maxspeed:backward": "36", "maxspeed:forward": "100", "hgv:backward": "no"})
    _tags(osm, "13", {"highway": "service", "bus": "no", "hgv": "no", "lanes:bus": "1",
                      "motor_vehicle:lanes": "yes|yes"})
    _tags(osm, "18", {"oneway": "no", "lanes": "3", "lanes:bus": "1"})
    _tags(osm, "19", {"access": "no", "bus": "no"})
    _write(paths["osm_path"], osm)
    native = _read(paths["network_path"])
    turns = ET.SubElement(native.find("links/link[@id='-11']/attributes"), "attribute", name="disallowedNextLinks")
    turns.text = '{"car":[["12"],["14","19"]]}'
    _write(paths["network_path"], native)
    report = sumo_roads.prepare(**paths)
    links = {link.get("id"): link for link in _read(paths["output_path"]).iter("link")}
    with gzip.open(paths["output_features_path"], "rt") as stream:
        features = {row["linkId"]: row for row in csv.DictReader(stream)}
    assert set(links) == set(features) and "19" not in links
    assert report["counts"]["removed_links"] == 1
    assert report["counts"]["obsolete_turn_restrictions"] == 1
    assert json.loads(links["-11"].findtext("attributes/attribute[@name='disallowedNextLinks']")) == {
        "car": [["12"]]}
    rows = {r["link_id"]: r for r in _rows(_finish(paths))}
    assert rows["19"]["removed"]
    assert rows["-11"]["total_lanes"] == 3 and rows["-11"]["general_lanes"] == 2
    assert links["-11"].get("modes") == "bus,car,car_passenger"
    assert float(links["-11"].findtext("attributes/attribute[@name='allowed_speed']")) == 10
    assert float(links["-11"].get("freespeed")) == 9
    assert float(features["-11"]["speed"]) == 10
    assert float(features["10"]["change_speed"]) == -8
    assert float(features["-11"]["change_speed"]) == 8
    assert int(features["10"]["change_num_lanes"]) == 1
    assert int(features["13"]["num_lanes"]) == int(features["13"]["junction_inc_lanes"]) == 1
    assert float(links["13"].get("capacity")) == 1400
    assert links["13"].get("modes") == "car,car_passenger"
    assert float(links["18"].get("permlanes")) == 2
    assert rows["18"]["unresolved"]["lanes"]["reason"] == "unknown_directional_split"
    assert rows["18"]["unresolved"]["lanes:bus"]["reason"] == "unknown_directional_split"


def test_timed_posted_limit_cannot_raise_static_sumo_speed(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "11", {"maxspeed:backward": "36", "maxspeed:backward:conditional": "36 @ (06:00-07:00)"})
    _write(paths["osm_path"], osm)
    sumo_roads.prepare(**paths)
    row, = [r for r in _rows(_finish(paths)) if r["link_id"] == "-11"]
    assert row["after"]["freespeed"] == 9
    conditions = osm_road_conditions.derive_road_conditions(
        osm_road_source.read_osm_source(paths["osm_path"]), [row], {}, service_date=date(2026, 12, 15),
        end_time_s=36000, router_bin_s=900, cap_kmh=130)
    assert conditions["changes"] == []
    assert any(r["status"] == "unsupported_above_router_speed_bound" for r in conditions["audit"])


def test_timed_service_limit_restores_model_value_or_cap_and_reservation_is_audit_only(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "12", {"highway": "service", "maxspeed:conditional": "36 @ (06:00-07:00)",
                      "lanes:bus:conditional": "1 @ (08:00-09:00)"})
    _tags(osm, "11", {"maxspeed:backward:conditional": "36 @ (06:00-07:00)",
                      "maxspeed:forward:conditional": "18 @ (08:00-09:00)"})
    _write(paths["osm_path"], osm)
    sumo_roads.prepare(**paths)
    network = _read(paths["output_path"])
    for key, speed in (("12", "13.25"), ("-11", "23.5")):
        link = network.find(f"links/link[@id='{key}']")
        link.set("freespeed", speed)
        ET.SubElement(link.find("attributes"), "attribute", name="speed_factor").text = speed
    _write(paths["output_path"], network)
    audit = _finish(paths, cap_kmh=72)
    capped = tmp_path / "capped.xml.gz"
    network_speed_cap.cap_car_freespeed(paths["output_path"], capped, 72)
    rows = {r["link_id"]: r for r in _rows(audit)}
    for link in _read(capped).iter("link"):
        assert float(link.get("freespeed")) == rows[link.get("id")]["after"]["freespeed"]
    assert rows["-11"]["freespeed_before_cap_ms"] == 23.5
    assert rows["-11"]["evidence"]["freespeed"]["model_output"] == 23.5
    source = osm_road_source.read_osm_source(paths["osm_path"])
    conditions = osm_road_conditions.derive_road_conditions(
        source, rows.values(), {}, service_date=date(2026, 12, 15), end_time_s=36000, router_bin_s=900, cap_kmh=72)
    assert [(s["source"]["osm_way_id"], s["time_s"], s["value"]) for s in conditions["changes"]] == [
        (11, 21600, 10), (12, 21600, 10), (11, 25200, 20), (12, 25200, 13.25)]
    reservation, = [r for r in conditions["audit"] if r["status"] == "unsupported_timed_lane_access"]
    assert reservation["requested_modes"] == "car,car_passenger"
    assert reservation["static_general_lanes"] == 2 and reservation["requested_general_lanes"] == 1


def test_via_node_uses_source_identity_when_routing_node_has_different_id(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    relation = ET.SubElement(osm, "relation", id="88")
    for role, kind, ref in (("from", "way", "11"), ("via", "node", "3"), ("to", "way", "14")):
        ET.SubElement(relation, "member", role=role, type=kind, ref=ref)
    ET.SubElement(relation, "tag", k="type", v="restriction")
    ET.SubElement(relation, "tag", k="restriction", v="no_left_turn")
    _write(paths["osm_path"], osm)
    network = _read(paths["network_path"])
    # Distinct routing ID, still readable by the numeric OSM reader.
    network.find("nodes/node[@id='3']").set("id", "03")
    for link in network.iter("link"):
        for endpoint in ("from", "to"):
            if link.get(endpoint) == "3":
                link.set(endpoint, "03")
                ET.SubElement(link.find("attributes"), "attribute", name="sumo:orig" + endpoint.title()).text = "3"
    _write(paths["network_path"], network)
    sumo_roads.prepare(**paths)
    result = osm_lane_movements.derive_lane_movements(
        osm_road_source.read_osm_source(paths["osm_path"]), paths["output_path"], _finish(paths))
    approach, = result["approaches"]
    assert approach["restriction_ids"] == [88]
    assert approach["reason"] == "missing_successor" and "lanes" not in approach


def test_unknown_source_and_supplemental_bus_are_kept_separate_from_rail(tmp_path):
    paths = _inputs(tmp_path)
    native = _read(paths["network_path"])
    attrs = native.find("links/link[@id='12']/attributes")
    attrs.remove(attrs.find("attribute[@name='osm:way:startIndex']"))
    _write(paths["network_path"], native)
    report = sumo_roads.prepare(**paths)
    assert report["counts"]["legacy_road_links"] == 1
    assert report["shares"]["road_links_with_unresolved_values"] == pytest.approx(1 / 9)
    root = _read(paths["output_path"])
    links = root.find("links")
    bus = ET.fromstring(ET.tostring(links.find("link[@id='14']")))
    bus.attrib.update(id="supplement_73", modes="bus,pt", capacity="900")
    bus.find("attributes/attribute[@name='osm:way:id']").text = "73"
    links.append(bus)
    ET.SubElement(links, "link", id="supplement_rail", modes="rail,tram")
    _write(paths["output_path"], root)
    connector = dict(link_id="73", source=dict(status="resolved", osm_way_id=73, start_osm_node=3, end_osm_node=6,
                     start_index=0, end_index=1, from_node="3", to_node="6"),
                     after=dict(freespeed=18, capacity=900, permlanes=2, modes="bus"),
                     removed=False, unresolved={}, class_profile="pt2matsim_transit")
    rows = {r["link_id"]: r for r in _rows(_finish(paths, supplemental=[{"link_id": "unused"}, connector]))}
    assert len(rows) == 10
    assert rows["supplement_73"]["after"]["modes"] == "bus,pt"
    assert rows["12"]["unresolved"]["source"]["reason"] == "invalid_source_positions"
    assert rows["12"]["after"]["modes"] == "car,car_passenger"

    bus.set("from", "cluster")
    _write(paths["output_path"], root)
    with pytest.raises(ValueError, match="supplement_73"):
        _finish(paths, supplemental=[connector])


def test_duplicate_feature_must_not_silently_replace_a_missing_link(tmp_path):
    paths = _inputs(tmp_path)
    f = paths["features_path"]
    f.write_bytes(gzip.compress(gzip.decompress(f.read_bytes()).replace(b"\n-11,", b"\n12,")))
    with pytest.raises(ValueError, match="12"):
        sumo_roads.prepare(**paths)


def test_native_allow_lists_override_generic_java_modes_and_preserve_successor_lane_maximum(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "13", {"highway": "pedestrian", "bus": "yes", "bicycle": "yes",
                      "motor_vehicle": "destination"})
    _tags(osm, "12", {"highway": "footway", "bicycle": "yes"})
    _write(paths["osm_path"], osm)
    native = _read(paths["network_path"])
    native.find("links/link[@id='12']").set("modes", "car,truck,bike,ride")
    _write(paths["network_path"], native)
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path)
    for lane in net.findall("edge[@id='13']/lane"):
        lane.set("allow", "pedestrian bus")
    for lane in net.findall("edge[@id='12']/lane"):
        lane.set("allow", "pedestrian bicycle")
    net.find("edge[@id='13']/lane[2]").set("speed", "23")
    net.write(path)
    sumo_roads.prepare(**paths)
    root = _read(paths["output_path"])
    assert root.find("links/link[@id='13']").get("modes") == "bus"
    assert root.find("links/link[@id='12']").get("modes") == "bike"
    with gzip.open(paths["output_features_path"], "rt") as stream:
        features = {row["linkId"]: row for row in csv.DictReader(stream)}
    assert float(features["-11"]["change_speed"]) == 5

    # Export drops only the bike-only link after parameter prediction. Keep its audit trail.
    root.find("links").remove(root.find("links/link[@id='12']"))
    _write(paths["output_path"], root)
    pt = tmp_path / "empty.jsonl.gz"
    pt.write_bytes(gzip.compress(b""))
    audit = tmp_path / "filtered.jsonl.gz"
    report = sumo_roads.finalize(network_path=paths["output_path"], draft_path=paths["audit_path"],
                                 pt_audit_path=pt, audit_path=audit, cap_kmh=None,
                                 removed_bike_links={"12"})
    assert report["counts"]["bike_only_links_removed"] == 1
    with gzip.open(audit, "rt") as stream:
        rows = {r["link_id"]: r for r in map(json.loads, stream)}
    assert rows["12"]["removed"] and rows["12"]["removal_reason"] == "bike_only"
    assert rows["12"]["modes_before_composition"] == "bike" and not rows["12"]["after"]["modes"]
    assert rows["13"]["after"]["modes"] == "bus"


def test_tram_track_with_explicit_bus_permission_has_no_public_road_access(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    way = osm.find("way[@id='13']")
    way.remove(way.find("tag[@k='highway']"))
    _tags(osm, "13", {"railway": "tram"})
    _write(paths["osm_path"], osm)
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path)
    for lane in net.findall("edge[@id='13']/lane"):
        lane.set("allow", "bus tram")
    net.write(path)
    native = _read(paths["network_path"])
    attrs = native.find("links/link[@id='13']/attributes")
    for name, value in (("sumo:sourceStatus", "not_road"), ("sumo:origId", "13"), ("type", "railway.tram")):
        ET.SubElement(attrs, "attribute", name=name).text = value
    _write(paths["network_path"], native)
    report = sumo_roads.prepare(**paths)
    assert report["counts"]["non_road_links"] == report["counts"]["non_road_bus_links"] == 1
    track = _read(paths["output_path"]).find("links/link[@id='13']")
    assert track.get("modes") == "bus"
    assert track.findtext("attributes/attribute[@name='type']") == "railway.tram"
    assert "13" not in {row["link_id"] for row in _rows(_finish(paths))}


def test_sumo_exclusive_lane_overlaps_osm_reservation_and_updates_model_features(tmp_path):
    paths = _inputs(tmp_path, three_lanes={"11", "12", "13", "16", "17"})
    osm = _read(paths["osm_path"])
    native = _read(paths["network_path"])
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path)
    # Berliner Ring (114787680, 166224962): SUMO index 0 is the rightmost
    # lane in travel direction. A designation without exclusion is not enough.
    for key, extra in (("11", {}), ("12", {"lanes:psv": "1"}), ("13", {"vehicle:lanes": "yes|yes|no"}),
                       ("16", {}), ("17", {"vehicle:lanes": "no|yes|yes"})):
        _tags(osm, key, {"lanes": "3", "bus:lanes": "yes|yes|designated", **extra})
        link_id = "-11" if key == "11" else key
        link = native.find(f"links/link[@id='{link_id}']")
        link.set("capacity", "2400")
        link.find("attributes/attribute[@name='sumo:allowsBus']").text = "true"
        edge = net.find(f"edge[@id='{link_id}']")
        if key != "16":
            edge[0].set("allow", "bus bicycle")
        edge[:] = reversed(edge[:])
    net.write(path)
    _write(paths["network_path"], native)
    _write(paths["osm_path"], osm)
    report = sumo_roads.prepare(**paths)
    rows = {r["link_id"]: r for r in _rows(paths["audit_path"])}
    with gzip.open(paths["output_features_path"], "rt") as stream:
        features = {row["linkId"]: row for row in csv.DictReader(stream)}
    for key, expected in (("-11", 2), ("12", 2), ("13", 2), ("16", 3), ("17", 1)):
        row = rows[key]
        assert row["general_lanes"] == row["after"]["permlanes"] == expected
        assert row["after"]["capacity"] == expected * 800
        assert int(features[key]["num_lanes"]) == expected
        # Links 18 and 19 also enter the junction at the end of 17.
        assert int(features[key]["junction_inc_lanes"]) == (5 if key == "17" else expected)
    assert rows["-11"]["evidence"]["access"]["truck"]["sumo_denied_positions"] == [3]
    assert int(features["10"]["change_num_lanes"]) == 1
    assert report["counts"]["links_with_partial_lane_restrictions"] == 4


def test_do_not_align_lane_positions_across_different_cross_sections(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    _tags(osm, "11", {"lanes": "3", "vehicle:lanes": "no|yes|yes"})
    _write(paths["osm_path"], osm)
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path)
    net.find("edge[@id='-11']/lane").set("allow", "bus bicycle")
    net.write(path)
    sumo_roads.prepare(**paths)
    row = next(r for r in _rows(paths["audit_path"]) if r["link_id"] == "-11")
    assert row["unresolved"]["lanes"]["reason"] == "sumo_osm_lane_count_mismatch"
    assert row["general_lanes"] == 1


def test_resolved_osm_motor_exceptions_override_sumo_defaults_only_for_the_permitted_modes(tmp_path):
    paths = _inputs(tmp_path)
    osm = _read(paths["osm_path"])
    native = _read(paths["network_path"])
    path = tmp_path / "sumo.net.xml"
    net = ET.parse(path)
    for key, tags in (
        ("11", {"vehicle": "no", "hgv": "yes"}),  # Reverse of driveway 210336831.
        ("12", {"vehicle": "no", "hgv": "yes", "hgv:forward": "no"}),
        ("13", {"access": "no", "motor_vehicle": "yes"}),  # Celler Straße 30426827.
        ("10", {"motorcar": "yes"}),
        ("16", {"access": "no", "motor_vehicle": "yes", "hgv": "no"}),
        ("17", {"access": "no", "motor_vehicle": "yes", "motorcar": "no"}),
        ("18", {"access": "yes"}),
        ("19", {"vehicle": "no", "hgv": "yes", "hgv:lanes": "no|no"}),
    ):
        service = key in {"10", "11", "12", "18", "19"}
        _tags(osm, key, {"highway": "service" if service else "residential", **tags})
        link_id = "-11" if key == "11" else key
        link = native.find(f"links/link[@id='{link_id}']")
        link.set("modes", "bike" if service else "bike,car,ride,truck")
        link.find("attributes/attribute[@name='sumo:allowsBus']").text = "false" if service else "true"
        for lane in net.findall(f"edge[@id='{link_id}']/lane"):
            lane.set("allow", "pedestrian delivery bicycle" if service else "emergency authority bus bicycle")
    net.write(path)
    _write(paths["network_path"], native)
    _write(paths["osm_path"], osm)
    report = sumo_roads.prepare(**paths)
    links = {link.get("id"): link.get("modes") for link in _read(paths["output_path"]).iter("link")}
    assert links["-11"] == "truck"
    assert "12" not in links and "19" not in links
    assert links["13"] == "bus,car,car_passenger,truck"
    assert links["10"] == "bike,car,car_passenger"
    assert links["16"] == "bus,car,car_passenger"
    assert links["17"] == "bus,truck"
    assert links["18"] == "bike"
    assert report["counts"]["links_with_osm_motor_exceptions"] == 5
    truck = next(r for r in _rows(_finish(paths)) if r["link_id"] == "-11")["evidence"]["access"]["truck"]
    assert truck["allowed"] and not truck["sumo_allowed"] and truck["rule"] == "hgv"
