"""A tiny synthetic MATSim run archive for the emissions stage tests (#688).

Layout as MATSim writes it (tab indentation, ``engineInformation`` before ``costInformation``).
Not a test module (no ``test_`` prefix).

Content: one fleet type that matches the petrol sub-segment of ``tests/emissions_tables.py``,
``default_car``, ``default_car_passenger``, ``heavy_truck`` (no engine information) and a transit
type; optionally a diesel fleet type the tables only answer below the detailed level. Three links:
a tertiary one at 50 km/h (1000 m, ``URB/Local/50``), a residential one at 30 km/h (500 m,
``URB/Access/30``) and a transit-only one. Driving: the petrol car 2500 m (1000 m of it after
24:00), ``default_car`` 1000 m, the truck 1000 m.

Plans (``write_plans``, written by default) for the cordon cold-start correction: the in-commuter
``X`` starts at an ``outside`` activity and drives ``v_default`` 2 -> 1 (left length 500 m: no second
part); the incoming freight agent ``F`` drives ``v_truck`` 1 -> 2 -> 1 from ``freight_start`` (left
length 1000 m after link 1, which is not more than 1 km, then 1500 m after link 2: the second part
lies on link 2); resident ``A`` departs first with ``v_petrol`` from home (no cordon); ``B`` takes
``v_petrol`` later after an ``outside`` activity (a later departure, left unchanged).
"""
from __future__ import annotations

import gzip
from pathlib import Path

_ENGINE = """\t\t<engineInformation>
\t\t\t<attributes>
\t\t\t\t<attribute name="HbefaEmissionsConcept" class="java.lang.String">{concept}</attribute>
\t\t\t\t<attribute name="HbefaSizeClass" class="java.lang.String">{size}</attribute>
\t\t\t\t<attribute name="HbefaTechnology" class="java.lang.String">{technology}</attribute>
\t\t\t\t<attribute name="HbefaVehicleCategory" class="java.lang.String">PASSENGER_CAR</attribute>
\t\t\t</attributes>
\t\t</engineInformation>
"""

_TYPE = """\t<vehicleType id="{type_id}">
\t\t<capacity seats="4" standingRoomInPersons="0">

\t\t</capacity>
\t\t<length meter="7.5"/>
\t\t<width meter="1.0"/>
{engine}\t\t<costInformation>

\t\t</costInformation>
\t\t<passengerCarEquivalents pce="1.0"/>
\t\t<networkMode networkMode="{mode}"/>
\t\t<flowEfficiencyFactor factor="1.0"/>
\t</vehicleType>

"""

_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n\n<vehicleDefinitions xmlns="http://www.matsim.org/files/dtd">\n\n'

_NETWORK = """<?xml version="1.0" encoding="UTF-8"?>
<network>
\t<links effectivecellsize="7.5" capperiod="01:00:00" >
\t\t<link id="1" from="1" to="2" length="1000.0" freespeed="13.9" capacity="600.0" permlanes="1.0" oneway="1" modes="car,truck" >
\t\t\t<attributes>
\t\t\t\t<attribute name="osm:way:highway" class="java.lang.String">tertiary</attribute>
\t\t\t</attributes>
\t\t</link>
\t\t<link id="2" from="2" to="1" length="500.0" freespeed="8.33" capacity="600.0" permlanes="1.0" oneway="1" modes="car" >
\t\t\t<attributes>
\t\t\t\t<attribute name="osm:way:highway" class="java.lang.String">residential</attribute>
\t\t\t</attributes>
\t\t</link>
\t\t<link id="3" from="2" to="1" length="300.0" freespeed="20.0" capacity="600.0" permlanes="1.0" oneway="1" modes="pt" >
\t\t</link>
\t</links>
</network>
"""

_CONFIG = """<?xml version="1.0" ?>
<config>
\t<module name="global" >
\t\t<param name="coordinateSystem" value="Atlantis" />
\t</module>
\t<module name="households" >
\t\t<param name="inputFile" value="households.xml.gz" />
\t</module>
{eqasim}\t<module name="simwrapper" >
\t\t<param name="sampleSize" value="1.0" />
\t</module>
</config>
"""

_EQASIM_MODULE = """\t<module name="eqasim" >
\t\t<param name="sampleSize" value="{sample_size}" />
\t</module>
"""

_EVENTS = [
    (100.0, "1", "v_petrol"),
    (200.0, "2", "v_petrol"),
    (300.0, "1", "v_default"),
    (400.0, "1", "v_truck"),
    (90000.0, "1", "v_petrol"),
]


