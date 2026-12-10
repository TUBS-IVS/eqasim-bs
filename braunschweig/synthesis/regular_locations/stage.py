"""synpp stage: the register of regular work locations of residents and in-commuters (issue #203).

A sink: it reads the final work assignment and the model-day evidence, changes no upstream frame and draws from no
existing random stream. Only ``synthesis.output`` (``braunschweig.synthesis.commute_day.output_day``) requests it,
and only while ``braunschweig.regular_locations.enabled`` is true.

Assembly, per residence group:

* **Residents** (``synthesis.population.enriched``). The fixed-workplace state comes from the MiD
  (``fixed_workplace.assign_fixed_workplace``, attribute donor) or, with ``fixed_workplace_source: none``, is
  ``not_observed`` for every role holder (``roles``: one warning with the ASSUMPTION). ``roles.classify_work_roles``
  decides role, day evidence and who is ``work_fixed`` (own-workplace trip) or eligible for the supplement. A fixed
  resident keeps the FINAL day location of the alias ``synthesis.population.spatial.primary.locations`` as the
  regular location; every eligible resident is drawn by ``work_allocation.allocate_regular_work`` from the gravity
  residual of ``data.od.weighted`` (home zone: ``synthesis.population.spatial.home.zones``; on the TAZ path the home
  TAZ by ``braunschweig.gravity.taz_margins.assign_taz``, as ``synthesis.population.spatial.primary.candidates``
  does). The persons already present at a location (fixed residents plus in-commuters, owner decision of
  10 December 2026) count against its building weight.
* **In-commuters** (``braunschweig.synthesis.incommuters`` ``["persons"]``, only with ``cordon_enabled``). Taken
  over as modelled: the regular and the day location are ``work_location_id``; ``home_district`` is the origin Kreis
  of the agent (``["validation"]["ars5"]``, row-aligned with the persons frame by construction of
  ``build_incommuter_frames``; the persons frame carries no origin column). Their ``fixed_workplace_state`` is
  ``not_observed``: no fixed-workplace answer exists for them, they are treated as having their modelled workplace.

Columns and values: ``braunschweig.synthesis.regular_locations.output`` (the schema owner). ``work_site_id`` and
``work_day_site_id`` come from the places of ``braunschweig.synthesis.shift_days.workplace_places_stage``; a location
without a places row (a mismatch between the two frames) keeps a null site and is counted and warned ("site lookup
unavailable", a fallback in the sense of CLAUDE.md "Fallback transparency").

Fail-fast rules:

* ``work_building_potentials`` false raises in ``configure``: ``allocate_regular_work`` cannot resolve a workplace that
  is neither a building, a synthetic centroid nor external, and the work candidates without building potentials are
  such rows. Switch ``braunschweig.regular_locations.enabled`` off for such a configuration.
* ``braunschweig.regular_locations.fixed_workplace_source`` other than ``mid`` / ``none`` raises.
* Unresolved residents (no home zone, no OD support, no candidate in the drawn zone): their share of the residents
  that should get a regular location (fixed + supplement) is bounded by
  ``braunschweig.regular_locations.max_unresolved_share`` (ASSUMPTION, default 0.01): from a third of it the stage
  warns, above it it raises before anything is written.
* A person id that is both a resident and an in-commuter raises.

Outputs: ``{"register", "balance", "diagnostics"}`` and ``regular_locations_report.json`` in ``context.path()`` (the
counts per residence group and of every fallback).

Cache token (:func:`validate`): the semantic digests of the helper modules and of this module, plus the raw-byte
sha256 of the MiD person file when the source is ``mid`` (the file lives outside the repository; its content decides
every reported fixed-workplace answer).
"""
from __future__ import annotations

import json
import logging
import os
import sys

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.synthesis.regular_locations import fixed_workplace as _fixed_workplace
from braunschweig.synthesis.regular_locations import output as _output
from braunschweig.synthesis.regular_locations import roles as _roles
from braunschweig.synthesis.regular_locations import work_allocation as _allocation

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular locations]"

