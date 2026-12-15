"""Directed public transport composition and the actual pt2matsim mapping contract."""

import gzip
import json
import os
import shutil
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import network_speed_cap, sumo_transit
from matsim.scenario.supply import processed


def _link(key, start, end, way, modes, positions=(0, 1), **tags):
    link = ET.Element("link", id=key, length="250", freespeed="12", permlanes="1",
                      capacity="1381", modes=modes, **{"from": start, "to": end})
    attributes = ET.SubElement(link, "attributes")
    for name, value in {"id": way, "startIndex": positions[0], "endIndex": positions[1], **tags}.items():
        if not name.startswith("sumo:") and name != "type":
            name = "osm:way:" + name
        kind = "Integer" if name.endswith("Index") else "Long" if name.endswith(("id", "From", "To")) else "String"
        ET.SubElement(attributes, "attribute", name=name, attrib={"class": "java.lang." + kind}).text = str(value)
    return link


def _network(path, links):
    network = ET.Element("network")
    ET.SubElement(ET.SubElement(network, "attributes"), "attribute", name="coordinateReferenceSystem",
                  attrib={"class": "java.lang.String"}).text = "EPSG:25832"
    nodes = ET.SubElement(network, "nodes")
    for i, key in enumerate(sorted({link.get(side) for link in links for side in ("from", "to")})):
        ET.SubElement(nodes, "node", id=key, x=str(602400 + 250 * i), y="5789900")
    ET.SubElement(network, "links", capperiod="01:00:00").extend(links)
    path.write_bytes(gzip.compress(ET.tostring(network)))
    return path


def _read(path):
    with gzip.open(path) as stream:
        return ET.parse(stream)


def test_joined_junction_shared_tram_and_bus_only_chain(tmp_path):
    roads = _network(tmp_path / "roads.gz", [
        _link("10#0", "1", "2", 10, "car,bus"),
        _link("10#1", "2", "cluster", 10, "car,bus", (1, 2), **{"sumo:origTo": 3}),
        _link("-10", "cluster", "1", 10, "car", (2, 0), **{"sumo:origFrom": 3}),
        _link("11", "cluster", "6", 11, "bike", **{"sumo:origFrom": 4}),
        _link("12", "7", "6", 12, "bus,car"),
    ])
    pt = _network(tmp_path / "pt.gz", [
        _link("a", "1", "3", 10, "bus,car", (0, 2), highway="primary", railway="tram"),
        _link("b", "3", "1", 10, "bus,car", (2, 0), highway="primary"),
        _link("c", "4", "6", 11, "bus", highway="busway"),
        _link("d", "4", "5", 21, "bus,pt", highway="service"),
        _link("e", "5", "6", 22, "bus", highway="busway"),
        _link("f", "7", "8", 23, "bus,car", highway="primary"),
        _link("g", "1", "9", 30, "rail", railway="tram"),
        _link("h", "2", "9", 31, "rail", railway="rail"),
        _link("i", "80", "81", 32, "bus", highway="busway"),
    ])
    output = tmp_path / "result.gz"
    report = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=output)
    network = _read(output)
    links = {link.get("id"): link for link in network.iter("link")}
    assert set(links) == {"10#0", "10#1", "-10", "11", "12", "pt_d", "pt_e", "pt_g", "pt_h"}
    for key in ("10#0", "10#1"):
        assert set(links[key].get("modes").split(",")) == {"bus", "car", "tram"}
        assert links[key].findtext("attributes/attribute[@name='osm:way:railway']") == "tram"
        assert links[key].get("capacity") == "1381"
    assert links["-10"].get("modes") == "car"
    assert links["11"].get("modes") == "bike"
    assert links["pt_g"].get("from") == "1"
    assert links["pt_d"].get("from") == "cluster"
    assert links["pt_d"].findtext("attributes/attribute[@name='sumo:origFrom']") == "4"
    assert links["pt_d"].get("to") == links["pt_e"].get("from") == "5"
    assert links["pt_h"].get("from") != "2"  # A crossing is not shared track.
    assert links["pt_h"].get("modes") == "rail"
    assert links["pt_g"].get("modes") == "tram"
    assert network.findtext("attributes/attribute") == "EPSG:25832"
    nodes = [node.get("id") for node in network.iter("node")]
    assert len(set(nodes)) == len(nodes)
    assert all(link.get(side) in nodes for link in links.values() for side in ("from", "to"))
    assert report["bus_connectors_added"] == 2 and report["bus_connectors_unattached"] == 1
    assert report["bus_connectors_blocked"] == 1
    assert network_speed_cap.cap_car_freespeed(output, tmp_path / "cap.gz", 35)["car_links_capped"] == 4


