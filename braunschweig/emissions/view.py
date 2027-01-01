"""Build the emissions view of a MATSim run archive (post-run emissions, #688).

``org.matsim.application.analysis.emissions.AirPollutionAnalysis`` loads a whole scenario from a
folder: it finds ``output_vehicles``, ``output_transitVehicles``, ``output_network``,
``output_transitSchedule``, ``output_events`` and ``output_config.xml`` by name, and takes the
HBEFA table paths and settings only from the config module ``emissions``. The archive itself
is read-only and must stay byte-identical (other stages and the analysis read it), so this module
writes a separate *view* folder:

* ``output_vehicles`` / ``output_transitVehicles``: every vehicle type gets the engine
  information resolved by :mod:`braunschweig.emissions.vehicle_types`; the vehicles themselves
  are copied unchanged;
* ``output_network``: every link gets the attribute ``hbefa_road_type`` from a caller-supplied
  function (the road-type method is decided elsewhere);
* ``output_config.xml``: archive config with the ``emissions`` module added and
  ``households.inputFile`` nulled (the tool loads the scenario from the config);
* ``output_events``: linked, not copied (events are GBs), unless the run changed free speeds (next point);
* a run with network change events or turn lanes: the two files its config names are linked under names the
  tool cannot mistake for another input (:data:`SPEED_CHANGES_NAME`, :data:`LANES_NAME`), every link with
  another free speed during the run gets a twin link with that speed, and the events are copied with the
  drives of such a period on the twin (:mod:`braunschweig.emissions.run_speeds`);
* ``output_transitSchedule``: linked, or rewritten when a coordinate system is configured.

Coordinate system: a run that never configured one carries MATSim's placeholder ``Atlantis`` in
the config, the network and the schedule. The tool transforms each file from its own label to
the config's system and fails on the placeholder, so with ``coordinate_system`` set the view
puts that one name on all three. Coordinates are never transformed; a file that names another
real system raises (wiring run of 2026-11-26, issue #688).

The files are rewritten line by line rather than through an XML library so that everything the
rewrite does not touch stays byte-for-byte as MATSim wrote it. Output is gzip with a fixed
header timestamp, so a rebuilt view is byte-identical for identical inputs.

Scientific content (which type emits what) lives in the committed tables, not here.
"""
from __future__ import annotations

import contextlib
import gzip
import io
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Mapping
from xml.sax.saxutils import escape, unescape

from braunschweig.emissions import run_speeds as _run_speeds
from braunschweig.emissions import vehicle_km as _vehicle_km
from braunschweig.emissions.vehicle_types import TypeResolution, resolve_vehicle_type

logger = logging.getLogger("braunschweig.emissions.view")

#: Table keys required in :attr:`EmissionsViewSettings.tables`.
TABLE_KEYS = ("cold_average", "warm_average", "cold_detailed", "warm_detailed")

#: Link attribute the contrib reads the HBEFA road type from.
ROAD_TYPE_ATTRIBUTE = "hbefa_road_type"

#: Names in the view of the run's network change events and lane definitions. ``AirPollutionAnalysis`` looks
#: its inputs up by name and takes the FIRST file, in directory order, that holds ``_network``, ``.network``,
#: ``_events`` and so on (``ApplicationUtils.matchInput``): with ``<prefix>_network_changes.xml.gz`` in the
#: folder it read that file as the network, with ``output_change_events.xml.gz`` it may take it for the events.
SPEED_CHANGES_NAME = "linkSpeedChanges.xml.gz"
LANES_NAME = "laneDefinitions.xml.gz"
_ARCHIVED_SPEED_CHANGES = "output_change_events.xml.gz"
_ARCHIVED_LANES = "output_lanes.xml.gz"
#: Link attribute of a legal speed limit; it belongs to the link's own free speed, not to a twin's.
_ALLOWED_SPEED_ATTRIBUTE = "allowed_speed"

