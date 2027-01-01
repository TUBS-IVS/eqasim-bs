"""The cost per kilometre of the own car on persons and vehicles, for the two MATSim writer stages (issue #930).

``braunschweig.matsim.scenario.vehicles`` and ``...population`` both call :func:`add_vehicle_costs` on their vehicles
AFTER the commuters and students from outside are merged, so one car (``vehicle_id``) has one cost in both files; the
population stage then calls :func:`attach_driving_cost`. The prices never reach the fleet stages.

How the merged frames are read:

* A CAR with a cost is a vehicle of mode ``car`` with a drive type (``powertrain``). ``car_passenger`` vehicles and the
  routing cars of persons without a car of their own (``type_id`` ``default_car``, no drive type) have none, and so do
  the placeholder cars of the students from outside. Such a vehicle has no cost, gets no attribute and enters no mean.
* A RESIDENT is a person without a ``subpopulation`` label (only the in-commuter stages set one, and the population
  stage refuses an in-commuter without it). The vehicles stage has no persons: there a resident car is one whose
  ``owner_id`` owns a vehicle of ``synthesis.vehicles.vehicles`` before the merge.
* The HOUSEHOLD of a car is the ``household_id`` of the person who owns it (``owner_id``). The households from outside
  have ids of their own above the residents' and one person each, so they share no car with a resident.

Cost of a person, the first that exists:

1. the MAIN CAR, the one the plans writer names: ``matsim.scenario.population.driven_vehicles`` (``owner_main_car``) and
   then the first car of the owner in frame order, which is also the writer's choice with
   ``household_vehicle_sharing_enabled``. Without that switch and without the column the attribute ``vehicles`` lists
   every car of the owner, and the writer does not decide which one MATSim takes;
2. the mean of the cars of the household;
3. the mean of the RESIDENTS' cars (counted; the cars from outside are not in it).
"""
from __future__ import annotations

import logging
import os

import numpy as np
import pandas as pd

import matsim.scenario.population as base
from braunschweig import synpp_tokens
from braunschweig.costs import driving_costs
from braunschweig.costs.switch import KEY_ENABLED, configure_switch

LOG = logging.getLogger(__name__)
_TAG = "[driving_costs]"

#: What the cost holds, one of ``driving_costs.COST_PARTS``.
KEY_PARTS = "driving_cost_parts"
DEFAULT_PARTS = "energy_upkeep"
#: Factor on all energy prices (no unit, above 0), for price scenarios.
KEY_ENERGY_FACTOR = "driving_cost_energy_factor"
DEFAULT_ENERGY_FACTOR = 1.0
#: Column of the vehicles and of the persons (EUR per km). Person attribute ``drivingCostPerKm``, vehicle attribute of
#: the same name as the column.
COST_COLUMN = "driving_cost_eur_per_km"
#: ASSUMPTION: upper bound of a plausible cost per kilometre, EUR per km, the same as the check of eqasim-java-bs.
MAXIMUM_EUR_KM = 1.0

#: A larger share of the residents who may choose the car on the mean of all residents' cars is a warning (issue #930). None is
#: expected: whoever may choose the car lives in a household that has one.
WARN_MEAN_SHARE_OF_CAR_CHOOSERS = 0.02

#: Type of the routing cars, the only cars that may have no drive type.
ROUTING_CAR_TYPE = "default_car"

_SOURCES = ("own_car", "household_mean", "residents_mean")


def configure_driving_costs(context) -> None:
    """Declare and validate the keys of the costs per car; the further keys only when the switch is on."""
    if not configure_switch(context):
        return
    parts = context.config(KEY_PARTS, DEFAULT_PARTS)
    if parts not in driving_costs.COST_PARTS:
        raise ValueError(f"{_TAG} {KEY_PARTS} must be one of {driving_costs.COST_PARTS}, got {parts!r}")
    factor = context.config(KEY_ENERGY_FACTOR, DEFAULT_ENERGY_FACTOR)
    if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not (np.isfinite(factor) and factor > 0):
        raise ValueError(f"{_TAG} {KEY_ENERGY_FACTOR} must be a finite number above 0, got {factor!r}")
    context.config("data_path")
    context.config("random_seed")


def table_files(context) -> dict:
    """For ``validate()``: the digest of the committed price table when the switch is on, else nothing."""
    if not context.config(KEY_ENABLED):
        return {}
    path = os.path.join(context.config("data_path"), driving_costs.TABLE_PATH)
    if not os.path.isfile(path):
        raise RuntimeError(f"{_TAG} driving cost table not found: {path}")
    return {"driving_costs_2025": synpp_tokens.text_file_sha256(path)}


def _no_resident_cost(cars: int) -> ValueError:
    return ValueError(
        f"{_TAG} {KEY_ENABLED} is true, but none of the {cars} resident cars has a cost, because none has a drive type "
        "(column powertrain). The costs per car need the fleet with a drive type per car (vehicles_method: household "
        f"with fleet_model_enabled: true); set that, or {KEY_ENABLED}: false.")


def _require_possible(values: pd.Series, ids: pd.Series, what: str) -> None:
    """Every value finite and in [0, ``MAXIMUM_EUR_KM``] EUR per km."""
    impossible = ~values.between(0.0, MAXIMUM_EUR_KM).to_numpy()  # NaN and infinity are not between
    if impossible.any():
        raise ValueError(
            f"{_TAG} {int(impossible.sum())} of {len(values)} {what} have no cost in [0, {MAXIMUM_EUR_KM}] EUR per km, "
            f"first {ids.to_numpy()[impossible][:5].tolist()}: {values.to_numpy()[impossible][:5].tolist()}")