def test_no_parallel_bus_bypass_on_partial_or_ambiguous_source(tmp_path):
    roads = _network(tmp_path / "roads.gz", [
        _link("1", "0", "1", 1, "car,bus"),
        _link("2", "1", "2", 2, "car"),
        _link("3", "1", "4", 3, "bike", **{"sumo:sourceStatus": "ambiguous_orig_id", "sumo:origId": "4 5"}),
    ])
    pt = _network(tmp_path / "pt.gz", [
        _link("a", "1", "3", 2, "bus", (0, 2), highway="busway"),
        _link("b", "1", "4", 4, "bus", highway="busway"),
        _link("c", "1", "5", 6, "pt", highway="service"),
    ])
    output = tmp_path / "result.gz"
    report = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=output)
    assert [link.get("id") for link in _read(output).iter("link")] == ["1", "2", "3"]
    assert report["bus_connectors_unresolved"] == 2


def test_directed_coverage_across_joined_junctions_is_diagnostic_only(tmp_path):
    # Missing positions at the start, between edges and at the end. The
    # first and last PT nodes are only recorded on the SUMO junctions.
    roads = _network(tmp_path / "roads.gz", [
        _link("10#3", "mid", "east", 10, "bus", (5, 6), **{"sumo:origFrom": 6, "sumo:origTo": 7}),
        _link("10#1", "west", "mid", 10, "bus", (1, 2), **{"sumo:origFrom": 2, "sumo:origTo": 3}),
        _link("-10#1", "mid", "west", 10, "bus", (2, 1), **{"sumo:origFrom": 3, "sumo:origTo": 2}),
        _link("-10#3", "east", "mid", 10, "bus", (6, 5), **{"sumo:origFrom": 7, "sumo:origTo": 6}),
    ])
    pt = _network(tmp_path / "pt.gz", [
        _link("b", "8", "1", 10, "bus", (7, 0), highway="busway"),
        _link("a", "1", "8", 10, "bus", (0, 7), highway="service", railway="tram"),
    ])
    raw = tmp_path / "sumo.net.xml"
    raw.write_text('<net><junction id="west"><param key="origId" value="1 2"/></junction>'
                   '<junction id="mid"><param key="origId" value="3 6"/></junction>'
                   '<junction id="east"><param key="origId" value="7 8"/></junction></net>')
    before, after = tmp_path / "before.gz", tmp_path / "after.gz"
    unknown = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=before)
    assert unknown["bus_connectors_unresolved"] == 2 and unknown["shared_track_unresolved"] == 1
    report = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=after, sumo_path=raw)
    assert report["bus_connectors_covered"] == 2
    assert report["bus_connectors_covered_via_junctions"] == 2
    assert report["shared_track_covered_via_junctions"] == 1
    assert report["bus_connectors_unresolved"] == report["shared_track_unresolved"] == 0
    assert before.read_bytes() == after.read_bytes()


@pytest.mark.parametrize("defect", ["missing_member", "ambiguous", "broken_chain", "wrong_end",
                                     "overlap", "bus_prohibited", "tram_prohibited"])