KEY_ENABLED = "braunschweig.regular_locations.enabled"
DEFAULT_ENABLED = True
KEY_FIXED_WORKPLACE_SOURCE = "braunschweig.regular_locations.fixed_workplace_source"
DEFAULT_FIXED_WORKPLACE_SOURCE = "mid"
FIXED_WORKPLACE_SOURCES = ("mid", "none")
KEY_MIN_GROUP_RESPONDENTS = "braunschweig.regular_locations.min_group_respondents"
DEFAULT_MIN_GROUP_RESPONDENTS = _fixed_workplace.DEFAULT_MIN_GROUP_RESPONDENTS
KEY_MAX_UNRESOLVED_SHARE = "braunschweig.regular_locations.max_unresolved_share"
#: ASSUMPTION: a bound set here, not a measured share (see the module docstring).
DEFAULT_MAX_UNRESOLVED_SHARE = 0.01
#: From this fraction of the bound on the stage warns.
WARN_FRACTION_OF_LIMIT = 1.0 / 3.0

#: The existing MiD key and its default, as ``braunschweig.data.hts.mid_donor`` declares them.
KEY_MID = "braunschweig.population.popsim.mid_raw_path"
DEFAULT_MID_RAW_PATH = "eqasim-data/data/braunschweig/popsim/mid2023_raw"

#: Same keys and defaults as ``braunschweig.synthesis.commute_day.output_day`` (tested).
KEY_COMMUTE_DAY_STATE_ENABLED = "commute_day_state_enabled"
KEY_DAY_ABSENCE_ENABLED = "day_absence_enabled"
STATE_STAGE = "braunschweig.synthesis.commute_day.state_stage"
ABSENCE_STAGE = "braunschweig.synthesis.day_absence.absence_stage"

ENRICHED_STAGE = "synthesis.population.enriched"
TRIPS_STAGE = "synthesis.population.trips"
PRIMARY_LOCATIONS_STAGE = "synthesis.population.spatial.primary.locations"
HOME_ZONES_STAGE = "synthesis.population.spatial.home.zones"
HOME_LOCATIONS_STAGE = "synthesis.population.spatial.home.locations"
OD_STAGE = "data.od.weighted"
WORK_LOCATIONS_STAGE = "synthesis.locations.work"
PLACES_STAGE = "braunschweig.synthesis.shift_days.workplace_places_stage"
INCOMMUTERS_STAGE = "braunschweig.synthesis.incommuters"
TAZ_STAGE = "braunschweig.data.spatial.taz"

REPORT_NAME = "regular_locations_report.json"

RESIDENT, INCOMMUTER = _output.RESIDENCE_GROUPS

#: Helper modules whose source shapes the register (hashed by :func:`validate`), this module included.
_HELPER_MODULES = (_roles, _fixed_workplace, _allocation, _output)
#: Hashed by dotted name (ADR-0136): imported inside functions (the MiD file layout of
#: ``fixed_workplace.load_mid_person_answers`` and of :func:`validate`; the home TAZ of the TAZ path), and the import
#: closure of the helpers: ``roles`` reaches the MiD trip build through ``braunschweig.popsim.trips`` (the own-workplace
#: marker), ``work_allocation`` the shift places through ``braunschweig.synthesis.shift_days.places``.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.gravity.taz_margins",
    "braunschweig.calibration.commute_day_state_reference",
    "braunschweig.calibration.mid_student_reference",
    "braunschweig.calibration.student_behaviour_labels",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.data.building_potentials_release",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.diary_facts",
    "braunschweig.popsim.diary_plan_match",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.kreis_attribute_control",
    "braunschweig.popsim.mid.participation",
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.synthesis.shift_days.place_fit",
    "braunschweig.synthesis.shift_days.places",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)

# Stage modules the imports of the helpers reach although this stage never runs their code (ADR-0136): ``place_fit``
# (behind ``shift_days.places``) imports the building stage lazily for the pilot fit's reader only.
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.data.building_potentials": (
        "reached only through place_fit.read_candidate_buildings (the pilot fit's reader), which this stage never "
        "calls; the places come from the output of braunschweig.synthesis.shift_days.workplace_places_stage"
    ),
}

