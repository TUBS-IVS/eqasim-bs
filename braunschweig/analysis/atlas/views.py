"""Display configuration of the results page (``views.yml``): load and validate.

Every number decision the page shows (class breaks, rounding, what is drawn above which volume,
the bound on modes summed into "other") is a setting in ``views.yml``, validated here so that a
wrong setting stops the build instead of producing a misleading map.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from braunschweig.analysis.atlas import classes as _classes

VIEWS_FILE = Path(__file__).with_name("views.yml")
MAX_CLASSES = 5  # the field ramp has five steps (design/tokens.json fieldRamp)


def load(path: Path = VIEWS_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        views = yaml.safe_load(handle)
    validate(views)
    return views


def validate(views: dict) -> None:
    """Raise ``ValueError`` naming every defect of the display configuration."""
    errors = []
    if views.get("format") != 1:
        errors.append(f"format must be 1, got {views.get('format')!r}")
    for key, spec in (views.get("classes") or {}).items():
        breaks = spec.get("breaks") or []
        if len(breaks) < 1 or len(breaks) + 1 > MAX_CLASSES:
            errors.append(f"classes {key}: {len(breaks)} breaks give {len(breaks) + 1} classes (1 to {MAX_CLASSES})")
        if any(b2 <= b1 for b1, b2 in zip(breaks, breaks[1:])):
            errors.append(f"classes {key}: breaks {breaks} are not strictly increasing")
        if not isinstance(spec.get("decimals"), int) or spec["decimals"] < 0:
            errors.append(f"classes {key}: decimals must be a non-negative integer")
        bin_width = spec.get("histogram_bin")
        if bin_width is not None and (not isinstance(bin_width, (int, float)) or bin_width <= 0):
            errors.append(f"classes {key}: histogram_bin must be positive or null")
        elif bin_width is not None and breaks and not _classes.breaks_aligned(breaks, bin_width):
            # a bin straddling a break would be drawn in one class while it holds values of two
            errors.append(f"classes {key}: breaks {breaks} are not whole multiples of histogram_bin {bin_width}")
        if spec.get("axis") not in (None, "log"):
            errors.append(f"classes {key}: axis must be log or absent")
    network = views.get("network") or {}
    widths = network.get("line_width_px") or []
    for vehicle, breaks in (network.get("volume_breaks") or {}).items():
        if any(b2 <= b1 for b1, b2 in zip(breaks, breaks[1:])) or not breaks:
            errors.append(f"network volume_breaks {vehicle}: {breaks} are not strictly increasing")
        if len(breaks) != len(widths):
            errors.append(f"network volume_breaks {vehicle}: {len(breaks)} classes but {len(widths)} line widths")
    seen = {}
    for group, classes in (network.get("road_groups") or {}).items():
        for road_class in classes:
            if road_class in seen:
                errors.append(f"road class {road_class} is in road groups {seen[road_class]} and {group}")
            seen[road_class] = group
    bound = views.get("other_mode_bound_pp")
    if not isinstance(bound, (int, float)) or bound < 0:
        errors.append("other_mode_bound_pp must be a non-negative number of percentage points")
    day = views.get("day") or {}
    if not 0 <= day.get("first_hour", -1) < day.get("last_hour", -1):
        errors.append("day: need 0 <= first_hour < last_hour")
    if errors:
        raise ValueError("views.yml is invalid:\n  " + "\n  ".join(errors))
