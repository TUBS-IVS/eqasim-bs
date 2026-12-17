"""Count of the secondary legs whose desired length does not fit the donor's travel time (issue #818).

A leg's desired straight-line length and its donor travel time imply a speed. The reference is the
survey's own: per mode and travel-time band, the weighted 95 % and 99 % quantiles of the implied
speed of the MiD legs the distance layers are built from (:func:`speed_reference`, called by the
layer builder ``braunschweig.popsim.distance_distributions.run``, which stores the result in every
layer's mode entry under :data:`SPEED_FIT_REFERENCE_KEY`). After every plan build the secondary
location stage counts, per mode and band, the legs whose implied speed is above the 99 % reference
(:func:`speed_fit_counts`): by construction 1 % of the survey's own legs are, so the excess over 1 %
of the rated legs measures how many desired lengths do not fit their travel time. No threshold is
invented; nothing is capped or rejected (ADR-0207).

Scope: the count covers the legs of the bounded chains, the ones the plan builder draws a length for
and the chain solver places. Legs of unbounded chains (no origin or no destination) get their lengths in
the fallback placer (``fallback._fallback_place``) and are outside it; the stage reports their number
next to the count (block ``speed_fit``, key ``unbounded_chains_left_out``).

Units: distances in metres (straight line), travel times in seconds, speeds in km/h on the ROUTED
length (straight line times ``braunschweig.constants.ROUTED_DETOUR_FACTOR``, the factor the layer
builder divides the MiD routed lengths by).

This module imports only numpy, pandas and ``braunschweig.constants``: it is part of the import
closure of both stages (the layer builder and the secondary location stage), and both hash it into
their synpp validation token. It lives in ``braunschweig.popsim`` (whose ``__init__`` imports
nothing) so that the layer builder never imports the secondary location stage's package.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from braunschweig.constants import ROUTED_DETOUR_FACTOR

#: Upper bounds (seconds) of the travel-time bands of the reference and the count: 5, 15, 30 and 60
#: minutes. Five bands ``(0, 300], (300, 900], (900, 1800], (1800, 3600], (3600, inf)``; a band is
#: found as the sampler finds a layer's class (``np.searchsorted`` on the upper bounds, a travel time
#: equal to a bound belongs to the band it ends).
SPEED_FIT_BAND_BOUNDS_S = (300.0, 900.0, 1800.0, 3600.0)

#: ASSUMPTION (design of 17 December 2026, issue #818): a band needs at least 500 rated MiD legs for a
#: usable 99 % quantile (five legs above it). Below, the band has no reference and its legs are
#: counted as ``n_without_reference``, never rated.
SPEED_FIT_MIN_REFERENCE_LEGS = 500

#: Key of the reference in a distance layer's mode entry (next to ``bounds`` and ``distributions``).
SPEED_FIT_REFERENCE_KEY = "implied_speed_reference"

#: Quantile level the count compares with; the share of the survey's own legs above it is 1 - level.
SPEED_FIT_LEVEL = 0.99

#: Band label of the legs whose travel time is missing, zero, negative or infinite: they have no band.
NO_TRAVEL_TIME_BAND = "without travel time"

#: Layer label of the legs the plan frame gives no distance label (shop, escort, fixed-anchor legs).
UNLABELLED = "unlabelled"

#: The integer counts of one cell; ``expected_above_p99`` and ``excess`` are derived from them.
COUNT_KEYS = ("n_legs", "n_rated", "n_without_travel_time", "n_without_reference", "n_above_p99")

_BAND_LABELS = ("up to 5 min", "5 to 15 min", "15 to 30 min", "30 to 60 min", "over 60 min")


def band_label(band: int) -> str:
    """Readable label of band ``band`` (0 to 4) of :data:`SPEED_FIT_BAND_BOUNDS_S`."""
    return _BAND_LABELS[band]


def implied_speed_kmh(distance_m: float, travel_time_s: float) -> Optional[float]:
    """Speed in km/h on the routed length of a leg of ``distance_m`` straight-line metres.

    None unless ``travel_time_s`` is finite and above 0: such a leg implies no speed.
    """
    if not (math.isfinite(travel_time_s) and travel_time_s > 0.0):
        return None
    return distance_m * ROUTED_DETOUR_FACTOR / travel_time_s * 3.6


def _implied_speeds_kmh(distance_m: np.ndarray, travel_time_s: np.ndarray) -> tuple:
    """Vectorised :func:`implied_speed_kmh` (the same floating-point operations): ``(speeds, rated)``.

    ``speeds`` is NaN where ``rated`` is False.
    """
    rated = np.isfinite(travel_time_s) & (travel_time_s > 0.0)
    speeds = np.full(len(distance_m), np.nan)
    speeds[rated] = distance_m[rated] * ROUTED_DETOUR_FACTOR / travel_time_s[rated] * 3.6
    return speeds, rated


def _bands(travel_time_s: np.ndarray) -> np.ndarray:
    return np.searchsorted(np.asarray(SPEED_FIT_BAND_BOUNDS_S), travel_time_s)


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, level: float) -> float:
    """The first sorted value whose cumulative weight share reaches ``level``.

    The inverse-CDF rule of the sampler (``distance_sampling._sample_leg_distance`` takes the first
    value whose cdf is not below the uniform number).
    """
    order = np.argsort(values, kind="stable")
    cumulative = np.cumsum(weights[order])
    share = cumulative / cumulative[-1]
    return float(values[order][int(np.count_nonzero(level > share))])


def speed_reference(legs: pd.DataFrame) -> Dict[str, Dict[str, List[Any]]]:
    """Weighted 95 % and 99 % implied speed per mode and travel-time band of the survey ``legs``.

    ``legs`` has ``mode``, ``travel_time`` (s), ``distance`` (m, straight line) and ``weight``. Legs
    without a positive finite travel time are not rated. Returns ``{mode: {"band_bounds_s",
    "p95_kmh", "p99_kmh", "n_legs"}}`` with one list entry per band (five; ``band_bounds_s`` holds the
    four inner bounds, the last band is open); a quantile is None where the band has fewer than
    :data:`SPEED_FIT_MIN_REFERENCE_LEGS` rated legs, or where their weights sum to no positive number.
    """
    reference: Dict[str, Dict[str, List[Any]]] = {}
    for mode in sorted(legs["mode"].unique()):
        mode_legs = legs[legs["mode"] == mode]
        speeds, rated = _implied_speeds_kmh(mode_legs["distance"].to_numpy(dtype=float),
                                            mode_legs["travel_time"].to_numpy(dtype=float))
        weights = mode_legs["weight"].to_numpy(dtype=float)
        bands = _bands(mode_legs["travel_time"].to_numpy(dtype=float))
        entry: Dict[str, List[Any]] = {"band_bounds_s": list(SPEED_FIT_BAND_BOUNDS_S), "p95_kmh": [],
                                       "p99_kmh": [], "n_legs": []}
        for band in range(len(SPEED_FIT_BAND_BOUNDS_S) + 1):
            in_band = rated & (bands == band)
            n_legs = int(in_band.sum())
            usable = n_legs >= SPEED_FIT_MIN_REFERENCE_LEGS and weights[in_band].sum() > 0.0
            for level, key in ((0.95, "p95_kmh"), (SPEED_FIT_LEVEL, "p99_kmh")):
                entry[key].append(_weighted_quantile(speeds[in_band], weights[in_band], level) if usable else None)
            entry["n_legs"].append(n_legs)
        reference[mode] = entry
    return reference


def reference_by_mode(distributions: Mapping[str, Any]) -> Dict[str, Dict[str, List[Any]]]:
    """The reference of each mode in ``distributions``, purpose-layered or legacy mode-keyed.

    Purpose-layered ``{purpose: {mode: entry}}``: the reference of the first layer whose mode entry
    holds one (the builder gives every layer of a mode the same). Legacy ``{mode: entry}``: the entry's.
    A mode without any reference is absent.
    """
    if not distributions:
        return {}
    if "distributions" in next(iter(distributions.values())):
        layers = [distributions]
    else:
        layers = list(distributions.values())
    found: Dict[str, Dict[str, List[Any]]] = {}
    for modes in layers:
        for mode, entry in modes.items():
            if mode not in found and SPEED_FIT_REFERENCE_KEY in entry:
                found[mode] = entry[SPEED_FIT_REFERENCE_KEY]
    return found


def _with_derived(counts: Dict[str, int]) -> Dict[str, Any]:
    expected = (1.0 - SPEED_FIT_LEVEL) * counts["n_rated"]
    return {**counts, "expected_above_p99": expected, "excess": counts["n_above_p99"] - expected}


def _count_cells(frame: pd.DataFrame, keys: Sequence[str]) -> Dict[str, Any]:
    """Nested ``{key values...: counts}`` of ``frame`` (one row per leg, one 0/1 column per count)."""
    nested: Dict[str, Any] = {}
    for values, cell in frame.groupby(list(keys), sort=True):
        values = values if isinstance(values, tuple) else (values,)
        target = nested
        for value in values[:-1]:
            target = target.setdefault(str(value), {})
        target[str(values[-1])] = _with_derived({key: int(cell[key].sum()) for key in COUNT_KEYS})
    return nested


def empty_speed_fit_counts() -> Dict[str, Any]:
    """The result of :func:`speed_fit_counts` for a plan build without any leg."""
    return {"by_mode_and_band": {}, "by_mode": {}, "by_layer_label": {}}


def speed_fit_counts(plans_df: pd.DataFrame, problems: list, distributions: Mapping[str, Any]) -> Dict[str, Any]:
    """Count the legs of one plan build whose implied speed is above the survey's 99 % speed.

    Scope: ``plans_df`` holds the legs of the bounded chains only; the legs of unbounded chains get their
    lengths in the fallback placer and are not counted here (the stage reports how many it left out).

    ``plans_df`` has one row per leg (``_problem_idx``, ``_leg_index``, ``distance_meters``, optional
    ``_distance_label``); the leg's mode and travel time are ``problems[i]["modes"][j]`` and
    ``problems[i]["travel_times"][j]``. The reference is read from ``distributions``
    (:func:`reference_by_mode`). Each leg is counted once, in this order: a mode without any
    reference -> ``n_without_reference``; no positive finite travel time -> ``n_without_travel_time``;
    a band without a 99 % speed -> ``n_without_reference``; otherwise ``n_rated``, and
    ``n_above_p99`` when its speed is above that band's 99 % speed.

    Returns ``{"by_mode_and_band": {mode: {band label: counts}}, "by_mode": {mode: counts},
    "by_layer_label": {label: {mode: counts}}}`` with counts ``n_legs``, ``n_rated``,
    ``n_without_travel_time``, ``n_without_reference``, ``n_above_p99``, ``expected_above_p99``
    (1 % of ``n_rated``) and ``excess`` (``n_above_p99 - expected_above_p99``). A leg without a
    travel time is in band :data:`NO_TRAVEL_TIME_BAND`; ``by_layer_label`` is ``{}`` when the frame has
    no ``_distance_label`` column, and a leg with a None label is in :data:`UNLABELLED`.
    """
    if len(plans_df) == 0:
        return empty_speed_fit_counts()
    problem_index = plans_df["_problem_idx"].to_numpy()
    leg_index = plans_df["_leg_index"].to_numpy()
    modes = np.array([problems[p]["modes"][leg] for p, leg in zip(problem_index, leg_index)], dtype=object)
    travel_time_s = np.array([float(problems[p]["travel_times"][leg]) for p, leg in zip(problem_index, leg_index)],
                             dtype=float)
    speeds, has_travel_time = _implied_speeds_kmh(plans_df["distance_meters"].to_numpy(dtype=float), travel_time_s)
    bands = _bands(travel_time_s)

    references = reference_by_mode(distributions)
    has_mode_reference = np.array([mode in references for mode in modes], dtype=bool)
    p99 = np.full(len(plans_df), np.nan)
    for mode, reference in references.items():
        # A finite positive travel time falls into one of the five bands (index 0 to 4).
        in_mode = (modes == mode) & has_travel_time
        by_band = np.array([np.nan if value is None else float(value) for value in reference["p99_kmh"]])
        p99[in_mode] = by_band[bands[in_mode]]
    has_band_reference = ~np.isnan(p99)

    without_reference = ~has_mode_reference | (has_travel_time & ~has_band_reference)
    without_travel_time = has_mode_reference & ~has_travel_time
    rated = has_mode_reference & has_travel_time & has_band_reference
    legs = pd.DataFrame({
        "mode": modes,
        "band": np.where(has_travel_time, [band_label(min(int(band), 4)) for band in bands], NO_TRAVEL_TIME_BAND),
        "n_legs": 1,
        "n_rated": rated.astype(int),
        "n_without_travel_time": without_travel_time.astype(int),
        "n_without_reference": without_reference.astype(int),
        "n_above_p99": (rated & (speeds > np.where(rated, p99, np.inf))).astype(int),
    })
    counts = {"by_mode_and_band": _count_cells(legs, ["mode", "band"]),
              "by_mode": _count_cells(legs, ["mode"]), "by_layer_label": {}}
    if "_distance_label" in plans_df.columns:
        labels = plans_df["_distance_label"].to_numpy(dtype=object)
        legs["label"] = [UNLABELLED if label is None or label != label else str(label) for label in labels]
        counts["by_layer_label"] = _count_cells(legs, ["label", "mode"])
    return counts


def _merge_cells(total: Mapping[str, Any], part: Mapping[str, Any]) -> Dict[str, Any]:
    """Sum two nested ``{...: counts}`` trees; a node is a counts cell when it holds ``n_legs``."""
    merged: Dict[str, Any] = {}
    for key in sorted(set(total) | set(part)):
        if key not in part or key not in total:
            # A copy, so the result never shares a cell with an input that may be merged again.
            merged[key] = copy.deepcopy(total[key] if key in total else part[key])
        elif "n_legs" in part[key]:
            merged[key] = _with_derived({name: int(total[key][name]) + int(part[key][name]) for name in COUNT_KEYS})
        else:
            merged[key] = _merge_cells(total[key], part[key])
    return merged


def merge_speed_fit_counts(total: Mapping[str, Any], part: Mapping[str, Any]) -> Dict[str, Any]:
    """Sum the counts of two :func:`speed_fit_counts` results; ``expected_above_p99`` and ``excess`` anew."""
    return {name: _merge_cells(total.get(name, {}), part.get(name, {})) for name in empty_speed_fit_counts()}