_PERSON_DONOR_COLUMNS = ("H_ID", "P_ID", "P_TAET")


# --------------------------------------------------------------------------- configuration


def _require_building_potentials(enabled) -> None:
    if not bool(enabled):
        raise ValueError(
            f"{_LOG_TAG} {KEY_ENABLED} is true but work_building_potentials is false: the work candidates then hold "
            "workplaces that are neither a building, a synthetic municipality centroid nor external, so no regular "
            f"location can be resolved. Set work_building_potentials: true or {KEY_ENABLED}: false.")


def _validated_settings(source, min_group_respondents, max_unresolved_share) -> tuple[str, int, float]:
    if source not in FIXED_WORKPLACE_SOURCES:
        raise ValueError(f"{_LOG_TAG} {KEY_FIXED_WORKPLACE_SOURCE} must be one of {FIXED_WORKPLACE_SOURCES}, got "
                         f"{source!r} ('mid': the MiD answer P_ARB_ENTF; 'none': every role holder not_observed)")
    minimum = int(min_group_respondents)
    if minimum < 1:
        raise ValueError(f"{_LOG_TAG} {KEY_MIN_GROUP_RESPONDENTS} must be >= 1, got {min_group_respondents!r}")
    bound = float(max_unresolved_share)
    if not 0.0 <= bound <= 1.0:
        raise ValueError(f"{_LOG_TAG} {KEY_MAX_UNRESOLVED_SHARE} must lie in [0, 1], got {max_unresolved_share!r}")
    return source, minimum, bound


def configure(context):
    context.config("random_seed")
    taz = context.config("taz_work_location_choice", False)
    building_potentials = context.config("work_building_potentials", True)
    cordon = context.config("cordon_enabled", False)
    state_enabled = context.config(KEY_COMMUTE_DAY_STATE_ENABLED, True)
    absence_enabled = context.config(KEY_DAY_ABSENCE_ENABLED, True)
    source = context.config(KEY_FIXED_WORKPLACE_SOURCE, DEFAULT_FIXED_WORKPLACE_SOURCE)
    minimum = context.config(KEY_MIN_GROUP_RESPONDENTS, DEFAULT_MIN_GROUP_RESPONDENTS)
    bound = context.config(KEY_MAX_UNRESOLVED_SHARE, DEFAULT_MAX_UNRESOLVED_SHARE)
    _validated_settings(source, minimum, bound)
    _require_building_potentials(building_potentials)
    if source == "mid":
        context.config(KEY_MID, DEFAULT_MID_RAW_PATH)

    for stage in (ENRICHED_STAGE, TRIPS_STAGE, PRIMARY_LOCATIONS_STAGE, HOME_ZONES_STAGE, OD_STAGE,
                  WORK_LOCATIONS_STAGE, PLACES_STAGE):
        context.stage(stage)
    if taz:
        context.stage(HOME_LOCATIONS_STAGE)
        context.stage(TAZ_STAGE)
    if cordon:
        context.stage(INCOMMUTERS_STAGE)
    if state_enabled:
        context.stage(STATE_STAGE)
    if absence_enabled:
        context.stage(ABSENCE_STAGE)


def _mid_persons_path(mid_dir) -> str:
    from braunschweig.popsim.mid.csv_format import MID_PERSONS_FILE

    return os.path.join(str(mid_dir), MID_PERSONS_FILE)


