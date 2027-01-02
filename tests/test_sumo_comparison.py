"""Compare the four road configurations through real mapping and scenario preparation."""

import gzip
import hashlib
import json
import math
import os
import shutil
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from braunschweig.matsim.config_modules import read_param
from braunschweig.matsim.scenario import osm_road_runtime, supply_gtfs
from braunschweig.matsim.simulation import prepare
from braunschweig.synpp_tokens import input_file_sha256
from matsim.scenario.supply import osm, processed
from tests.fixtures.osm_road_network import run_off as case
from tests.stage_context import parameters_without_crossing_penalty


FIXTURE = Path(__file__).parent / "fixtures" / "sumo_comparison"
VARIANTS = {
    "pt2_corrected": {"osm_road_enrichment": True},
    "pt2_control": {"osm_road_enrichment": False},
    "sumo_native": {"osm_road_enrichment": True, "road_network_builder": "sumo",
                    "sumo_network_params": "native", "sumo_hbs_capacity": False},
    "sumo_berlin_hbs": {"osm_road_enrichment": True, "road_network_builder": "sumo",
                        "sumo_network_params": "berlin", "sumo_hbs_capacity": True},
}
REQUIRED_ENV = (
    "OSM_ROAD_TEST_PT2MATSIM_JAR", "OSM_ROAD_TEST_EQASIM_JAR", "OSM_ROAD_TEST_EQASIM_SOURCE",
    "SUMO_HOME", "SUMO_MATSIM_CLASSPATH",
)


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _xml(path):
    with gzip.open(path, "rb") as stream:
        return ET.parse(stream)


def _network(path):
    root = _xml(path)
    nodes = {node.attrib["id"] for node in root.findall("./nodes/node")}
    links = {}
    for link in root.findall("./links/link"):
        link_id = link.attrib["id"]
        start, end = link.attrib["from"], link.attrib["to"]
        assert link_id not in links and {start, end} <= nodes, (path, link_id)
        tags = {attr.attrib["name"]: attr.text for attr in link.findall("./attributes/attribute")}
        length, speed, capacity, lanes = (float(link.attrib[key]) for key in
                                          ("length", "freespeed", "capacity", "permlanes"))
        assert all(math.isfinite(value) and value > 0 for value in (length, speed, capacity, lanes)), (path, link_id)
        modes = sorted(link.attrib["modes"].split(","))
        links[link_id] = {
            "from_node": start, "to_node": end,
            "osm_way_id": tags.get("osm:way:id") or tags.get("origid") or link.get("origid"),
            "osm_from": tags.get("sumo:origFrom", start),
            "osm_to": tags.get("sumo:origTo", end),
            "osm_start_index": tags.get("osm:way:startIndex"),
            "osm_end_index": tags.get("osm:way:endIndex"),
            "modes": modes, "length_m": length, "freespeed_m_s": speed,
            "free_flow_time_s": length / speed, "capacity_veh_h": capacity, "lanes": lanes,
        }
    return {
        "node_count": len(nodes), "link_count": len(links), "links": links,
        "link_count_by_mode": dict(Counter(mode for link in links.values() for mode in link["modes"])),
        "artificial_link_ids": sorted(link_id for link_id, link in links.items() if "artificial" in link["modes"]),
        "links_without_osm_way": sorted(link_id for link_id, link in links.items() if not link["osm_way_id"]),
    }


def _route_path(link_ids, links, mode):
    assert link_ids and all(link_id in links for link_id in link_ids), (mode, link_ids)
    path = [links[link_id] for link_id in link_ids]
    assert all(a["to_node"] == b["from_node"] for a, b in zip(path, path[1:])), (mode, link_ids)
    assert all(mode in link["modes"] for link in path), (mode, link_ids)
    return {
        "link_ids": link_ids, "osm_way_ids": [link["osm_way_id"] for link in path],
        "artificial_link_ids": [link_id for link_id in link_ids if "artificial" in links[link_id]["modes"]],
    }


def _transit(path, links):
    schedule = _xml(path)
    stops = {stop.attrib["id"]: stop.attrib["linkRefId"] for stop in schedule.findall("./transitStops/stopFacility")}
    assert set(stops.values()) <= links.keys()
    routes = {}
    for line in schedule.findall("transitLine"):
        for route in line.findall("transitRoute"):
            mode = route.findtext("transportMode")
            link_ids = [link.attrib["refId"] for link in route.findall("./route/link")]
            entry = _route_path(link_ids, links, mode)
            profile = route.findall("./routeProfile/stop")
            stop_links = [stops[stop.attrib["refId"]] for stop in profile]
            assert stop_links == [link_ids[0], link_ids[-1]], (path, line.attrib["id"], stop_links)
            key = line.attrib["id"], route.attrib["id"], mode
            assert key not in routes
            routes[key] = {
                **entry, "line_id": key[0], "route_id": key[1], "mode": mode, "stop_link_ids": stop_links,
                "arrival_offsets": [stop.attrib["arrivalOffset"] for stop in profile],
                "departure_times": [departure.attrib["departureTime"]
                                    for departure in route.findall("./departures/departure")],
            }
    assert set(routes) == {("line", "trip", "bus"), ("tram", "tramtrip", "tram")}, path
    for entry in routes.values():
        assert entry["departure_times"] == ["08:00:00"] and entry["arrival_offsets"] == ["00:00:00", "00:02:00"]
    return [routes[key] for key in sorted(routes)]


