"""Exercise the OSM road inputs through mapping, preparation and export."""

import gzip
import json
import os
import shutil
import weakref
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from matsim import output
from matsim.scenario.supply import processed


class ExportContext:
    def __init__(self, tmp_path, enabled):
        self.prepared = tmp_path / "prepared"
        self.exported = tmp_path / "exported"
        self.prepared.mkdir()
        self.exported.mkdir()
        self.values = {
            "output_prefix": "bs_",
            "output_path": str(self.exported),
            "osm_road_enrichment": enabled,
        }
        for name in ("households", "population", "vehicles", "facilities", "network", "transit_schedule",
                     "transit_vehicles"):
            (self.prepared / f"bs_{name}.xml.gz").write_bytes(name.encode())

    def config(self, key):
        return self.values.get(key, False)

    def path(self, stage):
        assert stage == "matsim.simulation.prepare"
        return str(self.prepared)

    def stage(self, stage):
        assert stage == "matsim.simulation.prepare"
        return "bs_config.xml"

    def write_config(self, *, lane_file=None, change_file=None):
        lanes = f'<param name="laneDefinitionsFile" value="{lane_file}"/>' if lane_file else ""
        changes = f'<param name="inputChangeEventsFile" value="{change_file}"/>' if change_file else ""
        config = f'<config><module name="network">{lanes}{changes}</module></config>'.encode()
        (self.prepared / self.stage("matsim.simulation.prepare")).write_bytes(config)
        return config


def test_export_moves_relative_road_inputs_with_config(tmp_path):
    context = ExportContext(tmp_path, enabled=True)
    artifacts = {"bs_lanes.xml.gz": b"lanes", "bs_link_changes.xml.gz": b"changes"}
    config = context.write_config(lane_file="bs_lanes.xml.gz", change_file="bs_link_changes.xml.gz")
    for name, content in artifacts.items():
        (context.prepared / name).write_bytes(content)
    output.execute(context)

    moved = tmp_path / "moved"
    shutil.move(context.exported, moved)
    assert (moved / "bs_config.xml").read_bytes() == config
    for name, content in artifacts.items():
        assert (moved / name).read_bytes() == content


def test_export_refuses_missing_road_input(tmp_path):
    context = ExportContext(tmp_path, enabled=True)
    context.write_config(change_file="bs_link_changes.xml.gz")
    with pytest.raises(FileNotFoundError, match="bs_link_changes.xml.gz"):
        output.execute(context)


def test_export_off_keeps_scenario_bytes(tmp_path):
    context = ExportContext(tmp_path, enabled=False)
    context.write_config()
    legacy = {path.name: path.read_bytes() for path in context.prepared.iterdir()}
    (context.prepared / "bs_lanes.xml.gz").write_bytes(b"not part of the OFF scenario")

    output.execute(context)

    assert {path.name: path.read_bytes() for path in context.exported.iterdir()} == legacy


def test_directed_provenance_rebinds_after_mapper_and_cut(tmp_path):
    from braunschweig.matsim.scenario import osm_road_runtime

    def network(path, rows):
        root = ET.Element("network")
        links = ET.SubElement(root, "links")
        for id_, way, start, end in rows:
            link = ET.SubElement(links, "link", id=id_, length="100", modes="car,truck",
                                 attrib={"from": start, "to": end})
            if way is not None:
                attrs = ET.SubElement(link, "attributes")
                ET.SubElement(attrs, "attribute", name="osm:way:id").text = way
        path.write_bytes(ET.tostring(root))
        return osm_road_runtime.read_network_links(path)

    converted = network(tmp_path / "converted.xml", [
        ("42", "1", "a", "b"), ("43", "1", "b", "a"), ("44", "1", "b", "c"), ("45", "2", "b", "d"),
        ("46", "3", "c", "d"),
    ])
    prepared = network(tmp_path / "prepared.xml", [
        ("43", "1", "a", "b"), ("42", "1", "b", "a"), ("51", "1", "b", "c"),
        ("52", "3", "c", "d"), ("53", "3", "c", "d"), ("pt-stop", None, "b", "d"),
    ])
    surviving, reasons = osm_road_runtime.rebind_links(converted, prepared)
    assert surviving == {"42": "43", "43": "42", "44": "51"}
    assert reasons == {"45": "missing", "46": "ambiguous"}


