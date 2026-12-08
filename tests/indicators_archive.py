"""A tiny synthetic run archive and zone layer for the indicator stage tests.

Not a test module (no ``test_`` prefix). Coordinates are EPSG:25832. Two municipalities of 1 km2
each: A (03101000, RegioStaR-7 72) at x 600000-601000, B (03151001, 77) at x 601000-602000,
y 5790000-5791000. Sample size 0.5, so every total is scaled by 2.

Persons: p1 and p2 (one household) live in A at (600200, 5790500); p3 lives in B and does not
travel, so (as in a real archive) it has no row in ``output_activities`` and its home comes from
the plan's first activity in ``output_persons``; p4 lives outside (``isOutside`` true) and f1 is a freight agent - neither is a resident.
p1 drives home -> work (in B) -> home, 10 km and 20 min each; p2 walks home -> shop -> home,
1 km and 15 min each. p1 owns a battery-electric fleet car, p2 a petrol Euro-6ab car.

Network: L1 (n1 -> n2, 1 km, 3 cars and 1 truck), L2 (n2 -> n3, 1 km, 1 car), L3 (n2 -> n4,
500 m), all starting in A; n2 has three neighbours. L4 (2 km motorway, 5 cars and 5 trucks) lies
outside both municipalities: outside the territory, it must not reach any vehicle-km total. Schedule: line l1, route r1 serves S1 then
S2 (2 min later) at 07:00/07:15/07:30/07:45 over L2; route r2 serves S1 (another link copy) at
16:00 over L3. S1 lies 100 m from the p1/p2 home, S2 is 900 m from p3's home.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

SAMPLE_SIZE = 0.5
HOME_A = (600200.0, 5790500.0)
HOME_B = (601800.0, 5790800.0)

_PERSONS = """person;age;sex;employed;carAvailability;hasPtSubscription;ptSubscriptionType;householdId;householdIncomeEur;isOutside;subpopulation;first_act_type;first_act_x;first_act_y
p1;40;m;True;all;false;never_pt;h1;3000;false;;home;600200;5790500
p2;38;f;False;all;true;deutschlandticket;h1;3000;false;;home;600200;5790500
p3;70;f;False;none;false;single_ticket;h2;1500;false;;home;601800;5790800
p4;30;m;True;all;false;never_pt;h3;2000;true;;home;650000;5790000
f1;;;;;;;;;;freight;freight_start;600100;5790100
"""

_ACTIVITIES = """person;activity_type;facility_id;coord_x;coord_y
p1;home;home_1;600200;5790500
p1;work;w1;601500;5790500
p1;home;home_1;600200;5790500
p2;home;home_1;600200;5790500
p2;shop;s1;600600;5790500
p2;home;home_1;600200;5790500
p4;home;home_4;650000;5790000
f1;freight_end;fe;600100;5790100
"""

_TRIPS = """person;trip_id;dep_time;trav_time;traveled_distance;main_mode;start_activity_type;end_activity_type
p1;p1_1;08:00:00;00:20:00;10000;car;home;work
p1;p1_2;17:00:00;00:20:00;10000;car;work;home
p2;p2_1;10:00:00;00:15:00;1000;walk;home;shop
p2;p2_2;11:00:00;00:15:00;1000;walk;shop;home
p4;p4_1;09:00:00;00:30:00;30000;car;home;work
"""

_LEGS = """person;trip_id;trav_time;distance;mode;transit_route
p1;p1_1;00:20:00;10000;car;
p1;p1_2;00:20:00;10000;car;
p2;p2_1;00:15:00;1000;walk;
p2;p2_2;00:15:00;1000;walk;
p4;p4_1;00:30:00;30000;car;
"""

_LINKS = """link;from_node;to_node;length;lanes;modes;vol_car;vol_truck;osm:way:highway;geometry
1;n1;n2;1000;1;car,truck;3;1;primary;LINESTRING( 600100 5790100, 600500 5790100 )
2;n2;n3;1000;2;car,pt;1;0;secondary;LINESTRING( 600500 5790100, 601500 5790100 )
3;n2;n4;500;1;car,pt;0;0;residential;LINESTRING( 600500 5790100, 600500 5790600 )
4;n7;n8;2000;2;car,truck;5;5;motorway;LINESTRING( 650000 5790000, 652000 5790000 )
"""

_SCHEDULE = """<?xml version="1.0" encoding="UTF-8"?>
<transitSchedule>
\t<transitStops>
\t\t<stopFacility id="S1.link:2" x="600300.0" y="5790500.0" linkRefId="2"/>
\t\t<stopFacility id="S1.link:3" x="600300.0" y="5790500.0" linkRefId="3"/>
\t\t<stopFacility id="S2.link:2" x="600900.0" y="5790500.0" linkRefId="2"/>
\t</transitStops>
\t<transitLine id="l1">
\t\t<transitRoute id="r1">
\t\t\t<transportMode>bus</transportMode>
\t\t\t<routeProfile>
\t\t\t\t<stop refId="S1.link:2" arrivalOffset="00:00:00" departureOffset="00:00:00" awaitDeparture="true"/>
\t\t\t\t<stop refId="S2.link:2" arrivalOffset="00:02:00" departureOffset="00:02:00" awaitDeparture="true"/>
\t\t\t</routeProfile>
\t\t\t<route>
\t\t\t\t<link refId="2"/>
\t\t\t</route>
\t\t\t<departures>
\t\t\t\t<departure id="d1" departureTime="07:00:00" vehicleRefId="v1"/>
\t\t\t\t<departure id="d2" departureTime="07:15:00" vehicleRefId="v1"/>
\t\t\t\t<departure id="d3" departureTime="07:30:00" vehicleRefId="v1"/>
\t\t\t\t<departure id="d4" departureTime="07:45:00" vehicleRefId="v1"/>
\t\t\t</departures>
\t\t</transitRoute>
\t\t<transitRoute id="r2">
\t\t\t<transportMode>bus</transportMode>
\t\t\t<routeProfile>
\t\t\t\t<stop refId="S1.link:3" arrivalOffset="00:00:00" departureOffset="00:00:00" awaitDeparture="true"/>
\t\t\t</routeProfile>
\t\t\t<route>
\t\t\t\t<link refId="3"/>
\t\t\t</route>
\t\t\t<departures>
\t\t\t\t<departure id="d5" departureTime="16:00:00" vehicleRefId="v2"/>
\t\t\t</departures>
\t\t</transitRoute>
\t</transitLine>
</transitSchedule>
"""

_FACILITIES = """<?xml version="1.0" encoding="UTF-8"?>
<facilities>
\t<facility id="home_1" x="600200.0" y="5790500.0"><activity type="home"></activity></facility>
\t<facility id="home_3" x="601800.0" y="5790800.0"><activity type="home"></activity></facility>
\t<facility id="w1" x="601500.0" y="5790500.0"><activity type="work"></activity></facility>
\t<facility id="s1" x="600600.0" y="5790500.0"><activity type="shop"></activity><activity type="other"></activity></facility>
\t<facility id="e1" x="600700.0" y="5790700.0"><activity type="education"></activity></facility>
\t<facility id="l1" x="601200.0" y="5790200.0"><activity type="leisure"></activity></facility>
</facilities>
"""

_TYPE = """\t<vehicleType id="{type_id}">
\t\t<engineInformation>
\t\t\t<attributes>
\t\t\t\t<attribute name="HbefaEmissionsConcept" class="java.lang.String">{concept}</attribute>
\t\t\t\t<attribute name="HbefaTechnology" class="java.lang.String">{technology}</attribute>
\t\t\t</attributes>
\t\t</engineInformation>
\t\t<networkMode networkMode="car"/>
\t</vehicleType>
"""

_VEHICLES = ("""<?xml version="1.0" encoding="UTF-8"?>
<vehicleDefinitions xmlns="http://www.matsim.org/files/dtd">
""" + _TYPE.format(type_id="car_bev", concept="PC BEV", technology="electricity")
             + _TYPE.format(type_id="car_petrol", concept="PC petrol Euro-6ab", technology="petrol (4S)")
             + """\t<vehicleType id="default_car">