def test_joined_junction_does_not_hide_unproven_or_prohibited_sections(tmp_path, defect):
    left = _link("10#0", "1", "join", 10, "bus", (0, 2), **{"sumo:origTo": 3})
    right = _link("10#2", "other" if defect == "broken_chain" else "join", "6", 10,
                  "car" if defect == "bus_prohibited" else "bus", (4, 5),
                  **{"sumo:origFrom": 5, "sumo:allowsTram": "false" if defect == "tram_prohibited" else "true"})
    links = [left, right]
    if defect == "overlap":
        links.append(_link("10#1", "1", "join", 10, "bus", (1, 2), **{"sumo:origTo": 3}))
    roads = _network(tmp_path / "roads.gz", links)
    pt = _network(tmp_path / "pt.gz", [
        _link("a", "1", "9" if defect == "wrong_end" else "6", 10, "bus", (0, 5),
              highway="service", railway="tram"),
    ])
    raw = tmp_path / "sumo.net.xml"
    members = "3 4" if defect == "missing_member" else "3 5"
    extra = '<junction id="extra"><param key="origId" value="3 5"/></junction>' if defect == "ambiguous" else ""
    raw.write_text(f'<net><junction id="join"><param key="origId" value="{members}"/></junction>{extra}</net>')
    output = tmp_path / "result.gz"
    report = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=output, sumo_path=raw)
    assert report["bus_connectors_unresolved"] == (defect != "tram_prohibited")
    assert report["bus_connectors_blocked"] == (defect == "bus_prohibited")
    assert report["shared_track_unresolved"] == (defect != "bus_prohibited")
    assert [link.get("id") for link in _read(output).iter("link")] == [link.get("id") for link in links]


def test_native_bus_tram_way_without_highway_replaces_only_its_direction(tmp_path):
    # Like way 1054520052, SUMO splits the tramway into two bus-permitted
    # edges while pt2matsim spans both in one link. No road positions exist.
    tags = {"type": "railway.tram", "sumo:sourceStatus": "not_road", "sumo:origId": "1054520052"}
    edges = [_link("1054520052#0", "1", "2", 1054520052, "bus", **tags),
             _link("1054520052#1", "2", "joined", 1054520052, "bus", **tags, **{"sumo:origTo": 3}),
             _link("31#1", "other_join", "5", 31, "bus", **{**tags, "sumo:origId": "31"}),
             _link("-32#0", "6", "5", 32, "bus",
                   **{**tags, "sumo:origId": "32", "sumo:allowsTram": "false"})]
    for link in edges:
        for attr in link.findall("attributes/attribute"):
            if attr.get("name").startswith("osm:way:"):
                link.find("attributes").remove(attr)
    pt = _network(tmp_path / "pt.gz", [
        _link("a", "1", "3", 1054520052, "rail", (0, 5), railway="tram"),
        _link("b", "3", "1", 1054520052, "rail", (5, 0), railway="tram"),
        _link("c", "3", "4", 30, "rail", railway="tram"),
        _link("d", "4", "5", 31, "rail", railway="tram"),
        _link("e", "6", "5", 32, "rail", (1, 0), railway="tram"),
    ])
    output = tmp_path / "result.gz"
    report = sumo_transit.compose(road_path=_network(tmp_path / "road.gz", edges), pt_path=pt, output_path=output)
    links = {link.get("id"): link for link in _read(output).iter("link")}
    assert set(links) == {"1054520052#0", "1054520052#1", "31#1", "-32#0", "pt_b", "pt_c"}
    for edge in edges[:3]:
        assert set(links[edge.get("id")].get("modes").split(",")) == {"tram", "bus"}
    assert links["-32#0"].get("modes") == "bus"
    assert links["pt_c"].get("from") == links["pt_b"].get("from") == "joined"
    assert links["pt_b"].get("to") == "1"
    assert report["native_tram_links"] == 4 and report["tram_links_replaced"] == 2
    assert report["tram_links_unresolved"] == 1 and report["native_tram_blocked"] == 1


