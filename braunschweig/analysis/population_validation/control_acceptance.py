"""Acceptance rule "a control meets its target" and the evaluation of two PopulationSim runs.

Issue #709 (shift days, ADR-0219 decision 11, measurement and acceptance): the work-time-class district control
is judged on two PopulationSim runs at one commit, the control off and on. This module holds the
pre-registered numeric rule (:func:`meets_target`), the realised fit of every ACTIVE district
control of a run (:func:`control_fit`), the number of different diaries behind the early and late
persons (:func:`diaries_behind`), the four acceptance points (:func:`evaluate_control_runs`) and the check
that the two runs form an OFF/ON pair at all (:func:`check_run_pair`, point 0).
It is a reusable analysis, not a synthesis step; ``scripts/evaluate_work_time_class_runs.py`` is its
command line.

Where the realised numbers come from: the synthetic population frames the run wrote (households and
persons), exactly as :mod:`participation_fit` does. PopulationSim's own summary files are not read
anywhere in this repository, so none is introduced here. A control is therefore judged on the
population AFTER everything that followed the solve (integerisation, member completion), which is
what the spec's rule asks for ("on the population as PopulationSim writes it").

HONESTY CAVEAT: the targets STEER the raking, so a met target is raking convergence, never
agreement with reality; the acceptance points test the mechanism and the existing controls'
robustness, not the survey.

District bases: PopulationSim solves the district controls on the KREIS geography of each run's
``geo_cross_walk.csv``, which puts every 100 m cell of a border-crossing 1 km parent into the parent's
dominant district (``popsim.folders.build_geo_crosswalk``); the stage output names the ACTUAL district of
the placed 100 m cell (``departement_id``, ``assembly.derive_zone_ids``). A margin compared with the
targets of the solve is therefore counted on the solve geography (:data:`DISTRICT_BASIS_SOLVE`,
:func:`read_solve_crosswalk`); an observational comparison (the census school mix of point 2, the diaries
of point 3) on the actual home district (:data:`DISTRICT_BASIS_HOME`). Every fit and acceptance row names
its basis in ``district_basis``.

Units: all shares are FRACTIONS (as every table of this plan stores them); the rule converts to
percentage points itself, and the ``value`` / ``bound`` columns of the acceptance table are named
in their ``unit`` column.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from braunschweig.popsim import control_spec as cs
from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.merge import DEFAULT_OUTPUT_NAME

LOGGER = logging.getLogger("braunschweig.analysis.control_acceptance")

#: The rule of ADR-0219 decision 11: ``|realised - target| <= min(CAP, max(FLOOR, RELATIVE x target))``, in
#: percentage points; ``MEETS_TARGET_RELATIVE`` is a fraction of the target share.
MEETS_TARGET_FLOOR_PP, MEETS_TARGET_RELATIVE, MEETS_TARGET_CAP_PP = 0.3, 0.10, 1.0
#: Acceptance point 3: the effective number of executed diaries behind the early and the late persons
#: of every district.
MIN_EFFECTIVE_DIARIES = 30.0
#: Numerical slack of the bound comparison (percentage points): 100 x a float difference of two
#: shares can sit a few ulp over an exact bound.
_BOUND_SLACK_PP = 1e-9

#: The control of the feature, and the classes whose diaries acceptance point 3 counts.
WORK_TIME_CLASS_CONTROL = "work_time_class"
DIARY_CLASSES = ("early", "late")
#: Prefix of the three school-degree controls (``control_spec.tier3_controls``), acceptance point 2.
SCHOOL_CONTROL_PREFIX = "schulabschluss_"
#: ``tier`` of a margin that is no registry entry (the Tier-3 census controls).
CENSUS_TIER = "tier3"

#: Columns of the margins table; a margin is one (district, control, category) the solve used.
#: ``active`` is False for a margin that was NOT a control of the solve (the school-degree margins when
#: the census controls of tier 3 are off): it is then a measurement against the census, not a used control.
#: ``target_share`` is the share the judgement uses (the solve's own share after
#: :func:`apply_solve_targets`), ``file_share`` the share of the committed target file (for the
#: school-degree margins: the census share). ``reason`` makes a margin unusable; ``note`` is provenance
#: that does not (e.g. a student margin judged on the batch targets because the optional student
#: targets file was not given).
MARGIN_COLUMNS = ("ars5", "control", "category", "level", "tier", "target_share", "file_share", "expression",
                  "base_expression", "min_age", "max_age", "reason", "active", "note")
#: Columns of the fit table: the margin plus what was realised. ``realised_share`` / ``n_units`` /
#: ``meets_target`` are counted on the district basis named in ``district_basis`` (the solve geography when
#: the population carries it, :func:`control_fit`); ``realised_share_home`` / ``n_units_home`` always on the
#: actual home district (``ars5``), the basis of the census comparison of point 2.
FIT_COLUMNS = (*MARGIN_COLUMNS, "realised_share", "n_units", "meets_target", "realised_share_home", "n_units_home",
               "district_basis")
#: ``district_basis`` labels: the KREIS the solve's crosswalk gives the placed 100 m cell, or the actual
#: district of that cell (``departement_id``).
DISTRICT_BASIS_SOLVE = "solve district (KREIS of the placed 100 m cell in the run's geo_cross_walk.csv)"
DISTRICT_BASIS_HOME = "home district (departement_id of the placed 100 m cell)"
#: Person age columns, in the order they are looked for (the seed expressions use ``HP_ALTER``).
AGE_COLUMNS = ("HP_ALTER", "age")
#: Persons without a plan source key are not counted in :func:`diaries_behind`.
DIARY_COLUMNS = ("ars5", "category", "n_persons", "n_diaries", "n_effective_diaries")
#: ``target_basis``: what ``value`` / ``bound`` / ``passed`` are judged against (``solve`` = the shares the
#: run's own solve used, ``census`` = the census share of point 2). ``solve_value`` / ``solve_bound`` /
#: ``solve_met``: for point 2, the realised-versus-solve comparison of the run with the control, reported
#: beside the verdict and never part of it. Point 0 is the check that the two runs form an OFF/ON pair
#: (:func:`check_run_pair`). ``district_basis``: the district geography the realised shares of the row were
#: counted on (:data:`DISTRICT_BASIS_SOLVE` / :data:`DISTRICT_BASIS_HOME`; point 2 names both).
ACCEPTANCE_COLUMNS = ("point", "scope", "ars5", "control", "category", "value", "bound", "unit",
                      "passed", "met_off", "met_on", "reason", "target_basis", "solve_value", "solve_bound",
                      "solve_met", "district_basis")
#: Reason of a student margin without the optional student targets file; :func:`apply_solve_targets`
#: turns it into a ``note`` once the run's solve supplies the margin's target.
STUDENT_FILE_NOT_GIVEN = "student targets file not given"

_AGGREGATE_ARS5 = ("03ZGB", "Gesamt")


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def meets_target_bound_pp(target_share: float) -> float:
    """The bound of the rule in percentage points for a target share (a fraction)."""
    return min(MEETS_TARGET_CAP_PP,
               max(MEETS_TARGET_FLOOR_PP, MEETS_TARGET_RELATIVE * 100.0 * float(target_share)))


def meets_target(realised_share: float, target_share: float) -> bool:
    """Whether a control meets its target; both arguments are FRACTIONS.

    ``abs(100 x (realised - target)) <= min(CAP, max(FLOOR, RELATIVE x 100 x target))``, the one
    rule of ADR-0219 decision 11. A missing (NaN) share never meets a target.
    """
    if pd.isna(realised_share) or pd.isna(target_share):
        return False
    deviation_pp = abs(100.0 * (float(realised_share) - float(target_share)))
    return bool(deviation_pp <= meets_target_bound_pp(target_share) + _BOUND_SLACK_PP)


def effective_number(weights: np.ndarray) -> float:
    """Kish effective number ``(sum w)^2 / sum w^2``; 0.0 when no weight is positive.

    Four equal weights give 4; the weights 3, 1, 0, 0 give 1.6.
    """
    w = np.asarray(weights, dtype=float)
    total_squares = float((w ** 2).sum())
    if total_squares <= 0.0:
        return 0.0
    return float(w.sum() ** 2 / total_squares)


# --------------------------------------------------------------------------- #
# The margins of a run
# --------------------------------------------------------------------------- #

def _margin_row(ars5, control, category, level, tier, target_share, expression, base_expression,
                min_age, max_age, reason="", active=True) -> dict:
    return {"ars5": ars5, "control": control, "category": category, "level": level, "tier": tier,
            "target_share": target_share, "file_share": target_share, "expression": expression,
            "base_expression": base_expression, "min_age": min_age, "max_age": max_age,
            "reason": reason, "active": active, "note": ""}


def _entry_expression(ctl, predicate: str) -> str:
    frame = "households" if ctl.level == "household" else "persons"
    return f"({frame}.{ctl.seed_column} {predicate})"


def _entry_margins(ctl, data_path, student_targets, districts_hint) -> list:
    """Margin rows of one registry entry; every category of every district gets a row."""
    level_age = (ctl.min_age if ctl.level == "person" else None,
                 ctl.max_age if ctl.level == "person" else None)

    def row(ars5, category, predicate, share, reason=""):
        return _margin_row(ars5, ctl.name, category, ctl.level, ctl.tier, share,
                           _entry_expression(ctl, predicate), "", *level_age, reason)

    if ctl.name in kac.STUDENT_ENTRY_NAMES:
        # The counts of a student entry are built per run (student_targets); their shares are the
        # file's own, so the rows carry no census share table of their own. Without the file the rows
        # have no share yet; apply_solve_targets gives them the batch targets where the solve has them.
        if student_targets is None:
            return [row(k, label, pred, np.nan, STUDENT_FILE_NOT_GIVEN)
                    for k in districts_hint for label, pred in ctl.categories]
        sub = student_targets[student_targets["control"] == ctl.name]
        shares = {(str(r.ars5).zfill(5), r.category): float(r.target_share) for r in sub.itertuples()}
        return [row(k, label, pred, shares.get((k, label), np.nan),
                    "" if (k, label) in shares else "no target row in the student targets file")
                for k in districts_hint for label, pred in ctl.categories]
    target = kac.load_kreis_target(data_path, ctl, share_tolerance=kac.TARGET_SHARE_TOLERANCE)
    target = kac.kreis_rows_indexed_by_ars5(target)
    rows = []
    for ars5, record in target.iterrows():
        shares = record[list(ctl.target_columns)].to_numpy(dtype=float)
        shares = shares / shares.sum()
        if ctl.name == "own_work_by_status":
            # The five input shares precede the weekday split. Both the marginal
            # cells and the smaller remainder only exist in the actual solve.
            by_label = dict(zip(ctl.target_columns, shares))
            by_label.pop("other")
            shares = [by_label.get(label, np.nan) for label, _ in ctl.categories]
        for (label, predicate), share in zip(ctl.categories, shares, strict=True):
            rows.append(row(str(ars5).zfill(5), label, predicate, float(share)))
    return rows


def _school_margins(kreis_table: pd.DataFrame, districts: Sequence[str], active: bool = True) -> list:
    """The three school-degree controls with their census shares over the COMPLETED degrees.

    ``control_spec.tier3_controls`` owns the census columns and the seed expressions of
    ``schulabschluss_low/mid/high``; the target share of one is its census count over the sum of
    the three (``__3``, no completed degree, is dropped from the control by design), and the base
    is the persons of the three expressions aged ``control_spec.TIER3_PERSON_MIN_AGE`` and over.

    Every census source count of the denominator (all source columns of the three controls) must be
    finite and nonnegative in the district: ``sum()`` would read a missing count as zero and give three
    wrong shares. A district with a missing or negative count gets NaN shares and a reason naming the
    columns and how many of the source counts are affected, so its comparisons fail; a measured zero is a
    valid count. The number of such districts is logged.
    """
    school = [c for c in cs.tier3_controls() if c.name.startswith(SCHOOL_CONTROL_PREFIX)]
    if len(school) != 3:
        raise RuntimeError(f"control_acceptance: expected 3 school-degree controls in "
                           f"control_spec.tier3_controls, found {[c.name for c in school]}")
    missing = [col for c in school for col in c.census_source if col not in kreis_table.columns]
    if missing:
        raise ValueError(f"control_acceptance: the census kreis table lacks column(s) {missing} "
                         f"(has {list(kreis_table.columns)[:12]} ...)")
    table = kreis_table.copy()
    table["ARS_kreis"] = table["ARS_kreis"].astype(str).str.zfill(5)
    table = table.drop_duplicates("ARS_kreis").set_index("ARS_kreis")
    base = "|".join(c.expression_for("mid") for c in school)
    sources = [col for c in school for col in c.census_source]
    rows = []
    n_incomplete = 0
    for ars5 in districts:
        counts = None
        reason = "no census count of completed degrees for the district"
        if ars5 in table.index:
            values = pd.to_numeric(table.loc[ars5, sources], errors="coerce").astype(float)
            invalid = [col for col in sources if not (np.isfinite(values[col]) and values[col] >= 0)]
            if invalid:
                n_incomplete += 1
                reason = (f"census count(s) {invalid} of the completed-degree denominator missing or negative "
                          f"({len(invalid)} of {len(sources)} source counts); the district's school shares are "
                          "unknown")
                LOGGER.warning("[control_acceptance] census school counts of district %s: %s", ars5, reason)
            else:
                counts = {c.name: float(values[list(c.census_source)].sum()) for c in school}
                if not sum(counts.values()) > 0:
                    counts = None
        for c in school:
            reason = "" if counts else reason
            share = counts[c.name] / sum(counts.values()) if counts else np.nan
            rows.append(_margin_row(ars5, c.name, "yes", "person", CENSUS_TIER, share,
                                    c.expression_for("mid"), base, cs.TIER3_PERSON_MIN_AGE, None, reason,
                                    active))
    LOGGER.info("[control_acceptance] census school counts: %d of %d districts with an incomplete denominator "
                "(%.1f%%)", n_incomplete, len(districts), 100.0 * n_incomplete / max(len(districts), 1))
    return rows


def margins_for_entries(entries: Iterable, data_path, *, kreis_table: pd.DataFrame,
                        student_targets: pd.DataFrame | None = None,
                        census_controls_active: bool = True) -> pd.DataFrame:
    """The margins one run used: its ACTIVE registry entries plus the three school-degree controls.

    ``entries``: the active ``kreis_attribute_control.REGISTRY`` entries of the run
    (``stage.source_resolution.active_kreis_entries``); each gets one row per district and category,
    the target share read from its committed target table under ``data_path`` and renormalised
    over the row. ``kreis_table``: the imported census Kreis table
    (``mid.load_kreis_control_table``), the source of the school-degree shares.
    ``student_targets``: the stage's student targets file (``ars5, control, category,
    target_share``) when a student entry is active; without it its rows carry the reason
    :data:`STUDENT_FILE_NOT_GIVEN`, which :func:`apply_solve_targets` turns into a note where the solve
    supplies the target.

    The districts are those of the registry targets (the region row dropped); with no registry entry
    those of ``kreis_table``. A target that cannot be read raises; a single missing value is a row
    with a reason.

    ``census_controls_active``: whether the three school-degree controls were controls of the solve
    (the stage uses the Tier-3 census controls only with ``tier3`` in ``control_tiers`` and the
    catalog as control source). The margins are always built, because the spec measures the school
    mix against the census either way (ADR-0219 decision 8); ``active`` says which case it is.
    """
    entries = list(entries)
    plain = [e for e in entries if e.name not in kac.STUDENT_ENTRY_NAMES]
    districts: list = []
    for ctl in plain:
        target = kac.kreis_rows_indexed_by_ars5(
            kac.load_kreis_target(data_path, ctl, share_tolerance=kac.TARGET_SHARE_TOLERANCE))
        districts.extend(str(k).zfill(5) for k in target.index)
    if not districts:
        districts = list(kreis_table["ARS_kreis"].astype(str).str.zfill(5))
    districts = sorted(dict.fromkeys(districts))
    rows: list = []
    for ctl in entries:
        rows.extend(_entry_margins(ctl, data_path, student_targets, districts))
    rows.extend(_school_margins(kreis_table, districts, census_controls_active))
    margins = pd.DataFrame(rows, columns=list(MARGIN_COLUMNS))
    n_reason = int((margins["reason"] != "").sum())
    LOGGER.info("[control_acceptance] margins: %d rows (%d controls, %d districts); %d without a "
                "usable target (%.1f%%)", len(margins), margins["control"].nunique(), len(districts),
                n_reason, 100.0 * n_reason / max(len(margins), 1))
    return margins


# --------------------------------------------------------------------------- #
# The realised fit
# --------------------------------------------------------------------------- #

def _district_codes(frame: pd.DataFrame) -> pd.Series:
    """The 5-digit district code per row as a string; a missing or blank code is NaN.

    The blank check comes before the padding: ``zfill`` would turn an empty string into ``00000``, a code that
    looks like a district and reaches no district's denominator.
    """
    codes = frame["ars5"]
    text = codes.astype("string").str.strip()
    present = codes.notna().to_numpy() & text.fillna("").ne("").to_numpy()
    return text.str.zfill(5).astype(object).where(present, np.nan)


#: Key of a PLACED household in the stage output; ``H_ID`` is the donor id and is shared by every clone.
PLACED_HOUSEHOLD_ID = "household_id"
#: Person column of the completed seed that marks a filler member (``popsim.member_completion``).
MEMBER_IMPUTED_COLUMN = "member_imputed"
#: The PopulationSim geography of the district controls (``popsim.folders.GEO_KREIS``).
SOLVE_GEOGRAPHY = "KREIS"
#: Column of the stage output holding the 5-digit district of the placed household
#: (``assembly.derive_zone_ids``: the first five characters of the 12-digit ARS).
STAGE_DISTRICT_COLUMN = "departement_id"
#: Column of the stage output holding the placed 100 m cell (``expand.assign_synthetic_household_ids``).
PLACED_CELL_COLUMN = "ZENSUS100m"
#: Column added by :func:`split_stage_population`: the district the solve's crosswalk gives the placed cell.
SOLVE_DISTRICT_COLUMN = "solve_ars5"
#: The crosswalk file of every batch folder (``popsim.folders.write_popsim_folder``).
CROSSWALK_FILE = "geo_cross_walk.csv"


def _persons_with_district(households: pd.DataFrame, persons: pd.DataFrame) -> pd.DataFrame:
    """``persons`` with ``ars5`` (and ``solve_ars5`` where the households carry it): its own columns, else the
    placed household's through ``household_id`` (never ``H_ID``: clones of one donor household sit in
    different districts)."""
    missing = [c for c in ("ars5", SOLVE_DISTRICT_COLUMN) if c not in persons.columns and c in households.columns]
    if missing and PLACED_HOUSEHOLD_ID in households.columns and PLACED_HOUSEHOLD_ID in persons.columns:
        return persons.merge(households[[PLACED_HOUSEHOLD_ID, *missing]].drop_duplicates(PLACED_HOUSEHOLD_ID),
                             on=PLACED_HOUSEHOLD_ID, how="left")
    return persons


def read_solve_crosswalk(work_dir) -> pd.Series:
    """The district (``KREIS``) of every 100 m cell in the geography the PopulationSim solve of a run used.

    Every batch folder holds the crosswalk it solved on: ``batch_*/data/geo_cross_walk.csv``
    (``popsim.folders.build_geo_crosswalk`` with ``resolve_parent_kreis``: columns ``ZENSUS100m``,
    ``ZENSUS1km``, ``STAAT``, ``WELT``, ``KREIS``; every 100 m child of a 1 km parent carries the parent's
    dominant district). The batches are cell-disjoint; a cell listed twice with one district is kept once.

    Returns a Series indexed by the 100 m cell id (string) with the 5-digit district (string).

    Raises:
        FileNotFoundError: no ``batch_*`` folder, or a batch without its crosswalk file (the solve
            geography of the run is unknown, so no solve-based margin can be evaluated).
        ValueError: a crosswalk without the ``KREIS`` column, or a cell with two districts.
    """
    batches = sorted(p for p in Path(work_dir).glob("batch_*") if p.is_dir())
    if not batches:
        raise FileNotFoundError("read_solve_crosswalk: no batch_* folder in the work directory")
    parts = []
    for batch in batches:
        path = batch / "data" / CROSSWALK_FILE
        if not path.is_file():
            raise FileNotFoundError(
                f"read_solve_crosswalk: {batch.name} has no data/{CROSSWALK_FILE}; the district geography the "
                "solve used is unknown, so the margins compared with the solve's targets cannot be evaluated "
                "(pass the PopulationSim work directory of the run)")
        table = pd.read_csv(path, dtype={PLACED_CELL_COLUMN: str, SOLVE_GEOGRAPHY: str})
        missing = [c for c in (PLACED_CELL_COLUMN, SOLVE_GEOGRAPHY) if c not in table.columns]
        if missing:
            raise ValueError(f"read_solve_crosswalk: {batch.name}/data/{CROSSWALK_FILE} lacks column(s) {missing}; "
                             "the run solved no district control on the KREIS geography")
        parts.append(table[[PLACED_CELL_COLUMN, SOLVE_GEOGRAPHY]])
    cells = pd.concat(parts, ignore_index=True).drop_duplicates()
    cells[PLACED_CELL_COLUMN] = cells[PLACED_CELL_COLUMN].str.strip()
    cells[SOLVE_GEOGRAPHY] = cells[SOLVE_GEOGRAPHY].str.strip().str.zfill(5)
    cells = cells.drop_duplicates()
    duplicated = cells[PLACED_CELL_COLUMN].duplicated(keep=False)
    if duplicated.any():
        raise ValueError(f"read_solve_crosswalk: {int(cells.loc[duplicated, PLACED_CELL_COLUMN].nunique())} cell(s) "
                         f"carry two districts across the batches (e.g. "
                         f"{cells.loc[duplicated, PLACED_CELL_COLUMN].unique()[:3].tolist()})")
    LOGGER.info("[control_acceptance] solve crosswalk: %d cells, %d districts over %d batch(es)", len(cells),
                cells[SOLVE_GEOGRAPHY].nunique(), len(batches))
    return cells.set_index(PLACED_CELL_COLUMN)[SOLVE_GEOGRAPHY]


def split_stage_population(stage_frame: pd.DataFrame, district_column: str = STAGE_DISTRICT_COLUMN, *,
                           solve_crosswalk: pd.Series | None = None,
                           allow_missing_district: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(households, persons)`` from the one person-level frame the PopulationSim stage returns.

    The stage output has one row per placed person, keyed by ``household_id`` / ``person_id`` (the
    placed household is ``<cell>_<donor H_ID>_<occurrence>``); ``H_ID`` / ``P_ID`` are the MiD donor ids
    and are shared by every clone of a donor. Households are the distinct ``household_id`` values with
    the district of the placed household (``ars5`` = ``district_column``, 5 digits); the household-level
    columns are those of its first person row. Raises if a ``household_id`` carries two districts, or if
    any person has no district: every placed household was put in a Zensus cell of the run's districts,
    so a missing code means a broken cell join, and dropping those persons would shift every share
    (no real case needs a warning instead). ``allow_missing_district`` leaves that one refusal to the
    caller, which must then publish :func:`home_district_problems` before it counts anything (the
    evaluation script: a failed point-0 row and its exit status instead of a crash without a verdict).

    ``solve_crosswalk`` (:func:`read_solve_crosswalk` of the run): adds :data:`SOLVE_DISTRICT_COLUMN`, the
    district the solve's geography gives the placed cell (:data:`PLACED_CELL_COLUMN`). Raises when the
    frame has no cell column or a placed cell is not in the crosswalk (the wrong work directory). The
    persons whose solve district differs from their home district are counted and logged as a rate.
    """
    missing = [c for c in (PLACED_HOUSEHOLD_ID, "person_id", district_column) if c not in stage_frame.columns]
    if missing:
        raise KeyError(f"split_stage_population: the stage frame lacks column(s) {missing} "
                       f"(has {list(stage_frame.columns)[:15]} ...)")
    persons = stage_frame.reset_index(drop=True).copy()
    persons["ars5"] = _district_codes(persons.assign(ars5=persons[district_column]))
    per_household = persons.groupby(PLACED_HOUSEHOLD_ID)["ars5"].nunique(dropna=True)
    if (per_household > 1).any():
        bad = per_household[per_household > 1].index[:5].tolist()
        raise ValueError(f"split_stage_population: {int((per_household > 1).sum())} household_id value(s) carry "
                         f"more than one district (e.g. {bad}); the placed household key is not unique")
    n_missing = int(persons["ars5"].isna().sum())
    LOGGER.info("[control_acceptance] stage population: %d persons, %d households, %d persons without a district",
                len(persons), persons[PLACED_HOUSEHOLD_ID].nunique(), n_missing)
    if n_missing and not allow_missing_district:
        raise ValueError(f"split_stage_population: {n_missing} of {len(persons)} persons have no value in "
                         f"{district_column!r}; the cell join of the stage is broken")
    if solve_crosswalk is not None:
        persons = attach_solve_district(persons, solve_crosswalk)
    households = persons.drop_duplicates(PLACED_HOUSEHOLD_ID).reset_index(drop=True)
    return households, persons


