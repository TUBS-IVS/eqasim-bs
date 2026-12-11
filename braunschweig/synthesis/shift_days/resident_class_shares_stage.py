"""synpp stage: the residents' shares of early, late and evening days per town and place type (issue #709, ADR-0219
decision 14; the evening share feeds the night days of the commuters from outside).

Reads the reporting-day trips (``braunschweig.synthesis.commute_day.trips_day_stage``; the class of a resident's day
through ``work_time_classes.stays_from_trip_table`` and ``classify_persons``), the workplaces after the exchange
(``synthesis.population.spatial.primary.locations``) and the places of the work candidates
(``braunschweig.synthesis.shift_days.workplace_places_stage``), and returns the frame of
``incommuter_classes.resident_class_shares`` over the residents with a trip to the own workplace on the reporting day
and a workplace with a place (a resident whose stays there are all censored, because the trip build dropped the
closing leg, is ``other`` as in the PopulationSim seed, and counted). The in-commuter stage gives the commuters from outside these shares (ADR-0219,
decision 14).

Config key (declared in :func:`configure`, read with one argument in :func:`execute`):
``braunschweig.shift_days.resident_share_prior_strength`` (``k``, default in ``configs/base_bs.yml``): persons of the synthetic population
AS SAMPLED, so the design value holds at full scale; below a sampling rate of 1 the stage warns (``sampling_rate``).

The report ``resident_class_shares_stage_report.json`` holds the residents per place type, the residents at work whose
workplace has no place (left out), the pairs, the pairs with fewer than ``k`` residents and the place types without
residents (their commuters from outside get no shift day).
"""
import json
import logging
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.calibration import work_time_classes as _wtc
from braunschweig.synthesis.shift_days import incommuter_classes as _classes
from braunschweig.synthesis.shift_days import place_fit

logger = logging.getLogger(__name__)

TRIPS_STAGE = "braunschweig.synthesis.commute_day.trips_day_stage"
WORKPLACES_STAGE = "synthesis.population.spatial.primary.locations"
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
REPORT_NAME = "resident_class_shares_stage_report.json"

#: Helper modules whose source shapes the result (hashed by ``validate``); ``place_fit`` names the place types.
_HELPER_MODULES = (_classes, _wtc, place_fit)
#: Imported by ``incommuter_classes`` for the donor rules, which this stage never calls; hashed so the closure is whole.
#: ``work_time_classes`` repairs the seed's placed clocks with the trip build's function (ADR-0220), which reuses
#: the eqasim trip-time helpers.
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.data.cordon.plans", "braunschweig.popsim.mid_day_placement",
                                 "data.hts.hts")

# Stage modules the imports of the helpers reach although this stage never runs their code (ADR-0136): ``place_fit``
# imports the building stage lazily for its own ``read_candidate_buildings``, which only the pilot fit calls.
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.data.building_potentials": (
        "reached only through place_fit.read_candidate_buildings (the pilot fit's reader), which this stage "
        "never calls; it reads only place_fit.PLACE_TYPES"
    ),
}


def validate_prior_strength(value) -> float:
    strength = float(value)
    if not np.isfinite(strength) or strength < 0:
        raise ValueError(f"{_classes.KEY_SHARE_PRIOR_STRENGTH} must be finite and >= 0, got {value!r}")
    return strength


def configure(context):
    context.config("sampling_rate")
    validate_prior_strength(context.config(_classes.KEY_SHARE_PRIOR_STRENGTH, _classes.DEFAULT_SHARE_PRIOR_STRENGTH))
    context.stage(TRIPS_STAGE)
    context.stage(WORKPLACES_STAGE)
    context.stage(PLACES_STAGE)


def validate(context):
    return synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                     stage_label=__name__ + ".validate()")