def _mapper_context(tmp_path):
    from tests.fixtures.osm_road_network import run_off

    inputs = {stage: (None, None) for stage in ("matsim.runtime.java", "matsim.runtime.maven", "matsim.runtime.git")}
    inputs["matsim.runtime.pt2matsim"] = (tmp_path / "runtime", None)
    inputs["matsim.scenario.supply.osm"] = (tmp_path, "input.xml.gz")
    inputs[run_off.GTFS_STAGE] = (tmp_path, {"schedule_path": "schedule.xml.gz"})
    context = run_off.FixtureContext(tmp_path / "mapped", inputs, "java")
    context.options.update(road_network_builder="sumo", osm_road_enrichment=True)
    processed.configure(context)
    processed.validate(context)
    return context


def test_mapper_cannot_grant_bus_access_on_intermediate_link(tmp_path, monkeypatch):
    links = [_link("first", "1", "2", 1, "car,bus"), _link("closed", "2", "3", 2, "car"),
             _link("last", "3", "4", 3, "car,bus")]
    _network(tmp_path / "input.xml.gz", links)
    schedule = gzip.compress(
        b'<transitSchedule><transitLine id="b"><transitRoute id="route"><transportMode>bus</transportMode>'
        b'<route><link refId="first"/><link refId="closed"/><link refId="last"/></route>'
        b'</transitRoute></transitLine></transitSchedule>')
    (tmp_path / "schedule.xml.gz").write_bytes(schedule)
    mapped = tmp_path / "mapped"

    def run_mapper(context, command, arguments):
        if command.endswith("CreateDefaultPTMapperConfig"):
            (mapped / arguments[0]).write_text(
                '<config><module name="PublicTransitMapping">'
                '<param name="modesToKeepOnCleanUp" value="car" /></module></config>')
        else:
            links[1].set("modes", "car,bus")
            _network(mapped / "network.xml.gz", links)
            (mapped / "schedule.xml.gz").write_bytes(schedule)

    monkeypatch.setattr(processed.pt2matsim, "run", run_mapper)
    with pytest.raises(ValueError, match="closed.*bus"):
        processed.execute(_mapper_context(tmp_path))