def _stage(module, folder, inputs, java, options):
    context = case.FixtureContext(folder, inputs, java)
    context.options.update(options)
    module.configure(context)
    if module is osm:
        _write_json(folder / "validation_token.json", module.validate(context))
    return folder, module.execute(context)


def _prepared(folder, config):
    prepared = _network(folder / "fixture_network.xml.gz")
    prepared["transit_routes"] = _transit(folder / "fixture_transit_schedule.xml.gz", prepared["links"])
    prepared["config_crs"] = read_param(folder / config, "global", "coordinateSystem")
    population = _xml(folder / "fixture_population.xml.gz")
    legs = population.findall("./person[@id='resident']/plan[@selected='yes']/leg[@mode='car']")
    assert len(legs) == 2, root
    prepared["car_legs"] = []
    for leg in legs:
        route = leg.find("route[@type='links']")
        assert route is not None, (root, leg.attrib)
        link_ids = route.text.split()
        assert (link_ids[0], link_ids[-1]) == (route.attrib["start_link"], route.attrib["end_link"])
        prepared["car_legs"].append({
            **_route_path(link_ids, prepared["links"], "car"),
            "departure_time": leg.attrib["dep_time"], "travel_time": leg.attrib["trav_time"],
            "distance_m": float(route.attrib["distance"]),
        })
    return prepared


def _check_routes_and_rights(variant, network):
    bus, tram = network["transit_routes"]
    control = variant == "pt2_control"
    is_sumo = variant.startswith("sumo_")
    assert bus["osm_way_ids"] == (["201", "202"] if control else ["201", "204"])
    assert not bus["artificial_link_ids"]
    if is_sumo:
        assert tram["osm_way_ids"] == ["901", "902"]
        assert not network["artificial_link_ids"]
    else:
        assert len(tram["artificial_link_ids"]) == len(network["artificial_link_ids"]) == 3

    links = network["links"].values()
    approach = {link["osm_from"]: link for link in links if link["osm_way_id"] == "201"}
    assert {start: link["lanes"] for start, link in approach.items()} == {"101": 2, "103": 1}
    assert approach["101"]["freespeed_m_s"] > approach["103"]["freespeed_m_s"]
    assert approach["101"]["freespeed_m_s"] <= 130 / 3.6

    bus_only = [link for link in links if link["osm_way_id"] == "204"]
    main_road = [link for link in links if link["osm_way_id"] == "202"]
    assert {(link["osm_from"], link["osm_to"]) for link in main_road} == {("103", "104"), ("104", "103")}
    assert all("car" in link["modes"] for link in main_road)
    assert all("truck" not in link["modes"] for link in main_road)
    if control:
        assert not bus_only
    else:
        assert len(bus_only) == 1
        assert {"bus", "car", "truck"} & set(bus_only[0]["modes"]) == {"bus"}
        assert all("bus" not in link["modes"] for link in main_road)


