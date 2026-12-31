"""The distance a person travels on the reporting day, and whether the person goes to the own workplace on it (#929).

The distance is that between the places of the day, straight from each activity to the next one, times a detour factor. A
trip over the border ends at a gate in the model, so the places miss the part outside; such a person gets the reported
straight lines of the day instead where they are longer.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.popsim.trips import require_own_workplace_marker

if TYPE_CHECKING:
    import geopandas as gpd

logger = logging.getLogger(__name__)

_LOG_TAG = "vehicles.day_distance"
_PORTAL_LEG_COLUMN = "portal_leg"  # braunschweig.synthesis.portal_trips.rewrite.PORTAL_LEG_COLUMN
_WORK_PURPOSE = "work"


def person_days(locations: gpd.GeoDataFrame, trips_final: pd.DataFrame, trips_reported: pd.DataFrame,
                detour_factor: float) -> pd.DataFrame:
    """Distance of the day in km and whether each person goes to work, indexed by ``person_id`` in ascending order.

    ``locations`` has one row per activity with ``person_id``, ``activity_index`` and a point ``geometry`` in metres (a
    projected CRS). ``trips_final`` has ``person_id`` and ``portal_leg`` (absent when the portal rewrite is off: nobody
    crosses the border then). ``trips_reported``, the day before the gates replace the far destinations, has
    ``person_id``, ``following_purpose``, ``to_own_workplace`` (marker of the trip build) and ``euclidean_distance``
    (straight line in metres). The result covers the persons of all three frames. No input is changed. A missing or
    incomplete marker raises ``ValueError``.

    ``day_km`` is ``detour_factor`` times the summed straight lines between consecutive places. For a person with a true
    ``portal_leg`` it is ``detour_factor`` times the larger of that sum and the summed reported lines. ``works`` is true
    with any reported trip to the own workplace, as in the factors of MiD. The purpose ``work`` alone does not say so, it also
    holds business trips. The final day is not asked, it calls a far place of work ``outside``.

    A person without any location or with a missing geometry, but with a trip, gets the reported lines (fallback). Without
    a complete set of those, ``day_km`` is NaN. It is 0 for a person without any trip, and where all places coincide.

    ``attrs["report"]`` is a dict for JSON: ``persons``; ``persons_without_trip`` (no row in either trip frame);
    ``persons_without_reported_trip`` (no row in ``trips_reported``, the immobile included) and, among them,
    ``persons_without_reported_trip_but_moving``; ``persons_at_work_but_not_at_the_own_workplace`` (reported trips to ``work``,
    all of them business trips); ``persons_without_location``; ``persons_with_missing_geometry``;
    ``persons_over_the_border`` and, among them, ``persons_over_the_border_with_missing_reported_distance`` (the reported
    sum is then a lower bound); ``persons_from_reported_distances`` (fallback); ``persons_without_distance`` (NaN);
    ``persons_with_trips_at_zero_km``; ``portal_leg_column_present``.
    """
    if not (np.isfinite(detour_factor) and detour_factor > 0):
        raise ValueError(f"[{_LOG_TAG}] the detour factor has to be a number above 0, got {detour_factor}")
    if locations.crs is not None and locations.crs.is_geographic:
        raise ValueError(f"[{_LOG_TAG}] the locations need a CRS in metres, got {locations.crs.to_string()}")
    length = pd.to_numeric(trips_reported["euclidean_distance"], errors="raise").to_numpy(dtype=float, na_value=np.nan)
    if (length < 0).any():
        raise ValueError(f"[{_LOG_TAG}] {int((length < 0).sum())} reported trips have a negative euclidean_distance")

    places = pd.DataFrame({
        "person_id": locations["person_id"].to_numpy(), "activity_index": locations["activity_index"].to_numpy(),
        "x": locations.geometry.x.to_numpy(dtype=float), "y": locations.geometry.y.to_numpy(dtype=float),
    }).sort_values(["person_id", "activity_index"], kind="stable")
    same_person = places["person_id"].eq(places["person_id"].shift())
    step = np.hypot(places["x"].diff(), places["y"].diff()).where(same_person, 0.0)
    place_person = places["person_id"]
    straight = step.groupby(place_person).sum()
    broken_persons = place_person[~(np.isfinite(places["x"]) & np.isfinite(places["y"]))]

    persons = pd.Index(np.unique(np.concatenate([
        place_person.to_numpy(), trips_final["person_id"].to_numpy(), trips_reported["person_id"].to_numpy()])),
        name="person_id")
    reported = pd.DataFrame({
        "person_id": trips_reported["person_id"].to_numpy(),
        "length_m": np.where(np.isfinite(length), length, np.nan),
        "missing": ~np.isfinite(length),
        "work": trips_reported["following_purpose"].eq(_WORK_PURPOSE).to_numpy(dtype=bool),
        "own_workplace": require_own_workplace_marker(trips_reported, where=f"[{_LOG_TAG}] reported trips").to_numpy(),
    }).groupby("person_id").agg(length_m=("length_m", "sum"), missing=("missing", "any"), work=("work", "any"),
                                own_workplace=("own_workplace", "any"))

    portal_present = _PORTAL_LEG_COLUMN in trips_final
    if portal_present:
        crossing = trips_final[_PORTAL_LEG_COLUMN].eq(True).fillna(False).to_numpy(dtype=bool)
        border = persons.isin(trips_final["person_id"][crossing])
    else:
        border = np.zeros(len(persons), dtype=bool)
        logger.info("[%s] the final trips have no %s column (portal rewrite off): nobody crosses the border",
                    _LOG_TAG, _PORTAL_LEG_COLUMN)

    located = persons.isin(place_person)
    broken = persons.isin(broken_persons)
    has_reported = persons.isin(reported.index)
    has_trip = has_reported | persons.isin(trips_final["person_id"])
    of_person = reported.reindex(persons)
    reported_m = of_person["length_m"].to_numpy(dtype=float)
    missing_length = of_person["missing"].eq(True).to_numpy(dtype=bool)
    works = of_person["own_workplace"].eq(True).to_numpy(dtype=bool)
    business_only = of_person["work"].eq(True).to_numpy(dtype=bool) & ~works

    measured = located & ~broken
    day_m = np.where(measured, straight.reindex(persons).to_numpy(dtype=float), 0.0)
    moving_without_report = ~has_reported & (has_trip | (day_m > 0))
    lifted = measured & border
    day_m[lifted] = np.fmax(day_m[lifted], reported_m[lifted])
    # Without usable places the reported lines stand in, but only a complete set of them: a part would read as a short day.
    from_reported = ~measured & has_reported & ~missing_length
    unknown = ~measured & has_trip & ~from_reported
    day_m[from_reported] = reported_m[from_reported]
    day_m[unknown] = np.nan
    day_km = day_m / 1000.0 * detour_factor

    result = pd.DataFrame({"day_km": day_km, "works": works}, index=persons)
    report = {
        "persons": len(persons),
        "persons_without_trip": int((~has_trip).sum()),
        "persons_without_reported_trip": int((~has_reported).sum()),
        "persons_without_reported_trip_but_moving": int(moving_without_report.sum()),
        "persons_at_work_but_not_at_the_own_workplace": int(business_only.sum()),
        "persons_without_location": int((~located).sum()),
        "persons_with_missing_geometry": int(broken.sum()),
        "persons_over_the_border": int(border.sum()),
        "persons_over_the_border_with_missing_reported_distance": int((lifted & missing_length).sum()),
        "persons_from_reported_distances": int(from_reported.sum()),
        "persons_without_distance": int(unknown.sum()),
        "persons_with_trips_at_zero_km": int((has_trip & (day_km == 0)).sum()),
        "portal_leg_column_present": bool(portal_present),
    }
    log_fallback_rate(logger, f"{_LOG_TAG}.places", int(from_reported.sum() + unknown.sum()), int(has_trip.sum()),
                      what=f"persons with a trip and incomplete places, {int(from_reported.sum())} from the reported "
                           f"straight lines, {int(unknown.sum())} without a distance")
    logger.info("[%s] days of the persons: %s", _LOG_TAG, report)
    result.attrs["report"] = report
    return result