def _placed_cells(persons: pd.DataFrame) -> pd.Series:
    if PLACED_CELL_COLUMN not in persons.columns:
        raise KeyError(f"split_stage_population: the stage frame lacks the placed cell column "
                       f"{PLACED_CELL_COLUMN!r}, needed to find the solve district of each placed household")
    return persons[PLACED_CELL_COLUMN].astype(str).str.strip()


def cells_outside_crosswalk(persons: pd.DataFrame, solve_crosswalk: pd.Series) -> str | None:
    """``None`` when every placed cell of ``persons`` is in the solve's crosswalk, else the problem text.

    A placed cell the crosswalk does not hold means the stage population and the work directory come from
    two different solves (another crosswalk). Raises ``KeyError`` when the frame has no
    :data:`PLACED_CELL_COLUMN` (a structural error, not a wrong pair).
    """
    cells = _placed_cells(persons)
    unknown = ~cells.isin(solve_crosswalk.index)
    if not unknown.any():
        return None
    return (f"{int(unknown.sum())} of {len(persons)} persons live in {cells[unknown].nunique()} cell(s) not in "
            f"the solve's {CROSSWALK_FILE} (e.g. {cells[unknown].unique()[:3].tolist()}); the crosswalk is not "
            "the one of this run")


def home_district_problems(persons: pd.DataFrame, home_districts) -> list:
    """Why the placed persons cannot all be counted on a home district of the evaluation; empty when they can.

    ``persons``: the persons of :func:`split_stage_population` (``ars5`` = the stage's
    :data:`STAGE_DISTRICT_COLUMN`, a blank code read as missing, :func:`_district_codes`). ``home_districts``:
    the districts the census verdict of point 2 and the diaries of point 3 are counted in (the districts of
    the margins, :func:`margins_for_entries`). A person without a home district, or with one outside these
    districts (a foreign code such as ``99999``, or a district outside the evaluated region), would leave every
    home-district denominator of its real district while the shares of the others still pass, so the stage
    population is unusable: one problem text per cause with the persons and placed households concerned. The
    persons counted in a district of the evaluation are logged as a rate and must be all persons (the
    conservation check before point 2). The home district may differ from the solve district (a border cell
    of a 1 km parent, :func:`attach_solve_district`); only membership in ``home_districts`` is checked here.
    """
    districts = {str(d) for d in home_districts}
    missing = persons["ars5"].isna()
    foreign = ~missing & ~persons["ars5"].isin(districts)
    n_counted = int((~missing & ~foreign).sum())
    LOGGER.info("[control_acceptance] home district: %d of %d persons (%.2f%%) live in one of the %d districts of "
                "the evaluation; %d without a home district, %d in another district", n_counted, len(persons),
                100.0 * n_counted / max(len(persons), 1), len(districts), int(missing.sum()), int(foreign.sum()))
    problems = []
    if missing.any():
        problems.append(f"{int(missing.sum())} of {len(persons)} persons in "
                        f"{persons.loc[missing, PLACED_HOUSEHOLD_ID].nunique()} placed household(s) have no home "
                        f"district ({STAGE_DISTRICT_COLUMN} missing or blank); the cell join of the stage is broken")
    if foreign.any():
        problems.append(f"{int(foreign.sum())} of {len(persons)} persons in "
                        f"{persons.loc[foreign, PLACED_HOUSEHOLD_ID].nunique()} placed household(s) have a home "
                        f"district ({STAGE_DISTRICT_COLUMN}) outside the {len(districts)} districts of the evaluation "
                        f"(e.g. {sorted(persons.loc[foreign, 'ars5'].astype(str).unique())[:3]}); they would be "
                        "counted in no census or diary comparison")
    if not problems and n_counted != len(persons):  # the two causes above are exhaustive; keep the count honest
        problems.append(f"only {n_counted} of {len(persons)} persons are counted in a home district of the evaluation")
    return problems


