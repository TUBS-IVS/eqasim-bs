"""MiD seed loading for the popsim mid stage.

- ``load_mid_seed``           -- the consistent (complete-household) MiD seed,
                                  loaded directly from the raw MiD CSV delivery
- ``project_completed_seed``  -- project the member-completed donor frames
                                  (``load_completed_donor``) onto the same seed
                                  schema ``load_mid_seed`` produces

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.

``detect_csv_separator`` moved to its own leaf module ``csv_format.py``
(issue #267 task 4 ruling; see that module's docstring): it has call sites
in this module AND in ``donor.py`` (``load_mid_attributes`` / ``load_mid_wege``),
so it is a multi-module dependency rather than a single-consumer helper --
both later submodules import it from ``csv_format`` directly rather than
duplicating it.

``load_mid_wege`` is called by both functions below and now lives in the
sibling module ``donor.py`` (it also has consumers outside this package,
e.g. ``trips_stage.py`` / ``stage.py`` / ``sources/mid.py``, so relocating it
was out of scope for this module's own extraction). It is imported here as
a normal module-level sibling import (``from .donor import load_mid_wege``);
the earlier function-local workaround imports (needed only while
``load_mid_wege`` still lived in the partially-initialized package
``__init__``) are gone. ``donor.py`` does not import this module, so no
import cycle results.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional, Sequence, Union

import pandas as pd

from braunschweig.popsim import attributes
from braunschweig.popsim import member_completion as completion
from braunschweig.popsim import overnight_open_end
from braunschweig.popsim import seed as seedmod
# The passive-escort pairing window default lives with the trip build (the seed must use
# the same window the plan is built with); imported, never re-typed.
from braunschweig.popsim.trips import (
    DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES)
from braunschweig.popsim.kreis_attribute_control import (
    EDUCATION_BY_AGE_ENTRY_NAMES, STUDENT_EDUCATION_18_29, STUDENT_EDUCATION_30PLUS,
    STUDENT_WORK_LEG)
from braunschweig.popsim.kreis_attribute_control import KreisAttributeControl
from braunschweig.popsim.kreis_attribute_control import REGISTRY as KREIS_CONTROL_REGISTRY
# Whether the active entries carry the role variant of the 18-to-29 student education entry
# (ADR-0228): the seed labels its non-students by role exactly when the controls do.
from braunschweig.popsim.kreis_attribute_control import (
    student_education_role_split as _role_split_of_entries,
    own_work_weekday_split_stems as _own_work_weekday_split_of_entries)

from .csv_format import detect_csv_separator
from .donor import load_mid_wege
from .participation import IMMOBILE_PARTICIPATION_COUNTS_ATTR
from .participation import PARTICIPATION_W_ZWECK
from .participation import correct_immobile_participation
from .participation import derive_education_flag_seed
from .participation import derive_own_work_by_status_seed
from .participation import derive_participation_seed
from .participation import derive_trip_class_seed
from .participation import derive_student_status_seed_columns
from .participation import derive_work_by_employment_seed
from .participation import WORK_TIME_CLASS_SEED_COUNTS_ATTR, derive_work_time_class_seed

# The participation-UNIVERSE control entry names (Plan B, issue #368) whose seed columns
# are derived from the MiD Wege table, exactly like the <purpose>_participation entries:
# work_by_employment (one column) plus every education-by-age-range entry (which all read
# the SAME education_flag column, differing only in their age universe). Derived from
# EDUCATION_BY_AGE_ENTRY_NAMES rather than re-listed, so registering a further age band
# needs no edit here.
#
# The student entries (design A3, issue #140) read the same two columns, so the entries that
# cross the student status with ``education_flag`` (two) or with the ``work_by_employment``
# work flag (one) trigger those derivations and the Wege load themselves; the season-ticket
# entry reads ``pt_ticket_group4``, which has its own trigger and needs no Wege.
_STUDENT_EDUCATION_ENTRY_NAMES = frozenset({STUDENT_EDUCATION_18_29, STUDENT_EDUCATION_30PLUS})
_EDUCATION_FLAG_ENTRY_NAMES = frozenset(EDUCATION_BY_AGE_ENTRY_NAMES) | _STUDENT_EDUCATION_ENTRY_NAMES
_WORK_BY_EMPLOYMENT_ENTRY_NAMES = frozenset({"work_by_employment", STUDENT_WORK_LEG})
# The work-time class entry (issue #709, ADR-0219) reads the same Wege table for the class of the
# day at the own workplace.
_WORK_TIME_CLASS_ENTRY_NAMES = frozenset({"work_time_class"})
_UNIVERSE_ENTRY_NAMES = (_WORK_BY_EMPLOYMENT_ENTRY_NAMES | _EDUCATION_FLAG_ENTRY_NAMES
                         | _WORK_TIME_CLASS_ENTRY_NAMES | {"own_work_by_status"})


# --------------------------------------------------------------------------- #
# Seed loading steps
#
# Named orchestration steps for the two public functions below. Every step is a
# verbatim move of one commented block out of ``load_mid_seed`` /
# ``project_completed_seed``; the block's comment is kept in the step docstring.
# The steps are called in exactly the original order and thread their data
# explicitly through parameters and return values (no module-level state), so
# the call order -- and with it the seeded RNG draw order -- is unchanged.
# Steps whose block was byte-identical in both public functions are shared;
# steps carrying a caller-specific message literal exist once per caller so the
# raised message stays byte-identical.
# --------------------------------------------------------------------------- #

def _resolve_effective_kreis_entries(
    kreis_control_entries: Sequence[KreisAttributeControl],
    include_status_seed_col: bool,
) -> tuple[list[KreisAttributeControl], set[str]]:
    """Resolve the deprecated ``include_status_seed_col`` alias.

    Deprecated alias: include_status_seed_col=True is equivalent to activating the
    economic_status registry entry, so old callers/tests stay byte-identical
    (oek_status is a raw pass-through -- the same behaviour as before this task).

    Returns: ``(effective_kreis_entries, active_kreis_entry_names)``.
    Mutates: nothing (``kreis_control_entries`` is copied into a new list).
    """
    effective_kreis_entries: list[KreisAttributeControl] = list(kreis_control_entries)
    if include_status_seed_col and not any(
        entry.name == "economic_status" for entry in effective_kreis_entries
    ):
        effective_kreis_entries.append(
            next(entry for entry in KREIS_CONTROL_REGISTRY if entry.name == "economic_status")
        )
    active_kreis_entry_names = {entry.name for entry in effective_kreis_entries}
    return effective_kreis_entries, active_kreis_entry_names


def _read_seed_households(
    households_path: Path,
    *,
    columns: seedmod.SeedColumns,
    complete_members: bool,
    active_kreis_entry_names: set[str],
    ebike_seed_column: Optional[str],
) -> pd.DataFrame:
    """Read the seed household columns from the raw MiD household CSV.

    Load household id, weight, and RegioStaR7 (Phase 4A plumbing: the RS7 code
    is carried onto the seed households so Phase 4B donor stratification can use
    the cell's urban/rural class to restrict the donor pool without an extra join).

    Always load H_GR (declared household size) so the Tier-1 household_size
    control expression ``(households.H_GR == N)`` can be evaluated by
    PopulationSim. H_GR was previously loaded only when complete_members=True;
    the Tier-7 addition makes it unconditionally required in the seed.
    Always load H_MIETE (tenure flag: 1=renter, 2=owner) so the Tier-2 tenure
    control expressions ``(households.H_MIETE == 1/2)`` can be evaluated by
    PopulationSim. Values 3/9/309 (ambiguous) are kept in the seed column;
    the control expressions simply do not match them (they contribute 0 to
    either tenure control, which is the correct treatment for excluded codes).
    Always load haustyp (building type: 1=EFH/ZFH, 2=MFH, 3=Geschosswohnung,
    4=sonstiges, 95=n.z.) so the Tier-2 building_type control expressions
    can be evaluated by PopulationSim. Code 95 (n.z.) does not match any
    building_type expression and is therefore silently excluded from all three
    building_type controls (correct behaviour, no fabricated assignments).

    Returns: the raw (unfiltered) seed household frame.
    Mutates: nothing; reads ``households_path``.
    """
    household_cols = [columns.household_id, columns.household_weight, "RegioStaR7", "H_GR", "H_MIETE", "haustyp"]
    if complete_members:
        # Member completion additionally needs the mirror match keys
        # (hhgr_gr -> oek_status; RegioStaR7 and H_GR are already loaded above).
        household_cols.extend(("hhgr_gr", "oek_status"))
    if "economic_status" in active_kreis_entry_names and "oek_status" not in household_cols:
        # economic_status x Kreis control (issue #109): load oek_status so the seed
        # households can carry it for the control expression (households.oek_status == k).
        household_cols.append("oek_status")
    if (
        active_kreis_entry_names & {"number_of_cars", "number_of_bicycles", "has_ebike"}
        and "hhgr_gr" not in household_cols
    ):
        # Count-style kreis controls resolve their raw column via attributes.map_* with
        # group-wise (hhgr_gr) imputation of the 99 missing code (see below).
        household_cols.append("hhgr_gr")
    if "number_of_cars" in active_kreis_entry_names:
        household_cols.append("H_ANZAUTO")
    if "has_ebike" in active_kreis_entry_names and not ebike_seed_column:
        raise ValueError(
            "load_mid_seed: has_ebike kreis control is active but ebike_seed_column is "
            "not configured; set braunschweig.population.popsim.ebike_seed_column to the "
            "verified MiD household e-bike column (no silent fallback)."
        )
    if active_kreis_entry_names & {"number_of_bicycles", "has_ebike"}:
        # Either bicycle control needs BOTH raw columns: bicycles and e-bike are drawn
        # jointly (ADR-0192), conditioned on whichever component is known.
        # anzpedrad = bicycles INCLUDING pedelecs/e-bikes (MiD H12.3 / SrV alle-Raeder
        # construct; verified 2026-07-08 to equal min(H_ANZRAD + H_ANZPED, 10) on all
        # 218,039 valid MiD B1 household rows). See attributes.map_number_of_bicycles.
        household_cols.append("anzpedrad")
        household_cols.append(ebike_seed_column or "H_ANZPED")
    households = pd.read_csv(
        households_path,
        usecols=list(dict.fromkeys(household_cols)),
        sep=detect_csv_separator(households_path),
    )
    return households


def _read_seed_persons(
    persons_path: Path,
    *,
    columns: seedmod.SeedColumns,
    active_kreis_entry_names: set[str],
    consistent_immobile_participation: bool = False,
) -> tuple[pd.DataFrame, tuple[str, ...]]:
    """Read the seed person columns from the raw MiD person CSV.

    Returns: ``(persons, _tier3_seed_cols)`` -- the raw (unfiltered) seed person
    frame and the Tier-3 raw control columns that were actually present in the
    CSV header (they are retained on the seed by ``select_seed_columns``).
    Mutates: nothing; reads ``persons_path`` (header row first, then the data).
    """
    person_cols = [
        columns.person_household_id, columns.person_id, columns.person_weight,
        columns.age, columns.sex,
    ]
    if columns.day_filter_col:
        person_cols.append(columns.day_filter_col)
    # Tier-3 raw control inputs (P_TAET / bildung1 / bildung2) for the employment/
    # education controls -- read + retained on the seed only when present (real MiD has
    # them; some fixtures don't), so tier0-2 + fixtures stay unaffected.
    _persons_sep = detect_csv_separator(persons_path)
    _persons_header = pd.read_csv(persons_path, sep=_persons_sep, nrows=0).columns
    _tier3_seed_cols = tuple(
        c for c in ("P_TAET", "bildung1", "bildung2")
        if c in _persons_header and c not in person_cols
    )
    person_cols.extend(_tier3_seed_cols)
    # trip_class (first PERSON-level KREIS control): load the raw diary trip count
    # (anzwege1) and the age-band conditioning column (alter_gr1) so the class can be
    # derived + the 803/804 item-nonresponse imputed within alter_gr1 after the
    # complete-household filter. Dedup-safe (alter_gr1 may already be present).
    if "trip_class" in active_kreis_entry_names:
        for _tc_col in ("anzwege1", "alter_gr1"):
            if _tc_col not in person_cols:
                person_cols.append(_tc_col)
    # employment_status (second PERSON-level KREIS control, task 4b / feature #172): load
    # the raw MiD Umfang-der-Erwerbstaetigkeit code (P_BKAT) and the age-band conditioning
    # column (alter_gr1) so the P9 seven-class label can be derived + the ~0.13% code-9
    # (keine Angabe) cases imputed within alter_gr1, mirroring the trip_class block above
    # exactly. Dedup-safe (alter_gr1 may already be present via trip_class or tier3).
    if "employment_status" in active_kreis_entry_names:
        for _es_col in ("P_BKAT", "alter_gr1"):
            if _es_col not in person_cols:
                person_cols.append(_es_col)
    # pt_ticket_group (PERSON-level KREIS control, issue #321): load the raw MiD
    # Fahrkartenart code (P_FKARTE) and the age-band conditioning column (alter_gr1) so the
    # ticket category can be resolved + the 99/202/206 coverage codes imputed within
    # alter_gr1, then collapsed to the three control groups -- mirroring the
    # employment_status block above exactly. Dedup-safe (alter_gr1 may already be present).
    # Either resolution of the control (three-group pt_ticket_group, issue #321, or its
    # four-group refinement pt_ticket_group4, issue #329) reads the same two raw columns.
    if active_kreis_entry_names & {"pt_ticket_group", "pt_ticket_group4"}:
        for _pt_col in ("P_FKARTE", "alter_gr1"):
            if _pt_col not in person_cols:
                person_cols.append(_pt_col)
    # participation controls (work_participation task 4; leisure_participation /
    # education_participation task 5, feature #224): load the raw diary trip count
    # (anzwege1, the default trips_col mid.compute_has_purpose_trip uses to carry
    # through the 803/804 diary-nonresponse codes) and the age-band conditioning column
    # (alter_gr1) so the has-<purpose>-trip flag can be derived from the MiD Wege table +
    # the 803/804 codes imputed within alter_gr1, mirroring the trip_class block above.
    # Dedup-safe (anzwege1/alter_gr1 may already be present via trip_class/
    # employment_status/tier3); shared across all participation entries since they all
    # read the same two raw columns. The entry-name set is derived from
    # PARTICIPATION_W_ZWECK (the single source of truth for the purpose set), so a
    # newly registered purpose (e.g. escort, issue #227) needs no edit here.
    if active_kreis_entry_names & {f"{p}_participation" for p in PARTICIPATION_W_ZWECK}:
        for _pp_col in ("anzwege1", "alter_gr1"):
            if _pp_col not in person_cols:
                person_cols.append(_pp_col)
        # The kept-immobile correction needs the MiD mobility flag (read only when the
        # correction is on, so the OFF path reads exactly the columns it always did; a CSV
        # without it fails in correct_immobile_participation with a clear message).
        if consistent_immobile_participation and "mobil" in _persons_header:
            person_cols.append("mobil")
    persons = pd.read_csv(
        persons_path,
        usecols=list(dict.fromkeys(person_cols)),
        sep=_persons_sep,
    )
    return persons, _tier3_seed_cols


def _filter_complete_seed_households(
    households: pd.DataFrame,
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
    *,
    day_filter_values: Optional[Sequence[int]],
) -> tuple[pd.DataFrame, pd.DataFrame, seedmod.CompletenessReport]:
    """Apply the day filter and the complete-household (``kernwo``) filter.

    ``None`` -> standard weekday default; explicit empty iterable -> day filter OFF
    (filter_complete_households treats ``None`` as "no day filtering"); a plain
    ``or`` here would silently resurrect the default for an empty tuple.

    Returns: ``(households, persons, report)`` -- both frames filtered, plus the
    completeness report.
    Mutates: nothing in place; the filtered frames are new objects.
    """
    if day_filter_values is None:
        effective_day_filter = columns.day_filter_values
    elif len(tuple(day_filter_values)) == 0:
        effective_day_filter = None
    else:
        effective_day_filter = tuple(day_filter_values)
    households, persons, report = seedmod.filter_complete_households(
        households, persons, columns,
        day_filter_values=effective_day_filter,
    )
    return households, persons, report


def _classify_rng_style_kreis_entries(active_kreis_entry_names: set[str]) -> set[str]:
    """Determine which active kreis entries need the seeded ``kreis_seed_rng``.

    Count-style entries impute the 99 missing code (household level); the person-level
    trip_class entry imputes the 803/804 diary-nonresponse codes (within alter_gr1); the
    person-level employment_status entry imputes the P_BKAT code-9 (keine Angabe) cases
    (also within alter_gr1); both person-level PT entries impute the P_FKARTE coverage
    codes (also within alter_gr1). All are random processes that REQUIRE the seeded
    kreis_seed_rng (no unseeded randomness).

    The caller raises the (caller-specific) ValueError when the returned set is
    non-empty and no rng was passed, so the message literal stays with its caller.

    Returns: the subset of ``active_kreis_entry_names`` whose derivation draws
    random numbers.
    Mutates: nothing.
    """
    _count_style_entries = active_kreis_entry_names & {
        "number_of_cars", "number_of_bicycles", "has_ebike"
    }
    # The participation entry names are derived from PARTICIPATION_W_ZWECK (single
    # source of truth for the purpose set): every participation control imputes the
    # 803/804 diary-nonresponse codes within alter_gr1, so all of them draw random
    # numbers and must be gated on the seeded rng.
    # Both PT entries (the three-group pt_ticket_group, issue #321, and its four-group
    # refinement pt_ticket_group4, issue #329) draw: _derive_pt_ticket_group_seed_column
    # calls attributes.map_pt_subscription_type, which IMPUTES the P_FKARTE coverage codes
    # 99 (keine Angabe), 202 (PAPI interview mode) and 206 (Erwachsener ab 14, Proxy) from
    # the valid pool within alter_gr1 x RegioStaR7 -- 6.18% of persons in a real run. The
    # boolean has_pt_subscription AND both group columns are all derived from that one
    # resolved pt_subscription_type category, so this single draw feeds every PT quantity;
    # leaving the entries out let map_pt_subscription_type's RandomState(0) default stand in
    # for the run's seeded rng whenever only a PT control was active.
    #
    # FOLLOW-UP: this list is hand-maintained, so a drawing entry added to the REGISTRY does
    # NOT update it -- deriving it from the registry (e.g. a `draws_random` field on
    # KreisAttributeControl) would make the coverage structural instead of remembered. That
    # same follow-up should guard the post-expansion twin of this defect:
    # braunschweig.popsim.assembly.build_persons applies its own
    # `rng if rng is not None else RandomState(0)` before calling
    # attributes.map_pt_subscription_type, and no guard covers that path.
    _rng_style_entries = _count_style_entries | (
        active_kreis_entry_names & (
            {"trip_class", "employment_status", "pt_ticket_group", "pt_ticket_group4"}
            | {f"{p}_participation" for p in PARTICIPATION_W_ZWECK}
        )
    )
    return _rng_style_entries


def _derive_count_style_kreis_columns(
    households: pd.DataFrame,
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
    ebike_seed_column: Optional[str],
) -> pd.DataFrame:
    """Derive the clean, MECE seed columns for the active count-style kreis controls.

    In ``load_mid_seed`` this runs AFTER the complete-household filter (so the
    group-wise imputation pool reflects only the kept seed households).
    economic_status needs no derivation here -- its seed column (oek_status) is used
    RAW by the == k predicate (byte-identical to the pre-existing
    include_status_seed_col=True behaviour).

    In ``project_completed_seed`` the same derivation runs on the raw H_ANZAUTO /
    anzpedrad / ebike_seed_column columns the completed-donor households already
    carry (see MID_HOUSEHOLD_ATTR_COLS); it mirrors the load_mid_seed derivation
    exactly, which is why both callers share this step.

    Returns: the households frame with the derived seed columns (the
    ``attributes.map_*`` resolvers return new frames, so the return value MUST be
    reassigned by the caller).
    Mutates: nothing in place.
    """
    # Columns the popsim stage already resolved ONCE on the donor household table
    # (attributes.resolve_household_counts) are used verbatim: the clones assembled later
    # carry the same value, not a second draw (audit P3-F1). Only missing columns are
    # derived here (load_mid_seed path, direct callers); that is logged.
    wanted = [c for c in attributes.HOUSEHOLD_COUNT_COLUMNS if c in active_kreis_entry_names]
    pre_resolved = [c for c in wanted if c in households.columns]
    if pre_resolved:
        logging.getLogger(__name__).info(
            "[popsim.mid.seed] household count columns %s taken from the donor table "
            "(resolved once, shared with the expansion); not re-imputed.", pre_resolved)
    if "number_of_cars" in active_kreis_entry_names and "number_of_cars" not in households.columns:
        households = attributes.map_number_of_cars(households, rng=kreis_seed_rng)
    need_bikes = (
        "number_of_bicycles" in active_kreis_entry_names
        and "number_of_bicycles" not in households.columns)
    need_ebike = "has_ebike" in active_kreis_entry_names and "has_ebike" not in households.columns
    # The pedelec column the joint draw conditions on: the configured e-bike seed column,
    # else the MiD default H_ANZPED. Both seed loaders read it together with anzpedrad
    # whenever either bicycle control is active (_read_seed_households).
    joint_ebike_col = ebike_seed_column or "H_ANZPED"
    both_raw = {"anzpedrad", joint_ebike_col} <= set(households.columns)
    if (need_bikes or need_ebike) and both_raw:
        # Joint draw even when only ONE of the two bicycle controls is active: a separate
        # draw ignores the other, known component (e.g. a known zero bicycle count) and
        # can pair an e-bike with zero bicycles (audit P3-F4, review of #606). Only the
        # active control's column is kept on the seed (select_seed_columns); a legacy donor
        # table gets the other one from carry_seed_household_counts' conditional draw.
        households = attributes.map_household_bicycles_and_ebike(
            households, ebike_col=joint_ebike_col, rng=kreis_seed_rng)
        return households
    if need_bikes or need_ebike:
        # Fallback for a caller-built frame without one of the raw columns: separate
        # resolution, observable because it can pair an e-bike with zero bicycles.
        logging.getLogger(__name__).warning(
            "[seed] bicycle/e-bike seed columns resolved SEPARATELY: the frame lacks %s, "
            "so an e-bike can meet zero bicycles (ADR-0192).",
            sorted({"anzpedrad", joint_ebike_col} - set(households.columns)))
    if need_bikes:
        # Default bikes_col="anzpedrad" (bicycles INCLUDING pedelecs/e-bikes; MiD H12.3 /
        # SrV alle-Raeder construct); see attributes.map_number_of_bicycles.
        households = attributes.map_number_of_bicycles(households, rng=kreis_seed_rng)
    if need_ebike:
        households = attributes.map_has_ebike(
            households, ebike_col=ebike_seed_column, rng=kreis_seed_rng
        )
    return households


def _complete_seed_members(
    households: pd.DataFrame,
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
    *,
    complete_members: bool,
    completion_rng,
) -> tuple[pd.DataFrame, pd.DataFrame, tuple[str, ...]]:
    """Fill member-incomplete households by mirror-household sampling (opt-in).

    Fill member-incomplete households AFTER the day filter (the host
    household must have passed it) and BEFORE the column selection (the
    match keys H_GR/hhgr_gr/oek_status are dropped again below, so the
    output household schema is unchanged).

    Returns: ``(households, persons, extra_person_cols)`` -- both frames as
    returned by ``completion.complete_members`` and the traceability columns to
    retain on the persons frame (empty when ``complete_members`` is False).
    Mutates: nothing in place.
    """
    extra_person_cols: tuple[str, ...] = ()
    if complete_members:
        households, persons, _ = completion.complete_members(
            households, persons, rng=completion_rng,
            household_id=columns.household_id,
        )
        extra_person_cols = ("member_imputed", "source_H_ID", "source_P_ID")
    return households, persons, extra_person_cols


def _derive_trip_class_seed_column(
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
    trip_class_counts_closure: bool = False,
    forbid_no_diary_sources: bool = False,
    drop_leading_arrive_home_leg: bool = False,
    overnight_flags: Optional[pd.Series] = None,
    leg_repairs_active: bool = False,
) -> pd.DataFrame:
    """Derive the person-level ``trip_class`` KREIS control seed column.

    In ``load_mid_seed``: derive the int-coded class (0..3) from the raw diary trip
    count AFTER the complete-household filter + member completion, so the 803/804
    diary-nonresponse imputation pool reflects only the kept seed persons and any
    mirror-imputed member inherits the mirror donor's diary (documented, see
    MID_PERSON_ATTR_COLS). The caller's rng guard ensures kreis_seed_rng is set. The
    class is seeded from the person's REALISED weekday plan source (not their own
    reporting-day diary) so the control matches the SrV weekday target universe --
    see derive_trip_class_seed (audit 2026-07-09). ``load_mid_seed`` never has the
    Task 3 ``src_*`` plan-source diary facts (its persons frame is read directly from
    the raw MiD CSVs), so this call always keeps ``trip_class_counts_closure`` and
    ``forbid_no_diary_sources`` (and ``drop_leading_arrive_home_leg``) at their
    False default -- byte-identical to before Task 7.

    In ``project_completed_seed``: derive trip_class from each person's REALISED
    weekday plan source, not their own reporting-day diary: after
    weekend_plan_match the completed-donor frame's source_(H_ID,P_ID) point to
    weekday donors, so the source's anzwege1 is both the SrV Di-Do target universe
    and the trips the synthetic person executes. See derive_trip_class_seed (audit
    2026-07-09; ~29% weekend reporters otherwise carried a weekend diary count into
    the weekday-anchored control). ``trip_class_counts_closure`` /
    ``forbid_no_diary_sources`` / ``drop_leading_arrive_home_leg`` are threaded
    through from ``popsim.stage`` (issues #367 / #365 / #366, plan-structure-fix
    Task 7 and controller ruling R20) -- see ``derive_trip_class_seed`` for the
    full semantics.

    ``overnight_flags`` (``overnight_open_end.overnight_trip_flags`` output, or None): when
    given, ``src_keeps_open_end`` is attached to a copy of the persons frame and the seed
    counts +0 for kept-open sources (``keep_overnight_open_ends``). The attached column is
    dropped again, so the returned frame differs from the input only by ``trip_class``.

    Returns: the persons frame with the derived column (MUST be reassigned).
    Mutates: nothing in place.
    """
    if "trip_class" in active_kreis_entry_names:
        keep_open = overnight_flags is not None
        seed_input = (
            overnight_open_end.attach_src_keeps_open_end(persons, overnight_flags)
            if keep_open else persons)
        derived = derive_trip_class_seed(
            seed_input, rng=kreis_seed_rng,
            household_id=columns.person_household_id, person_id=columns.person_id,
            counts_closure=trip_class_counts_closure,
            forbid_no_diary_sources=forbid_no_diary_sources,
            drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
            keep_overnight_open_ends=keep_open,
            leg_repairs_active=leg_repairs_active)
        persons = derived.drop(columns=["src_keeps_open_end"]) if keep_open else derived
    return persons


def _derive_employment_status_seed_column(
    persons: pd.DataFrame,
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
) -> pd.DataFrame:
    """Derive the person-level ``employment_status`` KREIS control seed column.

    In ``load_mid_seed``: derive the P9 seven-class string from the raw P_BKAT code
    AFTER the complete-household filter + member completion, so a mirror-imputed
    filler's employment_status matches its inherited (donor-mirrored) P_BKAT and the
    code-9 imputation pool reflects only the kept seed persons -- exactly mirroring
    the trip_class derivation above. The caller's rng guard ensures kreis_seed_rng is
    set. Uses the SAME attributes.map_employment_status as the post-expansion
    assembly.build_persons, so seed and expanded values agree deterministically for
    the persons with a valid (non-9) P_BKAT. When the popsim stage already resolved
    the column once on the completed donor persons (``attributes.resolve_person_attributes``,
    ADR-0192) it is used verbatim, so the code-9 imputed persons carry the same value on
    every assembled clone; only direct callers and ``load_mid_seed`` derive it here.

    In ``project_completed_seed``: derive employment_status from the completed
    donor's P_BKAT (already loaded via MID_PERSON_ATTR_COLS -- see
    mid.MID_PERSON_ATTR_COLS); mirrors load_mid_seed's derivation exactly. A
    mirror-imputed filler inherits the mirror donor's P_BKAT (member completion
    samples whole donor person rows, same as anzwege1/trip_class), so this reflects
    the full completed population, agreeing deterministically with
    assembly.build_persons for the 99.87% of persons with a valid (non-9) P_BKAT.

    Returns: the persons frame with the derived column (MUST be reassigned).
    Mutates: nothing in place.
    """
    if "employment_status" in active_kreis_entry_names:
        if "employment_status" in persons.columns:
            logging.getLogger(__name__).info(
                "[popsim.mid.seed] employment_status taken from the donor persons "
                "(resolved once, shared with the expansion, ADR-0192); not re-imputed.")
        else:
            persons = attributes.map_employment_status(persons, rng=kreis_seed_rng)
    return persons


def _derive_pt_ticket_group_seed_column(
    persons: pd.DataFrame,
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
) -> pd.DataFrame:
    """Derive the person-level ``pt_ticket_group`` KREIS control seed column (issue #321).

    Runs for EITHER resolution of the control -- the three-group ``pt_ticket_group`` entry or
    its four-group refinement ``pt_ticket_group4`` (issue #329, which replaces it when
    active): ``attributes.map_pt_ticket_group`` emits both columns in one pass, so no further
    branching is needed and the two can never disagree.

    Two steps, in this order and only this order: resolve the ticket CATEGORY from the raw
    ``P_FKARTE`` via ``attributes.map_pt_subscription_type`` (imputing the coverage codes
    99 / 202 / 206 within ``alter_gr1``), then collapse it onto the control groups via
    ``attributes.map_pt_ticket_group``. Resolving the group directly from the raw code would
    be a SECOND independent draw over the same imputed codes -- the defect ADR-0087 removed,
    which would let the control steer a quantity that differs from the ``has_pt_subscription``
    the fare model reads.

    Mirrors :func:`_derive_employment_status_seed_column`: derived AFTER the
    complete-household filter + member completion in ``load_mid_seed`` (so a mirror-imputed
    filler's group matches its inherited P_FKARTE and the imputation pool reflects only the
    kept seed persons), and from the completed donor's P_FKARTE in
    ``project_completed_seed``. Seed and expanded population agree deterministically for
    every person with a valid P_FKARTE code. A ``pt_subscription_type`` the popsim stage
    already resolved once on the completed donor persons
    (``attributes.resolve_person_attributes``, ADR-0192) is used verbatim, so the imputed
    persons carry the same category on every assembled clone; only direct callers and
    ``load_mid_seed`` resolve it here.

    Returns: the persons frame with the derived column (MUST be reassigned).
    Mutates: nothing in place.
    """
    if active_kreis_entry_names & {"pt_ticket_group", "pt_ticket_group4"}:
        if "pt_subscription_type" in persons.columns:
            logging.getLogger(__name__).info(
                "[popsim.mid.seed] pt_subscription_type taken from the donor persons "
                "(resolved once, shared with the expansion, ADR-0192); not re-imputed.")
        else:
            persons = attributes.map_pt_subscription_type(persons, rng=kreis_seed_rng)
        persons = attributes.map_pt_ticket_group(persons)
    return persons


def _carry_work_time_class_seed_counts(source: Optional[pd.DataFrame],
                                      target: pd.DataFrame) -> pd.DataFrame:
    """Copy the counts of :func:`derive_work_time_class_seed` (``source.attrs``) onto ``target``.

    The counts reach the PopulationSim stage report through the persons frame each seed loader
    returns. pandas does not carry ``DataFrame.attrs`` through every frame operation, so each
    step that builds a new frame after the derivation hands them on explicitly. ``source`` is
    None (or carries no counts) when the work_time_class entry is off: ``target`` then stays as
    it is, so the report entry is null.

    Returns: ``target``.
    Mutates: ``target.attrs`` when ``source`` carries the counts.
    """
    if source is not None and WORK_TIME_CLASS_SEED_COUNTS_ATTR in source.attrs:
        target.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR] = source.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR]
    return target


def _carry_immobile_participation_counts(source: Optional[pd.DataFrame],
                                         target: pd.DataFrame) -> pd.DataFrame:
    """Copy the counts of :func:`correct_immobile_participation` (``source.attrs``) onto ``target``.

    Same reason as :func:`_carry_work_time_class_seed_counts`: ``DataFrame.attrs`` does not survive
    every frame operation, so each step that builds a new frame after the correction hands the counts
    on. ``source`` carries none when the correction is off or no leisure/escort flag is derived.

    Returns: ``target``.
    Mutates: ``target.attrs`` when ``source`` carries the counts.
    """
    if source is not None and IMMOBILE_PARTICIPATION_COUNTS_ATTR in source.attrs:
        target.attrs[IMMOBILE_PARTICIPATION_COUNTS_ATTR] = source.attrs[IMMOBILE_PARTICIPATION_COUNTS_ATTR]
    return target


def _derive_work_universe_seed_columns(
    persons: pd.DataFrame,
    wege: pd.DataFrame,
    columns: seedmod.SeedColumns,
    *,
    active_kreis_entry_names: set[str],
    exclude_rbw_legs: bool,
    own_work_weekday_split: dict | bool = False,
) -> pd.DataFrame:
    """Derive the broad work seed before the own-workplace subset on both seed paths."""
    if active_kreis_entry_names & _WORK_BY_EMPLOYMENT_ENTRY_NAMES:
        persons = derive_work_by_employment_seed(
            persons, wege, exclude_rbw_legs=exclude_rbw_legs,
            household_id=columns.person_household_id, person_id=columns.person_id)
    if "own_work_by_status" in active_kreis_entry_names:
        persons = derive_own_work_by_status_seed(
            persons, wege, exclude_rbw_legs=exclude_rbw_legs,
            household_id=columns.person_household_id, person_id=columns.person_id,
            main_weekday_split=own_work_weekday_split)
    return persons


def _derive_participation_seed_columns(
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
    mid_dir: Union[str, Path],
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
    escort_passive_education: bool,
    exclude_rbw_legs: bool,
    consistent_immobile_participation: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    education_flag_drop_leading_arrive_home_leg: bool = False,
    time_imputation_mode: str | None = None,
    mid_day_placement: str | None = None,
    student_education_role_split: bool = False,
    own_work_weekday_split: dict | bool = False,
    leg_repairs: Optional[dict] = None,
) -> pd.DataFrame:
    """Derive the participation seed columns for ``load_mid_seed``.

    participation controls (work_participation task 4; leisure_participation /
    education_participation task 5, feature #224): derive the 0/1 has-a-<purpose>-trip
    flag from the MiD Wege table AFTER the complete-household filter + member
    completion, seeded from the person's REALISED weekday plan source exactly like
    trip_class (mid.derive_participation_seed) -- see that function's docstring for the
    full weekday-vs-realised-plan rationale. The caller's rng guard ensures
    kreis_seed_rng is set. Requires the full MiD Wege table, which load_mid_seed does
    not otherwise read; loaded ONCE here (gated on ANY participation control being
    active) so the OFF path never touches MiD2023_Wege.csv (byte-identical no-op).

    The participation-UNIVERSE seed columns (Plan B, issue #368) are derived from the
    SAME Wege table in the same step: ``work_by_employment`` (employment status x a direct
    work leg) and ``education_flag`` (a direct education leg), which replace the
    ``work_participation`` / ``education_participation`` marginals with controls on the
    JOINT distribution. Both run AFTER :func:`_derive_employment_status_seed_column` in
    both public functions -- ``derive_work_by_employment_seed`` needs the
    ``employment_status`` column and raises a ``KeyError`` naming it otherwise (no silent
    fallback). ``exclude_rbw_legs`` is forwarded so the seed counts exactly the legs the
    trip build keeps (controller ruling R8); both new keywords are keyword-only with NO
    default here, so the two public callers must state them and the twins cannot drift.
    ``w_zweck_10_as_leisure`` (issue #373, ADR-0111) is forwarded to
    ``derive_participation_seed`` so the leisure_participation seed counts the SAME
    W_ZWECK codes as leisure that the trip build does; keyword-only WITH a False default
    here, unlike the two above, because it was added after them (default False keeps
    every existing caller of this private step byte-identical; the public callers below
    always state it explicitly). ``student_education_role_split`` (ADR-0228, default False)
    is forwarded to ``derive_student_status_seed_columns``; both public callers derive it from
    their effective entries (``kreis_attribute_control.student_education_role_split``).

    ``escort_passive_from_adult`` / ``escort_passive_pair_max_gap_minutes`` /
    ``escort_passive_pair_adult_min_age_years`` (issue #372, ADR-0112; the age floor by the
    issue #409 follow-up) are forwarded to ``derive_education_flag_seed`` alongside
    ``escort_passive_education``, so the education_flag seed counts exactly the code-13 legs
    the trip build realises as education (a paired child follows the accompanying adult's
    purpose). Keyword-only WITH defaults here, like ``w_zweck_10_as_leisure`` and for the same
    reason: they were added after the two no-default flags, and the defaults reproduce the
    pre-#372 seed byte-identically.

    ``education_flag_drop_leading_arrive_home_leg`` carries the trip build's
    ``drop_leading_arrive_home_leg`` value into that SAME derivation, where it (with
    ``exclude_rbw_legs``) defines the leg universe the passive-escort pairing runs on --
    the plan's universe, not the raw table's (controller ruling C-R12). It is spelled
    distinctly from the ``drop_leading_arrive_home_leg`` parameter of the trip_class
    derivation next door, which exists only on the ``project_completed_seed`` path and
    subtracts the dropped leg from a COUNT: same config key, two different consumers, and
    a shared parameter name would suggest the legacy path's trip_class seed had started
    reading it too (it has not; that path stays byte-identical).

    Returns: the persons frame with one derived column per active purpose plus the active
    universe seed columns (MUST be reassigned).
    Mutates: nothing in place; reads ``MiD2023_Wege.csv`` from ``mid_dir`` when at
    least one participation or participation-universe control is active.
    """
    # Every purpose in PARTICIPATION_W_ZWECK (work/leisure/education, feature #224;
    # escort, issue #227) is seedable; the single source of truth for the purpose set
    # is that constant, so a newly registered purpose needs no edit here.
    _active_participation_purposes = [
        purpose for purpose in PARTICIPATION_W_ZWECK
        if f"{purpose}_participation" in active_kreis_entry_names
    ]
    _needs_universe = bool(active_kreis_entry_names & _UNIVERSE_ENTRY_NAMES)
    work_time_class_seeded = None
    immobile_corrected = None
    if _active_participation_purposes or _needs_universe:
        wege = load_mid_wege(mid_dir, **(leg_repairs or {}))
        for purpose in _active_participation_purposes:
            persons = derive_participation_seed(
                persons, wege, purpose, rng=kreis_seed_rng,
                household_id=columns.person_household_id, person_id=columns.person_id,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure)
        persons = correct_immobile_participation(
            persons, wege, enabled=consistent_immobile_participation,
            household_id=columns.person_household_id, person_id=columns.person_id)
        immobile_corrected = persons
        persons = _derive_work_universe_seed_columns(
            persons, wege, columns, active_kreis_entry_names=active_kreis_entry_names,
            exclude_rbw_legs=exclude_rbw_legs, own_work_weekday_split=own_work_weekday_split)
        # The class of the day at the own workplace (issue #709, ADR-0219), on the legs the trip
        # build keeps: education_flag_drop_leading_arrive_home_leg carries the trip build's
        # drop_leading_arrive_home_leg value (see the docstring), whatever its name says.
        if active_kreis_entry_names & _WORK_TIME_CLASS_ENTRY_NAMES:
            persons = derive_work_time_class_seed(
                persons, wege, exclude_rbw_legs=exclude_rbw_legs,
                drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
                household_id=columns.person_household_id, person_id=columns.person_id,
                time_imputation_mode=time_imputation_mode, mid_day_placement=mid_day_placement)
            work_time_class_seeded = persons
        # Every education-by-age-range entry reads the SAME education_flag column (they
        # differ only in their age universe), so it is derived ONCE if any is active.
        if active_kreis_entry_names & _EDUCATION_FLAG_ENTRY_NAMES:
            persons = derive_education_flag_seed(
                persons, wege, escort_passive_education=escort_passive_education,
                exclude_rbw_legs=exclude_rbw_legs,
                escort_passive_from_adult=escort_passive_from_adult,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure,
                passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
                passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
                drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
                household_id=columns.person_household_id, person_id=columns.person_id)
    # The student status columns (A3 of the student design, issue #140) cross the student
    # status with the seed columns derived above; a no-op without an active student entry.
    persons = derive_student_status_seed_columns(
        persons, active_entry_names=active_kreis_entry_names,
        role_split=student_education_role_split)
    return _carry_immobile_participation_counts(
        immobile_corrected, _carry_work_time_class_seed_counts(work_time_class_seeded, persons))


def _join_hh_type5_column(
    households: pd.DataFrame,
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
) -> pd.DataFrame:
    """Derive ``hh_type5`` from the persons frame and join it onto households.

    Derive hh_type5 (Tier-1 household_type/Familientyp 5-class) from the
    filtered persons frame.  derive_hh_type5 runs map_households_to_hhtype
    (11-class) then collapses to the 5 Zensus Familientyp labels.  The result
    is a per-household Series indexed by H_ID that is merged onto households.
    This must happen BEFORE select_seed_columns so hh_type5 can be retained as
    an extra_household_col; it uses the raw MiD column names (H_ID / HP_ALTER).

    The same members also give ``hh_minor_class`` (households with a minor, by
    adult count; :func:`seed.derive_hh_minor_class`, issue #659), joined alongside
    so every seed path that carries hh_type5 carries it too.

    Returns: the households frame with the joined ``hh_type5`` and
    ``hh_minor_class`` columns (MUST be reassigned).
    Mutates: nothing in place.
    """
    hh_type5_series = seedmod.derive_hh_type5(
        persons,
        household_id_col=columns.person_household_id,
        age_col=columns.age,
    )
    hh_minor_class_series = seedmod.derive_hh_minor_class(
        persons,
        household_id_col=columns.person_household_id,
        age_col=columns.age,
    )
    households = households.join(
        hh_type5_series.rename("hh_type5"),
        on=columns.household_id,
    ).join(
        hh_minor_class_series.rename("hh_minor_class"),
        on=columns.household_id,
    )
    return households


def _split_kreis_entries_by_level(
    effective_kreis_entries: Sequence[KreisAttributeControl],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Split the active kreis seed columns into household-level and person-level.

    Household-level entries retain their seed column on the households frame; the
    first PERSON-level entry (trip_class) retains its derived seed column on the
    persons frame so the population control expression (persons.trip_class == k)
    can be evaluated by PopulationSim.

    Kept separate from the ``project_completed_seed`` twin
    (``_split_projected_kreis_entries_by_level``) because the NotImplementedError
    message names its caller and is raised inside the loop, so it cannot stay with
    the caller; duplicating the block keeps both message literals byte-identical.

    Returns: ``(_hh_extra, _person_extra)`` for ``select_seed_columns``.
    Mutates: nothing.
    """
    _hh_extra = ("RegioStaR7", "H_GR", "hh_type5", "hh_minor_class", "H_MIETE", "haustyp")
    _person_extra: tuple[str, ...] = ()
    for _entry in effective_kreis_entries:
        if _entry.level == "household":
            if _entry.seed_column not in _hh_extra:
                _hh_extra = _hh_extra + (_entry.seed_column,)
        elif _entry.level == "person":
            if _entry.seed_column not in _person_extra:
                _person_extra = _person_extra + (_entry.seed_column,)
        else:
            raise NotImplementedError(
                f"load_mid_seed: kreis control entry {_entry.name!r} has unsupported level "
                f"{_entry.level!r} (expected 'household' or 'person')."
            )
    return _hh_extra, _person_extra


def _derive_projected_participation_seed_columns(
    persons: pd.DataFrame,
    columns: seedmod.SeedColumns,
    mid_dir: Union[str, Path, None],
    *,
    active_kreis_entry_names: set[str],
    kreis_seed_rng,
    escort_passive_education: bool,
    exclude_rbw_legs: bool,
    consistent_immobile_participation: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    education_flag_drop_leading_arrive_home_leg: bool = False,
    time_imputation_mode: str | None = None,
    mid_day_placement: str | None = None,
    student_education_role_split: bool = False,
    own_work_weekday_split: dict | bool = False,
    leg_repairs: Optional[dict] = None,
) -> pd.DataFrame:
    """Derive the participation seed columns for ``project_completed_seed``.

    Derive each active <purpose>_participation from the completed donor's MiD Wege
    table (loaded from mid_dir; the completed-donor frames do not carry the Wege
    rows themselves). Seeded from the person's REALISED weekday plan source exactly
    like trip_class (mid.derive_participation_seed) -- see that function's
    docstring for the full weekday-vs-realised-plan rationale. Wege is loaded ONCE
    and reused for every active purpose (work_participation task 4; leisure_
    participation / education_participation task 5, feature #224).

    The participation-UNIVERSE seed columns (``work_by_employment`` / ``education_flag``,
    Plan B issue #368) are derived from the same Wege table here too -- the two functions
    are deliberate TWINS, so whatever one derives the other derives as well, with the same
    ``escort_passive_education`` / ``exclude_rbw_legs`` semantics (both keyword-only with
    NO default here, so a caller cannot silently omit one on just one path).

    Kept separate from the ``load_mid_seed`` twin
    (``_derive_participation_seed_columns``) because of the extra ``mid_dir``
    requirement check, whose ValueError names its caller and is raised inside the
    guarded branch, so it cannot stay with the caller.

    ``w_zweck_10_as_leisure`` (issue #373, ADR-0111) is forwarded to
    ``derive_participation_seed`` exactly like its ``load_mid_seed`` twin, so the two
    functions cannot drift on which W_ZWECK codes count as leisure.

    ``escort_passive_from_adult`` / ``escort_passive_pair_max_gap_minutes`` /
    ``escort_passive_pair_adult_min_age_years`` (issue #372, ADR-0112; the age floor by the
    issue #409 follow-up) are forwarded to ``derive_education_flag_seed`` alongside
    ``escort_passive_education``, so the education_flag seed counts exactly the code-13 legs
    the trip build realises as education (a paired child follows the accompanying adult's
    purpose). Keyword-only WITH defaults here, like ``w_zweck_10_as_leisure`` and for the same
    reason: they were added after the two no-default flags, and the defaults reproduce the
    pre-#372 seed byte-identically.

    ``education_flag_drop_leading_arrive_home_leg`` carries the trip build's
    ``drop_leading_arrive_home_leg`` value into that SAME derivation, where it (with
    ``exclude_rbw_legs``) defines the leg universe the passive-escort pairing runs on --
    the plan's universe, not the raw table's (controller ruling C-R12). It is spelled
    distinctly from the ``drop_leading_arrive_home_leg`` parameter of the trip_class
    derivation next door, which exists only on the ``project_completed_seed`` path and
    subtracts the dropped leg from a COUNT: same config key, two different consumers, and
    a shared parameter name would suggest the legacy path's trip_class seed had started
    reading it too (it has not; that path stays byte-identical).

    Returns: the persons frame with one derived column per active purpose plus the active
    universe seed columns (MUST be reassigned).
    Mutates: nothing in place; reads ``MiD2023_Wege.csv`` from ``mid_dir`` when at
    least one participation or participation-universe control is active.
    """
    # Same single-source-of-truth purpose set as the load_mid_seed twin (see
    # _derive_participation_seed_columns).
    _active_participation_purposes = [
        purpose for purpose in PARTICIPATION_W_ZWECK
        if f"{purpose}_participation" in active_kreis_entry_names
    ]
    # The universe entries need the SAME Wege table; a missing mid_dir must name whichever
    # family of controls demanded it, so the message lists the purposes when one is active
    # and the universe entries otherwise.
    _active_universe_entries = sorted(active_kreis_entry_names & _UNIVERSE_ENTRY_NAMES)
    _wege_demanded_by = _active_participation_purposes or _active_universe_entries
    work_time_class_seeded = None
    immobile_corrected = None
    if _wege_demanded_by:
        if mid_dir is None:
            raise ValueError(
                "project_completed_seed: a participation kreis control "
                f"{_wege_demanded_by} is active but mid_dir is not set; cannot "
                f"load the MiD Wege table to derive participation flags for {_wege_demanded_by} (no silent fallback)."
            )
        wege = load_mid_wege(mid_dir, **(leg_repairs or {}))
        for purpose in _active_participation_purposes:
            persons = derive_participation_seed(
                persons, wege, purpose, rng=kreis_seed_rng,
                household_id=columns.person_household_id, person_id=columns.person_id,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure)
        persons = correct_immobile_participation(
            persons, wege, enabled=consistent_immobile_participation,
            household_id=columns.person_household_id, person_id=columns.person_id)
        immobile_corrected = persons
        persons = _derive_work_universe_seed_columns(
            persons, wege, columns, active_kreis_entry_names=active_kreis_entry_names,
            exclude_rbw_legs=exclude_rbw_legs, own_work_weekday_split=own_work_weekday_split)
        # The class of the day at the own workplace (issue #709, ADR-0219), on the legs the trip
        # build keeps: education_flag_drop_leading_arrive_home_leg carries the trip build's
        # drop_leading_arrive_home_leg value (see the docstring), whatever its name says.
        if active_kreis_entry_names & _WORK_TIME_CLASS_ENTRY_NAMES:
            persons = derive_work_time_class_seed(
                persons, wege, exclude_rbw_legs=exclude_rbw_legs,
                drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
                household_id=columns.person_household_id, person_id=columns.person_id,
                time_imputation_mode=time_imputation_mode, mid_day_placement=mid_day_placement)
            work_time_class_seeded = persons
        # Every education-by-age-range entry reads the SAME education_flag column (they
        # differ only in their age universe), so it is derived ONCE if any is active.
        if active_kreis_entry_names & _EDUCATION_FLAG_ENTRY_NAMES:
            persons = derive_education_flag_seed(
                persons, wege, escort_passive_education=escort_passive_education,
                exclude_rbw_legs=exclude_rbw_legs,
                escort_passive_from_adult=escort_passive_from_adult,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure,
                passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
                passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
                drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
                household_id=columns.person_household_id, person_id=columns.person_id)
    # Twin of the load_mid_seed step: the student status columns (A3, issue #140).
    persons = derive_student_status_seed_columns(
        persons, active_entry_names=active_kreis_entry_names,
        role_split=student_education_role_split)
    return _carry_immobile_participation_counts(
        immobile_corrected, _carry_work_time_class_seed_counts(work_time_class_seeded, persons))


def _split_projected_kreis_entries_by_level(
    effective_kreis_entries: Sequence[KreisAttributeControl],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``project_completed_seed`` twin of :func:`_split_kreis_entries_by_level`.

    Household-level entries retain their seed column on the households frame; the
    first PERSON-level entry (trip_class) retains its derived seed column on the
    persons frame (mirrors load_mid_seed).

    Kept separate from the ``load_mid_seed`` twin because the NotImplementedError
    message names its caller and is raised inside the loop, so it cannot stay with
    the caller; duplicating the block keeps both message literals byte-identical.

    Returns: ``(_hh_extra, _person_extra)`` for ``select_seed_columns``.
    Mutates: nothing.
    """
    _hh_extra = ("RegioStaR7", "H_GR", "hh_type5", "hh_minor_class", "H_MIETE", "haustyp")
    _person_extra: tuple[str, ...] = ()
    for _entry in effective_kreis_entries:
        if _entry.level == "household":
            if _entry.seed_column not in _hh_extra:
                _hh_extra = _hh_extra + (_entry.seed_column,)
        elif _entry.level == "person":
            if _entry.seed_column not in _person_extra:
                _person_extra = _person_extra + (_entry.seed_column,)
        else:
            raise NotImplementedError(
                f"project_completed_seed: kreis control entry {_entry.name!r} has unsupported "
                f"level {_entry.level!r} (expected 'household' or 'person')."
            )
    return _hh_extra, _person_extra


# --------------------------------------------------------------------------- #
# Seed
# --------------------------------------------------------------------------- #

def load_mid_seed(
    mid_dir: Union[str, Path],
    *,
    columns: seedmod.SeedColumns = seedmod.MID_SEED_COLUMNS,
    day_filter_values: Optional[Sequence[int]] = None,
    complete_members: bool = False,
    completion_rng=None,
    include_status_seed_col: bool = False,
    kreis_control_entries: Sequence[KreisAttributeControl] = (),
    kreis_seed_rng=None,
    ebike_seed_column: Optional[str] = None,
    escort_passive_education: bool = False,
    exclude_rbw_legs: bool = True,
    consistent_immobile_participation: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    education_flag_drop_leading_arrive_home_leg: bool = False,
    time_imputation_mode: str | None = None,
    mid_day_placement: str | None = None,
    leg_repairs: Optional[dict] = None,
) -> tuple[pd.DataFrame, pd.DataFrame, seedmod.CompletenessReport]:
    """Load the consistent MiD seed (complete-household filtered) -- performant.

    Reads only the seed columns the controls need (not all 79 / 261 MiD columns),
    applies the complete-household (``kernwo``) filter so every kept household has
    its persons (no NaN incidence in PopulationSim), and returns
    ``(households, persons, report)`` with the essentials + ``STAAT``.

    Args:
        day_filter_values: Accepted ``kernwo`` values for the day filter.
            ``None`` (default) selects the standard weekday default declared on
            ``columns.day_filter_values``; ``()`` or any empty iterable DISABLES
            the day filter (all households kept); any non-empty iterable is used
            verbatim.
        complete_members: Opt-in (default False -> behaviour byte-identical to
            before). When True, member-incomplete households (fewer person rows
            than the declared ``H_GR``; 16.9 % of weekday-filtered seed
            households) are FILLED by mirror-household sampling (decision D3;
            see :mod:`braunschweig.popsim.member_completion`), and the person
            frame gains the total traceability columns ``member_imputed``,
            ``source_H_ID``, ``source_P_ID`` for the downstream trips join.
        completion_rng: Seeded :class:`numpy.random.RandomState` driving the
            mirror draw. REQUIRED when ``complete_members=True`` (seeded
            randomness rule: no random process without an explicit seed).
        include_status_seed_col: DEPRECATED alias for
            ``kreis_control_entries=(economic_status entry,)``; kept so existing
            callers/tests stay byte-identical (raw ``oek_status`` pass-through,
            no resolve/derivation).
        kreis_control_entries: The ACTIVE :class:`KreisAttributeControl` registry
            entries (see :mod:`braunschweig.popsim.kreis_attribute_control`) whose
            ``seed_column`` must be present on the returned seed households as a
            clean, MECE column. ``economic_status`` is a raw ``oek_status``
            pass-through; ``number_of_cars`` / ``number_of_bicycles`` / ``has_ebike``
            are derived via the corresponding ``attributes.map_*`` resolver (99
            missing code imputed) so the count-style predicates (e.g. ``>= 3``)
            never see the raw missing code.
        kreis_seed_rng: Seeded :class:`numpy.random.RandomState` for the count-style
            entry derivations (``number_of_cars`` / ``number_of_bicycles`` /
            ``has_ebike``). REQUIRED when any such entry is active (seeded
            randomness rule: no random process without an explicit seed).
        ebike_seed_column: Name of the (server-verified) MiD household e-bike
            column feeding the ``has_ebike`` entry. REQUIRED when ``has_ebike`` is
            active (no silent fallback to a guessed column name).
        escort_passive_education: The value of the ``escort_passive_education``
            trip-build flag for THIS run (config key ``escort_passive_education``,
            threaded from ``popsim.stage``; ``configs/base_bs.yml`` sets it to
            ``true``). Read ONLY by the ``education_flag`` seed derivation
            (``mid.derive_education_flag_seed``, Plan B issue #368): under the flag the
            trip build maps MiD ``W_ZWECK`` 13 (the passive escort leg) to education, so
            the seed must count that code as education too, or seed and realised plan
            describe different days. Default False -- the same default
            ``braunschweig.popsim.trips_stage`` declares -- so direct callers/tests are
            unaffected; the stage always passes its configured value explicitly.
        exclude_rbw_legs: The value of the ``exclude_rbw_legs`` trip-build flag for
            THIS run (config key ``braunschweig.population.popsim.exclude_rbw_legs``,
            threaded from ``popsim.stage``). Read ONLY by the participation-universe seed
            derivations (controller ruling R8): the trip build drops rbW legs
            (``W_RBW == 1``) from the plan only under this flag, so the seed must count
            them exactly when the plan does -- filtering them unconditionally would say
            "no work" about a plan that makes a work trip whenever the flag is OFF (arm 1
            of the A/B ladder does exactly that). Default True, matching the config
            default ``braunschweig.popsim.completed_donor`` and
            ``braunschweig.popsim.trips_stage`` declare, so a direct caller that omits it
            gets the PRODUCTION convention rather than a divergent one; the flag is inert
            unless a participation-universe control is active.
        consistent_immobile_participation: The value of the ``consistent_immobile_participation``
            switch for THIS run (config key
            ``braunschweig.population.popsim.consistent_immobile_participation``, threaded from
            ``popsim.stage``; issue #848). When True, the leisure and escort participation flags of
            persons whose plan source is a kept immobile diary (803, ``mobil != 1``) are cleared
            after the draws (:func:`participation.correct_immobile_participation`). Default False
            keeps every direct caller byte-identical; the stage always passes its configured value.
        w_zweck_10_as_leisure: The value of the ``w_zweck_10_as_leisure`` trip-build flag
            for THIS run (config key ``w_zweck_10_as_leisure``, threaded from
            ``popsim.stage``; issue #373, ADR-0111). Read ONLY by the
            ``leisure_participation`` seed derivation (``mid.derive_participation_seed``):
            under the flag the trip build maps MiD ``W_ZWECK`` 10 ("anderer Zweck") to
            leisure, so the seed must count that code as leisure too, or seed and realised
            plan describe different days. Default False -- the same default
            ``braunschweig.popsim.trips_stage`` declares -- so direct callers/tests are
            unaffected; the stage always passes its configured value explicitly.
    """
    if complete_members and completion_rng is None:
        raise ValueError(
            "load_mid_seed(complete_members=True) requires completion_rng "
            "(a seeded numpy.random.RandomState); random processes must use an "
            "explicit seed."
        )
    effective_kreis_entries, active_kreis_entry_names = _resolve_effective_kreis_entries(
        kreis_control_entries, include_status_seed_col,
    )
    mid_dir = Path(mid_dir)
    households_path = mid_dir / "MiD2023_Haushalte.csv"
    persons_path = mid_dir / "MiD2023_Personen.csv"
    households = _read_seed_households(
        households_path,
        columns=columns,
        complete_members=complete_members,
        active_kreis_entry_names=active_kreis_entry_names,
        ebike_seed_column=ebike_seed_column,
    )
    persons, _tier3_seed_cols = _read_seed_persons(
        persons_path,
        columns=columns,
        active_kreis_entry_names=active_kreis_entry_names,
        consistent_immobile_participation=consistent_immobile_participation,
    )
    households, persons, report = _filter_complete_seed_households(
        households, persons, columns,
        day_filter_values=day_filter_values,
    )

    _rng_style_entries = _classify_rng_style_kreis_entries(active_kreis_entry_names)
    if _rng_style_entries and kreis_seed_rng is None:
        raise ValueError(
            "load_mid_seed: kreis controls with seeded imputation "
            f"{sorted(_rng_style_entries)} are active but kreis_seed_rng is not set; "
            "random imputation of the missing/nonresponse codes must use an explicit seed."
        )
    households = _derive_count_style_kreis_columns(
        households,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
        ebike_seed_column=ebike_seed_column,
    )
    households, persons, extra_person_cols = _complete_seed_members(
        households, persons, columns,
        complete_members=complete_members,
        completion_rng=completion_rng,
    )
    persons = _derive_trip_class_seed_column(
        persons, columns,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
    )
    persons = _derive_pt_ticket_group_seed_column(
        persons,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
    )
    persons = _derive_employment_status_seed_column(
        persons,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
    )
    persons = participation_seeded = _derive_participation_seed_columns(
        persons, columns, mid_dir,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
        escort_passive_education=escort_passive_education,
        exclude_rbw_legs=exclude_rbw_legs,
        consistent_immobile_participation=consistent_immobile_participation,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
        education_flag_drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
        time_imputation_mode=time_imputation_mode,
        mid_day_placement=mid_day_placement,
        student_education_role_split=_role_split_of_entries(effective_kreis_entries),
        own_work_weekday_split=_own_work_weekday_split_of_entries(effective_kreis_entries),
        leg_repairs=leg_repairs,
    )
    households = _join_hh_type5_column(households, persons, columns)
    _hh_extra, _person_extra = _split_kreis_entries_by_level(effective_kreis_entries)
    households, persons = seedmod.select_seed_columns(
        households, persons, columns,
        extra_household_cols=_hh_extra,
        extra_person_cols=extra_person_cols + _tier3_seed_cols + _person_extra,
    )
    # select_seed_columns builds a new persons frame; the work_time_class seed counts ride on it.
    persons = _carry_immobile_participation_counts(
        participation_seeded, _carry_work_time_class_seed_counts(participation_seeded, persons))
    return households, persons, report


def project_completed_seed(
    households, persons, columns, *,
    kreis_control_entries: Sequence[KreisAttributeControl] = (),
    kreis_seed_rng=None,
    ebike_seed_column: Optional[str] = None,
    include_status_seed_col: bool = False,
    mid_dir: Union[str, Path, None] = None,
    trip_class_counts_closure: bool = False,
    forbid_no_diary_sources: bool = False,
    drop_leading_arrive_home_leg: bool = False,
    escort_passive_education: bool = False,
    exclude_rbw_legs: bool = True,
    consistent_immobile_participation: bool = False,
    w_zweck_10_as_leisure: bool = False,
    escort_passive_from_adult: bool = False,
    passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
    education_flag_drop_leading_arrive_home_leg: bool = False,
    time_imputation_mode: str | None = None,
    mid_day_placement: str | None = None,
    overnight_flags: Optional[pd.Series] = None,
    leg_repairs: Optional[dict] = None,
):
    """Project completed-donor frames onto the PopulationSim seed, deriving the
    Tier-1 household_type column ``hh_type5`` exactly like :func:`load_mid_seed`.

    The complete_members=True path (stage.py) builds the seed from the completed
    donor frames; without the hh_type5 derivation below it called
    ``select_seed_columns`` WITHOUT deriving ``hh_type5``, so the per-batch seed CSV
    lacked the column and PopulationSim crashed (``'DataFrame' object has no
    attribute 'hh_type5'``) once the Tier-1 household_type control was enabled.
    This mirrors load_mid_seed's projection: derive the active count-style KREIS
    control seed columns from the raw donor columns the completed-donor frame
    already carries (H_ANZAUTO / anzpedrad / H_ANZPED / hhgr_gr; see
    :data:`MID_HOUSEHOLD_ATTR_COLS`), derive hh_type5 from the persons frame and
    join it onto households, then select the seed columns retaining the raw
    control cols (H_GR / H_MIETE / haustyp) plus hh_type5, RegioStaR7, and each
    active KREIS control's seed column.

    Args:
        kreis_control_entries: The ACTIVE :class:`KreisAttributeControl` registry
            entries (see :mod:`braunschweig.popsim.kreis_attribute_control`) whose
            ``seed_column`` must be present on the returned seed households.
            ``economic_status`` is a raw ``oek_status`` pass-through (already
            present on the completed-donor households). ``number_of_cars`` /
            ``number_of_bicycles`` / ``has_ebike`` are derived here via the
            corresponding ``attributes.map_*`` resolver (99 missing code imputed)
            from the raw H_ANZAUTO / anzpedrad / ``ebike_seed_column`` columns the
            completed-donor households already carry (``anzpedrad`` = bicycles
            INCLUDING pedelecs, MiD H12.3 / SrV alle-Raeder construct; the raw
            e-bike column was VERIFIED 2026-07-08 on the MiD B1 microdata to be
            ``H_ANZPED``, see :mod:`braunschweig.popsim.attributes`). has_ebike is
            now fully wired on this path (formerly deferred, issue #116).
        kreis_seed_rng: Seeded :class:`numpy.random.RandomState` for the
            count-style entry derivations (``number_of_cars`` /
            ``number_of_bicycles`` / ``has_ebike``). REQUIRED when any is active
            (seeded randomness rule: no random process without an explicit seed).
        ebike_seed_column: Name of the (server-verified) MiD household e-bike
            column feeding the ``has_ebike`` entry (default ``H_ANZPED`` at the
            stage config layer, see ``stage.KEY_EBIKE_SEED_COLUMN``). REQUIRED
            when ``has_ebike`` is active (no silent fallback to a guessed column
            name), mirroring :func:`load_mid_seed`.
        include_status_seed_col: DEPRECATED alias for
            ``kreis_control_entries=(economic_status entry,)``; kept so existing
            callers/tests stay byte-identical (raw ``oek_status`` pass-through,
            no resolve/derivation).
        mid_dir: Directory containing the MiD 2023 delivery (``MiD2023_Wege.csv``).
            REQUIRED when any participation entry (``work_participation`` feature #224
            task 4; ``leisure_participation`` / ``education_participation`` task 5) is
            active: unlike the other KREIS control seed columns, these are derived from
            the full MiD Wege table (mid.load_mid_wege), which the completed-donor
            frames do not carry. ``None`` (default) is a no-op when no participation
            control is active (no silent fallback if one is).
        trip_class_counts_closure: threaded from ``popsim.stage`` (issue #367,
            plan-structure-fix Task 7; config key
            ``braunschweig.population.popsim.trip_class_seed_counts_closure``,
            default True). See ``derive_trip_class_seed``'s ``counts_closure``
            argument for the full semantics -- requires the ``src_ends_at_home``
            / ``src_n_direct_legs`` diary facts the ``completed_donor`` stage
            always attaches (Task 3). Default False here (byte-identical to the
            pre-Task-7 behaviour) so direct callers/tests are unaffected; the
            stage always passes its configured value explicitly.
        forbid_no_diary_sources: threaded from ``popsim.stage`` (issue #365,
            plan-structure-fix Task 7; equals ``diary_plan_match`` -- config key
            ``braunschweig.population.popsim.diary_plan_match``, default True).
            See ``derive_trip_class_seed``'s ``forbid_no_diary_sources`` argument.
            Default False here for the same reason as above.
        drop_leading_arrive_home_leg: threaded from ``popsim.stage`` (issue #366,
            controller ruling R20; config key
            ``braunschweig.population.popsim.drop_leading_arrive_home_leg``,
            default True). Subtracts the leading arrive-home leg the trip build
            drops under the same flag from the closure-counted seed; see
            ``derive_trip_class_seed``'s argument of the same name. Default False
            here for the same reason as above.
        escort_passive_education: threaded from ``popsim.stage`` (Plan B issue #368;
            config key ``escort_passive_education``, which ``configs/base_bs.yml`` sets
            to ``true``). Read ONLY by the ``education_flag`` seed derivation
            (``mid.derive_education_flag_seed``): under the flag the trip build maps MiD
            ``W_ZWECK`` 13 (the passive escort leg) to education, so the seed must count
            that code as education too, or seed and realised plan describe different
            days. Default False here for the same reason as above -- it is the default
            ``braunschweig.popsim.trips_stage`` declares.
        exclude_rbw_legs: The value of the ``exclude_rbw_legs`` trip-build flag for
            THIS run (config key ``braunschweig.population.popsim.exclude_rbw_legs``,
            threaded from ``popsim.stage``). Read ONLY by the participation-universe seed
            derivations (controller ruling R8): the trip build drops rbW legs
            (``W_RBW == 1``) from the plan only under this flag, so the seed must count
            them exactly when the plan does -- filtering them unconditionally would say
            "no work" about a plan that makes a work trip whenever the flag is OFF (arm 1
            of the A/B ladder does exactly that). Default True, matching the config
            default ``braunschweig.popsim.completed_donor`` and
            ``braunschweig.popsim.trips_stage`` declare, so a direct caller that omits it
            gets the PRODUCTION convention rather than a divergent one; the flag is inert
            unless a participation-universe control is active.
        consistent_immobile_participation: The value of the ``consistent_immobile_participation``
            switch for THIS run (config key
            ``braunschweig.population.popsim.consistent_immobile_participation``, threaded from
            ``popsim.stage``; issue #848). When True, the leisure and escort participation flags of
            persons whose plan source is a kept immobile diary (803, ``mobil != 1``) are cleared
            after the draws (:func:`participation.correct_immobile_participation`). Default False
            keeps every direct caller byte-identical; the stage always passes its configured value.
        w_zweck_10_as_leisure: threaded from ``popsim.stage`` (issue #373, ADR-0111;
            config key ``w_zweck_10_as_leisure``, which ``configs/base_bs.yml`` sets to
            ``true``). Read ONLY by the ``leisure_participation`` seed derivation
            (``mid.derive_participation_seed``): under the flag the trip build maps MiD
            ``W_ZWECK`` 10 ("anderer Zweck") to leisure, so the seed must count that code
            as leisure too, or seed and realised plan describe different days. Default
            False here for the same reason as above -- it is the default
            ``braunschweig.popsim.trips_stage`` declares.
        overnight_flags: ``overnight_open_end.overnight_trip_flags`` output when the
            ``keep_overnight_open_ends`` feature is ON (threaded from ``popsim.stage``),
            else None. Only the trip_class seed reads it: kept-open plan sources count +0
            instead of +1 for the closing trip. None keeps the seed byte-identical.
        leg_repairs: ``config_keys.mid_leg_repair_options(context)``, the repairs the loader applies
            to the Wege table (issue #375). None reads the delivery as is.
    """
    effective_kreis_entries, active_kreis_entry_names = _resolve_effective_kreis_entries(
        kreis_control_entries, include_status_seed_col,
    )

    if "has_ebike" in active_kreis_entry_names and not ebike_seed_column:
        raise ValueError(
            "project_completed_seed: has_ebike kreis control is active but ebike_seed_column "
            "is not configured; set braunschweig.population.popsim.ebike_seed_column to the "
            "verified MiD household e-bike column (no silent fallback)."
        )

    _rng_style_entries = _classify_rng_style_kreis_entries(active_kreis_entry_names)
    if _rng_style_entries and kreis_seed_rng is None:
        raise ValueError(
            "project_completed_seed: kreis controls with seeded imputation "
            f"{sorted(_rng_style_entries)} are active but kreis_seed_rng is not set; "
            "random imputation of the missing/nonresponse codes must use an explicit seed."
        )
    households = _derive_count_style_kreis_columns(
        households,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
        ebike_seed_column=ebike_seed_column,
    )
    persons = _derive_trip_class_seed_column(
        persons, columns,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
        trip_class_counts_closure=trip_class_counts_closure,
        forbid_no_diary_sources=forbid_no_diary_sources,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        overnight_flags=overnight_flags,
        leg_repairs_active=bool(leg_repairs),
    )
    persons = _derive_pt_ticket_group_seed_column(
        persons,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
    )
    persons = _derive_employment_status_seed_column(
        persons,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
    )
    persons = participation_seeded = _derive_projected_participation_seed_columns(
        persons, columns, mid_dir,
        active_kreis_entry_names=active_kreis_entry_names,
        kreis_seed_rng=kreis_seed_rng,
        escort_passive_education=escort_passive_education,
        exclude_rbw_legs=exclude_rbw_legs,
        consistent_immobile_participation=consistent_immobile_participation,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
        education_flag_drop_leading_arrive_home_leg=education_flag_drop_leading_arrive_home_leg,
        time_imputation_mode=time_imputation_mode,
        mid_day_placement=mid_day_placement,
        student_education_role_split=_role_split_of_entries(effective_kreis_entries),
        own_work_weekday_split=_own_work_weekday_split_of_entries(effective_kreis_entries),
        leg_repairs=leg_repairs,
    )

    households = _join_hh_type5_column(households, persons, columns)
    _hh_extra, _person_extra = _split_projected_kreis_entries_by_level(effective_kreis_entries)
    seed_households, seed_persons = seedmod.select_seed_columns(
        households, persons, columns,
        # H_MIETE_raw / haustyp_raw exist only after attributes.resolve_tenure_and_building_type
        # (issue #647): the seed then carries the original MiD codes next to the resolved ones.
        extra_household_cols=_hh_extra + tuple(
            c for c in ("H_MIETE_raw", "haustyp_raw") if c in households.columns),
        extra_person_cols=tuple(
            # HP_SEX_raw exists only after attributes.resolve_binary_sex (issue #647) and
            # bildung2_raw only after attributes.resolve_vocational_degree (#927): the seed
            # then carries the original MiD code next to the resolved one.
            c for c in ("P_TAET", "bildung1", "bildung2", "HP_SEX_raw", "bildung2_raw")
            if c in persons.columns
        ) + _person_extra,
    )
    # select_seed_columns builds a new persons frame; the work_time_class seed counts ride on it.
    return seed_households, _carry_immobile_participation_counts(
        participation_seeded, _carry_work_time_class_seed_counts(participation_seeded, seed_persons))
