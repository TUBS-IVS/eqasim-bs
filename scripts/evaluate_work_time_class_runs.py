"""
Evaluate two finished PopulationSim populations against the acceptance points 1 to 4 of the shift-days
design (issue #709, ADR-0219, section 7.8): one run WITHOUT the work-time-class district control, one WITH
it, both at one commit.

    python scripts/evaluate_work_time_class_runs.py --off <population without the control> \
        --on <population with it> --data <data root> --kreis-controls <census kreis dir> \
        --out-dir <output dir> [--mid-wege <MiD2023_Wege.csv>] [--student-targets <file>] [--set KEY=VALUE ...]

Inputs
* ``--off`` / ``--on``: a population is a directory with ``households`` and ``persons`` (``.csv`` or
  ``.parquet``). The households carry ``ars5``; the persons carry ``ars5`` or ``H_ID`` to take it from
  their household, ``H_ID`` / ``P_ID``, the plan source ``source_H_ID`` / ``source_P_ID`` where the run has
  one, the age (``HP_ALTER`` or ``age``) and the seed columns the controls name (for instance
  ``number_of_cars``, ``trip_class``, ``bildung1``).
* ``--data``: the data root that holds ``braunschweig/targets/target2026_*_by_kreis.csv`` (the committed
  targets; in the repository ``eqasim-data/data``).
* ``--kreis-controls``: the directory of the imported census Kreis tables (the three ``kreis_*.parquet``
  of the PopulationSim stage setting ``kreis_controls_dir``); the school-degree shares are built from it.
  The tables are not committed.
* ``--mid-wege``: the MiD Wege file. Needed only when a population lacks the ``work_time_class`` column:
  the class is then derived for the evaluation (``participation.derive_work_time_class_seed`` over the
  distinct plan sources), which is the case for the run without the control (the class is no input of
  that solve). The run with the control is evaluated on the same derivation when its column is absent.
* ``--student-targets``: the stage's student targets file, when a student entry is active.
* ``--set KEY=VALUE``: a config key of the run (for instance a control toggle) when it differs from the
  defaults of ``stage.config_keys``. The ACTIVE control set is built from these keys for the run with the
  control (``source_resolution.active_kreis_entries``); the run without it is the same set with
  ``work_time_class`` switched off, and a difference beyond that one control is logged as a warning.

Outputs under ``--out-dir``: ``margins_used.csv``, ``control_fit_off.csv``, ``control_fit_on.csv``,
``diaries_on.csv``, ``acceptance_populationsim.csv`` and ``summary.md`` (failed rows first). No input path
is written into any of them.

HONESTY CAVEAT: the targets steer the raking, so a met target is convergence, not agreement with reality;
the points test the mechanism and the robustness of the existing controls.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from braunschweig.analysis.population_validation import control_acceptance as ca  # noqa: E402
from braunschweig.popsim import kreis_attribute_control as kac  # noqa: E402
from braunschweig.popsim.mid import load_kreis_control_table  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.mid.donor import MID_WEGE_REQUIRED_COLS  # noqa: E402
from braunschweig.popsim.mid.participation import derive_work_time_class_seed  # noqa: E402
from braunschweig.popsim.stage import config_keys as ck  # noqa: E402
from braunschweig.popsim.stage.source_resolution import active_kreis_entries  # noqa: E402

LOGGER = logging.getLogger("evaluate_work_time_class_runs")

#: Share of the distinct plan sources that must be found among the MiD Wege persons. A donor without a
#: trip is legitimately absent, but a near-empty match means an id dtype mismatch, which the class
#: derivation would otherwise read as "other" for everybody (no silent fallback).
DEFAULT_MIN_DONOR_MATCH_SHARE = 0.5


class _ConfigView:
    """The ``context.config(key)`` of an execute context, from the stage defaults and ``--set`` values."""

    def __init__(self, overrides: dict):
        defaults = {ck._KREIS_CONTROL_TOGGLE_KEY[name]: value
                    for name, value in ck._KREIS_CONTROL_DEFAULT.items()
                    if name in ck._KREIS_CONTROL_TOGGLE_KEY}
        self._values = {**defaults, **overrides}

    def config(self, key):
        return self._values[key]


def _read_table(directory: Path, stem: str) -> pd.DataFrame:
    for suffix, reader in ((".csv", lambda p: pd.read_csv(p, dtype={"ars5": str}, low_memory=False)),
                           (".parquet", pd.read_parquet)):
        path = directory / f"{stem}{suffix}"
        if path.exists():
            return reader(path)
    raise FileNotFoundError(f"population directory has neither {stem}.csv nor {stem}.parquet")


def read_population(directory: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(households, persons)`` of one population directory; ``ars5`` read as a string."""
    households = _read_table(directory, "households")
    persons = _read_table(directory, "persons")
    for frame in (households, persons):
        if "ars5" in frame.columns:
            frame["ars5"] = frame["ars5"].astype("string").str.zfill(5).astype(object).where(
                frame["ars5"].notna(), None)
    LOGGER.info("[evaluate] population %s: %d households, %d persons", directory.name, len(households), len(persons))
    return households, persons


