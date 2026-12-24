"""General day absence: the seeded two-stage state draw (issue #370, ADR-0110; issues #388, #425).

Every person gets ``day_absence_state`` in {present, absent_household, absent_individual}:

1. HOUSEHOLD stage -- with probability ``p_all_absent[size_class]`` (SrV, by household size) the
   whole household is away (family vacation, joint travel): ``absent_household``. NEITHER
   eligibility gate below applies here: a household leaving as a whole takes its escorter along.
2. INDIVIDUAL residual stage -- restricted to ELIGIBLE present persons. Eligibility is
   ``present & (household_size >= individual_stage_min_household_size) & ~escort_protected``
   (``household_size`` is the UNCLIPPED member count, not the capped ``household_size_class``;
   ``escort_protected`` is issue #425 / ADR-0110 Amendment 2 -- persons with an escort leg on their
   pre-assignment day, whose leg evidences presence at home, ADR-0104 Assumption 4). Per age band
   the SrV person-level rate ``r(a)`` minus what stage 1 already realised in that band, ``r_hh(a)``,
   gives a residual probability that every ELIGIBLE present person draws against. With the CODE
   defaults ``individual_stage_min_household_size=1`` AND no protection set, every present person
   is eligible and the residual is the PR #387 expression
   ``p_individual(a) = (r(a) - r_hh(a)) / (1 - r_hh(a))`` (clipped at 0, an overshoot is WARNED)
   kept BYTE-IDENTICAL in :func:`_residual_probability_legacy`; a higher threshold OR a non-empty
   protection set routes non-eligible persons out of the residual pool via the general
   :func:`_residual_probability_eligible` expression, WARNING when a band's target cannot be
   reached because the eligible pool is too small -- empty OR merely insufficient to cover the
   shortfall (issue #388: this is what makes the individual-stage residual scientifically
   defensible for households below the SrV-observed size at which the household-level clustering
   effect was measured). In expectation the per-band rates
   equal the SrV rates while the household clustering (56 % of absent persons in fully absent
   households) is reproduced by construction. Pure pandas/numpy; no file I/O apart from the
   reference loader.

With ``cell_rates`` and ``cells`` (issue #140, ADR-0212 amending ADR-0110) the individual stage runs
per CELL instead of per age band -- adult students by home area, the other adults by age band at the
non-student rate, the adults of unknown status and the persons under 18 by their band
(:mod:`braunschweig.synthesis.day_absence.cells`);
the household stage, the random stream and the gates are unchanged (see :func:`draw_absence`).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_absence import (ABSENCE_BY_AGE_TABLE, ABSENCE_HOUSEHOLD_TABLE, ADULT_MIN_AGE,
                                                  AGE_BAND_LABELS, ALL_BAND, HOUSEHOLD_SIZE_CLASS_TOP,
                                                  age_band, household_size_class)

logger = logging.getLogger(__name__)
_LOG_TAG = "[day absence]"

DAY_ABSENCE_SEED_OFFSET = 7351

STATE_PRESENT = "present"
STATE_ABSENT_HOUSEHOLD = "absent_household"
STATE_ABSENT_INDIVIDUAL = "absent_individual"
STATES = (STATE_PRESENT, STATE_ABSENT_HOUSEHOLD, STATE_ABSENT_INDIVIDUAL)
REASON_HOUSEHOLD = "household_draw"
REASON_INDIVIDUAL = "individual_draw"
REASON_PRESENT = "present"
REASON_DISABLED = "disabled"
ABSENCE_COLUMNS = ("person_id", "household_id", "day_absence_state", "age_band",
                   "household_size_class", "p_household", "p_individual", "reason")
#: Issue #140 (ADR-0212): the cell a person is drawn in on the cells path (see
#: :mod:`braunschweig.synthesis.day_absence.cells`); the frame of that path carries it after
#: ``ABSENCE_COLUMNS``, which keep their meaning (``age_band`` stays the person's age band).
CELL_COLUMN = "absence_cell"
CELL_ABSENCE_COLUMNS = ABSENCE_COLUMNS + (CELL_COLUMN,)
#: Age (years) below which a child may not stay at home without a present adult because of a far commuter's
#: absence (:func:`release_far_guardians`). ASSUMPTION of the far no-travel rule; the same child bound as
#: ``commute_day_state_reference.MID_CHILD_MAX_AGE``.
UNATTENDED_CHILD_AGE_LIMIT_YEARS = 14


def _check_reference_coverage(name: str, values: dict, expected_keys: set, *, allow_nan: bool = False) -> None:
    """Raise unless ``values`` covers exactly ``expected_keys`` with every rate in [0, 1].

    Called from :meth:`AbsenceReference.__post_init__` so an incomplete or out-of-range reference
    fails at construction rather than surfacing later as a silently mapped NaN inside the
    probability draw (the "scalar-default-when-map-missing" pattern CLAUDE.md forbids). With
    ``allow_nan=True`` a NaN VALUE is accepted (used only for ``p_absent_person_by_size``, a
    REPORTING reference where an empty size class legitimately has no rate) -- a missing KEY is
    never accepted either way, NaN is a valid value, not a substitute for an absent key.
    """
    missing = sorted(expected_keys - set(values), key=str)
    extra = sorted(set(values) - expected_keys, key=str)
    if missing or extra:
        raise ValueError(f"{_LOG_TAG} {name} must cover exactly {sorted(expected_keys, key=str)}; "
                         f"missing {missing}, unexpected {extra}")
    out_of_range = {k: v for k, v in values.items()
                    if not ((allow_nan and pd.isna(v)) or (0.0 <= float(v) <= 1.0))}
    if out_of_range:
        bound = "NaN or in [0, 1]" if allow_nan else "in [0, 1]"
        raise ValueError(f"{_LOG_TAG} {name} values must be {bound}; out of range: {out_of_range}")


def _map_size_class_probability(size_classes: pd.Series, table: dict) -> pd.Series:
    """Map ``household_size_class`` -> ``p_all_absent_by_size``; raise on an uncovered class.

    ``AbsenceReference`` is a frozen dataclass, but its dict fields stay mutable after
    construction, so this is a second, point-of-use guard against the same missing-key failure
    mode ``__post_init__`` already checks: a plain ``Series.map`` would turn a missing size class
    into a silent NaN (``NaN < probability`` is False, so the household would be "never absent"
    with no signal that anything went wrong); this raises instead.
    """
    mapped = size_classes.map(table).astype(float)
    if mapped.isna().any():
        missing = sorted(set(size_classes[mapped.isna()].unique().tolist()))
        raise ValueError(f"{_LOG_TAG} p_all_absent_by_size has no rate for household size "
                         f"class(es) {missing}; every class 1..{HOUSEHOLD_SIZE_CLASS_TOP} must be covered")
    return mapped


@dataclass(frozen=True)
class AbsenceReference:
    """Household-size and age-band absence rates behind :func:`draw_absence`.

    ``p_absent_by_band`` must cover exactly ``AGE_BAND_LABELS`` and ``p_all_absent_by_size``
    exactly the size classes ``1..HOUSEHOLD_SIZE_CLASS_TOP``, every rate in [0, 1]; checked eagerly
    in ``__post_init__`` (see :func:`_check_reference_coverage`). ``p_absent_person_by_size``
    (issue #388) is the SrV PERSON-level absence rate per household size class -- a REPORTING
    reference only, used for the ``by_size_class`` diagnostics' ``reference_rate``/``delta_pp``, and
    NEVER consumed by the draw itself (unlike ``p_all_absent_by_size``); its values may be NaN
    (an empty size class in the source table), but every size class 1..HOUSEHOLD_SIZE_CLASS_TOP
    must still be a KEY.
    """
    p_absent_by_band: dict
    p_all_absent_by_size: dict
    p_absent_person_by_size: dict

    def __post_init__(self) -> None:
        _check_reference_coverage("p_absent_by_band", self.p_absent_by_band, set(AGE_BAND_LABELS))
        _check_reference_coverage("p_all_absent_by_size", self.p_all_absent_by_size,
                                  set(range(1, HOUSEHOLD_SIZE_CLASS_TOP + 1)))
        _check_reference_coverage("p_absent_person_by_size", self.p_absent_person_by_size,
                                  set(range(1, HOUSEHOLD_SIZE_CLASS_TOP + 1)), allow_nan=True)


def read_band_rates(srv_dir: str, columns=("p_absent",)) -> dict[str, dict[str, float]]:
    """``{column: {band: rate}}`` of ``srv2023_absence_by_age_band.csv``, read BY COLUMN NAME.

    The one reader of that table for the draw: :func:`load_absence_reference` takes ``p_absent`` and
    the cells path (:func:`braunschweig.synthesis.day_absence.cells.load_cell_reference`) also
    ``p_absent_non_student``. Raises ``ValueError`` on a missing column, a missing or repeated band
    of ``AGE_BAND_LABELS`` or a NaN rate; the ``all`` row is ignored.
    """
    by_age = pd.read_csv(os.path.join(srv_dir, ABSENCE_BY_AGE_TABLE), comment="#", encoding="utf-8")
    absent_columns = [column for column in ("band", *columns) if column not in by_age.columns]
    if absent_columns:
        raise ValueError(f"{_LOG_TAG} {ABSENCE_BY_AGE_TABLE} lacks the column(s) {absent_columns}")
    bands = by_age[by_age["band"] != ALL_BAND].set_index("band")
    repeated = sorted(set(bands.index[bands.index.duplicated()]))
    if repeated:
        raise ValueError(f"{_LOG_TAG} {ABSENCE_BY_AGE_TABLE} repeats band(s) {repeated}")
    rates = {}
    for column in columns:
        values = bands[column]
        missing = sorted(set(AGE_BAND_LABELS) - set(values.index))
        if missing or values.isna().any():
            raise ValueError(f"{_LOG_TAG} {ABSENCE_BY_AGE_TABLE} lacks a rate for band(s) "
                             f"{missing or values[values.isna()].index.tolist()} in column {column}")
        rates[column] = {band: float(values[band]) for band in AGE_BAND_LABELS}
    return rates


def load_absence_reference(srv_dir: str) -> AbsenceReference:
    """Read the two committed tables BY COLUMN NAME; raise on a missing band / size class."""
    p_absent_by_band = read_band_rates(srv_dir, ("p_absent",))["p_absent"]
    by_size = pd.read_csv(os.path.join(srv_dir, ABSENCE_HOUSEHOLD_TABLE), comment="#")
    sizes = by_size.set_index("size_class")["p_all_absent"]
    expected = list(range(1, HOUSEHOLD_SIZE_CLASS_TOP + 1))
    if sorted(sizes.index.tolist()) != expected or sizes.isna().any():
        raise ValueError(f"{_LOG_TAG} {ABSENCE_HOUSEHOLD_TABLE} must carry a rate for size classes {expected}")
    # Person-level reporting reference (issue #388): NaN IS accepted here (an empty size class
    # would report NaN), unlike p_all_absent_by_size above, which the household draw itself
    # consumes and which must therefore never be NaN. An older by-size table (pre-#388) has no
    # p_absent_person column at all; check its presence up front rather than let a bare KeyError
    # surface from the column lookup below.
    if "p_absent_person" not in by_size.columns:
        raise ValueError(f"{_LOG_TAG} {ABSENCE_HOUSEHOLD_TABLE} lacks the p_absent_person column "
                         "(added by issue #388); re-run scripts/extract_srv_absence.py to "
                         "regenerate the table with the person-level reporting reference")
    persons_by_size = by_size.set_index("size_class")["p_absent_person"]
    if sorted(persons_by_size.index.tolist()) != expected:
        raise ValueError(f"{_LOG_TAG} {ABSENCE_HOUSEHOLD_TABLE} must carry a p_absent_person entry "
                         f"for size classes {expected}")
    return AbsenceReference(p_absent_by_band=p_absent_by_band,
                            p_all_absent_by_size={int(k): float(v) for k, v in sizes.items()},
                            p_absent_person_by_size={int(k): float(v) for k, v in persons_by_size.items()})


def absent_person_ids(absence: pd.DataFrame) -> set:
    return set(absence.loc[absence["day_absence_state"] != STATE_PRESENT, "person_id"])


def release_far_guardians(persons: pd.DataFrame, absence: pd.DataFrame, far_ids) -> list:
    """The far-absent persons who must be at home instead, so that no child is left alone (issue #357).

    ``persons`` (``person_id``, ``household_id``, ``age``), ``absence`` (the frame of :func:`draw_absence`) and
    ``far_ids``, the persons a far commute keeps away. Someone is present if neither the general absence nor
    ``far_ids`` takes them away. A household needs a release if a child under
    :data:`UNATTENDED_CHILD_AGE_LIMIT_YEARS` is present, no adult (``ADULT_MIN_AGE`` or older) is present and
    ``far_ids`` holds an adult of it who is not away for a general reason. Of those adults the one with the lowest
    ``person_id`` is returned, one per household. A child who is alone through general absences only is not changed.
    """
    frame = persons[["person_id", "household_id", "age"]].merge(
        absence[["person_id", "day_absence_state"]], on="person_id", how="left", validate="one_to_one")
    if frame["day_absence_state"].isna().any():
        raise ValueError(f"{_LOG_TAG} {int(frame['day_absence_state'].isna().sum())} persons have no absence state")
    not_away = frame["day_absence_state"].eq(STATE_PRESENT)
    far = frame["person_id"].isin(far_ids)
    adult = frame["age"] >= ADULT_MIN_AGE
    child = frame["age"] < UNATTENDED_CHILD_AGE_LIMIT_YEARS
    household = frame["household_id"]
    unattended = household.isin(household[not_away & ~far & child]) & ~household.isin(household[not_away & ~far & adult])
    guardians = frame.loc[unattended & not_away & far & adult].sort_values("person_id")
    return guardians.drop_duplicates("household_id")["person_id"].tolist()


def count_far_absences(absence: pd.DataFrame, diagnostics: dict, far_person_ids) -> dict:
    """Account for the far commuters on top of the general absence; each person counts once.

    Writes ``combined_rate`` (general or far absence) and ``additional_far`` (far persons not away in general)
    into every entry of the reports ``by_band``, ``by_size_class`` and, on the cells path, ``by_cell`` of
    ``diagnostics``, and returns the totals ``far``, ``additional`` and ``combined``. All three reports stand beside
    SrV rates that cover general and far absence.
    """
    absent = absence["day_absence_state"] != STATE_PRESENT
    far = absence["person_id"].isin(far_person_ids)
    for report, column in (("by_band", "age_band"), ("by_size_class", "household_size_class"),
                           ("by_cell", CELL_COLUMN)):
        for label, entry in diagnostics.get(report, {}).items():
            in_unit = absence[column] == label
            entry["combined_rate"] = float((absent | far)[in_unit].mean()) if in_unit.any() else 0.0
            entry["additional_far"] = int((in_unit & far & ~absent).sum())
    return {"far": int(far.sum()), "additional": int((far & ~absent).sum()), "combined": int((absent | far).sum())}


def rate_text(entry: dict) -> str:
    """The rate of one cell, band or household size that belongs beside its reference rate, for a log line.

    With the joint far-commuter accounting the reference covers general AND far absence, so the combined rate comes
    first and the general one is named as a part of it.
    """
    general = f"{100 * entry['realised_rate']:.2f}%"
    if "combined_rate" not in entry:
        return general
    return f"{100 * entry['combined_rate']:.2f}% (general absence alone {general})"


def _residual_probability_legacy(target: float, realised_hh: float) -> float:
    """PR #387's residual expression, kept BYTE-IDENTICAL: ``(r - r_hh) / (1 - r_hh)``.

    Valid only for ``realised_hh < 1.0``; the caller (:func:`draw_absence`) guards the
    ``realised_hh == 1.0`` case (a band fully absorbed by the household stage) before calling this,
    exactly as PR #387 did, and clips the result to [0, 1] afterwards. Kept as its own untouched
    function, rather than folded into the general :func:`_residual_probability_eligible`, so the
    ``individual_stage_min_household_size == 1`` path (issue #388's CODE default) is provably
    byte-identical to the pre-#388 behaviour -- see the module tests comparing the two expressions
    on random inputs.
    """
    return (target - realised_hh) / (1.0 - realised_hh)


def _residual_probability_eligible(target_n: float, absent_hh_n: float, n_eligible: int) -> float:
    """General residual expression over the ELIGIBLE present-person pool only, clipped to [0, 1].

    ``clip((target_n - absent_hh_n) / n_eligible, 0, 1)`` when ``n_eligible > 0``, else ``0.0`` (no
    eligible present person can carry the residual; the caller WARNS in that case when the target
    could not otherwise be reached, see :func:`draw_absence`).

    Algebraically identical to :func:`_residual_probability_legacy` whenever every present person is
    eligible (``n_eligible == n_band - absent_hh_n``): substituting ``target_n = target * n_band``
    and ``realised_hh = absent_hh_n / n_band`` recovers the legacy ratio exactly --
    ``(target * n_band - absent_hh_n) / (n_band - absent_hh_n) == (target - realised_hh) /
    (1 - realised_hh)``. A unit test checks the two agree to 1e-12 on random inputs under that
    condition.
    """
    if n_eligible <= 0:
        return 0.0
    return float(min(max((target_n - absent_hh_n) / n_eligible, 0.0), 1.0))


def _person_cells(person_ids: pd.Series, cells: pd.Series, cell_rates: dict) -> np.ndarray:
    """The cell of every person of ``person_ids`` from ``cells`` (indexed by ``person_id``); raises.

    No fallback: a person without a cell, a cell for a person outside the frame, a duplicated person
    in ``cells`` or a cell without a rate in ``cell_rates`` raises, as does a rate that is NaN or
    outside [0, 1] (a missing rate must not become a silent NaN in the residual).
    """
    if cells.index.duplicated().any():
        raise ValueError(f"{_LOG_TAG} cells: {int(cells.index.duplicated().sum())} person_id(s) carry more "
                         "than one absence cell")
    mapped = person_ids.map(cells)
    if mapped.isna().any():
        raise ValueError(f"{_LOG_TAG} {int(mapped.isna().sum())}/{len(mapped)} persons have no absence cell; "
                         f"first person_ids {person_ids[mapped.isna()].head(5).tolist()}")
    extra = ~cells.index.isin(person_ids)
    if extra.any():
        raise ValueError(f"{_LOG_TAG} cells: {int(extra.sum())} person_id(s) are not in the persons frame; "
                         f"first {cells.index[extra][:5].tolist()}")
    without_rate = sorted(set(mapped) - set(cell_rates))
    if without_rate:
        raise ValueError(f"{_LOG_TAG} cell_rates has no rate for the cell(s) {without_rate}")
    _check_reference_coverage("cell_rates", cell_rates, set(cell_rates))
    return mapped.astype(object).to_numpy()


def draw_absence(persons: pd.DataFrame, reference: AbsenceReference, rng: np.random.RandomState, *,
                 household_stage: bool = True, individual_stage_min_household_size: int = 1,
                 escort_protected_person_ids=None, cell_rates: dict | None = None,
                 cells: pd.Series | None = None, far_person_ids=None) -> tuple[pd.DataFrame, dict]:
    """Two-stage seeded draw over ``persons`` (``person_id``, ``household_id``, ``age``).

    Optional ``far_person_ids`` reserve absence slots before the individual
    stage. The exported state remains general absence only. Combined rates
    include each far commuter exactly once, including household overlaps.

    Row order of ``persons`` does not matter (sorted internally); the draw sequence is
    households (sorted by household_id) then persons (sorted by household_id, person_id).
    Raises ``ValueError`` on a missing age (a person that cannot be banded cannot be drawn).

    ``individual_stage_min_household_size`` (issue #388, CODE default 1 -- today's behaviour) gates
    who is ELIGIBLE for the individual residual stage: ``eligible = present & (household_size >=
    individual_stage_min_household_size)``, where ``household_size`` is the UNCLIPPED member count
    (not the capped ``household_size_class``). The person draw vector ``u_ind`` is still drawn for
    ALL persons exactly as before -- eligibility is applied as a MASK on top of it, never by
    skipping the draw -- so the random stream a downstream person consumes never shifts merely
    because of who is eligible. At the default ``1`` every present person is eligible and the
    residual is computed with :func:`_residual_probability_legacy` (byte-identical to PR #387); at
    any higher threshold the residual is computed with the general
    :func:`_residual_probability_eligible` over the eligible pool only, and a band whose eligible
    pool is too small to cover the shortfall (``target_n - absent_hh_n > n_eligible``, which
    includes -- but is not limited to -- an EMPTY eligible pool) logs a WARNING naming the
    shortfall rather than silently under-shooting; ``diagnostics["n_bands_unreachable"]`` counts
    how many bands this happened to.

    ``escort_protected_person_ids`` (issue #425, ADR-0110 Amendment 2, CODE default ``None`` =
    no protection, byte-identical to today) is a SECOND eligibility gate on the individual stage
    only: a person in it is never drawn ``absent_individual`` (an escort leg on the reporting day
    evidences presence, ADR-0104 Assumption 4), but stays drawable by the HOUSEHOLD stage -- a
    household that leaves as a whole takes its escorter along and strands nobody. Any non-empty
    set forces the general eligible-pool residual formula even at
    ``individual_stage_min_household_size == 1``, because the legacy expression assumes every
    present person is eligible. ``diagnostics["n_persons_escort_protected"]`` counts the present
    persons the escort gate ALONE removed (those the size gate had not already removed), and
    ``diagnostics["n_persons_ineligible_household_size"]`` the size gate's own removals, so the two
    gates are observable separately while ``n_persons_ineligible_individual_stage`` keeps its
    union meaning. Both escort counts are MARGINAL-effect counts, not population counts: they hold
    the persons the escort gate ALONE removed, so ``size + escort == union`` holds exactly even
    when a person is both a single and an escorter. The same definition applies per band, in
    ``by_band[a]["n_escort_protected"]``. A non-empty protection set that matches NO person in the
    frame WARNS (an empty join is a defect signal, not a result -- CLAUDE.md "no silent fallbacks").

    ``cell_rates`` and ``cells`` (issue #140, ADR-0212 amending ADR-0110; both ``None`` by default =
    the draw above, byte-identical) replace the age bands of the individual stage by CELLS:
    ``cells`` gives every person a cell (``Series`` indexed by ``person_id``, built by
    :func:`braunschweig.synthesis.day_absence.cells.assign_cells`) and ``cell_rates`` the person-level
    rate of each cell. Everything else is unchanged: the household stage, the two uniform draw
    vectors in the same order for all persons, the eligibility gates, the formula selection (the
    legacy expression at minimum household size 1 without protection, the eligible-pool expression
    otherwise) and the overshoot and unreachable warnings, now per cell. A cell drawn at the rate of
    a band over the same persons therefore gives the band draw bit for bit. The frame gains the
    column :data:`CELL_COLUMN`; the diagnostics gain ``by_cell`` (the keys of a ``by_band`` entry)
    and count ``n_cells_overshoot`` / ``n_cells_unreachable`` in place of the band counts.
    ``by_band`` stays as a REPORT: its ``reference_rate`` is the band's SrV rate of all persons, which
    the cells path does not target, and its ``residual_p`` is the residual of the cell named like the
    band when it holds the whole band (the bands under 18), NaN for a band drawn in several cells.
    """
    if (cell_rates is None) != (cells is None):
        raise ValueError(f"{_LOG_TAG} cell_rates and cells must be given together (both or neither)")
    missing = [c for c in ("person_id", "household_id", "age") if c not in persons.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} persons frame is missing {missing}")
    p = persons[["person_id", "household_id", "age"]].sort_values(["household_id", "person_id"]).reset_index(drop=True)
    if p["person_id"].duplicated().any():
        raise ValueError(f"{_LOG_TAG} duplicated person_id in the persons frame")
    band = age_band(p["age"])
    n_missing_age = int(band.isna().sum())
    if n_missing_age:
        raise ValueError(f"{_LOG_TAG} {n_missing_age} persons have no age and cannot be assigned an "
                         "absence band; the enriched persons frame must carry a numeric age for everyone")
    p["age_band"] = band.values
    sizes = p.groupby("household_id")["person_id"].transform("size")
    p["household_size_class"] = household_size_class(sizes.values)
    # UNCLIPPED member count (issue #388), distinct from the capped household_size_class above:
    # the individual-stage eligibility rule compares against the true household size, so a
    # household of e.g. 7 members is not conflated with one of exactly HOUSEHOLD_SIZE_CLASS_TOP.
    household_size = sizes.to_numpy()

    households = p.drop_duplicates("household_id")[["household_id", "household_size_class"]].reset_index(drop=True)
    p_hh = (_map_size_class_probability(households["household_size_class"], reference.p_all_absent_by_size)
            if household_stage else pd.Series(0.0, index=households.index))
    u_hh = rng.random_sample(len(households))
    hh_absent = pd.Series(u_hh < p_hh.to_numpy(), index=households["household_id"].values)
    p["p_household"] = (_map_size_class_probability(p["household_size_class"], reference.p_all_absent_by_size)
                        if household_stage else 0.0)
    is_hh_absent = p["household_id"].map(hh_absent).astype(bool).to_numpy()
    # Eligibility for the individual residual stage (issue #388): a MASK on top of "present", never
    # a change to who is drawn -- u_ind below is still drawn for every person regardless.
    is_present = ~is_hh_absent
    size_ok = household_size >= individual_stage_min_household_size
    # Escort protection (issue #425): a second MASK on the individual stage, same discipline --
    # u_ind is still drawn for everyone below. Empty when no set is given.
    protected_ids = set(escort_protected_person_ids) if escort_protected_person_ids is not None else set()
    is_escort_protected = p["person_id"].isin(protected_ids).to_numpy()
    if protected_ids and not is_escort_protected.any():
        # A non-empty set that joins NOBODY leaves the gate silently inert -- every count reads 0
        # and the rate line reads "0/N (0.00%)", indistinguishable from a correctly inert gate.
        # CLAUDE.md "no silent fallbacks": an empty join is a defect signal, not a result.
        logger.warning("%s escort protection was given %d person id(s) but matched 0 persons in the "
                       "persons frame -- almost certainly a person_id dtype or key mismatch, not a "
                       "population in which nobody escorts; the gate is INERT for this draw.",
                       _LOG_TAG, len(protected_ids))
    is_eligible = is_present & size_ok & ~is_escort_protected
    # Reserve far commuters once, even in a household already away. Keep the
    # general state separate: commute_day_state is the source of far absences.
    far = p.person_id.isin([] if far_person_ids is None else far_person_ids).to_numpy()
    if far_person_ids is not None:
        if far.sum() != len(far_person_ids) or (far & is_escort_protected).any():
            raise ValueError("Invalid, duplicate or escort-protected far commuter")
        is_eligible &= ~far
    # Present persons the escort gate ALONE removes (the size gate had not already removed them).
    is_escort_removed = is_present & size_ok & is_escort_protected

    # The units the individual residual is computed for: the age bands, or the cells (issue #140).
    # The loop body is the same for both, so a cell holding exactly the persons of a band at the
    # band's rate yields the band's residual bit for bit.
    if cells is None:
        unit_noun, unit_column = "band", "age_band"
        unit_targets = {label: reference.p_absent_by_band[label] for label in AGE_BAND_LABELS}
    else:
        p[CELL_COLUMN] = _person_cells(p["person_id"], cells, cell_rates)
        unit_noun, unit_column = "cell", CELL_COLUMN
        unit_targets = {label: float(rate) for label, rate in cell_rates.items()}

    residual_by_unit, by_unit, n_overshoot, n_unreachable = {}, {}, 0, 0
    for label, target in unit_targets.items():
        in_unit = (p[unit_column] == label).to_numpy()
        n_unit = int(in_unit.sum())
        absent_hh_n = int(is_hh_absent[in_unit].sum())
        realised_hh = float(absent_hh_n / n_unit) if n_unit else 0.0
        fixed_n = absent_hh_n + int((in_unit & far & is_present).sum())
        n_eligible = int(is_eligible[in_unit].sum())
        n_escort_removed = int(is_escort_removed[in_unit].sum())
        target_n = target * n_unit
        # An overshoot is realised_hh > target, checked directly rather than only via a negative
        # residual: at realised_hh == 1.0 (a band fully absorbed by the household stage) the
        # residual formula below is bypassed by the division-by-zero guard, so a residual-only
        # check would silently miss that case and never emit the mandatory WARNING.
        overshoot = (fixed_n / n_unit if n_unit else 0.0) > target
        if individual_stage_min_household_size == 1 and not protected_ids and fixed_n == absent_hh_n:
            # Byte-identical to PR #387: every present person is eligible when the threshold is 1
            # (household_size >= 1 always holds), so the legacy expression is kept verbatim
            # rather than routed through the general (algebraically equivalent, but not
            # necessarily bit-for-bit identical) eligible-pool formula below.
            residual = _residual_probability_legacy(target, realised_hh) if realised_hh < 1.0 else 0.0
            residual = float(min(max(residual, 0.0), 1.0))
        else:
            residual = _residual_probability_eligible(target_n, fixed_n, n_eligible)
        if overshoot:
            n_overshoot += 1
            logger.warning("%s %s %s: fixed absences %.2f%% > reference %.2f%% (overshoot); "
                           "residual set to 0", _LOG_TAG, unit_noun, label, 100 * fixed_n / n_unit, 100 * target)
        # Generalised unreachable-target check (final-review fix wave, Important finding 1): the
        # original condition only fired at n_eligible == 0, but a PARTIALLY filled eligible pool
        # under-shoots exactly the same way -- e.g. 1,000 singles + 10 couples at a 10% band rate
        # with individual_stage_min_household_size=2 clips the residual to 1.0 (every one of the
        # 20 eligible persons drawn absent) and still realises only ~2%, with nothing logged under
        # the old n_eligible == 0 check alone. `target_n - absent_hh_n > n_eligible` subsumes that
        # old check (n_eligible == 0 makes it `target_n > absent_hh_n`) and additionally catches
        # this partial-pool shortfall. Unreachable under individual_stage_min_household_size == 1
        # AND no escort protection, where n_eligible == n_band - absent_hh_n always (every present
        # person eligible), so target_n - absent_hh_n - n_eligible == target_n - n_band ==
        # n_band * (target - 1) <= 0. With escort protection (issue #425) that equality no longer
        # holds and this warning IS reachable at threshold 1 -- it is the guard ADR-0110
        # Amendment 2's band-tolerance row relies on.
        shortfall = target_n - fixed_n - n_eligible
        if shortfall > 0:
            n_unreachable += 1
            logger.warning("%s %s %s cannot reach its target: target_n=%.2f, fixed_n=%d, "
                           "n_eligible=%d (shortfall %.2f persons)", _LOG_TAG, unit_noun, label, target_n,
                           fixed_n, n_eligible, shortfall)
        residual_by_unit[label] = residual
        by_unit[label] = {"n": n_unit, "reference_rate": target, "realised_household_rate": realised_hh,
                          "residual_p": residual, "n_eligible_present": n_eligible,
                          "n_escort_protected": n_escort_removed}
    p["p_individual"] = p[unit_column].map(residual_by_unit).astype(float)
    u_ind = rng.random_sample(len(p))  # drawn for ALL persons, exactly as before; eligibility is a mask
    is_ind_absent = is_eligible & (u_ind < p["p_individual"].to_numpy())

    state = np.full(len(p), STATE_PRESENT, dtype=object)
    reason = np.full(len(p), REASON_PRESENT, dtype=object)
    state[is_hh_absent] = STATE_ABSENT_HOUSEHOLD
    reason[is_hh_absent] = REASON_HOUSEHOLD
    state[is_ind_absent] = STATE_ABSENT_INDIVIDUAL
    reason[is_ind_absent] = REASON_INDIVIDUAL
    p["day_absence_state"] = state
    p["reason"] = reason
    out = p[list(ABSENCE_COLUMNS) if cells is None else list(CELL_ABSENCE_COLUMNS)]

    absent = out["day_absence_state"] != STATE_PRESENT
    for label in by_unit:
        in_unit = out[unit_column] == label
        by_unit[label]["realised_rate"] = float(absent[in_unit].mean()) if in_unit.any() else float("nan")
    by_band = by_unit if cells is None else _band_report(out, reference, absent, is_hh_absent, is_eligible,
                                                         is_escort_removed, residual_by_unit)
    n_abs = int(absent.sum())
    # Vectorised over households (a per-household Python-level lambda does not scale to a full
    # population): a household is fully absent iff every member's `absent` flag is True.
    hh_all_absent = absent.groupby(out["household_id"]).transform("all")
    share_clustered = float((absent & hh_all_absent).sum() / n_abs) if n_abs else float("nan")

    # Ruling R11 (final-review fix wave): realised absence rate PER HOUSEHOLD SIZE CLASS,
    # reported for transparency only -- the model does NOT target a per-size person-level
    # absence rate (only the household-clustering share and the per-AGE-BAND rate are
    # targeted). Because the household stage marks a WHOLE household absent with one draw per
    # household regardless of its size, a single-person household is effectively drawn at the
    # household rate directly while a member of a large household needs many co-members to also
    # draw absent for the whole household to be marked -- so singles are systematically
    # OVER-absent and members of large households UNDER-absent relative to each other within a
    # band, even though the band-level rate still holds in expectation (ADR-0110 Assumptions).
    by_size_class = {}
    for size_class in range(1, HOUSEHOLD_SIZE_CLASS_TOP + 1):
        in_class = (out["household_size_class"] == size_class).to_numpy()
        n_class = int(in_class.sum())
        realised_rate = float(absent[in_class].mean()) if n_class else float("nan")
        # reference_rate is the SrV PERSON-level reporting reference (issue #388); NaN propagates
        # into delta_pp when either side is NaN (an empty class or an unfilled reference), never
        # substituted with a default -- see AbsenceReference.p_absent_person_by_size.
        reference_rate = float(reference.p_absent_person_by_size[size_class])
        by_size_class[size_class] = {
            "n": n_class,
            "realised_rate": realised_rate,
            "reference_rate": reference_rate,
            "delta_pp": 100.0 * (realised_rate - reference_rate),
        }

    n_persons_ineligible_individual_stage = int((is_present & ~is_eligible).sum())
    n_persons_ineligible_household_size = int((is_present & ~size_ok).sum())
    n_persons_escort_protected = int(is_escort_removed.sum())
    diagnostics = {"n_persons": int(len(out)), "n_households": int(len(households)),
                   "n_absent_household": int(is_hh_absent.sum()), "n_absent_individual": int(is_ind_absent.sum()),
                   "n_absent_total": n_abs, "share_absent_total": float(n_abs / max(len(out), 1)),
                   "share_absent_in_fully_absent_households": share_clustered,
                   **({"n_bands_overshoot": n_overshoot, "n_bands_unreachable": n_unreachable} if cells is None
                      else {"n_cells_overshoot": n_overshoot, "n_cells_unreachable": n_unreachable}),
                   "household_stage": bool(household_stage),
                   "individual_stage_min_household_size": int(individual_stage_min_household_size),
                   "n_persons_ineligible_individual_stage": n_persons_ineligible_individual_stage,
                   "n_persons_ineligible_household_size": n_persons_ineligible_household_size,
                   "n_persons_escort_protected": n_persons_escort_protected,
                   "by_band": by_band, "by_size_class": by_size_class,
                   **({} if cells is None else {"by_cell": by_unit})}
    if far_person_ids is not None:
        diagnostics["joint"] = count_far_absences(out, diagnostics, far_person_ids)
    logger.info("%s %d/%d persons absent (%.2f%%): %d by the household stage, %d by the individual stage; "
                "%.1f%% of absent persons live in a fully absent household; per band %s; per household size "
                "class (REPORTED, not targeted -- see ADR-0110 Assumptions) %s", _LOG_TAG, n_abs,
                len(out), 100.0 * diagnostics["share_absent_total"], diagnostics["n_absent_household"],
                diagnostics["n_absent_individual"], 100.0 * share_clustered if n_abs else float("nan"),
                {b: f"{rate_text(v)} vs {100 * v['reference_rate']:.2f}% "
                    f"(n_eligible={v['n_eligible_present']})" for b, v in by_band.items()},
                {sc: f"{rate_text(v)} (n={v['n']})" for sc, v in by_size_class.items()})
    if cells is not None:
        logger.info("%s cells path: the rates above per band are REPORTED, not targeted; drawn per cell %s",
                    _LOG_TAG, {c: f"{rate_text(v)} vs {100 * v['reference_rate']:.2f}% "
                                  f"(n={v['n']}, n_eligible={v['n_eligible_present']}, "
                                  f"residual_p={v['residual_p']:.6f})" for c, v in by_unit.items()})
    return out, diagnostics


def _band_report(out: pd.DataFrame, reference: AbsenceReference, absent: pd.Series, is_hh_absent: np.ndarray,
                 is_eligible: np.ndarray, is_escort_removed: np.ndarray, residual_by_cell: dict) -> dict:
    """``by_band`` of the cells path: the entries of the band path, as a report (issue #140).

    ``reference_rate`` is the band's SrV rate of all persons (``reference.p_absent_by_band``), which
    the cells path does not target; ``residual_p`` is the residual of the cell named like the band when
    that cell holds every person of the band (the bands under 18 are their own cells), NaN for a band
    whose persons were drawn in several cells (an adult band: students, non-students and adults of
    unknown status).
    """
    by_band = {}
    for label in AGE_BAND_LABELS:
        in_band = (out["age_band"] == label).to_numpy()
        n_band = int(in_band.sum())
        absent_hh_n = int(is_hh_absent[in_band].sum())
        one_cell = label in residual_by_cell and bool((out[CELL_COLUMN].to_numpy()[in_band] == label).all())
        by_band[label] = {"n": n_band, "reference_rate": reference.p_absent_by_band[label],
                          "realised_household_rate": float(absent_hh_n / n_band) if n_band else 0.0,
                          "residual_p": float(residual_by_cell[label]) if one_cell else float("nan"),
                          "n_eligible_present": int(is_eligible[in_band].sum()),
                          "n_escort_protected": int(is_escort_removed[in_band].sum()),
                          "realised_rate": float(absent[in_band].mean()) if n_band else float("nan")}
    return by_band
