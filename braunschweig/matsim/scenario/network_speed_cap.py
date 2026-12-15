"""Cap the free speed of the road links of a MATSim network file (ADR-0218).

pt2matsim's OSM converter (``Osm2MultimodalNetwork``, stage ``matsim.scenario.supply.osm``) takes an OSM ``maxspeed``
tag over its per-way-type default and has no upper bound, so motorway sections without a limit come out far above
the speed that is driven. :func:`cap_car_freespeed` lowers the free speed of every link that cars or trucks may use to
a configured cap and leaves every other byte of the file as pt2matsim wrote it. The cap value and why it is an
assumption are in ADR-0218 and the config key ``car_max_freespeed_kmh`` of ``configs/base_bs.yml``.

The file is rewritten line by line rather than parsed and re-serialised: a MATSim network writer puts each ``<link``
start tag on one line, and a line-wise edit of the one ``freespeed`` attribute keeps attribute order, the DOCTYPE and
the link attributes untouched. Every line that opens a ``<link`` element must yield its id, length, free speed and
modes, else the function raises, so an unexpected layout can never pass unchanged and uncapped.
"""
from __future__ import annotations

import gzip
import io
import re

#: Modes that drive on roads; a link that allows any of them is a road link and gets the cap.
ROAD_MODES = frozenset({"car", "car_passenger", "truck"})

_KMH_PER_MS = 3.6

# A ``<link`` start tag (not ``<links``): the name followed by whitespace or the end of the tag.
_LINK_OPEN = re.compile(r"<link(?=[\s>/])")
_ATTRIBUTE = re.compile(r'\s([A-Za-z_:][\w:.-]*)="([^"]*)"')
_FREESPEED = re.compile(r'(\sfreespeed=")([^"]*)(")')


def _parse_link_line(line: str, line_number: int) -> dict:
    """The attributes of the ``<link`` start tag on ``line``; raises when one of the needed ones is missing."""
    attributes = dict(_ATTRIBUTE.findall(line))
    missing = [name for name in ("id", "length", "freespeed", "modes") if name not in attributes]
    if missing or len(_FREESPEED.findall(line)) != 1:
        raise ValueError(
            "network speed cap: cannot read the <link> start tag on line %d (link id %r, missing attributes %s); "
            "the cap expects one link start tag per line with id, length, freespeed and modes, as MATSim's "
            "network writer produces: %s" % (line_number, attributes.get("id"), missing or "none", line.strip()))
    try:
        attributes["length_m"] = float(attributes["length"])
        attributes["freespeed_ms"] = float(attributes["freespeed"])
    except ValueError as error:
        raise ValueError("network speed cap: link %r on line %d has a non-numeric length or freespeed (%s)"
                         % (attributes["id"], line_number, error)) from error
    return attributes


def cap_car_freespeed(
    input_path: str, output_path: str, max_freespeed_kmh: float, *, allow_no_road_modes: bool = False
) -> dict:
    """Write ``input_path`` (gzip MATSim network XML) to ``output_path`` with road-link free speeds capped.

    Every link whose ``modes`` contain one of :data:`ROAD_MODES` gets ``freespeed = min(freespeed,
    max_freespeed_kmh / 3.6)`` (m/s); a link above the cap gets the cap written as Python's shortest round-trip
    float text. Links without a road mode (rail, pt only) and every other byte stay as they are. The output is
    gzip with mtime 0 and no file name in the header, so the same input gives the same bytes.

    Returns the counts the stage reports: ``links_seen``, ``car_links_seen``, ``car_links_capped``,
    ``capped_length_km`` (sum of the capped links' lengths), ``max_freespeed_before_kmh`` and
    ``max_freespeed_after_kmh`` over the road links. Raises ``ValueError`` for a cap that is not > 0, for a
    ``<link`` line it cannot read and for a network without any road link (a format the parse does not match).
    Pass ``allow_no_road_modes`` for a nonempty enriched network that can contain transit links only.
    Switching the cap off (``None``) is the caller's job.
    """
    if max_freespeed_kmh is None or not max_freespeed_kmh > 0:
        raise ValueError("network speed cap: max_freespeed_kmh must be > 0 km/h, got %r" % (max_freespeed_kmh,))
    cap_ms = float(max_freespeed_kmh) / _KMH_PER_MS
    cap_text = repr(cap_ms)

    links_seen = 0
    car_links_seen = 0
    car_links_capped = 0
    capped_length_m = 0.0
    max_before_ms = 0.0
    max_after_ms = 0.0

    with gzip.open(input_path, "rt", encoding="utf-8", newline="") as source, \
            open(output_path, "wb") as raw_target, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw_target, mtime=0) as gzip_target, \
            io.TextIOWrapper(gzip_target, encoding="utf-8", newline="") as target:
        for line_number, line in enumerate(source, start=1):
            openings = len(_LINK_OPEN.findall(line))
            if openings == 0:
                target.write(line)
                continue
            if openings > 1:
                raise ValueError("network speed cap: line %d opens %d <link> elements; the cap expects one per line"
                                 % (line_number, openings))
            link = _parse_link_line(line, line_number)
            links_seen += 1
            modes = {mode.strip() for mode in link["modes"].split(",")}
            if modes & ROAD_MODES:
                car_links_seen += 1
                max_before_ms = max(max_before_ms, link["freespeed_ms"])
                if link["freespeed_ms"] > cap_ms:
                    car_links_capped += 1
                    capped_length_m += link["length_m"]
                    line = _FREESPEED.sub(lambda match: match.group(1) + cap_text + match.group(3), line)
                    max_after_ms = max(max_after_ms, cap_ms)
                else:
                    max_after_ms = max(max_after_ms, link["freespeed_ms"])
            target.write(line)

    if car_links_seen == 0 and not (allow_no_road_modes and links_seen):
        raise ValueError("network speed cap: %s has %d links but none with a road mode %s; the network or its "
                         "modes attribute is not what the cap expects" % (input_path, links_seen, sorted(ROAD_MODES)))
    return {
        "links_seen": links_seen,
        "car_links_seen": car_links_seen,
        "car_links_capped": car_links_capped,
        "capped_length_km": capped_length_m / 1000.0,
        "max_freespeed_before_kmh": max_before_ms * _KMH_PER_MS,
        "max_freespeed_after_kmh": max_after_ms * _KMH_PER_MS,
    }
