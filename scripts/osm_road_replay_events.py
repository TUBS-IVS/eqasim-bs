"""Identify QSim forced transfers in a notification-enabled fixed-plan replay."""

import argparse
import csv
import gzip
import json
from pathlib import Path
from xml.etree import ElementTree as ET

def event_attributes(stream):
    parser = ET.iterparse(stream, events=("start", "end"))
    _, root = next(parser)
    for phase, event in parser:
        if phase == "end" and event.tag == "event":
            yield event.attrib
            root.remove(event)


def measure(events, output, trip_output=None):
    """Match the driver's notification to the same vehicle, source and time of transfer.

    QNodeImpl also notifies each passenger. Every passenger notification must accompany
    the driver's transfer. Keep the pending state only until the simulation clock ticks.
    """
    writer = csv.writer(output)
    writer.writerow(("time_s", "vehicle", "from_link", "to_link"))
    trips = csv.writer(trip_output) if trip_output else None
    if trips:
        trips.writerow(("person", "trip_number", "departure_s", "arrival_s", "destination_link"))
    trip_numbers = {}
    departures = {}
    drivers = {}
    occupants = {}
    pending = {}
    passenger_notices = set()
    left = set()
    previous_time = None
    forced = ordinary = aborted = arrivals = completed = 0
    for event in events:
        kind = event["type"]
        if kind not in TRACKED_EVENTS:
            continue
        time = event["time"]
        if previous_time != time and (pending or passenger_notices):
            raise ValueError(f"Unmatched forced transfer at {previous_time}")
        previous_time = time
        if kind == "vehicle enters traffic":
            drivers[event["person"]] = event["vehicle"]
        elif kind == "vehicle leaves traffic":
            del drivers[event["person"]]
        elif kind == "PersonEntersVehicle":
            occupants[event["person"]] = event["vehicle"]
        elif kind == "PersonLeavesVehicle":
            occupants.pop(event["person"], None)
        elif kind == "stuckAndContinue":
            person = event["person"]
            if person in drivers:
                vehicle = drivers[person]
                if vehicle in pending:
                    raise ValueError(f"Duplicate forced transfer for {vehicle} at {time}")
                pending[vehicle] = event["link"]
            elif person in occupants:
                passenger_notices.add((occupants[person], event["link"]))
            else:
                raise ValueError(f"Unidentified stuckAndContinue person {person} at {time}")
        elif kind == "left link":
            vehicle = event["vehicle"]
            if vehicle in pending:
                if pending[vehicle] != event["link"]:
                    raise ValueError(f"Wrong source of forced transfer for {vehicle} at {time}")
                left.add(vehicle)
        elif kind == "entered link":
            vehicle = event["vehicle"]
            if vehicle in pending:
                if vehicle not in left:
                    raise ValueError(f"Missing departure for forced transfer of {vehicle} at {time}")
                left.remove(vehicle)
                source = pending.pop(vehicle)
                passenger_notices.discard((vehicle, source))
                writer.writerow((time, vehicle, source, event["link"]))
                forced += 1
            else:
                ordinary += 1
        elif kind == "arrival":
            arrivals += 1
        elif kind == "stuckAndAbort":
            aborted += 1
        elif kind in {"actend", "actstart"} and not event["actType"].endswith(" interaction"):
            person = event["person"]
            if kind == "actend":
                if person in departures:
                    raise ValueError(f"Second trip departure without arrival for {person}")
                departures[person] = time
            elif person in departures:
                departure = departures.pop(person)
                completed += 1
                if trips:
                    number = trip_numbers.get(person, 0) + 1
                    trip_numbers[person] = number
                    trips.writerow((person, number, departure, time, event["link"]))
    if pending or passenger_notices:
        raise ValueError("Unmatched forced transfer at end of events")
    return dict(forced_transfers=forced, ordinary_link_entries=ordinary,
                aborted_person_events=aborted, person_arrivals=arrivals,
                completed_trips=completed, unfinished_trips=len(departures))


TRACKED_EVENTS = frozenset(("vehicle enters traffic", "vehicle leaves traffic", "PersonEntersVehicle",
                            "PersonLeavesVehicle", "stuckAndContinue", "left link", "entered link",
                            "arrival", "stuckAndAbort", "actend", "actstart"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path, help="MATSim simulation output")
    parser.add_argument("transfers", type=Path, help="new .csv.gz path for confirmed vehicle transfers")
    parser.add_argument("trips", type=Path, help="new .csv.gz path for paired main-activity departures and arrivals")
    args = parser.parse_args()
    config = ET.parse(args.output_directory / "output_config.xml")
    notify = config.find("./module[@name='qsim']/param[@name='notifyAboutStuckVehicles']")
    if notify is None or notify.get("value") != "true":
        parser.error("Forced transfers are unobservable without qsim.notifyAboutStuckVehicles=true")
    with gzip.open(args.output_directory / "output_events.xml.gz", "rb") as stream:
        with gzip.open(args.transfers, "xt", encoding="utf-8", newline="") as output:
            with gzip.open(args.trips, "xt", encoding="utf-8", newline="") as trips:
                print(json.dumps(measure(event_attributes(stream), output, trips), indent=2))


if __name__ == "__main__":
    main()