def _gz(path: Path, text: str) -> None:
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _car(type_id, technology, size, concept, mode="car"):
    return _TYPE.format(type_id=type_id, mode=mode,
                        engine=_ENGINE.format(technology=technology, size=size, concept=concept))


def write_car_events(archive, drives, beyond=(), others=()):
    """Write (person, vehicle, start time, origin, entered links, end time) in event order.

    ``beyond`` adds the ways of a person outside the area: (person, start time, exit link, entry link, end time) and,
    if it is not the facility of the exit link, the one the way starts at. ``others`` adds events as (time, type, link,
    attributes). A drive with the end time None stays in traffic. Every way starts and ends at an activity, ``home`` on
    link 1 and ``work`` elsewhere.
    """
    events = list(others)

    def activity(time, kind, person, link, facility=None):
        purpose = "home" if link == "1" and facility is None else "work"
        events.append((time, kind, link, f'person="{person}" facility="{facility or "at_" + link}" actType="{purpose}"'))

    for person, start, exit_link, entry_link, end, *facility in beyond:
        activity(start, "actend", person, exit_link, *facility)
        for time, kind, link in ((start, "departure", exit_link), (end, "arrival", entry_link)):
            events.append((time, kind, link, f'person="{person}" legMode="outside"'))
        activity(end, "actstart", person, entry_link)
    for person, car, start, origin, links, end in drives:
        mode = "truck" if car == "v_truck" else "car"
        driver = f'person="{person}"'
        vehicle = f'vehicle="{car}"'
        traffic = f'{driver} {vehicle} networkMode="{mode}" relativePosition="1.0"'
        activity(start, "actend", person, origin)
        events.append((start, "departure", origin, f'{driver} legMode="{mode}"'))
        events.append((start, "vehicle enters traffic", origin, traffic))
        link = origin
        for i, next_link in enumerate(links, 1):
            events.append((start + i, "left link", link, vehicle))
            events.append((start + i, "entered link", next_link, vehicle))
            link = next_link
        if end is None:
            continue
        events.append((end, "vehicle leaves traffic", link, traffic))
        events.append((end, "arrival", link, f'{driver} legMode="{mode}"'))
        events.append((end, "actstart", link, f'{driver} actType="car interaction"'))
        activity(end, "actstart", person, link)
    _gz(archive / "output_events.xml.gz", '<events version="1.0">\n' + "".join(
        f'\t<event time="{time}" type="{kind}" link="{link}" {attrs} />\n'
        for time, kind, link, attrs in sorted(events, key=lambda row: row[0])) + "</events>\n")


def write_handover(archive):
    _gz(archive / "output_households.xml.gz", """<households xmlns="http://www.matsim.org/files/dtd">
    <household id="17">
        <members><personId refId="A"/><personId refId="B"/></members>
        <vehicles><vehicleDefinitionId refId="v_petrol"/></vehicles>
        <attributes><attribute name="householdVehicleCountV1" class="java.lang.Integer">1</attribute></attributes>
    </household>
    <household id="18">
        <members><personId refId="C"/></members>
        <attributes><attribute name="householdVehicleCountV1" class="java.lang.Integer">0</attribute></attributes>
    </household>
    <household id="19"><members><personId refId="X"/></members></household>
</households>""")
    _gz(archive / "output_persons.csv.gz", """person;householdId;age;hasLicense;carAvailability;isOutside;subpopulation
A;17;38;yes;some;false;
B;17;35;yes;all;false;
C;18;45;yes;none;false;
X;19;50;yes;all;true;incommuter
""")
    write_car_events(archive, [
        ("X", "v_default", 300, "2", ["1"], 350),
        ("F", "v_truck", 400, "1", ["1"], 450),
        ("A", "v_petrol", 85200, "2", ["1", "2"], 85800),
        ("B", "v_petrol", 86700, "2", ["1"], 87000),
    ])


_LEGS_HEADER = ("person;trip_id;dep_time;trav_time;wait_time;distance;mode;network_mode;start_link;start_x;start_y;"
                "end_link;end_x;end_y;access_stop_id;egress_stop_id;transit_line;transit_route;vehicle_id\n")