def ensure_work_time_class(persons: pd.DataFrame, wege: pd.DataFrame | None, *, exclude_rbw_legs: bool,
                           drop_leading_arrive_home_leg: bool, min_donor_match_share: float,
                           name: str) -> pd.DataFrame:
    """``persons`` with a ``work_time_class`` column, derived for the evaluation when it is absent.

    The class is derived once per distinct plan source (:func:`control_acceptance.diary_keys`) with the
    seed derivation of the PopulationSim stage and mapped onto every person through that source, so it is
    the class the control would have counted. Raises without ``wege`` when the column is absent, and when
    fewer than ``min_donor_match_share`` of the plan sources occur in the Wege table (an id mismatch).
    """
    if "work_time_class" in persons.columns:
        LOGGER.info("[evaluate] %s run: work_time_class column present, not derived", name)
        return persons
    if wege is None:
        raise ValueError(f"the {name} population has no work_time_class column and no --mid-wege file "
                         "was given to derive it")
    household_key, person_key, used = ca.diary_keys(persons)
    donors = pd.DataFrame({"H_ID": household_key.to_numpy(), "P_ID": person_key.to_numpy()}
                          ).drop_duplicates().reset_index(drop=True)
    wege_keys = pd.MultiIndex.from_arrays([wege["H_ID"], wege["P_ID"]])
    donor_index = pd.MultiIndex.from_arrays([donors["H_ID"], donors["P_ID"]])
    matched = int(donor_index.isin(wege_keys).sum())
    share = matched / max(len(donors), 1)
    LOGGER.info("[evaluate] %s run: %d distinct plan sources keyed by %s, %d (%.1f%%) have a leg in the Wege table "
                "(the others have no trip and are class 'other')", name, len(donors), used, matched, 100.0 * share)
    if share < min_donor_match_share:
        raise ValueError(f"only {share:.1%} of the plan sources of the {name} population occur in the Wege "
                         f"table (bound {min_donor_match_share:.0%}): the id columns or their dtype differ")
    derived = derive_work_time_class_seed(
        donors, wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg)
    lookup = derived.set_index(["H_ID", "P_ID"])["work_time_class"]
    classes = lookup.reindex(pd.MultiIndex.from_arrays([household_key, person_key])).to_numpy()
    if pd.isna(classes).any():
        raise ValueError(f"{int(pd.isna(classes).sum())} persons of the {name} population have no class")
    return persons.assign(work_time_class=classes)


def _parse_bool(text: str) -> bool:
    return str(text).strip().lower() in ("1", "true", "yes", "on")


def _md_table(frame: pd.DataFrame, columns: list) -> str:
    if frame.empty:
        return "(none)\n"
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    for record in frame[columns].itertuples(index=False):
        lines.append("| " + " | ".join("" if pd.isna(v) else (f"{v:.4g}" if isinstance(v, float) else str(v))
                                      for v in record) + " |")
    return "\n".join(lines) + "\n"