_TABLE_PARAMETERS = {
    "cold_average": "averageFleetColdEmissionFactorsFile",
    "warm_average": "averageFleetWarmEmissionFactorsFile",
    "cold_detailed": "detailedColdEmissionFactorsFile",
    "warm_detailed": "detailedWarmEmissionFactorsFile",
}

_ENGINE_ATTRIBUTES = (
    ("HbefaEmissionsConcept", "emissions_concept"),
    ("HbefaSizeClass", "size_class"),
    ("HbefaTechnology", "technology"),
    ("HbefaVehicleCategory", "category"),
)

# Children of a vehicleType that the MATSim schema places AFTER engineInformation.
_AFTER_ENGINE_TAGS = (
    "<costInformation",
    "<passengerCarEquivalents",
    "<networkMode",
    "<flowEfficiencyFactor",
)

#: MATSim's placeholder for "no coordinate system configured". It names no real system: the tool
#: fails when it has to transform from it ("No authority was defined for code ATLANTIS").
UNSET_COORDINATE_SYSTEM = "Atlantis"
#: Recorded for a file that carries no coordinate system label at all.
NO_COORDINATE_SYSTEM_LABEL = "<none>"

_CRS_ATTRIBUTE_LINE = re.compile(
    r'(<attribute name="coordinateReferenceSystem" class="java\.lang\.String">)([^<]*)(</attribute>)')
_CONFIG_CRS = r'(<module name="global" >\s*(?:<!--.*?-->\s*)*<param name="coordinateSystem" value=")([^"]*)(")'

_VEHICLE_TYPE_OPEN = re.compile(r'<vehicleType id="([^"]+)"')
_ATTRIBUTE_LINE = re.compile(r'<attribute name="([^"]+)"[^>]*>([^<]*)</attribute>')
_XML_ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')


@dataclass(frozen=True)
class EmissionsViewSettings:
    """Settings written into the ``emissions`` config module (no defaults for method choices)."""

    tables: Mapping[str, str]
    lookup_behavior: str
    consistency_check_level: str
    computation_method: str
    handle_high_average_speeds: bool
    vehicle_description_source: str = "asEngineInformationAttributes"
    non_scenario_vehicles: str = "abort"
    coordinate_system: str | None = None


@dataclass(frozen=True)
class LinkRecord:
    """The parts of a network link a road-type method may use."""

    link_id: str
    length_meters: float
    freespeed_meters_per_second: float
    modes: str
    attributes: Mapping[str, str]


@dataclass
class ViewReport:
    """Counts of what the view builder saw and changed (feeds the stage report)."""

    vehicle_types: list[TypeResolution] = field(default_factory=list)
    transit_vehicle_types: list[TypeResolution] = field(default_factory=list)
    links: int = 0
    #: Links whose archive ``hbefa_road_type`` differed from the value written (replaced, counted).
    road_types_replaced: int = 0
    events_link_mode: str = ""
    #: Per file the coordinate system label found in the archive (``<none>`` when it has none);
    #: empty when no coordinate system is configured and the labels are left as they are.
    coordinate_system_labels: dict[str, str] = field(default_factory=dict)
    #: ``{twin link id: link id of the run}``; empty for a run without other speeds.
    speed_period_links: dict[str, str] = field(default_factory=dict)
    #: Counts of the drives compared with the free speed; ``None`` for a run without speed changes and lanes.
    run_speeds: dict | None = None


