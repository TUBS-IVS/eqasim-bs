"""The speeds a run drove with, for a tool that knows one free speed per link (post-run emissions, ADR-0209 E2).

A run may change the free speed of a link during the day (MATSim network change events, e.g. 30 km/h at
night) and may give links turn lanes. MATSim's emissions contrib knows neither: it compares the average
speed of every drive with ``Link.getFreespeed()``, which has no time, so a car at 30 km/h in a 30 km/h
period on a link with 50 km/h counts as held up by traffic. Nothing warns about it. This module puts the speeds of the run where the tool
reads them:

* :class:`RunSpeeds` names for every link and every other speed it has during the run a *twin link*: the
  same link with that free speed. ``braunschweig.emissions.view`` writes the twins into the view's network;
* :func:`move_drives` copies the events and moves a drive to the twin when the vehicle ENTERED the link in
  such a period. The simulation fixes the travel time of a link without turn lanes with the free speed at
  the entry (``QueueWithBuffer.addFromUpstream``), so the entry decides, not the exit. On a link with turn
  lanes it reads the free speed again at every lane; the entry still chooses the twin;
* :func:`fold_per_link` adds the results of the twins to the link of the run again.

What a twin changes depends on the computation method (ADR-0209 E2). ``StopAndGoFraction`` measures a drive
against the free speed, so every twin counts. ``AverageSpeed`` is handed the free speed but never reads it
(``WarmEmissionAnalysisModule.getTrafficSituation``): it knows the road type only, and a road class has a
lowest speed in ``osm_hbefa_road_classes.csv``, so a secondary road at 30 km/h stays ``URB/Distr/50``. Twins
with the road type of their link are therefore counted, and reported as a warning under that method.

Average speeds above the free speed: the tool stops on the first one that exceeds it by more than 1 km/h,
possibly hours into the events. :func:`move_drives` repeats that comparison for every drive before the Java
run. Two cases are expected, both on links with turn lanes. A vehicle that crosses a rise of the free speed
drives the later lanes faster than at its entry; up to the highest free speed between entry and exit that is
right, and the tool's cap prices it at free flow of the entry speed. And an artefact of the events: a vehicle that parks on a link with turn lanes leaves the traffic at
the end of the link's FIRST lane, so the events give the time for a part of the link and the tool divides
the full length by it. ASSUMPTION for these arrivals: free flow on the whole link, which is what the tool's
own cap (``handleHighAverageSpeeds``) computes. Every other case is counted separately and stops the chain
unless the configuration accepts it.
"""
from __future__ import annotations

import csv
import gzip
import io
import logging
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from xml.etree import ElementTree
from xml.sax.saxutils import escape

logger = logging.getLogger("braunschweig.emissions.run_speeds")
_LOG_TAG = "[emissions.run_speeds]"

#: Excess over the free speed at which ``WarmEmissionAnalysisModule.calculateWarmEmissions`` stops, in km/h.
TOLERATED_EXCESS_KMH = 1.0
#: Seconds ``WarmEmissionHandler`` adds to the travel time of a vehicle that leaves the traffic on a link.
ARRIVAL_EXTRA_SECONDS = 1.0
#: Two speeds closer than this (m/s) are the same speed: no twin link.
_SAME_SPEED_METERS_PER_SECOND = 1e-9
#: Low on purpose: the copied events are an intermediate file of several GB in a full run.
_EVENTS_COMPRESSION_LEVEL = 1
#: Decimals of the tool's per-link file.
_PER_LINK_DECIMALS = 4

_ENTERED, _LEFT, _PARKED = b"entered link", b"left link", b"vehicle leaves traffic"
_DRIVE_MARKS = (b'type="entered link"', b'type="left link"', b'type="vehicle leaves traffic"')
_DRIVE = re.compile(rb'time="([^"]+)" type="(entered link|left link|vehicle leaves traffic)"'
                    rb'(?: person="[^"]*")? link="([^"]+)" vehicle="([^"]+)"')


def _xml_id(text: str) -> str:
    """An id as MATSim writes it into an XML attribute (the network and events are compared as written)."""
    return escape(text, {'"': "&quot;"})