def test_cut_prunes_lane_successor_but_keeps_all_routable_movements():
    from braunschweig.matsim.scenario.osm_road_runtime import LaneBranch, RuntimeLink, bind_lane_rows

    road_modes = frozenset({"car", "truck", "bus"})
    actual = {
        "approach": RuntimeLink("20", "a", "b", 100.0, road_modes),
        "forward": RuntimeLink("21", "b", "c", 120.0, road_modes),
        "right": RuntimeLink("22", "b", "d", 50.0, road_modes),
        "pt-stop": RuntimeLink(None, "b", "s", 40.0, frozenset({"pt"})),
    }
    ids = {"old-approach": "approach", "old-forward": "forward", "old-right": "right"}
    lanes = {"old-approach": [LaneBranch(1, 25, 0.5, ("old-forward",)),
                              LaneBranch(1, 25, 0.5, ("old-right", "cut"))]}
    rows, audit = bind_lane_rows(lanes, ids, actual, {}, routed_modes={"car", "truck"})
    assert rows == [("approach", 1, 25, 0.5, "forward"), ("approach", 1, 25, 0.5, "right")]
    assert audit == {"old-approach": "applied_after_pruning"}

    # A mapped bus route needs the artificial stop connector. Neither branch offers it.
    rows, audit = bind_lane_rows(lanes, ids, actual, {"approach": {"pt-stop"}}, routed_modes={"car", "truck"})
    assert rows == []
    assert audit == {"old-approach": "uncovered_successor"}


def test_road_conditions_use_the_same_calendar_as_gtfs():
    from braunschweig.matsim.scenario.osm_road_runtime import service_date

    gtfs = {"estimated_service_day": ("2026-06-08", 2257), "selected_service_date": "2026-06-12"}
    assert service_date("dayWithMostServices", gtfs) == date(2026, 6, 12)
    assert service_date("20261208", gtfs) == date(2026, 12, 8)
    assert service_date("all", gtfs) is None
    assert service_date("dayWithMostTrips", gtfs) == date(2026, 6, 12)
    with pytest.raises(ValueError, match="selected_service_date"):
        service_date("dayWithMostServices", {"estimated_service_day": ("2026-06-08", 2257)})


def test_enabled_preparation_binds_before_routing_and_after_cut(tmp_path, monkeypatch):
    from braunschweig.matsim.simulation import prepare
    from tests.fixtures.osm_road_network import run_off
    from tests.test_osm_lane_movements import pocket_files

    root = ET.parse(run_off.FIXTURE / "marked_pocket.osm.xml").getroot()
    way = root.find("way[@id='11']")
    for key, value in (("maxspeed", "60"), ("maxspeed:conditional", "25 @ (Tu 08:15-09:00)")):
        ET.SubElement(way, "tag", k=key, v=value)
    _, net, audit = pocket_files(tmp_path, root=root)
    audit.rename(tmp_path / prepare.osm_road_attributes.STATIC_AUDIT_FILENAME)
    (tmp_path / "output.osm.gz").write_bytes(gzip.compress((tmp_path / "pocket.osm").read_bytes()))
    (tmp_path / "supply_osm_report.json").write_text('{"car_max_freespeed_kmh":130}')
    inputs = {"matsim.scenario.supply.osm": (tmp_path, net.name), "data.osm.cleaned": (tmp_path, None),
              prepare.GTFS_STAGE: (tmp_path, {})}
    out = tmp_path / "prepare"
    context = run_off.FixtureContext(out, inputs, "java")
    shutil.copy(net, out / "fixture_network.xml.gz")
    (out / "fixture_transit_schedule.xml.gz").write_bytes(gzip.compress(b"<transitSchedule/>"))
    (out / "model.xml").write_text(
        '<config><module name="qsim"><param name="endTime" value="30:00:00"/>'
        '<param name="mainMode" value="car,truck"/></module><module name="travelTimeCalculator">'
        '<param name="travelTimeBinSize" value="900"/></module></config>')
    writer_calls = []
    sources = []
    read_source = prepare.osm_road_source.read_osm_source

    class TrackedSource(prepare.osm_road_source.OsmSource):
        pass

    def track_source(path):
        data = read_source(path)
        tracked = TrackedSource(data.nodes, data.ways, data.restrictions)
        sources.append(weakref.ref(tracked))
        return tracked

    def native_writer(ctx, command, args):
        assert len(sources) == 1 and sources[0]() is None
        writer_calls.append(args)

    monkeypatch.setattr(prepare.osm_road_source, "read_osm_source", track_source)
    monkeypatch.setattr(prepare.eqasim, "run", native_writer)
    stage = prepare._OsmRoadPreparation(context)
    assert not sources
    assert stage.prepare_routing_config("model.xml") == "fixture_road_routing_config.xml"
    stage.write_final_inputs("model.xml")
    report = json.loads((out / "fixture_osm_road_runtime_report.json").read_text())
    assert len(writer_calls) == 2 and "--lane-rows" not in writer_calls[0] and "--lane-rows" in writer_calls[1]
    assert report["condition_derivation"]["service_date"] == "2026-12-08"
    assert report["lane_binding"]["11"] == "applied"
    assert report["bound_speed_changes"] == 2