#: (person, trip id, dep_time, trav_time, distance, mode, network mode, start link, end link, vehicle, route links)
_PLAN_LEGS = [
    ("X", "X_1", "00:05:00", "00:00:50", 1000, "car", "car", "2", "1", "v_default", "2 1"),
    ("F", "freight_incoming_F_1", "00:06:37", "00:00:03", 5, "walk", "", "1", "1", "", None),
    ("F", "freight_incoming_F_1", "00:06:40", "00:00:50", 1500, "truck", "truck", "1", "1", "v_truck", "1 2 1"),
    ("A", "A_1", "23:40:00", "00:10:00", 1500, "car", "car", "2", "2", "v_petrol", "2 1 2"),
    ("B", "B_1", "24:05:00", "00:05:00", 1000, "car", "car", "2", "1", "v_petrol", "2 1"),
]
#: (person, activity number, type, link)
_PLAN_ACTIVITIES = [("X", 1, "outside", "2"), ("X", 2, "work", "1"), ("F", 1, "freight_start", "1"),
                    ("F", 2, "freight_end", "1"), ("A", 1, "home", "2"), ("A", 2, "shop", "2"),
                    ("B", 1, "outside", "2"), ("B", 2, "home", "1")]


def write_plans(archive: Path) -> None:
    """Write output_legs, output_activities, output_persons and output_experienced_plans (see the module doc)."""
    _gz(archive / "output_legs.csv.gz", _LEGS_HEADER + "".join(
        f"{person};{trip};{dep};{trav};00:00:00;{distance};{mode};{network};{start};0;0;{end};0;0;;;;;{vehicle}\n"
        for person, trip, dep, trav, distance, mode, network, start, end, vehicle, _ in _PLAN_LEGS))
    _gz(archive / "output_activities.csv.gz",
        "person;activity_number;activity_id;activity_type;start_time;end_time;maximum_duration;link_id;facility_id;"
        "coord_x;coord_y\n" + "".join(f"{person};{number};{person}_{number};{kind};;;;{link};;0;0\n"
                                     for person, number, kind, link in _PLAN_ACTIVITIES))
    _gz(archive / "output_persons.csv.gz", "person;executed_score;subpopulation;trip_type\nX;0;incommuter;\n"
        "F;0;freight;incoming\nA;0;;\nB;0;;\n")
    persons = []
    for person in ("X", "F", "A", "B"):
        legs = []
        for owner, _, dep, trav, distance, mode, _, start, end, _, route in _PLAN_LEGS:
            if owner != person:
                continue
            route_line = (f'\t\t\t\t<route type="links" start_link="{start}" end_link="{end}" trav_time="{trav}" '
                          f'distance="{float(distance)}" vehicleRefId="null">{route}</route>\n' if route else
                          f'\t\t\t\t<route type="generic" start_link="{start}" end_link="{end}" trav_time="{trav}" '
                          f'distance="{float(distance)}"></route>\n')
            legs.append(f'\t\t\t<leg mode="{mode}" dep_time="{dep}" trav_time="{trav}">\n{route_line}\t\t\t</leg>\n')
        persons.append(f'\t<person id="{person}">\n\t\t<plan score="0" selected="yes">\n'
                       f'\t\t\t<activity type="start" link="1" x="0" y="0" end_time="00:00:00" >\n\t\t\t</activity>\n'
                       + "".join(legs) + "\t\t</plan>\n\n\t</person>\n\n")
    _gz(archive / "output_experienced_plans.xml.gz",
        '<?xml version="1.0" encoding="utf-8"?>\n<population>\n\n' + "".join(persons) + "</population>\n")


_ROAD_CONFIG = """\t<module name="network" >
\t\t<!-- a comment as MATSim writes it -->
\t\t<param name="inputCRS" value="null" />
\t\t<param name="inputChangeEventsFile" value="run_network_changes.xml.gz" />
\t\t<param name="inputNetworkFile" value="run_network.xml.gz" />
\t\t<param name="laneDefinitionsFile" value="run_lanes.xml.gz" />
\t\t<param name="timeVariantNetwork" value="true" />
\t</module>
\t<module name="qsim" >
\t\t<param name="useLanes" value="true" />
\t</module>
"""

_CHANGE_EVENTS = """<?xml version="1.0" encoding="UTF-8"?>
<networkChangeEvents xmlns="http://www.matsim.org/files/dtd">

\t<networkChangeEvent startTime="22:00:00">
\t\t<link refId="1"/>
\t\t<freespeed type="{change_type}" value="8.333333333333334"/>
\t</networkChangeEvent>

\t<networkChangeEvent startTime="30:00:00">
\t\t<link refId="1"/>
\t\t<freespeed type="absolute" value="13.9"/>
\t</networkChangeEvent>

</networkChangeEvents>
"""

_LANES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<laneDefinitions xmlns="http://www.matsim.org/files/dtd">
    <lanesToLinkAssignment linkIdRef="{lane_link}">
        <lane id="2.0"><startsAt meterFromLinkEnd="500.0"/></lane>
        <lane id="2.1"><startsAt meterFromLinkEnd="60.0"/></lane>
    </lanesToLinkAssignment>
