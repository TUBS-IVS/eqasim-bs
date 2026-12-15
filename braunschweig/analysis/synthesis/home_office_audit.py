"""Offline reporting-day evidence. Never persist the person-level frames."""

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_school_weight import age_band


_LOCATIONS = [f"P_STARB2_{name}" for name in "ABCDEF"]
_DIARY = ["H_ID", "P_ID", "P_STARB1", "starb2", *_LOCATIONS, "kernwo", "ST_WOTAG", "M_HOFF"]
_ATTRIBUTES = ["hts_id", "age", "bildung1", "kreis", "commute_day_state", "day_absence_state"]


def _indexed(frame, name, key, required):
    missing = {key, *required}.difference(frame.columns)
    if missing:
        raise ValueError(f"{name}: missing columns {sorted(missing)}")
    if frame[key].isna().any() or not frame[key].is_unique:
        raise ValueError(f"{name}: missing or duplicate {key}")
    return frame.set_index(key)


def _diaries(frame, key, ids):
    """Look up one diary per requested occurrence, allowing repeated donors."""
    donors = _indexed(frame, "donor", key, _DIARY)
    rows = donors[_DIARY].reindex(ids)
    if rows[["H_ID", "P_ID"]].isna().any().any():
        raise ValueError(f"Unresolved donor or missing H_ID/P_ID for {key}")
    rows.index = ids.index
    return rows


def resolve_sources(people: pd.DataFrame, states: pd.DataFrame, absence: pd.DataFrame,
                    original: pd.DataFrame, replacements: pd.DataFrame) -> pd.DataFrame:
    """Pair residents with their initial and executed diaries, in resident order.

    The archive adapter supplies donor_id only for executed exchanges (including
    immobile donors). A downgraded assignment is already at_workplace. Absence
    removes the effective diary, never the original answers or resident attributes.
    """
    rows = _indexed(people, "people", "person_id", _ATTRIBUTES)
    commute = _indexed(states, "states", "person_id", ["commute_day_state", "donor_id"])
    general = _indexed(absence, "absence", "person_id", ["day_absence_state"])
    day = general["day_absence_state"].reindex(rows.index)
    if (not day.isin(["present", "absent_household", "absent_individual"]).all()
            or not day.eq(rows["day_absence_state"]).fillna(False).all()):
        raise ValueError("Missing, invalid or inconsistent day_absence_state")
    state = commute["commute_day_state"].reindex(rows.index).astype("string").fillna("")
    exported = rows["commute_day_state"].astype("string").fillna("")
    if not state.isin(["", "home", "absent", "at_workplace"]).all() or not state.equals(exported):
        raise ValueError("Invalid or inconsistent commute_day_state")

    absent = day.ne("present") | state.eq("absent")
    replaced = state.eq("home") & ~absent
    donor = commute["donor_id"].reindex(rows.index)
    if (replaced != donor.notna()).any():
        raise ValueError("Executed replacement and donor_id disagree")
    rows["origin"] = np.select(
        [day.ne("present").to_numpy(bool), state.eq("absent").to_numpy(bool), replaced.to_numpy(bool)],
        ["general_absence", "commute_absence", "replacement"], default="original")
    rows["age_band"] = age_band(rows["age"]).fillna("outside")
    rows["school_class"] = pd.to_numeric(rows["bildung1"]).map(
        {4: "with", 2: "without", 3: "without"}).fillna("other")

    initial = _diaries(original, "source_person_id", rows["hts_id"])
    exchange = _diaries(replacements, "HP_ID", donor[replaced])
    effective = initial.copy()
    if len(exchange):
        effective.loc[replaced, :] = exchange
    effective.loc[absent, :] = pd.NA
    return pd.concat([rows, initial.add_prefix("original_"), effective.add_prefix("effective_")],
                     axis=1).reset_index()