\t\t<networkMode networkMode="car"/>
\t</vehicleType>
\t<vehicle id="p1:car:0" type="car_bev"/>
\t<vehicle id="p2:car:0" type="car_petrol"/>
\t<vehicle id="p4:car:0" type="default_car"/>
</vehicleDefinitions>
""")

_CONFIG = """<?xml version="1.0" ?>
<config>
\t<module name="eqasim" >
\t\t<param name="sampleSize" value="{sample_size}" />
\t</module>
</config>
"""


def _gz(path: Path, text: str) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(text)


def write_archive(output_path: Path) -> Path:
    archive = Path(output_path) / "matsim_output"
    (archive / "analysis" / "traffic").mkdir(parents=True)
    for name, text in (("output_persons.csv.gz", _PERSONS), ("output_activities.csv.gz", _ACTIVITIES),
                       ("output_trips.csv.gz", _TRIPS), ("output_legs.csv.gz", _LEGS),
                       ("output_links.csv.gz", _LINKS), ("output_transitSchedule.xml.gz", _SCHEDULE),
                       ("output_facilities.xml.gz", _FACILITIES), ("output_vehicles.xml.gz", _VEHICLES),
                       ("output_events.xml.gz", "<events/>\n")):
        _gz(archive / name, text)
    (archive / "output_config.xml").write_text(_CONFIG.format(sample_size=SAMPLE_SIZE), encoding="utf-8")
    (archive / "ARCHIVE_INFO.json").write_text(json.dumps({"source_hash_dir": "test"}), encoding="utf-8")
    (archive / "analysis" / "traffic" / "traffic_stats_by_road_type_daily.csv").write_text(
        "Road Type,Congestion Index,Total lane km,Cap. Utilization,Avg. Speed [km/h]\nall,0.9,3.0,0.1,40.0\n",
        encoding="utf-8")
    return archive


def municipalities() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"commune_id": ["031010000000", "031510000001"]},
        geometry=[box(600000, 5790000, 601000, 5791000), box(601000, 5790000, 602000, 5791000)],
        crs="EPSG:25832")


def regiostar() -> pd.DataFrame:
    return pd.DataFrame({"commune_id": ["03101000", "03151001"], "regiostar7": [72, 77]})