def add_vehicle_costs(context, vehicles: pd.DataFrame, resident_owner_ids, *, report: dict | None = None
                      ) -> pd.DataFrame:
    """``vehicles`` (merged, with the commuters) with ``driving_cost_eur_per_km``; NaN for a vehicle without a cost.

    Both writer stages call this, with the keys :func:`configure_driving_costs` declared. Raises if no car of
    ``resident_owner_ids`` has a cost, or if a car that is no routing car has none. A ``report`` dictionary receives the counts of ``driving_costs.cost_per_km``.
    """
    is_car = (vehicles["mode"] == "car").to_numpy()
    counts: dict = {}
    cost = driving_costs.cost_per_km(
        vehicles[is_car], driving_costs.read_table(context.config("data_path")), int(context.config("random_seed")),
        parts=context.config(KEY_PARTS), energy_factor=float(context.config(KEY_ENERGY_FACTOR)), report=counts)
    values = np.full(len(vehicles), np.nan)
    values[is_car] = cost.to_numpy()
    result = vehicles.copy()
    result[COST_COLUMN] = values
    resident = result["owner_id"].isin(resident_owner_ids).to_numpy()
    if not (resident & ~np.isnan(values)).any():
        raise _no_resident_cost(int((resident & is_car).sum()))
    defective = is_car & np.isnan(values) & result["type_id"].ne(ROUTING_CAR_TYPE).to_numpy()
    if defective.any():
        raise ValueError(f"{_TAG} {int(defective.sum())} fleet cars have no drive type (column powertrain) and so no cost; only "
                         f"routing cars (type_id {ROUTING_CAR_TYPE}) may lack it. First: "
                         f"{result.loc[defective, 'vehicle_id'].head(5).tolist()}")
    priced = result[result[COST_COLUMN].notna()]
    _require_possible(priced[COST_COLUMN], priced["vehicle_id"], "priced cars")
    if report is not None:
        report.update(counts)
    return result


def attach_driving_cost(persons: pd.DataFrame, vehicles: pd.DataFrame, *, report: dict | None = None) -> pd.DataFrame:
    """A copy of ``persons`` with ``driving_cost_eur_per_km`` for every person (rule: module docstring).

    ``vehicles`` is the merged frame of :func:`add_vehicle_costs`, before it is reduced to one car per owner. Read from
    ``persons``: ``person_id``, ``household_id``, ``has_license``, ``car_availability`` and, where present, ``subpopulation``. A ``report``
    dictionary receives, per group of persons, the number that took each source.
    """
    if persons["person_id"].duplicated().any() or persons["household_id"].isna().any():
        raise ValueError(f"{_TAG} the persons need a unique person_id and a household_id each")
    resident = (persons["subpopulation"].isna() if "subpopulation" in persons.columns
                else pd.Series(True, index=persons.index))
    licence = persons.loc[resident, "has_license"]
    if licence.isna().any():
        raise ValueError(f"{_TAG} {int(licence.isna().sum())} residents have no value of has_license")

    is_car = (vehicles["mode"] == "car") & vehicles["owner_id"].isin(persons["person_id"])
    priced = vehicles[is_car & vehicles[COST_COLUMN].notna()]
    resident_cars = priced.loc[priced["owner_id"].isin(persons.loc[resident, "person_id"]), COST_COLUMN]
    if resident_cars.empty:
        raise _no_resident_cost(int((is_car & vehicles["owner_id"].isin(persons.loc[resident, "person_id"])).sum()))
    residents_mean = float(resident_cars.mean())

    driven = base.driven_vehicles(vehicles)
    main = driven[driven["mode"] == "car"].drop_duplicates("owner_id").set_index("owner_id")[COST_COLUMN]
    households = priced["owner_id"].map(persons.set_index("person_id")["household_id"])
    household_mean = priced.groupby(households.to_numpy())[COST_COLUMN].mean()

    own = persons["person_id"].map(main)
    of_household = persons["household_id"].map(household_mean)
    cost = own.fillna(of_household).fillna(residents_mean).astype(float)
    _require_possible(cost, persons["person_id"], "persons")
    result = persons.copy()
    result[COST_COLUMN] = cost

    source = np.select([own.notna(), of_household.notna()], _SOURCES[:2], default=_SOURCES[2])
    may_drive = resident.copy()
    may_drive[resident] = licence.astype(bool)
    # The rule of BraunschweigModeAvailability in eqasim-java-bs: a licence and a car that is not out of reach.
    may_choose = may_drive & persons["car_availability"].ne("none")
    for name, label, members, bound in (
            ("residents_who_may_choose_the_car", "residents who may choose the car", may_choose,
             WARN_MEAN_SHARE_OF_CAR_CHOOSERS),
            ("residents_who_may_drive", "residents who may drive", may_drive, driving_costs.WARN_SHARE),
            ("residents", "all residents", resident, driving_costs.WARN_SHARE),
            ("from_outside", "persons from outside", ~resident, driving_costs.WARN_SHARE)):
        of_group = source[members.to_numpy(dtype=bool)]
        total = len(of_group)
        counts = {key: int((of_group == key).sum()) for key in _SOURCES}
        shares = {key: 100.0 * value / total if total else 0.0 for key, value in counts.items()}
        log = LOG.warning if shares["residents_mean"] > 100.0 * bound else LOG.info
        log("%s cost of the person, %s: own car %d/%d (%.1f%%), mean of the household %d/%d (%.1f%%), mean of the "
            "residents' cars %d/%d (%.1f%%)", _TAG, label, counts["own_car"], total, shares["own_car"],
            counts["household_mean"], total, shares["household_mean"], counts["residents_mean"], total,
            shares["residents_mean"])
        if report is not None:
            report[name] = {"persons": total, **counts}
    LOG.info("%s mean of the residents' cars %.4f EUR per km over %d cars", _TAG, residents_mean, len(resident_cars))
    return result
