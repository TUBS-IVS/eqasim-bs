"""Offline reporting-day evidence. Never persist the person-level frames."""

import numpy as np
import pandas as pd

from braunschweig.calibration import commute_day_state_reference as mid
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE
from braunschweig.calibration.srv_school_weight import age_band


_LOCATIONS = [f"P_STARB2_{name}" for name in "ABCDEF"]
_DIARY = ["H_ID", "P_ID", "P_STARB1", "starb2", *_LOCATIONS, "kernwo", "ST_WOTAG", "M_HOFF"]
_RAW_LEGS = ["raw_own", "raw_business"]
_ATTRIBUTES = ["hts_id", "age", "bildung1", "kreis", "commute_day_state", "day_absence_state"]
_VISITS = ["own_arrival", "business_trip", "work_in_progress", "broad_work_arrival"]
_SRV_DISTRICTS = set(ZGB_KREISE) - {WOLFSBURG_KREIS}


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
    # Older inputs can lack either trip flag. Preserve unavailable evidence as NA.
    rows = donors.reindex(index=ids, columns=[*_DIARY, *_RAW_LEGS])
    rows[_RAW_LEGS] = rows[_RAW_LEGS].astype("boolean")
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
    # Stage B can replace the chain before any workday choice. Preserve the
    # initial survey and the person's attributes for the fixed comparison base.
    if "chain_source_id" in rows:
        repaired = rows["chain_source_id"].ne(rows["hts_id"]) & ~absent & ~replaced
        if repaired.any():
            rows.loc[repaired, "origin"] = "chain_repair"
            effective.loc[repaired, :] = _diaries(original, "source_person_id", rows.loc[repaired, "chain_source_id"])
    if len(exchange):
        effective.loc[replaced, :] = exchange
    effective.loc[absent, :] = pd.NA
    return pd.concat([rows, initial.add_prefix("original_"), effective.add_prefix("effective_")],
                     axis=1).reset_index()


def location_answers(days, source, *, errors="raise"):
    """Decode P35 before applying the work filter. F is nonresponse, A–E are places."""
    locations = days[[f"{source}_{c}" for c in _LOCATIONS]].apply(pd.to_numeric, errors=errors)
    locations.columns = list("ABCDEF")
    marked = locations.isin([1])
    return {
        "home": marked["A"],
        "usual": marked["B"],
        "other": marked[["C", "D", "E"]].any(axis=1),
        "nonresponse": marked["F"],
        "no_home": locations["A"].isin([0]) & ~marked["F"],
        "home_only": marked["A"] & locations[["B", "C", "D", "E"]].isin([0]).all(axis=1) & ~marked["F"],
    }


def classify_days(sources: pd.DataFrame, visits: pd.DataFrame) -> pd.DataFrame:
    """Classify final plans without inferring employment activity from zero trips.

    mid_worked is a nullable yes/no answer. mid_location_known, mid_any_home,
    mid_usual, mid_other and mid_mixed describe effective MiD responses only.
    The SrV proxy uses the original reporting-day stratum and all employed
    residents of the seven represented districts, regardless of item response.
    broad_work_arrival is retained for comparison only, since it can include
    synthetic closures. A true arrival, business trip or ongoing work stay
    excludes a full home day. Absence also excludes work at the residence but
    does not establish whether the person was working elsewhere.
    """
    rows = _indexed(sources, "sources", "person_id",
                    ["origin", "kreis", "original_kernwo", *[f"effective_{c}" for c in _DIARY]])
    flags = _indexed(visits, "visits", "person_id", _VISITS)[_VISITS].reindex(rows.index)
    for name in _VISITS:
        if not pd.api.types.is_bool_dtype(flags[name]) or flags[name].isna().any():
            raise ValueError(f"visits: expected one boolean {name} per resident")
    rows[_VISITS] = flags.astype(bool)
    core_day = pd.to_numeric(rows["original_kernwo"]).isin([2])
    rows["srv_in_scope"] = rows["kreis"].isin(_SRV_DISTRICTS) & core_day

    answer = pd.to_numeric(rows["effective_P_STARB1"])
    worked = answer.isin([mid.MID_WORKED_ON_DAY])
    off = answer.isin([mid.MID_DID_NOT_WORK_ON_DAY])
    rows["mid_worked"] = worked.astype("boolean").where(worked | off)
    locations = location_answers(rows, "effective")
    home = locations["home"]
    elsewhere = locations["usual"] | locations["other"]
    rows["mid_location_known"] = worked & (home | elsewhere)
    rows["mid_any_home"] = worked & home
    rows["mid_usual"] = worked & locations["usual"]
    rows["mid_other"] = worked & locations["other"]
    rows["mid_mixed"] = worked & home & elsewhere

    # A missing checkbox is not a negative answer. Keep the historical
    # single-code location as corroborating or conflicting evidence only.
    home_only = worked & locations["home_only"]
    derived = pd.to_numeric(rows["effective_starb2"])
    derived_away = derived.isin([mid.MID_AT_WORKPLACE, *mid.MID_OTHER_PLACE])
    absent = rows["origin"].isin(["general_absence", "commute_absence"])
    work_away = rows["own_arrival"] | rows["business_trip"] | rows["work_in_progress"]
    # A conflicting survey leg alone cannot establish a visit in the final plan.
    # Keep the day in the upper bound unless independent evidence rules it out.
    raw_away = rows.reindex(columns=[f"effective_{c}" for c in _RAW_LEGS]).isin([True]).any(axis=1)
    rows["conflict"] = (
        ((home_only | off | absent) & work_away)
        | (home_only & (derived_away | raw_away))
        | (worked & derived.isin([mid.MID_DID_NOT_WORK]))
        | (off & (home | elsewhere | derived_away | derived.isin([mid.MID_AT_HOME])))
    )
    no_home = worked & locations["no_home"]
    possible = ~(absent | off | work_away | elsewhere | no_home | (worked & derived_away))
    full_home = possible & home_only & ~rows["conflict"]
    rows["full_home_possible"] = possible.astype(bool)
    rows["srv_class"] = np.select(
        [rows["own_arrival"], full_home.to_numpy(bool), possible.to_numpy(bool)],
        ["own_trip", "full_home", "unknown"], default="neither")
    return rows.reset_index()
