"""MATSim vehicles writer with cross-cordon in-commuter injection (terminal).

Overrides matsim.scenario.vehicles: appends the injected in-commuter car vehicles to
the resident vehicles before the SAME write. Two independent in-commuter sources are
merged: the SvB cross-cordon commuters (braunschweig.synthesis.incommuters) and the
student in-commuters (braunschweig.synthesis.student_incommuters, #140 Task 5 review
fix). With the German fleet active (``vehicles_method:"household"``) the SvB
in-commuter cars are drawn from the NDS fleet and introduce their own distinct HBEFA
:class:`VehicleType` records, so those are merged into the resident type table
(de-duplicated by ``type_id``) before the write; with the legacy fleet the in-commuter
cars reuse the existing ``default_car`` type, so the merged type table is unchanged.
Student in-commuters have no fleet model and always reuse the legacy ``default_car`` /
``default_car_passenger`` types (see student_incommuters._inject), so their
``vehicle_types`` frame is always empty. OFF (cordon disabled) -> both in-commuter
frames empty -> byte-identical.

Cost per kilometre of every car (issue #930): with ``driving_cost_per_car_enabled`` the cars AFTER the merge get the
vehicle attribute ``driving_cost_eur_per_km`` from ``braunschweig.costs.attach.add_vehicle_costs``, which the population
writer calls on the same cars. Off -> no column -> byte-identical.
"""
from __future__ import annotations

import logging

import pandas as pd

import matsim.scenario.vehicles as base
from braunschweig import synpp_tokens
from braunschweig.costs import attach as _cost_attach
from braunschweig.synthesis.incommuter_merge import _base as _merge_base
from braunschweig.synthesis.incommuter_merge._base import concat_frame

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``base`` is the upstream stage this
# one extends; ``matsim.writers`` is reached through ``base``, so it is hashed by name.
_HELPER_MODULES = (base, _merge_base, _cost_attach)
#: The rest of what the costs per car run (issue #930), hashed by name.
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.writers",
    "matsim.scenario.population",
    "braunschweig.costs.driving_costs",
    "braunschweig.costs.switch",
    "braunschweig.data.kba.fleet_tables",
    "braunschweig.synthesis.vehicles.residential_parking",
    "braunschweig.synthesis.vehicles.age_income",
    "braunschweig.synthesis.vehicles.holder",
)

logger = logging.getLogger(__name__)


def configure(context):
    base.configure(context)
    _cost_attach.configure_driving_costs(context)
    context.config("cordon_enabled", False)
    if context.config("cordon_enabled"):
        context.stage("braunschweig.synthesis.incommuters")
        context.stage("braunschweig.synthesis.student_incommuters")


def validate(context):
    """Include the helper modules' source in synpp's stage cache identity (ADR-0136).

    With the costs per car on, the token also holds the digest of the committed price table.
    """
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    files = _cost_attach.table_files(context)
    if files:
        token["files"] = files
    return token


def _merge_incommuter_vehicles(df_vehicles, df_vehicle_types, inc):
    """Append one in-commuter source's vehicles/vehicle_types onto the running
    (df_vehicles, df_vehicle_types) pair. Shared by the SvB and student merge
    calls in :func:`execute` so both sources are handled identically."""
    df_vehicles = concat_frame(df_vehicles, inc["vehicles"], "vehicle_id")
    # Register the in-commuter cars' distinct HBEFA types (German fleet) that are
    # not already in the resident type table; de-duplicate by type_id so a type
    # shared with the resident fleet is written once. Empty for the legacy fleet
    # (in-commuter cars reuse default_car) -> the type table is unchanged.
    inc_types = inc.get("vehicle_types")
    if inc_types is not None and len(inc_types) > 0:
        df_vehicle_types = pd.concat([df_vehicle_types, inc_types], ignore_index=True)
        df_vehicle_types = df_vehicle_types.drop_duplicates(
            subset="type_id").reset_index(drop=True)
    return df_vehicles, df_vehicle_types


def execute(context):
    output_path = "%s/vehicles.xml.gz" % context.path()
    df_vehicle_types, df_vehicles = context.stage("synthesis.vehicles.vehicles")
    # Every resident owns a vehicle here (at least the car_passenger one), so these are the residents (issue #930).
    resident_owner_ids = df_vehicles["owner_id"].unique() if context.config(_cost_attach.KEY_ENABLED) else None
    if context.config("cordon_enabled"):
        inc = context.stage("braunschweig.synthesis.incommuters")
        df_vehicles, df_vehicle_types = _merge_incommuter_vehicles(
            df_vehicles, df_vehicle_types, inc)

        student_inc = context.stage("braunschweig.synthesis.student_incommuters")
        df_vehicles, df_vehicle_types = _merge_incommuter_vehicles(
            df_vehicles, df_vehicle_types, student_inc)
    if context.config(_cost_attach.KEY_ENABLED):
        counts = {}
        df_vehicles = _cost_attach.add_vehicle_costs(context, df_vehicles, resident_owner_ids, report=counts)
        context.set_info("driving_costs", {"cars": counts})
    else:
        logger.info("[driving_costs] %s is false -- no vehicle carries a cost per kilometre.", _cost_attach.KEY_ENABLED)
    return base.write_vehicles(output_path, df_vehicle_types, df_vehicles, context)
