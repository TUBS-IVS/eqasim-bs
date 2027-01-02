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
            "model_parameters_path": None,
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


@pytest.mark.parametrize(("builder", "timed"), [("pt2matsim", True), ("sumo", True), ("sumo", False)])
def test_enabled_preparation_binds_before_routing_and_after_cut(tmp_path, monkeypatch, builder, timed):
    from braunschweig.matsim.simulation import prepare
    from tests.fixtures.osm_road_network import run_off
    from tests.test_osm_lane_movements import pocket_files

    root = ET.parse(run_off.FIXTURE / "marked_pocket.osm.xml").getroot()
    way = root.find("way[@id='11']")
    ET.SubElement(way, "tag", k="maxspeed", v="60")
    if timed:
        ET.SubElement(way, "tag", k="maxspeed:conditional", v="25 @ (Tu 08:15-09:00)")
    _, net, audit = pocket_files(tmp_path, root=root)
    audit.rename(tmp_path / prepare.osm_road_attributes.STATIC_AUDIT_FILENAME)
    (tmp_path / "output.osm.gz").write_bytes(gzip.compress((tmp_path / "pocket.osm").read_bytes()))
    supply = {"car_max_freespeed_kmh": 130, "road_network_builder": builder}
    if builder == "sumo":
        supply["sumo"] = {"conversion": {"crs": run_off.CRS}}
    (tmp_path / "supply_osm_report.json").write_text(json.dumps(supply))
    inputs = {"matsim.scenario.supply.osm": (tmp_path, net.name), "data.osm.cleaned": (tmp_path, None),
              prepare.GTFS_STAGE: (tmp_path, {})}
    out = tmp_path / "prepare"
    context = run_off.FixtureContext(out, inputs, "java")
    shutil.copy(net, out / "fixture_network.xml.gz")
    (out / "fixture_transit_schedule.xml.gz").write_bytes(gzip.compress(b"<transitSchedule/>"))
    (out / "model.xml").write_text(
        '<config><module name="global"><param name="coordinateSystem" value="Atlantis"/></module>'
        '<module name="qsim"><param name="endTime" value="30:00:00"/>'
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
    routing = stage.prepare_routing_config("model.xml")
    assert routing == ("fixture_road_routing_config.xml" if timed else "model.xml")
    for name in ("model.xml", routing):
        crs = prepare.config_modules.read_param(out / name, "global", "coordinateSystem")
        assert crs == (run_off.CRS if builder == "sumo" else "Atlantis")
    stage.write_final_inputs("model.xml")
    report = json.loads((out / "fixture_osm_road_runtime_report.json").read_text())
    assert len(writer_calls) == (2 if timed else 1)
    assert "--lane-rows" in writer_calls[-1]
    if timed:
        assert "--lane-rows" not in writer_calls[0]
    assert report["condition_derivation"]["service_date"] == "2026-12-08"
    assert report["lane_binding"]["11"] == "applied"
    assert report["bound_speed_changes"] == (2 if timed else 0)


@pytest.mark.parametrize("enabled", [False, True])
def test_bus_mapper_selects_links_by_bus_access_when_enriched(tmp_path, monkeypatch, enabled):
    class MappingContext:
        def path(self, stage=None):
            return str(tmp_path)

        def stage(self, stage):
            return "network.xml.gz" if stage.endswith(".osm") else {"schedule_path": "input_schedule.xml.gz"}

        def config(self, key):
            return {"osm_road_enrichment": enabled, "matsim_threads": 1, "road_network_builder": "pt2matsim",
                    "pt2matsim_bus_precheck": False}[key]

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


def _attach_wolfsburg_exit(roads, source):
    """Place the synthetic pocket next to the real A39 split and close the test network."""
    for node in roads.findall("node"):
        node.set("lon", str(float(node.get("lon")) + 0.25))
        node.set("lat", str(float(node.get("lat")) + 0.116))
    exit_osm = ET.parse(source / "a39_wolfsburg_west.osm.xml")
    roads[:0] = exit_osm.findall("node")
    roads.extend(exit_osm.findall("way"))
    # Synthetic connectors back to the pocket also give HBS an eligible residential road.
    for way_id, start, end in (("206", "1", "3396748195"), ("207", "262390719", "1"),
                               ("208", "261861687", "1"), ("209", "8", "5"), ("210", "5", "8")):
        connector = ET.SubElement(roads, "way", id=way_id)
        ET.SubElement(connector, "nd", ref=start)
        ET.SubElement(connector, "nd", ref=end)
        ET.SubElement(connector, "tag", k="highway", v="residential")
        ET.SubElement(connector, "tag", k="oneway", v="yes")


@pytest.mark.parametrize("builder", ["pt2matsim", "sumo"])
def test_native_scenario_after_cut_freight_and_export(tmp_path, builder):
    # Only the actual converters, Java cutter, freight injector and QSim exercise the full link handoff.
    pt_jar = os.environ.get("OSM_ROAD_TEST_PT2MATSIM_JAR")
    eqasim_jar = os.environ.get("OSM_ROAD_TEST_EQASIM_JAR")
    eqasim_source = os.environ.get("OSM_ROAD_TEST_EQASIM_SOURCE")
    if not all((pt_jar, eqasim_jar, eqasim_source)):
        pytest.skip("Set OSM_ROAD_TEST_PT2MATSIM_JAR, OSM_ROAD_TEST_EQASIM_JAR and OSM_ROAD_TEST_EQASIM_SOURCE")
    if builder == "sumo" and not all(os.environ.get(key) for key in ("SUMO_HOME", "SUMO_MATSIM_CLASSPATH")):
        pytest.skip("Set SUMO_HOME and SUMO_MATSIM_CLASSPATH including the Berlin model JAR")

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
    _attach_wolfsburg_exit(roads, source)
    # Movement 16 -> 17 is a U-turn. With the restriction in place, connector
    # 209 provides an in-cordon return path. Its reverse keeps link 17
    # reachable from the south once 205 has been removed.
    restriction = ET.SubElement(roads, "relation", id="301")
    for kind, ref, role in (("way", "16", "from"), ("node", "8", "via"), ("way", "17", "to")):
        ET.SubElement(restriction, "member", type=kind, ref=ref, role=role)
    ET.SubElement(restriction, "tag", k="type", v="restriction")
    ET.SubElement(restriction, "tag", k="restriction", v="no_u_turn")
    # Keep the through continuation for residents and reserve the right branch for legal truck routing.
    ET.SubElement(roads.find("way[@id='12']"), "tag", k="hgv", v="no")
    # Make the slowdown distinguishable at QSim's one-second resolution on the short pocket.
    for key, value in (("maxspeed", "60"), ("maxspeed:conditional", "10 @ (Tu 08:15-09:00)")):
        ET.SubElement(roads.find("way[@id='11']"), "tag", k=key, v=value)
        ET.SubElement(outside, "tag", k=key, v=value)
    road_xml.write(source / "roads.osm", encoding="utf-8", xml_declaration=True)
    project = Transformer.from_crs("EPSG:4326", run_off.CRS, always_xy=True)
    home = project.transform(10.745, 52.4160)
    work = project.transform(10.7508, 52.4160)
    for name in ("facilities", "population"):
        path = source / f"{name}.xml"
        original = path.read_text(encoding="utf-8")
        original = original.replace('x="602419" y="5789905"', f'x="{home[0]}" y="{home[1]}"')
        original = original.replace('x="602931" y="5789916"', f'x="{work[0]}" y="{work[1]}"')
        path.write_text(original, encoding="utf-8")
    (source / "gtfs" / "stops.txt").write_text(
        "stop_id,stop_name,stop_lat,stop_lon\nwest,West,52.4160,10.7403\neast,North,52.4169,10.7502\n",
        encoding="utf-8")

    root = tmp_path / "work"
    run_off_jar = Path(eqasim_jar).resolve()
    inputs = run_off.materialize_inputs(root, Path(pt_jar).resolve(), run_off_jar, source)
    inputs["documentation.meta_output"] = (root, None)
    west = project.transform(10.7401, 52.4160)
    right = project.transform(10.7502, 52.4151)
    a39 = project.transform(10.7369, 52.4178)
    through = project.transform(10.7377, 52.4220)
    ramp = project.transform(10.7387, 52.4214)
    extent = box(west[0] - 400, west[1] - 250, work[0] + 150, west[1] + 850)
    inputs["data.spatial.municipalities"] = (root, gpd.GeoDataFrame(geometry=[extent], crs=run_off.CRS))
    inputs["braunschweig.data.vrb.zones"] = (root, gpd.GeoDataFrame({"zone": ["1"]}, geometry=[extent],
                                                                    crs=run_off.CRS))
    inputs["braunschweig.freight.trips"] = (root, pd.DataFrame.from_records(
        [("fixture_truck", *west, *right, 8.5 * 3600, "transit"),
         ("after_reset", *west, *right, 9.5 * 3600, "transit"),
         ("a39_through", *a39, *through, 8 * 3600, "transit"),
         ("a39_exit", *a39, *ramp, 8.5 * 3600, "transit")], columns=TRIP_COLUMNS))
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
    if builder == "sumo":
        from tests.stage_context import parameters_without_crossing_penalty

        types = Path(os.environ["SUMO_HOME"]) / "data" / "typemap"
        options.update(
            road_network_builder=builder, sumo_network_params="berlin", sumo_hbs_capacity=True,
            sumo_binary=os.environ.get("SUMO_BINARY", "netconvert"),
            sumo_minimum_version="1.24.0",  # enough for this small extract
            sumo_type_files=[str(types / name) for name in ("osmNetconvert.typ.xml", "osmNetconvertUrbanDe.typ.xml")],
            sumo_matsim_classpath=os.environ["SUMO_MATSIM_CLASSPATH"],
            model_parameters_path=parameters_without_crossing_penalty(root),
        )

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

    config = moved / "fixture_config.xml"
    network = _read_xml(moved / "fixture_network.xml.gz")
    final = {link.get("id"): link for link in network.findall("links/link")}
    assert any(_way(link) == "205" for link in _read_xml(root / "mapped/network.xml.gz").findall("links/link"))
    assert all(_way(link) != "205" for link in final.values())
    if builder == "sumo":
        assert read_param(config, "global", "coordinateSystem") == run_off.CRS
        assert network.findtext("attributes/attribute[@name='coordinateReferenceSystem']") == run_off.CRS
        # 205 is removed outside the cordon. The surviving turn ban remains
        # attached to the original directed pair through the mapper and cutter.
        turns = final["16"].findtext("attributes/attribute[@name='disallowedNextLinks']")
        assert turns and ["17"] in json.loads(turns)["car"]
        # Trucks cannot reach 16 through the only incoming link 12 (hgv=no).
        # The mapper must keep the ban until mode cleaning removes this access.
        mapped = _read_xml(root / "mapped/network.xml.gz")
        original = mapped.findtext("links/link[@id='16']/attributes/attribute[@name='disallowedNextLinks']")
        assert original and ["17"] in json.loads(original)["truck"]
        assert "truck" not in final["16"].get("modes").split(",")
        assert "truck" not in json.loads(turns)
        report = json.loads((root / "converted/supply_osm_report.json").read_text())
        passes = report["sumo"]["parameters"]["passes"]
        assert passes["berlin"]["freespeed_changed_links"] > 0
        assert passes["hbs"]["eligible_links"] > 0
        converted = _read_xml(root / "converted/network.xml.gz")
        for link_id, link in final.items():
            original = converted.find(f"links/link[@id='{link_id}']")
            for key in ("capacity", "permlanes", "freespeed"):
                assert float(link.get(key)) == pytest.approx(float(original.get(key))), (link_id, key)

    lanes = _read_xml(moved / read_param(config, "network", "laneDefinitionsFile"))
    changes = _read_xml(moved / read_param(config, "network", "inputChangeEventsFile"))
    _check_speed_reset(changes, final, builder)
    bus = _check_bus_route(_read_xml(moved / "fixture_transit_schedule.xml.gz"), final)
    boundary = pd.read_csv(root / "prepared/freight_boundary_link_summary.csv", sep=";")
    assert boundary["selected_link_endpoints"].sum() == 8
    assert boundary["nearest_node_fallback_endpoints"].sum() == 0
    inputs["matsim.simulation.prepare"] = (moved, config.name)
    simulation, _ = stage(run, "run")
    events = _read_xml(simulation / "simulation_output/output_events.xml.gz")
    _check_qsim_routes(events, final, bus)
    if builder == "sumo":
        resident = [e.get("link") for e in events if e.get("vehicle") == "resident"
                    and e.get("type") in ("vehicle enters traffic", "entered link")]
        turns = list(zip(resident, resident[1:]))
        assert ("16", "209") in turns and ("16", "17") not in turns
    _check_qsim_queues(events, final, lanes, bus)


def _read_xml(path):
    with gzip.open(path) as stream:
        return ET.parse(stream).getroot()


def _way(link):
    return link.findtext("attributes/attribute[@name='osm:way:id']")


def _check_speed_reset(changes, final, builder):
    pocket, = [link for link in final.values() if _way(link) == "11"]
    static_speed = float(pocket.get("freespeed"))
    if builder == "sumo":
        # A reset to the original posted speed must not pass as a model-speed reset.
        assert static_speed != pytest.approx(60 / 3.6)
    steps = changes.findall("{*}networkChangeEvent")
    assert [step.get("startTime") for step in steps] == ["08:15:00", "09:00:00"]
    for step, expected in zip(steps, (10 / 3.6, static_speed)):
        assert [link.get("refId") for link in step.findall("{*}link")] == [pocket.get("id")]
        speed = step.find("{*}freespeed")
        assert speed.get("type") == "absolute"
        assert float(speed.get("value")) == pytest.approx(expected)


def _check_bus_route(schedule, final):
    route, = schedule.findall("transitLine/transitRoute")
    assert route.findtext("transportMode") == "bus"
    links = [final[item.get("refId")] for item in route.findall("route/link")]
    assert [_way(link) for link in links] == ["10", "11", "14"]
    assert all(a.get("to") == b.get("from") for a, b in zip(links, links[1:]))
    assert all("bus" in link.get("modes").split(",") for link in links)
    assert "car" in links[1].get("modes").split(",")
    assert {"car", "truck"}.isdisjoint(links[-1].get("modes").split(","))
    assert {s.get("linkRefId") for s in schedule.findall("transitStops/stopFacility")} == {
        links[0].get("id"), links[-1].get("id")}
    return route.find("departures/departure").get("vehicleRefId")


def _check_qsim_routes(events, final, bus):
    def path(vehicle):
        return [final[e.get("link")] for e in events if e.get("vehicle") == vehicle
                and e.get("type") in ("vehicle enters traffic", "entered link")]

    assert any(e.get("type") == "TransitDriverStarts" and e.get("vehicleId") == bus for e in events)
    assert [_way(link) for link in path(bus)] == ["10", "11", "14"]
    prohibited, = [link for link in final.values() if _way(link) == "12"]
    assert "truck" not in prohibited.get("modes").split(",")
    assert prohibited in path("resident")
    routes = {
        "fixture_truck": ["10", "11", "13"], "after_reset": ["10", "11", "13"],
        "a39_through": ["332527832", "332527823", "263175995"],
        "a39_exit": ["332527832", "332527823", "165503265"],
    }
    for person, expected in routes.items():
        links = path(person + ":truck")
        assert [_way(link) for link in links] == expected
        assert all("truck" in link.get("modes").split(",") for link in links)
        assert any(e.get("type") == "arrival" and e.get("legMode") == "truck" and e.get("person") == person
                   and e.get("link") == links[-1].get("id") for e in events)

    def pocket_time(person):
        enter, leave = [float(e.get("time")) for e in events if e.get("vehicle") == person + ":truck"
                        and e.get("type") in ("entered link", "left link") and _way(final[e.get("link")]) == "11"]
        return leave - enter

    assert pocket_time("fixture_truck") > pocket_time("after_reset")


def _check_qsim_queues(events, final, lanes, bus):
    # Match the two queues to the actual route choices, independent of converter and lane IDs.
    for approach, branches in (
        ("11", [(bus, 1, {"12", "14"}), ("fixture_truck:truck", 1, {"12", "13"})]),
        ("332527823", [("a39_through:truck", 2, {"263175995"}), ("a39_exit:truck", 1, {"165503265"})]),
    ):
        link, = [link for link in final.values() if _way(link) == approach]
        assert float(link.get("permlanes")) == sum(count for _, count, _ in branches)
        link_id = link.get("id")
        assignment = lanes.find(f"{{*}}lanesToLinkAssignment[@linkIdRef='{link_id}']")
        queues = [lane for lane in assignment.findall("{*}lane") if lane.find("{*}leadsTo/{*}toLink") is not None]
        assert len(queues) == len(branches)
        for vehicle, count, successors in branches:
            queue, = [q for q in queues if {_way(final[t.get("refId")]) for t in q.findall("{*}leadsTo/{*}toLink")}
                      == successors]
            assert float(queue.find("{*}representedLanes").get("number")) == count
            capacity = float(queue.find("{*}capacity").get("vehiclesPerHour"))
            assert capacity == pytest.approx(float(link.get("capacity")) * count / float(link.get("permlanes")))
            if approach == "332527823":
                # Reference geometry in osm-signed-motorway-exits-2026-12-12/corridor-exits.csv.
                assert float(queue.find("{*}startsAt").get("meterFromLinkEnd")) == pytest.approx(89.08, abs=0.01)
            assert any(e.get("type") == "entered lane" and e.get("vehicle") == vehicle
                       and e.get("link") == link_id and e.get("lane") == queue.get("id") for e in events)