def validate(context):
    """Token: semantic digests of the helper modules and this module; with source ``mid`` also the raw-byte sha256 of
    the MiD person file (``None`` when it is missing: ``execute`` then raises naming the file)."""
    token = synpp_tokens.source_token(_HELPER_MODULES + (sys.modules[__name__],), _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    mid_file = None
    if context.config(KEY_FIXED_WORKPLACE_SOURCE) == "mid":
        path = _mid_persons_path(context.config(KEY_MID))
        mid_file = synpp_tokens.file_sha256(path) if os.path.isfile(path) else None
    token["mid_persons_file"] = mid_file
    return token


# --------------------------------------------------------------------------- helpers


def _id_strings(values) -> pd.Series:
    """Nullable string ids: a missing value stays null (never ``"nan"``), every other value becomes ``str``."""
    series = pd.Series(values).astype(object)
    return series.where(series.isna(), series.map(str)).astype("string")


def district_codes(values) -> pd.Series:
    """5-digit Kreis code (nullable string) from a municipality id, an ARS or a Kreis code.

    A code that lost its leading zero to an integer cast (4, 7 or 11 digits for a Kreis code, an 8-digit AGS or a
    12-digit ARS) gets it back before the first five digits are taken. Raises for a value that is no digit string.
    """
    raw = _id_strings(values)
    text = raw.astype(object)
    known = text.notna()
    digits = text[known].map(lambda value: value.split(".")[0] if value.endswith(".0") else value)
    bad = digits[~digits.str.fullmatch(r"\d{4,12}")]
    if len(bad):
        raise ValueError(f"{_LOG_TAG} {len(bad)} district source value(s) are no digit code: {sorted(bad.unique())[:5]}")
    digits = digits.where(~digits.str.len().isin([4, 7, 11]), "0" + digits)
    out = pd.Series(pd.NA, index=raw.index, dtype="string")
    out[known] = digits.str[:5]
    return out


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _home_zones(persons, homes, context, taz: bool) -> tuple[pd.Series, pd.Series, dict]:
    """``(origin zone, home district)`` per resident (persons' order, nullable strings) and the TAZ counts."""
    by_household = homes.drop_duplicates("household_id").set_index("household_id")["commune_id"]
    commune = persons["household_id"].map(by_household)
    district = district_codes(commune.to_numpy())
    if not taz:
        return _id_strings(commune.to_numpy()), district, {}

    import geopandas as gpd

    from braunschweig.gravity.taz_margins import assign_taz

    home_points = context.stage(HOME_LOCATIONS_STAGE)
    households = homes[["household_id", "commune_id"]].drop_duplicates("household_id").copy()
    households["kreis"] = households["commune_id"].astype(str).str[:5]
    households = households.merge(home_points[["household_id", "geometry"]], on="household_id", how="left")
    households = gpd.GeoDataFrame(households, geometry="geometry", crs=home_points.crs)
    result, n_primary, n_fallback = assign_taz(households, context.stage(TAZ_STAGE), id_column="household_id",
                                               kreis_column="kreis")
    total = n_primary + n_fallback
    logger.info("%s home -> TAZ: %d/%d households point-in-polygon (%.1f%%), %d nearest TAZ in the Kreis (%.1f%%)",
                _LOG_TAG, n_primary, total, 100.0 * _share(n_primary, total), n_fallback,
                100.0 * _share(n_fallback, total))
    taz_by_household = result.drop_duplicates("household_id").set_index("household_id")["taz_id"]
    origin = persons["household_id"].map(taz_by_household)
    return _id_strings(origin.to_numpy()), district, {"home_taz_primary": n_primary, "home_taz_fallback": n_fallback}


def _site_lookup(places: pd.DataFrame):
    """``site_of(location ids) -> (nullable string sites, count of ids without a places row)``."""
    site_by_location = pd.Series(places["site_id"].to_numpy(), index=_id_strings(places["location_id"]).to_numpy())
    if site_by_location.index.duplicated().any():
        raise ValueError(f"{_LOG_TAG} the places frame has duplicate location_id values")

    def site_of(location_ids: pd.Series) -> tuple[pd.Series, int]:
        ids = _id_strings(location_ids.to_numpy())
        known = ids.notna()
        found = ids.astype(object).isin(site_by_location.index)
        site = ids.astype(object).map(site_by_location)
        site = site.where(site.notna() & (site.astype(str) != _NO_SITE), None)
        return _id_strings(site.to_numpy()), int((known & ~found).sum())

    return site_of


#: ``braunschweig.synthesis.shift_days.places.NO_SITE`` (a workplace outside every pinned site).
_NO_SITE = ""


# --------------------------------------------------------------------------- execute


def execute(context):
    random_seed = int(context.config("random_seed"))
    taz = bool(context.config("taz_work_location_choice"))
    _require_building_potentials(context.config("work_building_potentials"))
    source, minimum, bound = _validated_settings(context.config(KEY_FIXED_WORKPLACE_SOURCE),
                                                 context.config(KEY_MIN_GROUP_RESPONDENTS),
                                                 context.config(KEY_MAX_UNRESOLVED_SHARE))
    zone_key, day_zone_column = ("taz_id", "work_taz_id") if taz else ("commune_id", "commune_id")

    persons = context.stage(ENRICHED_STAGE)
    trips = context.stage(TRIPS_STAGE)
    df_work, _df_education = context.stage(PRIMARY_LOCATIONS_STAGE)
    homes = context.stage(HOME_ZONES_STAGE)
    od_work, _od_education = context.stage(OD_STAGE)
    workplaces = context.stage(WORK_LOCATIONS_STAGE)
    places = context.stage(PLACES_STAGE)

    # Fixed-workplace state of the residents.
    fixed_workplace = None
    if source == "mid":
        missing = [c for c in _PERSON_DONOR_COLUMNS if c not in persons.columns]
        if missing:
            raise KeyError(f"{_LOG_TAG} the residents lack the MiD donor column(s) {missing}; {KEY_FIXED_WORKPLACE_SOURCE}"
                           f" 'mid' needs the MiD producer (set it to 'none' or {KEY_ENABLED}: false otherwise)")
        donor_columns = ["person_id", *_PERSON_DONOR_COLUMNS] + [
            c for c in (_fixed_workplace.ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN,
                        _fixed_workplace.ATTRIBUTE_SOURCE_PERSON_COLUMN) if c in persons.columns]
        answers = _fixed_workplace.classify_mid_answers(_fixed_workplace.load_mid_person_answers(context.config(KEY_MID)))
        fixed_workplace = _fixed_workplace.assign_fixed_workplace(
            persons[donor_columns], answers, random_seed=random_seed, min_group_respondents=minimum)

    origin, district, taz_counts = _home_zones(persons, homes, context, taz)

    incommuters = None
    if bool(context.config("cordon_enabled")):
        frames = context.stage(INCOMMUTERS_STAGE)
        incommuters = (frames["persons"], frames["validation"])
    states = context.stage(STATE_STAGE)["states"] if bool(context.config(KEY_COMMUTE_DAY_STATE_ENABLED)) else None
    absence = context.stage(ABSENCE_STAGE)["absence"] if bool(context.config(KEY_DAY_ABSENCE_ENABLED)) else None

    register, balance, diagnostics = build_register(
        persons, trips, df_work, od_work, workplaces, places,
        origin=origin, district=district, fixed_workplace=fixed_workplace, incommuters=incommuters,
        states=states, absence=absence, zone_key=zone_key, day_zone_column=day_zone_column,
        random_seed=random_seed, max_unresolved_share=bound)
    diagnostics.update(taz_counts)
    diagnostics["config"] = {
        KEY_FIXED_WORKPLACE_SOURCE: source, KEY_MIN_GROUP_RESPONDENTS: minimum, KEY_MAX_UNRESOLVED_SHARE: bound,
        "taz_work_location_choice": taz, "cordon_enabled": incommuters is not None,
    }
    diagnostics["random_seed"] = random_seed

    report = {"counts": _output.register_counts(register),
              **{k: v for k, v in diagnostics.items() if k != "counts"}}
    with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=1, sort_keys=True, allow_nan=False)
        handle.write("\n")
    return {"register": register, "balance": balance, "diagnostics": diagnostics}


