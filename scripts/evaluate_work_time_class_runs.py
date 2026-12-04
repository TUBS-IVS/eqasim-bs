"""
Evaluate two finished PopulationSim populations against the acceptance points 1 to 4 of the shift-days
design (issue #709, ADR-0219 decision 11): one run WITHOUT the work-time-class district control, one WITH
it, both at one commit.

    python scripts/evaluate_work_time_class_runs.py --off <stage cache file of the run without the control> \
        --off-work-dir <its work dir> --on <stage cache file of the run with it> --on-work-dir <its work dir> \
        --data <data root> --kreis-controls <census kreis dir> --out-dir <output dir> \
        [--config <yml>] [--mid-wege <MiD2023_Wege.csv>] [--student-targets <file>] [--set KEY=VALUE ...] \
        [--allow-missing-batch-output] [--allow-household-mismatch] [--diagnostics-only]

Exit status (the reports are written in every case):
* 0: the two runs form an OFF/ON pair and every acceptance row passed (or ``--diagnostics-only`` was given
  and the pair is valid);
* 4 (``EXIT_ACCEPTANCE_FAILED``): at least one acceptance row of points 1 to 4 failed;
* 3 (``EXIT_INVALID_PAIR``): the two runs are no OFF/ON pair (point 0). Run identity (:func:`run_identity_rows`):
  ``--off`` and ``--on`` must be two different files and ``--off-work-dir`` / ``--on-work-dir`` two different
  directories (``os.path.samefile``, so a symlink, hard link or another spelling of one path is the same
  file); two synpp cache names (``<stage>__<hash>.p``) must not be equal (the hash covers the stage's
  config, the control toggle included); the placed households of each stage cache file must be rows of
  its own work directory's batch outputs (``control_acceptance.stage_matches_work_dir``; unverified on a real
  run, so ``--allow-household-mismatch`` turns a mismatch into a recorded note on the point-0 row with the
  number of unmatched households, named in the summary); and every placed cell of each stage cache file must
  be in its own work directory's crosswalk (``control_acceptance.cells_outside_crosswalk``; a stage file of
  another solve fails here, and points 1 to 4 are then not computed: the reports hold point 0 only). Solve
  (``control_acceptance.check_run_pair``): the run with the control must have solved the work-time-class
  control and the run without it must not, every other KREIS control must be solved by both or neither,
  and the configured registry controls of each run (point 4's list) must equal those its batches solved.
  ``--diagnostics-only`` does not cover this case.
``--diagnostics-only``: exit 0 although acceptance rows failed, for callers that only want the reports.

Inputs
* ``--off`` / ``--on``: the synpp cache file (a pickle) of the PopulationSim stage of each run, i.e. the
  one person-level frame ``braunschweig.popsim.stage.execute`` returns. Its key is ``household_id`` /
  ``person_id`` (the PLACED household and person); ``H_ID`` / ``P_ID`` are the MiD donor ids, shared by every
  clone of a donor. The district of a placed household is its ``departement_id`` (5 digits); households are
  built from the distinct ``household_id`` (a household with two districts raises).
* ``--off-work-dir`` / ``--on-work-dir``: the work directory of each run's PopulationSim stage. Its
  ``batch_*/data/geo_cross_walk.csv`` gives the district geography the solve used
  (``control_acceptance.read_solve_crosswalk``; required, a missing file raises): the margins compared with
  the solve's targets (points 1 and 4, the solve columns of point 2) are counted on the KREIS of the placed
  100 m cell (``ZENSUS100m``) in that crosswalk, where every child of a border-crossing 1 km parent sits in
  the parent's dominant district; the census verdict of point 2 and the diaries of point 3 on the actual
  home district (``departement_id``). Its ``batch_*/output/final_expanded_household_ids.csv`` ties the stage
  cache file to the run (point 0). The stage
  output carries no seed-only column (``trip_class``, ``work_by_employment``, ``education_flag`` ...); a
  placed unit's value is the one of its donor row in the seed the solve ran on, which the stage writes
  into ``batch_*/data/seed_households.csv`` / ``seed_persons.csv`` (raw MiD ids). They are read by
  ``control_acceptance.read_batch_seed`` (identical duplicates across batches dropped, conflicting ones
  raise) and attached on the donor keys; a placed unit without a donor row raises. A margin whose column
  is in neither the stage frame nor the seed is a row with a reason, never silently skipped.
  UNVERIFIED on a real run: member-completion filler persons (host ``H_ID``, new ``P_ID``) should match
  between seed and stage output; the raise would show it.
  The same folders give the targets the solve really used (``control_acceptance.read_solve_kreis_targets``:
  ``batch_*/configs/controls.csv`` and ``batch_*/data/control_totals_KREIS.csv``, the Kreis parts summed per
  district): the batch assembly rescales or replaces KREIS totals before the solve (Zensus employment level,
  the work-time classes that follow it, car ownership following the grid), so each run is judged on its own
  solve's shares (``target_share``) beside the committed file share (``file_share``), and its active control
  set is the one its batches solved.
* ``--config``: the run's yml (default ``configs/base_bs.yml`` of the repository). Its
  ``braunschweig.population.popsim.*`` keys give ``control_tiers``, ``controls_source``, the control
  toggles, ``exclude_rbw_legs`` and ``drop_leading_arrive_home_leg``; ``--set`` overrides. The resolved
  values are written into ``summary.md``.
* ``--data``: the data root that holds ``braunschweig/targets/target2026_*_by_kreis.csv`` (the committed
  targets; in the repository ``eqasim-data/data``).
* ``--kreis-controls``: the directory of the imported census Kreis tables (the three ``kreis_*.parquet``
  of the PopulationSim stage setting ``kreis_controls_dir``); the school-degree shares are built from it.
  The tables are not committed.
* ``--mid-wege``: the MiD Wege file. Needed only when a population lacks the ``work_time_class`` column:
  the class is then derived for the evaluation (``participation.derive_work_time_class_seed`` over the
  distinct plan sources), which is the case for the run without the control (the class is no input of
  that solve). The run with the control is evaluated on the same derivation when its column is absent.
* ``--student-targets``: the stage's student targets file, when a student entry is active. Optional: without
  it a student margin the batches solved is judged on the batch targets (the file's absence is a ``note``),
  and only a student margin without any target fails.
* ``--set KEY=VALUE``: a config key of the run that differs from the yml. Precedence: stage defaults
  (``stage.config_keys``), then the yml, then ``--set``. The margins are built from these keys for the run
  with the control (``source_resolution.active_kreis_entries``); which of them was a control of each run is
  read from its batch folders. A difference between the two solved sets beyond ``work_time_class``, or
  between the configured and the solved set of either run, makes the pair invalid (point 0, exit status 3).

Outputs under ``--out-dir``: ``margins_used_off.csv``, ``margins_used_on.csv``, ``control_fit_off.csv``,
``control_fit_on.csv``, ``diaries_on.csv``, ``acceptance_populationsim.csv`` (point 0 = the pair check, points
1 to 4; point 2 is judged on the census share, with the comparison to the solve's share in ``solve_*`` columns)
and ``summary.md`` (the verdict ``PASSED`` / ``FAILED`` / ``INVALID PAIR`` and the failed rows first; with the
run identification: file names, synpp stage hashes and sha256 of the two stage cache files, the digest of each
work directory's batch outputs, the commit of the evaluation code). Every fit and acceptance row names the district
geography its realised shares were counted on (``district_basis``). No input path is written into any of them.

HONESTY CAVEAT: the targets steer the raking, so a met target is convergence, not agreement with reality;
the points test the mechanism and the robustness of the existing controls.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import pickle
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from braunschweig.analysis.population_validation import control_acceptance as ca  # noqa: E402
from braunschweig.popsim import kreis_attribute_control as kac  # noqa: E402
from braunschweig.popsim.mid import load_kreis_control_table  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.mid.donor import MID_WEGE_REQUIRED_COLS  # noqa: E402
from braunschweig.popsim.mid.participation import (  # noqa: E402
    derive_work_time_class_seed, map_category_from_plan_source)
from braunschweig.popsim.stage import config_keys as ck  # noqa: E402
from braunschweig.popsim.stage.source_resolution import active_kreis_entries  # noqa: E402

LOGGER = logging.getLogger("evaluate_work_time_class_runs")

#: Share of the distinct plan sources that must be found among the MiD Wege persons. A donor without a
#: trip is legitimately absent, but a near-empty match means an id dtype mismatch, which the class
#: derivation would otherwise read as "other" for everybody (no silent fallback).
#: ASSUMPTION: 0.5 is not measured; it only has to separate a donor without a trip (a minority) from an id
#: dtype mismatch (a share near 0). Override with --min-donor-match-share.
DEFAULT_MIN_DONOR_MATCH_SHARE = 0.5
#: Exit status when an acceptance row of points 1 to 4 failed (suppressed by ``--diagnostics-only``).
EXIT_ACCEPTANCE_FAILED = 4
#: Exit status when the two runs are no OFF/ON pair (point 0); 2 is argparse's usage error. 1 is left to
#: Python (uncaught exception), so a scripted gate can tell a crash from a failed acceptance.
EXIT_INVALID_PAIR = 3


class _ConfigView:
    """The ``context.config(key)`` of an execute context, from the stage defaults and ``--set`` values."""

    def __init__(self, file_values: dict, overrides: dict):
        defaults = {ck._KREIS_CONTROL_TOGGLE_KEY[name]: value
                    for name, value in ck._KREIS_CONTROL_DEFAULT.items()
                    if name in ck._KREIS_CONTROL_TOGGLE_KEY}
        # The census (Tier-3) controls are used only with tier3 in control_tiers and the catalog as source.
        stage_defaults = {ck.KEY_CONTROL_TIERS: ck.DEFAULT_CONTROL_TIERS,
                          ck.KEY_CONTROLS_SOURCE: ck.DEFAULT_CONTROLS_SOURCE,
                          ck.KEY_EXCLUDE_RBW_LEGS: ck.DEFAULT_EXCLUDE_RBW_LEGS,
                          ck.KEY_DROP_LEADING_ARRIVE_HOME_LEG: ck.DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG}
        self._values = {**stage_defaults, **defaults, **file_values, **overrides}

    def config(self, key):
        return self._values[key]

    def with_values(self, **by_key):
        view = _ConfigView({}, {})
        view._values = {**self._values, **by_key}
        return view


POPSIM_KEY_PREFIX = "braunschweig.population.popsim."
DEFAULT_CONFIG = REPO / "configs" / "base_bs.yml"


def read_popsim_config(path: Path) -> dict:
    """The ``braunschweig.population.popsim.*`` keys of the ``config:`` mapping of a run yml.

    A YAML boolean becomes ``"on"`` / ``"off"`` (the stage's toggle vocabulary; ``_parse_bool`` reads it).
    """
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    section = document.get("config") if isinstance(document, dict) else None
    if not isinstance(section, dict):
        raise ValueError(f"{Path(path).name}: no 'config:' mapping")
    values = {k: v for k, v in section.items() if str(k).startswith(POPSIM_KEY_PREFIX)}
    if not values:
        raise ValueError(f"{Path(path).name}: no {POPSIM_KEY_PREFIX}* keys under 'config:'")
    return {k: ("on" if v is True else "off" if v is False else v) for k, v in values.items()}


def read_stage_population(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(households, persons)`` from the PopulationSim stage's synpp cache file.

    The stage (``braunschweig.popsim.stage``, ``execute``) returns ONE person-level frame; synpp
    stores it as a pickle (the ``<stage>__<hash>.p`` file of the cache directory). ``pickle.load``
    runs code from the file: pass only a cache file of your own run. The solve district of every placed
    unit is added later (``control_acceptance.attach_solve_district``), once point 0 has checked that the
    run's crosswalk holds every placed cell.
    """
    with open(path, "rb") as handle:
        frame = pickle.load(handle)
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"{path.name}: expected the stage's person frame, got {type(frame).__name__}")
    households, persons = ca.split_stage_population(frame)
    LOGGER.info("[evaluate] stage population %s: %d placed households, %d persons", path.name,
                len(households), len(persons))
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
    if "HP_ALTER" in wege.columns:
        # The seed derivation needs the donor age for its 14+ universe; the MiD Wege file carries it per
        # person. A donor without a leg has no age here: it is no shift worker and stays 'other' anyway.
        ages = wege.drop_duplicates(["H_ID", "P_ID"]).set_index(["H_ID", "P_ID"])["HP_ALTER"]
        donors["HP_ALTER"] = ages.reindex(donor_index).to_numpy()
    derived = derive_work_time_class_seed(
        donors, wege, exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg)
    real_category = pd.Series(derived["work_time_class"].to_numpy(),
                              index=pd.MultiIndex.from_arrays([derived["H_ID"], derived["P_ID"]]))
    # The same plan-source mapping the seed derivation uses (it raises on an unresolved source).
    classes = map_category_from_plan_source(persons, real_category, household_id="H_ID", person_id="P_ID",
                                            name="work_time_class")
    return persons.assign(work_time_class=classes.to_numpy())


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