@pytest.mark.parametrize("enabled", [False, True])
def test_bus_mapper_selects_links_by_bus_access_when_enriched(tmp_path, monkeypatch, enabled):
    class MappingContext:
        def path(self, stage=None):
            return str(tmp_path)

        def stage(self, stage):
            return "network.xml.gz" if stage.endswith(".osm") else {"schedule_path": "input_schedule.xml.gz"}

        def config(self, key):
            return {"osm_road_enrichment": enabled, "matsim_threads": 1, "road_network_builder": "pt2matsim"}[key]

    def run_mapper(context, command, arguments):
        directory = Path(context.path())
        if command.endswith("CreateDefaultPTMapperConfig"):
            (directory / arguments[0]).write_text(
                '<config><module name="PublicTransitMapping">'
                '<param name="modesToKeepOnCleanUp" value="car" />'
                '<parameterset type="transportModeAssignment">'
                '<param name="networkModes" value="car,bus" /><param name="scheduleMode" value="bus" />'
                '</parameterset></module></config>', encoding="utf-8")
        else:
            (directory / "network.xml.gz").touch()
            (directory / "schedule.xml.gz").touch()

    monkeypatch.setattr(processed.pt2matsim, "run", run_mapper)
    assert processed.execute(MappingContext()) == {"network_path": "network.xml.gz", "schedule_path": "schedule.xml.gz"}
    params = {param.get("name"): param.get("value") for param in ET.parse(tmp_path / "config.xml").iter("param")}
    assert params["networkModes"] == ("bus" if enabled else "car,bus")
    assert set(params["modesToKeepOnCleanUp"].split(",")) == ({"car", "car_passenger", "truck", "bus"} if enabled
                                                           else {"car", "car_passenger", "truck"})