def build_register(persons, trips, df_work, od_work, workplaces, places, *, origin, district, fixed_workplace,
                   incommuters, states, absence, zone_key, day_zone_column, random_seed, max_unresolved_share):
    """Assemble the register (see the module docstring); returns ``(register, balance, diagnostics)``.

    ``origin`` / ``district``: home zone and home Kreis per resident in the row order of ``persons``;
    ``incommuters``: ``None`` or ``(persons frame, validation frame)`` of the in-commuter stage.
    """
    resident_ids = persons["person_id"].to_numpy()
    roles = _roles.classify_work_roles(persons, trips, df_work[["person_id", "location_id"]],
                                       fixed_workplace=fixed_workplace)

    # Zone ids of every frame entering the allocation as nullable strings, so the joins compare one format.
    day = pd.DataFrame({"person_id": df_work["person_id"].to_numpy(),
                        "location_id": _id_strings(df_work["location_id"].to_numpy()).to_numpy(),
                        "zone": _id_strings(df_work[day_zone_column].to_numpy()).to_numpy()}).set_index("person_id")
    od = pd.DataFrame({"origin_id": _id_strings(od_work["origin_id"].to_numpy()).to_numpy(),
                       "destination_id": _id_strings(od_work["destination_id"].to_numpy()).to_numpy(),
                       "weight": od_work["weight"].to_numpy(dtype=np.float64)})
    work = workplaces.copy()
    for column in dict.fromkeys(["location_id", zone_key, "commune_id"]):
        work[column] = _id_strings(work[column].to_numpy()).astype(object).to_numpy()
    work = pd.DataFrame(work.drop(columns="geometry", errors="ignore"))

    fixed = roles["work_fixed"].to_numpy()
    eligible = roles["work_supplement_eligible"].to_numpy()
    in_cohort = fixed | eligible
    resident_frame = pd.DataFrame({"person_id": resident_ids, "origin_id": origin.astype(object).to_numpy()})
    fixed_ids = resident_ids[fixed]
    cohort = pd.DataFrame({
        "person_id": resident_ids[in_cohort],
        "origin_id": resident_frame["origin_id"].to_numpy()[in_cohort],
        "status": np.where(fixed[in_cohort], _allocation.FIXED, _allocation.SUPPLEMENT),
        "destination_id": np.where(fixed[in_cohort],
                                   day["zone"].reindex(resident_ids[in_cohort]).astype(object).to_numpy(), None),
    })

    # Persons already present per location: fixed residents plus in-commuters (owner decision, 10 December 2026).
    present = [day["location_id"].reindex(fixed_ids).astype(object)]
    incommuter_rows = None
    if incommuters is not None:
        incommuter_rows = _incommuter_rows(*incommuters, resident_ids=resident_ids)
        present.append(incommuter_rows["work_regular_location_id"].astype(object))
    present = pd.concat(present, ignore_index=True)
    occupied = present.value_counts().rename_axis("location_id").rename("persons").reset_index()

    assignments, balance = _allocation.allocate_regular_work(cohort, od, work, occupied, zone_key=zone_key,
                                                             random_seed=random_seed)
    # Resolution of any location by the same rule the allocation applies (``work_allocation._prepare_workplaces`` is
    # the one owner of that rule; an empty occupancy changes nothing but the presence counts).
    prepared = _allocation._prepare_workplaces(work, pd.DataFrame({"location_id": [], "persons": []}), zone_key)
    resolution_of = pd.Series(prepared["resolution"].to_numpy(), index=prepared["location_id"].to_numpy())
    zone_of = pd.Series(prepared[zone_key].to_numpy(), index=prepared["location_id"].to_numpy())

    # --- Resident rows.
    residents = roles.copy()
    residents.insert(1, "residence_group", RESIDENT)
    residents.insert(2, "home_district", district.to_numpy())
    by_person = assignments.set_index("person_id")
    drawn_location = _id_strings(by_person["location_id"].reindex(resident_ids).to_numpy())
    drawn_reason = by_person["unresolved_reason"].reindex(resident_ids)
    supplement_resolved = eligible & drawn_location.notna().to_numpy()
    supplement_unresolved = eligible & ~supplement_resolved
    day_location = _id_strings(roles["work_day_location_id"].to_numpy())
    regular = day_location.where(fixed, drawn_location.where(supplement_resolved))
    residents["work_regular_location_id"] = regular.to_numpy()
    residents["work_regular_zone_id"] = _id_strings(regular.astype(object).map(zone_of).to_numpy()).to_numpy()
    no_fixed = (roles["work_role"].to_numpy() == _roles.ROLE_YES) & ~in_cohort
    residents["work_resolution"] = np.select(
        [fixed | supplement_resolved, supplement_unresolved, no_fixed],
        [regular.astype(object).map(resolution_of).to_numpy(), "unresolved", "no_fixed_workplace"], default=None)
    residents["work_assignment_source"] = np.select(
        [fixed, supplement_resolved], ["fixed_day_location", "supplementary_gravity"], default="none")
    residents["work_unresolved_reason"] = np.where(supplement_unresolved, drawn_reason.to_numpy(), None)
    if no_fixed.any() and (roles.loc[no_fixed, "fixed_workplace_state"] != "no_fixed_workplace").any():
        raise AssertionError(f"{_LOG_TAG} a role holder is neither in the cohort nor without a fixed workplace")

    frames = [residents]
    if incommuter_rows is not None:
        incommuter_rows["work_regular_zone_id"] = _id_strings(
            incommuter_rows["work_regular_location_id"].astype(object).map(zone_of).to_numpy()).to_numpy()
        incommuter_rows["work_resolution"] = incommuter_rows["work_regular_location_id"].astype(object).map(
            resolution_of).to_numpy()
        frames.append(incommuter_rows)
    register = pd.concat(frames, ignore_index=True)

    site_of = _site_lookup(places)
    register["work_site_id"], missing_regular = site_of(register["work_regular_location_id"])
    register["work_day_site_id"], missing_day = site_of(register["work_day_location_id"])
    for column, frame, key in (("commute_day_state", states, "states"), ("day_absence_state", absence, "absence")):
        if frame is None:
            register[column] = pd.Series(pd.NA, index=register.index, dtype="string")
        else:
            by_id = frame.drop_duplicates("person_id").set_index("person_id")[column]
            register[column] = _id_strings(register["person_id"].map(by_id).to_numpy()).to_numpy()
    register = register.sort_values("person_id", kind="mergesort").reset_index(drop=True)
    register = register[list(_output.REGISTER_COLUMNS)]

    diagnostics = _check_and_log(register, balance, missing_regular, missing_day, max_unresolved_share)
    return register, balance, diagnostics


