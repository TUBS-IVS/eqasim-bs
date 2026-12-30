"""synpp stage: the register of regular work locations of residents and in-commuters (issue #203).

It reads the final work assignment and the model-day evidence, changes no upstream frame and draws from no existing
random stream. ``synthesis.output`` (``braunschweig.synthesis.commute_day.output_day``) requests it, and the household
vehicle stage with ``fleet_holder_first_enabled`` (the holder of a car, ADR-0303), so it is no pure sink: it reaches
the simulation through the fleet only. Requested only while ``braunschweig.regular_locations.enabled`` is true.

Assembly, per residence group:

* **Residents** (``synthesis.population.enriched``). The fixed-workplace state comes from the MiD
  (``fixed_workplace.assign_fixed_workplace_detailed``, attribute donor; the imputation share per ``P_TAET`` x
  own-workplace day, where a resident's own-workplace day is a trip of ``synthesis.population.trips`` with the
  own-workplace marker, as rule R1 of ``roles`` reads it) or, with ``fixed_workplace_source: none``, is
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
  Their ``work_role_source`` is ``output.INCOMMUTER_ROLE_SOURCE``.

Columns and values: ``braunschweig.synthesis.regular_locations.output`` (the schema owner). ``work_site_id`` and
``work_day_site_id`` come from the places of ``braunschweig.synthesis.shift_days.workplace_places_stage``; a location
without a places row (a mismatch between the two frames) keeps a null site and is counted per residence group and
warned ("site lookup unavailable", a fallback in the sense of CLAUDE.md "Fallback transparency").

Duplicate input rows: the home zones (per ``household_id``), the commute-day states and the day-absence states (per
``person_id``) and, on the TAZ path, the home TAZ (per ``household_id``) are read one value per key. An identical
duplicate row is dropped and counted (``identical_duplicates_dropped``, log and report); two rows of one key with
different values raise ``ValueError`` naming the frame and the number of such keys.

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
counts per residence group and of every fallback). ``diagnostics`` (also written into the register's JSON sidecar)
holds, besides the counts of :func:`_check_and_log`, the block ``fixed_workplace``: the fixed-workplace state counted
over the resident ROLE HOLDERS (the state of a resident without a role is discarded): reported fixed / none, imputed
fixed / none, imputed per share level (``imputed_with_group_and_day_share``, ``imputed_with_group_share``,
``imputed_with_overall_share``), among role holders with an employed ``P_TAET`` code the imputed and those on each
fallback level, and the shares the draw applied (``cells``, ``shares``, ``overall_share``) with the donor counts
(``answering_donors``, ``answering_employed_weekday_donors``, ``mode_item_disagreements``); with source ``none`` only
``role_holders`` and ``not_observed``.

Cache token (:func:`validate`): the semantic digests of the helper modules and of this module, plus the raw-byte
sha256 of the MiD person file and of the MiD trip file when the source is ``mid`` (the files live outside the
repository; the person file decides every reported fixed-workplace answer, the trip file the own-workplace day of the
donors and so the imputation shares).
"""
from __future__ import annotations

import json
import logging
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.education import student_flows_inputs as flows
from braunschweig.synthesis.locations import education_gravity as gravity
from braunschweig.synthesis.regular_locations import education_roles, school_allocation, university_allocation
from braunschweig.popsim.trips import require_own_workplace_marker
from braunschweig.synthesis.regular_locations import fixed_workplace as _fixed_workplace
from braunschweig.synthesis.regular_locations import output as _output
from braunschweig.synthesis.regular_locations import roles as _roles
from braunschweig.synthesis.regular_locations import work_allocation as _allocation
from braunschweig.synthesis.shift_days.places import NO_SITE

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular locations]"

