"""Hourly NOx emission per link for the GRAL sources (#760, ADR-0297 P2). Pure functions.

``E(link, h) = k(link) x T(link, h)``: the level of a link is its value in the cordon-corrected per-link file
of ``braunschweig.emissions.summary`` (day up to 24:00, already scaled by 1 / sample size), the time shape is
the warm and cold NOx emission events of ``braunschweig.emissions.vehicle_link_events``
(``output_emissions_events.xml.gz``: SAMPLE values in gram, not cut at 24:00), scaled by 1 / sample size.
``k = corrected / sum over h < 24 of T``; hours from 24:00 on are folded to ``h mod 24`` with the same k, so
the day handed to GRAL exceeds the corrected file by the folded part.

Event layout, checked in the MATSim source (``EmissionEvent.writeAsXML`` and ``XmlUtils``): one element per
line with ``time``, ``type``, ``linkId``, ``vehicleId`` and one attribute per ``Pollutant`` enum name. The
per-link file's column headers are the same enum names (``AirPollutionAnalysis`` prints ``Pollutant.values()``),
so the attribute ``NOx`` and the column ``NOx`` are the same quantity. The run events in the same file name
``link`` and ``vehicle``. Ids are XML-escaped (``& < > "`` only).
"""
from __future__ import annotations

import gzip
import io
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

logger = logging.getLogger("braunschweig.immission.hourly_link_emissions")
_LOG_TAG = "[immission.sources]"

POLLUTANT = "NOx"
HOURS = 24
DAY_END_SECONDS = 86400.0

#: How the hourly values of a link were obtained.
METHOD_EVENTS = "event_shape"  # primary
METHOD_TRAFFIC = "traffic_shape"  # fallback: hourly vehicle entries
METHOD_FLAT = "flat_shape"  # fallback: no traffic event either
METHOD_ZERO = "zero"
METHOD_NEGATIVE = "negative_corrected"
FALLBACK_METHODS = (METHOD_TRAFFIC, METHOD_FLAT)

_LINK = re.compile(rb' link(?:Id)?="([^"]*)"')


def escape_id(text: str) -> bytes:
    """An id as MATSim writes it into an XML attribute."""
    for raw, escaped in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;")):
        text = text.replace(raw, escaped)
    return text.encode("utf-8")


def _attribute(line: bytes, name: bytes) -> bytes:
    """The raw value of the attribute ``name`` (given as ``b' name="'``); raises when the line lacks it."""
    start = line.find(name)
    if start < 0:
        raise ValueError(f"event without attribute {name.decode().strip()[:-2]}: {line[:300]!r}")
    start += len(name)
    return line[start:line.index(b'"', start)]


@dataclass
class EventHours:
    """Sums per link (order of the ids given) and local hour; ``late`` holds the events from 24:00 on."""

    day_grams: np.ndarray  # [links, 24] sample values, gram
    late_grams: np.ndarray
    day_entries: np.ndarray  # [links, 24] 'entered link' + 'vehicle enters traffic'
    late_entries: np.ndarray
    counts: dict