def solve_district_problems(persons: pd.DataFrame, solve_crosswalk: pd.Series, solve_districts) -> list:
    """Why the placed persons cannot all be counted in a district of their run's solve; empty when they can.

    The solve-based shares group every person by the district the crosswalk gives the placed cell
    (:func:`attach_solve_district`) and read the groups of the districts the solve has targets for. A person
    whose cell is not in the crosswalk, has no district there (an empty ``KREIS``) or has a district outside
    ``solve_districts`` (the districts of the run's KREIS control totals, the index of
    :func:`read_solve_kreis_targets`) would silently leave every one of those shares. One problem text per
    cause, each with the persons and cells concerned; the persons that can be counted are logged as a rate.
    A run's own crosswalk gives every placed cell a district of its control totals, so any problem means the
    stage population and the work directory are not one solve.

    Raises ``KeyError`` when the frame has no :data:`PLACED_CELL_COLUMN` (a structural error, not a wrong pair).
    """
    problems = []
    outside = cells_outside_crosswalk(persons, solve_crosswalk)
    if outside is not None:
        problems.append(outside)
    cells = _placed_cells(persons)
    known = cells.isin(solve_crosswalk.index)
    districts = cells.map(solve_crosswalk)
    targets = {str(d) for d in solve_districts}
    without = known & districts.isna()
    if without.any():
        problems.append(
            f"{int(without.sum())} of {len(persons)} persons live in {cells[without].nunique()} cell(s) without a "
            f"district ({SOLVE_GEOGRAPHY}) in the solve's {CROSSWALK_FILE} (e.g. {cells[without].unique()[:3].tolist()}); "
            "they would be counted in no district")
    foreign = known & districts.notna() & ~districts.isin(targets)
    if foreign.any():
        problems.append(
            f"{int(foreign.sum())} of {len(persons)} persons live in {cells[foreign].nunique()} cell(s) whose district "
            f"in the solve's {CROSSWALK_FILE} is none of the {len(targets)} district(s) of this run's "
            f"{SOLVE_GEOGRAPHY} control totals (e.g. cells {cells[foreign].unique()[:3].tolist()}, districts "
            f"{sorted(districts[foreign].unique())[:3]}); they would be counted in no district of the solve")
    n_counted = int((known & districts.isin(targets)).sum())
    LOGGER.info("[control_acceptance] solve geography: %d of %d persons (%.2f%%) live in a cell with a district of "
                "the run's %s control totals", n_counted, len(persons),
                100.0 * n_counted / max(len(persons), 1), SOLVE_GEOGRAPHY)
    if not problems and n_counted != len(persons):  # the three causes above are exhaustive; keep the count honest
        problems.append(f"only {n_counted} of {len(persons)} persons are counted in a district of the solve")
    return problems


def attach_solve_district(persons: pd.DataFrame, solve_crosswalk: pd.Series) -> pd.DataFrame:
    """``persons`` with :data:`SOLVE_DISTRICT_COLUMN`: the district the solve's crosswalk gives the placed cell.

    Raises ``ValueError`` when a placed cell is not in the crosswalk (:func:`cells_outside_crosswalk`; the
    wrong work directory) and ``KeyError`` without a cell column. The persons whose solve district differs
    from their home district (``ars5``) are counted and logged as a rate.
    """
    problem = cells_outside_crosswalk(persons, solve_crosswalk)
    if problem is not None:
        raise ValueError(f"split_stage_population: {problem}")
    persons = persons.copy()
    persons[SOLVE_DISTRICT_COLUMN] = _placed_cells(persons).map(solve_crosswalk).to_numpy()
    moved = persons[SOLVE_DISTRICT_COLUMN] != persons["ars5"]
    LOGGER.info("[control_acceptance] solve geography: %d of %d persons (%.2f%%) live in a cell the solve "
                "counted in another district than their home district (border cells of a 1 km parent)",
                int(moved.sum()), len(persons), 100.0 * float(moved.mean()) if len(persons) else 0.0)
    return persons


def _normalised_key(values: pd.Series, name: str) -> pd.Series:
    """A donor id column as ``int64`` when every value is a whole number, else as stripped text.

    The same MiD id reads as ``int64`` from one file and as float text (``"2.0"``) or a string from
    another (the batch seed persons carry the household id as float text); both sides of a join go
    through this, so the dtype of the read cannot decide whether a donor is found.
    """
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().all() and (numeric % 1 == 0).all():
        return numeric.astype("int64")
    if values.isna().any():
        raise ValueError(f"donor key {name!r} has {int(values.isna().sum())} missing values")
    return values.astype(str).str.strip()