def build_emissions_view(
    archive: Path,
    view_dir: Path,
    settings: EmissionsViewSettings,
    road_type_of_link: Callable[[LinkRecord], str],
) -> ViewReport:
    """Write the emissions view of ``archive`` into the new folder ``view_dir``.

    ``view_dir`` must not exist (never overwritten). On any failure the half-written view is
    removed and the error re-raised. The archive is only read.
    """
    archive = Path(archive)
    view_dir = Path(view_dir)
    _validate_settings(settings)
    for name in (
        "output_vehicles.xml.gz",
        "output_transitVehicles.xml.gz",
        "output_network.xml.gz",
        "output_transitSchedule.xml.gz",
        "output_events.xml.gz",
        "output_config.xml",
    ):
        if not (archive / name).is_file():
            raise FileNotFoundError(f"archive {archive} lacks {name}; cannot build an emissions view")
    changes_used, lanes_used = _network_extras(archive / "output_config.xml")
    for used, name in ((changes_used, _ARCHIVED_SPEED_CHANGES), (lanes_used, _ARCHIVED_LANES)):
        if used and not (archive / name).is_file():
            raise FileNotFoundError(f"the run of archive {archive} used {name}, but the archive lacks it; cannot "
                                    "build an emissions view with the speeds of the run")
    view_dir.mkdir(parents=True, exist_ok=False)
    report = ViewReport()
    try:
        report.vehicle_types = _rewrite_vehicle_types(
            archive / "output_vehicles.xml.gz", view_dir / "output_vehicles.xml.gz"
        )
        report.transit_vehicle_types = _rewrite_vehicle_types(
            archive / "output_transitVehicles.xml.gz", view_dir / "output_transitVehicles.xml.gz"
        )
        speeds = None
        if changes_used or lanes_used:
            speeds = _run_speeds.RunSpeeds(
                _run_speeds.read_speed_changes(archive / _ARCHIVED_SPEED_CHANGES) if changes_used else {},
                _run_speeds.read_lane_links(archive / _ARCHIVED_LANES) if lanes_used else frozenset())
            for used, name, view_name in ((changes_used, _ARCHIVED_SPEED_CHANGES, SPEED_CHANGES_NAME),
                                          (lanes_used, _ARCHIVED_LANES, LANES_NAME)):
                if used:
                    _link_or_copy(archive / name, view_dir, view_name)
        target_crs = settings.coordinate_system
        labels = report.coordinate_system_labels
        report.links, report.road_types_replaced, network_label = _rewrite_network(
            archive / "output_network.xml.gz", view_dir / "output_network.xml.gz", road_type_of_link, target_crs,
            speeds
        )
        cap_speeds = settings.handle_high_average_speeds
        if speeds is None:
            report.events_link_mode = _link_or_copy(archive / "output_events.xml.gz", view_dir)
        else:
            cap_speeds = _write_events(archive / "output_events.xml.gz", view_dir, speeds, settings, report)
        config_label = _rewrite_config(
            archive / "output_config.xml", view_dir / "output_config.xml", settings, cap_speeds, changes_used, lanes_used)
        if target_crs:
            labels["output_network.xml.gz"] = network_label
            labels["output_transitSchedule.xml.gz"] = _rewrite_schedule(
                archive / "output_transitSchedule.xml.gz", view_dir / "output_transitSchedule.xml.gz", target_crs)
            labels["output_config.xml"] = config_label
        else:
            _link_or_copy(archive / "output_transitSchedule.xml.gz", view_dir)
    except BaseException:
        shutil.rmtree(view_dir, ignore_errors=True)
        raise
    logger.info(
        "[emissions.view] %s: %d vehicle types (%d excluded), %d transit types, %d links tagged "
        "(%d archive road types replaced), events %s",
        view_dir,
        len(report.vehicle_types),
        sum(r.excluded for r in report.vehicle_types),
        len(report.transit_vehicle_types),
        report.links,
        report.road_types_replaced,
        report.events_link_mode,
    )
    relabelled = sorted(name for name, label in report.coordinate_system_labels.items()
                        if label == UNSET_COORDINATE_SYSTEM)
    if relabelled:
        logger.info(
            "[emissions.view] coordinate system label %r replaced by %r in %s (coordinates unchanged)",
            UNSET_COORDINATE_SYSTEM, settings.coordinate_system, relabelled,
        )
    if report.road_types_replaced:
        logger.warning(
            "[emissions.view] %d of %d links already carried a different %s in the archive; replaced",
            report.road_types_replaced, report.links, ROAD_TYPE_ATTRIBUTE,
        )
    return report