def read_event_hours(events_path: str | Path, link_ids: Sequence[str],
                     cordon_vehicle_ids: Iterable[str] = (),
                     link_aliases: Mapping[str, str] | None = None) -> EventHours:
    """Stream the emission events file once and bin the NOx of ``link_ids`` per hour.

    Cold events of a vehicle in ``cordon_vehicle_ids`` before its first ``vehicle leaves traffic`` are
    dropped (its first departure starts at the cordon and arrives warm, ADR-0209 B9) and counted.
    ``link_aliases`` maps other link ids in the file to an id of ``link_ids`` (the twin links of the emissions
    view for periods with another free speed, ``braunschweig.emissions.run_speeds``).
    Raises ``ValueError`` when the file holds no emission event, lacks the closing ``</events>`` tag or
    an emission event lacks NOx or has a value that is not finite.
    """
    index = {escape_id(link): position for position, link in enumerate(link_ids)}
    links = len(index)
    for alias, link in (link_aliases or {}).items():
        position = index.get(escape_id(link))
        if position is not None:
            index[alias.encode("utf-8")] = position  # a twin id is kept as it is written in the events
    pending = {escape_id(vehicle) for vehicle in cordon_vehicle_ids}
    cordon_vehicles = len(pending)
    emissions = [[0.0] * (2 * HOURS) for _ in range(links)]
    entries = [[0] * (2 * HOURS) for _ in range(links)]
    lines = emission_events = used_events = dropped_cold = 0
    dropped_grams = 0.0
    closed = False
    search, lookup = _LINK.search, index.get
    nox = b" " + POLLUTANT.encode() + b'="'
    with gzip.open(events_path, "rb") as compressed, io.BufferedReader(compressed, 1 << 20) as reader:
        for line in reader:
            lines += 1
            if b'EmissionEvent"' in line:
                emission_events += 1
                match = search(line)
                if match is None:
                    raise ValueError(f"emission event without linkId: {line[:300]!r}")
                position = lookup(match.group(1))
                if position is None:
                    continue
                grams = float(_attribute(line, nox))
                if (pending and b'type="coldEmissionEvent"' in line
                        and _attribute(line, b' vehicleId="') in pending):
                    dropped_cold += 1
                    dropped_grams += grams
                    continue
                seconds = float(_attribute(line, b' time="'))
                slot = int(seconds // 3600) % HOURS + (HOURS if seconds >= DAY_END_SECONDS else 0)
                emissions[position][slot] += grams
                used_events += 1
            elif b'type="entered link"' in line or b'type="vehicle enters traffic"' in line:
                match = search(line)
                position = lookup(match.group(1)) if match else None
                if position is None:
                    continue
                seconds = float(_attribute(line, b' time="'))
                slot = int(seconds // 3600) % HOURS + (HOURS if seconds >= DAY_END_SECONDS else 0)
                entries[position][slot] += 1
            elif pending and b'type="vehicle leaves traffic"' in line:
                pending.discard(_attribute(line, b' vehicle="'))
            elif b"</events>" in line:
                closed = True
    if not closed:
        raise ValueError(f"{events_path} has no closing </events> tag; the tool did not finish the file")
    if not emission_events:
        raise ValueError(f"{events_path} holds no warm or cold emission event")
    grams = np.array(emissions, dtype=float).reshape(links, 2 * HOURS)
    broken = ~np.isfinite(grams).all(axis=1)
    if broken.any():  # a sum keeps every NaN and infinity; as a shape it would end unseen in the fallback
        raise ValueError(f"{events_path} holds {POLLUTANT} values that are not finite on {int(broken.sum())} links "
                         f"(e.g. {[link_ids[i] for i in np.flatnonzero(broken)[:5]]})")
    if not math.isfinite(dropped_grams):
        raise ValueError(f"{events_path} holds {POLLUTANT} values that are not finite in the dropped cold events of "
                         f"cordon vehicles")
    counted = np.array(entries, dtype=float).reshape(links, 2 * HOURS)
    counts = {
        "event_lines": lines,
        "emission_events": emission_events,
        "emission_events_on_domain_links": used_events + dropped_cold,
        "cordon_vehicles": cordon_vehicles,
        "cordon_vehicles_without_leaves_traffic": len(pending),
        "cordon_cold_events_dropped": dropped_cold,
        "cordon_cold_grams_dropped_sample": dropped_grams,
    }
    return EventHours(grams[:, :HOURS], grams[:, HOURS:], counted[:, :HOURS], counted[:, HOURS:], counts)


def read_per_link(path: str | Path) -> pd.Series:
    """``{link id: NOx gram}`` of a per-link file of the emission tool (columns ``linkId`` and ``NOx``)."""
    header = pd.read_csv(path, nrows=0).columns
    missing = [column for column in ("linkId", POLLUTANT) if column not in header]
    if missing:
        raise ValueError(f"{path} lacks the columns {missing}")
    frame = pd.read_csv(path, usecols=["linkId", POLLUTANT], dtype={"linkId": str})
    values = frame.set_index("linkId")[POLLUTANT].astype(float)
    if values.index.has_duplicates:
        raise ValueError(f"{path} lists a link twice")
    if not np.isfinite(values.to_numpy()).all():
        raise ValueError(f"{path} holds a {POLLUTANT} value that is not a finite number")
    return values


def require_uncorrected_domain_links(tool: pd.Series, corrected: pd.Series, domain_links: Sequence[str]) -> int:
    """Raise when the cordon correction changed a domain link (its sum has no hourly values, ADR-0297 P2).

    Returns the number of domain links that have a value in the per-link files.
    """
    in_tool, in_corrected = tool.reindex(domain_links), corrected.reindex(domain_links)
    differs = (in_tool.isna() != in_corrected.isna()) | ((in_tool - in_corrected).abs() > 1e-9)
    if differs.any():
        raise ValueError(f"{int(differs.sum())} links of the domain differ between the tool's per-link file and the "
                         f"cordon-corrected one (e.g. {list(differs.index[differs][:5])}); P2 assumes the correction "
                         "lies outside the domain")
    return int(in_corrected.notna().sum())


@dataclass
class HourlyEmissions:
    """Per link: gram per local hour of the representative day (scaled), and how it was obtained."""

    grams: np.ndarray  # [links, 24], never negative
    method: np.ndarray  # [links] of METHOD_*
    late_grams: np.ndarray  # [links] folded from the hours from 24:00 on
    clipped_grams: np.ndarray  # [links] negative mass set to zero


def hourly_emissions(corrected_grams: np.ndarray, events: EventHours, sample_size: float,
                     minimum_shape_coverage: float) -> HourlyEmissions:
    """P2: distribute each link's corrected daily value over the hours.

    A link with a positive value uses the shape of its emission events unless their sum before 24:00
    (scaled) is not positive or differs from the value by more than the factor ``1 / minimum_shape_coverage``;
    then the hourly vehicle entries, then a flat day. Negative hours are clipped to zero and the link is
    rescaled to its unclipped sum (corrected value plus folded part); a negative corrected value gives zero.
    """
    if not 0.0 < sample_size <= 1.0:
        raise ValueError(f"sample size {sample_size!r} must lie in (0, 1]")
    links = len(corrected_grams)
    grams, late, clipped = np.zeros((links, HOURS)), np.zeros(links), np.zeros(links)
    method = np.empty(links, dtype=object)
    for link, value in enumerate(corrected_grams):
        if value <= 0:
            method[link] = METHOD_NEGATIVE if value < 0 else METHOD_ZERO
            clipped[link] = -value if value < 0 else 0.0
            continue
        day, night = events.day_grams[link] / sample_size, events.late_grams[link] / sample_size
        total = day.sum()
        if total > 0 and minimum_shape_coverage <= total / value <= 1.0 / minimum_shape_coverage:
            method[link] = METHOD_EVENTS
        elif events.day_entries[link].sum() > 0:
            method[link] = METHOD_TRAFFIC
            day, night = events.day_entries[link], events.late_entries[link]
        else:
            method[link] = METHOD_FLAT
            day, night = np.full(HOURS, 1.0), np.zeros(HOURS)
        factor = value / day.sum()
        hours = factor * (day + night)
        late[link] = factor * night.sum()
        negative = hours < 0
        if negative.any():
            target = hours.sum()
            clipped[link] = -hours[negative].sum()
            hours = np.where(negative, 0.0, hours)
            hours = hours * (max(target, 0.0) / hours.sum()) if hours.sum() > 0 else hours
        grams[link] = hours
    return HourlyEmissions(grams, method, late, clipped)


def shares_report(emissions: HourlyEmissions, inside_fraction: np.ndarray, maximum_fallback_share: float,
                  maximum_clipped_share: float) -> dict:
    """Primary and fallback rates by link count and by emission inside the domain; raises above the bounds."""
    inside = inside_fraction * emissions.grams.sum(axis=1)
    domain = float(inside.sum())
    if domain <= 0:
        raise ValueError("no positive NOx emission on any link of the domain")
    methods = {}
    for name in (METHOD_EVENTS, METHOD_TRAFFIC, METHOD_FLAT, METHOD_ZERO, METHOD_NEGATIVE):
        mask = emissions.method == name
        methods[name] = {"links": int(mask.sum()), "emission_share": float(inside[mask].sum() / domain)}
    fallback_share = sum(methods[name]["emission_share"] for name in FALLBACK_METHODS)
    clipped = float((inside_fraction * emissions.clipped_grams).sum())
    clipped_share = clipped / domain
    with_value = sum(methods[name]["links"] for name in (METHOD_EVENTS,) + FALLBACK_METHODS)
    logger.info("%s hourly shape of %d links with emission: primary (events) %d, fallback traffic %d, flat %d "
                "(%.3f%% of the domain emission on a fallback); %d links with a negative corrected value; "
                "%.3g g negative mass clipped (%.4f%%)", _LOG_TAG, with_value, methods[METHOD_EVENTS]["links"],
                methods[METHOD_TRAFFIC]["links"], methods[METHOD_FLAT]["links"], 100.0 * fallback_share,
                methods[METHOD_NEGATIVE]["links"], clipped, 100.0 * clipped_share)
    if fallback_share > maximum_fallback_share:
        raise ValueError(f"{100.0 * fallback_share:.2f}% of the domain emission is on links whose event shape does "
                         f"not fit the corrected value (bound {100.0 * maximum_fallback_share:.2f}%); the events and "
                         "the per-link file do not belong together, or the link ids or units differ")
    if clipped_share > maximum_clipped_share:
        raise ValueError(f"negative emission of {100.0 * clipped_share:.3f}% of the domain emission would be "
                         f"clipped (bound {100.0 * maximum_clipped_share:.3f}%)")
    late_share = float((inside_fraction * emissions.late_grams).sum() / domain)
    return {"links_by_method": methods, "fallback_emission_share": fallback_share,
            "clipped_grams": clipped, "clipped_share": clipped_share,
            "folded_after_24h_share": late_share, "domain_emission_kg_per_day": domain / 1000.0}