def file_sha256(path: Path) -> str:
    """sha256 of a file's bytes (a stage cache file is a binary pickle: no line-ending normalisation)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


#: A synpp cache file name: ``<stage>__<hash>.p`` (``synpp.pipeline``: the stage name and the hex digest over its
#: config and its parents' hashes).
SYNPP_CACHE_NAME = re.compile(r"^(?P<stage>.+)__(?P<hash>[0-9a-f]{32,64})\.p$")


def synpp_stage_hash(path: Path) -> str | None:
    """The hash of a synpp cache file name, or ``None`` when the name is no synpp cache name."""
    match = SYNPP_CACHE_NAME.match(Path(path).name)
    return match.group("hash") if match else None


def work_dir_output_digest(work_dir: Path) -> str:
    """sha256 over the batch output files of a work directory in batch order, or ``none`` without any."""
    digest, found = hashlib.sha256(), False
    for path in sorted(Path(work_dir).glob(f"batch_*/output/{ca.BATCH_OUTPUT_FILE}")):
        digest.update(path.parent.parent.name.encode("utf-8"))
        digest.update(path.read_bytes())
        found = True
    return digest.hexdigest() if found else "none"


def run_identity_rows(stage_files: dict, work_dirs: dict, households: dict, digests: dict, *,
                      allow_missing_batch_output: bool = False,
                      allow_household_mismatch: bool = False) -> tuple[pd.DataFrame, dict]:
    """Point 0, run identity: whether ``--off`` and ``--on`` name two different runs, each the one of its work dir.

    ``stage_files`` / ``work_dirs`` / ``households`` / ``digests``: keyed ``off`` / ``on`` (the stage cache
    files, the work directories, the placed households read from the files, the files' sha256). Fails when
    the two stage files or the two work directories are one file system object (``os.path.samefile``: a
    symlink, hard link or another spelling of a path included), when both files carry the same synpp cache
    name (one stage configuration: the synpp hash covers the stage's config, the control toggle included),
    or when a file's placed households are no rows of its own work directory's batch outputs
    (``control_acceptance.stage_matches_work_dir``). A work directory without any batch output cannot be
    checked, so it also fails point 0 (the pair is not shown to be the runs it claims to be), unless
    ``allow_missing_batch_output`` (CLI ``--allow-missing-batch-output``) accepts it explicitly: then it is
    logged as a warning and named in the row's reason and the summary.

    The household match is UNVERIFIED on a real run (``control_acceptance.stage_matches_work_dir``): a
    mismatch fails point 0 by default; ``allow_household_mismatch`` (CLI ``--allow-household-mismatch``)
    turns it into a recorded note instead, logged as a warning, with the number of unmatched households in
    the row's reason and in the summary's run identification.

    Two different files with identical bytes are allowed (independent runs can place the same households);
    they are told apart by their provenance, which the returned identification lists: file name, synpp
    hash, sha256 of each file and the digest of each work directory's batch outputs, plus a note when the
    two files are byte-identical.

    Returns the point-0 rows (``control_acceptance.point_zero_rows``, scope ``run identity``) and the
    identification entries of the summary.
    """
    labels = {"off": "without the control", "on": "with the control"}
    problems, checked, overrides = [], [], []
    if os.path.samefile(stage_files["off"], stage_files["on"]):
        problems.append("--off and --on name the same stage cache file (one population passed as both runs)")
    if os.path.samefile(work_dirs["off"], work_dirs["on"]):
        problems.append("--off-work-dir and --on-work-dir name the same work directory (one solve passed as both runs)")
    hashes = {name: synpp_stage_hash(path) for name, path in stage_files.items()}
    if hashes["off"] is not None and Path(stage_files["off"]).name == Path(stage_files["on"]).name:
        problems.append(f"both stage cache files carry the synpp name {Path(stage_files['on']).name}: one stage "
                        "configuration, while the control toggle is part of the stage's synpp hash")
    for name in ("off", "on"):
        match = ca.stage_matches_work_dir(households[name], work_dirs[name])
        if match is None and not allow_missing_batch_output:
            problems.append(f"the work directory of the run {labels[name]} holds no batch output, so its stage cache "
                            "file cannot be checked against it (pass --allow-missing-batch-output to accept that)")
        elif match is None:
            LOGGER.warning("[evaluate] run %s: the work directory holds no batch output; the stage cache file "
                           "cannot be checked against it (accepted by --allow-missing-batch-output)", labels[name])
            checked.append(f"run {labels[name]}: not checked against its work directory (no batch output; accepted "
                           "by --allow-missing-batch-output)")
            overrides.append(checked[-1])
        elif match["n_unmatched"] and allow_household_mismatch:
            note = (f"run {labels[name]}: {match['n_unmatched']} of {match['n_households']} placed households are "
                    f"no row of its work directory's batch outputs ({match['n_output_rows']} rows); accepted by "
                    "--allow-household-mismatch")
            LOGGER.warning("[evaluate] %s", note)
            checked.append(note)
            overrides.append(note)
        elif match["n_unmatched"]:
            problems.append(f"the stage cache file of the run {labels[name]} does not hold the population of its work "
                            f"directory: {match['n_unmatched']} of {match['n_households']} placed households are no "
                            f"row of its batch outputs ({match['n_output_rows']} rows)")
        else:
            checked.append(f"run {labels[name]}: all {match['n_households']} placed households are rows of its work "
                           "directory's batch outputs")
    identification = {}
    for name in ("off", "on"):
        identification[f"stage cache file, run {labels[name]}"] = (
            f"{Path(stage_files[name]).name} (sha256 {digests[name]}; synpp stage hash "
            f"{hashes[name] or 'none: no synpp cache name'})")
        identification[f"batch outputs of the work directory, run {labels[name]}"] = (
            f"sha256 {work_dir_output_digest(work_dirs[name])}")
    if overrides:
        identification["point-0 checks accepted by an override flag"] = "; ".join(overrides)
    if digests["off"] == digests["on"] and not problems:
        LOGGER.warning("[evaluate] the two stage cache files are byte-identical: identical realised populations")
        identification["identical populations"] = (
            "the two stage cache files are byte-identical (two runs that placed the same population); they are "
            "told apart only by the file names, synpp hashes and work directories listed above")
    rows = ca.point_zero_rows("run identity", problems,
                              "two different stage cache files and work directories; " + "; ".join(checked))
    return rows, identification


def crosswalk_rows(persons: dict, crosswalks: dict) -> pd.DataFrame:
    """Point 0, solve geography: every placed cell of each run's stage population is in its own crosswalk.

    ``persons`` / ``crosswalks``: keyed ``off`` / ``on`` (the placed persons of each stage cache file, the
    ``control_acceptance.read_solve_crosswalk`` of each work directory). A placed cell the crosswalk lacks
    means the stage file comes from another solve; the pair is then invalid, and the solve district of the
    margins cannot be counted.
    """
    labels = {"off": "without the control", "on": "with the control"}
    problems = []
    for name in ("off", "on"):
        problem = ca.cells_outside_crosswalk(persons[name], crosswalks[name])
        if problem is not None:
            problems.append(f"the stage cache file of the run {labels[name]} does not fit its work directory: {problem}")
    return ca.point_zero_rows("solve geography", problems,
                              "every placed cell of both runs is in its own work directory's crosswalk")


def write_point_zero_summary(path: Path, acceptance: pd.DataFrame, identification: dict) -> None:
    """``summary.md`` when point 0 failed before points 1 to 4 could be computed (another solve's stage file)."""
    failed = acceptance[~acceptance["passed"].astype(bool)]
    lines = ["# Work-time class control: the two PopulationSim runs", "",
             f"Verdict: {acceptance_verdict(acceptance)}. The two runs are no OFF/ON pair (point 0): a stage cache "
             "file holds placed cells its own work directory's crosswalk lacks, so the solve district of the "
             "margins cannot be counted and points 1 to 4 were not computed.", "",
             "## Run identification", "",
             *[f"- {key}: {value}" for key, value in identification.items()], "",
             f"Failed rows: {len(failed)} of {len(acceptance)}.", "",
             "## Failed rows", "",
             _md_table(failed, ["point", "scope", "reason"])]
    path.write_text("\n".join(lines), encoding="utf-8")


def evaluation_commit() -> str:
    """``git rev-parse HEAD`` of the repository holding this script, or ``unknown`` (logged) without git."""
    try:
        result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                                check=True, timeout=30)
        return result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError) as error:
        LOGGER.warning("[evaluate] commit of the evaluation code unknown (%s)", error)
        return "unknown"


def acceptance_verdict(acceptance: pd.DataFrame) -> str:
    """``INVALID PAIR`` when a point-0 row failed, else ``FAILED`` when any row failed, else ``PASSED``."""
    failed = ~acceptance["passed"].astype(bool)
    if (failed & (acceptance["point"] == 0)).any():
        return "INVALID PAIR"
    return "FAILED" if failed.any() else "PASSED"


def write_summary(path: Path, acceptance: pd.DataFrame, fit_off: pd.DataFrame, fit_on: pd.DataFrame,
                  margins: pd.DataFrame, resolved: dict, identification: dict | None = None) -> None:
    failed = acceptance[~acceptance["passed"]]
    verdict = acceptance_verdict(acceptance)
    pair_note = {"INVALID PAIR": " The two runs are no OFF/ON pair (point 0): the rows of points 1 to 4 are no "
                                 "paired verdict.",
                 "FAILED": "", "PASSED": ""}[verdict]
    lines = ["# Work-time class control: the two PopulationSim runs", "",
             f"Verdict: {verdict}.{pair_note}", "",
             "## Run identification", "",
             f"District geography: {ca.DISTRICT_BASIS_SOLVE} for the margins compared with the solve's targets "
             f"(points 1 and 4, the solve_* columns of point 2); {ca.DISTRICT_BASIS_HOME} for the census verdict "
             "of point 2 and the diaries of point 3 (column district_basis).", "",
             *[f"- {key}: {value}" for key, value in (identification or {}).items()], "",
             f"Failed rows: {len(failed)} of {len(acceptance)}.", "",
             "## Failed rows", "",
             _md_table(failed, ["point", "scope", "value", "bound", "unit", "met_off", "met_on", "reason"]),
             "## Points", ""]
    points = acceptance.groupby("point")["passed"].agg(["sum", "count"])
    lines.append(_md_table(points.reset_index().rename(columns={"sum": "passed", "count": "rows"}),
                           ["point", "passed", "rows"]))
    # Point-4 rows accepted although the target is already missed in the OFF run (the "already misses" rows
    # of evaluate_control_runs); a row failed by a reason of the ON run is not listed here.
    listed = acceptance[(acceptance["point"] == 4) & acceptance["passed"].astype(bool)
                        & ~acceptance["met_off"].fillna(True).astype(bool)]
    lines += ["## Hard controls that miss already without the control (listed beside point 4)", "",
              _md_table(listed, ["scope", "value", "bound", "reason"]),
              "## Margins without a usable target or a realised value", ""]
    expected_absent = []
    for name, fit in (("without the control", fit_off), ("with the control", fit_on)):
        bad = fit[fit["reason"] != ""]
        if name == "without the control":
            # The control is off in this run, so its margins are no control of the solve by design.
            is_expected = ((bad["control"] == "work_time_class")
                           & bad["reason"].str.contains("not a control of this run's solve", regex=False))
            expected_absent.append(bad[is_expected])
            bad = bad[~is_expected]
        lines += [f"Run {name}: {len(bad)} of {len(fit)} margins.", "",
                  _md_table(bad, ["ars5", "control", "category", "reason"])]
    expected = expected_absent[0]
    lines += ["## Expected absence: work-time class margins of the run without the control "
              "(the control is off in that run)", "",
              f"Run without the control: {len(expected)} margins, expected to carry no target.", ""]
    inactive = margins[~margins["active"].astype(bool)]
    lines += ["## Scope of point 4", "",
              "Point 4 covers the registry controls of tier `hard` only. The other census controls (`employed`, "
              "`beruflabschluss_*`) are not covered by it. The school-degree controls are judged by point 2 "
              "(the school mix is measured against the census share, ADR-0219 decision 8; its comparison with the solve's "
              "share is in the solve_* columns of the acceptance table).",
              f"Margins that were no control of the solve of the run with the control: {len(inactive)}"
              + (f" ({', '.join(sorted(inactive['control'].unique()))}); they are a measurement, not a used control."
                 if len(inactive) else "."), "",
              "## Resolved configuration", "",
              *[f"- {key}: {value}" for key, value in resolved.items()], "",
              "## Method and caveat", "",
              f"Rule: |realised - target| <= min({ca.MEETS_TARGET_CAP_PP} pp, max({ca.MEETS_TARGET_FLOOR_PP} pp, "
              f"{ca.MEETS_TARGET_RELATIVE:.0%} of the target)), per district and category, on the placed "
              f"population. {len(margins)} margins, {margins['control'].nunique()} controls. Points 1 and 4 judge "
              "each run on the shares its own solve used (target_share: the KREIS totals of its batch folders, "
              "summed per district), counted on the solve's district geography (realised_share: the KREIS of "
              "the placed 100 m cell in the run's geo_cross_walk.csv, where all children of a border-crossing "
              "1 km parent sit in its dominant district); file_share is the committed target file's share, and "
              "point 2 judges the school mix on it (the census share), counted on the actual home district "
              "(realised_share_home). The targets steer the "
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
    parser.add_argument("--off-work-dir", type=Path, required=True)
    parser.add_argument("--on-work-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--set", dest="overrides", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--min-donor-match-share", type=float, default=DEFAULT_MIN_DONOR_MATCH_SHARE)
    parser.add_argument("--allow-missing-batch-output", action="store_true",
                        help="accept a work directory without batch output in point 0 (the stage cache file is then "
                             "not checked against it; a warning and the summary say so); without the flag such a "
                             f"pair is invalid (exit {EXIT_INVALID_PAIR})")
    parser.add_argument("--allow-household-mismatch", action="store_true",
                        help="accept a stage cache file whose placed households are not all rows of its work "
                             "directory's batch outputs (the check is unverified on a real run): the mismatch is a "
                             "recorded note on the point-0 row with the number of unmatched households instead of "
                             f"an invalid pair (exit {EXIT_INVALID_PAIR})")
    parser.add_argument("--diagnostics-only", action="store_true",
                        help="exit 0 although acceptance rows failed (the reports are written either way); "
                             f"an invalid OFF/ON pair still exits {EXIT_INVALID_PAIR}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    overrides = dict(item.split("=", 1) for item in args.overrides)
    file_values = read_popsim_config(args.config)
    base_view = _ConfigView(file_values, overrides)
    config_on = base_view.with_values(**{ck.KEY_WORK_TIME_CLASS_CONTROL: "on"})
    config_off = base_view.with_values(**{ck.KEY_WORK_TIME_CLASS_CONTROL: "off"})
    entries_on = active_kreis_entries(config_on, "mid")
    names_on = [e.name for e in entries_on]
    names_off_config = [e.name for e in active_kreis_entries(config_off, "mid")]
    LOGGER.info("[evaluate] configured registry controls (run with the control): %s; without it: %s",
                names_on, names_off_config)
    stage_files = {"off": args.off, "on": args.on}
    work_dirs = {"off": args.off_work_dir, "on": args.on_work_dir}
    solves = {name: ca.read_solve_kreis_targets(work_dir) for name, work_dir in work_dirs.items()}
    solved = {name: ca.solve_entry_names(solve) for name, solve in solves.items()}
    # The district geography of each solve: a missing crosswalk raises (no solve-based margin without it).
    crosswalks = {name: ca.read_solve_crosswalk(work_dir) for name, work_dir in work_dirs.items()}
    populations = {name: read_stage_population(path) for name, path in stage_files.items()}
    digests = {name: file_sha256(path) for name, path in stage_files.items()}
    # Point 0: without a real OFF/ON pair, points 1 to 4 are no paired verdict (the reports are still written).
    identity, run_identification = run_identity_rows(
        stage_files, work_dirs, {name: households for name, (households, _) in populations.items()}, digests,
        allow_missing_batch_output=args.allow_missing_batch_output,
        allow_household_mismatch=args.allow_household_mismatch)
    geography = crosswalk_rows({name: persons for name, (_, persons) in populations.items()}, crosswalks)
    pair = pd.concat([identity, geography,
                      ca.check_run_pair(solves["off"], solves["on"], configured_off=names_off_config,
                                        configured_on=names_on)], ignore_index=True)
    if not geography["passed"].all():
        # Another solve's stage file: no solve district for its placed cells, so points 1 to 4 cannot be counted.
        args.out_dir.mkdir(parents=True, exist_ok=True)
        pair.to_csv(args.out_dir / "acceptance_populationsim.csv", index=False)
        write_point_zero_summary(args.out_dir / "summary.md", pair,
                                 {**run_identification, "commit of the evaluation code": evaluation_commit()})
        LOGGER.error("[evaluate] the two runs are no OFF/ON pair (solve geography); exit status %d", EXIT_INVALID_PAIR)
        return EXIT_INVALID_PAIR
    # The solve district of every placed unit; households are the first person row of each placed household,
    # as in control_acceptance.split_stage_population.
    for name, (_, persons) in list(populations.items()):
        persons = ca.attach_solve_district(persons, crosswalks[name])
        populations[name] = (persons.drop_duplicates(ca.PLACED_HOUSEHOLD_ID).reset_index(drop=True), persons)

    student = pd.read_csv(args.student_targets, dtype={"ars5": str}) if args.student_targets else None
    kreis_table = load_kreis_control_table(args.kreis_controls)
    tiers = {t.strip() for t in str(config_on.config(ck.KEY_CONTROL_TIERS)).split(",") if t.strip()}
    census_active = "tier3" in tiers and config_on.config(ck.KEY_CONTROLS_SOURCE) == "catalog"
    LOGGER.info("[evaluate] census (tier3) controls active in the run: %s (control_tiers=%s, controls_source=%s)",
                census_active, sorted(tiers), config_on.config(ck.KEY_CONTROLS_SOURCE))
    margins = ca.margins_for_entries(entries_on, args.data, kreis_table=kreis_table, student_targets=student,
                                     census_controls_active=census_active)
    seeds = {"off": ca.read_batch_seed(args.off_work_dir), "on": ca.read_batch_seed(args.on_work_dir)}

    wege = None
    if args.mid_wege is not None:
        wege = pd.read_csv(args.mid_wege, sep=detect_csv_separator(args.mid_wege), low_memory=False)
        missing = [c for c in MID_WEGE_REQUIRED_COLS if c not in wege.columns]
        if missing:
            raise ValueError(f"the Wege file lacks required columns {missing}")
    exclude_rbw = _parse_bool(config_on.config(ck.KEY_EXCLUDE_RBW_LEGS))
    drop_leading = _parse_bool(config_on.config(ck.KEY_DROP_LEADING_ARRIVE_HOME_LEG))
    resolved = {
        "config file": args.config.name if args.config.is_absolute() else args.config.as_posix(),
        "--set overrides": ", ".join(args.overrides) or "none",
        "control_tiers": ",".join(sorted(tiers)),
        "controls_source": config_on.config(ck.KEY_CONTROLS_SOURCE),
        "census (tier3) controls active": census_active,
        "exclude_rbw_legs (class derivation)": exclude_rbw,
        "drop_leading_arrive_home_leg (class derivation)": drop_leading,
        "configured registry controls (run with the control)": ", ".join(names_on),
        "solved registry controls, run without the control": ", ".join(solved["off"]),
        "solved registry controls, run with the control": ", ".join(solved["on"]),
    }
    identification = {**run_identification, "commit of the evaluation code": evaluation_commit()}
    LOGGER.info("[evaluate] resolved configuration: %s", resolved)

    fits, run_margins = {}, {}
    persons_on = None
    for name in ("off", "on"):
        households, persons = populations[name]
        seed_households, seed_persons = seeds[name]
        households = ca.attach_seed_columns(households, seed_households, ["H_ID"], name=f"{name} households")
        persons = ca.attach_seed_columns(persons, seed_persons, ["H_ID", "P_ID"], name=f"{name} persons")
        persons = ensure_work_time_class(
            persons, wege, exclude_rbw_legs=exclude_rbw, drop_leading_arrive_home_leg=drop_leading,
            min_donor_match_share=args.min_donor_match_share, name=name)
        run_margins[name] = ca.apply_solve_targets(margins, solves[name])
        fits[name] = ca.control_fit(households, persons, run_margins[name],
                                    solve_district_column=ca.SOLVE_DISTRICT_COLUMN)
        if name == "on":
            persons_on = persons
    diaries_on = ca.diaries_behind(persons_on, "work_time_class", ca.DIARY_CLASSES,
                                   min_age=kac.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS)
    acceptance = pd.concat([pair, ca.evaluate_control_runs(fits["off"], fits["on"], diaries_on)],
                           ignore_index=True)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in run_margins.items():
        frame.to_csv(args.out_dir / f"margins_used_{name}.csv", index=False)
    fits["off"].to_csv(args.out_dir / "control_fit_off.csv", index=False)
    fits["on"].to_csv(args.out_dir / "control_fit_on.csv", index=False)
    diaries_on.to_csv(args.out_dir / "diaries_on.csv", index=False)
    acceptance.to_csv(args.out_dir / "acceptance_populationsim.csv", index=False)
    write_summary(args.out_dir / "summary.md", acceptance, fits["off"], fits["on"], run_margins["on"], resolved,
                  identification)
    n_failed = int((~acceptance["passed"]).sum())
    verdict = acceptance_verdict(acceptance)
    LOGGER.info("[evaluate] acceptance rows: %d, failed: %d (%.1f%%); verdict %s", len(acceptance), n_failed,
                100.0 * n_failed / max(len(acceptance), 1), verdict)
    if verdict == "INVALID PAIR":
        LOGGER.error("[evaluate] the two runs are no OFF/ON pair; exit status %d", EXIT_INVALID_PAIR)
        return EXIT_INVALID_PAIR
    if verdict == "FAILED":
        if args.diagnostics_only:
            LOGGER.warning("[evaluate] %d acceptance rows failed; exit status 0 because of --diagnostics-only", n_failed)
            return 0
        LOGGER.error("[evaluate] %d acceptance rows failed; exit status %d", n_failed, EXIT_ACCEPTANCE_FAILED)
        return EXIT_ACCEPTANCE_FAILED
    return 0


if __name__ == "__main__":
    sys.exit(main())