KEY_ENABLED = "braunschweig.regular_locations.enabled"
DEFAULT_ENABLED = True
KEY_EDUCATION = "braunschweig.regular_locations.education_enabled"
KEY_EDUCATION_WARN_SHARE = "braunschweig.regular_locations.education_fallback_warn_share"
SCHOOLS = "braunschweig.data.schools.facilities"
KITA = "braunschweig.data.schools.kita_facilities"
UNIVERSITIES = "braunschweig.data.schools.university_facilities"
REGIOSTAR = "braunschweig.data.bbsr.regiostar"
STUDENTS = "braunschweig.synthesis.student_incommuters"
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
INCOMMUTER_ROLE_SOURCE = _output.INCOMMUTER_ROLE_SOURCE

#: Helper modules whose source shapes the register (hashed by :func:`validate`), this module included.
_HELPER_MODULES = (_roles, _fixed_workplace, _allocation, _output, education_roles, school_allocation, university_allocation, gravity, flows)
#: Hashed by dotted name (ADR-0136): imported inside functions (the MiD file layout of
#: ``fixed_workplace.load_mid_person_answers`` and of :func:`validate`; the home TAZ of the TAZ path), and the import
#: closure of the helpers: ``roles`` reaches the MiD trip build through ``braunschweig.popsim.trips`` (the own-workplace
#: marker), ``work_allocation`` the shift places through ``braunschweig.synthesis.shift_days.places``;
#: ``diary_plan_match`` (behind ``mid_student_reference``) reaches the regional stratum and the RegioStaR table through
#: ``weekend_plan_match`` (ADR-0226).
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.csv_header",
    "braunschweig.data.schools.bbs_share",
    "braunschweig.data.schools.places",
    "braunschweig.data.schools.typing",
    "braunschweig.synthesis.locations.childcare",
    "braunschweig.synthesis.locations.education_gravity_model",
    "braunschweig.synthesis.locations.education_routing",
    "braunschweig.synthesis.locations.university_assignment",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.gravity.taz_margins",
    "braunschweig.calibration.commute_day_state_reference",
    "braunschweig.calibration.mid_student_reference",
    "braunschweig.calibration.student_behaviour_labels",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.data.bbsr.regiostar",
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
    "braunschweig.popsim.stratum",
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


