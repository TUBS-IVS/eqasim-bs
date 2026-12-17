import gzip
import json
import xml.etree.ElementTree as ET

import pytest

from braunschweig.matsim.scenario import osm_road_attributes as attributes
from matsim.scenario.supply import osm as osm_stage


DEFAULTS = attributes.RoadClassDefaults(30 / 3.6, 1, 1000, False)
MODES = {"car", "car_passenger", "bus"}

CONVERTER_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE config SYSTEM "http://www.matsim.org/files/dtd/config_v2.dtd">
<config>
<module name="OsmConverter">
    <param name="scaleMaxSpeed" value="false" />
    <param name="outputNetworkFile" value="null" />
    <parameterset type="wayDefaultParams">
        <param name="osmKey" value="highway" />
        <param name="osmValue" value="unclassified" />
        <param name="lanes" value="1.0" />
        <param name="freespeed" value="6.944444444444445" />
        <param name="freespeedFactor" value="1.0" />
        <param name="laneCapacity" value="600.0" />
        <param name="oneway" value="false" />
        <param name="allowedTransportModes" value="car" />
    </parameterset>
</module>
</config>
"""


def derive(tags, direction="forward"):
    return attributes.derive_attributes(tags, direction, DEFAULTS, MODES)


@pytest.mark.parametrize("value,expected_kmh", [
    ("15kmh", 15), ("DE:urban", 50), ("DE:rural", 100),
    ("DE:living_street", 10), ("walk", 10), ("none", 200),
    ("70", 70), ("30 mph", 30 / 2.237 * 3.6),
])
def test_speed_uses_the_directed_tag_before_the_way_value(value, expected_kmh):
    result = derive({"maxspeed": "40", "maxspeed:backward": value}, "backward")
    assert result.freespeed_ms * 3.6 == pytest.approx(expected_kmh)
    assert result.evidence["freespeed"]["rule"] == "maxspeed:backward"


@pytest.mark.parametrize("value", ["sign", "signals"])
def test_symbolic_speed_records_unresolved_value_and_uses_supported_fallback(value):
    result = derive({"maxspeed": "50", "maxspeed:forward": value})
    assert result.freespeed_ms == pytest.approx(50 / 3.6)
    assert result.unresolved["maxspeed:forward"]["value"] == value

    result = derive({"maxspeed": value})
    assert result.freespeed_ms == DEFAULTS.freespeed_ms
    assert result.evidence["freespeed"]["kind"] == "defaulted"
    assert result.unresolved["maxspeed"]["value"] == value


def test_directional_reservation_applies_without_directional_total_and_psv_overlaps_bus():
    tags = {"lanes": "4", "lanes:bus:forward": "1", "lanes:psv:forward": "1"}
    forward = derive(tags)
    backward = derive(tags, "backward")
    assert (forward.total_lanes, forward.general_lanes, forward.capacity_veh_per_h) == (2, 1, 1000)
    assert (backward.total_lanes, backward.general_lanes, backward.capacity_veh_per_h) == (2, 2, 2000)
    assert "bus" in forward.modes


def test_two_way_total_accounts_for_tagged_opposing_and_center_lanes():
    tags = {"lanes": "6", "lanes:forward": "2", "lanes:both_ways": "1"}
    assert derive(tags).total_lanes == 2
    assert derive(tags, "backward").total_lanes == 3


def test_reverse_one_way_uses_total_and_takes_hgv_access_from_reverse_tags():
    result = derive({"oneway": "-1", "lanes": "3", "hgv": "yes", "hgv:backward": "no"}, "backward")
    assert result.total_lanes == 3
    assert result.capacity_veh_per_h == 3000
    assert "truck" not in result.modes
    assert "car" in result.modes
    assert result.evidence["access"]["truck"]["rule"] == "hgv:backward"


def test_conditional_reservation_is_forwarded_without_changing_unconditional_access():
    key = "lanes:psv:conditional"
    result = derive({"oneway": "yes", "lanes": "3", "lanes:bus": "1", key: "2 @ (Mo-Fr 06:00-10:00)"})
    assert result.general_lanes == 2
    assert result.conditional_tags == {key: "2 @ (Mo-Fr 06:00-10:00)"}


def test_bus_only_way_keeps_capacity_and_never_grants_car_or_truck_access():
    result = derive({"oneway": "yes", "lanes": "2", "motor_vehicle": "no", "psv": "yes"})
    assert result.modes == {"bus"}
    assert (result.general_lanes, result.network_lanes, result.capacity_veh_per_h) == (0, 2, 2000)


def test_lane_access_vectors_count_the_union_of_reserved_positions():
    result = derive({"oneway": "yes", "lanes": "3", "motor_vehicle:lanes": "yes|no|no",
                     "bus:lanes": "yes|designated|no", "psv:lanes": "yes|designated|designated"})
    assert (result.total_lanes, result.general_lanes, result.capacity_veh_per_h) == (3, 1, 1000)


def test_bus_designation_alone_does_not_make_a_lane_exclusive():
    result = derive({"oneway": "yes", "lanes": "2", "bus:lanes": "yes|designated"})
    assert result.general_lanes == 2


def test_all_lanes_reserved_for_psv_keeps_bus_only_capacity():
    result = derive({"oneway": "yes", "lanes": "1", "lanes:psv": "1"})
    assert result.modes == {"bus"}
    assert result.general_lanes == 0
    assert result.capacity_veh_per_h == 1000


def test_hgv_can_be_restricted_by_lane_without_removing_car_access():
    result = derive({"oneway": "yes", "lanes": "2", "hgv:lanes": "no|no"})
    assert result.modes == {"car", "car_passenger", "bus"}
    assert result.general_lanes == 2


def test_lone_taxi_lane_does_not_grant_bus_access():
    result = derive({"oneway": "yes", "lanes": "1", "lanes:taxi": "1"})
    assert result.modes == set()


def test_context_dependent_exception_does_not_open_a_closed_road():
    result = derive({"access": "no", "psv": "destination"})
    assert result.modes == set()
    assert result.unresolved["psv"]["value"] == "destination"


def test_native_busway_class_uses_the_generated_unclassified_defaults(tmp_path):
    config = tmp_path / "config.xml"
    config.write_text(attributes.add_busway_defaults(CONVERTER_TEMPLATE), encoding="utf-8")
    root = ET.parse(config)
    busway_row, = [row for row in root.findall(".//parameterset")
                  if row.find("param[@name='osmValue']").get("value") == "busway"]
    assert busway_row.find("param[@name='allowedTransportModes']").get("value") == "bus"
    defaults = attributes.read_class_defaults(config)
    assert defaults["busway"] == defaults["unclassified"]
    result = attributes.derive_attributes({"highway": "busway"}, "forward", defaults["busway"], {"bus"})
    assert result.modes == {"bus"}
    assert result.capacity_veh_per_h == 600


def test_network_audit_records_an_unresolved_way_and_preserves_a_nonroad_link(tmp_path):
    source = tmp_path / "source.xml.gz"
    output = tmp_path / "network.xml.gz"
    audit = tmp_path / "audit.jsonl.gz"
    with gzip.open(source, "wt", encoding="utf-8") as handle:
        handle.write("""<network><nodes><node id="a" x="0" y="0"/></nodes>
            <links capperiod="01:00:00">
              <link id="road" from="a" to="a" length="10" freespeed="12" capacity="1000" permlanes="1"
                    modes="car,bus"><attributes><attribute name="x">y</attribute></attributes></link>
              <link id="rail" from="a" to="a" length="10" freespeed="40" capacity="1000" permlanes="1"
                    modes="rail"/>
              <link id="service" from="a" to="a" length="20" freespeed="13.88888888888889"
                capacity="9999" permlanes="1" modes="pt"/>
            </links></network>""")

    def resolve(link):
        if link.get("id") == "road":
            return {"osm_way_id": "4", "direction": "forward"}, {"highway": "secondary", "maxspeed": "signals"}
        if link.get("id") == "service":
            tags = {"highway": "service", "access": "no", "psv": "yes"}
            return {"osm_way_id": "5", "direction": "forward"}, tags
        return None

    summary = attributes.rewrite_network(source, output, audit, resolve, {"secondary": DEFAULTS}, 130)

    with gzip.open(output, "rb") as handle:
        road, rail, service = ET.parse(handle).findall("./links/link")
    assert float(road.get("freespeed")) * 3.6 == pytest.approx(30)
    assert road.findtext("attributes/attribute") == "y"
    assert rail.get("freespeed") == "40"
    assert rail.get("modes") == "rail"
    assert set(service.get("modes").split(",")) == {"pt", "bus"}
    assert float(service.get("capacity")) == 9999
    with gzip.open(audit, "rt", encoding="utf-8") as handle:
        row, service_row = map(json.loads, handle)
    assert row["source"]["osm_way_id"] == "4"
    assert row["unresolved"]["maxspeed"]["value"] == "signals"
    assert summary["unresolved_ways"] == 1
    assert service_row["class_profile"] == "pt2matsim_transit"
    assert summary["evidence"]["freespeed"] == {"defaulted": 2}


@pytest.mark.parametrize("bus_only", [False, True], ids=["mixed-road", "bus-only"])
def test_supply_stage_enriches_captured_reverse_link_before_applying_the_legacy_cap(
    tmp_path, monkeypatch, bus_only
):
    cleaned = tmp_path / "cleaned"
    cleaned.mkdir()
    with gzip.open(cleaned / "output.osm.gz", "wt", encoding="utf-8") as handle:
        access = '<tag k="access" v="no"/><tag k="bus" v="yes"/>' if bus_only else ""
        handle.write(f"""<osm>
          <node id="10" lat="52.26" lon="10.52"/><node id="11" lat="52.26" lon="10.53"/>
          <way id="300"><nd ref="10"/><nd ref="11"/>
            <tag k="highway" v="unclassified"/><tag k="oneway" v="-1"/>
            <tag k="maxspeed" v="15kmh"/><tag k="maxspeed:backward" v="none"/><tag k="hgv" v="no"/>
            {access}
          </way>
        </osm>""")

    class Context:
        def path(self, name=None):
            return str(tmp_path if name is None else cleaned)

        def config(self, key):
            return {"export_detailed_network": False, "car_max_freespeed_kmh": 130.0,
                    "osm_road_enrichment": True, "eqasim_source_path": str(tmp_path),
                    "road_network_builder": "pt2matsim"}[key]

        def stage(self, name):
            assert name == "data.spatial.iris"
            return type("Iris", (), {"crs": "EPSG:25832"})()

    def run(context, command, arguments):
        if command.endswith("CreateDefaultOsmConfig"):
            (tmp_path / arguments[0]).write_text(CONVERTER_TEMPLATE, encoding="utf-8")
            return
        assert command.endswith("DirectedOsmNetworkConverter.java")
        with gzip.open(tmp_path / "network_pt2matsim.xml.gz", "wt", encoding="utf-8") as handle:
            handle.write("""<network><nodes><node id="10"/><node id="11"/></nodes>
              <links>
              <link id="renumbered" from="11" to="10" length="650" freespeed="10" capacity="600" permlanes="1" modes="car,bus">
              <attributes>
                <attribute name="osm:way:id">300</attribute>
                <attribute name="osm:way:startIndex">1</attribute>
                <attribute name="osm:way:endIndex">0</attribute>
              </attributes></link></links></network>""")

    monkeypatch.setattr(osm_stage.pt2matsim, "run", run)
    assert osm_stage.execute(Context()) == "network.xml.gz"
    with gzip.open(tmp_path / "network.xml.gz", "rb") as handle:
        link = ET.parse(handle).find("./links/link")
    assert float(link.get("freespeed")) * 3.6 == pytest.approx(200 if bus_only else 130)
    assert set(link.get("modes").split(",")) == ({"bus"} if bus_only else {"car", "bus"})
    with gzip.open(tmp_path / "supply_osm_links.jsonl.gz", "rt", encoding="utf-8") as handle:
        row, = map(json.loads, handle)
    assert row["source"]["direction"] == "backward"
    assert row["freespeed_before_cap_ms"] * 3.6 == pytest.approx(200)
    assert row["evidence"]["freespeed"]["rule"] == "maxspeed:backward"
    report = json.loads((tmp_path / "supply_osm_report.json").read_text())
    assert report["car_links_capped"] == (0 if bus_only else 1)
    assert report["osm_road_enrichment"]["counts"]["derived_road_links"] == 1