@pytest.fixture(scope="module")
def comparison_inputs(tmp_path_factory):
    missing = [key for key in REQUIRED_ENV if not os.environ.get(key)]
    if missing:
        pytest.skip("Set " + ", ".join(missing) + " to run the four-variant comparison")

    root = tmp_path_factory.mktemp("sumo_comparison")
    source = root / "source"
    (source / "gtfs").mkdir(parents=True)
    for file in ("facilities.xml", "population.xml", "households.xml", "vehicles.xml"):
        shutil.copyfile(case.FIXTURE / file, source / file)
    for file in ("agency.txt", "calendar.txt"):
        shutil.copyfile(case.FIXTURE / "gtfs" / file, source / "gtfs" / file)
    shutil.copyfile(FIXTURE / "roads.osm", source / "roads.osm")
    for file in (FIXTURE / "gtfs").glob("*.txt"):
        shutil.copyfile(file, source / "gtfs" / file.name)
    pt_jar = Path(os.environ["OSM_ROAD_TEST_PT2MATSIM_JAR"]).resolve(strict=True)
    eqasim_jar = Path(os.environ["OSM_ROAD_TEST_EQASIM_JAR"]).resolve(strict=True)
    inputs = case.materialize_inputs(root / "inputs", pt_jar, eqasim_jar, source)
    java = os.environ.get("OSM_ROAD_TEST_JAVA", "java")
    eqasim_source = Path(os.environ["OSM_ROAD_TEST_EQASIM_SOURCE"]).resolve(strict=True)
    context = case.FixtureContext(root / "timetable", inputs, java)
    supply_gtfs.configure(context)
    timetable = supply_gtfs.execute(context)
    inputs[case.GTFS_STAGE] = (root / "timetable", timetable)
    service_date = case.OPTIONS["gtfs_date"]
    _write_json(root / "inputs.json", {
        "service_date": osm_road_runtime.service_date(service_date, timetable).isoformat(),
        "crs": case.CRS, "random_seed": case.OPTIONS["random_seed"], "variants": VARIANTS,
        "java": java, "eqasim_source": str(eqasim_source),
        "input_sha256": {file.relative_to(source).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                         for file in source.rglob("*") if file.is_file()},
        "jars": {
            label: {"path": str(path), "sha256": input_file_sha256(path, label)}
            for label, path in (("pt2matsim", pt_jar), ("eqasim", eqasim_jar))
        },
    })
    return root, inputs, java, eqasim_source


@pytest.mark.parametrize("variant", VARIANTS)
def test_sumo_variant_comparison(variant, comparison_inputs):
    workspace, common_inputs, java, eqasim_source = comparison_inputs
    inputs = common_inputs.copy()
    root = workspace / variant
    root.mkdir()
    settings = VARIANTS[variant]
    options = {**settings, "eqasim_source_path": str(eqasim_source)}
    is_sumo = settings.get("road_network_builder") == "sumo"
    if is_sumo:
        sumo_home = Path(os.environ["SUMO_HOME"])
        netconvert = "netconvert.exe" if os.name == "nt" else "netconvert"
        options.update(
            sumo_binary=os.environ.get("SUMO_BINARY", str(sumo_home / "bin" / netconvert)),
            sumo_minimum_version="1.24.0",  # enough for this small extract
            sumo_matsim_classpath=os.environ["SUMO_MATSIM_CLASSPATH"],
            sumo_type_files=[str(sumo_home / "data" / "typemap" / name)
                             for name in ("osmNetconvert.typ.xml", "osmNetconvertUrbanDe.typ.xml")],
        )
    if settings.get("sumo_network_params") == "berlin":
        options["model_parameters_path"] = parameters_without_crossing_penalty(root)
    converted_dir, converted_file = _stage(osm, root / "converted", inputs, java, options)
    inputs["matsim.scenario.supply.osm"] = (converted_dir, converted_file)
    mapped_dir, mapped_files = _stage(processed, root / "mapped", inputs, java, options)
    inputs["matsim.scenario.supply.processed"] = (mapped_dir, mapped_files)

    converted = _network(converted_dir / converted_file)
    mapped = _network(mapped_dir / mapped_files["network_path"])
    mapped["transit_routes"] = _transit(mapped_dir / mapped_files["schedule_path"], mapped["links"])
    supply_report = json.loads((converted_dir / "supply_osm_report.json").read_text(encoding="utf-8"))
    result = {"converted": converted, "mapped": mapped, "supply_report": supply_report}
    report_file = root / "comparison.json"
    _write_json(report_file, result)
    assert supply_report["road_network_builder"] == settings.get("road_network_builder", "pt2matsim")
    _check_routes_and_rights(variant, mapped)

    if is_sumo:
        assert not mapped["links_without_osm_way"]
        assert mapped["links"] == converted["links"]
        passes = supply_report["sumo"]["parameters"]["passes"]
        if variant == "sumo_berlin_hbs":
            assert passes["berlin"]["freespeed_changed_links"] > 0
            assert passes["hbs"]["eligible_links"] == passes["hbs"]["capacity_decreased_links"] == 2
            assert passes["hbs"]["capacity_increased_links"] == 0
        else:
            assert passes == {}

    prepared = _prepared(*_stage(prepare, root / "prepared", inputs, java, options))
    result["prepared"] = prepared
    _write_json(report_file, result)
    _check_routes_and_rights(variant, prepared)
    assert mapped["transit_routes"] == prepared["transit_routes"]
    if is_sumo:
        assert prepared["config_crs"] == case.CRS
        for link_id, before in mapped["links"].items():
            after = prepared["links"][link_id]
            for attribute in ("lanes", "freespeed_m_s", "capacity_veh_h"):
                assert before[attribute] == after[attribute], (link_id, attribute)