def _local_name(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _clock_seconds(text: str) -> float:
    hours, minutes, seconds = text.split(":")
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


def read_speed_changes(path: str | Path) -> dict[str, list[tuple[float, float]]]:
    """``{link id: [(start in seconds, free speed in m/s), ...]}`` in time order from a change events file.

    Changes of other quantities (capacity, number of lanes) do not enter an emission factor and are
    counted in the log. Raises for a speed change that is not an absolute value and for two different
    speeds of one link at the same time: both would need a rule this model has no case for.
    """
    changes: dict[str, dict[float, float]] = {}
    other = 0
    with gzip.open(path, "rb") as reader:
        for _, event in ElementTree.iterparse(reader):
            if _local_name(event) != "networkChangeEvent":
                continue
            start = _clock_seconds(event.attrib["startTime"])
            links = [_xml_id(child.attrib["refId"]) for child in event if _local_name(child) == "link"]
            for child in event:
                if _local_name(child) == "link":
                    continue
                if _local_name(child) != "freespeed":
                    other += 1
                    continue
                if child.attrib["type"] != "absolute":
                    raise ValueError(f"{path}: free speed change of type {child.attrib['type']!r} at "
                                     f"{event.attrib['startTime']}; only absolute speeds are supported")
                speed = float(child.attrib["value"])
                if not (math.isfinite(speed) and speed > 0.0):
                    raise ValueError(f"{path}: free speed {speed!r} m/s at {event.attrib['startTime']} is not a "
                                     "positive number")
                for link in links:
                    if changes.setdefault(link, {}).setdefault(start, speed) != speed:
                        raise ValueError(f"{path}: link {link!r} gets two speeds at {event.attrib['startTime']}")
            event.clear()
    if other:
        logger.info("%s %d changes of other quantities than the free speed do not enter the emissions", _LOG_TAG, other)
    return {link: sorted(by_time.items()) for link, by_time in changes.items()}


def read_lane_links(path: str | Path) -> frozenset[str]:
    """The links with turn lanes, from a MATSim lane definitions file."""
    with gzip.open(path, "rb") as reader:
        return frozenset(_xml_id(element.attrib["linkIdRef"]) for _, element in ElementTree.iterparse(reader)
                         if _local_name(element) == "lanesToLinkAssignment")


@dataclass
class RunSpeeds:
    """Speed changes and turn lanes of a run, filled with the links of its network by :meth:`add_link`."""

    changes: Mapping[str, list[tuple[float, float]]] = field(default_factory=dict)
    lane_links: frozenset[str] = frozenset()
    #: ``{link as in the events: (length in m, free speed of the network in m/s)}``
    links: dict[bytes, tuple[float, float]] = field(default_factory=dict)
    #: ``{link: ([start, ...], [(link to use, free speed in m/s), ...])}`` for links with a twin.
    periods: dict[bytes, tuple[list[float], list[tuple[bytes, float]]]] = field(default_factory=dict)
    #: ``{twin link id: link id of the run}``
    twins: dict[str, str] = field(default_factory=dict)
    #: Twin links (as in the events) whose road type is that of their link; filled by the writer of the network.
    twins_with_same_road_type: set[bytes] = field(default_factory=set)

    def add_link(self, link_id: str, length_meters: float, freespeed_meters_per_second: float) -> list[tuple[str, float]]:
        """Register a link; return ``[(twin link id, free speed in m/s)]`` for its other speeds in the run."""
        link = link_id.encode("utf-8")
        self.links[link] = (length_meters, freespeed_meters_per_second)
        twins: dict[float, str] = {}
        starts, used = [], []
        for start, speed in self.changes.get(link_id, ()):
            starts.append(start)
            if abs(speed - freespeed_meters_per_second) <= _SAME_SPEED_METERS_PER_SECOND:
                used.append((link, freespeed_meters_per_second))
                continue
            twin = twins.setdefault(speed, f"{link_id}_freespeed_{speed!r}")
            used.append((twin.encode("utf-8"), speed))
        if twins:
            self.periods[link] = (starts, used)
            self.twins.update(dict.fromkeys(twins.values(), link_id))
        return [(twin, speed) for speed, twin in twins.items()]

    def highest_speed(self, link: bytes, entry_seconds: float, exit_seconds: float) -> float:
        """The highest free speed (m/s) a link of the run had between entering and leaving it."""
        starts, used = self.periods.get(link, ([], []))
        first = bisect_right(starts, entry_seconds) - 1
        highest = max((speed for _, speed in used[max(first, 0):bisect_right(starts, exit_seconds)]), default=0.0)
        # Before its first change a link has the free speed of the network.
        return max(highest, self.links[link][1]) if first < 0 else highest

    def check_links(self) -> None:
        """Raise when a change or a lane names a link the network lacks, or a twin id is taken."""
        named = {link.encode("utf-8") for link in (*self.changes, *self.lane_links)}
        unknown = sorted(named - self.links.keys())
        if unknown:
            raise ValueError(f"{len(unknown)} links with speed changes or turn lanes are not in the network of the run "
                             f"(e.g. {unknown[:5]})")
        taken = sorted(twin for twin in self.twins if twin.encode("utf-8") in self.links)
        if taken:
            raise ValueError(f"the network already has links named like twin links: {taken[:5]}")


@dataclass
class DriveReport:
    """What :func:`move_drives` saw; counts are SAMPLE counts."""

    link_entries: int = 0
    link_entries_in_speed_periods: int = 0
    meters_in_speed_periods: float = 0.0
    link_entries_on_twins_with_same_road_type: int = 0
    arrivals_on_lane_links: int = 0
    #: Drives above the free speed by more than the tool tolerates, as ``{vehicle: [count, example]}``.
    parked_too_fast: dict[bytes, list] = field(default_factory=dict)
    sped_up_on_lanes: dict[bytes, list] = field(default_factory=dict)
    other_too_fast: dict[bytes, list] = field(default_factory=dict)


def move_drives(source: Path, target: Path | None, speeds: RunSpeeds) -> DriveReport:
    """Stream the events of ``source`` once and compare every drive with the free speed of its link.

    With ``target`` the events are written there, each drive that began in a period with another speed on
    the twin link; every other byte stays as it is. Without, they are only read. A drive is what the tool
    prices: from ``entered link`` to ``left link`` or ``vehicle leaves traffic`` on the same link.
    """
    report = DriveReport()
    links, periods = speeds.links, speeds.periods
    lane_links = {link.encode("utf-8") for link in speeds.lane_links}
    same_road_type = speeds.twins_with_same_road_type
    entered_mark, left_mark, parked_mark = _DRIVE_MARKS
    search = _DRIVE.search
    # vehicle -> (link of the run, link in the view, free speed, entry time)
    driving: dict[bytes, tuple[bytes, bytes, float, float]] = {}

    def stream(reader, write):
        for line in reader:
            if entered_mark not in line and left_mark not in line and parked_mark not in line:
                write(line)
                continue
            match = search(line)
            if match is None:
                raise ValueError(f"unreadable drive event: {line[:200]!r}")
            time_text, kind, link, vehicle = match.groups()
            time_seconds = float(time_text)
            if kind == _ENTERED:
                known = links.get(link)
                if known is None:
                    raise ValueError(f"event enters link {link!r}, which is not in the network of the run")
                used, free_speed = link, known[1]
                period = periods.get(link)
                if period is not None:
                    position = bisect_right(period[0], time_seconds) - 1
                    if position >= 0:
                        used, free_speed = period[1][position]
                driving[vehicle] = (link, used, free_speed, time_seconds)
                report.link_entries += 1
                if used != link:
                    report.link_entries_in_speed_periods += 1
                    report.meters_in_speed_periods += known[0]
                    report.link_entries_on_twins_with_same_road_type += used in same_road_type
            else:
                drive = driving.get(vehicle)
                if drive is None or drive[0] != link:
                    write(line)  # the link of a departure: the tool prices no warm emission there
                    continue
                del driving[vehicle]
                _, used, free_speed, entry_seconds = drive
                parked = kind == _PARKED
                seconds = time_seconds - entry_seconds + (ARRIVAL_EXTRA_SECONDS if parked else 0.0)
                length = links[link][0]
                average_kmh = length / seconds * 3.6 if seconds > 0.0 else (math.inf if length > 0.0 else 0.0)
                on_lanes = link in lane_links
                report.arrivals_on_lane_links += on_lanes and parked
                if average_kmh - free_speed * 3.6 > TOLERATED_EXCESS_KMH:
                    cases = report.other_too_fast
                    if on_lanes and parked:
                        cases = report.parked_too_fast
                    elif on_lanes and average_kmh - speeds.highest_speed(link, entry_seconds, time_seconds) * 3.6 \
                            <= TOLERATED_EXCESS_KMH:
                        cases = report.sped_up_on_lanes
                    found = cases.setdefault(
                        vehicle, [0, f"link {link.decode()} at {time_text.decode()} s: {average_kmh:.1f} km/h, "
                                     f"free speed {free_speed * 3.6:.1f} km/h"])
                    found[0] += 1
            if used != link:
                start = match.start(3)
                line = line[:start] + used + line[match.end(3):]
            write(line)

    with gzip.open(source, "rb") as compressed, io.BufferedReader(compressed, 1 << 20) as reader:
        if target is None:
            stream(reader, lambda line: None)
        else:
            # mtime=0 and no embedded file name: identical input gives a byte-identical file.
            with open(target, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0,
                                                          compresslevel=_EVENTS_COMPRESSION_LEVEL) as packed:
                with io.BufferedWriter(packed, 1 << 20) as writer:
                    stream(reader, writer.write)
    return report


def fold_per_link(source: str | Path, target: str | Path, twins: Mapping[str, str]) -> int:
    """Write the tool's per-link file with every twin added to its link of the run; return the twins folded.

    A row no twin belongs to keeps its text. A changed cell is rounded to the decimals the tool writes.
    """
    with Path(source).open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows = list(reader)
    by_link = {row[0]: row for row in rows if row[0] not in twins}
    folded = 0
    for row in rows:
        link = twins.get(row[0])
        if link is None:
            continue
        folded += 1
        own = by_link.get(link)
        if own is None:  # driven only in the period of the twin
            by_link[link] = [link, *row[1:]]
            continue
        own[1:] = [repr(round(float(a) + float(b), _PER_LINK_DECIMALS)) for a, b in zip(own[1:], row[1:])]
    with Path(target).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(by_link.values())
    return folded
