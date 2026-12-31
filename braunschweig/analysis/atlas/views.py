"""Display configuration of the results page (``views.yml``): load and validate.

Every number decision the page shows (class breaks, rounding, what is drawn above which volume,
the bound on modes summed into "other") is a setting in ``views.yml``, validated here so that a
wrong setting stops the build instead of producing a misleading map.
"""
from __future__ import annotations

import logging
from pathlib import Path

import yaml

from braunschweig.analysis.atlas import classes as _classes

LOGGER = logging.getLogger(__name__)

VIEWS_FILE = Path(__file__).with_name("views.yml")
MAX_CLASSES = 5  # the field ramp has five steps (design/tokens.json fieldRamp)
#: Hand checks a ledger_evidence entry may name (pro.run_page shows them only for the run they were made on).
LEDGER_CHECKS = {"termination_events", "cutter_bytecode", "stuck_bytecode"}
#: Pages a known_defects entry may put a text on.
DEFECT_PAGES = {"network", "counts"}
#: What a count_comparisons entry states about its run manifest.
COUNT_COMPARISON_FIELDS = ("manifest", "station_table", "year", "sqv_min", "method_key")


def load(path: Path = VIEWS_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        views = yaml.safe_load(handle)
    validate(views)
    return views


def known_defects(views: dict, run_id: str, page: str) -> list:
    """The texts of the known defects of THIS run on one page (``known_defects``), as ``[{"key": ...}]``: a defect was
    found in one run and is stated for no other."""
    return [{"key": entry["texts"][page]} for entry in views.get("known_defects") or []
            if entry["run_id"] == run_id and page in entry["texts"]]


def video_texts(views: dict, manifest_id: str) -> dict:
    """Label and caption of the video: those written for its render run (``video_texts``), else neutral ones, because
    the time window, the extent and the colours are facts of one render."""
    for entry in views.get("video_texts") or []:
        if entry["manifest"] == manifest_id:
            return {"label_key": entry["label_key"], "caption_key": entry["caption_key"]}
    LOGGER.info("[atlas] no video_texts entry for %s: the video gets the neutral label and caption", manifest_id)
    return {"label_key": "region.video_label", "caption_key": "region.video_caption"}


def count_comparison(views: dict, manifest_id: str) -> dict:
    """What the count page states about one count manifest (``count_comparisons``); an unlisted manifest raises."""
    for entry in views.get("count_comparisons") or []:
        if entry["manifest"] == manifest_id:
            return entry
    raise ValueError(f"views.yml count_comparisons has no entry for {manifest_id}: the station table, the year, the rule "
                     "and the method text of the count page belong to one count manifest; add them for this one")


def _is_multiple(value: float, step: float) -> bool:
    return abs(value / step - round(value / step)) < 1e-6 and round(value / step) >= 1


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
        elif bin_width is not None and isinstance(spec.get("decimals"), int) \
                and not _is_multiple(bin_width, 10.0 ** -spec["decimals"]):
            # values are binned as displayed: between two displayed values such bins stay empty, and their edges round
            errors.append(f"classes {key}: histogram_bin {bin_width} is no whole multiple of the display step "
                          f"{10.0 ** -spec['decimals']:g} (decimals {spec['decimals']})")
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
    groups = views.get("groups") or {}
    if not groups.get("figures") or not groups.get("dimensions"):
        errors.append("groups: need figures and dimensions")
    for dimension, values in (groups.get("dimensions") or {}).items():
        if not values or len(set(map(str, values))) != len(values):
            errors.append(f"groups {dimension}: values must be a non-empty list without repeats")
    if not views.get("eu_su1_classes"):
        errors.append("eu_su1_classes: list the MB16 classes in display order")
    classes = views.get("classes") or {}
    for key in views.get("form_indicators") or []:
        if key not in classes:
            errors.append(f"form_indicators {key}: no class breaks under classes")
    climate = views.get("climate") or {}
    if not all(climate.get(k) for k in ("energy_classes", "euro_classes", "decimals", "expected_air")):
        errors.append("climate: need energy_classes, euro_classes, decimals and expected_air")
    if not (views.get("about") or {}).get("data_sources"):
        errors.append("about: list the data sources (Data Registry ids)")
    for entry in views.get("ledger_evidence") or []:
        unknown = set(entry.get("checks") or []) - LEDGER_CHECKS
        if not entry.get("run_id") or not entry.get("manifest") or not entry.get("checks") or unknown:
            errors.append(f"ledger_evidence {entry}: need run_id, manifest and checks out of {sorted(LEDGER_CHECKS)}")
    for entry in views.get("known_defects") or []:
        texts = entry.get("texts") or {}
        if not entry.get("run_id") or not entry.get("manifest") or not texts or set(texts) - DEFECT_PAGES:
            errors.append(f"known_defects {entry}: need run_id, manifest and texts for pages out of {sorted(DEFECT_PAGES)}")
    for entry in views.get("video_texts") or []:
        if not all(entry.get(field) for field in ("manifest", "label_key", "caption_key")):
            errors.append(f"video_texts {entry}: need manifest, label_key and caption_key")
    for entry in views.get("count_comparisons") or []:
        if not all(entry.get(field) for field in COUNT_COMPARISON_FIELDS):
            errors.append(f"count_comparisons {entry}: need {', '.join(COUNT_COMPARISON_FIELDS)}")
    for key in ("stuck_top_links", "cordon_top_gates"):
        value = (views.get("pro") or {}).get(key)
        if not isinstance(value, int) or value < 1:
            errors.append(f"pro {key} must be a positive integer")
    if errors:
        raise ValueError("views.yml is invalid:\n  " + "\n  ".join(errors))