def _module(text: str, name: str) -> re.Match | None:
    """The block of a config module as MATSim writes it."""
    return re.search(rf'<module name="{name}"\s*>.*?</module>', text, re.DOTALL)


def _module_parameter(text: str, module: str, parameter: str) -> str | None:
    """The value of a parameter in the config module, ``None`` when it is absent or ``null``."""
    block = _module(text, module)
    found = re.search(rf'<param name="{parameter}" value="([^"]*)"', block.group(0)) if block else None
    return found.group(1) if found and found.group(1) not in ("", "null") else None


def _network_extras(config: Path) -> tuple[bool, bool]:
    """Whether the run used network change events and turn lanes, from its ``output_config.xml``."""
    text = config.read_text(encoding="utf-8")
    return (_module_parameter(text, "network", "timeVariantNetwork") == "true"
            and _module_parameter(text, "network", "inputChangeEventsFile") is not None,
            _module_parameter(text, "qsim", "useLanes") == "true"
            and _module_parameter(text, "network", "laneDefinitionsFile") is not None)


def _write_events(source: Path, view_dir: Path, speeds: _run_speeds.RunSpeeds, settings: EmissionsViewSettings,
                  report: ViewReport) -> bool:
    """Put the events with the speeds of the run into the view; return whether the tool has to cap a speed.

    Every drive is compared with its free speed before the Java run. The tool stops on the first average speed
    above it. Two cases on links with turn lanes are expected (:mod:`braunschweig.emissions.run_speeds`) and switch
    the tool's cap on. Any other case raises, unless ``handle_high_average_speeds`` accepts it.
    """
    if speeds.twins:
        drives = _run_speeds.move_drives(source, view_dir / source.name, speeds)
        report.events_link_mode = "copied with the speed periods of the run"
    else:
        drives = _run_speeds.move_drives(source, None, speeds)
        report.events_link_mode = _link_or_copy(source, view_dir)
    parked, sped_up, other = drives.parked_too_fast, drives.sped_up_on_lanes, drives.other_too_fast
    if parked or sped_up or other:
        # The tool prices no driving of an excluded type, whatever its speed.
        excluded = {r.type_id.encode("utf-8") for r in report.vehicle_types + report.transit_vehicle_types if r.excluded}
        types = _vehicle_km.read_vehicle_types(view_dir)
        parked, sped_up, other = (
            {vehicle: found for vehicle, found in cases.items() if types.get(vehicle) not in excluded}
            for cases in (parked, sped_up, other))
    capped, capped_rises, unexplained = (sum(count for count, _ in cases.values()) for cases in (parked, sped_up, other))
    cap_speeds = settings.handle_high_average_speeds or capped + capped_rises > 0
    same_type = len(speeds.twins_with_same_road_type)
    report.speed_period_links = dict(speeds.twins)
    report.run_speeds = {
        "links_with_speed_changes": len(speeds.changes),
        "twin_links": len(speeds.twins),
        "links_with_turn_lanes": len(speeds.lane_links),
        "link_entries": drives.link_entries,
        "link_entries_in_speed_periods": drives.link_entries_in_speed_periods,
        "meters_in_speed_periods": drives.meters_in_speed_periods,
        "twin_links_with_the_road_type_of_their_link": same_type,
        "link_entries_on_twins_with_the_road_type_of_their_link": drives.link_entries_on_twins_with_same_road_type,
        "arrivals_on_lane_links": drives.arrivals_on_lane_links,
        "capped_arrivals_on_lane_links": capped,
        "capped_drives_over_a_speed_rise_on_lane_links": capped_rises,
        "other_speeds_above_free_speed": unexplained,
        # handleHighAverageSpeeds as the tool gets it; "settings" of the reports hold the configured value.
        "tool_caps_high_average_speeds": cap_speeds,
    }
    logger.info(
        "[emissions.view] speeds of the run: %d of %d link entries in a period with another free speed (%d twin links); "
        "%d of %d arrivals on links with turn lanes end before the end of the link and %d drives cross a speed rise on "
        "such a link, all priced at free flow",
        drives.link_entries_in_speed_periods, drives.link_entries, len(speeds.twins), capped,
        drives.arrivals_on_lane_links, capped_rises)
    if same_type and settings.computation_method == "AverageSpeed":
        logger.warning(
            "[emissions.view] AverageSpeed knows the road type of a link, not its free speed: on %d of %d twin links the "
            "road type stays that of the link, so %d of %d link entries in speed periods are priced as without the speed "
            "change (ADR-0209 E2)", same_type, len(speeds.twins), drives.link_entries_on_twins_with_same_road_type,
            drives.link_entries_in_speed_periods)
    if unexplained:
        examples = [example for _, example in list(other.values())[:5]]
        message = (f"{unexplained} drives have an average speed above the free speed of their link that no turn lane "
                   f"explains, e.g. {examples}; events, network and speed changes do not belong together")
        if not settings.handle_high_average_speeds:
            raise ValueError(message)
        logger.warning("[emissions.view] %s; accepted by the configuration, the tool caps them", message)
    return cap_speeds


