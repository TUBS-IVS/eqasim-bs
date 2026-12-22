"""Participation-control seed derivation for the popsim mid stage.

- ``derive_trip_class_seed``          -- ``trip_class`` seed from the realised weekday plan
- ``compute_has_purpose_trip``        -- per-person has-a-<purpose>-trip flag from MiD Wege
- ``compute_has_work_trip``           -- thin ``compute_has_purpose_trip`` wrapper (purpose="work")
- ``derive_participation_seed``       -- ``<purpose>_participation`` seed from the realised plan
- ``derive_work_participation_seed``  -- thin ``derive_participation_seed`` wrapper (purpose="work")

Participation-UNIVERSE seeds (Plan B, issue #368) -- the replacement family:

- ``compute_has_direct_purpose_leg``  -- has-a-DIRECT-<purpose>-leg flag (no rbW, no codes)
- ``map_flag_from_plan_source``       -- map a donor flag onto every person via its plan source
- ``derive_work_by_employment_seed``  -- ``work_by_employment`` seed (4 MECE labels)
- ``derive_own_work_by_status_seed``   -- own-workplace arrivals by employment status (#419)
- ``map_category_from_plan_source``  -- the same mapping for a class label (no integer cast)
- ``derive_work_time_class_seed``    -- ``work_time_class`` seed (early/late/evening/other;
  issue #709, ADR-0219)
- ``derive_education_flag_seed``      -- ``education_flag`` seed ('edu'/'noedu')
- ``derive_student_status_seed_columns`` -- the student status columns (A3 of the student
  design, issue #140), crossed from the three seeds above and ``pt_ticket_group4``

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.

``PARTICIPATION_W_ZWECK`` moved here alongside ``compute_has_purpose_trip``
(its only consumer in the original module) rather than staying in
``__init__.py``: submodules must not import from the package ``__init__``
(#267 split constraint), so a constant used exclusively by moved functions
travels with them. The ``braunschweig.popsim.trips`` import (aliased
``trips``, needed for ``trips.PURPOSE_BY_W_ZWECK``) moves here for the same
reason -- it had no other consumer left in ``__init__.py``. Both are
re-exported from ``__init__.py`` so the public namespace is unchanged.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.data.mid.reference_tables import PT_TICKET_FLATRATE
from braunschweig.calibration import work_time_classes
from braunschweig.popsim import attributes
from braunschweig.popsim import trips
# The participation-universe control vocabularies (Plan B, issue #368) and the student entry
# vocabularies (design A3, issue #140) live with the CONTROL (kreis_attribute_control),
# because the seed column's value set, the registry entry's categories and the target CSV's
# share columns must be one ordered list. That module imports only ``attributes`` +
# numpy/pandas, so this import creates no cycle.
from braunschweig.popsim.kreis_attribute_control import (
    EDUCATION_AGE_BOUNDS, EDUCATION_FLAG_CATEGORIES, EDUCATION_FLAG_EDU,
    EDUCATION_FLAG_NOEDU, OWN_WORK_LABEL_BY_STATUS, OWN_WORK_MAIN_WEEKDAY_STEMS, STUDENT_AGE_BOUNDS, STUDENT_EDUCATION_18_29,
    STUDENT_EDUCATION_18_29_CATEGORIES, STUDENT_EDUCATION_18_29_ROLE_CATEGORIES,
    STUDENT_EDUCATION_30PLUS, STUDENT_EDUCATION_30PLUS_CATEGORIES, STUDENT_LABEL_NOT_STUDENT,
    STUDENT_LABEL_OTHER_EDU, STUDENT_LABEL_OTHER_NOEDU, STUDENT_LABEL_STUDENT,
    STUDENT_LABEL_STUDENT_FLATRATE, STUDENT_LABEL_STUDENT_NO_FLATRATE,
    STUDENT_LABEL_STUDENT_NOWORK, STUDENT_LABEL_STUDENT_WORK, STUDENT_SEASON_TICKET,
    STUDENT_SEASON_TICKET_CATEGORIES, STUDENT_WORK_LEG, STUDENT_WORK_LEG_CATEGORIES,
    WORK_BY_EMPLOYMENT_CATEGORIES, WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
    WORK_TIME_CLASS_CATEGORIES, student_education_18_29_labels)
# The 803/804 diary non-response codes are DECLARED by the diary plan match (the module
# that decides which of them are remapped and which are kept); the seed guard below must
# use that single declaration rather than repeating the literals here.
from braunschweig.popsim.diary_plan_match import NO_DIARY_CODES

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Participation
# --------------------------------------------------------------------------- #

def derive_trip_class_seed(persons, *, rng, household_id="H_ID", person_id="P_ID",
                            counts_closure: bool = False, forbid_no_diary_sources: bool = False,
                            drop_leading_arrive_home_leg: bool = False,
                            keep_overnight_open_ends: bool = False,
                            leg_repairs_active: bool = False):
    """Derive the ``trip_class`` control seed from each person's REALISED weekday plan.

    A synthetic person executes the MiD plan identified by ``(source_H_ID, source_P_ID)``.
    After ``weekend_plan_match`` every plan source resolves to a weekday (kernwo 1-3)
    donor (its A2 sweep guarantees no person sources a weekend diary), so that source's
    diary trip count (``anzwege1``) is BOTH the weekday universe the SrV Di-Do target
    measures AND the trips the synthetic person actually realises. The control must
    therefore be seeded from the SOURCE's ``anzwege1``, not the person's own
    reporting-day ``anzwege1``.

    Rationale (audit 2026-07-09): the default pipeline keeps ALL reporting days in the
    donor (``weekend_plan_match`` forces ``ALL_REPORTING_KERNWO``), so ~29% of donor
    persons are weekend reporters whose OWN ``anzwege1`` is a Saturday/Sunday count
    (measured ~2pp more immobile than weekday). Seeding ``trip_class`` from their own
    weekend count fit a weekday-anchored control to the wrong universe AND steered on a
    variable the person never realises (their plan is a remapped weekday donor). Sourcing
    the plan's ``anzwege1`` removes both mismatches.

    When the plan-source columns are absent (no member completion / weekend match ran),
    the seed is already weekday-filtered, so ``trip_class`` is derived from the person's
    own ``anzwege1``; the path taken is logged (no silent fallback). The 803/804 diary
    non-response codes on the resolved trip count are imputed within the PERSON's own
    ``alter_gr1`` age band, exactly as before.

    Args:
        counts_closure: when True, count the CLOSED day (plan-structure-fix Task 7,
            issue #367): a plan source whose diary does not end at home
            (``src_ends_at_home == False``, attached by
            ``diary_facts.attach_plan_source_facts``, Task 3) but does carry at
            least one direct leg (``src_n_direct_legs > 0``) gets its resolved
            ``anzwege1`` incremented by one BEFORE classing -- the synthetic
            return-home trip the completed-donor plan will carry after trip-chain
            closure (spec 2026-09-05-plan-structure-fix-design.md). The 803/804
            diary non-response codes are left untouched (still imputed as before);
            a source with zero direct legs (e.g. an unresolved 803/804 code) never
            qualifies. The incremented count is clipped at 50 (controller ruling
            R11): ``attributes.map_trip_class``'s ``value_map`` only enumerates
            ``anzwege1`` 0..50 (the MiD codebook's valid range), so an
            ``anzwege1 == 50`` source with an open-ended diary would otherwise
            become 51, an unenumerated code ``missing.resolve`` raises on; 51
            would land in the same 5+ class as 50 under the class scheme, so the
            clip changes no classification. Requires the ``src_ends_at_home`` /
            ``src_n_direct_legs`` columns on ``persons`` (raises ``KeyError``
            naming the missing column otherwise -- no silent no-op). Default
            False (byte-identical to the pre-Task-7 behaviour).
        forbid_no_diary_sources: when True, raise ``ValueError`` if any resolved
            plan source is one ``diary_plan_match`` PROMISES to have remapped
            (issue #365 guard): ``anzwege1 == 804`` ("Mobilitaet unbekannt"), or
            ``anzwege1 == 803`` ("Person ohne Wegeerfassung") on a source whose
            MiD ``mobil == 1``. A surviving such source means the remap did not
            actually run (a flag-wiring defect) -- this must fail loudly rather
            than silently impute a code that should not exist.

            A source with ``anzwege1 == 803`` and ``mobil != 1`` is NOT an error:
            ``diary_plan_match._own_diary_reason`` deliberately KEEPS it
            (``REASON_KEEP_IMMOBILE``), because "not mobile, no diary" IS the
            observed day -- zero trips is what the person reported (design spec
            2026-09-05, section 2.1 table; controller ruling R18). Raising on it
            aborted ``popsim.stage`` on real data although the pipeline was
            behaving exactly as designed. Such a source is seeded as **0 trips**
            instead of being age-band imputed: its plan is empty by construction,
            so imputing a mobile count would ask the control for trips the plan
            cannot contain. (The imputation policy is unchanged for a person's OWN
            row and on the guard-off path, where 803 IS item non-response.)

            The source's ``mobil`` is resolved through the SAME
            ``(source_H_ID, source_P_ID)`` lookup as its ``anzwege1``, so the
            guard reads the donor row the plan is actually realised from, not the
            receiving person's own mobility. ``mobil`` is an OPTIONAL MiD person
            column (``mid.donor.MID_PERSON_OPTIONAL_COLS``); when the guard is on
            and it is absent, a ``KeyError`` naming it is raised rather than
            evaluating a weaker guard silently (``diary_plan_match`` requires the
            same column, so the guard being on implies it was loaded).

            Default False (no guard; the code is imputed as before, matching the
            legacy / diary-match-off behaviour).
        drop_leading_arrive_home_leg: when True AND ``counts_closure`` is True,
            SUBTRACT one from the resolved ``anzwege1`` of every plan source
            whose diary starts by ARRIVING home (``src_starts_arriving_home``,
            MiD ``W_SO1 == 2``): ``trips.expand_persons_to_trips`` drops that
            leading leg from the realised plan under the same flag (ADR-0108), so
            counting it in the seed would make the control and the plan describe
            different days again -- exactly the mismatch ``counts_closure`` exists
            to remove (controller ruling R20). Floored at 0, never applied to a
            803/804 code, and requires ``src_starts_arriving_home`` (raises
            ``KeyError`` naming it -- no silent no-op). Ignored when
            ``counts_closure`` is False, where the seed reproduces the plain
            ``anzwege1`` by contract. Default False.

            Two residual seed-vs-plan deviations remain BY DECISION and are
            recorded in ADR-0108: a person the closure EXCLUDES (NaN plan time /
            over-bound chain) still gets the +1 although no return trip is
            appended before the resample, and with ``exclude_rbw_legs`` OFF the
            last DIRECT leg (which ``src_ends_at_home`` describes) need not be
            the realised last purpose.
        keep_overnight_open_ends: when True AND ``counts_closure`` is True, a plan
            source whose open day end is KEPT (``src_keeps_open_end``, from
            ``braunschweig.popsim.overnight_open_end.attach_src_keeps_open_end``) gets
            +0 instead of +1: the trip build appends no return-home trip to it, so the
            realised day has no closing leg to count. Requires ``src_keeps_open_end``
            (raises ``KeyError`` naming it -- no silent no-op). Ignored when
            ``counts_closure`` is False. Default False (byte-identical).
        leg_repairs_active: when True AND ``counts_closure`` is True, subtract the legs the
            loader removed from the plan source's diary, net of the inserted ones
            (``src_n_legs_removed``, ``mid.leg_repairs``): ``anzwege1`` is the reported count,
            the plan follows the repaired diary. Raises ``KeyError`` without that column.
            Ignored when ``counts_closure`` is False. Default False (byte-identical).
    """
    has_source = "source_H_ID" in persons.columns and "source_P_ID" in persons.columns
    if not has_source:
        if counts_closure:
            logger.info(
                "[popsim.mid] trip_class seed: counts_closure requested but ignored -- no "
                "plan-source columns are present, so the seed is already derived from the "
                "person's own (already weekday-filtered) anzwege1.")
        logger.info(
            "[popsim.mid] trip_class seed: derived from each person's own anzwege1 "
            "(no plan-source columns present -> seed is weekday-filtered).")
        return attributes.map_trip_class(persons, rng=rng)

    # Real (non-imputed) donor persons are the only valid plan sources; a filler's source
    # points at its mirror donor, which is one of these real persons.
    real = persons[~persons["member_imputed"].astype(bool)] if "member_imputed" in persons.columns else persons
    source_anzwege1 = real.set_index([household_id, person_id])["anzwege1"]
    src_idx = pd.MultiIndex.from_arrays([persons["source_H_ID"], persons["source_P_ID"]])
    mapped = pd.Series(source_anzwege1.reindex(src_idx).to_numpy(), index=persons.index)
    n_unresolved = int(mapped.isna().sum())
    if n_unresolved:
        # Defense-in-depth (no silent fallback): a plan source MUST resolve to a real
        # donor person; a NaN means upstream donor/source corruption (mirrors the
        # weekend_plan_match A2-sweep guard). Fail loudly rather than seed a NaN class.
        raise ValueError(
            f"derive_trip_class_seed: {n_unresolved} person(s) have a plan source "
            f"(source_H_ID, source_P_ID) absent from the donor frame; cannot derive "
            "trip_class from the realised plan (upstream donor/source corruption).")

    codes = mapped.isin(NO_DIARY_CODES)
    if forbid_no_diary_sources:
        # No silent fallback (issue #365): with diary_plan_match on, the completed_donor
        # build must have already remapped every plan source its own classification calls
        # non-realisable -- a surviving one here means that remap did not run. The guard
        # must mirror that classification EXACTLY (controller ruling R18): 803 with
        # mobil != 1 is KEPT by diary_plan_match by design (REASON_KEEP_IMMOBILE, "zero
        # trips is the observed day"), so raising on it would abort a correctly behaving
        # pipeline. mobil is resolved through the plan-source keys, exactly like anzwege1.
        if "mobil" not in real.columns:
            raise KeyError(
                "derive_trip_class_seed(forbid_no_diary_sources=True) requires the MiD person "
                "column 'mobil' on the donor frame to distinguish a 803 source diary_plan_match "
                "KEEPS (mobil != 1, immobile by design) from one it promises to remap "
                f"(mobil == 1); absent from the donor frame (has {list(real.columns)}).")
        source_mobil = real.set_index([household_id, person_id])["mobil"]
        mapped_mobil = pd.Series(source_mobil.reindex(src_idx).to_numpy(), index=persons.index)
        anzwege1_not_collected, anzwege1_unknown = NO_DIARY_CODES  # 803, 804
        must_have_been_remapped = (
            (mapped == anzwege1_unknown)
            | ((mapped == anzwege1_not_collected) & (mapped_mobil == 1))
        )
        n_offending = int(must_have_been_remapped.sum())
        kept_immobile = (mapped == anzwege1_not_collected) & (mapped_mobil != 1)
        n_kept_immobile = int(kept_immobile.sum())
        # A kept-immobile source has NO diary and MiD says the person was not mobile, so
        # the plan it produces is empty: the person makes zero trips. Seeding the age-band
        # IMPUTATION of the 803 code (the policy for a person's OWN row, where the code is
        # item non-response) would make the control ask for trips the plan cannot contain
        # -- the same seed-vs-plan mismatch trip_class_seed_counts_closure exists to close.
        # Under this guard the code is therefore RESOLVED to 0 trips rather than imputed.
        # Only reachable when diary_plan_match is on (the guard's own precondition); the
        # OFF path keeps the imputation unchanged.
        mapped = mapped.where(~kept_immobile, 0)
        codes = mapped.isin(NO_DIARY_CODES)
        logger.info(
            "[popsim.mid] trip_class seed no-diary guard: %d/%d (%.2f%%) plan sources are 803 "
            "with mobil != 1 (kept immobile by diary_plan_match's design, not an error) and are "
            "seeded as 0 trips; %d/%d (%.2f%%) must have been remapped.",
            n_kept_immobile, len(persons), 100.0 * n_kept_immobile / max(len(persons), 1),
            n_offending, len(persons), 100.0 * n_offending / max(len(persons), 1))
        if n_offending:
            raise ValueError(
                f"derive_trip_class_seed: {n_offending} plan source(s) carry anzwege1 804, or 803 "
                "with mobil == 1, although diary_plan_match is on; the completed_donor build did "
                "not remap them (check the flag wiring). Sources with anzwege1 803 and mobil != 1 "
                "are kept by design and do not trigger this guard.")
    if counts_closure:
        for col in ("src_ends_at_home", "src_n_direct_legs"):
            if col not in persons.columns:
                raise KeyError(
                    f"derive_trip_class_seed(counts_closure=True) requires {col!r} from "
                    "diary_facts.attach_plan_source_facts (Task 3); absent from the person "
                    f"frame (has {list(persons.columns)}).")
        # Count the closed day: a source whose diary does not end at home gets a
        # synthetic return-home trip added by trip-chain closure, so the seed trip
        # count must include it. 803/804 codes (~codes already False for a resolved
        # count) and sources with zero direct legs never qualify.
        open_end = (~persons["src_ends_at_home"].astype(bool)) & (persons["src_n_direct_legs"] > 0) & ~codes
        n_open_end_total = int(open_end.sum())
        if keep_overnight_open_ends:
            if "src_keeps_open_end" not in persons.columns:
                raise KeyError(
                    "derive_trip_class_seed(counts_closure=True, keep_overnight_open_ends=True) "
                    "requires 'src_keeps_open_end' from overnight_open_end.attach_src_keeps_open_end; "
                    f"absent from the person frame (has {list(persons.columns)}).")
            n_null_keep = int(persons["src_keeps_open_end"].isna().sum())
            if n_null_keep:
                raise ValueError(
                    f"derive_trip_class_seed(keep_overnight_open_ends=True): column "
                    f"'src_keeps_open_end' has {n_null_keep} null value(s) in {len(persons)} rows; "
                    "a null would silently count as kept open or closed.")
            open_end = open_end & ~persons["src_keeps_open_end"].astype(bool)
            n_closed = int(open_end.sum())
            logger.info(
                "[popsim.mid] trip_class seed overnight open ends: %d open-end sources, closed "
                "(+1) %d (%.1f%%), kept open (+0) %d (%.1f%%).",
                n_open_end_total, n_closed, 100.0 * n_closed / max(n_open_end_total, 1),
                n_open_end_total - n_closed,
                100.0 * (n_open_end_total - n_closed) / max(n_open_end_total, 1))
        # Clip at 50 (controller ruling R11): attributes.map_trip_class's value_map only
        # enumerates anzwege1 0..50 (the MiD codebook's valid range), so an anzwege1==50
        # source with an open-ended diary would otherwise become 51 -- an unenumerated
        # code missing.resolve raises on. 51 would fall in the same 5+ class as 50 under
        # the class scheme (0; 1-2; 3-4; 5+), so clipping changes no classification and
        # keeps value_map the single source of truth for the valid range.
        mapped = mapped.where(~open_end, (mapped + 1).clip(upper=50))
        logger.info(
            "[popsim.mid] trip_class seed counts the closed day: %d/%d (%.1f%%) sources get "
            "+1 for the synthetic return-home trip.",
            int(open_end.sum()), len(persons), 100.0 * open_end.mean())
        if drop_leading_arrive_home_leg:
            # The realised plan also LOSES the leading "arrive home from elsewhere" leg
            # (MiD W_SO1 == 2, ADR-0108): trips.expand_persons_to_trips drops it, so the
            # seed must not count it either (controller ruling R20). Same universe rule
            # as the +1: diary non-response codes are never arithmetic operands, and the
            # count never falls below 0.
            if "src_starts_arriving_home" not in persons.columns:
                raise KeyError(
                    "derive_trip_class_seed(counts_closure=True, drop_leading_arrive_home_leg="
                    "True) requires 'src_starts_arriving_home' from "
                    "diary_facts.attach_plan_source_facts; absent from the person frame "
                    f"(has {list(persons.columns)}).")
            dropped_lead = persons["src_starts_arriving_home"].astype(bool) & ~codes
            mapped = mapped.where(~dropped_lead, (mapped - 1).clip(lower=0))
            logger.info(
                "[popsim.mid] trip_class seed subtracts the dropped leading arrive-home leg: "
                "%d/%d (%.1f%%) sources get -1.",
                int(dropped_lead.sum()), len(persons), 100.0 * dropped_lead.mean())
        if leg_repairs_active:
            if "src_n_legs_removed" not in persons.columns:
                raise KeyError(
                    "derive_trip_class_seed(counts_closure=True, leg_repairs_active=True) requires "
                    "'src_n_legs_removed' from diary_facts.attach_plan_source_facts; absent from the "
                    f"person frame (has {list(persons.columns)}).")
            removed = persons["src_n_legs_removed"].where(~codes, 0)
            mapped = (mapped - removed).where(removed != 0, mapped).clip(lower=0)
            logger.info(
                "[popsim.mid] trip_class seed follows the leg repairs: %d/%d (%.1f%%) sources get fewer trips, "
                "%d (%.1f%%) more; net change %d.", int((removed > 0).sum()), len(persons),
                100.0 * (removed > 0).mean(), int((removed < 0).sum()), 100.0 * (removed < 0).mean(),
                -int(removed.sum()))

    persons = persons.copy()
    persons["_plan_source_anzwege1"] = mapped.to_numpy()
    logger.info(
        "[popsim.mid] trip_class seed: derived from the realised weekday plan source "
        "(source anzwege1) for %d persons -- aligns the control with the SrV weekday "
        "target universe and the trips the synthetic person actually executes.",
        len(persons))
    out = attributes.map_trip_class(persons, trips_col="_plan_source_anzwege1", rng=rng)
    return out.drop(columns=["_plan_source_anzwege1"])


# Purpose -> W_ZWECK code set for each per-Kreis "participation" control (feature #224).
# Derived from the single source of truth trips.PURPOSE_BY_W_ZWECK rather than
# duplicating the code lists here: {"work": {1, 2}, "leisure": {7}, "education": {3, 11, 12}}.
# work_participation (task 4) is the first control built on this map; leisure_participation
# / education_participation (task 5) reuse the SAME derivation machinery, parametrized by
# purpose, rather than duplicating compute_has_work_trip / derive_work_participation_seed
# three times over.
PARTICIPATION_W_ZWECK: dict[str, set[int]] = {
    purpose: {code for code, p in trips.PURPOSE_BY_W_ZWECK.items() if p == purpose}
    for purpose in ("work", "leisure", "education")
}
# escort (issue #227): NOT derivable from PURPOSE_BY_W_ZWECK (which maps the escort
# codes to "other" unless the #201 escort-purpose flag rewrites the trips table), so
# the code set is declared explicitly. It is the ACTIVE escort leg ONLY -- W_ZWECK 6
# (Bringen/Holen, the escorter's own trip). W_ZWECK 13 (the PASSIVE leg: the escorted
# person's own trip, 100% minors on the raw MiD file -- see trips.ESCORT_W_ZWECK and
# the issue #256 active/passive split) is deliberately EXCLUDED: the SrV target this
# control is anchored to is built from E_ZWECK_9 == 6 ("Holen/Bringen", verified
# against SrV2023_Datenkodierung_SciUse.xlsx), which codes only the escorter's trip
# (the escorted person's SrV trip carries its own destination purpose, e.g. Kita).
# Counting 13 would put escorted minors into the MiD-side universe that the SrV
# target does not measure (the #97 universe trap).
PARTICIPATION_W_ZWECK["escort"] = {6}


def participation_w_zweck(purpose: str, *, w_zweck_10_as_leisure: bool = False) -> set:
    """The ``<purpose>`` participation W_ZWECK code set, flag-aware for leisure (issue
    #373, ADR-0111).

    Mirrors ``PARTICIPATION_W_ZWECK[purpose]`` for every purpose (``PARTICIPATION_W_ZWECK``
    stays the flag-OFF vocabulary), except ``"leisure"``: when ``w_zweck_10_as_leisure`` is
    True, the leisure code set additionally includes W_ZWECK 10 ("anderer Zweck") --
    delegated to :func:`braunschweig.popsim.trips.leisure_w_zweck_codes`, the single source
    of truth also used by ``trips.map_purpose``, so a participation seed built through this
    function always agrees with the realised plan on which W_ZWECK codes mean leisure.

    Args:
        purpose: one of ``PARTICIPATION_W_ZWECK`` (``"work"``, ``"leisure"``,
            ``"education"``, ``"escort"``).
        w_zweck_10_as_leisure: the value of the ``w_zweck_10_as_leisure`` trip-build flag
            for THIS run. Inert for every purpose except ``"leisure"``.

    Returns:
        A plain ``set`` of MiD ``W_ZWECK`` codes.

    Raises:
        ValueError: if ``purpose`` is not one of ``PARTICIPATION_W_ZWECK``.
    """
    if purpose not in PARTICIPATION_W_ZWECK:
        raise ValueError(
            f"participation_w_zweck: purpose must be one of {sorted(PARTICIPATION_W_ZWECK)}, "
            f"got {purpose!r}.")
    if purpose == "leisure":
        return set(trips.leisure_w_zweck_codes(w_zweck_10_as_leisure=w_zweck_10_as_leisure))
    return set(PARTICIPATION_W_ZWECK[purpose])


def compute_has_purpose_trip(
    persons: pd.DataFrame, wege: pd.DataFrame, purpose: str, *,
    household_id: str = "H_ID", person_id: str = "P_ID",
    trips_col: str = "anzwege1", zweck_col: str = "W_ZWECK",
    w_zweck_10_as_leisure: bool = False,
) -> pd.Series:
    """Derive the per-person ``has_<purpose>_trip`` flag (0/1, or a carried 803/804 diary
    non-response code) from each person's MiD Wege, for a ``<purpose>_participation`` seed
    (generic core behind ``compute_has_work_trip`` / the leisure / education controls,
    feature #224 task 5).

    A person has a ``purpose`` trip (flag = 1) if at least one of their Wege has
    ``zweck_col`` in ``PARTICIPATION_W_ZWECK[purpose]`` -- the ``W_ZWECK`` codes
    ``trips.PURPOSE_BY_W_ZWECK`` maps to that activity purpose; otherwise 0.

    Exception: if the person's own diary trip count (``trips_col``, default
    ``anzwege1``) is one of the 803/804 item non-response codes (trip module not
    covered -- no diary / rueckwirkende Wegeerhebung only; see
    ``attributes.map_trip_class``), the flag is UNKNOWN, not "no trip". The code is
    carried through unchanged so ``attributes.map_participation``'s
    ``missing.AttributeSpec(impute_codes=(803, 804))`` imputes it from the valid {0, 1}
    pool within the person's age band, exactly as ``trip_class`` handles the same codes.
    A diary non-response person must never be forced to 0.

    Args:
        w_zweck_10_as_leisure: the value of the ``w_zweck_10_as_leisure`` trip-build flag
            for THIS run (issue #373, ADR-0111), forwarded to
            :func:`participation_w_zweck`. Inert unless ``purpose == "leisure"``. Default
            False keeps every existing caller byte-identical.

    Returns a ``pd.Series`` indexed like ``persons`` (index preserved, not reset).

    Raises ``ValueError`` if ``purpose`` is not one of ``PARTICIPATION_W_ZWECK``.
    Raises ``KeyError`` if ``trips_col`` is absent from ``persons``, or if
    ``household_id`` / ``person_id`` / ``zweck_col`` are absent from ``wege`` (no silent
    fallback to a guessed column name).
    """
    if purpose not in PARTICIPATION_W_ZWECK:
        raise ValueError(
            f"compute_has_purpose_trip: purpose must be one of {sorted(PARTICIPATION_W_ZWECK)}, "
            f"got {purpose!r}.")
    if trips_col not in persons.columns:
        raise KeyError(
            f"compute_has_purpose_trip: source column {trips_col!r} absent from the person "
            f"frame (has {list(persons.columns)}); cannot derive has_{purpose}_trip.")
    missing_wege_cols = [c for c in (household_id, person_id, zweck_col) if c not in wege.columns]
    if missing_wege_cols:
        raise KeyError(
            f"compute_has_purpose_trip: column(s) {missing_wege_cols} absent from the Wege "
            f"frame (has {list(wege.columns)}); cannot derive has_{purpose}_trip.")

    purpose_codes = participation_w_zweck(purpose, w_zweck_10_as_leisure=w_zweck_10_as_leisure)
    purpose_wege = wege[wege[zweck_col].isin(purpose_codes)]
    purpose_person_keys = pd.MultiIndex.from_arrays(
        [purpose_wege[household_id], purpose_wege[person_id]]).unique()
    person_keys = pd.MultiIndex.from_arrays([persons[household_id], persons[person_id]])
    has_purpose_weg = person_keys.isin(purpose_person_keys)
    result = pd.Series(has_purpose_weg.astype(int), index=persons.index)

    nonresponse_mask = persons[trips_col].isin((803, 804))
    result = result.where(~nonresponse_mask, persons[trips_col])
    return result


def compute_has_work_trip(
    persons: pd.DataFrame, wege: pd.DataFrame, *,
    household_id: str = "H_ID", person_id: str = "P_ID",
    trips_col: str = "anzwege1", zweck_col: str = "W_ZWECK",
) -> pd.Series:
    """Derive the per-person ``has_work_trip`` flag (0/1, or a carried 803/804 diary
    non-response code) from each person's MiD Wege, for the ``work_participation`` seed.

    Thin wrapper over :func:`compute_has_purpose_trip` (purpose="work"); kept as a
    named entry point so existing callers/tests stay unchanged. See that function's
    docstring for the full 803/804 non-response handling.

    Returns a ``pd.Series`` indexed like ``persons`` (index preserved, not reset).

    Raises ``KeyError`` if ``trips_col`` is absent from ``persons``, or if
    ``household_id`` / ``person_id`` / ``zweck_col`` are absent from ``wege`` (no silent
    fallback to a guessed column name).
    """
    return compute_has_purpose_trip(
        persons, wege, "work",
        household_id=household_id, person_id=person_id,
        trips_col=trips_col, zweck_col=zweck_col)


def derive_participation_seed(persons, wege, purpose, *, rng, household_id="H_ID", person_id="P_ID",
                              w_zweck_10_as_leisure: bool = False):
    """Derive the ``<purpose>_participation`` control seed from each person's REALISED
    weekday plan (generic core behind ``derive_work_participation_seed`` / the leisure /
    education controls, feature #224 task 5; mirrors ``derive_trip_class_seed`` -- see
    that docstring for the full weekday-vs-realised-plan rationale, which applies
    identically here).

    A synthetic person executes the MiD plan identified by ``(source_H_ID,
    source_P_ID)``, so ``<purpose>_participation`` must be seeded from that SOURCE
    donor's ``has_<purpose>_trip`` (derived from the source's own Wege via
    ``compute_has_purpose_trip``), not the person's own Wege -- the same weekday-reporter
    mismatch ``derive_trip_class_seed`` fixes for ``anzwege1`` applies here: a weekend
    reporter's own Wege are a Saturday/Sunday diary, not the weekday plan the synthetic
    person actually realises.

    When the plan-source columns are absent (no member completion / weekend match ran),
    the seed is already weekday-filtered, so ``has_<purpose>_trip`` is derived from the
    person's own Wege directly; the path taken is logged (no silent fallback). The
    803/804 diary non-response codes are imputed within the PERSON's own ``alter_gr1``
    age band, exactly as ``derive_trip_class_seed`` does.

    Args:
        w_zweck_10_as_leisure: the value of the ``w_zweck_10_as_leisure`` trip-build flag
            for THIS run (issue #373, ADR-0111), forwarded to
            :func:`compute_has_purpose_trip`. Inert unless ``purpose == "leisure"``.
            Default False keeps every existing caller byte-identical.
    """
    name = f"{purpose}_participation"
    has_source = "source_H_ID" in persons.columns and "source_P_ID" in persons.columns
    if not has_source:
        logger.info(
            "[popsim.mid] %s seed: derived from each person's own Wege "
            "(no plan-source columns present -> seed is weekday-filtered).", name)
        persons = persons.copy()
        persons[f"has_{purpose}_trip"] = compute_has_purpose_trip(
            persons, wege, purpose, household_id=household_id, person_id=person_id,
            w_zweck_10_as_leisure=w_zweck_10_as_leisure)
        out = attributes.map_participation(persons, name, source_col=f"has_{purpose}_trip", rng=rng)
        return out.drop(columns=[f"has_{purpose}_trip"])

    # Real (non-imputed) donor persons are the only valid plan sources; a filler's source
    # points at its mirror donor, which is one of these real persons.
    real = persons[~persons["member_imputed"].astype(bool)] if "member_imputed" in persons.columns else persons
    real_has_purpose_trip = compute_has_purpose_trip(
        real, wege, purpose, household_id=household_id, person_id=person_id,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure)
    source_has_purpose_trip = pd.Series(
        real_has_purpose_trip.to_numpy(),
        index=pd.MultiIndex.from_arrays([real[household_id], real[person_id]]))
    src_idx = pd.MultiIndex.from_arrays([persons["source_H_ID"], persons["source_P_ID"]])
    mapped = pd.Series(source_has_purpose_trip.reindex(src_idx).to_numpy(), index=persons.index)
    n_unresolved = int(mapped.isna().sum())
    if n_unresolved:
        # Defense-in-depth (no silent fallback): a plan source MUST resolve to a real
        # donor person; a NaN means upstream donor/source corruption (mirrors the
        # weekend_plan_match A2-sweep guard). Fail loudly rather than seed a NaN flag.
        raise ValueError(
            f"derive_participation_seed: {n_unresolved} person(s) have a plan source "
            f"(source_H_ID, source_P_ID) absent from the donor frame; cannot derive "
            f"{name} from the realised plan (upstream donor/source corruption).")
    persons = persons.copy()
    persons[f"_plan_source_has_{purpose}_trip"] = mapped.to_numpy()
    logger.info(
        "[popsim.mid] %s seed: derived from the realised weekday plan "
        "source (source has_%s_trip) for %d persons -- aligns the control with the "
        "trips the synthetic person actually executes.",
        name, purpose, len(persons))
    out = attributes.map_participation(
        persons, name, source_col=f"_plan_source_has_{purpose}_trip", rng=rng)
    return out.drop(columns=[f"_plan_source_has_{purpose}_trip"])


def derive_work_participation_seed(persons, wege, *, rng, household_id="H_ID", person_id="P_ID"):
    """Derive the ``work_participation`` control seed from each person's REALISED
    weekday plan.

    Thin wrapper over :func:`derive_participation_seed` (purpose="work"); kept as a
    named entry point so existing callers/tests stay unchanged. See that function's
    docstring for the full weekday-vs-realised-plan rationale.
    """
    return derive_participation_seed(
        persons, wege, "work", rng=rng, household_id=household_id, person_id=person_id)


# --------------------------------------------------------------------------- #
# Participation UNIVERSE seeds (Plan B, issue #368)
#
# The <purpose>_participation family above constrains the share of ALL persons with a
# <purpose> trip. Measured on the production run, that marginal was MET while the WRONG
# persons made the trips (employed 58.4 % with a work trip vs 67.5 % in the survey,
# pensioners 7.8 % vs 1.8 %): a share over an undifferentiated universe cannot see which
# sub-population supplies it. The controls below therefore steer the JOINT distribution
# (employment status x has a work leg; education flag within an age band).
#
# Their seeds must not reproduce three defects of ``compute_has_purpose_trip``, all
# measured on the MiD 2023 B1 delivery:
#   1. it filters on ``W_ZWECK`` ONLY, so it counts rbW legs (``W_RBW == 1``,
#      "regelmaessige berufliche Wege" -- 26.4 % of all work legs) that the trip builder
#      DROPS from the plan (``trips.build_trip_table`` under ``exclude_rbw_legs``); a
#      donor with direct non-work legs plus rbW work legs was seeded "has work" and
#      realises no work trip;
#   2. it passes the 803/804 diary non-response codes THROUGH so
#      ``attributes.map_participation`` age-band imputes them; 3,283 plan sources are
#      deliberately kept immobile (``diary_plan_match`` REASON_KEEP_IMMOBILE) and were
#      thereby seeded as mobile;
#   3. its education code set is the static ``{3, 11, 12}``, while the realised plan
#      additionally maps ``W_ZWECK 13`` to education when ``escort_passive_education``
#      is on (issue #256).
# The functions below use no imputation and no code pass-through, their education code set
# follows the active escort_passive_education flag, and their rbW filter FOLLOWS the trip
# build's exclude_rbw_legs rather than being unconditional (controller ruling R8) -- the
# "seed equals the realised plan" principle the trip_class package established (ADR-0108).
# --------------------------------------------------------------------------- #

#: MiD ``W_ZWECK`` 13 = "Begleitung Erwachsener" / the PASSIVE escort leg (the escorted
#: person's own trip to their destination; 100 % minors on the raw file, see
#: ``trips.ESCORT_W_ZWECK`` and the issue #256 active/passive split). It counts as an
#: EDUCATION leg only under ``escort_passive_education``, which is exactly what
#: ``trips.map_purpose`` does to the realised plan under the same flag.
PASSIVE_ESCORT_W_ZWECK = 13


def compute_has_direct_purpose_leg(
    persons: pd.DataFrame, wege: pd.DataFrame, purpose_codes, *,
    exclude_rbw_legs: bool,
    household_id: str = "H_ID", person_id: str = "P_ID",
    zweck_col: str = "W_ZWECK", rbw_col: str = "W_RBW",
) -> pd.Series:
    """Per-person 0/1 flag: does the person have at least one leg the PLAN will contain
    whose ``zweck_col`` is in ``purpose_codes``?

    No 803/804 pass-through and no imputation, unlike :func:`compute_has_purpose_trip`:
    the seed must equal the REALISED plan, and a plan source without a diary carries no
    legs, so it is 0 by construction (Plan B, issue #368).

    Args:
        exclude_rbw_legs: mirrors the trip build's flag of the same name (controller
            ruling R8). When True, only DIRECTLY recorded legs count (``rbw_col == 0``),
            because ``trips.expand_persons_to_trips`` then drops the rbW
            ("regelmaessige berufliche Wege") summary legs from the plan. When False the
            rbW filter does not run AT ALL, because the plan then CONTAINS those legs --
            filtering them out of the seed would say "no work" about a plan that makes a
            work trip, the same seed-vs-plan divergence this package exists to remove and
            the mirror image of ``derive_trip_class_seed``'s ruling R20. Keyword-only
            with NO default on purpose: a caller that silently picked the wrong
            convention would produce a plausible-looking but wrong seed.

    Returns a ``pd.Series`` of ``int`` indexed like ``persons`` (index preserved).

    Raises ``KeyError`` if any of ``household_id`` / ``person_id`` / ``zweck_col`` is
    absent from ``wege``, or ``rbw_col`` when ``exclude_rbw_legs`` is True (no silent
    fallback to a guessed column name; ``rbw_col`` is not required when the filter is off,
    since it is then never read).
    """
    required = [household_id, person_id, zweck_col] + ([rbw_col] if exclude_rbw_legs else [])
    missing = [c for c in required if c not in wege.columns]
    if missing:
        raise KeyError(
            f"compute_has_direct_purpose_leg: column(s) {missing} absent from the Wege frame "
            f"(has {list(wege.columns)}); cannot derive the direct-leg flag.")
    counted = wege[wege[zweck_col].isin(set(purpose_codes))]
    if exclude_rbw_legs:
        # A non-numeric / missing rbW code is read as a DIRECT leg (0), the same reading
        # trips.expand_persons_to_trips applies; the coercion is explicit so a
        # string-typed column cannot silently exclude every leg.
        rbw = pd.to_numeric(counted[rbw_col], errors="coerce").fillna(0)
        counted = counted[rbw == 0]
    keys = pd.MultiIndex.from_arrays([counted[household_id], counted[person_id]]).unique()
    person_keys = pd.MultiIndex.from_arrays([persons[household_id], persons[person_id]])
    return pd.Series(person_keys.isin(keys).astype(int), index=persons.index)


def map_category_from_plan_source(persons: pd.DataFrame, real_category: pd.Series, *,
                                  household_id: str, person_id: str, name: str) -> pd.Series:
    """Map a value (a flag or a class label) indexed by ``(household_id, person_id)`` of REAL
    donor persons onto every person via that person's PLAN SOURCE; the values keep their type.

    A synthetic person executes the MiD plan identified by ``(source_H_ID, source_P_ID)``,
    so a participation seed must describe the SOURCE's diary, not the person's own -- the
    same weekday-vs-realised-plan argument :func:`derive_trip_class_seed` documents in
    full. When the plan-source columns are absent (no member completion / weekend match
    ran) the person's own key is used, and the seed is already weekday-filtered.

    WHICH key was used is LOGGED at info level (controller ruling R10), in the same shape
    :func:`derive_participation_seed` already logs the same choice. Without that line the
    own-key branch is silent, and it is the branch that can go wrong invisibly: a caller
    that builds the donor frame itself with mismatched id dtypes (int64 ids read back from
    a CSV against a string-keyed donor frame) gets an EMPTY join, every flag 0, and no
    error at all -- because with no ``source_*`` columns the own-key choice is itself
    legitimate, so there is no unresolved source to raise on. The log line is what makes
    that visible.

    Raises ``ValueError`` when any plan source does not resolve to a row of ``real_flag``
    (upstream donor/source corruption; mirrors :func:`derive_participation_seed`). There
    is deliberately NO fallback: seeding an unresolved source from a default would hide a
    broken donor join behind a plausible-looking control.
    """
    if "source_H_ID" in persons.columns and "source_P_ID" in persons.columns:
        idx = pd.MultiIndex.from_arrays([persons["source_H_ID"], persons["source_P_ID"]])
        logger.info(
            "[popsim.mid] %s seed: derived from the realised plan source "
            "(source_H_ID, source_P_ID) for %d persons.", name, len(persons))
    else:
        idx = pd.MultiIndex.from_arrays([persons[household_id], persons[person_id]])
        logger.info(
            "[popsim.mid] %s seed: derived from each person's own key (%s, %s) for %d "
            "persons (no plan-source columns present -> seed is weekday-filtered).",
            name, household_id, person_id, len(persons))
    mapped = pd.Series(real_category.reindex(idx).to_numpy(), index=persons.index)
    n_unresolved = int(mapped.isna().sum())
    if n_unresolved:
        raise ValueError(
            f"{name}: {n_unresolved} person(s) have a plan source (source_H_ID, source_P_ID) "
            "absent from the donor frame; cannot derive the seed from the realised plan.")
    return mapped


def map_flag_from_plan_source(persons: pd.DataFrame, real_flag: pd.Series, *,
                              household_id: str, person_id: str, name: str) -> pd.Series:
    """:func:`map_category_from_plan_source` for a 0/1 flag: the mapped values cast to ``int``.

    The integer cast is this function's contract for its callers (the participation-universe
    flags); a class label (``work_time_class``) goes through
    :func:`map_category_from_plan_source` instead, because the cast raises on a string.
    """
    return map_category_from_plan_source(
        persons, real_flag, household_id=household_id, person_id=person_id, name=name).astype(int)


def _real_persons(persons: pd.DataFrame) -> pd.DataFrame:
    """The REAL (non mirror-imputed) donor persons -- the only valid plan sources.

    A member-completion filler's ``(source_H_ID, source_P_ID)`` points at its mirror
    donor, which is one of these real persons; restricting the flag frame to them keeps
    the plan-source index unique (:func:`derive_trip_class_seed` restricts the same way).
    """
    return persons[~persons["member_imputed"].astype(bool)] if "member_imputed" in persons.columns else persons


# --------------------------------------------------------------------------- #
# Kept immobile diaries: leisure and escort flags must agree with zero trips
#
# ``diary_plan_match`` KEEPS a donor whose diary is 803 ("Person ohne Wegeerfassung") with
# ``mobil != 1``: the person did not travel, "zero trips is the observed day", and the plan
# built from that source is empty. ``derive_trip_class_seed`` therefore seeds such a source as
# zero trips. ``derive_participation_seed`` does not: it carries the 803 code through
# ``compute_has_purpose_trip`` and ``attributes.map_participation`` IMPUTES it from the age
# band (the policy for item non-response). The leisure and escort controls then ask for a trip
# that the empty plan cannot contain. The correction below clears exactly those flags after
# all random draws, so the random stream of every other flag stays as it was.
# --------------------------------------------------------------------------- #

#: Participation columns the kept-immobile correction clears (a flag is only touched when its
#: column is present, i.e. when its control is active). The work and education flags are not
#: part of this correction.
IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS = ("leisure_participation", "escort_participation")

#: ``DataFrame.attrs`` key under which :func:`correct_immobile_participation` leaves its counts on
#: the returned persons frame; the seed loaders carry them to the PopulationSim stage report.
IMMOBILE_PARTICIPATION_COUNTS_ATTR = "immobile_participation_counts"


def _plan_source_keys(
        persons: pd.DataFrame, *, household_id: str, person_id: str) -> tuple[pd.DataFrame, pd.MultiIndex]:
    """Return ``(donors, keys)``: the donor frame a person's plan source is read from, and each
    person's key into it.

    With ``source_H_ID`` / ``source_P_ID`` the donors are the REAL (non mirror-imputed)
    persons and the key is the plan source, exactly as :func:`derive_participation_seed`
    resolves it; without them the person's own key is used. A half-present source key is
    upstream corruption and raises.
    """
    has_h, has_p = "source_H_ID" in persons.columns, "source_P_ID" in persons.columns
    if has_h != has_p:
        raise ValueError(
            "immobile participation: exactly one of source_H_ID / source_P_ID is present; "
            "the plan source key is incomplete (upstream donor/source corruption).")
    if has_h:
        donors = _real_persons(persons)
        keys = pd.MultiIndex.from_arrays([persons["source_H_ID"], persons["source_P_ID"]])
    else:
        donors = persons
        keys = pd.MultiIndex.from_arrays([persons[household_id], persons[person_id]])
    donor_keys = pd.MultiIndex.from_arrays([donors[household_id], donors[person_id]])
    if not donor_keys.is_unique:
        raise ValueError(
            "immobile participation: the donor persons do not have unique "
            f"({household_id}, {person_id}) keys; the plan source cannot be resolved.")
    return donors.set_axis(donor_keys), keys


def _map_donor_flag(
        donor_flag: pd.Series, keys: pd.MultiIndex, persons: pd.DataFrame, *, what: str) -> pd.Series:
    """Map a boolean per-donor Series onto every person through ``keys``; raise on a miss."""
    mapped = donor_flag.reindex(keys)
    n_unresolved = int(mapped.isna().sum())
    if n_unresolved:
        raise ValueError(
            f"immobile participation ({what}): {n_unresolved} person(s) have a plan source "
            "absent from the donor frame (upstream donor/source corruption).")
    return pd.Series(mapped.to_numpy(dtype=bool), index=persons.index)


def _donor_is_kept_immobile(donors: pd.DataFrame) -> pd.Series:
    """Per donor: ``anzwege1 == 803`` and ``mobil != 1`` (a missing ``mobil`` is not 1)."""
    return (donors["anzwege1"] == NO_DIARY_CODES[0]) & (donors["mobil"] != 1)


def kept_immobile_sources(
        persons: pd.DataFrame, *, household_id: str = "H_ID", person_id: str = "P_ID") -> pd.Series:
    """Boolean Series (indexed like ``persons``): the person's plan source is a KEPT immobile
    diary, i.e. ``anzwege1 == 803`` with ``mobil != 1`` on the assigned real donor.

    The class mirrors ``diary_plan_match`` (``REASON_KEEP_IMMOBILE``) and the no-diary guard of
    :func:`derive_trip_class_seed` (with ``diary_plan_match`` on) exactly, including that a
    missing ``mobil`` is NOT ``1``. The class does not depend on ``diary_plan_match``: with it off
    the plan of such a source is just as empty, while ``trip_class`` keeps imputing the 803 code
    (its own, older policy, unchanged here). It is read from the plan SOURCE, never from the person's own row, because a recipient whose
    own diary has trips executes the donor's empty plan. A holiday diary is not treated
    specially: with holiday exclusion on, the plan match has already remapped it, and without
    it the person is just as immobile.

    Raises ``KeyError`` when ``anzwege1`` or ``mobil`` is absent and ``ValueError`` when a plan
    source does not resolve to a donor (no fallback).
    """
    for column in ("anzwege1", "mobil"):
        if column not in persons.columns:
            raise KeyError(
                f"kept_immobile_sources: column {column!r} absent from the persons frame "
                f"(has {list(persons.columns)}); the kept-immobile class cannot be determined. "
                "Provide the MiD column or set braunschweig.population.popsim."
                "consistent_immobile_participation to false.")
    donors, keys = _plan_source_keys(persons, household_id=household_id, person_id=person_id)
    return _map_donor_flag(_donor_is_kept_immobile(donors), keys, persons, what="kept immobile")


def count_participation_on_zero_trip_days(
        persons: pd.DataFrame, wege: pd.DataFrame, *, household_id: str = "H_ID",
        person_id: str = "P_ID") -> dict[str, int]:
    """Count positive leisure / escort flags on person-days whose plan source has NO leg.

    A zero-trip person-day is a plan source without any row in ``wege`` that is not an
    unresolved diary code (804, or 803 with ``mobil == 1``; those are item non-response and
    their flags are imputed on purpose). The flags are derived from the same ``wege`` table,
    so a positive flag on such a day can only come from the imputation of a kept immobile 803,
    which is the contradiction this module corrects. Independent of the kept-immobile
    classification, so it also catches a class that is too narrow.

    Returns ``{column: number of persons with the flag == 1}`` for the participation columns
    of :data:`IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS` present in ``persons`` (empty when none).
    """
    columns = [c for c in IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS if c in persons.columns]
    if not columns:
        return {}
    for column in ("anzwege1", "mobil"):
        if column not in persons.columns:
            raise KeyError(
                f"count_participation_on_zero_trip_days: column {column!r} absent from the "
                f"persons frame (has {list(persons.columns)}).")
    donors, keys = _plan_source_keys(persons, household_id=household_id, person_id=person_id)
    leg_keys = pd.MultiIndex.from_arrays([wege[household_id], wege[person_id]]).unique()
    no_legs = _map_donor_flag(
        pd.Series(~donors.index.isin(leg_keys), index=donors.index), keys, persons, what="legs")
    unresolved = (donors["anzwege1"] == NO_DIARY_CODES[1]) | (
        (donors["anzwege1"] == NO_DIARY_CODES[0]) & (donors["mobil"] == 1))
    source_unresolved = _map_donor_flag(unresolved, keys, persons, what="unresolved code")
    zero_trip = no_legs & ~source_unresolved
    return {c: int((zero_trip & persons[c].eq(1)).sum()) for c in columns}


def correct_immobile_participation(
        persons: pd.DataFrame, wege: pd.DataFrame, *, enabled: bool, household_id: str = "H_ID",
        person_id: str = "P_ID") -> pd.DataFrame:
    """Clear the imputed leisure / escort flags of persons whose plan source is a kept immobile
    diary (see the section comment above), AFTER all participation draws.

    Only ``IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS`` present in ``persons`` are touched, only on
    the kept-immobile rows, and only 1 -> 0; every random draw has already happened, so the
    stream of every other flag is unchanged. Returns a new frame (the input is not mutated);
    with ``enabled`` False, or without a corrected column, the input object itself is returned
    and the state is logged ("disabled" is visible, not silent, and it is not a fallback).

    Logs the number of kept immobile persons with their rate, and the positive flags before and
    after (count and rate of the kept persons). The same counts (``n_persons``, ``n_kept``,
    ``positives_before``, ``positives_after`` per flag, ``positives_on_zero_trip_days_after``) are
    left on ``out.attrs[IMMOBILE_PARTICIPATION_COUNTS_ATTR]`` for the stage report. Raises ``ValueError`` when a kept immobile
    source has any leg in ``wege`` (the class and the Wege table disagree: corrupt input, never
    patched over) and when, after the correction, a positive flag remains on a zero-trip
    person-day (:func:`count_participation_on_zero_trip_days`).
    """
    fields = [c for c in IMMOBILE_CORRECTED_PARTICIPATION_COLUMNS if c in persons.columns]
    if not enabled:
        logger.info(
            "[popsim.mid] immobile participation correction: DISABLED "
            "(consistent_immobile_participation=false); the leisure/escort flags of kept immobile "
            "diaries keep their age-band imputation.")
        return persons
    if not fields:
        logger.info(
            "[popsim.mid] immobile participation correction: no leisure/escort participation "
            "column in the seed (controls inactive); nothing to correct.")
        return persons
    kept = kept_immobile_sources(persons, household_id=household_id, person_id=person_id)
    donors, _ = _plan_source_keys(persons, household_id=household_id, person_id=person_id)
    leg_keys = pd.MultiIndex.from_arrays([wege[household_id], wege[person_id]]).unique()
    n_with_legs = int((_donor_is_kept_immobile(donors) & donors.index.isin(leg_keys)).sum())
    if n_with_legs:
        raise ValueError(
            f"correct_immobile_participation: {n_with_legs} kept immobile donor(s) (anzwege1 803, "
            "mobil != 1) have physical trips in the Wege table; the diary class and the Wege "
            "disagree, so the flags cannot be aligned with 'zero trips' (check the MiD input).")
    n_kept, n_all = int(kept.sum()), len(persons)
    before = persons.loc[kept, fields].eq(1).sum()
    out = persons.copy()
    out.loc[kept, fields] = 0
    after = out.loc[kept, fields].eq(1).sum()
    logger.info(
        "[popsim.mid] immobile participation correction: %d/%d persons (%.2f%%) have a kept "
        "immobile plan source; positive flags among them before -> after: %s",
        n_kept, n_all, 100.0 * n_kept / max(n_all, 1),
        ", ".join(
            f"{c} {int(before[c])} ({100.0 * before[c] / max(n_kept, 1):.2f}%) -> "
            f"{int(after[c])} ({100.0 * after[c] / max(n_kept, 1):.2f}%)" for c in fields))
    remaining = count_participation_on_zero_trip_days(
        out, wege, household_id=household_id, person_id=person_id)
    out.attrs[IMMOBILE_PARTICIPATION_COUNTS_ATTR] = {
        "n_persons": n_all, "n_kept": n_kept,
        "positives_before": {c: int(before[c]) for c in fields},
        "positives_after": {c: int(after[c]) for c in fields},
        "positives_on_zero_trip_days_after": remaining}
    if any(remaining.values()):
        raise ValueError(
            f"correct_immobile_participation: positive participation flags remain on zero-trip "
            f"person-days after the correction {remaining}; the kept-immobile class is too narrow.")
    return out


def _plan_source_flag(persons, wege, purpose_codes, *, exclude_rbw_legs, household_id,
                      person_id, name):
    """:func:`compute_has_direct_purpose_leg` over the real donor persons, mapped onto
    every person via its plan source."""
    real = _real_persons(persons)
    real_flag = compute_has_direct_purpose_leg(
        real, wege, purpose_codes, exclude_rbw_legs=exclude_rbw_legs,
        household_id=household_id, person_id=person_id)
    real_flag.index = pd.MultiIndex.from_arrays([real[household_id], real[person_id]])
    return map_flag_from_plan_source(
        persons, real_flag, household_id=household_id, person_id=person_id, name=name)


def derive_work_by_employment_seed(persons, wege, *, exclude_rbw_legs,
                                   household_id="H_ID", person_id="P_ID"):
    """Derive the ``work_by_employment`` seed column: the four MECE labels of
    ``kreis_attribute_control.WORK_BY_EMPLOYMENT_CATEGORIES``.

    label = (``employment_status`` in ``attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES``)
    x (the realised plan source has a work leg the plan will contain,
    ``PARTICIPATION_W_ZWECK["work"]``).

    ``exclude_rbw_legs`` is forwarded verbatim to
    :func:`compute_has_direct_purpose_leg` (controller ruling R8) and is keyword-only
    with no default for the same reason.

    Requires the ``employment_status`` column, which ``attributes.map_employment_status``
    derives earlier in ``seed_loading``; raises ``KeyError`` naming it rather than
    deriving it a second time (a second resolve of the P_BKAT code-9 item non-response
    would be an independent rng draw -- the defect ADR-0087 removed for the PT ticket
    group).

    Logs the label distribution as counts AND rates over the control's own 14+ universe
    (``WORK_BY_EMPLOYMENT_MIN_AGE_YEARS``), so a seed that cannot reach the target margin
    is visible in the run log before PopulationSim ever sees it.

    Returns the persons frame with the added string column (MUST be reassigned).
    Mutates: nothing in place.
    """
    if "employment_status" not in persons.columns:
        raise KeyError(
            "derive_work_by_employment_seed: 'employment_status' absent from the persons frame; "
            "attributes.map_employment_status must run BEFORE this derivation (seed_loading order).")
    work = _plan_source_flag(
        persons, wege, PARTICIPATION_W_ZWECK["work"], exclude_rbw_legs=exclude_rbw_legs,
        household_id=household_id, person_id=person_id, name="work_by_employment").to_numpy() == 1
    employed = persons["employment_status"].isin(attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES).to_numpy()
    label = np.where(employed,
                     np.where(work, "employed_work", "employed_nowork"),
                     np.where(work, "nonemployed_work", "nonemployed_nowork"))
    out = persons.copy()
    out["work_by_employment"] = label
    # Report over the CONTROL's universe (14+), not over all persons: the target margin is
    # reported over that base, so a distribution over everybody would not be comparable.
    if "HP_ALTER" in out.columns:
        universe = pd.to_numeric(out["HP_ALTER"], errors="coerce") >= WORK_BY_EMPLOYMENT_MIN_AGE_YEARS
    else:
        universe = pd.Series(True, index=out.index)
    counts = out.loc[universe, "work_by_employment"].value_counts().reindex(
        WORK_BY_EMPLOYMENT_CATEGORIES, fill_value=0)
    n = int(universe.sum())
    logger.info(
        "[popsim.mid] work_by_employment seed over %d persons aged %d+ (%s, no imputation): %s",
        n, WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
        "direct legs only" if exclude_rbw_legs else "all legs incl. rbW",
        {k: f"{int(v)} ({v / max(n, 1):.1%})" for k, v in counts.items()})
    return out


def derive_own_work_by_status_seed(
    persons: pd.DataFrame, wege: pd.DataFrame, *, exclude_rbw_legs: bool,
    household_id: str = "H_ID", person_id: str = "P_ID", main_weekday_split: dict | bool = False,
) -> pd.DataFrame:
    """Classify own-workplace arrivals using recipient status and the realised diary.

    The status and broad work seed must already be resolved. Each full-time,
    part-time, marginally employed or apprentice recipient with a retained
    own-workplace leg contributes their status-specific label. Marginal workers
    also distinguish Tue-Thu from Mon/Fri, including those without a visit.
    With ``main_weekday_split`` (#419 rule b, the weekday variant of the entry) full-time
    and part-time recipients do the same (``full_time_core_own`` ... ``part_time_edge_other``);
    given as a ``{status: stem}`` mapping (``own_work_weekday_split_stems``) it splits exactly those
    statuses, apprentices included in the apprentice extension.
    The returned frame preserves the input index and row order.
    """
    required = {"employment_status", "work_by_employment"}
    if missing := required - set(persons.columns):
        raise KeyError(f"own_work_by_status: missing prerequisite seed columns {sorted(missing)}.")

    source_keys = {"source_H_ID", "source_P_ID"}
    present_source_keys = source_keys & set(persons.columns)
    if present_source_keys and present_source_keys != source_keys:
        raise ValueError("own_work_by_status: incomplete plan source key; both source columns are required.")

    own = _plan_source_flag(
        persons, wege, {trips.OWN_WORKPLACE_W_ZWECK}, exclude_rbw_legs=exclude_rbw_legs,
        household_id=household_id, person_id=person_id, name="own_work_by_status",
    ).to_numpy() == 1
    own_labels = persons["employment_status"].map(OWN_WORK_LABEL_BY_STATUS)
    has_own_label = own & own_labels.notna().to_numpy()
    inconsistent = has_own_label & ~persons["work_by_employment"].isin(["employed_work"]).to_numpy()
    if inconsistent.any():
        raise ValueError(
            f"own_work_by_status: {int(inconsistent.sum())} own-workplace seed label(s) "
            "lack the matching employed_work label in work_by_employment."
        )

    labels = np.where(has_own_label, own_labels, "other").astype(object)
    stems = {"geringfuegig": "marginal"}
    if main_weekday_split:
        # True: the two main statuses; a mapping: exactly its statuses (the apprentice extension).
        stems.update(OWN_WORK_MAIN_WEEKDAY_STEMS if main_weekday_split is True else main_weekday_split)
    split = persons["employment_status"].isin(list(stems))
    if split.any():
        # A weekend or imputed recipient can use another person's weekday plan.
        real = _real_persons(persons)[[household_id, person_id, "kernwo"]].set_index([household_id, person_id])
        day = map_category_from_plan_source(
            persons.loc[split], real["kernwo"], household_id=household_id,
            person_id=person_id, name="own_work_by_status kernwo")
        if not day.isin([1, 2, 3]).all():
            raise ValueError("own_work_by_status: weekday-split plan source requires weekday kernwo 1-3")
        stem = persons.loc[split, "employment_status"].map(stems).to_numpy(dtype=object)
        visits = own[split.to_numpy()]
        week = np.where(day.eq(2).to_numpy(), "_core_", "_edge_")
        labels[split.to_numpy()] = stem + week + np.where(visits, "own", "other")
    return persons.assign(own_work_by_status=labels)


#: Upper bound on the share of the real donors' stays at the own workplace that give no class
#: because they are censored (a later leg missing, unreadable or dropped by the trip build) or have
#: an unreadable time (issue #709, ADR-0219). A share above it means the MiD time or leg columns
#: are not what the classifier expects (a format change, a wrong leg universe), not a property of
#: the diaries: the seed derivation then raises. ASSUMPTION: a parameter set here, not a measured
#: value; the warning bound below flags a rate worth reading in the run log.
WORK_TIME_CLASS_MAX_UNCLASSIFIED_STAY_SHARE = 0.25
WORK_TIME_CLASS_WARN_UNCLASSIFIED_STAY_SHARE = 0.05

#: ``DataFrame.attrs`` key under which :func:`derive_work_time_class_seed` hands its counts (real
#: donors without a classified stay at the own workplace, unclassified stays) to the seed
#: loaders, which carry them out to the PopulationSim stage report (``popsim.stage``).
WORK_TIME_CLASS_SEED_COUNTS_ATTR = "work_time_class_seed_counts"


def _classes_censored_by_imputed_times(marked, *, household_id, person_id, n_real_donors,
                                       mid_day_placement=None) -> dict:
    """Counts of the real donors with a leg that carries ``time_imputed`` (``trips.mark_time_imputed_legs``: the trip
    build imputes a time of it), of those among them whose legs read as reported would give any class
    (``other`` included), and of those whose early, late or evening class as read is lost to the marker (their
    class with the marker differs; in practice the persons whose whole chain stage A rewrites, since a leg it only
    fills is unreadable in the diary already), by that class and as a share of ``n_real_donors``.
    Logged; the seed loaders carry them to the stage report, where
    ``braunschweig.popsim.stage`` checks the share against its warn bound (ADR-0219 decision 2, "Known limit
    (imputed times)"). The subset is read without logging its stays and classes: their denominators are not the
    seed's."""
    keys = [household_id, person_id]
    flagged = marked.loc[marked[trips.TIME_IMPUTED_COLUMN].astype(bool), keys].drop_duplicates()
    n_rewritten = len(flagged)
    as_read = pd.DataFrame(columns=keys + ["work_time_class", "class_with_marker"])
    if n_rewritten:
        subset = marked.merge(flagged, on=keys, how="inner")

        def classes(legs):
            return work_time_classes.classify_persons(
                work_time_classes.stays_from_mid_legs(legs, household_col=household_id, person_col=person_id,
                                                      log=False, mid_day_placement=mid_day_placement),
                keys, log=False)[keys + ["work_time_class"]]

        with_marker = classes(subset).rename(columns={"work_time_class": "class_with_marker"})
        as_read = classes(subset.assign(**{trips.TIME_IMPUTED_COLUMN: False})).merge(with_marker, on=keys,
                                                                                     how="left")
        # A donor absent from the classified frame is 'other' (the classifier's documented rule).
        as_read["class_with_marker"] = as_read["class_with_marker"].fillna("other")
    lost = as_read[as_read["work_time_class"] != as_read["class_with_marker"]]
    by_class = {name: int((lost["work_time_class"] == name).sum()) for name in work_time_classes.SHIFT_CLASSES}
    n_lost = sum(by_class.values())
    share_lost = n_lost / n_real_donors if n_real_donors else 0.0
    logger.info("[popsim.mid] work_time_class seed: %d real donors have a kept leg with a time the trip build "
                "imputes, so that leg is unreadable here (time_imputed); %d of them would have a class from their "
                "legs read as reported (other included); %d/%d real donors (%.1f%%) lose an early, late or evening "
                "class to the marker (their whole chain is rewritten): %s",
                n_rewritten, len(as_read), n_lost, n_real_donors, 100.0 * share_lost, by_class)
    return {"n_real_donors_with_imputed_time": n_rewritten,
            "n_real_donors_with_imputed_time_and_reported_class": int(len(as_read)),
            "n_real_donors_class_censored_by_imputed_time": n_lost,
            "share_real_donors_class_censored_by_imputed_time": share_lost,
            "class_censored_by_imputed_time": by_class}


def derive_work_time_class_seed(persons, wege, *, exclude_rbw_legs, drop_leading_arrive_home_leg,
                                household_id="H_ID", person_id="P_ID",
                                max_unclassified_stay_share=WORK_TIME_CLASS_MAX_UNCLASSIFIED_STAY_SHARE,
                                time_imputation_mode=None, mid_day_placement=None):
    """Derive the ``work_time_class`` seed column (issue #709, shift days, ADR-0219): one of
    ``kreis_attribute_control.WORK_TIME_CLASS_CATEGORIES`` per person.

    For every REAL donor person (:func:`_real_persons`) the class of
    :func:`braunschweig.calibration.work_time_classes.classify_persons` on the stays at the own
    workplace (MiD ``W_ZWECK`` 1) of the legs the trip build keeps
    (:func:`braunschweig.popsim.trips.legs_kept_by_the_trip_build` with the trip build's
    ``exclude_rbw_legs`` and ``drop_leading_arrive_home_leg``, keyword-only with no default for the
    reason :func:`compute_has_direct_purpose_leg` gives). ``followed_by_dropped_leg`` is set on
    the RAW legs before that filter (:func:`braunschweig.popsim.trips.mark_dropped_followers`, the
    same marker the trip build writes onto the trip table), so a stay
    whose closing leg (the immediate raw successor) the trip build dropped is censored, neither
    read as an open evening day nor closed by a later kept leg. ``time_imputed`` is set on every kept
    leg the trip build imputes a time of (:func:`braunschweig.popsim.trips.mark_time_imputed_legs`, the predicate
    by which the trip build marks its imputed trips: the unreadable legs of a chain whose readable times it keeps,
    every leg of a chain it rewrites whole; ``time_imputation_mode`` is the trip build's stage-A mode, config key
    ``braunschweig.population.popsim.time_imputation_mode``, ``None`` = ``keep_readable``), so those legs are
    unreadable here as the imputed times are on the reporting day; the donors this censors are counted and logged.
    ``mid_day_placement`` (config key ``braunschweig.population.popsim.mid_day_placement``, ``None`` =
    ``next_day_flag``) is the trip build's day placement: the stays read the clocks it places and repairs, and the
    stays of a donor whose placed times stay inconsistent are censored
    (:func:`braunschweig.calibration.work_time_classes.stays_from_mid_legs`).
    A real
    donor without a classified stay at the own workplace (no trip there, or only censored or
    unreadable stays) is ``other`` (the classifier's documented rule, not
    an imputation). The class is mapped onto every person through the plan source by
    :func:`map_category_from_plan_source`; an unresolved plan source raises.

    Needs the Wege columns of :func:`work_time_classes.stays_from_mid_legs` (``W_ID, W_ZWECK,
    W_SZS, W_SZM, W_AZS, W_AZM, W_FOLGETAG``) plus the trip build's own (``W_RBW`` /
    ``W_SO1`` when the respective rule is on); a missing one raises. ``wegmin_imp1`` (the own leg
    duration stage A fills an unreadable time from) is read when present; without it every donor with an
    unreadable leg is marked whole, with a warning (``trips.mark_time_imputed_legs``).

    Fallback transparency: the stays at the own workplace that give no class (censored or an
    unreadable time) are logged as a rate over all such stays of the real donors; above
    ``WORK_TIME_CLASS_WARN_UNCLASSIFIED_STAY_SHARE`` it warns, above
    ``max_unclassified_stay_share`` it raises. Two more raises keep the "everybody is other" failure
    from passing silently: no stay at the own workplace considered at all (an id or dtype mismatch
    between persons and Wege gives that, and the rates above would read 0 %), and no real donor of
    the control's universe in early, late or evening. The label distribution is logged as counts and
    rates over the control's 14+ universe (``WORK_BY_EMPLOYMENT_MIN_AGE_YEARS``).

    The same two rates, as numerators and denominators, and the counts of the imputed-time marker
    (``n_real_donors_with_imputed_time``, ``n_real_donors_with_imputed_time_and_reported_class``,
    ``n_real_donors_class_censored_by_imputed_time`` with its share of the real donors and its split by
    class; :func:`_classes_censored_by_imputed_times`) are attached to the returned frame as
    ``out.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR]``; both seed loaders carry them to their
    returned persons frame, and the PopulationSim stage writes them into its report file.

    Returns the persons frame with the added string column (MUST be reassigned).
    Mutates: nothing in place.
    """
    real = _real_persons(persons)
    real_keys = pd.MultiIndex.from_arrays([real[household_id], real[person_id]])
    wege_keys = pd.MultiIndex.from_arrays([wege[household_id], wege[person_id]])
    raw_legs = wege[wege_keys.isin(real_keys)]
    kept_legs = trips.legs_kept_by_the_trip_build(
        raw_legs, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        household_col=household_id, person_col=person_id)
    marked = trips.mark_dropped_followers(
        raw_legs, kept_legs, household_col=household_id, person_col=person_id)
    # The trip build imputes the unreadable times of a chain (keeping its readable ones, or rewriting it whole
    # where they cannot hold the imputed legs); a leg with an imputed time is unreadable here too.
    marked = trips.mark_time_imputed_legs(marked, household_col=household_id, person_col=person_id,
                                          time_imputation_mode=time_imputation_mode)
    # The own duration the trip build corroborates a same-day swap with (ADR-0220), so the stays repair the same way.
    if "wegmin_imp1" in marked.columns:
        from braunschweig.popsim.mid_day_placement import OWN_DURATION_SECONDS_COLUMN
        from braunschweig.popsim.time_imputation import valid_wegmin_minutes
        wegmin = marked["wegmin_imp1"].astype(float)
        marked = marked.assign(**{OWN_DURATION_SECONDS_COLUMN: (wegmin * 60.0).where(valid_wegmin_minutes(wegmin))})
    # The stays read the same repaired clocks as the trip build under its day placement (config key
    # braunschweig.population.popsim.mid_day_placement, ADR-0220; None = next_day_flag).
    stays = work_time_classes.stays_from_mid_legs(
        marked, household_col=household_id, person_col=person_id, mid_day_placement=mid_day_placement)
    rewrite_counts = _classes_censored_by_imputed_times(marked, household_id=household_id, person_id=person_id,
                                                        n_real_donors=len(real), mid_day_placement=mid_day_placement)
    n_considered = int(stays.attrs["n_stays_considered"])
    if n_considered == 0:
        # Without any stay every donor would be 'other' and both rates below would read 0 %.
        raise ValueError(
            f"derive_work_time_class_seed: no stay at the own workplace among the legs of the "
            f"{len(real)} real donors ({len(raw_legs)} of {len(wege)} Wege rows matched their "
            f"({household_id}, {person_id})); the id columns or their dtype differ between persons "
            "and Wege, or the Wege table has no purpose-1 leg.")
    n_unclassified = int(stays.attrs["n_censored"]) + int(stays.attrs["n_invalid_times"])
    unclassified_share = n_unclassified / n_considered if n_considered else 0.0
    rate = (f"{n_unclassified}/{n_considered} ({unclassified_share:.1%}): censored "
            f"{stays.attrs['n_censored']}, unreadable time {stays.attrs['n_invalid_times']}")
    if unclassified_share > max_unclassified_stay_share:
        raise ValueError(
            f"derive_work_time_class_seed: {rate} stays at the own workplace give no class, above "
            f"the bound {max_unclassified_stay_share:.0%}; the MiD time or leg columns are not "
            "what braunschweig.calibration.work_time_classes expects.")
    log = (logger.warning if unclassified_share > WORK_TIME_CLASS_WARN_UNCLASSIFIED_STAY_SHARE
           else logger.info)
    log("[popsim.mid] work_time_class seed: stays at the own workplace without a class %s", rate)

    classes = work_time_classes.classify_persons(stays, [household_id, person_id])
    by_person = classes.set_index([household_id, person_id])["work_time_class"]
    real_category = pd.Series(by_person.reindex(real_keys).to_numpy(), index=real_keys)
    n_without_classified_stay = int(real_category.isna().sum())
    real_category = real_category.fillna("other")
    unknown = sorted(set(real_category) - set(WORK_TIME_CLASS_CATEGORIES))
    if unknown:
        raise ValueError(
            f"derive_work_time_class_seed: classifier labels {unknown} are not control categories "
            f"{WORK_TIME_CLASS_CATEGORIES}; the two vocabularies have drifted apart.")
    if "HP_ALTER" not in real.columns:
        # MiD seeds always carry the age; without it the 14+ universe would silently be everybody.
        raise ValueError(
            "derive_work_time_class_seed: the persons frame has no HP_ALTER column, so the control's "
            f"{WORK_BY_EMPLOYMENT_MIN_AGE_YEARS}+ universe cannot be formed; load the MiD seed persons "
            "with their age column.")
    real_universe = (pd.to_numeric(real["HP_ALTER"], errors="coerce")
                     >= WORK_BY_EMPLOYMENT_MIN_AGE_YEARS).to_numpy()
    n_shift = int((real_category[real_universe] != "other").sum())
    if n_shift == 0:
        raise ValueError(
            f"derive_work_time_class_seed: nobody of the {int(real_universe.sum())} real donors aged "
            f"{WORK_BY_EMPLOYMENT_MIN_AGE_YEARS}+ is early, late or evening ({n_considered} stays at the "
            "own workplace considered); the control would steer an empty class. The stay times or the "
            "classifier rules are not what the seed expects.")
    logger.info("[popsim.mid] work_time_class seed: %d/%d real donors (%.1f%%) have no classified stay "
                "at the own workplace (no trip there, or only censored or unreadable stays) and are "
                "'other' (the classifier's rule, no imputation).", n_without_classified_stay,
                len(real_category), 100.0 * n_without_classified_stay / max(len(real_category), 1))

    out = persons.copy()
    out["work_time_class"] = map_category_from_plan_source(
        persons, real_category, household_id=household_id, person_id=person_id,
        name="work_time_class").to_numpy()
    n_real = len(real_category)
    out.attrs[WORK_TIME_CLASS_SEED_COUNTS_ATTR] = {
        "n_real_donors": n_real,
        "n_real_donors_without_classified_stay": n_without_classified_stay,
        "share_real_donors_without_classified_stay": (
            n_without_classified_stay / n_real if n_real else 0.0),
        "n_stays_at_own_workplace": n_considered,
        "n_unclassified_stays": n_unclassified,
        "n_censored_stays": int(stays.attrs["n_censored"]),
        "n_unreadable_time_stays": int(stays.attrs["n_invalid_times"]),
        "share_unclassified_stays": unclassified_share,
        **rewrite_counts,
    }
    if "HP_ALTER" in out.columns:
        universe = pd.to_numeric(out["HP_ALTER"], errors="coerce") >= WORK_BY_EMPLOYMENT_MIN_AGE_YEARS
    else:
        universe = pd.Series(True, index=out.index)
    counts = out.loc[universe, "work_time_class"].value_counts().reindex(
        WORK_TIME_CLASS_CATEGORIES, fill_value=0)
    n = int(universe.sum())
    logger.info(
        "[popsim.mid] work_time_class seed over %d persons aged %d+ (%s, %s): %s",
        n, WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
        "direct legs only" if exclude_rbw_legs else "all legs incl. rbW",
        "leading arrive-home leg dropped" if drop_leading_arrive_home_leg else "all leading legs",
        {k: f"{int(v)} ({v / max(n, 1):.1%})" for k, v in counts.items()})
    return out


def _wege_without_non_education_passive_legs(
    wege, *, escort_passive_education: bool, w_zweck_10_as_leisure: bool,
    passive_pair_max_gap_minutes: float, passive_pair_adult_min_age_years: int,
    exclude_rbw_legs: bool,
    drop_leading_arrive_home_leg: bool, household_id: str = "H_ID", person_id: str = "P_ID",
    trip_id: str = "W_ID",
):
    """``wege`` minus the passive escort legs the TRIP BUILD will not realise as education.

    Under ``escort_passive_from_adult`` (issue #372, ADR-0112) a PAIRED W_ZWECK-13 leg takes the
    accompanying adult's purpose, which is ``"education"`` only when that adult leg is itself an
    ACTIVE escort leg (``trips.ADULT_ESCORT_W_ZWECK``); an UNPAIRED one keeps the
    ``escort_passive_education`` relabel. Removing exactly the legs that resolve to something
    else -- rather than re-deciding which codes count -- keeps this seed and
    ``trips.map_purpose`` on ONE derivation (:func:`trips.passive_purpose_for_pairs`), so they
    cannot drift into describing different days (the mismatch class this package exists to
    remove; see the section header above).

    The pairing runs on the legs the trip build KEEPS, not on the raw table
    (:func:`trips.legs_kept_by_the_trip_build`, controller ruling C-R12): production drops the
    rbW summary legs and the leading arrive-home leg BEFORE ``map_purpose`` pairs, so pairing
    here on the unfiltered frame could pick a dropped leg as the nearest adult candidate and
    seed a purpose the plan never realises. The filters are applied to the WHOLE frame (not only
    to the escort legs), because a dropped leg must disappear from the ADULT candidate pool too.
    The filtered frame is used only to decide WHICH passive legs stay in the education code set;
    the returned frame keeps every other leg, so the caller's own ``exclude_rbw_legs`` handling
    downstream is unchanged.

    Args:
        wege: the donor MiD Wege table; must carry ``escort_pairing.REQUIRED_COLUMNS``, plus
            ``W_RBW`` / ``W_SO1`` when the corresponding filter flag is on.
        escort_passive_education / w_zweck_10_as_leisure: the trip-build flags for THIS run,
            forwarded verbatim to :func:`trips.passive_purpose_for_pairs`.
            ``w_zweck_10_as_leisure`` cannot change the education answer (adult code 10 resolves
            to leisure or other, never education) but is threaded rather than assumed, so the
            seed's derivation stays literally the trip build's.
        passive_pair_max_gap_minutes: the pairing window in MINUTES.
        passive_pair_adult_min_age_years: the minimum age in YEARS (MiD ``HP_ALTER``) a
            household member must have for their leg to count as a candidate escorting
            adult. Unit: years; valid range > 0.
        exclude_rbw_legs / drop_leading_arrive_home_leg: the trip build's two leg-drop flags,
            applied through the SAME helpers ``trips.expand_persons_to_trips`` uses.
        household_id / person_id / trip_id: the MiD key columns those helpers order by.

    Returns:
        A filtered COPY of ``wege`` (never mutated in place). Logs the kept/dropped split as an
        explicit rate (CLAUDE.md fallback transparency): a run where every code-13 leg is dropped,
        or none is, almost always means the pairing did not work rather than real behaviour.
    """
    from braunschweig.popsim.escort_pairing import (
        PASSIVE_W_ZWECK, REQUIRED_COLUMNS, STATUS_PAIRED, pair_passive_legs,
    )
    missing = [column for column in REQUIRED_COLUMNS if column not in wege.columns]
    if missing:
        raise KeyError(
            f"derive_education_flag_seed: escort_passive_from_adult is ON but the Wege frame "
            f"lacks the column(s) {missing} the passive-escort pairing needs (has "
            f"{list(wege.columns)}); the seed cannot be built from the same legs the trip build "
            "realises.")
    realised_legs = trips.legs_kept_by_the_trip_build(
        wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        household_col=household_id, person_col=person_id, trip_col=trip_id)
    paired, _diagnostics = pair_passive_legs(
        realised_legs, max_gap_minutes=passive_pair_max_gap_minutes,
        adult_min_age=passive_pair_adult_min_age_years)
    is_paired = (paired["passive_pair_status"] == STATUS_PAIRED).to_numpy()
    realised_purpose = trips.passive_purpose_for_pairs(
        paired.loc[is_paired, "passive_pair_adult_w_zweck"],
        escort_passive_education=escort_passive_education,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure)
    drop_index = paired.index[is_paired][realised_purpose != "education"]
    n_passive = int((realised_legs["W_ZWECK"] == PASSIVE_W_ZWECK).sum())
    n_passive_raw = int((wege["W_ZWECK"] == PASSIVE_W_ZWECK).sum())
    logger.info(
        "[popsim.mid] education_flag seed, escort_passive_from_adult ON: paired over the %d "
        "passive escort legs (W_ZWECK %d) the trip build keeps out of %d in the raw table "
        "(exclude_rbw_legs=%s, drop_leading_arrive_home_leg=%s); %d are realised as a "
        "NON-education purpose by the paired adult and are dropped from the education code set, "
        "%d stay education (paired with an active escort leg, or unpaired and kept on the "
        "escort_passive_education rule).",
        n_passive, PASSIVE_W_ZWECK, n_passive_raw, exclude_rbw_legs,
        drop_leading_arrive_home_leg, len(drop_index), n_passive - len(drop_index))
    return wege.drop(index=drop_index)


def derive_education_flag_seed(persons, wege, *, escort_passive_education,
                               exclude_rbw_legs, escort_passive_from_adult: bool = False,
                               w_zweck_10_as_leisure: bool = False,
                               passive_pair_max_gap_minutes: float =
                               trips.DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
                               passive_pair_adult_min_age_years: int =
                               trips.DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
                               drop_leading_arrive_home_leg: bool = False,
                               household_id="H_ID", person_id="P_ID"):
    """Derive the ``education_flag`` seed column (``EDUCATION_FLAG_CATEGORIES``:
    ``edu`` / ``noedu``).

    ``edu`` when the realised plan source has a leg the plan will contain whose MAPPED
    purpose is education under the ACTIVE flags: ``PARTICIPATION_W_ZWECK["education"]``
    (``{3, 11, 12}``), plus :data:`PASSIVE_ESCORT_W_ZWECK` iff
    ``escort_passive_education`` -- exactly the vocabulary ``trips.map_purpose`` gives the
    plan under the same flag. A static code set would seed an escorted child's Kita leg as
    non-education while the plan realises it as education (issue #256). Under
    ``escort_passive_from_adult`` (issue #372) the code-13 legs are further narrowed to the
    ones the pairing actually resolves to education, because the plan then sends the rest to
    the accompanying adult's purpose instead (shop, home, leisure, ...).

    Args:
        escort_passive_education: the value of the ``escort_passive_education``
            trip-build flag for THIS run. No default: the seed and the plan must be built
            from the same flag, so the caller has to state it.
        exclude_rbw_legs: forwarded verbatim to
            :func:`compute_has_direct_purpose_leg` (controller ruling R8); keyword-only
            with no default for the same reason.
        escort_passive_from_adult: the value of the ``escort_passive_from_adult`` trip-build
            flag for THIS run (issue #372, ADR-0112). When True, the code-13 legs the pairing
            resolves to a NON-education purpose are removed from the counted legs first (see
            :func:`_wege_without_non_education_passive_legs`), so the seed counts exactly the
            legs the plan realises as education. Inert while ``escort_passive_education`` is
            False (there is then no code-13 leg in the code set to begin with).
        w_zweck_10_as_leisure: the value of the ``w_zweck_10_as_leisure`` trip-build flag for
            THIS run (issue #373, ADR-0111), forwarded to the pairing's purpose derivation.
            Inert for the education answer; threaded rather than assumed.
        passive_pair_max_gap_minutes: the pairing window in MINUTES (config key
            ``escort_passive_pair_max_gap_minutes``); inert while ``escort_passive_from_adult``
            is False.
        passive_pair_adult_min_age_years: the minimum age in YEARS a household member must
            have for their leg to count as a candidate escorting adult (config key
            ``escort_passive_pair_adult_min_age_years``); unit years, valid range > 0;
            inert while ``escort_passive_from_adult`` is False.
        drop_leading_arrive_home_leg: the trip build's flag of the same name. Together with
            ``exclude_rbw_legs`` it defines the leg universe the pairing runs on, which must be
            the plan's (controller ruling C-R12); inert while ``escort_passive_from_adult`` is
            False. These five have DEFAULTS, unlike the two flags above, because they were added
            later: the default reproduces the pre-#372 seed byte-identically.

    Logs the ``edu`` share as a count AND a rate per education-by-age band
    (``EDUCATION_AGE_BOUNDS``), i.e. per control universe, so a band whose seed cannot
    reach its target is visible before PopulationSim runs.

    Returns the persons frame with the added string column (MUST be reassigned).
    Mutates: nothing in place.
    """
    codes = set(PARTICIPATION_W_ZWECK["education"])
    if escort_passive_education:
        codes = codes | {PASSIVE_ESCORT_W_ZWECK}
        if escort_passive_from_adult:
            wege = _wege_without_non_education_passive_legs(
                wege, escort_passive_education=escort_passive_education,
                w_zweck_10_as_leisure=w_zweck_10_as_leisure,
                passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
                passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
                exclude_rbw_legs=exclude_rbw_legs,
                drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
                household_id=household_id, person_id=person_id)
    flag = _plan_source_flag(persons, wege, codes, exclude_rbw_legs=exclude_rbw_legs,
                             household_id=household_id, person_id=person_id,
                             name="education_flag")
    # Read the two labels BY NAME, not by tuple position: a display reorder of
    # EDUCATION_FLAG_CATEGORIES must not be able to invert the seed.
    edu_label, noedu_label = EDUCATION_FLAG_EDU, EDUCATION_FLAG_NOEDU
    out = persons.copy()
    out["education_flag"] = np.where(flag.to_numpy() == 1, edu_label, noedu_label)
    if "HP_ALTER" in out.columns:
        age = pd.to_numeric(out["HP_ALTER"], errors="coerce")
        for entry_name, (min_age, max_age) in EDUCATION_AGE_BOUNDS.items():
            band = age >= min_age
            if max_age is not None:
                band = band & (age <= max_age)
            n_band = int(band.sum())
            n_edu = int((out.loc[band, "education_flag"] == edu_label).sum())
            logger.info(
                "[popsim.mid] education_flag seed, %s (ages %s): %d/%d (%.1f%%) %s "
                "(%s, W_ZWECK %s)",
                entry_name,
                f"{min_age}-{max_age}" if max_age is not None else f"{min_age}+",
                n_edu, n_band, 100.0 * n_edu / max(n_band, 1), edu_label,
                "direct legs only" if exclude_rbw_legs else "all legs incl. rbW",
                sorted(codes))
    else:
        # No age column (a fixture / a caller that never loads HP_ALTER): report the
        # overall rate rather than nothing, so the fallback-free derivation still logs.
        n_edu = int((out["education_flag"] == edu_label).sum())
        logger.info(
            "[popsim.mid] education_flag seed over %d persons (no HP_ALTER column -> no "
            "per-age-band rates): %d (%.1f%%) %s (%s, W_ZWECK %s)",
            len(out), n_edu, 100.0 * n_edu / max(len(out), 1), edu_label,
            "direct legs only" if exclude_rbw_legs else "all legs incl. rbW", sorted(codes))
    return out


# --------------------------------------------------------------------------- #
# Student status seed columns (A3 of the student design, issue #140)
# --------------------------------------------------------------------------- #

#: The seed column each ACTIVE student entry reads besides the student status: the entry
#: reads it, so a missing column is named instead of guessed.
_STUDENT_ENTRY_SOURCE_COLUMN = {
    STUDENT_EDUCATION_18_29: "education_flag",
    STUDENT_EDUCATION_30PLUS: "education_flag",
    STUDENT_WORK_LEG: "work_by_employment",
    STUDENT_SEASON_TICKET: "pt_ticket_group4",
}

#: The ordered label set of each student entry's seed column (for the distribution log).
_STUDENT_CATEGORIES_BY_ENTRY = {
    STUDENT_EDUCATION_18_29: STUDENT_EDUCATION_18_29_CATEGORIES,
    STUDENT_EDUCATION_30PLUS: STUDENT_EDUCATION_30PLUS_CATEGORIES,
    STUDENT_WORK_LEG: STUDENT_WORK_LEG_CATEGORIES,
    STUDENT_SEASON_TICKET: STUDENT_SEASON_TICKET_CATEGORIES,
}

#: ``work_by_employment`` labels of a direct work leg (``<employment>_work``); the "nowork"
#: labels do not end in ``_work``. Taken from the control's own category tuple.
_WORK_LEG_LABELS = frozenset(c for c in WORK_BY_EMPLOYMENT_CATEGORIES if c.endswith("_work"))

#: The ``pt_ticket_group4`` labels of a flat-rate ticket, computed ONCE from the two owners:
#: ``attributes.PT_TICKET_FLATRATE`` says which ticket types grant unlimited rides and
#: ``attributes.pt_ticket_group4_of`` says which group each type lands in (the
#: ``deutschlandticket`` and ``other_flatrate`` groups), so neither is typed again here.
_FLATRATE_TICKET_GROUP4_LABELS = frozenset(
    str(label) for label in attributes.pt_ticket_group4_of(pd.Series(sorted(PT_TICKET_FLATRATE))))

#: A student counts for the employed-class check from this age on: the lowest age of the
#: universes of the four student entries (18), which is also the age range of the employed
#: grid the student employment subtraction (A2) acts on.
_ADULT_STUDENT_MIN_AGE_YEARS = min(low for low, _ in STUDENT_AGE_BOUNDS.values())

#: Number of example persons named in the employed-class error message.
_EMPLOYED_STUDENT_EXAMPLES = 5


def derive_student_status_seed_columns(persons: pd.DataFrame, *,
                                       active_entry_names: set,
                                       role_split: bool = False) -> pd.DataFrame:
    """Add one string seed column per ACTIVE student entry (design A3, issue #140).

    A student is a person with ``P_TAET == attributes.STUDENT_TAET``. The label sets are
    those of ``kreis_attribute_control`` (``STUDENT_*_CATEGORIES``); every person gets a
    label, the entry's age universe (``STUDENT_AGE_BOUNDS``) restricts who it constrains:

    - ``student_education_18_29`` / ``student_education_30plus``: the student status crossed
      with ``education_flag`` (the realised plan source has an education leg). With
      ``role_split`` (ADR-0228; the role variant of the 18-to-29 entry is active) a non-student
      of the 18-to-29 column is ``apprentice_*`` for own ``P_TAET`` 8, ``pupil_*`` for 9 and
      ``other_*`` otherwise (99 and missing included), by
      ``kreis_attribute_control.student_education_18_29_labels``; the 30+ column is unchanged;
    - ``student_work_leg``: a student with / without a direct work leg (the work flag of
      ``work_by_employment``, labels ending in ``_work``), every other person ``not_student``;
    - ``student_season_ticket``: a student with / without a flat-rate ticket
      (``pt_ticket_group4`` in the flat-rate labels derived from ``attributes.PT_TICKET_FLATRATE``),
      every other person ``not_student``.

    The columns read the seed columns ``education_flag``, ``work_by_employment`` and
    ``pt_ticket_group4``, which must exist already (``seed_loading`` derives them when a student
    entry needs them); there is no second derivation of any of them. A missing source column
    raises ``KeyError`` naming it. A value that is missing in a source column reads as "no" /
    "other"; the number per column is logged (a warning when above zero), never silent.

    **Employed-class assertion** (design A3, A2): with ANY student entry active, an ADULT student
    (``HP_ALTER >= 18``, the universes of all four entries and of the employed grid of A2) whose
    ``employment_status`` is one of ``attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES`` raises
    ``ValueError`` (count and examples). Students would otherwise be counted twice, as employed
    by A2's lowering of the employed targets and as a student of the entries here (Phase 1
    found none). Students under 18 in an employed class are not an error: they are outside every
    universe; their number is logged at info level. A person without a readable ``HP_ALTER`` is
    not checked. This reads ``employment_status`` (and ``HP_ALTER``), so the ``employment_status``
    entry must be active, as the ``work_by_employment`` control requires anyway.

    With no student entry in ``active_entry_names`` the frame is returned unchanged, so the
    OFF path adds no column and reads nothing. Logs the label distribution of each column over
    its own age universe (counts and rates). Returns the persons frame with the added columns
    (MUST be reassigned). Mutates: nothing in place.
    """
    active = [name for name in STUDENT_AGE_BOUNDS if name in active_entry_names]
    if not active:
        return persons
    sources = sorted({_STUDENT_ENTRY_SOURCE_COLUMN[name] for name in active})
    needed = {"P_TAET", "HP_ALTER", "employment_status"} | set(sources)
    missing = sorted(c for c in needed if c not in persons.columns)
    if missing:
        raise KeyError(
            f"derive_student_status_seed_columns: column(s) {missing} absent from the persons "
            f"frame (has {list(persons.columns)}); the student entries {active} read them and "
            "their derivations must run first (seed_loading order).")
    taet = pd.to_numeric(persons["P_TAET"], errors="coerce")
    age = pd.to_numeric(persons["HP_ALTER"], errors="coerce")
    student = (taet == attributes.STUDENT_TAET).to_numpy()
    out = persons.copy()

    employed_student = student & persons["employment_status"].isin(
        attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES).to_numpy()
    adult = (age >= _ADULT_STUDENT_MIN_AGE_YEARS).to_numpy()
    if (employed_student & ~adult).any():
        logger.info(
            "[popsim.mid] student seed: %d student(s) under %d have an employed employment_status "
            "(outside every student entry's universe, not an error).",
            int((employed_student & ~adult).sum()), _ADULT_STUDENT_MIN_AGE_YEARS)
    if (employed_student & adult).any():
        flagged = np.flatnonzero(employed_student & adult)
        id_column = "P_ID" if "P_ID" in persons.columns else None
        examples = [
            f"{persons.index[i] if id_column is None else persons[id_column].iloc[i]}:"
            f"{persons['employment_status'].iloc[i]}"
            for i in flagged[:_EMPLOYED_STUDENT_EXAMPLES]]
        raise ValueError(
            f"derive_student_status_seed_columns: {len(flagged)} student(s) aged "
            f">= {_ADULT_STUDENT_MIN_AGE_YEARS} (P_TAET == {attributes.STUDENT_TAET}) have an employed "
            f"employment_status {list(attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES)}; examples "
            f"(person:status) {examples}. A student must not also be counted as employed "
            "(design A3 and A2); check P_BKAT and P_TAET.")

    for column in sources:
        n_missing = int(persons[column].isna().sum())
        (logger.warning if n_missing else logger.info)(
            "[popsim.mid] student seed: %s has %d/%d (%.2f%%) missing value(s), read as 'no' / "
            "'other' in the student columns.",
            column, n_missing, len(persons), 100.0 * n_missing / max(len(persons), 1))

    for name in active:
        source = persons[_STUDENT_ENTRY_SOURCE_COLUMN[name]]
        if name in (STUDENT_EDUCATION_18_29, STUDENT_EDUCATION_30PLUS):
            edu = (source == EDUCATION_FLAG_EDU).to_numpy()
            if name == STUDENT_EDUCATION_18_29:
                out[name] = student_education_18_29_labels(
                    taet.to_numpy(dtype=float), edu, role_split=role_split)
            else:
                out[name] = np.select(
                    [student, edu], [STUDENT_LABEL_STUDENT, STUDENT_LABEL_OTHER_EDU],
                    default=STUDENT_LABEL_OTHER_NOEDU)
        elif name == STUDENT_WORK_LEG:
            work = source.isin(_WORK_LEG_LABELS).to_numpy()
            out[name] = np.select(
                [student & work, student],
                [STUDENT_LABEL_STUDENT_WORK, STUDENT_LABEL_STUDENT_NOWORK],
                default=STUDENT_LABEL_NOT_STUDENT)
        else:
            flatrate = source.isin(_FLATRATE_TICKET_GROUP4_LABELS).to_numpy()
            out[name] = np.select(
                [student & flatrate, student],
                [STUDENT_LABEL_STUDENT_FLATRATE, STUDENT_LABEL_STUDENT_NO_FLATRATE],
                default=STUDENT_LABEL_NOT_STUDENT)

    # Report each column over its OWN age universe, so a seed that cannot reach its target
    # margin is visible in the run log before PopulationSim sees it.
    n_unreadable_taet = int(taet.isna().sum())
    for name in active:
        min_age, max_age = STUDENT_AGE_BOUNDS[name]
        universe = age >= min_age
        if max_age is not None:
            universe = universe & (age <= max_age)
        n = int(universe.sum())
        counts = out.loc[universe, name].value_counts()
        labels = (STUDENT_EDUCATION_18_29_ROLE_CATEGORIES if role_split and name == STUDENT_EDUCATION_18_29
                  else _STUDENT_CATEGORIES_BY_ENTRY[name])
        logger.info(
            "[popsim.mid] %s seed over %d persons aged %s (students = P_TAET %d; %d persons with no "
            "readable P_TAET count as no student%s): %s", name, n,
            f"{min_age}-{max_age}" if max_age is not None else f"{min_age}+",
            attributes.STUDENT_TAET, n_unreadable_taet,
            (f"; roles: apprentice P_TAET {attributes.APPRENTICE_TAET}, pupil {attributes.PUPIL_TAET}, "
             "other otherwise" if role_split and name == STUDENT_EDUCATION_18_29 else ""),
            {k: f"{int(counts.get(k, 0))} ({counts.get(k, 0) / max(n, 1):.1%})" for k in labels})
    return out