def _incommuter_rows(incommuter_persons, validation, *, resident_ids) -> pd.DataFrame:
    """One register row per modelled in-commuter (role columns fixed by construction, see the module docstring)."""
    n = len(incommuter_persons)
    if n and "work_location_id" not in incommuter_persons.columns:
        raise KeyError(f"{_LOG_TAG} the in-commuter persons lack work_location_id (the link to their workplace)")
    if len(validation) != n:
        raise ValueError(f"{_LOG_TAG} the in-commuter validation frame has {len(validation)} rows for {n} persons; "
                         "the origin Kreis is read row-aligned from it")
    ids = incommuter_persons["person_id"].to_numpy()
    overlap = np.intersect1d(ids, resident_ids)
    if len(overlap):
        raise ValueError(f"{_LOG_TAG} {len(overlap)} person id(s) are both residents and in-commuters, e.g. "
                         f"{overlap[:5].tolist()}")
    location = _id_strings(incommuter_persons["work_location_id"].to_numpy() if n else [])
    if location.isna().any():
        raise ValueError(f"{_LOG_TAG} {int(location.isna().sum())} in-commuter(s) have no work_location_id")
    return pd.DataFrame({
        "person_id": ids,
        "residence_group": INCOMMUTER,
        "home_district": district_codes(validation["ars5"].to_numpy()).to_numpy(),
        "work_role": _roles.ROLE_YES,
        "work_role_source": "incommuter",
        "employment_status_conflict": False,
        "work_day_trip": "own_workplace",
        "work_day_location_id": location.to_numpy(),
        "work_fixed": True,
        "fixed_workplace_state": "not_observed",
        "fixed_workplace_evidence": pd.Series(pd.NA, index=range(n), dtype="string"),
        "work_supplement_eligible": False,
        "work_regular_location_id": location.to_numpy(),
        "work_assignment_source": "incommuter",
        "work_unresolved_reason": None,
    })