def test_real_mapper_uses_shared_and_dedicated_links_and_reports_an_unserved_stop(tmp_path):
    # Only the actual mapper exercises mode filtering, route construction and cleanup together.
    jar = os.environ.get("OSM_ROAD_TEST_PT2MATSIM_JAR")
    if not jar:
        pytest.skip("Set OSM_ROAD_TEST_PT2MATSIM_JAR to the project's pt2matsim shaded JAR")
    roads = _network(tmp_path / "roads.gz", [
        _link("10", "1", "2", 10, "car,bus,bike"),
        _link("11", "2", "3", 11, "car,bike"),
    ])
    pt = _network(tmp_path / "pt.gz", [
        _link("1", "1", "2", 10, "bus,car", highway="primary", railway="tram"),
        _link("2", "2", "3", 12, "bus,pt", highway="service"),
        _link("3", "2", "3", 13, "rail", railway="tram"),
        _link("4", "1", "2", 14, "rail", railway="rail"),
        _link("5", "2", "3", 15, "rail", railway="rail"),
    ])
    network = _read(roads)
    attrs = network.find("./links/link[@id='10']/attributes")
    turns = ET.SubElement(attrs, "attribute", name="disallowedNextLinks", attrib={
        "class": "org.matsim.core.network.turnRestrictions.DisallowedNextLinks"})
    turns.text = '{"car":[["11"]]}'
    roads.write_bytes(gzip.compress(ET.tostring(network.getroot())))
    sumo_transit.compose(road_path=roads, pt_path=pt, output_path=tmp_path / "input.xml.gz")
    schedule = ET.Element("transitSchedule")
    stops = ET.SubElement(schedule, "transitStops")
    for name in ("bus", "tram", "rail", "remote"):
        mode = "tram" if name == "remote" else name
        route = ET.SubElement(ET.SubElement(schedule, "transitLine", id=name), "transitRoute", id=name)
        ET.SubElement(route, "transportMode").text = mode
        profile = ET.SubElement(route, "routeProfile")
        for i, x in enumerate(("602410", "602890")):
            stop = name + str(i)
            ET.SubElement(stops, "stopFacility", id=stop, x=x, y="5790900" if name == "remote" else "5789900",
                          isBlocking="false")
            ET.SubElement(profile, "stop", refId=stop, arrivalOffset=f"00:0{2*i}:00",
                          departureOffset=f"00:0{2*i}:00", awaitDeparture="true")
        ET.SubElement(ET.SubElement(route, "departures"), "departure", id=name, departureTime="08:00:00",
                      vehicleRefId=name)
    with gzip.open(tmp_path / "schedule.xml.gz", "wb") as stream:
        stream.write(b'<?xml version="1.0" encoding="UTF-8"?>\n'
                     b'<!DOCTYPE transitSchedule SYSTEM "http://www.matsim.org/files/dtd/transitSchedule_v2.dtd">\n')
        ET.ElementTree(schedule).write(stream)

    target = tmp_path / "runtime" / "pt2matsim" / "target"
    target.mkdir(parents=True)
    shutil.copyfile(jar, target / "pt2matsim-22.3-shaded.jar")
    mapped = tmp_path / "mapped"
    processed.execute(_mapper_context(tmp_path))
    routes = {route.get("id"): [link.get("refId") for link in route.iter("link")]
              for route in _read(mapped / "schedule.xml.gz").iter("transitRoute")}
    retained = _read(mapped / "network.xml.gz").find(
        "./links/link[@id='10']/attributes/attribute[@name='disallowedNextLinks']")
    assert retained is not None
    assert retained.attrib == turns.attrib and json.loads(retained.text) == {"car": [["11"]]}
    assert routes["bus"] == ["10", "pt_2"]
    assert routes["tram"] == ["10", "pt_3"]
    assert routes["rail"] == ["pt_4", "pt_5"]
    modes = {link.get("id"): set(link.get("modes").split(","))
             for link in _read(mapped / "network.xml.gz").iter("link")}
    assert modes["10"] == {"car", "bus", "tram", "bike"}
    assert modes["11"] == {"car", "bike"}
    assert "bus" in modes["pt_2"] and modes["pt_2"].isdisjoint({"car", "truck"})
    assert all("artificial" in modes[key] for key in routes["remote"])
    report = json.loads((mapped / "supply_pt_mapping_report.json").read_text())
    assert report["artificial_links"] == len(set(routes["remote"])) > 0
    assert report["by_mode"]["tram"]["share_with_artificial"] == 0.5
    assert report["by_mode"]["bus"]["share_with_artificial"] == 0


def test_bus_tram_connector_uses_member_hidden_inside_joined_junction(tmp_path):
    # Like the junction at the end of 316682910, node 3 is not a surviving
    # incident endpoint. Its membership is recorded only on the SUMO junction.
    roads = _network(tmp_path / "roads.gz", [
        _link("10", "1", "cluster", 10, "car,bus", **{"sumo:origTo": 2}),
        _link("11", "cluster", "4", 11, "car,bus", **{"sumo:origFrom": 5}),
    ])
    pt = _network(tmp_path / "pt.gz", [
        _link("a", "1", "2", 10, "car,bus", highway="service", railway="tram"),
        _link("b", "3", "1", 10, "bus", (2, 0), highway="service", railway="tram"),
        _link("c", "3", "2", 12, "rail", railway="tram"),
        _link("d", "3", "5", 13, "bus", highway="busway"),
    ])
    raw = tmp_path / "sumo.net.xml"
    raw.write_text('<net><junction id="cluster"><param key="origId" value="2 3 5"/></junction></net>',
                   encoding="utf-8")
    output = tmp_path / "result.gz"
    report = sumo_transit.compose(road_path=roads, pt_path=pt, output_path=output, sumo_path=raw)
    links = {link.get("id"): link for link in _read(output).iter("link")}
    assert set(links) == {"10", "11", "pt_b"}
    assert links["pt_b"].get("from") == "cluster"
    assert links["pt_b"].findtext("attributes/attribute[@name='sumo:origFrom']") == "3"
    assert report["track_links_contracted"] == report["bus_connectors_contracted"] == 1