def test_native_scenario_after_cut_freight_and_export(tmp_path):
    pt_jar = os.environ.get("OSM_ROAD_TEST_PT2MATSIM_JAR")
    eqasim_jar = os.environ.get("OSM_ROAD_TEST_EQASIM_JAR")
    eqasim_source = os.environ.get("OSM_ROAD_TEST_EQASIM_SOURCE")
    if not all((pt_jar, eqasim_jar, eqasim_source)):
        pytest.skip("Set OSM_ROAD_TEST_PT2MATSIM_JAR, OSM_ROAD_TEST_EQASIM_JAR and OSM_ROAD_TEST_EQASIM_SOURCE")

    import geopandas as gpd
    import pandas as pd
    from pyproj import Transformer
    from shapely.geometry import box

    from braunschweig.data.transit import cut_schedule
    from braunschweig.freight.trips import TRIP_COLUMNS
    from braunschweig.matsim.config_modules import read_param, set_param
    from braunschweig.matsim.scenario import supply_gtfs
    from braunschweig.matsim.simulation import prepare
    from matsim.scenario.supply import osm
    from matsim.simulation import run
    from tests.fixtures.osm_road_network import run_off

    source = tmp_path / "source"
    shutil.copytree(run_off.FIXTURE, source)
    road_xml = ET.parse(source / "marked_pocket.osm.xml")
    roads = road_xml.getroot()
    # An additional road extends past the small cordon without taking part in any trip.
    roads.insert(0, ET.Element("node", id="107", lat="52.3000", lon="10.5250"))
    outside = ET.SubElement(roads, "way", id="205")
    ET.SubElement(outside, "nd", ref="8")
    ET.SubElement(outside, "nd", ref="107")
    ET.SubElement(outside, "tag", k="highway", v="primary")
    # Keep the through continuation for residents and reserve the right branch for legal truck routing.
    ET.SubElement(roads.find("way[@id='12']"), "tag", k="hgv", v="no")
    for key, value in (("maxspeed", "60"), ("maxspeed:conditional", "25 @ (Tu 08:15-09:00)")):
        ET.SubElement(roads.find("way[@id='11']"), "tag", k=key, v=value)
        ET.SubElement(outside, "tag", k=key, v=value)
    road_xml.write(source / "roads.osm", encoding="utf-8", xml_declaration=True)
    project = Transformer.from_crs("EPSG:4326", run_off.CRS, always_xy=True)
    home = project.transform(10.491, 52.3000)
    work = project.transform(10.5008, 52.3000)
    for name in ("facilities", "population"):
        path = source / f"{name}.xml"
        original = path.read_text(encoding="utf-8")
        original = original.replace('x="602419" y="5789905"', f'x="{home[0]}" y="{home[1]}"')
        original = original.replace('x="602931" y="5789916"', f'x="{work[0]}" y="{work[1]}"')
        path.write_text(original, encoding="utf-8")
    (source / "gtfs" / "stops.txt").write_text(
        "stop_id,stop_name,stop_lat,stop_lon\nwest,West,52.3000,10.4903\neast,North,52.3009,10.5002\n",
        encoding="utf-8")

    root = tmp_path / "work"
    run_off_jar = Path(eqasim_jar).resolve()
    inputs = run_off.materialize_inputs(root, Path(pt_jar).resolve(), run_off_jar, source)
    inputs["documentation.meta_output"] = (root, None)
    west = project.transform(10.4901, 52.3000)
    right = project.transform(10.5002, 52.2991)
    extent = box(west[0] - 100, west[1] - 250, work[0] + 150, west[1] + 250)
    inputs["data.spatial.municipalities"] = (root, gpd.GeoDataFrame(geometry=[extent], crs=run_off.CRS))
    inputs["braunschweig.freight.trips"] = (root, pd.DataFrame.from_records(
        [("fixture_truck", *west, *right, 8.5 * 3600, "transit")], columns=TRIP_COLUMNS))
    export = root / "export"
    export.mkdir()
    options = {
        "gtfs_date": "dayWithMostServices",
        "osm_road_enrichment": True, "freight_enabled": True, "freight_boundary_link_maximum_fallback_share": 0.0,
        "eqasim_source_path": str(Path(eqasim_source).resolve()),
        "cordon_enabled": True, "cordon_network_buffer_fraction": 0.0,
        "run_matsim": False, "write_jar": False, "output_path": str(export),
        "matsim_last_iteration": 0, "simwrapper_dashboards": False,
    }

    def stage(module, dirname):
        path = root / dirname
        context = run_off.FixtureContext(path, inputs, "java")
        context.options.update(options)
        module.configure(context)
        return path, module.execute(context)

    inputs["matsim.scenario.supply.osm"] = stage(osm, "converted")
    inputs[run_off.GTFS_STAGE] = stage(supply_gtfs, "timetable")
    inputs["matsim.scenario.supply.processed"] = stage(processed, "mapped")
    inputs["braunschweig.data.transit.cut_schedule"] = stage(cut_schedule, "cut_timetable")
    inputs["matsim.simulation.prepare"] = stage(prepare, "prepared")
    # Exercise physical bus traffic in this small smoke. The production eqasim engine uses the timetable.
    set_param(root / "prepared" / "fixture_config.xml", "eqasim", "useScheduleBasedTransport", "false")
    stage(output, "output_stage")
    moved = root / "moved"
    shutil.move(export, moved)

    def links(path):
        with gzip.open(path) as stream:
            return {link.get("id"): link for link in ET.parse(stream).findall("./links/link")}

    def way(link):
        return link.findtext("./attributes/attribute[@name='osm:way:id']")

    mapped = links(root / "mapped" / "network.xml.gz")
    final = links(moved / "fixture_network.xml.gz")
    assert any(way(link) == "205" for link in mapped.values())
    assert all(way(link) != "205" for link in final.values())
    assert any(way(link) == "14" and "bus" in link.get("modes").split(",") for link in final.values())
    prohibited = next(link for link in final.values() if way(link) == "12")
    assert "truck" not in prohibited.get("modes").split(",")
    with gzip.open(moved / "fixture_transit_schedule.xml.gz") as stream:
        schedule = ET.parse(stream)
    for route in schedule.findall("./transitLine/transitRoute/route"):
        route_links = [final[item.get("refId")] for item in route.findall("link")]
        assert route_links
        assert all(a.get("to") == b.get("from") for a, b in zip(route_links, route_links[1:]))
    assert all(stop.get("linkRefId") in final for stop in schedule.findall("./transitStops/stopFacility"))

    config = moved / "fixture_config.xml"
    lane_name = read_param(config, "network", "laneDefinitionsFile")
    assert lane_name is not None and (moved / lane_name).is_file()
    inputs["matsim.simulation.prepare"] = (moved, config.name)
    simulation, _ = stage(run, "run")
    with gzip.open(simulation / "simulation_output" / "output_events.xml.gz") as stream:
        events = ET.parse(stream).getroot()
    assert any(event.get("type") == "arrival" and event.get("legMode") == "truck"
               and event.get("person") == "fixture_truck" for event in events)
    assert any(event.get("type") == "TransitDriverStarts" for event in events)
    change_name = read_param(config, "network", "inputChangeEventsFile")
    assert change_name is not None and (moved / change_name).is_file()
    with gzip.open(moved / change_name) as stream:
        change_root = ET.parse(stream).getroot()
    changed_ids = {item.attrib["refId"] for item in change_root.iter() if item.tag.split("}")[-1] == "link"}
    assert changed_ids == {link_id for link_id, link in final.items() if way(link) == "11"}