</laneDefinitions>
"""

#: (enter time, link, vehicle, leave time, ends by parking). Link 1 is limited to 30 km/h from 22:00 (79200 s) on,
#: link 2 has turn lanes. The simulation takes the speed at the ENTRY: the second drive keeps 50 km/h.
ROAD_CHANGE_DRIVES = [
    (100.0, "1", "v_petrol", 180.0, False),
    (79199.0, "1", "v_truck", 79272.0, False),
    (79200.0, "1", "v_default", 79320.0, False),
    # Parks on the link with turn lanes: it leaves at the end of the first lane, 500 m "in" 1 s.
    (79320.0, "2", "v_default", 79320.0, True),
]


def write_road_changes(archive: Path, *, drives=ROAD_CHANGE_DRIVES, change_type: str = "absolute",
                       lane_link: str = "2") -> None:
    """Turn ``archive`` into one of a run with a night speed limit on link 1 and turn lanes on link 2.

    The config names the run's INPUT files, as a real ``output_config.xml`` does; the archive holds MATSim's
    own copies ``output_change_events`` and ``output_lanes``.
    """
    config = archive / "output_config.xml"
    config.write_text(config.read_text(encoding="utf-8").replace("</config>", _ROAD_CONFIG + "</config>"),
                      encoding="utf-8")
    _gz(archive / "output_change_events.xml.gz", _CHANGE_EVENTS.format(change_type=change_type))
    _gz(archive / "output_lanes.xml.gz", _LANES.format(lane_link=lane_link))
    events = []
    for entered, link, vehicle, left, parks in drives:
        events.append((entered, f'type="entered link" link="{link}" vehicle="{vehicle}"  '))
        events.append((left, f'type="vehicle leaves traffic" person="p" link="{link}" vehicle="{vehicle}" '
                             'networkMode="car" relativePosition="1.0"  ' if parks else
                       f'type="left link" link="{link}" vehicle="{vehicle}"  '))
    _gz(archive / "output_events.xml.gz", '<?xml version="1.0" encoding="utf-8"?>\n<events version="1.0">\n' + "".join(
        f'\t<event time="{time}" {rest}/>\n' for time, rest in sorted(events, key=lambda row: row[0])) + "</events>\n")


def write_archive(output_path: Path, *, with_diesel: bool = False, sample_size: float | None = 0.1,
                  handover: bool = False) -> Path:
    """Write ``<output_path>/matsim_output`` and return it.

    ``sample_size`` is the rate the simulation ran with (config module ``eqasim``); ``None`` writes
    a config without that module. The ``simwrapper`` module carries its own ``sampleSize`` of 1.0,
    as a real archive does, so a reader that takes the wrong one is caught.
    """
    archive = Path(output_path) / "matsim_output"
    archive.mkdir(parents=True)
    types = _car("car_petrol", "petrol (4S)", "not specified", "PC P Euro-6")
    vehicles = ["v_petrol:car_petrol", "v_default:default_car", "v_truck:heavy_truck"]
    if with_diesel:
        types += _car("car_diesel", "diesel", "not specified", "PC D Euro-6")
        vehicles.append("v_diesel:car_diesel")
    types += _car("default_car", "average", "average", "average")
    types += _car("default_car_passenger", "average", "average", "average", mode="car_passenger")
    types += _TYPE.format(type_id="heavy_truck", mode="truck", engine="")
    body = "".join(
        '\t<vehicle id="{}" type="{}">\n\t</vehicle>\n'.format(*vehicle.split(":")) for vehicle in vehicles)
    _gz(archive / "output_vehicles.xml.gz", _HEAD + types + body + "\n</vehicleDefinitions>\n")
    _gz(archive / "output_transitVehicles.xml.gz",
        _HEAD + _TYPE.format(type_id="Bus", mode="car", engine="")
        + '\t<vehicle id="bus_1" type="Bus"/>\n\n</vehicleDefinitions>\n')
    _gz(archive / "output_network.xml.gz", _NETWORK)
    _gz(archive / "output_transitSchedule.xml.gz", "<transitSchedule/>\n")
    _gz(archive / "output_events.xml.gz", '<?xml version="1.0" encoding="utf-8"?>\n<events version="1.0">\n' + "".join(
        f'\t<event time="{time}" type="entered link" link="{link}" vehicle="{vehicle}"  />\n'
        for time, link, vehicle in _EVENTS) + "</events>\n")
    eqasim = "" if sample_size is None else _EQASIM_MODULE.format(sample_size=sample_size)
    (archive / "output_config.xml").write_text(_CONFIG.format(eqasim=eqasim), encoding="utf-8")
    write_plans(archive)
    if handover:
        write_handover(archive)
    return archive
