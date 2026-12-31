"""Guard and table writer for the input consistency of the PopulationSim batches (#658, Task A6).

``braunschweig.popsim.input_consistency`` measures how far the KREIS control table of one batch
disagrees with its grid tables. This module acts on the measurement in the parent process, where
the batch folders are assembled (``mid.batch_folders.assemble_batch_folder``), BEFORE any
PopulationSim process starts:

* every batch appends its summary to one CSV (``batch`` column first), whatever the config;
* the guard raises ``ValueError`` for the pairs below, but only for the pairs whose config key is
  at its new value, because only then the pair is meant to hold (legacy values keep writing the
  table and never raise);
* the recorder also collects the counts the library steps of Part A produce (universe
  apportionment, KREIS following the grids, employment level), for the stage report file.

ASSUMPTIONS
-----------
* ``GRID_EQUAL_PAIRS`` are the KREIS controls that ``kreis_controls_follow_grids`` sets to the sum of
  their grid (Task A4, ``control_spec.kreis_grid_pairs``): they must agree to float noise.
* ``AGE_UNIVERSE_PAIRS`` are the pairs between a KREIS family on an age universe and the Zensus age
  x sex bands of that universe. They carry a rounding residual of the apportioned targets, so the
  bound is the configurable relative tolerance, applied only to Kreis parts with enough persons
  (a small part has a large relative rounding residual and no statistical weight). The default
  bound 0.05 is an ASSUMPTION-grade design bound, not a measured tolerance. ``persons_all`` is
  special: its KREIS side (``trip_class``) is split over the batches by the population share
  (``POP_TOTAL`` of the cells) in the legacy AND the ``universe`` mode, so it holds only as far as
  ``POP_TOTAL`` agrees with the sum of the age x sex bands per cell. Its measured size on the
  production tables is in ``docs/runs/popsim-input-consistency-2026-11-18.yml``. It stays guarded.
  ``persons_15plus_vocational`` (#927) is measured, and then judged like the others, only while
  ``seed_resolve_vocational_degree`` is on (``input_consistency.VOCATIONAL_PAIR``).
* The pairs ``households``, ``persons_14plus_low`` / ``persons_14plus_high`` (bounds, not
  equalities) and the ``ratio`` pair ``employed_survey`` are measured and written, never guarded.
* The student entries (A3 of the student design, ADR-0211; ``input_consistency.kreis_pairs``): the
  age-range pairs ``persons_18_29`` / ``persons_30plus`` replace ``persons_18plus`` and are judged
  like it (``AGE_UNIVERSE_PAIRS``). Of the two at-most pairs, ``STUDENT_BOUND_PAIRS_GUARDED`` (the
  students with a work leg within the non-employed persons with a work leg) is a violation whenever
  a Kreis part exceeds its bound by more than ``input_consistency.TOLERANCE``: no relative tolerance
  and no ``min_persons`` (the default minimum would exempt every part, its students being far
  fewer), enforced whenever the pair is measured. ``STUDENT_BOUND_PAIRS_REPORTED`` (the students
  with a flat-rate ticket within the flat-rate holders) is written and counted, never raised. Both
  are judged after the employment bridge has set the employed levels (``record_batch`` runs after
  it in ``mid.batch_folders.assemble_batch_folder``), because the bridge moves persons between the
  employed and the non-employed classes of ``work_by_employment``. ASSUMPTION: the two sides of a
  bound are split over the batches by DIFFERENT universes (the student entries by the persons aged
  18 to 29, ``work_by_employment`` and ``pt_ticket_group4`` by those aged 14 or older), so a Kreis
  part with many young persons can break a bound that the Kreis totals keep. The recorder
  therefore also sums both sides over the batch parts of each Kreis and reports the Kreis totals
  above the bound (``report()["student_bounds"]``); only the part-level work bound raises.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

from braunschweig.popsim import folders
from braunschweig.popsim import input_consistency as ic

logger = logging.getLogger(__name__)
_TAG = "[popsim_input_consistency]"

#: File name of the per-run table, inside the PopulationSim work directory.
TABLE_FILE_NAME = "popsim_input_consistency.csv"

#: Pair labels (``input_consistency.KREIS_FINE_PAIRS``) of the KREIS controls that follow a grid
#: (Task A4): ``number_of_cars_*``, ``number_of_bicycles_*``, ``employed``. Listed, not derived.
GRID_EQUAL_PAIRS = (
    "cars_0", "cars_1", "cars_2", "cars_3plus",
    "bicycles_0", "bicycles_1", "bicycles_2", "bicycles_3", "bicycles_4plus",
    "employed",
)
#: Pair labels of the age-universe pairs (KREIS family vs Zensus age x sex bands). Listed, not derived.
AGE_UNIVERSE_PAIRS = ("persons_0_17", "persons_18plus", "persons_18_29", "persons_30plus",
                      "persons_all", "persons_15plus_vocational")
#: Pair labels of the at-most pairs of the student entries that raise (see ASSUMPTIONS).
STUDENT_BOUND_PAIRS_GUARDED = ("students_work_within_nonemployed_work",)
#: Pair labels of the at-most pairs of the student entries that are written and counted only.
STUDENT_BOUND_PAIRS_REPORTED = ("students_flatrate_within_flatrate",)
STUDENT_BOUND_PAIRS = STUDENT_BOUND_PAIRS_GUARDED + STUDENT_BOUND_PAIRS_REPORTED
#: Relative difference above which a grid-following pair is a violation (float noise).
GRID_EQUAL_TOLERANCE = 1e-6


def guard_violations(summary: pd.DataFrame, *, check_grid_pairs: bool, check_age_pairs: bool,
                     age_tolerance: float, min_persons: float) -> pd.DataFrame:
    """The KREIS rows of ``summary`` (``input_consistency.summarize``) that break the guard.

    ``grid pair``: relative difference (``share``) above :data:`GRID_EQUAL_TOLERANCE`, or any
    difference above ``input_consistency.TOLERANCE`` against a grid sum of 0.
    ``age pair``: ``share`` above ``age_tolerance`` in a Kreis part whose grid sum (``base``) is at
    least ``min_persons``. ``student bound`` (:data:`STUDENT_BOUND_PAIRS_GUARDED`): an excess
    (``amount``) above ``input_consistency.TOLERANCE`` in any Kreis part, whatever the two flags.
    ``ratio_reported`` and ``skipped`` rows are never in the result.
    Columns of the result: those of ``summary``.
    """
    kreis = summary[summary["scope"] == "kreis"]
    amount, base, share = kreis["amount"], kreis["base"], kreis["share"]
    # A grid sum of 0 has no relative difference (NaN share): any difference against it counts.
    broken_against_zero = (base == 0) & (amount > ic.TOLERANCE)
    grid = kreis["check"].isin(GRID_EQUAL_PAIRS) & check_grid_pairs & (
        (share > GRID_EQUAL_TOLERANCE) | broken_against_zero)
    age = kreis["check"].isin(AGE_UNIVERSE_PAIRS) & check_age_pairs & (base >= min_persons) & (
        (share > age_tolerance) | broken_against_zero)
    bound = kreis["check"].isin(STUDENT_BOUND_PAIRS_GUARDED) & (amount > ic.TOLERANCE)
    return kreis[grid | age | bound]


def max_relative_differences(summary: pd.DataFrame, *, check_grid_pairs: bool, check_age_pairs: bool,
                             min_persons: float) -> tuple:
    """``(measured, guarded)``: largest relative difference of the KREIS pairs of ``summary``.

    ``measured``: over every grid-following and age-universe pair row, enforced or not.
    ``guarded``: over the rows the guard judges (their group is enforced; an age-universe row also
    needs a grid sum of at least ``min_persons``). 0.0 when there is no finite value.
    """
    kreis = summary[summary["scope"] == "kreis"]
    grid = kreis["check"].isin(GRID_EQUAL_PAIRS)
    age = kreis["check"].isin(AGE_UNIVERSE_PAIRS)

    def largest(mask) -> float:
        values = kreis.loc[mask, "share"].to_numpy(dtype=float)
        return float(np.nanmax(values)) if np.isfinite(values).any() else 0.0

    judged = (grid & check_grid_pairs) | (age & check_age_pairs & (kreis["base"] >= min_persons))
    return largest(grid | age), largest(judged)


class ConsistencyRecorder:
    """Per-run collector: writes the table, enforces the guard and keeps the counts for the report.

    One instance per run, created by the stage and handed to ``mid.run_popsim_mid``. The CSV of an
    earlier run is removed on construction (the table always describes this run's batches).

    ``check_grid_pairs`` / ``check_age_pairs`` switch the two guard groups
    (``kreis_controls_follow_grids`` / ``kreis_batch_apportionment == "universe"``). ``pairs``: the
    KREIS pairs measured per batch (``input_consistency.kreis_pairs`` of the run's active entries).
    """

    def __init__(self, csv_path, *, check_grid_pairs: bool, check_age_pairs: bool,
                 age_tolerance: float, min_persons: float, pairs=ic.KREIS_FINE_PAIRS):
        self.csv_path = Path(csv_path)
        self.check_grid_pairs = bool(check_grid_pairs)
        self.check_age_pairs = bool(check_age_pairs)
        self.age_tolerance = float(age_tolerance)
        self.min_persons = float(min_persons)
        self.pairs = tuple(pairs)
        self._bound_pairs = [p for p in self.pairs if p.label in STUDENT_BOUND_PAIRS]
        # Per student bound pair: Kreis -> [students, bound], summed over the batch parts.
        self._bound_totals: dict[str, dict[str, list]] = {p.label: {} for p in self._bound_pairs}
        self.n_reported_above_bound = 0
        self.max_rel_measured = 0.0
        self.max_rel_guarded = 0.0
        self.n_rows = 0
        self.n_batches = 0
        self.n_violations = 0
        self.sections: dict[str, dict] = {}
        self._skipped: set = set()
        self._once: set = set()
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self.csv_path.unlink(missing_ok=True)

    # --- counts of the Part A steps -----------------------------------------------------------
    def add(self, section: str, **numbers) -> None:
        """Add ``numbers`` to the running sums of ``section`` (summed over batches)."""
        target = self.sections.setdefault(section, {})
        for name, value in numbers.items():
            target[name] = target.get(name, 0) + value

    def set(self, section: str, **values) -> None:
        """Store run-wide ``values`` (replacing earlier ones) in ``section``."""
        self.sections.setdefault(section, {}).update(values)

    def first_time(self, key: str) -> bool:
        """True the first time ``key`` is asked (for a message that is logged once per run)."""
        if key in self._once:
            return False
        self._once.add(key)
        return True

    # --- the batch hook -------------------------------------------------------------------------
    def record_batch(self, batch: str, control_totals: Mapping[str, pd.DataFrame],
                     geo_crosswalk: pd.DataFrame) -> pd.DataFrame:
        """Summarize one batch from its in-memory tables, append it to the CSV and apply the guard.

        Needs the KREIS table; the 100 m and 1 km tables are used when present (a pair whose
        columns are absent is listed once per run as skipped). Returns the summary.
        Raises: ``ValueError`` naming batch, Kreis and pair, after the rows are written.
        """
        def zone_table(geo: str) -> pd.DataFrame:
            table = control_totals.get(geo)
            return pd.DataFrame() if table is None else table.set_index(geo)

        kreis_table = zone_table(folders.GEO_KREIS)
        summary = ic.summarize(
            kreis_table, zone_table(folders.GEO_100M), geo_crosswalk,
            cells_1km=zone_table(folders.GEO_1KM), skip_log_level=logging.DEBUG, pairs=self.pairs)
        self._add_bound_totals(kreis_table)
        reported = summary[(summary["scope"] == "kreis")
                           & summary["check"].isin(STUDENT_BOUND_PAIRS_REPORTED)
                           & (summary["amount"] > ic.TOLERANCE)]
        if len(reported):
            self.n_reported_above_bound += len(reported)
            logger.warning(
                "%s batch %s: %d Kreis part(s) above a reported student bound (not a guard error): %s",
                _TAG, batch, len(reported),
                "; ".join(f"Kreis {row.key}, pair {row.check}: excess {row.amount:.6g} on a bound of "
                          f"{row.base:.6g}" for row in reported.head(10).itertuples()))
        self._skipped.update(summary.attrs["skipped"])
        out = summary.copy()
        out.insert(0, "batch", batch)
        out.to_csv(self.csv_path, mode="a", header=not self.csv_path.exists(), index=False)
        self.n_batches += 1
        self.n_rows += len(out)
        measured, guarded = max_relative_differences(
            summary, check_grid_pairs=self.check_grid_pairs, check_age_pairs=self.check_age_pairs,
            min_persons=self.min_persons)
        self.max_rel_measured = max(self.max_rel_measured, measured)
        self.max_rel_guarded = max(self.max_rel_guarded, guarded)
        bad = guard_violations(
            summary, check_grid_pairs=self.check_grid_pairs, check_age_pairs=self.check_age_pairs,
            age_tolerance=self.age_tolerance, min_persons=self.min_persons)
        self.n_violations += len(bad)
        if len(bad):
            details = "; ".join(
                f"Kreis {row.key}, pair {row.check}: difference {row.amount:.6g} on a grid sum of "
                f"{row.base:.6g} (relative {row.share:.4g})" for row in bad.head(10).itertuples())
            raise ValueError(
                f"{_TAG} batch {batch}: {len(bad)} KREIS control pair(s) contradict their grid "
                f"({details}). PopulationSim would carry the contradiction as a permanent misfit and "
                f"no weighting can meet it. Full table: {self.csv_path}. The guard is active for "
                f"grid-following pairs only with kreis_controls_follow_grids true "
                f"(now {self.check_grid_pairs}) and for age-universe pairs only with "
                f"kreis_batch_apportionment 'universe' (now {self.check_age_pairs}); age-universe "
                f"pairs are judged above a relative tolerance of {self.age_tolerance} in Kreis parts "
                f"of at least {self.min_persons:g} persons; the student bound "
                f"{list(STUDENT_BOUND_PAIRS_GUARDED)} is judged in every Kreis part with no tolerance "
                f"(ADR-0211).")
        return summary

    def _add_bound_totals(self, kreis_table: pd.DataFrame) -> None:
        """Add both sides of every measured student bound pair of one batch to the Kreis totals."""
        for pair in self._bound_pairs:
            columns = (*pair.kreis_controls, *pair.fine_controls)
            if any(c not in kreis_table.columns for c in columns):
                continue    # the pair is skipped in this batch and named in the table
            students = kreis_table[list(pair.kreis_controls)].sum(axis=1)
            bound = kreis_table[list(pair.fine_controls)].sum(axis=1)
            totals = self._bound_totals[pair.label]
            for kreis, a, b in zip(students.index.astype(str), students, bound):
                entry = totals.setdefault(kreis, [0.0, 0.0])
                entry[0] += float(a)
                entry[1] += float(b)

    def kreis_totals_above_bound(self) -> dict:
        """``{pair label: [Kreis ids]}``: Kreise whose students, summed over their batch parts,
        exceed the bound summed the same way by more than ``input_consistency.TOLERANCE``."""
        return {label: sorted(kreis for kreis, (students, bound) in totals.items()
                              if students - bound > ic.TOLERANCE)
                for label, totals in self._bound_totals.items()}

    def log_run_summary(self) -> None:
        """One INFO line over the run: batches, rows, both largest differences, skipped pairs."""
        logger.info("%s %d batch(es), %d row(s) in %s; largest relative difference: %.4g over all "
                    "measured pairs, %.4g over the pairs the guard judges; %d judged row(s) above "
                    "their bound; pairs skipped for absent columns: %s", _TAG, self.n_batches,
                    self.n_rows, self.csv_path, self.max_rel_measured, self.max_rel_guarded,
                    self.n_violations, sorted(self._skipped) or "none")
        if self._bound_pairs:
            above = {label: ids for label, ids in self.kreis_totals_above_bound().items() if ids}
            (logger.warning if above or self.n_reported_above_bound else logger.info)(
                "%s student bounds: %d Kreis part(s) above a reported bound %s; Kreis totals (summed "
                "over the batch parts) above their bound: %s", _TAG, self.n_reported_above_bound,
                list(STUDENT_BOUND_PAIRS_REPORTED), above or "none")

    def report(self) -> dict:
        """The counts for the stage report file (JSON-ready)."""
        return {
            "guard": {
                "table": str(self.csv_path),
                "batches": self.n_batches,
                "rows": self.n_rows,
                "max_relative_difference_measured": self.max_rel_measured,
                "max_relative_difference_guarded": self.max_rel_guarded,
                "rows_above_bound": self.n_violations,
                "grid_pairs_enforced": self.check_grid_pairs,
                "age_pairs_enforced": self.check_age_pairs,
                "age_tolerance": self.age_tolerance,
                "min_persons": self.min_persons,
                "skipped": sorted(self._skipped),
            },
            **{name: dict(values) for name, values in self.sections.items()},
            # Only when a student bound pair is measured: the report of a run without student
            # entries keeps today's keys.
            **({"student_bounds": {
                "guarded": [p.label for p in self._bound_pairs
                            if p.label in STUDENT_BOUND_PAIRS_GUARDED],
                "reported": [p.label for p in self._bound_pairs
                             if p.label in STUDENT_BOUND_PAIRS_REPORTED],
                "rows_above_bound_reported": self.n_reported_above_bound,
                "kreis_totals_above_bound": self.kreis_totals_above_bound(),
            }} if self._bound_pairs else {}),
        }