def residents_at_work(trips: pd.DataFrame, workplaces: pd.DataFrame, places: pd.DataFrame) -> tuple:
    """``(residents, n_without_place, without_class)``: ``town, place_type, work_time_class`` of every
    resident with a trip to the own workplace on the reporting day whose workplace has a place; the others are
    counted. A resident whose stays there give no class (censored because the trip build dropped the closing leg,
    ADR-0219 decision 2, or an unreadable time) is ``other``, the classifier's rule for a person without a stay and
    the class the PopulationSim seed gives the same diary; ``without_class`` counts them by cause
    (``work_time_classes.unclassified_stay_causes``: ``censored_stay``, ``unreadable_time``; with or without a
    place). A workplace without a row in the places stage raises (a broken join, never "no place")."""
    # One copy and sort of the trip table for the stays and for the causes of the unclassified residents below.
    prepared_trips = _wtc.prepare_trip_table(trips)
    stays = _wtc.stays_from_trip_table(trips, prepared=prepared_trips)
    classes = _wtc.classify_persons(stays, ["person_id"])
    # An imputed trip time is no observation (ADR-0219, "Known limit (imputed times)"): count whom that changes.
    _wtc.log_imputed_time_class_effect(trips, log_tag="[resident_class_shares_stage]")
    # stays_from_trip_table validated the marker: complete bool.
    at_work = pd.DataFrame({"person_id": pd.unique(trips.loc[trips["to_own_workplace"].astype(bool), "person_id"])})
    unknown_persons = set(classes["person_id"]) - set(at_work["person_id"])
    if unknown_persons:
        raise ValueError("[resident_class_shares_stage] %d classified person(s) have no trip to the own workplace "
                         "(first: %r); the classifier and the marker disagree"
                         % (len(unknown_persons), sorted(unknown_persons, key=str)[0]))
    at_work = at_work.merge(classes[["person_id", "work_time_class"]], on="person_id", how="left",
                            validate="one_to_one")
    causes = _wtc.unclassified_stay_causes(trips, classes, prepared=prepared_trips)
    if len(causes) != int(at_work["work_time_class"].isna().sum()):
        raise ValueError("[resident_class_shares_stage] %d resident(s) at work without a class but %d cause(s); the "
                         "classifier and its cause count disagree" % (int(at_work["work_time_class"].isna().sum()),
                                                                      len(causes)))
    without_class = {cause: int((causes == cause).sum())
                     for cause in (_wtc.CAUSE_CENSORED_STAY, _wtc.CAUSE_UNREADABLE_TIME)}
    at_work["work_time_class"] = at_work["work_time_class"].fillna("other")
    work = workplaces[["person_id", "location_id"]].drop_duplicates("person_id")
    place = places.drop_duplicates("location_id").set_index("location_id")
    frame = at_work.merge(work, on="person_id", how="left", validate="one_to_one")
    if frame["location_id"].isna().any():
        raise ValueError("[resident_class_shares_stage] %d resident(s) with a stay at the own workplace have no "
                         "workplace in %s" % (int(frame["location_id"].isna().sum()), WORKPLACES_STAGE))
    unknown = sorted(set(frame["location_id"]) - set(place.index), key=str)
    if unknown:
        raise ValueError("[resident_class_shares_stage] workplace(s) %s have no row in %s" % (unknown[:5], PLACES_STAGE))
    rows = place.loc[frame["location_id"]]
    has_place = rows["has_place"].astype(bool).to_numpy()
    residents = pd.DataFrame({"town": rows["town"].to_numpy()[has_place],
                              "place_type": rows["place_type"].to_numpy()[has_place],
                              "work_time_class": frame["work_time_class"].to_numpy()[has_place]})
    return residents, int((~has_place).sum()), without_class


def execute(context):
    strength = validate_prior_strength(context.config(_classes.KEY_SHARE_PRIOR_STRENGTH))
    residents, n_without_place, without_class = residents_at_work(
        context.stage(TRIPS_STAGE), context.stage(WORKPLACES_STAGE)[0], context.stage(PLACES_STAGE))
    shares = _classes.resident_class_shares(residents, prior_strength=strength)
    region = shares[shares["town"] == _classes.REGION_TOWN]
    pairs = shares[shares["town"] != _classes.REGION_TOWN]
    n_at_work = len(residents) + n_without_place
    sampling_rate = float(context.config("sampling_rate"))
    if sampling_rate < 1.0:
        # k counts residents of the synthetic population as sampled: at a sampling rate s a pair needs k residents of
        # the sample, i.e. k / s persons at full scale, so small samples pull nearly every pair onto the region share.
        logger.warning("[resident_class_shares_stage] sampling rate %.4g < 1: the prior strength k=%.0f counts sampled "
                       "residents (k / s = %.0f persons at full scale); the design value of k holds at full scale, a "
                       "sample pulls more pairs onto the region share", sampling_rate, strength,
                       strength / sampling_rate if sampling_rate > 0 else float("inf"))
    report = {
        "sampling_rate": sampling_rate,
        "prior_strength": strength,
        "residents_by_place_type": {str(t): int(n) for t, n in zip(region["place_type"], region["n_residents"])},
        "residents_without_place": n_without_place,
        "residents_at_work": n_at_work,
        "residents_at_work_without_classified_stay": without_class,
        "pairs": int(len(pairs)),
        "pairs_below_prior_strength": int((pairs["n_residents"] < strength).sum()),
        "place_types_without_residents": sorted(set(place_fit.PLACE_TYPES) - set(region["place_type"])),
        "region_shares": {str(t): {"share_early": float(e), "share_late": float(l), "share_evening": float(v)}
                          for t, e, l, v in zip(region["place_type"], region["share_early"], region["share_late"],
                                                region[_classes.NIGHT_SHARE_COLUMN])},
    }
    with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    message = ("[resident_class_shares_stage] %d residents at the own workplace, %d with a place (%.1f%%), %d without "
               "(left out); counted as other without a classified stay: %d (%.1f%%) with a censored stay (closing "
               "leg dropped by the trip build or unreadable), %d (%.1f%%) with unreadable times only; %d pairs, %d below k=%.0f; "
               "place types without residents %s" % (
                   n_at_work, len(residents), 100.0 * len(residents) / max(n_at_work, 1), n_without_place,
                   without_class[_wtc.CAUSE_CENSORED_STAY],
                   100.0 * without_class[_wtc.CAUSE_CENSORED_STAY] / max(n_at_work, 1),
                   without_class[_wtc.CAUSE_UNREADABLE_TIME],
                   100.0 * without_class[_wtc.CAUSE_UNREADABLE_TIME] / max(n_at_work, 1),
                   report["pairs"], report["pairs_below_prior_strength"], strength,
                   report["place_types_without_residents"]))
    if n_at_work and not len(residents):
        raise ValueError(message + ": no resident at work has a place; the places join is broken")
    (logger.warning if report["place_types_without_residents"] else logger.info)(message)
    return shares
