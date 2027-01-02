"""synpp stage: car times between the road gates and places beyond the ring, on the nationwide network (#829, ADR-0322).

Reads the main-road network of Germany that the long-haul freight uses and returns a
``braunschweig.data.cordon.gate_times.GateTimes``. Requested only where ``cordon_gate_choice`` is ``travel_time``.
Writes ``cordon_gate_times_report.json`` (limits used, links, kept nodes, distance of each gate to its road).
"""
from __future__ import annotations

import json
import os

import numpy as np

from braunschweig import synpp_tokens
from braunschweig.data.cordon import gate_times as _gate_times
from braunschweig.data.cordon import network_times as _network_times
from braunschweig.data.spatial import cordon as _cordon

REPORT_FILE = "cordon_gate_times_report.json"
#: The speed cap of the simulated road network (same key and default, owned by ``matsim.scenario.supply.osm``).
KEY_MAX_SPEED = "car_max_freespeed_kmh"
DEFAULT_MAX_SPEED_KMH = 130.0

_HELPER_MODULES = (_gate_times, _network_times, _cordon)
_DEFERRED_HELPER_MODULE_NAMES = ()


def validate(context):
    return synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.config("cordon_network_buffer_fraction", 0.10)
    context.config(KEY_MAX_SPEED, DEFAULT_MAX_SPEED_KMH)
    for key, default in ((_gate_times.KEY_MAX_SNAP_DISTANCE, _gate_times.DEFAULT_MAX_SNAP_DISTANCE_M),
                         (_gate_times.KEY_MAX_GATE_DISTANCE, _gate_times.DEFAULT_MAX_GATE_DISTANCE_M)):
        _gate_times.validate_distance_m(key, context.config(key, default))
    context.stage("braunschweig.data.freight.german_wide")
    context.stage("braunschweig.synthesis.cordon_gates")
    context.stage("braunschweig.data.cordon_gemeinden")
    context.stage("data.spatial.municipalities")


def execute(context):
    municipalities = context.stage("data.spatial.municipalities")
    gates = context.stage("braunschweig.synthesis.cordon_gates")["gates"]
    region = _cordon.build_cordon_polygon(
        municipalities,
        _cordon.buffer_m_from_fraction(municipalities, float(context.config("cordon_network_buffer_fraction"))))
    points = context.stage("braunschweig.data.cordon_gemeinden").geometry.representative_point()
    node_xy, links = _network_times.read_car_link_times(
        context.stage("braunschweig.data.freight.german_wide")["network_path"],
        highway_attribute=_gate_times.NATIONAL_HIGHWAY_ATTRIBUTE)
    times = _gate_times.build_gate_times(
        node_xy, links, gates, np.column_stack([points.x, points.y]), region, max_speed_kmh=context.config(KEY_MAX_SPEED),
        max_snap_distance_m=float(context.config(_gate_times.KEY_MAX_SNAP_DISTANCE)),
        max_gate_distance_m=float(context.config(_gate_times.KEY_MAX_GATE_DISTANCE)))
    with open(os.path.join(context.path(), REPORT_FILE), "w", encoding="utf-8") as handle:
        json.dump(times.report, handle, indent=2, sort_keys=True)
    return times