def _check_and_log(register, balance, missing_regular, missing_day, max_unresolved_share) -> dict:
    """Log the counts per residence group and every fallback; enforce the unresolved bound."""
    residents = register[register["residence_group"] == RESIDENT]
    n = len(residents)
    n_fixed = int((residents["work_assignment_source"] == "fixed_day_location").sum())
    n_supplement = int(residents["work_supplement_eligible"].sum())
    n_assigned = int((residents["work_assignment_source"] == "supplementary_gravity").sum())
    n_unresolved = int((residents["work_resolution"] == "unresolved").sum())
    n_no_fixed = int((residents["work_resolution"] == "no_fixed_workplace").sum())
    n_no_role = int((residents["work_role"] == _roles.ROLE_NO).sum())
    n_incommuters = int((register["residence_group"] == INCOMMUTER).sum())
    cohort = n_fixed + n_supplement
    unresolved_share = _share(n_unresolved, cohort)
    by_reason = residents["work_unresolved_reason"].value_counts()
    logger.info(
        "%s residents %d: fixed %d (%.1f%% of the %d with a regular location due), supplement %d (assigned %d, "
        "unresolved %d: %s), no fixed workplace %d, no role %d; in-commuters %d (all from their modelled workplace)",
        _LOG_TAG, n, n_fixed, 100.0 * _share(n_fixed, cohort), cohort, n_supplement, n_assigned, n_unresolved,
        ", ".join(f"{k} {int(v)}" for k, v in sorted(by_reason.items())) or "none", n_no_fixed, n_no_role,
        n_incommuters)
    n_ids = int(register["work_regular_location_id"].notna().sum()) + int(register["work_day_location_id"].notna().sum())
    if missing_regular or missing_day:
        logger.warning("%s site lookup unavailable for %d regular and %d day location(s) of %d looked up (%.2f%%): "
                       "the places frame has no row for them, their site stays null; the places and the work "
                       "candidates come from different runs", _LOG_TAG, missing_regular, missing_day, n_ids,
                       100.0 * _share(missing_regular + missing_day, n_ids))
    if unresolved_share > max_unresolved_share:
        raise ValueError(
            f"{_LOG_TAG} {n_unresolved} of {cohort} residents with a regular location due ({100.0 * unresolved_share:.2f}%)"
            f" are unresolved, above {KEY_MAX_UNRESOLVED_SHARE} = {max_unresolved_share}; nothing is written. By "
            f"reason: {dict((str(k), int(v)) for k, v in by_reason.items())}")
    if n_unresolved and unresolved_share >= WARN_FRACTION_OF_LIMIT * max_unresolved_share:
        logger.warning("%s unresolved residents %d of %d (%.2f%%) reach a third of the bound %s = %s", _LOG_TAG,
                       n_unresolved, cohort, 100.0 * unresolved_share, KEY_MAX_UNRESOLVED_SHARE, max_unresolved_share)
    overfilled = balance[balance["overfilled"] & balance["origin_id"].notna()]
    return {
        "residents_with_regular_location_due": cohort,
        "unresolved_share": unresolved_share,
        "site_lookup_unavailable": {"regular_locations": missing_regular, "day_locations": missing_day,
                                    "looked_up": n_ids},
        "balance": {"cells": int(balance["destination_id"].notna().sum()), "overfilled_cells": int(len(overfilled)),
                    "fixed_above_expectation": float((overfilled["fixed"] - overfilled["expected"]).sum())},
    }