def attach_seed_columns(frame: pd.DataFrame, seed: pd.DataFrame, keys: Sequence[str], *, name: str) -> pd.DataFrame:
    """Add the columns of a donor seed table that ``frame`` lacks, matched on the donor ``keys``.

    The stage output carries no seed-only column (``trip_class``, ``work_by_employment`` ...): a placed
    unit's value is the one of its donor row in the seed PopulationSim ran on (:func:`read_batch_seed`).
    ``keys`` are the donor keys of the unit itself (``H_ID`` for a household, ``H_ID`` and ``P_ID`` for
    a person); they are normalised on both sides (:func:`_normalised_key`) before the join. The seed
    table must be unique on them. EVERY placed unit has a donor row by construction, so a unit without
    one means the wrong seed or an id that does not read alike: the rate over all units (via the merge
    indicator, not one column) is logged and the call raises.
    """
    key_names = [f"_key{i}" for i in range(len(keys))]
    seed_keys = pd.DataFrame({k: _normalised_key(seed[c], c) for k, c in zip(key_names, keys)}, index=seed.index)
    if seed_keys.duplicated().any():
        raise ValueError(f"attach_seed_columns[{name}]: the seed table has {int(seed_keys.duplicated().sum())} "
                         f"duplicated {list(keys)} rows")
    new_columns = [c for c in seed.columns if c not in frame.columns and c not in keys]
    frame_keys = pd.DataFrame({k: _normalised_key(frame[c], c) for k, c in zip(key_names, keys)}, index=frame.index)
    for k, c in zip(key_names, keys):
        # one side all whole numbers (int64), the other not (a non-integer id stays text): pandas would
        # raise its own merge dtype error, so name both dtypes and the key instead
        if frame_keys[k].dtype != seed_keys[k].dtype:
            raise ValueError(
                f"attach_seed_columns[{name}]: donor key {c!r} reads as {frame_keys[k].dtype} in the placed units "
                f"but as {seed_keys[k].dtype} in the seed table; one side has an id that is not a whole number, "
                "so the two do not describe the same donor ids (wrong seed or a corrupt id column)")
    merged = pd.concat([frame, frame_keys], axis=1).merge(
        pd.concat([seed_keys, seed[new_columns]], axis=1), on=key_names, how="left", validate="many_to_one",
        indicator=True)
    unmatched = int((merged["_merge"] == "left_only").sum())
    LOGGER.info("[control_acceptance] seed %s: %d columns attached on %s; %d of %d units (%.2f%%) without a seed row",
                name, len(new_columns), list(keys), unmatched, len(merged), 100.0 * unmatched / max(len(merged), 1))
    if unmatched:
        raise ValueError(
            f"attach_seed_columns[{name}]: {unmatched} of {len(merged)} units have no seed row on {list(keys)}; "
            "every placed unit has a donor row, so this is the wrong seed or ids that do not read alike")
    return merged.drop(columns=[*key_names, "_merge"])