def _validate_settings(settings: EmissionsViewSettings) -> None:
    # Only the shape is checked here: that the tables exist and are real HBEFA tables is the
    # job of the HBEFA data stage, which hands the paths in.
    missing = [key for key in TABLE_KEYS if key not in settings.tables]
    if missing:
        raise ValueError(f"emissions settings lack table paths {missing}")


def _open_gz_read(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", newline="")


@contextlib.contextmanager
def _open_gz_write(path: Path):
    # mtime=0 and no embedded file name: identical input gives a byte-identical file.
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as text:
                yield text


def _blocks(reader, open_pattern: str, close_pattern: str) -> Iterator[tuple[bool, list[str]]]:
    """Yield ``(is_block, lines)``: lines inside an open..close block, or single other lines.

    A line holding the opening pattern that also ends in ``/>`` is a one-line block.
    """
    block: list[str] | None = None
    for line in reader:
        if block is None:
            if open_pattern in line:
                if line.rstrip().endswith("/>") or close_pattern in line:
                    yield True, [line]
                else:
                    block = [line]
            else:
                yield False, [line]
        else:
            block.append(line)
            if close_pattern in line:
                yield True, block
                block = None
    if block is not None:
        raise ValueError(f"unterminated block starting with {block[0].strip()!r}")


def _engine_block(resolution: TypeResolution) -> list[str]:
    keys = resolution.keys
    lines = ["\t\t<engineInformation>\n", "\t\t\t<attributes>\n"]
    for attribute, field_name in _ENGINE_ATTRIBUTES:
        lines.append(
            f'\t\t\t\t<attribute name="{attribute}" class="java.lang.String">'
            f"{escape(getattr(keys, field_name))}</attribute>\n"
        )
    lines += ["\t\t\t</attributes>\n", "\t\t</engineInformation>\n"]
    return lines


def _rewrite_vehicle_type(block: list[str]) -> tuple[list[str], TypeResolution]:
    type_id = _VEHICLE_TYPE_OPEN.search(block[0]).group(1)
    engine_attributes: dict[str, str] = {}
    kept: list[str] = []
    in_engine = False
    for line in block:
        if "<engineInformation" in line:
            in_engine = True
        if in_engine:
            match = _ATTRIBUTE_LINE.search(line)
            if match:
                engine_attributes[match.group(1)] = unescape(match.group(2))
        else:
            kept.append(line)
        if "</engineInformation>" in line:
            in_engine = False
    resolution = resolve_vehicle_type(type_id, engine_attributes)
    insert_at = next(
        (i for i, line in enumerate(kept) if any(tag in line for tag in _AFTER_ENGINE_TAGS)),
        len(kept) - 1,
    )
    return kept[:insert_at] + _engine_block(resolution) + kept[insert_at:], resolution


def _rewrite_vehicle_types(source: Path, target: Path) -> list[TypeResolution]:
    resolutions: list[TypeResolution] = []
    with _open_gz_read(source) as reader, _open_gz_write(target) as writer:
        for is_block, lines in _blocks(reader, "<vehicleType ", "</vehicleType>"):
            if is_block:
                if len(lines) == 1:
                    raise ValueError(f"{source.name}: one-line vehicleType not supported: {lines[0]!r}")
                lines, resolution = _rewrite_vehicle_type(lines)
                resolutions.append(resolution)
            writer.writelines(lines)
    if not resolutions:
        raise ValueError(f"{source} holds no vehicle types")
    return resolutions


def _link_record(block: list[str]) -> LinkRecord:
    head = dict(_XML_ATTRIBUTE.findall(block[0]))
    missing = [name for name in ("id", "length", "freespeed") if name not in head]
    if missing:
        raise ValueError(f"network link lacks {missing}: {block[0].strip()!r}")
    attributes = {
        m.group(1): unescape(m.group(2)) for line in block[1:] if (m := _ATTRIBUTE_LINE.search(line))
    }
    return LinkRecord(
        link_id=head["id"],
        length_meters=float(head["length"]),
        freespeed_meters_per_second=float(head["freespeed"]),
        modes=head.get("modes", ""),
        attributes=attributes,
    )


def _rewrite_link(block: list[str], road_type: str) -> list[str]:
    attribute = (
        f'\t\t\t\t<attribute name="{ROAD_TYPE_ATTRIBUTE}" class="java.lang.String">'
        f"{escape(road_type)}</attribute>\n"
    )
    head = block[0]
    if "</link>" in head:
        raise ValueError(f"one-line <link>...</link> is not supported: {head.strip()!r}")
    body = [line for line in block[1:] if f'name="{ROAD_TYPE_ATTRIBUTE}"' not in line]
    if head.rstrip().endswith("/>"):
        return [head.rstrip()[:-2].rstrip() + " >\n", "\t\t\t<attributes>\n", attribute,
                "\t\t\t</attributes>\n", "\t\t</link>\n"]
    for i, line in enumerate(body):
        if "</attributes>" in line:
            return [head] + body[:i] + [attribute] + body[i:]
    return [head, "\t\t\t<attributes>\n", attribute, "\t\t\t</attributes>\n"] + body


def _twin_link(block: list[str], twin_id: str, speed: float,
               road_type_of_link: Callable[[LinkRecord], str]) -> tuple[list[str], str]:
    """The link once more under ``twin_id`` with the free speed ``speed``, and the road type that belongs to it."""
    head = re.sub(r'(<link id=")[^"]*(")', lambda m: m.group(1) + twin_id + m.group(2), block[0], count=1)
    head = re.sub(r'( freespeed=")[^"]*(")', lambda m: m.group(1) + repr(speed) + m.group(2), head, count=1)
    twin = [head, *(line for line in block[1:] if f'name="{_ALLOWED_SPEED_ATTRIBUTE}"' not in line)]
    record = _link_record(twin)
    if (record.link_id, record.freespeed_meters_per_second) != (twin_id, speed):
        raise ValueError(f"cannot write a twin of link {block[0].strip()!r}")
    road_type = road_type_of_link(record)
    return _rewrite_link(twin, road_type), road_type


def _relabel_coordinate_system(line: str, target_crs: str, file_name: str) -> tuple[str, str | None]:
    """Return ``(line, label found)``; a line that carries the placeholder label gets ``target_crs``.

    The view never transforms coordinates. It only names the system of coordinates that carry
    MATSim's placeholder; a file that names another real system raises, because relabelling it
    would declare its coordinates to be something they are not.
    """
    match = _CRS_ATTRIBUTE_LINE.search(line)
    if match is None:
        return line, None
    label = unescape(match.group(2))
    if label == target_crs:
        return line, label
    if label != UNSET_COORDINATE_SYSTEM:
        raise ValueError(
            f"{file_name} of the archive is in the coordinate system {label!r}, the emissions view is "
            f"configured for {target_crs!r}; the view relabels only the placeholder "
            f"{UNSET_COORDINATE_SYSTEM!r} and never transforms coordinates"
        )
    return _CRS_ATTRIBUTE_LINE.sub(
        lambda m: m.group(1) + escape(target_crs) + m.group(3), line, count=1), label


def _rewrite_schedule(source: Path, target: Path, target_crs: str) -> str:
    """Copy the transit schedule with its coordinate system label set; return the label found."""
    found = NO_COORDINATE_SYSTEM_LABEL
    with _open_gz_read(source) as reader, _open_gz_write(target) as writer:
        for line in reader:
            # MATSim writes the label once, in the file's own attributes before the first stop.
            if found == NO_COORDINATE_SYSTEM_LABEL and "coordinateReferenceSystem" in line:
                line, label = _relabel_coordinate_system(line, target_crs, source.name)
                found = label if label is not None else found
            writer.write(line)
    return found


def _rewrite_network(
    source: Path, target: Path, road_type_of_link: Callable[[LinkRecord], str], target_crs: str | None = None,
    speeds: _run_speeds.RunSpeeds | None = None
) -> tuple[int, int, str]:
    """Tag every link; return ``(links, links whose archive road type was replaced, CRS label found)``.

    With ``target_crs`` the network's own coordinate system label is set to it
    (:func:`_relabel_coordinate_system`); without, the label stays as it is. With ``speeds`` each link is
    registered there and followed by its twin links, which are not counted in the two numbers returned.
    """
    links = 0
    replaced = 0
    found = NO_COORDINATE_SYSTEM_LABEL
    with _open_gz_read(source) as reader, _open_gz_write(target) as writer:
        for is_block, lines in _blocks(reader, "<link ", "</link>"):
            if not is_block and target_crs and found == NO_COORDINATE_SYSTEM_LABEL:
                relabelled = []
                for line in lines:
                    if found == NO_COORDINATE_SYSTEM_LABEL and "coordinateReferenceSystem" in line:
                        line, label = _relabel_coordinate_system(line, target_crs, source.name)
                        found = label if label is not None else found
                    relabelled.append(line)
                lines = relabelled
            if is_block:
                record = _link_record(lines)
                road_type = road_type_of_link(record)
                if record.attributes.get(ROAD_TYPE_ATTRIBUTE, road_type) != road_type:
                    replaced += 1
                if not road_type:
                    raise ValueError(f"road type function returned an empty value for link {lines[0].strip()!r}")
                twins = speeds.add_link(record.link_id, record.length_meters, record.freespeed_meters_per_second) \
                    if speeds is not None else ()
                block, lines = lines, _rewrite_link(lines, road_type)
                for twin, speed in twins:
                    twin_lines, twin_road_type = _twin_link(block, twin, speed, road_type_of_link)
                    lines = lines + twin_lines
                    if twin_road_type == road_type:
                        speeds.twins_with_same_road_type.add(twin.encode("utf-8"))
                links += 1
            writer.writelines(lines)
    if speeds is not None:
        speeds.check_links()
    if links == 0:
        raise ValueError(f"{source} holds no links")
    return links, replaced, found


def _attribute_value(value: str) -> str:
    """Escape ``value`` for use inside a double-quoted XML attribute."""
    return escape(value, {'"': "&quot;"})


def _replace_exactly_once(text: str, pattern: str, replacement: str, what: str) -> str:
    text, count = re.subn(pattern, replacement, text)
    if count != 1:
        raise ValueError(f"output_config.xml: expected exactly one {what}, found {count}")
    return text


def _name_network_file(text: str, parameter: str, name: str) -> str:
    """Set a file of the config module ``network``."""
    block = _module(text, "network")
    changed = _replace_exactly_once(block.group(0), rf'(<param name="{parameter}" value=")[^"]*(")',
                                    lambda m: m.group(1) + name + m.group(2), f"network parameter {parameter}")
    return text[:block.start()] + changed + text[block.end():]


def _rewrite_config(source: Path, target: Path, settings: EmissionsViewSettings, cap_speeds: bool,
                    changes_used: bool, lanes_used: bool) -> str:
    """Write the view's config; return the coordinate system the archive config names.

    The config of a run names the INPUT files of the run, which are not in the archive. Change events and lanes
    get the names they have in the view. Lanes that are named but were switched off are set to ``null``: MATSim
    loads the file whenever it is named.
    """
    text = source.read_text(encoding="utf-8")
    config_crs = re.search(_CONFIG_CRS, text)
    config_label = unescape(config_crs.group(2)) if config_crs else NO_COORDINATE_SYSTEM_LABEL
    if settings.coordinate_system and config_crs and config_label not in (
            settings.coordinate_system, UNSET_COORDINATE_SYSTEM):
        raise ValueError(
            f"output_config.xml of the archive names the coordinate system {config_label!r}, the emissions "
            f"view is configured for {settings.coordinate_system!r}; the view relabels only the placeholder "
            f"{UNSET_COORDINATE_SYSTEM!r} and never transforms coordinates"
        )
    if '<module name="emissions"' in text:
        raise ValueError(f"{source} already has an emissions module; refusing to overwrite its settings")
    text = _replace_exactly_once(
        text,
        r'(<module name="households" >\s*(?:<!--.*?-->\s*)*<param name="inputFile" value=")[^"]*(")',
        r"\1null\2",
        "households input file",
    )
    if settings.coordinate_system:
        text = _replace_exactly_once(
            text,
            _CONFIG_CRS,
            lambda m: m.group(1) + _attribute_value(settings.coordinate_system) + m.group(3),
            "global coordinate system",
        )
    if changes_used:
        text = _name_network_file(text, "inputChangeEventsFile", SPEED_CHANGES_NAME)
    if lanes_used:
        text = _name_network_file(text, "laneDefinitionsFile", LANES_NAME)
    elif _module_parameter(text, "network", "laneDefinitionsFile") is not None:
        text = _name_network_file(text, "laneDefinitionsFile", "null")
    params = [(_TABLE_PARAMETERS[key], str(settings.tables[key])) for key in TABLE_KEYS]
    params += [
        ("detailedVsAverageLookupBehavior", settings.lookup_behavior),
        ("hbefaTableConsistencyCheckingLevel", settings.consistency_check_level),
        ("emissionsComputationMethod", settings.computation_method),
        ("hbefaVehicleDescriptionSource", settings.vehicle_description_source),
        ("nonScenarioVehicles", settings.non_scenario_vehicles),
        ("handleHighAverageSpeeds", "true" if cap_speeds else "false"),
    ]
    module = '\t<module name="emissions" >\n'
    module += "".join(
        f'\t\t<param name="{name}" value="{_attribute_value(value)}" />\n' for name, value in params
    )
    module += "\t</module>\n"
    text = _replace_exactly_once(text, r"</config>", lambda m: module + "</config>", "config end tag")
    target.write_text(text, encoding="utf-8", newline="")
    return config_label


def _link_or_copy(source: Path, view_dir: Path, name: str | None = None) -> str:
    """Symlink ``source`` into the view (as ``name``); copy and warn where symlinks are not permitted."""
    destination = view_dir / (name or source.name)
    try:
        os.symlink(source.resolve(), destination)
        return "symlinked"
    except OSError as error:
        logger.warning(
            "[emissions.view] cannot symlink %s (%s); COPYING it into the view instead", source.name, error
        )
        shutil.copyfile(source, destination)
        return "copied"