def write_summary(path: Path, acceptance: pd.DataFrame, fit_off: pd.DataFrame, fit_on: pd.DataFrame,
                  margins: pd.DataFrame) -> None:
    failed = acceptance[~acceptance["passed"]]
    lines = ["# Work-time class control: the two PopulationSim runs", "",
             f"Failed rows: {len(failed)} of {len(acceptance)}.", "",
             "## Failed rows", "",
             _md_table(failed, ["point", "scope", "value", "bound", "unit", "met_off", "met_on", "reason"]),
             "## Points", ""]
    points = acceptance.groupby("point")["passed"].agg(["sum", "count"])
    lines.append(_md_table(points.reset_index().rename(columns={"sum": "passed", "count": "rows"}),
                           ["point", "passed", "rows"]))
    listed = acceptance[(acceptance["point"] == 4) & (acceptance["reason"] != "")]
    lines += ["## Hard controls that miss already without the control (listed beside point 4)", "",
              _md_table(listed, ["scope", "value", "bound", "reason"]),
              "## Margins without a usable target or a realised value", ""]
    for name, fit in (("without the control", fit_off), ("with the control", fit_on)):
        bad = fit[fit["reason"] != ""]
        lines += [f"Run {name}: {len(bad)} of {len(fit)} margins.", "",
                  _md_table(bad, ["ars5", "control", "category", "reason"])]
    lines += ["## Method and caveat", "",
              f"Rule: |realised - target| <= min({ca.MEETS_TARGET_CAP_PP} pp, max({ca.MEETS_TARGET_FLOOR_PP} pp, "
              f"{ca.MEETS_TARGET_RELATIVE:.0%} of the target)), per district and category, on the placed "
              f"population. {len(margins)} margins, {margins['control'].nunique()} controls. The targets steer the "
              "raking: a met target is convergence, not agreement with reality.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--off", type=Path, required=True)
    parser.add_argument("--on", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--kreis-controls", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--mid-wege", type=Path, default=None)
    parser.add_argument("--student-targets", type=Path, default=None)
    parser.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--min-donor-match-share", type=float, default=DEFAULT_MIN_DONOR_MATCH_SHARE)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    overrides = dict(item.split("=", 1) for item in args.overrides)
    config_on = _ConfigView({**overrides, ck.KEY_WORK_TIME_CLASS_CONTROL: "on"})
    config_off = _ConfigView({**overrides, ck.KEY_WORK_TIME_CLASS_CONTROL: "off"})
    entries_on = active_kreis_entries(config_on, "mid")
    names_on = [e.name for e in entries_on]
    names_off = [e.name for e in active_kreis_entries(config_off, "mid")]
    if sorted(set(names_on) - set(names_off)) != [ca.WORK_TIME_CLASS_CONTROL] or set(names_off) - set(names_on):
        LOGGER.warning("[evaluate] the active control sets of the two runs differ beyond %s: on-only %s, off-only %s",
                       ca.WORK_TIME_CLASS_CONTROL, sorted(set(names_on) - set(names_off)),
                       sorted(set(names_off) - set(names_on)))
    LOGGER.info("[evaluate] active registry controls (run with the control): %s", names_on)

    student =pd.read_csv(args.student_targets, dtype={"ars5": str}) if args.student_targets else None
    kreis_table = load_kreis_control_table(args.kreis_controls)
    margins = ca.margins_for_entries(entries_on, args.data, kreis_table=kreis_table, student_targets=student)

    wege = None
    if args.mid_wege is not None:
        wege = pd.read_csv(args.mid_wege, sep=detect_csv_separator(args.mid_wege), low_memory=False)
        missing = [c for c in MID_WEGE_REQUIRED_COLS if c not in wege.columns]
        if missing:
            raise ValueError(f"the Wege file lacks required columns {missing}")
    exclude_rbw = _parse_bool(overrides.get(ck.KEY_EXCLUDE_RBW_LEGS, ck.DEFAULT_EXCLUDE_RBW_LEGS))
    drop_leading = _parse_bool(overrides.get(ck.KEY_DROP_LEADING_ARRIVE_HOME_LEG,
                                             ck.DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG))

    fits = {}
    persons_on = None
    for name, directory in (("off", args.off), ("on", args.on)):
        households, persons = read_population(directory)
        persons = ensure_work_time_class(
            persons, wege, exclude_rbw_legs=exclude_rbw, drop_leading_arrive_home_leg=drop_leading,
            min_donor_match_share=args.min_donor_match_share, name=name)
        fits[name] = ca.control_fit(households, persons, margins)
        if name == "on":
            persons_on = persons
    diaries_on = ca.diaries_behind(persons_on, "work_time_class", ca.DIARY_CLASSES,
                                   min_age=kac.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS)
    acceptance = ca.evaluate_control_runs(fits["off"], fits["on"], diaries_on)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    margins.to_csv(args.out_dir / "margins_used.csv", index=False)
    fits["off"].to_csv(args.out_dir / "control_fit_off.csv", index=False)
    fits["on"].to_csv(args.out_dir / "control_fit_on.csv", index=False)
    diaries_on.to_csv(args.out_dir / "diaries_on.csv", index=False)
    acceptance.to_csv(args.out_dir / "acceptance_populationsim.csv", index=False)
    write_summary(args.out_dir / "summary.md", acceptance, fits["off"], fits["on"], margins)
    n_failed = int((~acceptance["passed"]).sum())
    LOGGER.info("[evaluate] acceptance rows: %d, failed: %d (%.1f%%)", len(acceptance), n_failed,
                100.0 * n_failed / max(len(acceptance), 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
