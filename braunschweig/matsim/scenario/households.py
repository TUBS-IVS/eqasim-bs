"""MATSim households writer with cross-cordon in-commuter injection (terminal).

Overrides matsim.scenario.households: appends the injected in-commuter persons (each a
single-person household) to the resident persons before the SAME write -- both the SvB
cross-cordon commuters (braunschweig.synthesis.incommuters) and the student in-commuters
(braunschweig.synthesis.student_incommuters, #140 Task 5). OFF -> both in-commuter frames
empty -> byte-identical.
"""
from __future__ import annotations

import matsim.scenario.households as base
from braunschweig import synpp_tokens
from braunschweig.synthesis.incommuter_merge import _base as _merge_base
from braunschweig.synthesis.incommuter_merge._base import (assert_unique_ids,
                                                            concat_frame)

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``base`` is the upstream stage this
# one extends; ``matsim.writers`` is reached through ``base``, so it is hashed by name.
_HELPER_MODULES = (base, _merge_base)
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.writers", "braunschweig.popsim.driver_preference",
    "braunschweig.popsim.passenger_availability", "braunschweig.popsim.missing",
)


def configure(context):
    base.configure(context)
    sharing = context.config("household_vehicle_sharing_enabled", False)
    if context.config("household_driver_preference_enabled", False):
        if not sharing:
            raise ValueError("Driver preference requires household vehicle sharing")
        context.stage("synthesis.population.sampled")
    if sharing:
        if context.config("vehicles_method", "default") != "household" or not context.config("fleet_model_enabled", True):
            raise ValueError("Household sharing requires vehicles_method=household and an enabled fleet")
        context.stage("synthesis.vehicles.vehicles")
    context.config("cordon_enabled", False)
    if context.config("cordon_enabled"):
        context.stage("braunschweig.synthesis.incommuters")
        context.stage("braunschweig.synthesis.student_incommuters")


def validate(context):
    """Include the helper modules' source in synpp's stage cache identity (ADR-0136)."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")


def resident_inventory(persons, vehicles):
    """Match real vehicles to the pre-cordon resident roster, including unused cars."""
    if not persons["has_license"].isin([True, False]).all():
        raise ValueError("Resident has_license missing or invalid for household vehicle sharing")
    ids = vehicles["vehicle_id"]
    if ids.isna().any() or ids.astype(str).str.strip().eq("").any() or ids.astype(str).duplicated().any():
        raise ValueError("Missing or duplicate MATSim vehicle ID")
    cars = vehicles.loc[vehicles["mode"].eq("car") & vehicles["type_id"].ne("default_car")]
    if cars[["type_id", "owner_id", "household_id"]].isna().any().any():
        raise ValueError("Incomplete real household vehicle record")
    members = persons.set_index("person_id", verify_integrity=True)["household_id"]
    if not cars["owner_id"].map(members).eq(cars["household_id"]).all():
        raise ValueError("Technical owner outside the vehicle's household")
    expected = persons.groupby("household_id", sort=False)["number_of_cars"].max()
    counts = cars.groupby("household_id", sort=False).size().reindex(expected.index, fill_value=0)
    if not expected.eq(counts).all():
        raise ValueError("Real household stock does not match number_of_cars")
    # Keep an explicit zero for residents, distinguishable from injected households.
    pools = dict.fromkeys(expected.index, ())
    for household, vehicle in zip(cars["household_id"], cars["vehicle_id"]):
        pools[household] += (vehicle,)
    return pools


def execute(context):
    output_path = "%s/households.xml.gz" % context.path()
    df_persons = context.stage("synthesis.population.enriched")
    inventory = None
    ranked = None
    if context.config("household_vehicle_sharing_enabled"):
        inventory = resident_inventory(df_persons, context.stage("synthesis.vehicles.vehicles")[1])
        if context.config("household_driver_preference_enabled"):
            from braunschweig.popsim.driver_preference import ranked_pairs
            ranked = ranked_pairs(context.stage("synthesis.population.sampled"), df_persons)
    if context.config("cordon_enabled"):
        svb_persons = context.stage("braunschweig.synthesis.incommuters")["persons"]
        student_persons = context.stage(
            "braunschweig.synthesis.student_incommuters")["persons"]
        # Loud safety net (CLAUDE.md no-silent-corruption): the student stage's
        # household_id block is offset above the resident+SvB range by a fixed
        # assumption (_ID_OFFSET_ABOVE_RESIDENTS), not a hard dependency on the
        # SvB stage's actual count -- verify the two in-commuter blocks never
        # actually overlap before writing them into the same households file.
        assert_unique_ids([svb_persons, student_persons], "household_id",
                         "braunschweig.matsim.scenario.households (SvB vs student "
                         "in-commuter households)")
        df_persons = concat_frame(df_persons, svb_persons, "person_id")
        df_persons = concat_frame(df_persons, student_persons, "person_id")
    if inventory is not None:
        return base.write_households(output_path, df_persons, context, inventory=inventory, ranked=ranked)
    return base.write_households(output_path, df_persons, context)
