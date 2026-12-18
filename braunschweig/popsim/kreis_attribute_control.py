"""Generic per-Kreis attribute controls for popsim_mid (registry-driven).

Generalizes the L1 economic_status x Kreis control: any donor-inherited household/person
attribute with a committed per-Kreis MiD target (row-% shares) becomes a KREIS PopulationSim
control via a REGISTRY entry. This module turns one entry's shares (optionally Dirichlet-shrunk
toward the region-aggregate row) x the per-Kreis household total into integer per-Kreis counts
that partition the household total (IPF-consistent), plus the control-column naming. Pure module.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping, Sequence, Union

import numpy as np
import pandas as pd

from braunschweig.popsim.attributes import (
    APPRENTICE_TAET, EMPLOYMENT_STATUS_BY_P_BKAT, PT_TICKET_GROUPS, PT_TICKET_GROUPS4, PUPIL_TAET,
    STUDENT_TAET)

# Canonical low->high economic-status order (identical to
# braunschweig.synthesis.population.enriched.ECONOMIC_STATUS_CATEGORIES).
_ECON_CATEGORIES = ("very_low", "low", "medium", "high", "very_high")

# The seven MiD P_BKAT (Umfang der Erwerbstaetigkeit) employment-status classes, in
# codebook code order 1..7 (see attributes.EMPLOYMENT_STATUS_BY_P_BKAT for the full
# code->label mapping and provenance). Reused here (not re-listed literally) so the
# REGISTRY entry's category/target-column order stays in sync with the seed column's
# actual value set by construction.
_EMP_STATUS_CATEGORIES = tuple(EMPLOYMENT_STATUS_BY_P_BKAT.values())

# The region-aggregate row label used as the Dirichlet shrinkage prior mean. The H4 CSV uses
# the ars5 code "03ZGB"; other committed regional tables use "Gesamt". Both are accepted.
_AGG_ARS5 = ("03ZGB", "Gesamt")

# The share tolerance every CONSUMER of the committed blended targets (target2026_*) must
# pass to :func:`load_kreis_target`. Those CSVs store shares rounded to 4 decimals, so a row
# can sum to 0.9999 / 1.0001 (max observed deviation 1e-4); the loader's own 1e-6 default
# REJECTS them. 1e-3 accepts that rounding while still catching a genuinely mis-normalised
# row (e.g. 0.9 / 1.1); the per-Kreis counts are renormalised + integer-partitioned
# downstream regardless. Stated once here so the two consumers in the popsim stage (the
# KREIS attribute controls and the 1 km ownership grid, issue #240) cannot drift apart.
TARGET_SHARE_TOLERANCE = 1e-3


@dataclass(frozen=True)
class KreisAttributeControl:
    """One registered per-Kreis attribute control (household or person level)."""
    name: str
    seed_column: str
    level: str  # "household" | "person"
    categories: tuple  # ((label, predicate on seed_column), ...), e.g. ("3", ">= 3")
    target_csv_relpath: str  # under data_path, e.g. "braunschweig/targets/target2026_economic_status_by_kreis.csv"
    target_columns: tuple  # CSV share columns, in category order
    tier: str  # "hard" | "soft"
    # Minimum person age the control's universe is restricted to (inclusive), or None for
    # no restriction (the default, and the behaviour of every pre-existing entry). Set this
    # when the committed target's shares are reported over an age-restricted base (e.g. MiD
    # P9 / SrV "employment_status" is 14+) while the seed attribute itself is assigned to ALL
    # persons -- without this the control's per-Kreis universe would silently include
    # under-min_age persons and distort the target shares (the #97 universe trap). When set,
    # BOTH the rendered seed expression (control_spec.attribute_kreis_controls) and the
    # per-Kreis total the category counts partition (stage.person_total_by_kreis_min_age)
    # must apply this restriction; level must be "person" for min_age to have any effect
    # (household-level entries have no natural per-person age to restrict on).
    min_age: int | None = None
    # Inclusive upper age bound of the universe, or None (default; every pre-existing entry).
    # With min_age it defines an AGE-RANGE universe (e.g. education_6_17): the rendered seed
    # expression gains "(persons.HP_ALTER <= max_age)" and the per-Kreis total the categories
    # partition is controls_builder.person_total_by_kreis_age_range (single-year census
    # columns, exact for any band). Plan B, issue #368.
    max_age: int | None = None


def control_columns(ctl: KreisAttributeControl) -> tuple:
    """The KREIS control / census-source column names (one per category), in category order."""
    return tuple(f"{ctl.name}_{label}" for label, _ in ctl.categories)


def load_kreis_target(
    data_path: Union[str, Path],
    ctl: KreisAttributeControl,
    *,
    expected_ars5: Sequence[str] | None = None,
    share_tolerance: float = 1e-6,
) -> pd.DataFrame:
    """Load a committed per-Kreis control target CSV for a registry entry.

    Reads ``ctl.target_csv_relpath`` (relative to ``data_path``), a comment-headed
    ``ars5,source,n_effective,<category shares...>`` CSV (the ``target2026_*`` blended
    tables). Returns a frame with columns ``["ars5", *ctl.target_columns]`` (comment
    lines and the ``source``/``n_effective`` provenance columns dropped). No silent
    fallback: fails fast if the file, a target category column, the region-aggregate
    row, an ``expected_ars5`` Kreis, or the per-row share normalisation is missing/invalid.
    """
    if ctl.name in STUDENT_ENTRY_NAMES:
        # Their target_csv_relpath is the student level table, the one input of their counts
        # (braunschweig.popsim.student_targets); it is no share table.
        raise ValueError(
            f"load_kreis_target[{ctl.name}]: a student entry has no share table; its counts are "
            "built by braunschweig.popsim.student_targets (ADR-0211).")
    path = Path(data_path) / ctl.target_csv_relpath
    if not path.exists():
        raise FileNotFoundError(f"load_kreis_target[{ctl.name}]: target CSV not found at {path}.")
    # dtype=str at READ time: int64 inference would strip the ars5 leading
    # zero irreversibly; the later .astype(str) could not repair it. Today the
    # mandatory region-aggregate row forces object dtype, but the key padding
    # must not depend on that.
    df = pd.read_csv(path, comment="#", dtype={"ars5": str})
    missing_cols = [c for c in ("ars5", *ctl.target_columns) if c not in df.columns]
    if missing_cols:
        raise ValueError(
            f"load_kreis_target[{ctl.name}]: target CSV {path} missing columns {missing_cols}; "
            f"has {list(df.columns)}.")
    df = df.copy()
    df["ars5"] = df["ars5"].astype(str)
    out = df[["ars5", *ctl.target_columns]].reset_index(drop=True)
    if not out["ars5"].isin(_AGG_ARS5).any():
        raise ValueError(
            f"load_kreis_target[{ctl.name}]: no region-aggregate row {_AGG_ARS5} in {path} "
            f"(required as the shrinkage prior mean).")
    if expected_ars5 is not None:
        have = set(out["ars5"])
        missing_kreise = [k for k in expected_ars5 if str(k) not in have]
        if missing_kreise:
            raise ValueError(
                f"load_kreis_target[{ctl.name}]: target {path} missing Kreis rows {missing_kreise}.")
    shares = out[list(ctl.target_columns)].to_numpy(dtype=float)
    if ctl.name == "own_work_by_status":
        # A missing own rate must not reach _shrunk_shares as a zero-mass row.
        invalid = (~np.isfinite(shares) | (shares < 0) | (shares > 1)).any(axis=1)
        if invalid.any():
            raise ValueError(f"load_kreis_target[{ctl.name}]: invalid shares for "
                             f"{out.loc[invalid, 'ars5'].tolist()} in {path}")
    sums = shares.sum(axis=1)
    bad = np.abs(sums - 1.0) > share_tolerance
    if bad.any():
        raise ValueError(
            f"load_kreis_target[{ctl.name}]: rows {out.loc[bad, 'ars5'].tolist()} do not "
            f"sum to 1 (got {sums[bad].tolist()}).")
    return out


def kreis_rows_indexed_by_ars5(target_df: pd.DataFrame) -> pd.DataFrame:
    """The per-Kreis rows of a loaded target, indexed by ``ars5``.

    :func:`load_kreis_target` deliberately keeps the mandatory region-aggregate row
    (``_AGG_ARS5``) alongside the per-Kreis rows, because :func:`_shrunk_shares` needs it
    as the Dirichlet prior mean. A consumer that instead looks targets up BY KREIS -- e.g.
    the 1 km ownership rake (``ownership_grid.rake_ownership_targets``, issue #240) -- must
    drop it: it is not a Kreis, and leaving it in the index would let a lookup of a
    non-Kreis key silently succeed instead of failing loudly.
    """
    out = target_df.set_index("ars5")
    return out.drop(index=[key for key in _AGG_ARS5 if key in out.index])


# --------------------------------------------------------------------------- #
# Participation-universe control vocabularies (Plan B, issue #368)
#
# Declared here (not in the seed module) because they are the CONTROL's category order:
# the seed column's value set, the registry entry's `categories`, the target CSV's share
# columns and the fit report must all use the same labels in the same order. The seed
# derivation (braunschweig.popsim.mid.participation) imports them from here.
# --------------------------------------------------------------------------- #

# The four MECE labels of the work_by_employment control: employment status (employed iff
# the person's employment_status is in attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES) x
# whether the realised plan contains a direct work leg. This replaces the
# work_participation control, which constrained the share of ALL persons with a work trip
# and was therefore met while the WRONG persons made the trips (measured: employed 58.4 %
# vs 67.5 % in the survey, pensioners 7.8 % vs 1.8 %).
WORK_BY_EMPLOYMENT_CATEGORIES = ("employed_work", "employed_nowork", "nonemployed_work", "nonemployed_nowork")

# Minimum age (inclusive) of the work_by_employment control universe. The MiD P9 / SrV
# employment-status reference the target margin is built from is reported over persons
# aged 14+, so the control's universe must be restricted the same way (the #97 universe
# trap); declared here -- with the categories -- so the registry entry's `min_age` and the
# seed derivation's universe log cannot state different bounds.
WORK_BY_EMPLOYMENT_MIN_AGE_YEARS = 14

# The four labels of the work_time_class control (issue #709, shift days, ADR-0219): the class
# of the person's day at the own workplace under the rules of
# braunschweig.calibration.work_time_classes (whose CLASSES hold the same four names in priority
# order; the seed derivation raises on any other label). Declared here, in the target's column
# order, for the same reason as the vocabularies above.
WORK_TIME_CLASS_CATEGORIES = ("early", "late", "evening", "other")

# The four recipient employment statuses in own-workplace target column order (#419).
OWN_WORK_LABEL_BY_STATUS = {
    "vollzeit": "full_time_own",
    "teilzeit": "part_time_own",
    "geringfuegig": "marginal_own",
    "in_ausbildung": "apprentice_own",
}
# Keep the five published shares and their integer rounding. Only after employment
# reconciliation can we partition the marginal non-visitors as well as visitors.
OWN_WORK_TARGETS = (*OWN_WORK_LABEL_BY_STATUS.values(), "other")
OWN_WORK_BY_STATUS_CATEGORIES = (
    "full_time_own", "part_time_own", "marginal_core_own", "apprentice_own", "other",
    "marginal_edge_own", "marginal_core_other", "marginal_edge_other",
)

# The two labels of the education_flag seed column: whether the realised plan contains a
# direct education leg. Used by every education-by-age-range entry below (they differ only
# in their age universe, not in their categories).
#: The two ``education_flag`` seed values, named so a consumer never has to rely on the
#: ORDER of :data:`EDUCATION_FLAG_CATEGORIES`. A display reorder of that tuple would
#: otherwise invert the seed silently.
EDUCATION_FLAG_EDU = "edu"
EDUCATION_FLAG_NOEDU = "noedu"

EDUCATION_FLAG_CATEGORIES = (EDUCATION_FLAG_EDU, EDUCATION_FLAG_NOEDU)

# Inclusive age bounds (min_age, max_age) of the education-by-age-range control universes;
# `None` as the upper bound means "no upper bound" (KreisAttributeControl.max_age = None).
# The three bands separate the life stages whose education participation is governed by
# different institutions -- pre-school (0-5), compulsory schooling (6-17) and post-school
# education (18+) -- so a single education control cannot trade a missing pupil against a
# surplus student (the #97 universe trap).
EDUCATION_AGE_BOUNDS: dict[str, tuple[int, int | None]] = {
    "education_0_5": (0, 5),
    "education_6_17": (6, 17),
    "education_18plus": (18, None),
}
# DERIVED from EDUCATION_AGE_BOUNDS (never re-listed) so a registry entry name and its age
# universe cannot drift apart (controller ruling R1).
EDUCATION_BY_AGE_ENTRY_NAMES = tuple(EDUCATION_AGE_BOUNDS)

# --------------------------------------------------------------------------- #
# Student status entries (A3 of the student design, issue #140): the entry names and the
# ORDERED label sets of their seed columns. The seed derivation
# (braunschweig.popsim.mid.participation.derive_student_status_seed_columns) and the
# registry entries read the labels from here, so a seed value and a control category cannot
# drift apart. Every name begins with ``student_`` and no other entry's name starts that
# way, so the importance-group prefix rule of control_spec holds.
# --------------------------------------------------------------------------- #
STUDENT_EDUCATION_18_29 = "student_education_18_29"
STUDENT_EDUCATION_30PLUS = "student_education_30plus"
STUDENT_WORK_LEG = "student_work_leg"
STUDENT_SEASON_TICKET = "student_season_ticket"

# The labels are named, like EDUCATION_FLAG_EDU, so the seed derivation never relies on the
# POSITION of a label in a category tuple: a display reorder of a tuple must not be able to
# swap two labels in the seed.
STUDENT_LABEL_STUDENT_EDU = "student_edu"
STUDENT_LABEL_STUDENT_NOEDU = "student_noedu"
STUDENT_LABEL_OTHER_EDU = "other_edu"
STUDENT_LABEL_OTHER_NOEDU = "other_noedu"
STUDENT_LABEL_STUDENT = "student"
STUDENT_LABEL_STUDENT_WORK = "student_work"
STUDENT_LABEL_STUDENT_NOWORK = "student_nowork"
STUDENT_LABEL_NOT_STUDENT = "not_student"
STUDENT_LABEL_STUDENT_FLATRATE = "student_flatrate"
STUDENT_LABEL_STUDENT_NO_FLATRATE = "student_no_flatrate"
# The role labels of the 18-to-29 entry with the role split (ADR-0228): apprentices (own P_TAET 8)
# and pupils (own P_TAET 9) get a cell pair each; every other non-student stays other_*.
STUDENT_LABEL_APPRENTICE_EDU = "apprentice_edu"
STUDENT_LABEL_APPRENTICE_NOEDU = "apprentice_noedu"
STUDENT_LABEL_PUPIL_EDU = "pupil_edu"
STUDENT_LABEL_PUPIL_NOEDU = "pupil_noedu"

STUDENT_EDUCATION_18_29_CATEGORIES = (
    STUDENT_LABEL_STUDENT_EDU, STUDENT_LABEL_STUDENT_NOEDU,
    STUDENT_LABEL_OTHER_EDU, STUDENT_LABEL_OTHER_NOEDU)
STUDENT_EDUCATION_18_29_ROLE_CATEGORIES = (
    STUDENT_LABEL_STUDENT_EDU, STUDENT_LABEL_STUDENT_NOEDU,
    STUDENT_LABEL_APPRENTICE_EDU, STUDENT_LABEL_APPRENTICE_NOEDU,
    STUDENT_LABEL_PUPIL_EDU, STUDENT_LABEL_PUPIL_NOEDU,
    STUDENT_LABEL_OTHER_EDU, STUDENT_LABEL_OTHER_NOEDU)
STUDENT_EDUCATION_30PLUS_CATEGORIES = (
    STUDENT_LABEL_STUDENT, STUDENT_LABEL_OTHER_EDU, STUDENT_LABEL_OTHER_NOEDU)
STUDENT_WORK_LEG_CATEGORIES = (
    STUDENT_LABEL_STUDENT_WORK, STUDENT_LABEL_STUDENT_NOWORK, STUDENT_LABEL_NOT_STUDENT)
STUDENT_SEASON_TICKET_CATEGORIES = (
    STUDENT_LABEL_STUDENT_FLATRATE, STUDENT_LABEL_STUDENT_NO_FLATRATE, STUDENT_LABEL_NOT_STUDENT)

# Inclusive age universe (min_age, max_age) per entry; ``None`` = no upper bound. The three
# 18-to-29 entries share one universe, so a Kreis target is split over the batches by the
# persons aged 18 to 29 (design A3 "Age-range universes").
STUDENT_AGE_BOUNDS: dict[str, tuple[int, int | None]] = {
    STUDENT_EDUCATION_18_29: (18, 29),
    STUDENT_EDUCATION_30PLUS: (30, None),
    STUDENT_WORK_LEG: (18, 29),
    STUDENT_SEASON_TICKET: (18, 29),
}
# DERIVED from the bounds (never re-listed), like EDUCATION_BY_AGE_ENTRY_NAMES.
STUDENT_ENTRY_NAMES = frozenset(STUDENT_AGE_BOUNDS)
# Category order and tier per student entry (design A3): the two education entries carry the
# quantities of the student balance and are hard; the work leg and the season ticket are soft.
_STUDENT_ENTRY_CATEGORIES = {
    STUDENT_EDUCATION_18_29: STUDENT_EDUCATION_18_29_CATEGORIES,
    STUDENT_EDUCATION_30PLUS: STUDENT_EDUCATION_30PLUS_CATEGORIES,
    STUDENT_WORK_LEG: STUDENT_WORK_LEG_CATEGORIES,
    STUDENT_SEASON_TICKET: STUDENT_SEASON_TICKET_CATEGORIES,
}
_STUDENT_ENTRY_TIERS = {
    STUDENT_EDUCATION_18_29: "hard",
    STUDENT_EDUCATION_30PLUS: "hard",
    STUDENT_WORK_LEG: "soft",
    STUDENT_SEASON_TICKET: "soft",
}
# The one input of the student entries' counts: the student level table. Its owner is
# braunschweig.popsim.student_level.STUDENT_LEVEL_TABLE_RELPATH (a test compares the two); typed
# here because importing the level-table reader would put it into the cache token of every stage
# that imports this module (the analysis stages among them).
_STUDENT_TARGET_INPUT_RELPATH = "braunschweig/popsim/student_level_table.csv"


# Path constants for the committed blended targets (FINAL; consume with prior_n = 0).
_TARGET_DIR = "braunschweig/targets"

# The economic_status entry reproduces the L1 status_kreis_control exactly: seed column oek_status
# (coded 1..5 -> very_low..very_high), the committed H4 CSV, and control columns
# economic_status_{class}. The per-category predicate "== k" (k = 1..5) is applied downstream in the
# catalog factory using the code; the labels + CSV columns are the canonical status classes.
REGISTRY: tuple = (
    KreisAttributeControl(
        name="economic_status",
        seed_column="oek_status",
        level="household",
        categories=tuple((k, f"== {i}") for i, k in enumerate(_ECON_CATEGORIES, start=1)),
        # Blended per-Kreis target (target2026_*): FINAL row-% shares (fractions summing to 1),
        # consumed via load_kreis_target. Replaces the old raw MiD H4 percentage CSV (Task 4).
        target_csv_relpath=f"{_TARGET_DIR}/target2026_economic_status_by_kreis.csv",
        target_columns=_ECON_CATEGORIES,
        tier="hard",
    ),
    KreisAttributeControl(
        name="number_of_cars",
        seed_column="number_of_cars",  # resolved column (H_ANZAUTO 99 imputed), see mid.load_mid_seed
        level="household",
        categories=(("0", "== 0"), ("1", "== 1"), ("2", "== 2"), ("3plus", ">= 3")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_number_of_cars_by_kreis.csv",
        target_columns=("cars_0", "cars_1", "cars_2", "cars_3plus"),
        tier="hard",
    ),
    KreisAttributeControl(
        name="number_of_bicycles",
        # resolved column (attributes.map_number_of_bicycles): 99 imputed within hhgr_gr,
        # source anzpedrad = bicycles INCLUDING pedelecs/e-bikes (MiD H12.3 / SrV
        # alle-Raeder construct, verified 2026-07-08 against the MiD B1 microdata).
        seed_column="number_of_bicycles",
        level="household",
        categories=(("0", "== 0"), ("1", "== 1"), ("2", "== 2"), ("3", "== 3"), ("4plus", ">= 4")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_number_of_bicycles_by_kreis.csv",
        target_columns=("bikes_0", "bikes_1", "bikes_2", "bikes_3", "bikes_4plus"),
        tier="soft",
    ),
    KreisAttributeControl(
        name="has_ebike",
        # 0/1 int resolved from H_ANZPED (Anzahl Pedelecs; verified 2026-07-08 against the
        # MiD B1 household microdata, see attributes.map_has_ebike).
        seed_column="has_ebike",
        level="household",
        categories=(("yes", "== 1"), ("no", "== 0")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_has_ebike_by_kreis.csv",
        target_columns=("ebike_yes", "ebike_no"),
        tier="soft",
    ),
    # The first PERSON-level entry (2026-07-08, issue #116 follow-on): trip_class
    # steers the per-Kreis distribution of weekday trips (0 / 1-2 / 3-4 / 5+), int-coded
    # 0..3 by attributes.map_trip_class from MiD anzwege1 (missing codes 803/804 imputed
    # within alter_gr1; see docs/data/MID2023_HANDBOOK_REFERENCE.md). The committed target
    # is built purely from the SrV 2023 Braunschweig+RGB aggregate
    # (scripts/build_trip_class_target.py; NO MiD blending) -- see that script's header
    # and docs/superpowers/plans/2026-07-08-trip-class-kreis-control.md for the documented
    # decisions:
    #   (1) UNIVERSE (weekday): the seed class is derived from each person's REALISED
    #       weekday plan source (mid.derive_trip_class_seed), not their own reporting-day
    #       diary. After weekend_plan_match every plan source is a weekday (kernwo 1-3)
    #       donor, so the seed class matches the SrV Di-Do mittlerer-Werktag target AND
    #       the trips the synthetic person actually executes. (The earlier "SrV Di-Do vs.
    #       MiD kernwo Mo-Fr seed <= 0.63pp" note was WRONG for the default pipeline, which
    #       keeps ALL reporting days in the donor -- ~29% weekend reporters, measured ~2pp
    #       more immobile; audit 2026-07-09 fixed the derivation.)
    #   (2) DECISION (level anchoring): the synthetic distribution is DELIBERATELY
    #       anchored to the SrV level (regional survey = regional behaviour authority),
    #       not corrected to the MiD mobility-rate level (uniform ~+5..+8pp offset).
    #   (3) ASSUMPTION (Wolfsburg): 03103 (not covered by SrV) uses the SrV region
    #       total, its trips_0 moved by the MiD P36.1 immobility odds ratio, the rule
    #       has_ebike uses too (scripts/build_trip_class_target.py; ADR-0205).
    # tier="hard" (feature #224 task 6, flipped from the original "soft"): the SOFT tier
    # missed its SrV Mobilitaetsquote target (synthetic immobility ~26.5% vs. SrV
    # target ~11.2%, the largest single SrV gap of all Kreis controls). Registering
    # trip_class HARD classifies its rendered KREIS control columns into the
    # "kreis_hard" importance group (control_spec.IMPORTANCE_PROFILES), par with
    # economic_status/number_of_cars/work_participation/leisure_participation/
    # education_participation, so the control is no longer allowed to yield gracefully
    # to the Zensus backbone in small cells. This is a deliberate BEHAVIOUR CHANGE,
    # verified by the Task-8 smoke of the 2026-07 feature #224 plan.
    KreisAttributeControl(
        name="trip_class",
        seed_column="trip_class",
        level="person",
        categories=(("0", "== 0"), ("1_2", "== 1"), ("3_4", "== 2"), ("5plus", "== 3")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_trip_class_by_kreis.csv",
        target_columns=("trips_0", "trips_1_2", "trips_3_4", "trips_5plus"),
        tier="hard",
    ),
    # employment_status x Kreis control (feature #172, task 4): the second PERSON-level
    # entry. seed_column employment_status is the P_BKAT-derived seven-class string
    # (attributes.map_employment_status), assigned to ALL persons including <14 (0%
    # structural missing). Its committed blended target (MiD P9 x SrV V_ERW, tasks 1-3)
    # reports shares over the MiD P9 / SrV base of persons aged 14+ ONLY. min_age=14
    # restricts BOTH the rendered seed expression (control_spec.attribute_kreis_controls
    # AND-s in "(persons.HP_ALTER >= 14)") and the per-Kreis person total this control's
    # category counts partition (stage.person_total_by_kreis_min_age) to that same 14+
    # universe -- omitting either half would let <14 children distort
    # nicht_erwerbstaetig (the #97 universe trap this mirrors).
    KreisAttributeControl(
        name="employment_status",
        seed_column="employment_status",
        level="person",
        categories=tuple((k, f"== '{k}'") for k in _EMP_STATUS_CATEGORIES),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_employment_status_by_kreis.csv",
        target_columns=_EMP_STATUS_CATEGORIES,
        tier="soft",
        min_age=14,
    ),
    # pt_ticket_group x Kreis control (issue #321): the PT-subscription entry. seed_column
    # pt_ticket_group is the THREE-group collapse of the resolved pt_subscription_type
    # (attributes.map_pt_ticket_group), derived onto the seed on both seed paths exactly
    # like employment_status. Three groups and not the nine P24.1 categories because
    # BraunschweigPtCostModel.calculateCost_MU returns 0.0 for every flatrate holder: the
    # four flatrate types are simulation-equivalent and the non-flatrate split has no
    # simulation effect, so 9 x 8 Kreise = 72 control columns would mostly steer
    # simulation-neutral structure. deutschlandticket stays its own group because it is the
    # only flatrate category with a second committed survey and the natural policy lever.
    #   * tier SOFT, not hard: the MiD P24.1 Deutschlandticket component sits ~4pp above
    #     the committed SrV figure, so the MiD flatrate aggregate may be biased high. A
    #     hard control would force a level the evidence does not pin down; soft shrinks
    #     toward the region row instead.
    #   * min_age=14: P24.1 is an "ab 14 Jahre" table, so BOTH the seed expression and the
    #     per-Kreis person total it partitions are restricted to 14+ (the #97 trap).
    #   * The target is MiD-only -- see the CSV header and ADR-0060 for why SrV is a
    #     corridor check here rather than a target.
    KreisAttributeControl(
        name="pt_ticket_group",
        seed_column="pt_ticket_group",
        level="person",
        categories=tuple((g, f"== '{g}'") for g in PT_TICKET_GROUPS),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_pt_ticket_group_by_kreis.csv",
        target_columns=PT_TICKET_GROUPS,
        tier="soft",
        min_age=14,
    ),
    # pt_ticket_group4 x Kreis control (issue #329): the four-group variant.
    # never_pt is split out of not_flatrate so the balancer cannot concentrate
    # never-PT persons where PT supply is best (+16.17pp Braunschweig-Stadt in the
    # 2026-08-20 100% run). REPLACES pt_ticket_group when its toggle is on (see
    # source_resolution.active_kreis_entries) -- both control the same marginal at
    # different resolutions and must never run together. Reference-fidelity fix:
    # the within-not_flatrate split has NO simulation effect (ADR-0089's statement
    # stands; only the hasPtSubscription boolean reaches the fare model). Blended
    # MiD P24.1 x SrV E_OEV_FK target (no_answer renormalized out; SrV -8 = never,
    # SrV 60 Freifahrtberechtigung = occasional). tier SOFT + min_age=14: mirrors
    # pt_ticket_group's reasoning verbatim.
    KreisAttributeControl(
        name="pt_ticket_group4",
        seed_column="pt_ticket_group4",
        level="person",
        categories=tuple((g, f"== '{g}'") for g in PT_TICKET_GROUPS4),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_pt_ticket_group4_by_kreis.csv",
        target_columns=PT_TICKET_GROUPS4,
        tier="soft",
        min_age=14,
    ),
    # work_participation x Kreis control (feature #224, task 4): the third PERSON-level
    # entry. seed_column work_participation is the 0/1 has-a-work-trip flag
    # (attributes.map_work_participation from mid.compute_has_work_trip / mid's Wege
    # table), assigned to ALL persons (no age restriction; the SrV target reports
    # shares over the full weighted-person universe). The committed target
    # (target2026_work_participation_by_kreis.csv) is built PURELY from the SrV 2023
    # Braunschweig+RGB participation aggregate (scripts/build_participation_target.py;
    # NO MiD blending), mirroring the trip_class target's construction:
    #   (1) DECISION (level anchoring): the synthetic distribution is anchored to the
    #       SrV level (regional survey = regional behaviour authority).
    #   (2) ASSUMPTION (Wolfsburg): 03103 (not covered by SrV) uses the SrV region
    #       total directly (scripts/build_participation_target.py states the rule).
    # tier="hard": unlike employment_status (soft, yields gracefully to the Zensus
    # backbone in small cells), work_participation is registered HARD so its importance
    # is classified into the "kreis_hard" group (control_spec.IMPORTANCE_PROFILES)
    # alongside economic_status/number_of_cars. (trip_class was also SOFT here but was
    # promoted to HARD by feature #224 task 6 -- see its entry's own comment above.)
    KreisAttributeControl(
        name="work_participation",
        seed_column="work_participation",
        level="person",
        categories=(("yes", "== 1"), ("no", "== 0")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_work_participation_by_kreis.csv",
        target_columns=("work_yes", "work_no"),
        tier="hard",
    ),
    # leisure_participation / education_participation x Kreis controls (feature #224
    # task 5): the fourth and fifth PERSON-level entries. Identical shape to
    # work_participation -- same seed machinery (attributes.map_participation from
    # mid.compute_has_purpose_trip / mid's Wege table), parametrized by purpose rather
    # than duplicated (mid.PARTICIPATION_W_ZWECK: leisure={7}, education={3, 11, 12}).
    # Their committed targets (target2026_leisure_participation_by_kreis.csv /
    # target2026_education_participation_by_kreis.csv) are built PURELY from the SAME
    # SrV 2023 Braunschweig+RGB participation aggregate (scripts/build_participation_
    # target.py --purpose {leisure,education}; NO MiD blending), mirroring the
    # work_participation target's construction and the same two documented decisions:
    #   (1) DECISION (level anchoring): the synthetic distribution is anchored to the
    #       SrV level (regional survey = regional behaviour authority).
    #   (2) ASSUMPTION (Wolfsburg): 03103 (not covered by SrV) uses the SrV region
    #       total, the SAME convention as target2026_work_participation. A MiD-ratio
    #       transfer for leisure was backtested and not adopted (ADR-0205).
    # tier="hard": mirrors work_participation (registered hard, not soft like
    # employment_status), so both are classified into the "kreis_hard" importance group.
    KreisAttributeControl(
        name="leisure_participation",
        seed_column="leisure_participation",
        level="person",
        categories=(("yes", "== 1"), ("no", "== 0")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_leisure_participation_by_kreis.csv",
        target_columns=("leisure_yes", "leisure_no"),
        tier="hard",
    ),
    KreisAttributeControl(
        name="education_participation",
        seed_column="education_participation",
        level="person",
        categories=(("yes", "== 1"), ("no", "== 0")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_education_participation_by_kreis.csv",
        target_columns=("education_yes", "education_no"),
        tier="hard",
    ),
    # escort_participation x Kreis control (issue #227): the sixth PERSON-level entry.
    # Identical shape to work/leisure/education_participation -- same seed machinery
    # (attributes.map_participation from mid.compute_has_purpose_trip), parametrized by
    # purpose. mid.PARTICIPATION_W_ZWECK["escort"] = {6}: the ACTIVE escort leg only
    # (W_ZWECK 6, Bringen/Holen); the PASSIVE leg (W_ZWECK 13, the escorted minors' own
    # trips) is deliberately excluded to match the SrV target universe (E_ZWECK_9 == 6
    # codes only the escorter's trip) -- see the PARTICIPATION_W_ZWECK comment. The
    # committed target (target2026_escort_participation_by_kreis.csv) is built PURELY
    # from the SAME SrV 2023 Braunschweig+RGB participation aggregate
    # (scripts/build_participation_target.py --purpose escort; NO MiD blending), with
    # the same two documented decisions as the other three (SrV level anchoring;
    # Wolfsburg = SrV region total; a MiD-ratio transfer for Wolfsburg was backtested
    # and not adopted, ADR-0205). tier="hard": mirrors work/leisure/education, so it
    # is classified into the "kreis_hard" importance group.
    # HONEST CAVEAT (issue #227): the SrV-vs-MiD escort gap is small (~+2.8pp per the
    # issue-#227 measurement on the MiD donor; the MiD side is not committed in-repo,
    # only the SrV 9.9% side is) and the #224 importance sweep showed participation
    # fit is donor/feasibility-bound -- expect partial attainment, as for
    # work_participation.
    KreisAttributeControl(
        name="escort_participation",
        seed_column="escort_participation",
        level="person",
        categories=(("yes", "== 1"), ("no", "== 0")),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_escort_participation_by_kreis.csv",
        target_columns=("escort_yes", "escort_no"),
        tier="hard",
    ),
    # work_by_employment x Kreis control (Plan B, issue #368, ADR-0109): REPLACES
    # work_participation by default (source_resolution.active_kreis_entries raises if both
    # are "on"). Four MECE labels over persons 14+ (WORK_BY_EMPLOYMENT_MIN_AGE_YEARS, the
    # employment_status universe) cross employment status (employed iff
    # attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES) with whether the realised plan
    # contains a direct work leg (mid.participation.derive_work_by_employment_seed). The
    # all-persons work_participation control constrained the wrong persons: employed
    # persons with a work trip were 58.4 % against the SrV target 67.5 %, and pensioners
    # 7.8 % against 1.8 % (arm-3 run manifest plan-structure-fix-arm3-100pct-2026-09-07).
    # The committed target (scripts/build_participation_universe_targets.py) is the
    # employment_status margin x SrV conditional work-trip rate per employment class.
    # tier="hard": classified into the "kreis_hard" importance group, alongside the other
    # participation-family entries. min_age must read WORK_BY_EMPLOYMENT_MIN_AGE_YEARS (not
    # the literal 14) so this entry and the seed derivation's universe log cannot state
    # different bounds (controller ruling R6).
    KreisAttributeControl(
        name="work_by_employment",
        seed_column="work_by_employment",
        level="person",
        categories=tuple((k, f"== '{k}'") for k in WORK_BY_EMPLOYMENT_CATEGORIES),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_work_by_employment_by_kreis.csv",
        target_columns=WORK_BY_EMPLOYMENT_CATEGORIES,
        tier="hard",
        min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
    ),
    # education_0_5 / education_6_17 / education_18plus x Kreis controls (Plan B, issue
    # #368, ADR-0109): REPLACE education_participation by default (source_resolution.
    # active_kreis_entries raises if education_participation is "on" together with any of
    # the three). Three age-range universes sharing the SAME education_flag seed column
    # (mid.participation.derive_education_flag_seed) -- each is MECE (edu/noedu) within its
    # own band and partitions the census-exact band total (controls_builder.
    # person_total_by_kreis_age_range), so a single all-ages control cannot trade a missing
    # pupil against a surplus student (the #97 universe trap). The all-persons
    # education_participation control missed the age-specific levels: 6-17 was 84.3 %
    # against the SrV target 90.0 %, 0-5 was 73.4 % against 65.6 % (arm-3 run manifest
    # plan-structure-fix-arm3-100pct-2026-09-07). The committed targets (scripts/
    # build_participation_universe_targets.py) are built from the SAME SrV aggregate. Age
    # bounds are read from EDUCATION_AGE_BOUNDS, never re-listed (controller ruling R6), so
    # an entry name and its universe cannot drift apart.
    *(KreisAttributeControl(
        name=name,
        seed_column="education_flag",
        level="person",
        categories=tuple((k, f"== '{k}'") for k in EDUCATION_FLAG_CATEGORIES),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_{name}_by_kreis.csv",
        target_columns=EDUCATION_FLAG_CATEGORIES,
        tier="hard",
        min_age=lo,
        max_age=hi,
      ) for name, (lo, hi) in EDUCATION_AGE_BOUNDS.items()),
    # The four student entries (design A3 of the student layer, issue #140, ADR-0211). Person
    # level over their own age universe (STUDENT_AGE_BOUNDS), each with its own seed column
    # (mid.participation.derive_student_status_seed_columns). Their per-Kreis targets are COUNTS
    # built once per run by braunschweig.popsim.student_targets from the student level table and
    # committed SrV shares, never read through load_kreis_target: target_csv_relpath names the
    # level table, the one input, so the stage's validate token covers it, and target_columns
    # are the categories. Which of them are active, what the two education entries replace and
    # the refusals: source_resolution.active_kreis_entries.
    *(KreisAttributeControl(
        name=name,
        seed_column=name,
        level="person",
        categories=tuple((k, f"== '{k}'") for k in _STUDENT_ENTRY_CATEGORIES[name]),
        target_csv_relpath=_STUDENT_TARGET_INPUT_RELPATH,
        target_columns=_STUDENT_ENTRY_CATEGORIES[name],
        tier=_STUDENT_ENTRY_TIERS[name],
        min_age=lo,
        max_age=hi,
      ) for name, (lo, hi) in STUDENT_AGE_BOUNDS.items()),
    # work_time_class x Kreis control (issue #709, shift days, ADR-0219). Four MECE labels over
    # the universe of the work_by_employment control (persons 14+, no upper bound): the class of
    # the day the person really executes at the own workplace
    # (mid.participation.derive_work_time_class_seed); a person without a stay at the own
    # workplace is "other". The committed target (scripts/build_work_time_class_target.py) is the
    # work control's own work share x the SrV class share among the persons with a work trip of
    # the home district, shrunk towards the region. tier="hard" for the reason the trip-count
    # class was made hard; the two PopulationSim runs of the feature decide. Appended last so the
    # rendered order of every existing control is unchanged.
    KreisAttributeControl(
        name="work_time_class",
        seed_column="work_time_class",
        level="person",
        categories=tuple((k, f"== '{k}'") for k in WORK_TIME_CLASS_CATEGORIES),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_work_time_class_by_kreis.csv",
        target_columns=WORK_TIME_CLASS_CATEGORIES,
        tier="hard",
        min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
    ),
    # Own-workplace arrivals by employment status (#419). The remainder covers everyone
    # else aged 14+, including business-only workers and people without a work trip.
    KreisAttributeControl(
        name="own_work_by_status",
        seed_column="own_work_by_status",
        level="person",
        categories=tuple((k, f"== '{k}'") for k in OWN_WORK_BY_STATUS_CATEGORIES),
        target_csv_relpath=f"{_TARGET_DIR}/target2026_own_work_by_status_by_kreis.csv",
        target_columns=OWN_WORK_TARGETS,
        tier="soft",
        min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS,
    ),
)


# The role variant of the 18-to-29 student education entry (ADR-0228, issue #746): the same entry
# (name, seed column, universe, tier, input) with one cell pair per role of the non-students, so
# apprentices, pupils and the other non-students each get their own share of persons with an
# education day. It is not in REGISTRY: source_resolution.active_kreis_entries substitutes it for
# the registered entry while braunschweig.population.popsim.student_education_role_split is on,
# and every consumer reads the categories of the ACTIVE entry (catalog, KREIS table, seed, pairs).
STUDENT_EDUCATION_18_29_ROLE_ENTRY = replace(
    next(entry for entry in REGISTRY if entry.name == STUDENT_EDUCATION_18_29),
    categories=tuple((k, f"== '{k}'") for k in STUDENT_EDUCATION_18_29_ROLE_CATEGORIES),
    target_columns=STUDENT_EDUCATION_18_29_ROLE_CATEGORIES,
)


# The weekday variant of the own-workplace entry (#419, rule b): full-time and part-time
# visitors and non-visitors are split into Tue-Thu ("core") and Mon/Fri ("edge") diaries, as
# marginal workers already are. The first two slots carry the unsplit full-time and part-time
# totals of the target CSV (same five share columns) until split_main_weekdays runs per batch,
# exactly like marginal_core_own carries the unsplit marginal total. Not in REGISTRY:
# source_resolution.active_kreis_entries substitutes it while
# braunschweig.population.popsim.own_work_weekday_loss_split is on.
OWN_WORK_MAIN_WEEKDAY_CATEGORIES = (
    "full_time_core_own", "part_time_core_own", "marginal_core_own", "apprentice_own", "other",
    "marginal_edge_own", "marginal_core_other", "marginal_edge_other",
    "full_time_edge_own", "full_time_core_other", "full_time_edge_other",
    "part_time_edge_own", "part_time_core_other", "part_time_edge_other",
)
#: Recipient employment status -> label stem of the two split main statuses, in slot order.
OWN_WORK_MAIN_WEEKDAY_STEMS = {"vollzeit": "full_time", "teilzeit": "part_time"}
OWN_WORK_MAIN_WEEKDAY_ENTRY = replace(
    next(entry for entry in REGISTRY if entry.name == "own_work_by_status"),
    categories=tuple((k, f"== '{k}'") for k in OWN_WORK_MAIN_WEEKDAY_CATEGORIES),
)


# The apprentice extension of the weekday variant (#419 rule b for apprentices): the apprentice
# slot carries the unsplit apprentice total as apprentice_core_own until the batch split; three
# more cells hold the Mon/Fri visits and both non-visit groups. Substituted while
# braunschweig.population.popsim.own_work_weekday_loss_split_apprentices is also on.
OWN_WORK_APPRENTICE_WEEKDAY_CATEGORIES = (
    *(("apprentice_core_own" if label == "apprentice_own" else label) for label in OWN_WORK_MAIN_WEEKDAY_CATEGORIES),
    "apprentice_edge_own", "apprentice_core_other", "apprentice_edge_other",
)
OWN_WORK_APPRENTICE_WEEKDAY_STEMS = {**OWN_WORK_MAIN_WEEKDAY_STEMS, "in_ausbildung": "apprentice"}
OWN_WORK_APPRENTICE_WEEKDAY_ENTRY = replace(
    OWN_WORK_MAIN_WEEKDAY_ENTRY,
    categories=tuple((k, f"== '{k}'") for k in OWN_WORK_APPRENTICE_WEEKDAY_CATEGORIES),
)


def own_work_weekday_split_stems(entries: Sequence[KreisAttributeControl]) -> dict[str, str]:
    """``{employment status: label stem}`` split by diary weekday in the active own-work entry.

    Empty for the unsplit entry; the main statuses for the weekday variant; the main statuses and
    apprentices for its apprentice extension. Marginal workers are split in every variant and are
    not listed here.
    """
    for entry in entries:
        if entry.name != "own_work_by_status":
            continue
        labels = tuple(label for label, _ in entry.categories)
        if labels == OWN_WORK_APPRENTICE_WEEKDAY_CATEGORIES:
            return dict(OWN_WORK_APPRENTICE_WEEKDAY_STEMS)
        if labels == OWN_WORK_MAIN_WEEKDAY_CATEGORIES:
            return dict(OWN_WORK_MAIN_WEEKDAY_STEMS)
    return {}


def own_work_main_weekday_split(entries: Sequence[KreisAttributeControl]) -> bool:
    """True when the active ``entries`` carry a weekday variant of the own-workplace entry."""
    return bool(own_work_weekday_split_stems(entries))


def is_student_education_role_entry(entry: KreisAttributeControl) -> bool:
    """True when ``entry`` is the 18-to-29 student education entry with the role categories."""
    return (entry.name == STUDENT_EDUCATION_18_29
            and tuple(label for label, _ in entry.categories) == STUDENT_EDUCATION_18_29_ROLE_CATEGORIES)


def student_education_role_split(entries: Sequence[KreisAttributeControl]) -> bool:
    """True when the active ``entries`` carry the role variant of the 18-to-29 education entry."""
    return any(is_student_education_role_entry(entry) for entry in entries)


def student_education_18_29_labels(status, education_day, *, role_split: bool) -> np.ndarray:
    """The label of every person in the 18-to-29 student education entry.

    ``status`` is the person's OWN main status ``P_TAET`` as numbers (NaN where missing or
    unreadable), ``education_day`` whether the person's day holds an education leg. A student
    (``attributes.STUDENT_TAET``) is ``student_edu`` / ``student_noedu``. Without the role split every
    other person is ``other_edu`` / ``other_noedu``. With it an apprentice (``APPRENTICE_TAET``) is
    ``apprentice_*``, a pupil (``PUPIL_TAET``) ``pupil_*`` and every other non-student, a missing
    status included, ``other_*``. One rule for the seed (``mid.participation``) and the realised fit
    (``analysis.population_validation.participation_fit``), so the two cannot label differently.
    """
    status = np.asarray(status, dtype=float)
    edu = np.asarray(education_day, dtype=bool)
    student = status == STUDENT_TAET
    if not role_split:
        return np.select([student & edu, student, edu],
                         [STUDENT_LABEL_STUDENT_EDU, STUDENT_LABEL_STUDENT_NOEDU, STUDENT_LABEL_OTHER_EDU],
                         default=STUDENT_LABEL_OTHER_NOEDU)
    apprentice = status == APPRENTICE_TAET
    pupil = status == PUPIL_TAET
    return np.select(
        [student & edu, student, apprentice & edu, apprentice, pupil & edu, pupil, edu],
        [STUDENT_LABEL_STUDENT_EDU, STUDENT_LABEL_STUDENT_NOEDU, STUDENT_LABEL_APPRENTICE_EDU,
         STUDENT_LABEL_APPRENTICE_NOEDU, STUDENT_LABEL_PUPIL_EDU, STUDENT_LABEL_PUPIL_NOEDU,
         STUDENT_LABEL_OTHER_EDU],
        default=STUDENT_LABEL_OTHER_NOEDU)


def _shrunk_shares(ctl: KreisAttributeControl, target_df: pd.DataFrame, prior_n: float) -> pd.DataFrame:
    """Per-Kreis category shares (rows sum to 1), Dirichlet-shrunk toward the region-aggregate row."""
    cols = list(ctl.target_columns)
    agg = target_df[target_df["ars5"].astype(str).isin(_AGG_ARS5)]
    if agg.empty:
        raise ValueError(f"target for {ctl.name}: no region-aggregate row {_AGG_ARS5} for shrinkage prior.")
    agg_vec = agg.iloc[0][cols].to_numpy(dtype=float)
    agg_share = agg_vec / agg_vec.sum()
    rows = []
    for _, r in target_df.iterrows():
        raw = r[cols].to_numpy(dtype=float)
        total = raw.sum()
        if str(r["ars5"]) in _AGG_ARS5 or prior_n <= 0.0:
            share = raw / total if total > 0 else agg_share.copy()
        else:
            share = (raw + prior_n * agg_share) / (total + prior_n)
        rows.append({"ars5": str(r["ars5"]), **dict(zip(cols, share))})
    return pd.DataFrame(rows)


def round_count(value: float) -> int:
    """The whole number of persons or households a KREIS target row partitions.

    Python's ``round`` (halves to the even neighbour), the one rounding convention of every KREIS
    entry: :func:`attribute_kreis_count_table` rounds each per-Kreis total with it, and the count
    tables of the student entries (``braunschweig.popsim.student_targets``) round their student
    counts and row totals with it, so entries over the same universe partition the same number.
    """
    return int(round(float(value)))


def _largest_remainder(shares: np.ndarray, total: int) -> np.ndarray:
    if total <= 0:
        return np.zeros(len(shares), dtype=int)
    exact = shares * total
    floor = np.floor(exact).astype(int)
    rem = int(total - floor.sum())
    if rem > 0:
        floor[np.argsort(-(exact - floor))[:rem]] += 1
    return floor


def attribute_kreis_count_table(
    ctl: KreisAttributeControl,
    target_df: pd.DataFrame,
    hh_total_by_ars5: Mapping[str, float],
    *,
    prior_n: float = 0.0,
) -> pd.DataFrame:
    """Per-Kreis integer counts per category, summing to round(hh_total[k]); columns ARS_kreis +
    control_columns(ctl). Fail-fast if a Kreis is absent from the target (no under-constrained control)."""
    shares = _shrunk_shares(ctl, target_df, prior_n).set_index("ars5")
    cols = list(ctl.target_columns)
    out_cols = list(control_columns(ctl))
    out = []
    for ars5, hh_total in hh_total_by_ars5.items():
        key = str(ars5)
        if key not in shares.index:
            raise ValueError(f"attribute_kreis_count_table[{ctl.name}]: Kreis {key} absent from the target frame.")
        counts = _largest_remainder(shares.loc[key, cols].to_numpy(dtype=float), round_count(hh_total))
        if ctl.name == "own_work_by_status":
            # Reserve the derived fields. The core slots carry the unsplit totals until
            # split_marginal_weekdays (and split_main_weekdays for the weekday variant) runs
            # in each batch.
            counts = [*counts, *[0] * (len(out_cols) - len(counts))]
        out.append({"ARS_kreis": key, **dict(zip(out_cols, counts))})
    return pd.DataFrame(out)