def read_batch_seed(work_dir) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(seed_households, seed_persons)`` of a PopulationSim stage work directory.

    The stage writes the seed it solved on into every batch folder: ``batch_*/data/seed_households.csv``
    and ``seed_persons.csv`` (``mid.batch_folders.assemble_batch_folder`` -> ``folders.write_popsim_folder``),
    keyed by the raw MiD ids (``popsim.seed.MID_SEED_COLUMNS``: household ``H_ID``, person ``H_ID`` and
    ``P_ID``). The batches are concatenated and identical duplicate rows dropped (without stratification
    every batch holds the full seed; with it each holds a subset). Two rows with one key but different
    values raise. Raises as well when no batch folder or file is found.

    UNVERIFIED on a real run: member-completion filler persons (host ``H_ID``, new ``P_ID``) should have
    the same keys in the seed and in the stage output; :func:`attach_seed_columns` raises if they do
    not, which would show it.
    """
    folders = sorted(Path(work_dir).glob("batch_*"))
    if not folders:
        raise FileNotFoundError("read_batch_seed: no batch_* folder in the work directory")
    tables = {}
    for kind, keys in (("households", ["H_ID"]), ("persons", ["H_ID", "P_ID"])):
        merged = None
        for folder in folders:
            path = folder / "data" / f"seed_{kind}.csv"
            if not path.is_file():
                raise FileNotFoundError(f"read_batch_seed: {folder.name} has no data/seed_{kind}.csv")
            table = pd.read_csv(path, low_memory=False)
            merged = table if merged is None else pd.concat([merged, table], ignore_index=True).drop_duplicates()
        normalised = pd.DataFrame({c: _normalised_key(merged[c], c) for c in keys}, index=merged.index)
        conflicts = int(normalised.duplicated().sum())
        LOGGER.info("[control_acceptance] seed %s of %d batches: %d rows, %d conflicting duplicate keys",
                    kind, len(folders), len(merged), conflicts)
        if conflicts:
            # rows equal on every column were dropped above; a remaining duplicate key differs somewhere
            raise ValueError(f"read_batch_seed: {conflicts} {kind} rows share a donor key {keys} with different "
                             "values across the batches")
        tables[kind] = merged.reset_index(drop=True)
    return tables["households"], tables["persons"]


# --------------------------------------------------------------------------- #
# The targets the solve really used
# --------------------------------------------------------------------------- #

def read_solve_kreis_targets(work_dir) -> pd.DataFrame:
    """The KREIS control totals the PopulationSim solve of a run used, summed per district over its batches.

    The committed target files are not what the solve asked for: the batch assembly rescales or replaces
    KREIS totals before the solve (``work_by_employment`` under the Zensus employment level, the
    ``work_time_class`` shift classes that follow it, ``number_of_cars`` following the ownership grid;
    ``popsim.mid.batch_folders.assemble_batch_folder``). Every batch folder holds what it solved:
    ``configs/controls.csv`` (the active control set; its KREIS rows) and
    ``data/control_totals_KREIS.csv`` (one row per Kreis part of the batch, keyed by the 5-digit
    district). A district split over several batches is the sum of its parts. Only the two control files
    are read, so a batch needs no finished output (``popsim_batch_diagnostics.batch_folder.load_batch_folder``
    would require it).

    Returns a frame indexed by ``ars5`` (string) with one column per KREIS ``control_field`` of the solve.

    Raises:
        FileNotFoundError: no ``batch_*`` folder or a missing control file.
        ValueError: the batches solved different KREIS control sets, or a listed control field has no
            column in the batch's KREIS totals.
    """
    batches = sorted(p for p in Path(work_dir).glob("batch_*") if p.is_dir())
    if not batches:
        raise FileNotFoundError("read_solve_kreis_targets: no batch_* folder in the work directory")
    fields = None
    parts = []
    for batch in batches:
        controls_file = batch / "configs" / "controls.csv"
        totals_file = batch / "data" / f"control_totals_{SOLVE_GEOGRAPHY}.csv"
        for path in (controls_file, totals_file):
            if not path.is_file():
                raise FileNotFoundError(f"read_solve_kreis_targets: {batch.name} has no "
                                        f"{path.relative_to(batch).as_posix()}")
        controls = pd.read_csv(controls_file, comment="#")
        batch_fields = tuple(controls.loc[controls["geography"] == SOLVE_GEOGRAPHY, "control_field"].astype(str))
        if fields is None:
            fields = batch_fields
        elif set(batch_fields) != set(fields):
            raise ValueError(f"read_solve_kreis_targets: {batch.name} solved a different control set than "
                             f"{batches[0].name} (only in {batch.name}: {sorted(set(batch_fields) - set(fields))}, "
                             f"only in {batches[0].name}: {sorted(set(fields) - set(batch_fields))})")
        totals = pd.read_csv(totals_file, dtype={SOLVE_GEOGRAPHY: str})
        missing = [f for f in batch_fields if f not in totals.columns]
        if missing:
            raise ValueError(f"read_solve_kreis_targets: {batch.name} lists KREIS control(s) {missing} without a "
                             f"column in {totals_file.name}")
        part = totals[[SOLVE_GEOGRAPHY, *batch_fields]].copy()
        part["ars5"] = part.pop(SOLVE_GEOGRAPHY).str.strip().str.zfill(5)
        parts.append(part)
    solve = pd.concat(parts, ignore_index=True).groupby("ars5")[list(fields)].sum()
    LOGGER.info("[control_acceptance] solve targets: %d KREIS control field(s), %d district(s), %d Kreis part(s) "
                "over %d batch(es)", len(fields), len(solve), sum(len(p) for p in parts), len(batches))
    return solve


def _solve_field(control: str, category: str) -> str:
    """The KREIS ``control_field`` of a margin: ``<control>_<category>_KREIS`` for a registry entry, and
    ``<control>_KREIS`` for a school-degree control (category ``yes``; ``control_spec.tier3_controls``)."""
    if control.startswith(SCHOOL_CONTROL_PREFIX):
        return f"{control}_{SOLVE_GEOGRAPHY}"
    return f"{control}_{category}_{SOLVE_GEOGRAPHY}"


def apply_solve_targets(margins: pd.DataFrame, solve: pd.DataFrame) -> pd.DataFrame:
    """``margins`` with the shares the solve used as ``target_share`` and the file shares as ``file_share``.

    ``solve``: :func:`read_solve_kreis_targets` of the run. A margin's solve share is its control total
    over the totals of its group in the district: every category of a registry entry, or the three
    school-degree controls (their file shares are over the completed degrees too). ``active`` is whether
    the margin's control field is a control of the solve. A margin that is not: ``target_share`` stays
    the file share; a registry entry gets the reason "not a control of this run's solve" (the school
    margins are a measurement against the census either way, :func:`margins_for_entries`). A district
    without a row in the solve, or a group summing to 0, is a reason as well.

    A student margin built without the optional student targets file (reason
    :data:`STUDENT_FILE_NOT_GIVEN`) is judged on the solve's share when the solve has one: the reason
    becomes a ``note`` (provenance). Where the solve has no share for it, the reason stays and the margin
    fails, because no comparison target exists at all. The number of rows judged this way is logged.
    """
    out = margins.copy()
    if "file_share" not in out.columns:
        out["file_share"] = out["target_share"]
    if "note" not in out.columns:
        out["note"] = ""
    notes = [n if isinstance(n, str) else "" for n in out["note"]]
    fields = [_solve_field(c, k) for c, k in zip(out["control"], out["category"])]
    group = [SCHOOL_CONTROL_PREFIX if c.startswith(SCHOOL_CONTROL_PREFIX) else c for c in out["control"]]
    group_fields: dict = {}
    for g, f in zip(group, fields):
        group_fields.setdefault(g, [])
        if f not in group_fields[g]:
            group_fields[g].append(f)
    shares, active, reasons = [], [], []
    for i, (ars5, field, g) in enumerate(zip(out["ars5"].astype(str), fields, group)):
        reason = out["reason"].iloc[i] if isinstance(out["reason"].iloc[i], str) else ""
        in_solve = field in solve.columns
        share = out["target_share"].iloc[i]
        if not in_solve:
            if not g == SCHOOL_CONTROL_PREFIX:
                reason = "; ".join(r for r in (reason, "not a control of this run's solve (file share kept)") if r)
        elif ars5 not in solve.index:
            share, reason = np.nan, "; ".join(r for r in (reason, "no KREIS control total of the district in the solve") if r)
        else:
            total = float(solve.loc[ars5, [f for f in group_fields[g] if f in solve.columns]].sum())
            if total > 0:
                share = float(solve.loc[ars5, field]) / total
            else:
                share, reason = np.nan, "; ".join(r for r in (reason, "the solve's group total of the district is 0") if r)
        parts = reason.split("; ") if reason else []
        if STUDENT_FILE_NOT_GIVEN in parts and in_solve and not pd.isna(share):
            # the solve's batch targets ARE the comparison target; the missing optional file is provenance only
            reason = "; ".join(p for p in parts if p != STUDENT_FILE_NOT_GIVEN)
            notes[i] = "; ".join(n for n in (notes[i], f"{STUDENT_FILE_NOT_GIVEN}; judged on the solve's batch targets")
                                 if n)
        shares.append(share)
        active.append(in_solve)
        reasons.append(reason)
    out["target_share"], out["active"], out["reason"], out["note"] = shares, active, reasons, notes
    moved = out["active"] & out["target_share"].notna() & out["file_share"].notna()
    LOGGER.info("[control_acceptance] solve targets applied: %d of %d margins are controls of the solve; "
                "largest |solve - file| share %.4f", int(out["active"].sum()), len(out),
                float((out.loc[moved, "target_share"] - out.loc[moved, "file_share"]).abs().max()) if moved.any() else 0.0)
    no_file = out["control"].isin(kac.STUDENT_ENTRY_NAMES) & out["file_share"].isna()
    if no_file.any():
        judged = int((no_file & out["reason"].eq("")).sum())
        LOGGER.info("[control_acceptance] student margins without the student targets file: %d of %d judged on "
                    "the solve's batch targets (%.1f%%), %d without any comparison target", judged,
                    int(no_file.sum()), 100.0 * judged / int(no_file.sum()), int(no_file.sum()) - judged)
    return out


#: Entries that replace a registry entry of the same name while a switch is on
#: (``source_resolution.active_kreis_entries``): their categories, not the registered ones, are solved.
_ENTRY_VARIANTS = (kac.STUDENT_EDUCATION_18_29_ROLE_ENTRY, kac.OWN_WORK_MAIN_WEEKDAY_ENTRY,
                   kac.OWN_WORK_APPRENTICE_WEEKDAY_ENTRY)


def solve_entry_names(solve: pd.DataFrame) -> list:
    """The registry entries whose every KREIS control field is a control of the solve, in registry order.

    An entry counts as solved when the fields of the registered entry or of one of its variants
    (:data:`_ENTRY_VARIANTS`, e.g. the weekday split of the own-workplace entry) are all present.
    """
    columns = set(solve.columns)

    def solved(entry):
        return all(_solve_field(entry.name, label) in columns for label, _ in entry.categories)

    return [e.name for e in kac.REGISTRY
            if solved(e) or any(v.name == e.name and solved(v) for v in _ENTRY_VARIANTS)]


def _flags(expression: str, households: pd.DataFrame, persons: pd.DataFrame, length: int) -> np.ndarray:
    """Evaluate a boolean seed expression over ``persons`` / ``households``; missing counts as False.

    The expressions are the project's own constants (registry predicates, ``control_spec`` seed
    expressions), never external input.
    """
    result = eval(expression, {"__builtins__": {}}, {"persons": persons, "households": households})
    result = pd.Series(result).reset_index(drop=True)
    if len(result) != length:
        raise ValueError(f"expression {expression!r} gave {len(result)} values for {length} rows")
    return result.fillna(False).astype(bool).to_numpy()


def _age_array(persons: pd.DataFrame) -> tuple[np.ndarray | None, str]:
    for column in AGE_COLUMNS:
        if column in persons.columns:
            return pd.to_numeric(persons[column], errors="coerce").to_numpy(), column
    return None, ""


def control_fit(households: pd.DataFrame, persons: pd.DataFrame, margins: pd.DataFrame, *,
                solve_district_column: str | None = None) -> pd.DataFrame:
    """Realised share of every margin on the placed population; one output row per margin row.

    A household-level control counts each placed household once (``households`` rows), a person-level
    control each ELIGIBLE person once: age inside ``[min_age, max_age]`` (the age column is
    ``HP_ALTER`` or ``age``) and, for a margin with a ``base_expression`` (the school-degree controls:
    persons with a completed degree), inside that base. The share is the persons (households) of the
    category over the eligible ones of the district.

    ``households`` / ``persons`` carry ``ars5`` (persons may take it from their placed household
    through ``household_id``, never ``H_ID``) and the seed columns the margins' expressions name.

    ``solve_district_column``: the column with the district of the solve's geography
    (:data:`SOLVE_DISTRICT_COLUMN`, :func:`split_stage_population`). Given, ``realised_share`` /
    ``n_units`` / ``meets_target`` are counted on it (``district_basis`` :data:`DISTRICT_BASIS_SOLVE`), as
    the solve's targets are; without it on ``ars5`` (:data:`DISTRICT_BASIS_HOME`). ``realised_share_home``
    / ``n_units_home`` are always counted on ``ars5``, the actual home district.

    Returns ``margins`` plus ``realised_share, n_units, meets_target, realised_share_home, n_units_home,
    district_basis``. A margin that cannot be
    evaluated (column or expression missing, no eligible unit in the district, no target) keeps its
    row with ``realised_share`` NaN where it could not be computed, ``meets_target`` False and the
    cause in ``reason``; the counts of such rows are logged.
    """
    households = households.reset_index(drop=True)
    persons = _persons_with_district(households, persons).reset_index(drop=True)
    frames = {"household": households, "person": persons}
    basis = DISTRICT_BASIS_HOME if solve_district_column is None else DISTRICT_BASIS_SOLVE
    fit_column = solve_district_column or "ars5"
    districts = {}
    for level, frame in frames.items():
        for key, column in (("fit", fit_column), ("home", "ars5")):
            if column not in frame.columns:
                if key == "fit" and solve_district_column is not None:
                    raise KeyError(f"control_fit: the {level} table has no {column!r} column (the solve district)")
                districts[(key, level)] = None
            else:
                districts[(key, level)] = _district_codes(frame.assign(ars5=frame[column])).to_numpy()
    LOGGER.info("[control_acceptance] control fit counted on the %s; home-district shares beside it", basis)
    ages, age_column = _age_array(persons)
    if age_column:
        LOGGER.info("[control_acceptance] person age read from column %s", age_column)
    group_cache: dict = {}

    def group_counts(spec, key="fit"):
        """``{ars5: (n_eligible, n_member)}`` of one (level, expression, base, ages) group on the district basis
        ``key`` (``fit`` or ``home``), or a reason."""
        if (key, spec) in group_cache:
            return group_cache[(key, spec)]
        level, expression, base_expression, min_age, max_age = spec
        frame = frames[level]
        if districts[(key, level)] is None:
            group_cache[(key, spec)] = f"the {level} table has no ars5 column"
            return group_cache[(key, spec)]
        try:
            member = _flags(expression, households, persons, len(frame))
            eligible = (_flags(base_expression, households, persons, len(frame))
                        if base_expression else np.ones(len(frame), dtype=bool))
        except (AttributeError, KeyError, NameError, TypeError, SyntaxError, ValueError) as error:
            group_cache[(key, spec)] = f"expression cannot be evaluated ({type(error).__name__}: {error})"
            return group_cache[(key, spec)]
        if level == "person" and (min_age is not None or max_age is not None):
            if ages is None:
                group_cache[(key, spec)] = f"the persons table has none of the age columns {AGE_COLUMNS}"
                return group_cache[(key, spec)]
            if min_age is not None:
                eligible = eligible & (ages >= min_age)
            if max_age is not None:
                eligible = eligible & (ages <= max_age)
        counts = pd.DataFrame({"ars5": districts[(key, level)], "eligible": eligible,
                               "member": member & eligible})
        # Grouping by district must conserve the eligible units: one without a district would leave every share.
        n_lost = int(counts.loc[counts["ars5"].isna(), "eligible"].sum())
        if n_lost:
            raise ValueError(f"control_fit: {n_lost} of {int(eligible.sum())} eligible {level}(s) have no district on "
                             f"the {'solve' if key == 'fit' and solve_district_column else 'home'} basis; grouping "
                             "would drop them from every share")
        grouped = counts.groupby("ars5")[["eligible", "member"]].sum()
        group_cache[(key, spec)] = {k: (int(r.eligible), int(r.member)) for k, r in grouped.iterrows()}
        return group_cache[(key, spec)]

    out_rows = []
    for margin in margins.to_dict("records"):
        spec = (margin["level"], margin["expression"],
                margin["base_expression"] if isinstance(margin["base_expression"], str) else "",
                # NaN != NaN would make every cache lookup miss: a missing bound is None in the key
                None if pd.isna(margin["min_age"]) else margin["min_age"],
                None if pd.isna(margin["max_age"]) else margin["max_age"])
        reason = margin["reason"] if isinstance(margin["reason"], str) else ""
        counts = group_counts(spec)
        realised, n_units = np.nan, 0
        if isinstance(counts, str):
            reason = "; ".join(r for r in (reason, counts) if r)
        else:
            n_eligible, n_member = counts.get(margin["ars5"], (0, 0))
            n_units = n_eligible
            if n_eligible > 0:
                realised = n_member / n_eligible
            else:
                reason = "; ".join(r for r in (reason, "no eligible unit in the district") if r)
        if pd.isna(margin["target_share"]) and not reason:
            reason = "; ".join(r for r in (reason, "no target share") if r)
        home_counts = counts if solve_district_column is None else group_counts(spec, "home")
        realised_home, n_home = np.nan, 0
        if not isinstance(home_counts, str):
            n_home_eligible, n_home_member = home_counts.get(margin["ars5"], (0, 0))
            n_home = n_home_eligible
            realised_home = n_home_member / n_home_eligible if n_home_eligible > 0 else np.nan
        out_rows.append({**margin, "reason": reason, "realised_share": realised, "n_units": n_units,
                         "meets_target": bool(not reason and meets_target(realised, margin["target_share"])),
                         "realised_share_home": realised_home, "n_units_home": n_home, "district_basis": basis})
    fit = pd.DataFrame(out_rows, columns=list(FIT_COLUMNS))
    n_bad = int((fit["reason"] != "").sum())
    LOGGER.info("[control_acceptance] control fit: %d margins, %d evaluated (%.1f%%), %d with a reason, "
                "%d meet the target", len(fit), len(fit) - n_bad, 100.0 * (len(fit) - n_bad) / max(len(fit), 1),
                n_bad, int(fit["meets_target"].sum()))
    if n_bad:
        LOGGER.warning("[control_acceptance] %d margins could not be evaluated; reasons: %s", n_bad,
                       sorted(set(fit.loc[fit["reason"] != "", "reason"]))[:5])
    return fit


# --------------------------------------------------------------------------- #
# The diaries behind a class
# --------------------------------------------------------------------------- #

def diary_keys(persons: pd.DataFrame) -> tuple[pd.Series, pd.Series, str]:
    """The diary pair ``(household key, person key)`` of every person row, all rows kept.

    A person's diary is the plan source ``(source_H_ID, source_P_ID)`` where the population carries
    both columns, else ``(H_ID, P_ID)`` -- the precedence of ``trips_stage._donor_diary_frame``, which
    removes duplicate pairs and renumbers them and so cannot say which diary each placed person
    executes (``tests/test_control_acceptance.py`` proves the two agree on which columns win).
    Returns the two key series and the name of the column pair used.

    Raises:
        ValueError: the source columns are missing although rows are marked as completed members
            (``member_imputed`` True): their own pair is no diary.
    """
    if "source_H_ID" in persons.columns and "source_P_ID" in persons.columns:
        return persons["source_H_ID"], persons["source_P_ID"], "(source_H_ID, source_P_ID)"
    if MEMBER_IMPUTED_COLUMN in persons.columns:
        n_imputed = int(persons[MEMBER_IMPUTED_COLUMN].fillna(False).astype(bool).sum())
        if n_imputed:
            # A completed member (member_completion) executes the diary of its plan source, not of its own
            # (H_ID, P_ID); without the source columns its diary is unknown, so nothing can be counted.
            raise ValueError(f"diary_keys: {n_imputed} person rows are completed members ({MEMBER_IMPUTED_COLUMN} "
                             "True) but source_H_ID / source_P_ID are missing; their diary is unknown")
    LOGGER.info("[control_acceptance] diaries keyed by the own (H_ID, P_ID): no plan-source columns")
    return persons["H_ID"], persons["P_ID"], "(H_ID, P_ID)"


def diaries_behind(persons: pd.DataFrame, column: str, categories: Sequence[str],
                   *, min_age: int | None = None) -> pd.DataFrame:
    """Per district and category: the persons, the different executed diaries and their effective number.

    The persons of a (district, category) are first summed per diary (:func:`diary_keys`); the
    effective number (:func:`effective_number`) is then taken over those diary counts, so thirty
    persons who borrow one diary are ONE effective diary. Every (district, category) of the
    population gets a row, an empty one with zeros. ``min_age`` restricts to persons of that age and
    older (the control's universe). Persons without a diary key are not counted; their number is
    logged and put in ``out.attrs["n_persons_without_diary_key"]``.

    Columns: ``ars5, category, n_persons, n_diaries, n_effective_diaries``.
    """
    persons = persons.reset_index(drop=True)
    household_key, person_key, used = diary_keys(persons)
    ages, _ = _age_array(persons)
    in_universe = np.ones(len(persons), dtype=bool)
    if min_age is not None:
        if ages is None:
            raise KeyError(f"diaries_behind: min_age given but persons has none of {AGE_COLUMNS}")
        in_universe = ages >= min_age
    frame = pd.DataFrame({"ars5": _district_codes(persons).to_numpy(), "category": persons[column].to_numpy(),
                          "h": household_key.to_numpy(), "p": person_key.to_numpy()})
    keyless = frame["h"].isna() | frame["p"].isna()
    n_keyless = int((keyless & in_universe & frame["category"].isin(list(categories))).sum())
    (LOGGER.warning if n_keyless else LOGGER.info)(
        "[control_acceptance] diaries keyed by %s; %d persons of the classes %s have no diary key and "
        "are not counted", used, n_keyless, list(categories))
    frame = frame[in_universe & ~keyless & frame["ars5"].notna() & frame["category"].isin(list(categories))]
    per_diary = frame.groupby(["ars5", "category", "h", "p"]).size().rename("n").reset_index()
    districts = sorted(set(_district_codes(persons).dropna()))
    rows = []
    for ars5 in districts:
        for category in categories:
            counts = per_diary.loc[(per_diary["ars5"] == ars5) & (per_diary["category"] == category), "n"]
            rows.append({"ars5": ars5, "category": category, "n_persons": int(counts.sum()),
                         "n_diaries": int(len(counts)),
                         "n_effective_diaries": effective_number(counts.to_numpy())})
    out = pd.DataFrame(rows, columns=list(DIARY_COLUMNS))
    out.attrs["n_persons_without_diary_key"] = n_keyless
    return out


# --------------------------------------------------------------------------- #
# The acceptance points
# --------------------------------------------------------------------------- #

def _deviation_pp(realised_share, target_share) -> float:
    return abs(100.0 * (float(realised_share) - float(target_share)))


def _census_judgement(row_off, row_on) -> dict:
    """Point 2 of one school-degree margin: the realised share against the CENSUS share (``file_share``).

    Section 7.8 point 2 asks for the census shares, not for the shares the batch rescaled its totals to,
    so ``value`` / ``bound`` / ``passed`` use ``file_share``; the realised-versus-solve comparison of the
    run with the control goes into ``solve_value`` / ``solve_bound`` / ``solve_met`` beside it. The census
    counts persons by their actual district, so the census verdict uses ``realised_share_home`` (the home
    district); the solve columns use ``realised_share`` (the fit's basis, the solve geography in the
    script). A missing realised share or census share fails the row with the on run's reason. A reason of
    the on run that concerns only the solve (e.g. no KREIS total of the district in the solve) does not
    block the census comparison; it is kept in ``reason`` as a note on the solve columns.
    """
    realised, census = row_on["realised_share_home"], row_on["file_share"]
    realised_solve = row_on["realised_share"]
    on_reason = row_on["reason"] if isinstance(row_on["reason"], str) else ""
    solve_ok = not on_reason and not pd.isna(realised_solve) and not pd.isna(row_on["target_share"])
    out = {"target_basis": "census",
           "solve_value": _deviation_pp(realised_solve, row_on["target_share"]) if solve_ok else np.nan,
           "solve_bound": np.nan if pd.isna(row_on["target_share"]) else meets_target_bound_pp(row_on["target_share"]),
           "solve_met": bool(row_on["meets_target"]),
           "met_off": meets_target(row_off["realised_share_home"], row_off["file_share"]),
           "met_on": meets_target(realised, census),
           "district_basis": f"census verdict: {DISTRICT_BASIS_HOME}; solve_* columns: {row_on['district_basis']}"}
    if pd.isna(realised) or pd.isna(census):
        missing = "no realised share on the home district" if pd.isna(realised) else "no census share"
        out.update(value=np.nan, bound=np.nan if pd.isna(census) else meets_target_bound_pp(census), passed=False,
                   reason=f"on run: {on_reason or missing}")
        return out
    out.update(value=_deviation_pp(realised, census), bound=meets_target_bound_pp(census), passed=out["met_on"],
               reason=f"solve comparison only: {on_reason}" if on_reason else "")
    return out


def evaluate_control_runs(fit_off: pd.DataFrame, fit_on: pd.DataFrame,
                          diaries_on: pd.DataFrame) -> pd.DataFrame:
    """Acceptance points 1 to 4 of ADR-0219 decision 11 per scope (district, control, category).

    1. the new control meets its target (run with the control on), judged on the share its solve used and
       counted on the fit's district basis (the solve geography in the script);
    2. each school-degree control meets its CENSUS share (run with the control on): ``value`` / ``bound``
       / ``passed`` against ``file_share`` (the census share over the completed degrees), the comparison
       with the solve's share reported beside it (:func:`_census_judgement`);
    3. at least :data:`MIN_EFFECTIVE_DIARIES` effective diaries behind the early and behind the late
       persons of every home district (:func:`diaries_behind` of the run with the control on);
    4. no hard control that meets its target with the control off misses it with the control on (each
       run judged on its own solve's shares); one that already misses with the control off cannot
       regress, passes here and is listed with that statement in ``reason``.

    Every district, control and category must be present in BOTH runs: a missing one is a failed row
    with its reason (the control is the one of its point; point 4 covers the hard controls other than the
    new one). A margin with a reason in either run fails its row with that reason (point 2: see
    :func:`_census_judgement`). Whether the two runs form an OFF/ON pair at all is point 0
    (:func:`check_run_pair`), which the caller adds.

    Returns :data:`ACCEPTANCE_COLUMNS`; ``value`` / ``bound`` are percentage points of deviation for
    points 1, 2 and 4 and the effective number of diaries for point 3.
    """
    for name, fit in (("off", fit_off), ("on", fit_on)):
        if "file_share" not in fit.columns:
            raise KeyError(f"evaluate_control_runs: the {name} fit has no file_share column (the census share "
                           "of point 2); build its margins with margins_for_entries / apply_solve_targets")
        missing = [c for c in ("realised_share_home", "district_basis") if c not in fit.columns]
        if missing:
            raise KeyError(f"evaluate_control_runs: the {name} fit lacks {missing} (the home-district share of "
                           "point 2 and the district basis); build it with control_fit")
    key = ["ars5", "control", "category"]
    off = fit_off.set_index(key)
    on = fit_on.set_index(key)
    keys = sorted(set(off.index) | set(on.index))
    rows = []

    def add(point, ars5, control, category, value, bound, unit, passed, met_off=None, met_on=None, reason="",
            target_basis="", solve_value=np.nan, solve_bound=np.nan, solve_met=None, district_basis=""):
        rows.append({"point": point, "scope": f"{ars5}/{control}/{category}", "ars5": ars5,
                     "control": control, "category": category, "value": value, "bound": bound,
                     "unit": unit, "passed": bool(passed), "met_off": met_off, "met_on": met_on,
                     "reason": reason, "target_basis": target_basis, "solve_value": solve_value,
                     "solve_bound": solve_bound, "solve_met": solve_met, "district_basis": district_basis})

    for k in keys:
        ars5, control, category = k
        in_off, in_on = k in off.index, k in on.index
        row_off = off.loc[k] if in_off else None
        row_on = on.loc[k] if in_on else None
        tier = (row_on if in_on else row_off)["tier"]
        if control == WORK_TIME_CLASS_CONTROL:
            point = 1
        elif control.startswith(SCHOOL_CONTROL_PREFIX):
            point = 2
        elif tier == "hard":
            point = 4
        else:
            continue
        basis = "census" if point == 2 else "solve"
        absent = [name for name, present in (("without the control", in_off), ("with the control", in_on))
                  if not present]
        if absent:
            add(point, ars5, control, category, np.nan, np.nan, "pp", False,
                reason=f"not present in the run {' and '.join(absent)}", target_basis=basis)
            continue
        if point == 2:
            judged = _census_judgement(row_off, row_on)
            add(2, ars5, control, category, judged.pop("value"), judged.pop("bound"), "pp", judged.pop("passed"),
                **judged)
            continue
        bad = [f"{name} run: {r['reason']}" for name, r in (("off", row_off), ("on", row_on)) if r["reason"]]
        value = np.nan if row_on["reason"] else _deviation_pp(row_on["realised_share"], row_on["target_share"])
        bound = np.nan if pd.isna(row_on["target_share"]) else meets_target_bound_pp(row_on["target_share"])
        met_off, met_on = bool(row_off["meets_target"]), bool(row_on["meets_target"])
        bases = sorted({str(row_off["district_basis"]), str(row_on["district_basis"])})
        if point == 1:
            bad = [b for b in bad if b.startswith("on run")]
            add(point, ars5, control, category, value, bound, "pp", not bad and met_on, met_off, met_on,
                "; ".join(bad), basis, district_basis=str(row_on["district_basis"]))
        elif bad:
            add(point, ars5, control, category, value, bound, "pp", False, met_off, met_on, "; ".join(bad), basis,
                district_basis=" / ".join(bases))
        else:
            note = "" if met_off else "already misses the target with the control off"
            add(point, ars5, control, category, value, bound, "pp", (not met_off) or met_on, met_off, met_on, note,
                basis, district_basis=" / ".join(bases))

    districts = sorted({k[0] for k in on.index if k[1] == WORK_TIME_CLASS_CONTROL}
                       | set(diaries_on["ars5"]))
    diaries = diaries_on.set_index(["ars5", "category"])
    for ars5 in districts:
        for category in DIARY_CLASSES:
            if (ars5, category) not in diaries.index:
                add(3, ars5, "diaries", category, np.nan, MIN_EFFECTIVE_DIARIES, "effective diaries", False,
                    reason="no diary row for the district and class in the run with the control",
                    district_basis=DISTRICT_BASIS_HOME)
                continue
            effective = float(diaries.loc[(ars5, category), "n_effective_diaries"])
            add(3, ars5, "diaries", category, effective, MIN_EFFECTIVE_DIARIES, "effective diaries",
                effective >= MIN_EFFECTIVE_DIARIES, district_basis=DISTRICT_BASIS_HOME)

    result = pd.DataFrame(rows, columns=list(ACCEPTANCE_COLUMNS)).sort_values(
        ["point", "ars5", "control", "category"], kind="stable").reset_index(drop=True)
    for point, group in result.groupby("point"):
        LOGGER.info("[control_acceptance] point %d: %d/%d rows passed", point, int(group["passed"].sum()), len(group))
    return result


# --------------------------------------------------------------------------- #
# Point 0: the two runs form an OFF/ON pair
# --------------------------------------------------------------------------- #

#: ``control`` of the point-0 rows.
RUN_PAIR_CONTROL = "run_pair"
#: The batch output PopulationSim writes and the stage merges (owner: ``popsim.merge``).
BATCH_OUTPUT_FILE = DEFAULT_OUTPUT_NAME


def point_zero_rows(scope: str, problems: Sequence[str], passed_reason: str) -> pd.DataFrame:
    """:data:`ACCEPTANCE_COLUMNS` rows of point 0 for one check: one failed row per problem, else one passed row
    with ``passed_reason``. Problems are logged as errors."""
    base = {"point": 0, "scope": scope, "ars5": "", "control": RUN_PAIR_CONTROL, "category": "",
            "value": np.nan, "bound": np.nan, "unit": "", "met_off": None, "met_on": None, "target_basis": "",
            "solve_value": np.nan, "solve_bound": np.nan, "solve_met": None, "district_basis": ""}
    for problem in problems:
        LOGGER.error("[control_acceptance] invalid OFF/ON pair (%s): %s", scope, problem)
    rows = ([{**base, "passed": False, "reason": problem} for problem in problems] if problems
            else [{**base, "passed": True, "reason": passed_reason}])
    return pd.DataFrame(rows, columns=list(ACCEPTANCE_COLUMNS))


class ControlSignatureError(ValueError):
    """The control signatures of a solve's donors cannot be built from its batch folders."""


def solve_control_signatures(work_dir, seed_households: pd.DataFrame, seed_persons: pd.DataFrame) -> pd.Series:
    """The control signature of every donor household of a run's solve, as one group number per donor.

    Two donors with one signature count alike in every control of the solve at every geography: the 0/1
    value of each household control and the number of matching members of each person control. The controls
    are every row of the run's own ``batch_*/configs/controls.csv`` (``seed_table``, ``expression``),
    evaluated on the batch seed (:func:`read_batch_seed`) as PopulationSim evaluates them. This is the
    definition of ``popsim.placement_income.donor_control_signatures``, whose catalog is the enforced one
    (``popsim.stage._placement_income_catalog``); the income placement moves a donor only to a slot of
    another donor with the same signature (``placement_income.reallocate_slots``).

    The expressions are code of the run's own control list and are evaluated: pass only a work directory
    of your own run (the stage cache file is a pickle with the same trust).

    Returns a Series indexed by the donor id as text (the normalised ``H_ID``) with the group number.

    Raises:
        ControlSignatureError: a batch without ``configs/controls.csv``, a seed table other than
            ``households`` / ``persons``, or an expression that does not evaluate on the batch seed.
    """
    controls: dict = {}
    for batch in sorted(p for p in Path(work_dir).glob("batch_*") if p.is_dir()):
        path = batch / "configs" / "controls.csv"
        if not path.is_file():
            raise ControlSignatureError(f"{batch.name} has no configs/controls.csv")
        table = pd.read_csv(path, comment="#")
        missing = [c for c in ("seed_table", "expression") if c not in table.columns]
        if missing:
            raise ControlSignatureError(f"{batch.name}/configs/controls.csv lacks column(s) {missing}")
        for seed_table, expression in zip(table["seed_table"].astype(str), table["expression"].astype(str)):
            controls.setdefault((seed_table.strip(), expression.strip()), batch.name)
    households = seed_households.reset_index(drop=True)
    persons = seed_persons.reset_index(drop=True)
    donors = _normalised_key(households["H_ID"], "H_ID").astype(str).to_numpy()
    person_donors = _normalised_key(persons["H_ID"], "H_ID").astype(str).to_numpy()
    namespace = {"households": households, "persons": persons, "np": np, "pd": pd}
    lengths = {"households": len(households), "persons": len(persons)}
    columns = []
    for (seed_table, expression), batch_name in controls.items():
        if seed_table not in lengths:
            raise ControlSignatureError(f"{batch_name}: control with unknown seed table {seed_table!r}")
        try:
            values = np.asarray(eval(expression, {"__builtins__": {}}, namespace), dtype=bool)
        except (AttributeError, KeyError, NameError, TypeError, SyntaxError, ValueError) as error:
            raise ControlSignatureError(f"{batch_name}: the {seed_table} control expression {expression!r} does not "
                                        f"evaluate on the batch seed ({type(error).__name__}: {error})") from error
        if values.shape != (lengths[seed_table],):
            raise ControlSignatureError(f"{batch_name}: the {seed_table} control expression {expression!r} gave "
                                        f"{values.shape} values for {lengths[seed_table]} seed rows")
        if seed_table == "households":
            columns.append(values.astype("int64"))
        else:
            per_donor = pd.Series(values.astype("int64")).groupby(person_donors).sum()
            columns.append(per_donor.reindex(donors, fill_value=0).to_numpy(dtype="int64"))
    if columns:
        groups = np.unique(np.column_stack(columns), axis=0, return_inverse=True)[1].reshape(-1)
    else:
        groups = np.zeros(len(donors), dtype="int64")
    LOGGER.info("[control_acceptance] control signatures of the solve: %d donor households, %d distinct controls, "
                "%d signature group(s)", len(donors), len(columns), len(set(groups.tolist())))
    return pd.Series(groups, index=donors)


def _multiset_difference(stage: pd.DataFrame, output: pd.DataFrame, by) -> tuple:
    """``(surplus, missing)``: stage rows beyond the output's rows of their ``by`` group, and output rows the
    stage lacks, both with multiplicity."""
    difference = stage.groupby(by).size().sub(output.groupby(by).size(), fill_value=0)
    return int(difference.clip(lower=0).sum()), int((-difference).clip(lower=0).sum())


def stage_matches_work_dir(households: pd.DataFrame, work_dir, seed_households: pd.DataFrame,
                           seed_persons: pd.DataFrame) -> dict | None:
    """Whether the placed households of a stage cache file are the population the solve of ``work_dir`` placed.

    Every batch writes the households it placed, one row per placed household with its 100 m cell and donor
    id (``batch_*/output/final_expanded_household_ids.csv``: ``ZENSUS100m``, ``H_ID``). The stage merges these
    rows (``popsim.merge``), and its default income placement then gives slots to OTHER donors of the same
    control signature (``placement_income.reallocate_slots``) before one household is built per row
    (``expand.assign_synthetic_household_ids``). So the stage's (cell, donor) pairs are NOT the batch rows,
    and the comparison is made at the levels the placement preserves, in BOTH directions and with
    multiplicities (a stage that lacks households fails like one with foreign households):

    * the number of households, and the households per placed cell (every slot keeps its cell);
    * the clones per donor over the whole run (every donor keeps its number of clones);
    * the households per cell and control signature (:func:`solve_control_signatures`; a slot only takes a
      donor of the signature it had).

    A population of another solve with the same cells and size fails the clones per donor wherever the two
    solves weighted a donor differently. Two independent runs that placed the same households pass; they
    stay apart by their provenance (file names, synpp hashes, digests; the script's summary). A stage
    without the income placement passes too (its pairs are the batch rows).

    The first two levels follow from the stage's code alone and have no override. The signature level also
    needs the batch control list to split the donors no finer than the placement's own catalog did; that is
    the design of ``popsim.stage._placement_income_catalog`` and UNVERIFIED on a real run, so a MISMATCH at
    it is reported apart (``signature_problem``) and the caller may accept it explicitly
    (``scripts/evaluate_work_time_class_runs.py --allow-control-signature-mismatch``). Signatures that
    cannot be built at all are no such mismatch: a control expression that does not evaluate
    (:class:`ControlSignatureError`) or a placed donor without a row in the batch seed (the seed join of
    the evaluation would fail on it) is in ``problems`` and has no override.

    Returns ``None`` when no batch folder holds the output file (a work directory without finished
    batches: nothing to check, the caller logs and reports it), else a dict: ``n_households``,
    ``n_output_rows``, ``n_moved`` (stage households whose own (cell, donor) pair is no batch row: moved by
    the placement, or foreign), ``problems`` (texts of the failures without an override, signatures that
    cannot be built included; empty when there is none) and ``signature_problem`` (text of a mismatch at
    the signature level, or ``None``).

    Raises:
        FileNotFoundError: no ``batch_*`` folder.
        ValueError: only some batches hold the output (an incomplete work directory), or a needed column
            is missing.
    """
    batches = sorted(p for p in Path(work_dir).glob("batch_*") if p.is_dir())
    if not batches:
        raise FileNotFoundError("stage_matches_work_dir: no batch_* folder in the work directory")
    paths = [b / "output" / BATCH_OUTPUT_FILE for b in batches]
    present = [p for p in paths if p.is_file()]
    if not present:
        return None
    if len(present) != len(paths):
        missing = [b.name for b, p in zip(batches, paths) if not p.is_file()]
        raise ValueError(f"stage_matches_work_dir: {len(missing)} of {len(paths)} batches have no "
                         f"output/{BATCH_OUTPUT_FILE} (e.g. {missing[:3]}); the work directory is incomplete")
    output = pd.concat([pd.read_csv(p, dtype={PLACED_CELL_COLUMN: str}, usecols=[PLACED_CELL_COLUMN, "H_ID"])
                        for p in present], ignore_index=True)
    for column in (PLACED_HOUSEHOLD_ID, PLACED_CELL_COLUMN, "H_ID"):
        if column not in households.columns:
            raise ValueError(f"stage_matches_work_dir: the stage households lack column {column!r}")
    placed = households.drop_duplicates(PLACED_HOUSEHOLD_ID)

    def keys(frame):
        return pd.DataFrame({"cell": frame[PLACED_CELL_COLUMN].astype(str).str.strip().to_numpy(),
                             "donor": _normalised_key(frame["H_ID"], "H_ID").astype(str).to_numpy()})

    stage_keys, output_keys = keys(placed), keys(output)
    n_stage, n_output = len(stage_keys), len(output_keys)
    problems = []
    if n_stage > n_output:
        problems.append(f"it holds {n_stage - n_output} household(s) more than the batch outputs have rows")
    elif n_stage < n_output:
        problems.append(f"it lacks {n_output - n_stage} household(s) of the batch outputs' rows")
    for by, label in (("cell", "households per cell"), ("donor", "clones per donor")):
        surplus, missing = _multiset_difference(stage_keys, output_keys, by)
        if surplus or missing:
            problems.append(f"the {label} differ from the batch outputs: {surplus} household(s) beyond and "
                            f"{missing} short of the rows of their {by}")
    n_moved = _multiset_difference(stage_keys, output_keys, ["cell", "donor"])[0]

    signature_problem = None
    try:
        signatures = solve_control_signatures(work_dir, seed_households, seed_persons)
    except ControlSignatureError as error:
        problems.append(f"the control signatures of the solve's donors cannot be built ({error})")
    else:
        stage_keys["signature"] = stage_keys["donor"].map(signatures)
        output_keys["signature"] = output_keys["donor"].map(signatures)
        n_unknown = int(stage_keys["signature"].isna().sum() + output_keys["signature"].isna().sum())
        surplus, missing = _multiset_difference(stage_keys.dropna(subset=["signature"]),
                                                output_keys.dropna(subset=["signature"]), ["cell", "signature"])
        if n_unknown:
            problems.append(f"{n_unknown} placed household(s) or batch output row(s) name a donor without a row in "
                            "the batch seed, so they have no control signature")
        elif surplus or missing:
            signature_problem = (f"the households per cell and control signature differ from the batch outputs: "
                                 f"{surplus} household(s) beyond and {missing} short of the rows of their cell and "
                                 "signature (the income placement only exchanges donors of one control signature)")
    result = {"n_households": n_stage, "n_output_rows": n_output, "n_moved": n_moved, "problems": problems,
              "signature_problem": signature_problem}
    LOGGER.info("[control_acceptance] stage vs work directory: %d placed households, %d batch output rows; %d "
                "(%.2f%%) are no batch row with their own cell and donor (moved by the income placement, or "
                "foreign); failures without an override: %d; mismatch of the control signatures per cell: %s",
                n_stage, n_output, n_moved, 100.0 * n_moved / max(n_stage, 1), len(problems),
                signature_problem or "none")
    return result


def member_roster_problems(persons: pd.DataFrame, seed_persons: pd.DataFrame) -> list:
    """Why the members of the placed households are not the members their donors have; empty when they are.

    The stage builds every placed household's persons by ``popsim.expand.expand_to_persons``: the donor
    household's persons joined on ``H_ID``, one row per (placed household, donor person ``P_ID``), from the
    completed donor persons when member completion is on (fillers carry the host ``H_ID`` and their own
    ``P_ID``, ``popsim.member_completion``). The batch seed persons (:func:`read_batch_seed`) are those donor
    persons projected for the solve, keyed by the same (``H_ID``, ``P_ID``), and the income placement
    (``placement_income.reallocate_slots``) only changes which donor a slot holds. So every placed household
    must hold exactly the seed roster of its donor, each member once. :func:`stage_matches_work_dir` checks
    the households; this checks their members with multiplicity, which a person count cannot (a member put
    in place of another keeps the count).

    ``persons``: the placed persons (``household_id``, ``H_ID``, ``P_ID``, ``person_id``); a lacking column or a
    missing donor key value is one problem text (the members cannot be compared). Otherwise one problem text per
    cause, each with the persons and placed households concerned: a placed household whose persons name more
    than one donor, a duplicated ``person_id``, a member of the donor roster missing, a member repeated, a
    person not in the donor roster. The persons that match their roster are logged as a rate.

    UNVERIFIED on a real run: that the seed persons cover the expansion's donor persons on the legacy path
    without member completion (there the stage reloads the donor persons from the MiD files); a mismatch
    there shows up here as missing or foreign members.
    """
    lacking = [c for c in (PLACED_HOUSEHOLD_ID, "person_id", "H_ID", "P_ID") if c not in persons.columns]
    if lacking:
        LOGGER.error("[control_acceptance] member roster: the stage persons lack column(s) %s", lacking)
        return [f"the stage persons lack the column(s) {lacking}, so their members cannot be compared with the "
                "donor rosters"]
    try:
        stage = pd.DataFrame({
            "household": persons[PLACED_HOUSEHOLD_ID].astype(str).to_numpy(),
            "donor": _normalised_key(persons["H_ID"], "H_ID").astype(str).to_numpy(),
            "member": _normalised_key(persons["P_ID"], "P_ID").astype(str).to_numpy()})
    except ValueError as error:  # a missing donor key value (_normalised_key)
        LOGGER.error("[control_acceptance] member roster: the stage persons' donor keys cannot be read (%s)", error)
        return [f"the donor keys of the stage persons cannot be read ({error}), so their members cannot be "
                "compared with the donor rosters"]
    seed = pd.DataFrame({"donor": _normalised_key(seed_persons["H_ID"], "H_ID").astype(str).to_numpy(),
                         "member": _normalised_key(seed_persons["P_ID"], "P_ID").astype(str).to_numpy()})
    problems = []
    n_donors = stage.groupby("household")["donor"].nunique()
    mixed = n_donors[n_donors > 1].index
    if len(mixed):
        problems.append(f"{len(mixed)} placed household(s) hold persons of more than one donor household (H_ID; "
                        f"e.g. {list(mixed[:3])})")
    duplicated = persons["person_id"].astype(str).duplicated(keep=False)
    if duplicated.any():
        problems.append(f"{int(duplicated.sum())} of {len(persons)} persons share a person_id with another person "
                        f"(e.g. {persons.loc[duplicated, 'person_id'].astype(str).unique()[:3].tolist()})")
    # expected roster: every placed household (with its first person's donor) times its donor's seed members
    households = stage.drop_duplicates("household")[["household", "donor"]]
    expected = households.merge(seed, on="donor", how="inner").groupby(["household", "member"]).size()
    placed = stage.groupby(["household", "member"]).size()
    difference = placed.sub(expected, fill_value=0)
    in_roster = difference.index.isin(expected.index)
    missing = (-difference).clip(lower=0)
    repeated = difference.clip(lower=0).where(in_roster, 0)
    foreign = difference.where(~in_roster, 0)
    for counts, label in ((missing, "member(s) of the donor roster missing"),
                          (repeated, "member(s) repeated beyond the donor roster"),
                          (foreign, "person(s) not in the donor roster of their household's donor")):
        if counts.sum() > 0:
            hit = counts[counts > 0].index.get_level_values("household").unique()
            problems.append(f"{int(counts.sum())} {label} in {len(hit)} placed household(s) (e.g. {list(hit[:3])})")
    matched = int(np.minimum(placed, expected.reindex(placed.index, fill_value=0)).sum())
    LOGGER.info("[control_acceptance] member roster: %d of %d placed persons (%.2f%%) match the seed roster of "
                "their donor; %d expected roster members", matched, len(stage),
                100.0 * matched / max(len(stage), 1), int(expected.sum()))
    if not problems and (matched != len(stage) or matched != int(expected.sum())):  # keep the count honest
        problems.append(f"only {matched} of {len(stage)} placed persons match the {int(expected.sum())} members "
                        "of their donors' rosters")
    return problems


def check_run_pair(solve_off: pd.DataFrame, solve_on: pd.DataFrame, *, configured_off: Sequence[str],
                   configured_on: Sequence[str], control: str = WORK_TIME_CLASS_CONTROL) -> pd.DataFrame:
    """Point 0: whether the two runs are a real OFF/ON pair; the paired verdict of points 1 to 4 needs it.

    ``solve_off`` / ``solve_on``: :func:`read_solve_kreis_targets` of each run (the KREIS control fields its
    batches really solved). ``configured_off`` / ``configured_on``: the registry entry names the evaluation's
    configuration resolves to without and with the control; point 4 is built from ``configured_on``.

    The pair is valid when all hold:

    * the run with the control solved every field of the selected registry entry;
    * the run without it solved none of them (the same run passed twice fails here);
    * all other KREIS fields have identical district targets in both runs;
    * the configured registry entries of each run equal the entries its batches solved
      (:func:`solve_entry_names`), so the control list point 4 covers is the one really solved.

    Returns :data:`ACCEPTANCE_COLUMNS` rows of point 0: one passed row for a valid pair, else one failed row
    per broken condition with its reason. The caller treats a failed point-0 row as an invalid pair.
    """
    prefix = f"{control}_"
    entries = {"off": set(solve_entry_names(solve_off)), "on": set(solve_entry_names(solve_on))}
    fields_off = {c for c in solve_off.columns if not c.startswith(prefix)}
    fields_on = {c for c in solve_on.columns if not c.startswith(prefix)}
    problems = []
    if control not in entries["on"]:
        problems.append(f"the run with the control did not solve the {control} control")
    unexpected = sorted(c for c in solve_off.columns if c.startswith(prefix))
    if unexpected:
        problems.append(f"the run without the control solved {control} fields {unexpected} "
                        "(the same run passed twice, or the control was on in both)")
    if fields_off != fields_on:
        problems.append(f"the other KREIS controls differ between the runs: only with the control "
                        f"{sorted(fields_on - fields_off)}, only without it {sorted(fields_off - fields_on)}")
    elif set(solve_off.index) != set(solve_on.index):
        problems.append("the runs cover different KREIS districts")
    else:
        changed = [field for field in sorted(fields_off)
                   if not np.allclose(solve_off[field], solve_on.loc[solve_off.index, field],
                                      rtol=0, atol=1e-9)]
        if changed:
            problems.append(f"other KREIS targets differ between the runs: {changed}")
    for name, configured in (("off", configured_off), ("on", configured_on)):
        configured = set(configured)
        if configured != entries[name]:
            label = "with" if name == "on" else "without"
            problems.append(f"the configured registry controls of the run {label} the control differ from those "
                            f"its batches solved: configured only {sorted(configured - entries[name])}, solved only "
                            f"{sorted(entries[name] - configured)}")
    if not problems:
        LOGGER.info("[control_acceptance] OFF/ON pair valid: %s only in the run with the control, %d other KREIS "
                    "control fields in both, configured and solved registry controls agree",
                    control, len(fields_on))
    return point_zero_rows(
        "run pair", problems,
        f"{control} solved only with the control; {len(fields_on)} other KREIS control fields solved "
        "in both runs; configured registry controls equal the solved ones")