def _education_active(context):
    return (context.config(KEY_EDUCATION) and context.config("education_gravity_enabled")
            and context.config(flows.KEY_FLOWS_ENABLED))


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
    if context.config(KEY_EDUCATION, True) and context.config("education_gravity_enabled", False) and context.config(
            flows.KEY_FLOWS_ENABLED, True):
        warn_share = float(context.config(KEY_EDUCATION_WARN_SHARE, school_allocation.FALLBACK_WARN_SHARE))
        if not 0 <= warn_share <= 1:
            raise ValueError(f"{KEY_EDUCATION_WARN_SHARE} must lie in [0, 1]")
        for dependency in (SCHOOLS, KITA, UNIVERSITIES, REGIOSTAR):
            context.stage(dependency)
        if not taz:
            context.stage(HOME_LOCATIONS_STAGE)
        if cordon:
            context.stage(STUDENTS)
        # Mirror the day stage's school settings here: the register is a separate cache consumer.
        context.config("education_gravity_slope_by_level",
                       {"kindergarten": -0.5, "grundschule": -0.3, "sekundar_1": -0.15,
                        "oberstufe": -0.08, "bbs": -0.05})
        context.config("education_gravity_max_radius_km_by_level",
                       {"kindergarten": 8.0, "grundschule": 15.0, "sekundar_1": 30.0,
                        "oberstufe": 60.0, "bbs": 100.0})
        context.config("education_gravity_slope_by_level_rs7", None)
        context.config("education_bbs_share", 0.681)
        context.config("education_bbs_share_by_age", None)
        context.config("education_bbs_share_by_age_path", "braunschweig/schools/nds_bbs_share_by_age.csv")
        context.config("data_path")
        context.config(gravity.KEY_OD_TABLE_PATH, gravity.DEFAULT_OD_TABLE_PATH)
        context.config(gravity.KEY_FIT_TOLERANCE, gravity.DEFAULT_FIT_TOLERANCE)
        context.config(gravity.KEY_FIT_MAX_ITERATIONS, gravity.DEFAULT_FIT_MAX_ITERATIONS)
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
    the MiD person and trip files (``None`` for a missing file: ``execute`` then raises naming it)."""
    token = synpp_tokens.source_token(_HELPER_MODULES + (sys.modules[__name__],), _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    persons_file = trips_file = None
    if context.config(KEY_FIXED_WORKPLACE_SOURCE) == "mid":
        mid_dir = context.config(KEY_MID)
        persons_path, trips_path = _mid_persons_path(mid_dir), str(_fixed_workplace.mid_trips_path(mid_dir))
        persons_file = synpp_tokens.file_sha256(persons_path) if os.path.isfile(persons_path) else None
        trips_file = synpp_tokens.file_sha256(trips_path) if os.path.isfile(trips_path) else None
    token["mid_persons_file"] = persons_file
    token["mid_trips_file"] = trips_file
    if _education_active(context):
        token["university_stock"] = synpp_tokens.text_file_sha256(gravity._od_table_path(context))
        if not context.config("education_bbs_share_by_age"):
            path = os.path.join(context.config("data_path"), context.config("education_bbs_share_by_age_path"))
            token["bbs_shares"] = synpp_tokens.text_file_sha256(path) if os.path.isfile(path) else None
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


def _unique_values(frame: pd.DataFrame, key: str, value: str, name: str, dropped: dict, counted: str) -> pd.Series:
    """``frame[value]`` indexed by ``frame[key]``, one row per key.

    An identical duplicate row (same key, same value) is dropped and counted in ``dropped[counted]`` and the log; two
    rows of one key with different values raise ``ValueError`` naming the frame (``name``) and the number of such
    keys, because which value is right cannot be told.
    """
    rows = frame[[key, value]]
    identical = rows.duplicated()
    rows = rows[~identical]
    conflicting = rows[key].duplicated(keep=False)
    if conflicting.any():
        keys = rows.loc[conflicting, key]
        raise ValueError(f"{_LOG_TAG} the {name} have {int(keys.nunique())} {key} value(s) with conflicting {value} "
                         f"rows, e.g. {keys.drop_duplicates().head(3).tolist()}; one value per {key} is required")
    dropped[counted] = int(identical.sum())
    if dropped[counted]:
        logger.info("%s %s: %d identical duplicate row(s) of %d dropped (one row per %s kept)", _LOG_TAG, name,
                    dropped[counted], len(frame), key)
    return rows.set_index(key)[value]


def _home_zones(persons, homes, context, taz: bool) -> tuple[pd.Series, pd.Series, dict]:
    """``(origin zone, home district)`` per resident (persons' order, nullable strings) and the counts (TAZ
    assignment, identical duplicates dropped)."""
    dropped = {}
    by_household = _unique_values(homes, "household_id", "commune_id", "home zones", dropped, "home_zones")
    commune = persons["household_id"].map(by_household)
    district = district_codes(commune.to_numpy())
    if not taz:
        return _id_strings(commune.to_numpy()), district, {"identical_duplicates_dropped": dropped}

    import geopandas as gpd

    from braunschweig.gravity.taz_margins import assign_taz

    home_points = context.stage(HOME_LOCATIONS_STAGE)
    households = pd.DataFrame({"household_id": by_household.index.to_numpy(), "commune_id": by_household.to_numpy()})
    households["kreis"] = households["commune_id"].astype(str).str[:5]
    households = households.merge(home_points[["household_id", "geometry"]], on="household_id", how="left")
    households = gpd.GeoDataFrame(households, geometry="geometry", crs=home_points.crs)
    result, n_primary, n_fallback = assign_taz(households, context.stage(TAZ_STAGE), id_column="household_id",
                                               kreis_column="kreis")
    total = n_primary + n_fallback
    logger.info("%s home -> TAZ: %d/%d households point-in-polygon (%.1f%%), %d nearest TAZ in the Kreis (%.1f%%)",
                _LOG_TAG, n_primary, total, 100.0 * _share(n_primary, total), n_fallback,
                100.0 * _share(n_fallback, total))
    taz_by_household = _unique_values(result, "household_id", "taz_id", "home TAZ", dropped, "home_taz")
    origin = persons["household_id"].map(taz_by_household)
    return _id_strings(origin.to_numpy()), district, {"home_taz_primary": n_primary, "home_taz_fallback": n_fallback,
                                                      "identical_duplicates_dropped": dropped}


def _site_lookup(places: pd.DataFrame):
    """``site_of(location ids) -> (nullable string sites, bool mask of the ids without a places row)``."""
    site_by_location = pd.Series(places["site_id"].to_numpy(), index=_id_strings(places["location_id"]).to_numpy())
    if site_by_location.index.duplicated().any():
        raise ValueError(f"{_LOG_TAG} the places frame has duplicate location_id values")

    def site_of(location_ids: pd.Series) -> tuple[pd.Series, int]:
        ids = _id_strings(location_ids.to_numpy())
        known = ids.notna()
        found = ids.astype(object).isin(site_by_location.index)
        site = ids.astype(object).map(site_by_location)
        # NO_SITE marks a workplace outside every pinned site.
        site = site.where(site.notna() & (site.astype(str) != NO_SITE), None)
        return _id_strings(site.to_numpy()), (known & ~found).to_numpy()

    return site_of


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
    df_work, df_education = context.stage(PRIMARY_LOCATIONS_STAGE)
    homes = context.stage(HOME_ZONES_STAGE)
    od_work, _od_education = context.stage(OD_STAGE)
    workplaces = context.stage(WORK_LOCATIONS_STAGE)
    places = context.stage(PLACES_STAGE)

    # Fixed-workplace state of the residents.
    fixed_workplace = fixed_detail = fixed_summary = None
    if source == "mid":
        missing = [c for c in _PERSON_DONOR_COLUMNS if c not in persons.columns]
        if missing:
            raise KeyError(f"{_LOG_TAG} the residents lack the MiD donor column(s) {missing}; {KEY_FIXED_WORKPLACE_SOURCE}"
                           f" 'mid' needs the MiD producer; a non-MiD producer (no P_TAET, no own-workplace marker) must set"
                           f" {KEY_ENABLED}: false, 'none' only drops the P_ARB_ENTF answer within a MiD-producer run")
        donor_columns = ["person_id", *_PERSON_DONOR_COLUMNS] + [
            c for c in (_fixed_workplace.ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN,
                        _fixed_workplace.ATTRIBUTE_SOURCE_PERSON_COLUMN) if c in persons.columns]
        mid_dir = context.config(KEY_MID)
        answers = _fixed_workplace.classify_mid_answers(_fixed_workplace.load_mid_person_answers(mid_dir),
                                                        _fixed_workplace.load_mid_own_workplace_days(mid_dir))
        donors = persons[donor_columns].assign(own_workplace_day=own_workplace_day(persons, trips))
        fixed_detail, fixed_summary = _fixed_workplace.assign_fixed_workplace_detailed(
            donors, answers, random_seed=random_seed, min_group_respondents=minimum)
        fixed_workplace = fixed_detail[list(_fixed_workplace.OUTPUT_COLUMNS)]

    origin, district, home_counts = _home_zones(persons, homes, context, taz)

    incommuters = None
    if bool(context.config("cordon_enabled")):
        frames = context.stage(INCOMMUTERS_STAGE)
        if "employment_days" in frames:
            days = frames["employment_days"]
            incommuters = (days, days)
        else:
            incommuters = (frames["persons"], frames["validation"])
    states = context.stage(STATE_STAGE)["states"] if bool(context.config(KEY_COMMUTE_DAY_STATE_ENABLED)) else None
    absence = context.stage(ABSENCE_STAGE)["absence"] if bool(context.config(KEY_DAY_ABSENCE_ENABLED)) else None

    register, balance, diagnostics = build_register(
        persons, trips, df_work, od_work, workplaces, places,
        origin=origin, district=district, fixed_workplace=fixed_workplace, incommuters=incommuters,
        states=states, absence=absence, zone_key=zone_key, day_zone_column=day_zone_column,
        random_seed=random_seed, max_unresolved_share=bound)
    home_dropped = home_counts.pop("identical_duplicates_dropped")
    diagnostics.update(home_counts)
    diagnostics["identical_duplicates_dropped"] = {**home_dropped, **diagnostics["identical_duplicates_dropped"]}
    diagnostics["fixed_workplace"] = fixed_workplace_counts(register, fixed_detail, fixed_summary)
    diagnostics["config"] = {
        KEY_FIXED_WORKPLACE_SOURCE: source, KEY_MIN_GROUP_RESPONDENTS: minimum, KEY_MAX_UNRESOLVED_SHARE: bound,
        "taz_work_location_choice": taz, "cordon_enabled": incommuters is not None,
    }
    diagnostics["random_seed"] = random_seed

    extra = {}
    if _education_active(context):
        register, reports, education_diagnostics = _add_education(context, register, persons, homes,
                                                                  df_education, random_seed)
        extra["education_reports"] = reports
        diagnostics["education_allocation"] = education_diagnostics
        diagnostics["config"][KEY_EDUCATION] = True
        diagnostics["config"][KEY_EDUCATION_WARN_SHARE] = float(context.config(KEY_EDUCATION_WARN_SHARE))
        diagnostics["education_assignment_counts"] = {
            str(k): int(v) for k, v in register.education_assignment_source.value_counts().items()}
    elif context.config(KEY_EDUCATION):
        logger.info("Using work-only register: education day routing metadata unavailable in legacy configuration")
    report = {"counts": _output.register_counts(register),
              **{k: v for k, v in diagnostics.items() if k != "counts"}}
    with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=1, sort_keys=True, allow_nan=False)
        handle.write("\n")
    return {"register": register, "balance": balance, "diagnostics": diagnostics, **extra}


def _add_education(context, work, persons, zones, day, seed):
    if "P_TAET" not in persons:
        persons = persons.assign(P_TAET=pd.NA)
    roles = education_roles.classify_education_roles(persons, day)
    selected = roles.education_supplement_eligible | roles.education_regular_level.eq("university").fillna(False)
    people = persons.loc[persons.person_id.isin(roles.loc[selected, "person_id"]), ["person_id", "age", "household_id"]]
    points = context.stage(HOME_LOCATIONS_STAGE)
    homes = people.merge(points[["household_id", "geometry"]], on="household_id", how="left", validate="many_to_one")
    homes = gpd.GeoDataFrame(homes, geometry="geometry", crs=points.crs)
    zones = zones[["household_id", "departement_id", "commune_id"]].drop_duplicates()
    municipalities = zones.set_index("household_id").commune_id
    rs7 = context.stage(REGIOSTAR).set_index("commune_id").regiostar7
    homes["home_rs7"] = homes.household_id.map(municipalities).map(gravity.ars_to_ags8).map(rs7).fillna(-1).astype(int)
    missing = int(homes.home_rs7.eq(-1).sum())
    if missing:
        logger.warning("Regular education: %d/%d home lookups without RegioStaR code",
                       missing, len(homes))
    warn_share = float(context.config(KEY_EDUCATION_WARN_SHARE))
    cfg = {"slope_by_level": context.config("education_gravity_slope_by_level"),
           "fallback_warn_share": warn_share,
           "max_radius_km_by_level": context.config("education_gravity_max_radius_km_by_level"),
           "slope_by_level_rs7": context.config("education_gravity_slope_by_level_rs7"),
           "bbs_share": context.config("education_bbs_share"),
           "bbs_share_by_age": gravity._resolve_bbs_share_by_age(context)}
    school_counts = {}
    kita = context.stage(KITA)
    limits = {"retained_ages": persons.set_index("person_id").age} if "limit_total" in kita else {}
    schools, facilities = school_allocation.allocate_regular_schools(
        roles, homes, context.stage(SCHOOLS), kita, cfg, seed, diagnostics=school_counts, **limits)
    university, sites = university_allocation.allocate_regular_universities(
        roles, homes, zones, day, context.stage(UNIVERSITIES), flows.load_od_table(gravity._od_table_path(context)),
        seed, fit_tolerance=context.config(gravity.KEY_FIT_TOLERANCE),
        fit_max_iterations=context.config(gravity.KEY_FIT_MAX_ITERATIONS))
    roles = roles.set_index("person_id")
    roles["education_assignment_source"] = np.where(roles.education_regular_location_id.notna(), "retained", "none")
    for assignments in (schools, university):
        additions = assignments.set_index("person_id")
        columns = ["education_regular_level", "education_regular_location_id"]
        roles.loc[additions.index, columns] = additions[columns]
    supplemented = roles.education_supplement_eligible & roles.education_regular_location_id.notna()
    roles.loc[supplemented, "education_assignment_source"] = "supplemented"
    detail = university.set_index("person_id")
    roles["education_site_id"] = detail.destination_id
    roles["education_unresolved_reason"] = detail.unresolved_reason
    roles.loc[roles.education_unresolved_reason.notna(), "education_assignment_source"] = "unresolved"
    register = work.merge(roles, on="person_id", how="left", validate="one_to_one")
    if context.config("cordon_enabled"):
        external = university_allocation.modelled_student_incommuters(context.stage(STUDENTS)).rename(
            columns={"home_ars5": "home_district", "destination_id": "education_site_id"})
        external = external.assign(residence_group="incommuter", education_role="student",
                                   education_role_source="modelled_incommuter", education_day_level="university",
                                   education_assignment_source="modelled_incommuter", education_supplement_eligible=False,
                                   education_day_level_conflict=False)
        register = pd.concat([register, external], ignore_index=True)
    if register.person_id.duplicated().any():
        raise ValueError("Duplicate person ID across resident and in-commuter populations")
    reasons = {str(k): int(v) for k, v in university.unresolved_reason.value_counts().items()}
    unresolved = sum(reasons.values())
    share = _share(unresolved, len(university))
    log = logger.warning if share > warn_share else logger.info
    log("Regular university stock: %d/%d residents unresolved (%.1f%%), by reason %s",
        unresolved, len(university), 100 * share, reasons)
    diagnostics = {"home_regiostar_lookups": len(homes), "home_regiostar_missing": missing,
                   "schools": school_counts, "university": {"residents": len(university), "unresolved": unresolved,
                                                           "unresolved_share": share, "by_reason": reasons}}
    return register, _output.education_reports(register, facilities, sites), diagnostics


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
    # Carried as columns so the per-group counts survive the sort below; dropped with the column selection.
    register["_site_missing_regular"], register["_site_missing_day"] = missing_regular, missing_day
    dropped = {}
    for column, frame, name, counted in (("commute_day_state", states, "commute-day states", "commute_day_states"),
                                         ("day_absence_state", absence, "day-absence states", "day_absence_states")):
        if frame is None:
            register[column] = pd.Series(pd.NA, index=register.index, dtype="string")
            dropped[counted] = 0
        else:
            by_id = _unique_values(frame, "person_id", column, name, dropped, counted)
            register[column] = _id_strings(register["person_id"].map(by_id).to_numpy()).to_numpy()
    register = register.sort_values("person_id", kind="mergesort").reset_index(drop=True)
    site_missing = register[["residence_group", "_site_missing_regular", "_site_missing_day"]]
    register = register[list(_output.REGISTER_COLUMNS)]

    # Fixed persons with a home zone on / off an OD cell with a positive weight, by the allocation's own rule.
    fixed_on_od = _allocation._count_fixed_on_od(
        cohort.loc[(cohort["status"] == _allocation.FIXED) & cohort["origin_id"].notna()], od)
    diagnostics = _check_and_log(register, balance, site_missing, max_unresolved_share, fixed_on_od)
    diagnostics["identical_duplicates_dropped"] = dropped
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
    visits = (incommuter_persons["workplace_visit"].to_numpy(dtype=bool)
              if "workplace_visit" in incommuter_persons else np.ones(n, dtype=bool))
    return pd.DataFrame({
        "person_id": ids,
        "residence_group": INCOMMUTER,
        "home_district": district_codes(validation["ars5"].to_numpy()).to_numpy(),
        "work_role": _roles.ROLE_YES,
        "work_role_source": INCOMMUTER_ROLE_SOURCE,
        "employment_status_conflict": False,
        "work_day_trip": np.where(visits, "own_workplace", "none"),
        "work_day_location_id": location.where(visits).to_numpy(),
        "work_fixed": True,
        "fixed_workplace_state": "not_observed",
        "fixed_workplace_evidence": pd.Series(pd.NA, index=range(n), dtype="string"),
        "work_supplement_eligible": False,
        "work_regular_location_id": location.to_numpy(),
        "work_assignment_source": "incommuter",
        "work_unresolved_reason": None,
    })


def _check_and_log(register, balance, site_missing, max_unresolved_share, fixed_on_od) -> dict:
    """Log the counts per residence group and every fallback; enforce the unresolved bound.

    ``site_missing``: ``residence_group`` and the two masks of the ids without a places row, in register order;
    ``fixed_on_od``: ``(on, off)`` the OD cells of the fixed residents with a home zone.
    """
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
    site_lookup = {}
    for group in _output.RESIDENCE_GROUPS:
        in_group = (register["residence_group"] == group).to_numpy()
        missing_regular = int(site_missing["_site_missing_regular"].to_numpy()[in_group].sum())
        missing_day = int(site_missing["_site_missing_day"].to_numpy()[in_group].sum())
        n_ids = (int(register.loc[in_group, "work_regular_location_id"].notna().sum())
                 + int(register.loc[in_group, "work_day_location_id"].notna().sum()))
        site_lookup[group] = {"regular_locations": missing_regular, "day_locations": missing_day, "looked_up": n_ids}
        if missing_regular or missing_day:
            logger.warning("%s site lookup unavailable for %s: %d regular and %d day location(s) of %d looked up "
                           "(%.2f%%): the places frame has no row for them, their site stays null; the places and "
                           "the work candidates come from different runs", _LOG_TAG, group, missing_regular,
                           missing_day, n_ids, 100.0 * _share(missing_regular + missing_day, n_ids))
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
        "site_lookup_unavailable": site_lookup,
        "balance": {"cells": int(balance["destination_id"].notna().sum()), "overfilled_cells": int(len(overfilled)),
                    "fixed_above_expectation": float((overfilled["fixed"] - overfilled["expected"]).sum()),
                    "fixed_on_od": int(fixed_on_od[0]), "fixed_off_od": int(fixed_on_od[1])},
    }


def own_workplace_day(persons: pd.DataFrame, trips: pd.DataFrame) -> np.ndarray:
    """Per resident (persons' order): the model day holds a trip with the own-workplace marker (rule R1 of ``roles``).

    Raises ``ValueError`` when the trip table lost the marker (``braunschweig.popsim.trips.require_own_workplace_marker``).
    """
    marker = require_own_workplace_marker(trips, where=f"{_LOG_TAG} own-workplace day")
    return persons["person_id"].isin(trips.loc[marker.to_numpy(), "person_id"]).to_numpy(dtype=bool)


def fixed_workplace_counts(register: pd.DataFrame, detail, summary) -> dict:
    """The fixed-workplace state counted over the resident ROLE HOLDERS, and the shares the draw applied.

    ``detail`` / ``summary``: the two results of ``fixed_workplace.assign_fixed_workplace_detailed``, or ``None``
    for the source ``none``. Logs one info line; the keys are listed in the module docstring.
    """
    holders = register[(register["residence_group"] == RESIDENT) & (register["work_role"] == _roles.ROLE_YES)]
    n = int(len(holders))
    if detail is None:
        n_not_observed = int((holders["fixed_workplace_state"] == "not_observed").sum())
        logger.info("%s fixed workplace of the %d resident role holders: not observed %d (source none)", _LOG_TAG, n,
                    n_not_observed)
        return {"source": "none", "role_holders": n, "not_observed": n_not_observed}

    by_person = detail.set_index("person_id")
    # A reported state has no share source (null); "" keeps the comparisons below elementwise.
    share_source = by_person["imputation_share_source"].reindex(holders["person_id"]).fillna("").to_numpy(dtype=object)
    employed = by_person["employed_code"].reindex(holders["person_id"]).to_numpy(dtype=bool)
    reported = (holders["fixed_workplace_evidence"] == "reported").to_numpy(dtype=bool)
    imputed = (holders["fixed_workplace_evidence"] == "imputed").to_numpy(dtype=bool)
    none = (holders["fixed_workplace_state"] == "no_fixed_workplace").to_numpy(dtype=bool)
    level = {name: imputed & (share_source == name) for name in _fixed_workplace.IMPUTATION_SHARE_SOURCES}
    counts = {
        "source": "mid", "role_holders": n,
        "reported_fixed": int((reported & ~none).sum()), "reported_no_fixed_workplace": int((reported & none).sum()),
        "imputed_fixed": int((imputed & ~none).sum()), "imputed_no_fixed_workplace": int((imputed & none).sum()),
        "imputed_with_group_and_day_share": int(level[_fixed_workplace.SOURCE_GROUP_AND_DAY].sum()),
        "imputed_with_group_share": int(level[_fixed_workplace.SOURCE_GROUP].sum()),
        "imputed_with_overall_share": int(level[_fixed_workplace.SOURCE_OVERALL].sum()),
        "employed_code_imputed": int((imputed & employed).sum()),
        "employed_code_imputed_with_group_share": int((level[_fixed_workplace.SOURCE_GROUP] & employed).sum()),
        "employed_code_imputed_with_overall_share": int((level[_fixed_workplace.SOURCE_OVERALL] & employed).sum()),
    }
    n_imputed = counts["imputed_fixed"] + counts["imputed_no_fixed_workplace"]
    logger.info(
        "%s fixed workplace of the %d resident role holders: reported fixed %d, reported none %d; imputed fixed %d, "
        "imputed none %d; imputed with the cell share %d, the P_TAET share (first fallback) %d, the overall share "
        "(second fallback) %d of %d; with an employed P_TAET code imputed %d, on the first fallback %d, on the "
        "second fallback %d (%.1f%%)", _LOG_TAG, n, counts["reported_fixed"], counts["reported_no_fixed_workplace"],
        counts["imputed_fixed"], counts["imputed_no_fixed_workplace"], counts["imputed_with_group_and_day_share"],
        counts["imputed_with_group_share"], counts["imputed_with_overall_share"], n_imputed,
        counts["employed_code_imputed"], counts["employed_code_imputed_with_group_share"],
        counts["employed_code_imputed_with_overall_share"],
        100.0 * _share(counts["employed_code_imputed_with_overall_share"], counts["employed_code_imputed"]))
    return {**counts, **summary}
