"""Calibrate the secondary-location scorer per activity group against SrV 2023 (issues #78, #748).

What it sets: the scorer of the secondary-location stage
(``braunschweig.synthesis.locations.secondary_chainsolvers``) with a log size term
(``secondary_scorer_attr_transform: log``, ``secondary_scorer_pot_weight: 1.0`` for every purpose,
owner decision 1 of the plan of #748) and one distance-deviation weight per calibration group
(``secondary_scorer_weights_by_potential``, owner decision 2), chosen from
``braunschweig.calibration.secondary.DIST_DEV_WEIGHT_GRID_PER_METRE``.

How: on a cached synpp working directory the tool builds the assignment problems and the plans
exactly as the stage's ``execute()`` does (the same helpers in the same order: loop flags and
collapse, household escort link, portal anchors, primary anchors, the shared solve state with the
subtype, escort and SrV location deciders, ``_build_plans_df``), ONCE, and then re-solves those
plans with the stage's own solver path for every grid point, changing only the scorer. The trial
scorer is built by the stage's ``_build_scorer_spec`` from the config the YAML output would set,
so the stage builds exactly the measured scorer from that YAML. Per grid point it measures every
solved secondary leg (the measures, the selection rule and the acceptance rule are documented in
``braunschweig.calibration.secondary``) and compares the share of trips that leave the home
municipality with the SrV 2023 table of ``braunschweig.calibration.srv_secondary_destinations``
(the same ``destination_shares`` function on both sides; model legs of residents of the SrV sample
municipalities, the solved legs plus the fixed legs the stage places without the scorer: collapsed
strolls and household-linked escorts, ``build_fixed_legs``). The selection uses the ``all`` row; the per-Kreis rows are reported next to it.
Today's scorer (the run config's values) is re-measured on the same plans and solver seed, and the
selection is accepted only if it keeps today's W12 distance fit per main purpose (#78 tolerance)
and no group becomes more concentrated.

Differences to a stage run, all reported in the output's notes: one solver pass (the passive joint
links of the two-pass mode are not applied, a linked child's joint activities are placed like any
other leg); legs the fallback places (unbounded chains, failed problems) are left out, because the
scorer does not place them; the solver seed is drawn after the plans without the unbounded fallback,
so the realisation is not the production run's; ``--sample-share`` solves a household sample.

Outputs (``--output-dir``; existing files are only replaced with ``--overwrite``):
``secondary_scorer_calibration_report.json`` (method, assumptions, inputs, baseline, selection,
verdict, timing), ``secondary_scorer_calibration_grid_points.csv`` (one row per group, round and
grid point), ``secondary_scorer_calibration_leave_home_by_kreis.csv`` (model and SrV leave-home
shares per evaluated scorer, activity group and home area) and
``secondary_scorer_calibration_selected.yml`` (the three config keys of the selection). Nothing is
pinned here: the owner decides from the report.

Usage (server, from the repository root, in an isolated worktree)::

    python scripts/calibrate_secondary_scorer.py \\
        --working-directory <synpp cache of the run> \\
        --config <that cache>/.merged_config.yml \\
        --sample-share 0.1 \\
        --output-dir <scratch directory>
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import glob
import json
import logging
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

# Add project root so braunschweig.* imports work when run directly.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from braunschweig import resources  # noqa: E402
from braunschweig.calibration import circuity  # noqa: E402
from braunschweig.calibration.metrics import emd_on_bands  # noqa: E402
from braunschweig.calibration.secondary import (  # noqa: E402
    CALIBRATION_GROUPS,
    DEFAULT_CONCENTRATION_CELL_M,
    DEFAULT_SIZE_DEVIATION_SHARE,
    DIST_DEV_WEIGHT_GRID_PER_METRE,
    EMD_REGRESSION_TOLERANCE,
    EQUALITY_STANDARD_ERRORS,
    SECONDARY_MAIN_PURPOSES,
    SRV_ACTIVITY_GROUP_BY_CALIBRATION_GROUP,
    acceptance_verdict,
    all_area_reference,
    group_measures,
    leave_home_comparison,
    select_by_coordinate_descent,
    select_dist_dev_weight,
    size_induced_deviation,
)
from braunschweig.calibration.secondary_measurement import mode_to_network, w12_band_shares  # noqa: E402
from braunschweig.calibration.srv_secondary_destinations import (  # noqa: E402
    DEFAULT_BOOTSTRAP_REPLICATES,
    DEFAULT_BOOTSTRAP_SEED,
    DEFAULT_MIN_CELL_TRIPS,
    DESTINATION_SHARES_TABLE,
    destination_shares,
)
from braunschweig.calibration.targets import load_w12_band_shares  # noqa: E402
from braunschweig.synthesis.locations import secondary_chainsolvers as sc  # noqa: E402
from braunschweig.synthesis.locations.secondary_chainsolvers import activity_types  # noqa: E402
from braunschweig.synthesis.locations.secondary_chainsolvers.reporting import (  # noqa: E402
    DEFAULT_FALLBACK_WARNING_SHARE,
)
from braunschweig.synthesis.locations.secondary_chainsolvers import srv_location_types as srv_types  # noqa: E402

logger = logging.getLogger(__name__)

_LOG_TAG = "[calibrate-scorer]"

# ---------------------------------------------------------------------------------------------
# Committed inputs and output names
# ---------------------------------------------------------------------------------------------

#: SrV 2023 destination shares (Task 9b of #748), repository-relative.
DEFAULT_SRV_DESTINATION_SHARES = Path("eqasim-data", "data", "braunschweig", "srv", DESTINATION_SHARES_TABLE)
#: The SrV sample municipalities: the model side keeps legs of their residents only.
DEFAULT_SRV_COVERED_MUNICIPALITIES = Path("eqasim-data", "data", "braunschweig", "srv",
                                          "srv2023_covered_municipalities.csv")
#: MiD 2023 table W12 (trip length bands per purpose), the reference of the acceptance check; it lives
#: under the MiD folder, not under the PopulationSim MiD input folder of the run config.
DEFAULT_W12_TABLE = Path("eqasim-data", "data", "braunschweig", "mid", "mid2023_W12_triplength_by_purpose.csv")

OUTPUT_FILE_NAMES = {
    "report_json": "secondary_scorer_calibration_report.json",
    "grid_points_csv": "secondary_scorer_calibration_grid_points.csv",
    "leave_home_by_kreis_csv": "secondary_scorer_calibration_leave_home_by_kreis.csv",
    "selected_yaml": "secondary_scorer_calibration_selected.yml",
}

#: The scorer the calibration selects from (owner decision 1): log size term, size weight 1.
SELECTED_ATTR_TRANSFORM = "log"
SELECTED_POT_WEIGHT = 1.0

#: Config keys ``_build_scorer_spec`` reads (and the flags that decide which activity types exist).
SCORER_CONFIG_KEYS = (
    "secondary_scorer_selection", "secondary_scorer_mode", "secondary_scorer_pot_weight",
    "secondary_scorer_dist_dev_weight", "secondary_scorer_attr_transform",
    "secondary_scorer_weights_by_potential", "secondary_shop_daily_split", "secondary_leisure_subtype_split",
    "secondary_other_subtype_split", "escort_purpose", "leisure_visit_building_potential",
    "secondary_srv_location_types",
)

#: ``to_act_type`` of a plans leg that ends at the fixed destination anchor (``_build_plans_df``).
FIXED_DESTINATION_ACTIVITY = "home"


def _calibration_group_by_potential_column() -> Dict[str, str]:
    mapping = {group: group for group in CALIBRATION_GROUPS}
    for category in srv_types.SRV_PLACEMENT_CATEGORIES:
        column = srv_types.srv_category_potential_column(category)
        if column not in mapping:  # leisure_visit is placed on pot_visit, a group of its own
            mapping[column] = "pot_leisure" if category in srv_types.SRV_LEISURE_CATEGORIES else "pot_other"
    return mapping


#: Potential column -> calibration group. The SrV leisure categories join ``pot_leisure`` and the
#: SrV errand categories ``pot_other``: the SrV leisure and errand purposes they are compared with
#: cover them, and the owner set one distance sensitivity per purpose.
CALIBRATION_GROUP_BY_POTENTIAL_COLUMN = _calibration_group_by_potential_column()

#: Potential columns whose legs no group calibrates (not measured as a group). Explicit so a leg on
#: such a column is counted and reported, never merged into a group silently.
UNCALIBRATED_POTENTIAL_COLUMNS = {
    "pot_shop": "escort to a shop (escort_shop) is scored on the summed retail potential; the SrV has no "
                "group for it. It takes the pair of BORROWED_PAIR_OF_UNCALIBRATED_COLUMN (ASSUMPTION)",
}

#: ASSUMPTION (review ruling of #748): the calibration group whose selected pair an uncalibrated
#: column takes in the output. Under the log size term the global pair (dist_dev_weight 1 per metre)
#: would place escort-to-shop legs by distance alone; no SrV group measures escorts to shops on their
#: own, so they borrow a shopping group's pair, the non-daily one.
BORROWED_PAIR_OF_UNCALIBRATED_COLUMN = {"pot_shop": "pot_shop_non_daily"}


# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------

#: Prefix of the external Gemeinde candidates' ``commune_id`` (``braunschweig.data.external_secondary_points``:
#: "EXT" + the 8-digit AGS of a Gemeinde outside the region).
EXTERNAL_COMMUNE_PREFIX = "EXT"


def ags_from_ars(values: pd.Series) -> pd.Series:
    """8-digit AGS of the model's municipality ids (``commune_id``).

    The model keys its municipalities by the 12-digit ARS (Land, Regierungsbezirk, Kreis, Verband,
    Gemeinde), the SrV table by the AGS, which drops the four-digit Verband block: the AGS is the
    first five plus the last three digits. The external Gemeinde candidates outside the region carry
    ``EXT`` + their 8-digit AGS, which is kept as it is: these are the long legs that leave the
    region. Missing values stay NaN (an unknown destination); any other value raises, because a
    silently mangled key would move a trip to another municipality.
    """
    present = values.notna()
    text = values[present].astype(str)
    ars = text.str.fullmatch(r"\d{12}")
    external = text.str.fullmatch(EXTERNAL_COMMUNE_PREFIX + r"\d{8}")
    malformed = ~(ars | external)
    if malformed.any():
        raise ValueError("%s municipality ids must be 12-digit ARS strings or %s + an 8-digit AGS (commune_id); found "
                         "%d other values such as %s" % (_LOG_TAG, EXTERNAL_COMMUNE_PREFIX, int(malformed.sum()),
                                                         sorted(set(text[malformed]))[:3]))
    out = pd.Series(np.nan, index=values.index, dtype=object)
    out[present] = np.where(ars, text.str[:5] + text.str[9:], text.str[len(EXTERNAL_COMMUNE_PREFIX):])
    return out


def _srv_group_and_main_purpose(activity: str):
    """(SrV activity group, eqasim main purpose) of an internal activity type, or None if unknown."""
    if activity in activity_types.SHOP_SUBTYPE_ACTIVITIES:
        return activity, "shop"
    if activity == "leisure_visit":
        return "visit", "leisure"
    if (activity == "leisure" or activity in activity_types.LEISURE_SUBTYPE_ACTIVITIES
            or activity in srv_types.SRV_LEISURE_CATEGORIES):
        return "leisure", "leisure"
    if activity == "other_escort":
        # The MiD escort outcome inside the purpose "other" (escort_purpose off): an escort in SrV terms.
        return "escort", "other"
    if (activity == "other" or activity in activity_types.OTHER_SUBTYPE_ACTIVITIES
            or activity in srv_types.SRV_OTHER_CATEGORIES):
        return "errand", "other"
    if activity in activity_types.ESCORT_LOCATION_ACTIVITIES:
        return "escort", "escort"
    return None


def classify_activity_types(activity_type: pd.Series, *, leisure_visit_building_potential: bool,
                            srv_location_types: bool) -> pd.DataFrame:
    """Potential column, calibration group, SrV activity group and main purpose of each leg's activity type.

    The potential column is the stage's own mapping (``potential_column_by_activity`` for these
    flags); the calibration group follows :data:`CALIBRATION_GROUP_BY_POTENTIAL_COLUMN` (NaN for a
    column of :data:`UNCALIBRATED_POTENTIAL_COLUMNS`). Raises on the unsplit ``shop`` activity
    (``secondary_shop_daily_split`` off: the two shop groups would be empty and their legs would sit
    on ``pot_shop``) and on an activity type or potential column the calibration does not know.
    Returns a frame aligned with ``activity_type``.
    """
    column_by_activity = sc.potential_column_by_activity(
        leisure_visit_building_potential=leisure_visit_building_potential, srv_location_types=srv_location_types)
    rows = {}
    for activity in pd.unique(activity_type):
        if activity == "shop":
            raise ValueError("%s legs of the unsplit activity 'shop' (scored on pot_shop): secondary_shop_daily_split "
                             "is off in the run config, but the calibration measures the daily and the non-daily "
                             "shop groups separately; switch the split on" % _LOG_TAG)
        purpose = _srv_group_and_main_purpose(activity)
        if activity not in column_by_activity or purpose is None:
            raise ValueError("%s unknown activity type %r: it has no potential column or no SrV activity group; "
                             "extend the calibration's classification first" % (_LOG_TAG, activity))
        column = column_by_activity[activity]
        if column in CALIBRATION_GROUP_BY_POTENTIAL_COLUMN:
            group = CALIBRATION_GROUP_BY_POTENTIAL_COLUMN[column]
        elif column in UNCALIBRATED_POTENTIAL_COLUMNS:
            group = np.nan
        else:
            raise ValueError("%s potential column %r of activity %r belongs to no calibration group"
                             % (_LOG_TAG, column, activity))
        rows[activity] = (column, group, purpose[0], purpose[1])
    table = pd.DataFrame.from_dict(rows, orient="index", columns=["potential_column", "calibration_group",
                                                                  "srv_activity_group", "main_purpose"])
    out = table.reindex(activity_type.to_numpy())
    out.index = activity_type.index
    return out


def placement_activity_types(scorer_config: Mapping) -> List[str]:
    """Every internal activity type the stage offers candidates for under the flags of ``scorer_config``."""
    return list(sc.placement_activity_types(
        shop_daily_split=bool(scorer_config["secondary_shop_daily_split"]),
        leisure_subtype_split=bool(scorer_config["secondary_leisure_subtype_split"]),
        other_subtype_split=bool(scorer_config["secondary_other_subtype_split"]),
        escort_purpose=bool(scorer_config["escort_purpose"]),
        srv_location_types=bool(scorer_config["secondary_srv_location_types"])))


#: Columns of the fixed legs (:func:`build_fixed_legs`): ``kind`` is ``loop`` (a collapsed stroll or
#: dog walk, SrV leisure, V_ZWECK 16) or ``linked_escort`` (anchored at a household child's education
#: place, SrV escort, V_ZWECK 12); ``reported_group`` is the calibration group they are counted
#: under; the destination is ``destination_municipality`` (8-digit AGS) or, for a loop that starts at
#: a solved leg's place, that leg's destination in each solve (``origin_leg_id``).
FIXED_LEG_COLUMNS = ("person_id", "household_id", "kind", "srv_activity_group", "reported_group",
                     "destination_municipality", "origin_leg_id")


def build_fixed_legs(loop_table: Optional[pd.DataFrame], index_map: Optional[pd.DataFrame],
                     linked_escorts: Optional[pd.DataFrame], *, person_households: pd.Series,
                     home_ags_by_household: pd.Series, primary_ags_by_person: Mapping[str, pd.Series],
                     leg_id_by_activity: Mapping) -> pd.DataFrame:
    """The legs the stage places without the scorer that the SrV purposes include.

    * ``linked_escorts`` (``person_id``, ``activity_index``, ``destination_municipality``): the
      escort activities ``_apply_escort_household_link`` anchors at a household child's education
      place (``escort_linked``); SrV escort covers them.
    * ``loop_table`` (``loops.LOOP_TABLE_COLUMNS``, from ``_collapse_loops_and_move_anchors``): the
      collapsed strolls and dog walks; ``loops.restore_loops`` puts each at the place of its origin
      activity (no displacement), so its destination is the home municipality (origin ``home``),
      the person's work or education place (``primary_ags_by_person``), or, for a ``secondary``
      origin, the linked escort's place or the solved leg that ends there (``leg_id_by_activity``,
      keyed by person and activity index of the collapsed chain, the origin moved to it through
      ``index_map``). An origin without a known place stays unresolved (NaN).

    Returns one row per fixed leg with :data:`FIXED_LEG_COLUMNS`.
    """
    frames = []
    linked_ags = {}
    if linked_escorts is not None and len(linked_escorts):
        linked_ags = dict(zip(zip(linked_escorts["person_id"], linked_escorts["activity_index"]),
                              linked_escorts["destination_municipality"]))
        frames.append(pd.DataFrame({
            "person_id": linked_escorts["person_id"].to_numpy(),
            "kind": "linked_escort", "srv_activity_group": "escort", "reported_group": "pot_escort_edu",
            "destination_municipality": linked_escorts["destination_municipality"].to_numpy(dtype=object),
            "origin_leg_id": None,
        }))
    if loop_table is not None and len(loop_table):
        unknown = sorted(set(loop_table["origin_purpose"]) - {"home", "work", "education", "secondary"})
        if unknown:
            raise ValueError("%s loop origins %s are not home, work, education or secondary" % (_LOG_TAG, unknown))
        local = {}
        if index_map is not None and len(index_map):
            local = dict(zip(zip(index_map["person_id"], index_map["activity_index"]), index_map["local_activity_index"]))
        destinations, origin_legs = [], []
        for row in loop_table.itertuples(index=False):
            destination, origin_leg = np.nan, None
            if row.origin_purpose == "home":
                destination = home_ags_by_household.get(person_households.get(row.person_id), np.nan)
            elif row.origin_purpose in ("work", "education"):
                destination = primary_ags_by_person[row.origin_purpose].get(row.person_id, np.nan)
            else:
                key = (row.person_id, local.get((row.person_id, row.origin_activity_index)))
                if key in linked_ags:
                    destination = linked_ags[key]
                else:
                    origin_leg = leg_id_by_activity.get(key)
            destinations.append(destination)
            origin_legs.append(origin_leg)
        frames.append(pd.DataFrame({
            "person_id": loop_table["person_id"].to_numpy(), "kind": "loop", "srv_activity_group": "leisure",
            "reported_group": "pot_leisure", "destination_municipality": pd.Series(destinations, dtype=object).to_numpy(),
            "origin_leg_id": origin_legs,
        }))
    if not frames:
        return pd.DataFrame(columns=list(FIXED_LEG_COLUMNS))
    fixed = pd.concat(frames, ignore_index=True)
    fixed["household_id"] = fixed["person_id"].map(person_households)
    if fixed["household_id"].isna().any():
        raise ValueError("%s %d fixed legs of persons without a household" % (_LOG_TAG, int(fixed["household_id"].isna().sum())))
    return fixed[list(FIXED_LEG_COLUMNS)]


def leg_id_by_activity(problems: Sequence[Mapping], plans_df: pd.DataFrame) -> Dict[tuple, str]:
    """``(person_id, activity index)`` -> ``unique_leg_id`` of the solver leg that ends at that activity.

    The leg ``i`` of a problem ends at activity ``problem["activity_index"] + i`` (the index
    ``results._extract_locations`` gives the placed row), in the numbering of the chains the
    problems were built from.
    """
    problem_idx = plans_df["_problem_idx"].to_numpy()
    leg_index = plans_df["_leg_index"].to_numpy()
    return {(problems[p]["person_id"], problems[p]["activity_index"] + int(i)): leg_id
            for p, i, leg_id in zip(problem_idx, leg_index, plans_df["unique_leg_id"].to_numpy())}


def weights_by_potential_for(group_weights: Mapping[str, float]) -> Dict[str, Dict[str, float]]:
    """``secondary_scorer_weights_by_potential`` of one state: every column of a group gets its pair,
    and each uncalibrated column the pair of :data:`BORROWED_PAIR_OF_UNCALIBRATED_COLUMN`."""
    weights = {column: {"pot_weight": SELECTED_POT_WEIGHT, "dist_dev_weight": float(group_weights[group])}
               for column, group in CALIBRATION_GROUP_BY_POTENTIAL_COLUMN.items()}
    for column, group in BORROWED_PAIR_OF_UNCALIBRATED_COLUMN.items():
        weights[column] = {"pot_weight": SELECTED_POT_WEIGHT, "dist_dev_weight": float(group_weights[group])}
    return weights


def selected_scorer_config(group_weights: Mapping[str, float]) -> Dict[str, object]:
    """The three config keys of a state, exactly as the YAML output writes them."""
    return {
        "secondary_scorer_attr_transform": SELECTED_ATTR_TRANSFORM,
        "secondary_scorer_pot_weight": SELECTED_POT_WEIGHT,
        "secondary_scorer_weights_by_potential": weights_by_potential_for(group_weights),
    }


class ConfigView:
    """``config(name)`` over a mapping, as the stage's ``_build_scorer_spec`` reads a synpp context."""

    def __init__(self, values: Mapping):
        self._values = dict(values)

    def config(self, name):
        if name not in self._values:
            raise KeyError("%s config key %r is not available to the scorer spec" % (_LOG_TAG, name))
        return self._values[name]


def _portable_path(path) -> str:
    """A path for the outputs without machine-specific parts: repository-relative, else the file name."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        return "<outside the repository>/" + resolved.name


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(REPOSITORY_ROOT), capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        logger.warning("%s git commit unknown (%s); recorded as 'unknown'", _LOG_TAG, exc)
        return "unknown"


def load_srv_destination_shares(path) -> pd.DataFrame:
    """The committed SrV destination share table (``#`` header lines skipped, home area kept as text)."""
    if not os.path.isfile(path):
        raise FileNotFoundError("%s SrV destination share table not found: %s" % (_LOG_TAG, _portable_path(path)))
    table = pd.read_csv(path, comment="#", dtype={"home_area": str, "structural_zero": str})
    table["pooled"] = table["pooled"].astype(str).str.lower().map({"true": True, "false": False})
    if table["pooled"].isna().any():
        raise ValueError("%s SrV table: column pooled holds values other than True/False" % _LOG_TAG)
    return table


def load_covered_municipalities(path) -> frozenset:
    """AGS of the SrV sample municipalities (column ``ags`` of the committed list)."""
    if not os.path.isfile(path):
        raise FileNotFoundError("%s SrV sample municipality list not found: %s" % (_LOG_TAG, _portable_path(path)))
    table = pd.read_csv(path, comment="#", dtype={"ags": str})
    ags = table["ags"].str.zfill(8)
    if not ags.str.fullmatch(r"\d{8}").all():
        raise ValueError("%s SrV sample municipality list: column ags must hold 8-digit AGS" % _LOG_TAG)
    return frozenset(ags)


# ---------------------------------------------------------------------------------------------
# Inputs: a cached working directory read like the stage reads its context
# ---------------------------------------------------------------------------------------------

_NO_DEFAULT = object()


class _ConfigureRecorder:
    """Records the options a stage's ``configure()`` declares, with the run config's value or the default."""

    def __init__(self, values: Mapping):
        self._values = values
        self.declared: Dict[str, object] = {}

    def config(self, name, default=_NO_DEFAULT, **_kwargs):
        # Mirrors synpp.pipeline.ConfigurationContext.config: the run config's value wins; a default is
        # stored, and a second different default is an error; a bare re-read keeps what is stored.
        if name in self._values:
            value = self._values[name]
        elif default is _NO_DEFAULT:
            value = self.declared.get(name, _NO_DEFAULT)
        else:
            stored = self.declared.get(name, _NO_DEFAULT)
            if stored is not _NO_DEFAULT and stored != default:
                raise ValueError("%s multiple default values for config option %r: %r and %r"
                                 % (_LOG_TAG, name, stored, default))
            value = default
        self.declared[name] = value
        return None if value is _NO_DEFAULT else value

    def stage(self, *_args, **_kwargs):
        return None


class CachedStageContext:
    """A read-only synpp execute context over a cached working directory.

    ``config(name)`` answers the options the stage's ``configure`` (passed as ``configure``)
    declares: the value of the run config's ``config`` section, else the declared default; an
    undeclared or valueless option raises ``KeyError``, as synpp does. ``stage(name)`` resolves the
    run config's ``aliases`` and loads the newest ``<stage>.p`` / ``<stage>__<hash>.p`` pickle of
    the working directory (a warning names the count when there are several: the cache then holds
    outputs of several configurations). ``loaded_files`` records which file each stage came from.
    """

    def __init__(self, working_directory: str, run_config: Mapping, configure: Callable):
        if not os.path.isdir(working_directory):
            raise FileNotFoundError("%s working directory not found: %s" % (_LOG_TAG, _portable_path(working_directory)))
        self.working_directory = working_directory
        self._aliases = dict(run_config.get("aliases") or {})
        recorder = _ConfigureRecorder(dict(run_config.get("config") or {}))
        configure(recorder)
        self._declared = recorder.declared
        self._stages: Dict[str, object] = {}
        self.loaded_files: Dict[str, str] = {}

    def config(self, name):
        value = self._declared.get(name, _NO_DEFAULT)
        if value is _NO_DEFAULT:
            raise KeyError("%s config option %r is undeclared by the stage or has neither a value nor a default"
                           % (_LOG_TAG, name))
        return value

    def stage(self, name, *args, **kwargs):
        if args or kwargs:
            raise NotImplementedError("%s parameterised stages are not supported (%s)" % (_LOG_TAG, name))
        resolved = self._aliases.get(name, name)
        if resolved not in self._stages:
            self._stages[resolved] = self._load(resolved)
        return self._stages[resolved]

    def _load(self, stage_name: str):
        exact = os.path.join(self.working_directory, stage_name + ".p")
        matches = ([exact] if os.path.isfile(exact) else []) + glob.glob(
            os.path.join(glob.escape(self.working_directory), glob.escape(stage_name) + "__*.p"))
        if not matches:
            raise FileNotFoundError("%s no cached pickle of stage %r in the working directory" % (_LOG_TAG, stage_name))
        latest = max(matches, key=os.path.getmtime)
        if len(matches) > 1:
            logger.warning("%s WARNING: %d cached pickles of stage %r; using the newest, %s", _LOG_TAG, len(matches),
                           stage_name, os.path.basename(latest))
        logger.info("%s loading stage %r from %s", _LOG_TAG, stage_name, os.path.basename(latest))
        self.loaded_files[stage_name] = os.path.basename(latest)
        with open(latest, "rb") as fh:
            return pickle.load(fh)


@dataclasses.dataclass(frozen=True)
class SolverSettings:
    """The stage's solver settings (shared solve state): solver name and the serial/parallel gate."""
    solver_name: str
    parallel: bool
    n_shards: int
    configured_procs: object
    worker_memory_gb: float
    shard_attempts: int


@dataclasses.dataclass
class CalibrationInputs:
    """Everything the grid points share: the plans (built once), the legs' attributes, the solver.

    ``legs`` has one row per plans leg (anchor legs included, they locate the next leg's origin)
    with the plans keys, the activity type, the desired distance (km), the leg's mode, person,
    household, home AGS and, for secondary legs (``is_secondary``), the classification of
    :func:`classify_activity_types`.
    """
    plans_df: pd.DataFrame
    legs: pd.DataFrame
    locations_df: pd.DataFrame
    candidate_municipality: pd.Series
    scorer_config: Dict[str, object]
    solver_settings: SolverSettings
    base_seed: int
    diagnostics: Dict[str, object]
    #: Secondary legs of the unbounded problems per eqasim purpose: the stage's fallback places them.
    unbounded_legs_by_purpose: Dict[str, int] = dataclasses.field(default_factory=dict)
    #: Activity types at least one candidate offers (``offered_activity_types`` of ``locations_df``).
    offered_types: frozenset = frozenset()
    #: Legs the solver never places but the SrV purposes include (:func:`build_fixed_legs`), or None.
    fixed_legs: Optional[pd.DataFrame] = None
    #: Household -> 8-digit AGS of its home.
    home_ags_by_household: pd.Series = dataclasses.field(default_factory=lambda: pd.Series(dtype=object))


def assemble_inputs(problems: Sequence[Mapping], plans_df: pd.DataFrame, *, locations_df: pd.DataFrame,
                    candidates: pd.DataFrame, person_households: pd.Series, household_homes: pd.Series,
                    scorer_config: Mapping, solver_settings: SolverSettings, base_seed: int,
                    diagnostics: Optional[Mapping] = None,
                    fixed_legs: Optional[pd.DataFrame] = None) -> CalibrationInputs:
    """Attach mode, household, home and classification to every plans leg (see :class:`CalibrationInputs`).

    ``fixed_legs`` (:data:`FIXED_LEG_COLUMNS`, from :func:`build_fixed_legs`) are the legs the
    solver never places (collapsed strolls, household-linked escorts); they are counted per group
    and join the model trips of every grid point.

    ``problems`` are the assignment problems ``plans_df`` was built from (the mode of a leg is
    ``problems[_problem_idx]["modes"][_leg_index]``); ``candidates`` holds ``location_id`` and
    ``commune_id`` (12-digit ARS) of every candidate; ``person_households`` maps person to
    household, ``household_homes`` household to its home ``commune_id``. Raises on an empty plans
    frame, a missing config key, a leg without household or home, or duplicated candidate ids.
    """
    missing_keys = [k for k in SCORER_CONFIG_KEYS if k not in scorer_config]
    if missing_keys:
        raise ValueError("%s scorer config lacks %s" % (_LOG_TAG, missing_keys))
    if plans_df is None or plans_df.empty:
        raise ValueError("%s the plans frame is empty: no bounded problem to place" % _LOG_TAG)
    problem_idx = plans_df["_problem_idx"].to_numpy()
    leg_index = plans_df["_leg_index"].to_numpy()
    legs = pd.DataFrame({
        "unique_leg_id": plans_df["unique_leg_id"].to_numpy(),
        "problem_idx": problem_idx,
        "leg_index": leg_index,
        "activity_type": plans_df["to_act_type"].to_numpy(),
        "desired_km": plans_df["distance_meters"].to_numpy(dtype=float) / 1000.0,
        "origin_x": plans_df["from_x"].to_numpy(dtype=float),
        "origin_y": plans_df["from_y"].to_numpy(dtype=float),
        "person_id": [problems[p]["person_id"] for p in problem_idx],
        "mode": [problems[p]["modes"][i] for p, i in zip(problem_idx, leg_index)],
    })
    legs["household_id"] = legs["person_id"].map(person_households)
    if legs["household_id"].isna().any():
        raise ValueError("%s %d legs of persons without a household" % (_LOG_TAG, int(legs["household_id"].isna().sum())))
    homes = household_homes.loc[~household_homes.index.duplicated()]
    home_ags = pd.Series(ags_from_ars(homes).to_numpy(), index=homes.index)
    legs["home_municipality"] = legs["household_id"].map(home_ags)
    if legs["home_municipality"].isna().any():
        raise ValueError("%s %d legs of households without a home municipality"
                         % (_LOG_TAG, int(legs["home_municipality"].isna().sum())))
    legs["is_secondary"] = legs["activity_type"] != FIXED_DESTINATION_ACTIVITY
    classes = classify_activity_types(
        legs.loc[legs["is_secondary"], "activity_type"],
        leisure_visit_building_potential=bool(scorer_config["leisure_visit_building_potential"]),
        srv_location_types=bool(scorer_config["secondary_srv_location_types"]))
    legs = legs.join(classes)
    location_ids = candidates["location_id"].astype(str)
    if location_ids.duplicated().any():
        raise ValueError("%s %d duplicated candidate location ids" % (_LOG_TAG, int(location_ids.duplicated().sum())))
    candidate_municipality = pd.Series(ags_from_ars(candidates["commune_id"]).to_numpy(), index=location_ids.to_numpy())
    secondary = legs.loc[legs["is_secondary"]]
    counts = secondary["calibration_group"].fillna("uncalibrated (" + secondary["potential_column"] + ")").value_counts()
    fixed_by_group: Dict[str, Dict[str, int]] = {}
    if fixed_legs is not None:
        missing_fixed = [c for c in FIXED_LEG_COLUMNS if c not in fixed_legs.columns]
        if missing_fixed:
            raise ValueError("%s fixed legs lack %s" % (_LOG_TAG, missing_fixed))
        for (group, kind), n in fixed_legs.groupby(["reported_group", "kind"]).size().items():
            fixed_by_group.setdefault(group, {})[kind] = int(n)
        logger.info("%s fixed legs (never placed by the solver, part of the SrV purposes): %s", _LOG_TAG,
                    fixed_by_group)
    # Unbounded problems (no fixed origin or destination) never reach the plans: the stage's
    # fallback places them, so they carry no subtype and no group, only their eqasim purpose.
    unbounded = {}
    for problem in problems:
        if problem["origin"] is None or problem["destination"] is None:
            for purpose in problem["purposes"]:
                unbounded[purpose] = unbounded.get(purpose, 0) + 1
    logger.info("%s plans: %d legs, %d secondary; per calibration group: %s; secondary legs of unbounded problems "
                "(fallback, not measured) per purpose: %s", _LOG_TAG, len(legs), len(secondary), counts.to_dict(),
                unbounded)
    return CalibrationInputs(plans_df=plans_df, legs=legs, locations_df=locations_df,
                             candidate_municipality=candidate_municipality, scorer_config=dict(scorer_config),
                             solver_settings=solver_settings, base_seed=int(base_seed),
                             diagnostics={**dict(diagnostics or {}), "fixed_legs_by_group": fixed_by_group},
                             unbounded_legs_by_purpose=unbounded,
                             offered_types=frozenset(sc.offered_activity_types(locations_df)),
                             fixed_legs=fixed_legs, home_ags_by_household=home_ags)


def prepare_inputs(context, *, sample_share: float = 1.0, sample_seed: int = 0) -> CalibrationInputs:
    """Build the problems and plans of a cached run as the stage's ``execute()`` does, once.

    Mirrors ``secondary_chainsolvers.execute`` up to the solve by calling the stage's own helpers
    in its order: ``_flag_loop_trips`` (with ``_shared_mid_wege_loader``),
    ``_apply_escort_household_link``, the portal anchors (``PORTAL_ANCHORS_STAGE``,
    ``_require_anchors_for_outside_trips``, ``_apply_portal_anchors``), ``_prepare_primary``,
    ``_build_shared_solve_state`` (deciders, distributions, candidates, scorer spec, solver
    settings), ``_collapse_loops_and_move_anchors``, then ``find_assignment_problems`` and
    ``_build_plans_df`` as ``_solve_problem_set`` calls them. Nothing of that logic is repeated
    here; a change to a helper reaches the tool. Not mirrored (module docstring): the two-pass
    composition (``_compose_two_pass``), the fallback placements and the solver seed's position in
    the stream. The chain repair (``secondary_chain_repair``) comes with the shared state and has a
    report of its own here (``diagnostics["chain_repair"]``). The fake-cache test runs this without
    the subtype deciders, whose estimates need the MiD tables; the plumbing below the plans is
    covered by the smoke test.
    The legs the stage places without the scorer (household-linked escorts, collapsed loops) become
    the fixed legs (:func:`build_fixed_legs`), their places by ``data.spatial.municipalities``.
    ``sample_share`` keeps a seeded household sample (households whole, as the bootstrap clusters)
    before the problems are enumerated: the loop flags and the escort links are drawn on the full
    population first, as in a stage run, while the desired distances and the subtype draws follow
    in leg order over the sampled legs only, so a kept leg's draws differ from a full run's.
    """
    import chainsolvers  # noqa: F401  (fail fast, as the stage does)

    if not 0.0 < sample_share <= 1.0:
        raise ValueError("%s sample_share must lie in (0, 1], got %r" % (_LOG_TAG, sample_share))
    if not bool(context.config("secondary_building_potentials")):
        raise ValueError("%s secondary_building_potentials is off in the run config: there is no scorer to calibrate"
                         % _LOG_TAG)
    df_trips = context.stage("synthesis.population.trips.final").sort_values(by=["person_id", "trip_index"])
    df_trips["travel_time"] = df_trips["arrival_time"] - df_trips["departure_time"]
    df_trips_original = df_trips
    loop_enabled = bool(context.config(sc.loops.KEY_ENABLED))
    from braunschweig.popsim.stage.config_keys import mid_leg_repair_options
    mid_wege_loader = sc._shared_mid_wege_loader(mid_leg_repair_options(context, write_report=False))
    if loop_enabled:
        _is_stroll, is_loop, _loop_flag_stats = sc._flag_loop_trips(context, df_trips_original, mid_wege_loader)
    df_trips, linked_location_rows, activity_anchors = sc._apply_escort_household_link(context, df_trips)
    from braunschweig.synthesis.portal_trips.config_keys import KEY_ENABLED as PORTAL_KEY_ENABLED
    portal_anchor_rows = (context.stage(sc.PORTAL_ANCHORS_STAGE) if bool(context.config(PORTAL_KEY_ENABLED))
                          else None)
    if portal_anchor_rows is not None:
        sc._require_anchors_for_outside_trips(portal_anchor_rows, df_trips)
    activity_anchors, portal_location_rows = sc._apply_portal_anchors(portal_anchor_rows, activity_anchors)
    df_primary, crs = sc._prepare_primary(context)
    shared = sc._build_shared_solve_state(context, crs, mid_wege_loader=mid_wege_loader)
    del mid_wege_loader
    loop_table = index_map = None
    if loop_enabled:
        collapse = sc._collapse_loops_and_move_anchors(
            df_trips, is_loop, activity_anchors=activity_anchors, linked_location_rows=linked_location_rows,
            portal_location_rows=portal_location_rows, links=None)
        df_trips = collapse.trips
        activity_anchors = collapse.activity_anchors
        linked_location_rows = collapse.linked_location_rows
        loop_table, index_map = collapse.loop_table, collapse.index_map

    persons = context.stage("synthesis.population.sampled")[["person_id", "household_id"]]
    person_households = persons.set_index("person_id")["household_id"]
    trip_households = df_trips["person_id"].map(person_households)
    if trip_households.isna().any():
        raise ValueError("%s %d trips of persons without a household" % (_LOG_TAG, int(trip_households.isna().sum())))
    households = np.sort(persons["household_id"].unique())
    if sample_share < 1.0:
        kept = households[np.random.default_rng(sample_seed).random(len(households)) < sample_share]
        df_trips = df_trips.loc[trip_households.isin(set(kept)).to_numpy()]
    else:
        kept = households
    logger.info("%s household sample: %d of %d households (share %.3f, seed %d), %d trips", _LOG_TAG, len(kept),
                len(households), sample_share, sample_seed, len(df_trips))

    t0 = time.perf_counter()
    problems = list(sc.find_assignment_problems(df_trips, df_primary, activity_anchors=activity_anchors))
    plans_df, problem_meta, unbounded_idx, subtype_stats, _desired = sc._build_plans_for_pass(
        problems, shared)
    base_seed = int(shared["random"].randint(0, 2**31 - 1))
    logger.info("%s %d problems, %d bounded (plans), %d unbounded (fallback, not measured) in %.1f s", _LOG_TAG,
                len(problems), len(problem_meta), len(unbounded_idx), time.perf_counter() - t0)
    home = context.stage("synthesis.population.spatial.home.locations")
    household_homes = home.set_index("household_id")["commune_id"]
    fixed_legs = _fixed_legs_of_run(
        context, crs, loop_table, index_map, linked_location_rows, kept_persons=set(
            persons.loc[persons["household_id"].isin(set(kept)), "person_id"]),
        person_households=person_households, household_homes=household_homes,
        leg_ids=leg_id_by_activity(problems, plans_df))
    diagnostics = {
        "n_households_total": int(len(households)), "n_households_sampled": int(len(kept)),
        "n_problems": len(problems), "n_bounded_problems": len(problem_meta), "n_unbounded_problems": len(unbounded_idx),
        "subtype_draws": {k: int(v) for k, v in subtype_stats.items()},
        "chain_repair": sc._report_chain_repair(
            shared["chain_repair"], shared["chain_repair_report"],
            warn_share=float(context.config(sc.KEY_CHAIN_REPAIR_WARN_SHARE))),
        "escort_passive_joint_location": bool(context.config("escort_passive_joint_location")),
        "loop_placement": loop_enabled,
    }
    return assemble_inputs(
        problems, plans_df, locations_df=shared["locations_df"], candidates=shared["df_secondary"],
        person_households=person_households, household_homes=household_homes,
        scorer_config={key: context.config(key) for key in SCORER_CONFIG_KEYS},
        solver_settings=SolverSettings(
            solver_name=shared["solver_name"], parallel=bool(shared["parallel_enabled"]), n_shards=int(shared["n_shards"]),
            configured_procs=shared["configured_procs"], worker_memory_gb=float(shared["worker_memory_gb"]),
            shard_attempts=int(shared["shard_attempts"])),
        base_seed=base_seed, diagnostics=diagnostics, fixed_legs=fixed_legs)


def _fixed_legs_of_run(context, crs, loop_table, index_map, linked_location_rows, *, kept_persons,
                       person_households, household_homes, leg_ids) -> pd.DataFrame:
    """The fixed legs of the sampled persons, their places located in ``data.spatial.municipalities``."""
    from braunschweig.synthesis.locations.secondary_chainsolvers.candidates import commune_of_points
    import geopandas as gpd

    municipalities = context.stage("data.spatial.municipalities")

    def ags_of(geometry):
        return ags_from_ars(commune_of_points(gpd.GeoSeries(geometry, crs=crs).values, municipalities, crs))

    linked = None
    if linked_location_rows is not None and len(linked_location_rows):
        rows = linked_location_rows.loc[linked_location_rows["person_id"].isin(kept_persons)]
        linked = pd.DataFrame({"person_id": rows["person_id"].to_numpy(),
                               "activity_index": rows["activity_index"].to_numpy(),
                               "destination_municipality": ags_of(rows["geometry"].to_numpy()).to_numpy()})
    loops = None if loop_table is None else loop_table.loc[loop_table["person_id"].isin(kept_persons)]
    primary = {"work": pd.Series(dtype=object), "education": pd.Series(dtype=object)}
    if loops is not None and loops["origin_purpose"].isin(["work", "education"]).any():
        df_work, df_education = context.stage("synthesis.population.spatial.primary.locations")
        for purpose, frame in (("work", df_work), ("education", df_education)):
            needed = frame.loc[frame["person_id"].isin(set(loops.loc[loops["origin_purpose"] == purpose, "person_id"]))]
            primary[purpose] = pd.Series(ags_of(needed.geometry.values).to_numpy(), index=needed["person_id"].to_numpy())
    homes = household_homes.loc[~household_homes.index.duplicated()]
    return build_fixed_legs(loops, index_map, linked, person_households=person_households,
                            home_ags_by_household=pd.Series(ags_from_ars(homes).to_numpy(), index=homes.index),
                            primary_ags_by_person=primary, leg_id_by_activity=leg_ids)


# ---------------------------------------------------------------------------------------------
# Solve and measure one scorer
# ---------------------------------------------------------------------------------------------

def scorer_spec_for(inputs: CalibrationInputs, overrides: Mapping) -> dict:
    """The stage's scorer spec for the run config with ``overrides``.

    ``_build_scorer_spec`` restricted to the activity types the candidates offer, as the stage's
    ``_build_shared_solve_state`` does.
    """
    spec = sc._build_scorer_spec(ConfigView({**inputs.scorer_config, **overrides}), True)
    if spec is None:
        raise RuntimeError("%s the stage built no scorer spec" % _LOG_TAG)
    return sc.restrict_activity_weights_to_candidates(spec, inputs.offered_types)


def solve_plans(inputs: CalibrationInputs, scorer_spec: Mapping):
    """Solve the plans with ``scorer_spec`` on the stage's own solver path; returns ``(result_df, failed)``.

    The stage's gate: the sharded parallel path when ``parallel`` is on and more than one shard is
    configured, else the serial single-shard path, both seeded with ``inputs.base_seed``.
    """
    settings = inputs.solver_settings
    plans_for_cs = sc._plans_frame_for_solver(inputs.plans_df)
    unique_persons = plans_for_cs["unique_person_id"].drop_duplicates().to_list()
    n_total = len(unique_persons)
    if settings.parallel and settings.n_shards > 1 and n_total > 0:
        n_workers = resources.effective_chainsolver_workers(settings.configured_procs, settings.worker_memory_gb)
        n_workers = max(1, min(n_workers, n_total))
        result_df, failed = sc._solve_chains_parallel(
            plans_for_cs, unique_persons, inputs.locations_df, settings.solver_name, inputs.base_seed, n_workers,
            time.time(), dict(scorer_spec), shard_attempts=settings.shard_attempts, n_shards=settings.n_shards)
    else:
        sc._init_chain_worker(inputs.locations_df, settings.solver_name, dict(scorer_spec))
        _shard, result_df, failed = sc._solve_person_shard((0, unique_persons, plans_for_cs, inputs.base_seed))
        if result_df is None:
            result_df = sc._empty_chain_result_df()
    return result_df, list(failed)


def measure_legs(inputs: CalibrationInputs, result_df: pd.DataFrame, failed_problem_idx) -> pd.DataFrame:
    """The solved secondary legs of one solve with their realised straight-line distance and destination.

    A leg's origin is the previous leg's placed location (the fixed origin for the first leg of a
    problem); the realised distance is the straight line in km (EPSG:25832). Legs of failed
    problems (they go to the fallback in a stage run) and legs without a placed origin or
    destination are left out and counted (``.attrs["diagnostics"]``, logged as rates).
    """
    needed = ["unique_leg_id", "to_x", "to_y", "to_act_identifier"]
    missing = [c for c in needed if c not in result_df.columns]
    if missing:
        raise ValueError("%s solver result lacks %s" % (_LOG_TAG, missing))
    result = result_df[needed]
    if result["unique_leg_id"].duplicated().any():
        raise ValueError("%s solver result repeats %d leg ids" % (_LOG_TAG, int(result["unique_leg_id"].duplicated().sum())))
    legs = inputs.legs.merge(result, on="unique_leg_id", how="left", validate="one_to_one")
    to_x = pd.to_numeric(legs["to_x"], errors="coerce")
    to_y = pd.to_numeric(legs["to_y"], errors="coerce")
    first = legs["leg_index"].to_numpy() == 0
    by_problem = legs["problem_idx"]
    from_x = np.where(first, legs["origin_x"], to_x.groupby(by_problem).shift(1))
    from_y = np.where(first, legs["origin_y"], to_y.groupby(by_problem).shift(1))
    legs["realised_km"] = np.hypot(to_x.to_numpy() - from_x, to_y.to_numpy() - from_y) / 1000.0
    legs["x_m"], legs["y_m"] = to_x.to_numpy(), to_y.to_numpy()
    secondary = legs["is_secondary"].to_numpy()
    in_failed = legs["problem_idx"].isin(set(failed_problem_idx)).to_numpy()
    placed = ~np.isnan(legs["realised_km"].to_numpy())
    keep = secondary & ~in_failed & placed
    out = legs.loc[keep].copy()
    out["location_id"] = out["to_act_identifier"].astype(str)
    out["destination_municipality"] = out["location_id"].map(inputs.candidate_municipality)
    unknown_id = ~out["location_id"].isin(inputs.candidate_municipality.index)
    n_secondary = int(secondary.sum())
    failed_legs = secondary & in_failed
    unplaced_legs = secondary & ~in_failed & ~placed
    diagnostics = {"n_secondary_legs": n_secondary, "n_measured": int(keep.sum()),
                   "n_in_failed_problems": int(failed_legs.sum()),
                   "n_unplaced": int(unplaced_legs.sum()),
                   "n_destination_not_a_candidate": int(unknown_id.sum())}
    for key, column in (("by_purpose", "main_purpose"), ("by_group", "calibration_group")):
        diagnostics[key] = {name: legs.loc[mask].groupby(column).size().astype(int).to_dict()
                            for name, mask in (("n_measured", keep), ("n_in_failed_problems", failed_legs),
                                               ("n_unplaced", unplaced_legs))}
    rate = (lambda n: 100.0 * n / n_secondary if n_secondary else float("nan"))
    logger.info("%s legs measured %d/%d (%.2f%%); in failed problems (fallback) %d (%.2f%%); unplaced %d (%.2f%%); "
                "destination id not a candidate %d", _LOG_TAG, diagnostics["n_measured"], n_secondary,
                rate(diagnostics["n_measured"]), diagnostics["n_in_failed_problems"],
                rate(diagnostics["n_in_failed_problems"]), diagnostics["n_unplaced"], rate(diagnostics["n_unplaced"]),
                diagnostics["n_destination_not_a_candidate"])
    if unknown_id.any():
        logger.warning("%s WARNING: %d solved legs end at a location id that is not a candidate; their destination "
                       "municipality is unknown", _LOG_TAG, int(unknown_id.sum()))
    out.attrs["diagnostics"] = diagnostics
    return out


#: The eqasim purposes of secondary legs, in report order.
SECONDARY_PURPOSES_REPORTED = ("shop", "leisure", "other", "escort")

#: The eqasim purpose each calibration group's SrV group belongs to: an unbounded leg carries only
#: its purpose (no subtype is drawn for it), so a group shows its purpose's fallback share.
PURPOSE_OF_CALIBRATION_GROUP = {"pot_shop_daily": "shop", "pot_shop_non_daily": "shop", "pot_leisure": "leisure",
                                "pot_visit": "leisure", "pot_other": "other", "pot_escort_edu": "escort"}


def fallback_accounting(measured: Mapping[str, int], failed: Mapping[str, int], unplaced: Mapping[str, int],
                        unbounded: Mapping[str, int], *,
                        warning_share: float = DEFAULT_FALLBACK_WARNING_SHARE) -> pd.DataFrame:
    """Secondary legs per eqasim purpose: placed by the scorer, or not (and so not measured).

    The four mappings count legs per purpose: measured (placed by the scorer), in failed problems
    and unbounded problems (both placed by the stage's fallback in a stage run), and unplaced.
    Returns one row per purpose plus ``all`` with the counts, ``n_secondary_legs`` (their sum) and
    ``fallback_share`` = (failed + unplaced + unbounded) / all secondary legs. Logs the shares;
    a share at or above ``warning_share`` (the stage's fallback warning share) is a WARNING: the
    measures then describe a minority of that purpose's legs.
    """
    names = list(SECONDARY_PURPOSES_REPORTED) + sorted(
        set().union(measured, failed, unplaced, unbounded) - set(SECONDARY_PURPOSES_REPORTED))
    table = pd.DataFrame({
        "n_measured": [int(measured.get(p, 0)) for p in names],
        "n_in_failed_problems": [int(failed.get(p, 0)) for p in names],
        "n_unplaced": [int(unplaced.get(p, 0)) for p in names],
        "n_unbounded": [int(unbounded.get(p, 0)) for p in names],
    }, index=pd.Index(names, name="purpose"))
    table.loc["all"] = table.sum()
    table["n_secondary_legs"] = table.sum(axis=1)
    left_out = table["n_in_failed_problems"] + table["n_unplaced"] + table["n_unbounded"]
    table["fallback_share"] = (left_out / table["n_secondary_legs"].where(table["n_secondary_legs"] > 0)).astype(float)
    logger.info("%s secondary legs not placed by the scorer (fallback or unplaced), share per purpose: %s", _LOG_TAG,
                table["fallback_share"].round(4).to_dict())
    for purpose, row in table.iterrows():
        if row["fallback_share"] >= warning_share:
            logger.warning("%s WARNING: %s: %.1f%% of %d secondary legs are not placed by the scorer (unbounded %d, "
                           "failed problems %d, unplaced %d), at or above the stage's fallback warning share %.0f%%; "
                           "the measures describe only the rest", _LOG_TAG, purpose, 100.0 * row["fallback_share"],
                           row["n_secondary_legs"], row["n_unbounded"], row["n_in_failed_problems"], row["n_unplaced"],
                           100.0 * warning_share)
    return table


def resolve_fixed_legs(fixed_legs: pd.DataFrame, legs: pd.DataFrame) -> pd.Series:
    """Destination AGS of every fixed leg: its own, or the destination of the solved leg it copies.

    A loop whose origin is a solved secondary activity is where that leg ended in THIS solve
    (``origin_leg_id``); a leg that was not measured leaves it NaN (unresolved, then dropped and
    counted by ``destination_shares``).
    """
    copied = fixed_legs["origin_leg_id"].map(legs.set_index("unique_leg_id")["destination_municipality"])
    return fixed_legs["destination_municipality"].where(fixed_legs["destination_municipality"].notna(), copied)


def model_trips(legs: pd.DataFrame, covered_municipalities: frozenset, fixed_legs: Optional[pd.DataFrame] = None,
                *, home_ags_by_household: Optional[pd.Series] = None) -> pd.DataFrame:
    """The model trips of residents of the SrV sample municipalities in the shared trip contract.

    The measured legs, and the fixed legs (:func:`build_fixed_legs`) with their destinations
    resolved for this solve (:func:`resolve_fixed_legs`); their home is the household's
    (``home_ags_by_household``).
    """
    frames = [pd.DataFrame({
        "household_id": legs["household_id"].to_numpy(),
        "activity_group": legs["srv_activity_group"].to_numpy(),
        "home_municipality": legs["home_municipality"].to_numpy(),
        "destination_municipality": legs["destination_municipality"].to_numpy(),
    })]
    if fixed_legs is not None and len(fixed_legs):
        if home_ags_by_household is None:
            raise ValueError("%s fixed legs need the home municipality of their households" % _LOG_TAG)
        frames.append(pd.DataFrame({
            "household_id": fixed_legs["household_id"].to_numpy(),
            "activity_group": fixed_legs["srv_activity_group"].to_numpy(),
            "home_municipality": fixed_legs["household_id"].map(home_ags_by_household).to_numpy(),
            "destination_municipality": resolve_fixed_legs(fixed_legs, legs).to_numpy(),
        }))
    trips = pd.concat(frames, ignore_index=True)
    trips = trips.loc[trips["activity_group"].notna() & trips["home_municipality"].isin(covered_municipalities)]
    return trips.assign(home_district=np.nan, destination_district=np.nan, weight=1.0).reset_index(drop=True)


def w12_emd_by_purpose(legs: pd.DataFrame, w12_targets: Mapping) -> Dict[str, float]:
    """MiD W12 distance-band EMD per main purpose (routed-equivalent km, the #78 measure)."""
    out = {}
    for purpose in SECONDARY_MAIN_PURPOSES:
        selected = legs.loc[legs["main_purpose"] == purpose]
        if selected.empty:
            raise ValueError("%s no measured %s legs for the W12 comparison" % (_LOG_TAG, purpose))
        euclidean = selected["realised_km"].to_numpy(dtype=float)
        routed = np.empty(len(selected))
        networks = selected["mode"].map(mode_to_network).to_numpy()
        for network in np.unique(networks):
            mask = networks == network
            routed[mask] = circuity.euclidean_to_routed(euclidean[mask], network, mode="constant")
        out[purpose] = float(emd_on_bands(w12_band_shares(routed), w12_targets[purpose]))
    return out


@dataclasses.dataclass
class Measurement:
    """What one solved scorer gives the selection and the report."""
    label: str
    scorer_spec: dict
    solve_seconds: float
    measure_seconds: float
    groups: pd.DataFrame
    comparison: pd.DataFrame
    emd_by_purpose: Dict[str, float]
    leg_diagnostics: Dict[str, int]
    fallback: pd.DataFrame
    fixed_legs: Dict[str, int]


@dataclasses.dataclass
class CalibrationOptions:
    """Search and measurement parameters (defaults: the plan of #748 and the SrV table's own settings)."""
    grid: Sequence[float] = DIST_DEV_WEIGHT_GRID_PER_METRE
    size_deviation_share: float = DEFAULT_SIZE_DEVIATION_SHARE
    se_floor: Optional[float] = None
    max_rounds: int = 10
    concentration_cell_m: float = DEFAULT_CONCENTRATION_CELL_M
    model_bootstrap_replicates: int = DEFAULT_BOOTSTRAP_REPLICATES
    bootstrap_seed: int = DEFAULT_BOOTSTRAP_SEED
    min_cell_trips: int = DEFAULT_MIN_CELL_TRIPS


# ---------------------------------------------------------------------------------------------
# The calibration
# ---------------------------------------------------------------------------------------------

def _state_label(state: Mapping[str, float]) -> str:
    return json.dumps({g: state[g] for g in CALIBRATION_GROUPS}, sort_keys=False)


def run_calibration(inputs: CalibrationInputs, *, srv_shares: pd.DataFrame, covered_municipalities: frozenset,
                    w12_targets: Mapping, options: Optional[CalibrationOptions] = None,
                    solve: Callable = solve_plans) -> dict:
    """Re-measure today's scorer, select one distance weight per group, judge the selection; return the report."""
    options = CalibrationOptions() if options is None else options
    grid = tuple(float(w) for w in options.grid)
    strictest = max(grid)
    secondary_legs = inputs.legs.loc[inputs.legs["is_secondary"]]
    control_share = {}
    for group in CALIBRATION_GROUPS:
        srv_group_legs = secondary_legs.loc[secondary_legs["srv_activity_group"] == SRV_ACTIVITY_GROUP_BY_CALIBRATION_GROUP[group]]
        control_share[group] = (float((srv_group_legs["calibration_group"] == group).mean())
                                if len(srv_group_legs) else float("nan"))
    logger.info("%s share of each SrV group's legs that its calibration group's weight places: %s", _LOG_TAG,
                {g: round(v, 4) for g, v in control_share.items()})

    measurements: Dict[str, Measurement] = {}

    def measure(label: str, scorer_spec: dict) -> Measurement:
        t0 = time.perf_counter()
        result_df, failed = solve(inputs, scorer_spec)
        t1 = time.perf_counter()
        legs = measure_legs(inputs, result_df, failed)
        groups = group_measures(legs, concentration_cell_m=options.concentration_cell_m)
        trips = model_trips(legs, covered_municipalities, inputs.fixed_legs,
                            home_ags_by_household=inputs.home_ags_by_household)
        n_fixed = 0 if inputs.fixed_legs is None else len(inputs.fixed_legs)
        fixed_summary = {"n_fixed_legs": n_fixed, "n_unresolved": 0 if not n_fixed else int(
            resolve_fixed_legs(inputs.fixed_legs, legs).isna().sum())}
        model_shares = destination_shares(trips, "weight",
                                          min_cell_trips=options.min_cell_trips,
                                          n_replicates=options.model_bootstrap_replicates, seed=options.bootstrap_seed)
        comparison = leave_home_comparison(srv_shares, model_shares)
        emd = w12_emd_by_purpose(legs, w12_targets)
        by_purpose = legs.attrs["diagnostics"]["by_purpose"]
        fallback = fallback_accounting(by_purpose["n_measured"], by_purpose["n_in_failed_problems"],
                                       by_purpose["n_unplaced"], inputs.unbounded_legs_by_purpose)
        measurement = Measurement(label=label, scorer_spec=dict(scorer_spec), solve_seconds=t1 - t0,
                                  measure_seconds=time.perf_counter() - t1, groups=groups, comparison=comparison,
                                  emd_by_purpose=emd, leg_diagnostics=dict(legs.attrs["diagnostics"]),
                                  fallback=fallback, fixed_legs=fixed_summary)
        measurements[label] = measurement
        logger.info("%s grid point %d (%s): solve %.1f s, measures %.1f s", _LOG_TAG, len(measurements), label,
                    measurement.solve_seconds, measurement.measure_seconds)
        return measurement

    baseline = measure("baseline", scorer_spec_for(inputs, {}))

    def evaluate(state):
        return measure(_state_label(state), scorer_spec_for(inputs, selected_scorer_config(state)))

    def select(group, measured: Dict[float, Measurement]) -> dict:
        srv_group = SRV_ACTIVITY_GROUP_BY_CALIBRATION_GROUP[group]
        size = size_induced_deviation({w: m.groups.loc[group, "mean_abs_deviation_km"] for w, m in measured.items()},
                                      strictest_weight=strictest)
        rows = []
        for weight, m in measured.items():
            comparison = m.comparison
            all_row = comparison.loc[(comparison["activity_group"] == srv_group) & (comparison["home_area"] == "all")]
            rows.append({
                "dist_dev_weight": weight, "size_induced_deviation_km": size[weight],
                "model_leave_share": float(all_row["model_leave_share"].iloc[0]) if len(all_row) else np.nan,
                "model_leave_se": float(all_row["model_leave_se"].iloc[0]) if len(all_row) else np.nan,
                "model_n_trips": float(all_row["model_n_trips"].iloc[0]) if len(all_row) else np.nan,
                "n_legs": int(m.groups.loc[group, "n_legs"]),
                "mean_desired_km": float(m.groups.loc[group, "mean_desired_km"]),
                "purpose_fallback_share": float(m.fallback.loc[PURPOSE_OF_CALIBRATION_GROUP[group], "fallback_share"]),
                "mean_abs_deviation_km": float(m.groups.loc[group, "mean_abs_deviation_km"]),
                "concentration": float(m.groups.loc[group, "concentration"]),
                "solve_seconds": m.solve_seconds, "measure_seconds": m.measure_seconds, "state": m.label,
            })
        points = pd.DataFrame(rows)
        references = [all_area_reference(m.comparison, srv_group) for m in measured.values()]
        srv = references[0] if all(r is not None for r in references) else None
        decision = select_dist_dev_weight(points, srv=srv, size_deviation_share=options.size_deviation_share,
                                          se_floor=options.se_floor)
        decision["srv_activity_group"] = srv_group
        if srv is not None:
            decision["srv_leave_share"], decision["srv_leave_se"] = srv["leave_share"], srv["se"]
        logger.info("%s %s: dist_dev_weight %g (%s)", _LOG_TAG, group, decision["dist_dev_weight"], decision["reason"])
        return decision

    descent = select_by_coordinate_descent(evaluate, init={g: strictest for g in CALIBRATION_GROUPS}, grid=grid,
                                           select=select, max_rounds=options.max_rounds)
    chosen = {g: float(w) for g, w in descent["weights"].items()}
    final_label = _state_label(chosen)
    selected = measurements[final_label] if final_label in measurements else evaluate(chosen)
    last_decision = {}
    for sweep in descent["sweeps"]:
        last_decision[sweep["group"]] = sweep["decision"]
    baseline_summary = _summary(baseline)
    selected_summary = _summary(selected)
    acceptance = acceptance_verdict(baseline_summary, selected_summary)
    acceptance["baseline_emd"] = baseline_summary["emd_by_purpose"]
    acceptance["baseline_concentration"] = baseline_summary["concentration_by_group"]
    logger.info("%s verdict %s; selection %s", _LOG_TAG, acceptance["verdict"], chosen)

    grid_rows = []
    for sweep in descent["sweeps"]:
        table = sweep["decision"]["table"]
        for _, row in table.iterrows():
            record = {"round": sweep["round"], "calibration_group": sweep["group"],
                      "srv_activity_group": sweep["decision"]["srv_activity_group"], **row.to_dict()}
            record["selected"] = float(row["dist_dev_weight"]) == float(sweep["decision"]["dist_dev_weight"])
            record["assumption"] = bool(sweep["decision"]["assumption"])
            record["control_share"] = control_share[sweep["group"]]
            grid_rows.append(record)
    kreis_rows = []
    for label, m in measurements.items():
        frame = m.comparison.assign(evaluation=label)
        kreis_rows.extend(frame.to_dict("records"))
    seconds = [m.solve_seconds + m.measure_seconds for m in measurements.values()]
    return {
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "method": {
            "selected_attr_transform": SELECTED_ATTR_TRANSFORM, "selected_pot_weight": SELECTED_POT_WEIGHT,
            "grid_dist_dev_weight_per_metre": list(grid), "strictest_grid_point": strictest,
            "calibration_groups": {g: {"srv_activity_group": SRV_ACTIVITY_GROUP_BY_CALIBRATION_GROUP[g],
                                       "potential_columns": sorted(c for c, k in CALIBRATION_GROUP_BY_POTENTIAL_COLUMN.items()
                                                                   if k == g)}
                                   for g in CALIBRATION_GROUPS},
            "uncalibrated_potential_columns": UNCALIBRATED_POTENTIAL_COLUMNS,
            "selection_area": "all (the SrV sample municipalities together); the per-Kreis rows are reported, not selected on",
            "equality_standard_errors": EQUALITY_STANDARD_ERRORS, "emd_regression_tolerance": EMD_REGRESSION_TOLERANCE,
        },
        "options": {k: (list(v) if isinstance(v, (tuple, list)) else v) for k, v in dataclasses.asdict(options).items()},
        "assumptions": _assumptions(options),
        "notes": _notes(),
        "inputs": {**inputs.diagnostics, "scorer_config": inputs.scorer_config, "base_seed": inputs.base_seed,
                   "solver": dataclasses.asdict(inputs.solver_settings),
                   "control_share_by_group": control_share},
        "baseline": {**baseline_summary, "scorer_spec": baseline.scorer_spec},
        "descent": {"converged": descent["converged"], "rounds": descent["rounds"],
                    "n_evaluations": descent["n_evaluations"],
                    "sweeps": [{"round": s["round"], "group": s["group"], "start_state": s["start_state"],
                                "dist_dev_weight": s["decision"]["dist_dev_weight"],
                                "assumption": s["decision"]["assumption"], "reason": s["decision"]["reason"]}
                               for s in descent["sweeps"]]},
        "selected_group_weights": chosen,
        "selection_by_group": {g: {k: v for k, v in last_decision[g].items() if k != "table"} for g in CALIBRATION_GROUPS},
        "selected": {**selected_summary, "scorer_spec": selected.scorer_spec, "config": selected_scorer_config(chosen)},
        "acceptance": acceptance,
        "timing": {"n_grid_points": len(seconds), "mean_seconds_per_grid_point": float(np.mean(seconds)),
                   "total_seconds": float(np.sum(seconds)),
                   "seconds_per_grid_point": {label: {"solve": m.solve_seconds, "measures": m.measure_seconds}
                                              for label, m in measurements.items()}},
        "grid_points": grid_rows,
        "leave_home_by_kreis": kreis_rows,
    }


def _summary(measurement: Measurement) -> dict:
    return {
        "emd_by_purpose": dict(measurement.emd_by_purpose),
        "concentration_by_group": {g: float(measurement.groups.loc[g, "concentration"]) for g in CALIBRATION_GROUPS},
        "groups": measurement.groups.reset_index().rename(columns={"index": "calibration_group"}).to_dict("records"),
        "leg_diagnostics": measurement.leg_diagnostics,
        "fixed_legs": dict(measurement.fixed_legs),
        "fallback_by_purpose": {purpose: {k: (float(v) if k == "fallback_share" else int(v)) for k, v in row.items()}
                                for purpose, row in measurement.fallback.to_dict("index").items()},
        "fallback_by_group": {group: {
            "purpose": PURPOSE_OF_CALIBRATION_GROUP[group],
            **{name: int(measurement.leg_diagnostics["by_group"][name].get(group, 0))
               for name in ("n_measured", "n_in_failed_problems", "n_unplaced")},
            "purpose_fallback_share": float(measurement.fallback.loc[PURPOSE_OF_CALIBRATION_GROUP[group],
                                                                     "fallback_share"]),
        } for group in CALIBRATION_GROUPS},
        "solve_seconds": measurement.solve_seconds,
    }


def _assumptions(options: CalibrationOptions) -> List[str]:
    floor = ("1 / n_trips of the cell (the binomial standard error of one trip)" if options.se_floor is None
             else "%g (absolute)" % options.se_floor)
    return [
        "ASSUMPTION (owner decision 2 of the plan of #748): size may move a leg on average at most %g x the group's "
        "mean desired distance further from its desired distance than the strictest grid point does."
        % options.size_deviation_share,
        "ASSUMPTION: every standard error of the two-SE rule is floored at %s; a sampling zero has a bootstrap error "
        "of 0." % floor,
        "ASSUMPTION: the SrV sample and the synthetic sample are independent, so the standard error of the difference "
        "is sqrt(se_srv^2 + se_model^2).",
        "ASSUMPTION: the concentration takes the most-visited location per square cell of %g m (the candidates carry "
        "no traffic zone)." % options.concentration_cell_m,
        "ASSUMPTION: a group without a comparable SrV row (pooled or missing) takes the smallest distance weight inside "
        "the size bound (marked per group in selection_by_group).",
    ] + ["ASSUMPTION: %s (escort to a shop, no calibration group of its own) takes the selected pair of %s in the "
         "output instead of the global pair, which under the log size term would place it by distance alone."
         % (column, group) for column, group in BORROWED_PAIR_OF_UNCALIBRATED_COLUMN.items()]


def _notes() -> List[str]:
    return [
        "Consistency measures, not a validation: the deviation from the desired distance shows how far the size "
        "term moves legs; the SrV leave-home share is the only observed reference.",
        "The selection compares the share of trips that leave the home municipality on the 'all' row; the per-Kreis "
        "rows are reported next to it (leave_home_by_kreis).",
        "The SrV district table (Braunschweig Oberbezirke) has no model counterpart: the model carries no Oberbezirk "
        "boundaries, so the selection uses municipality shares only.",
        "The comparison reads share_own_municipality only (leave-home share = 1 - it), so the structural zeros of the "
        "SrV table (a named city's share for its own residents) do not enter it.",
        "SrV escort (V_ZWECK 12) covers every escort, so it is compared with every model escort leg: those the "
        "scorer places (the pot_escort_edu weight places only the education escorts, control_share_by_group; the "
        "others follow their own column's weight) and the household-linked escorts anchored at a child's education "
        "place. SrV leisure includes strolls (V_ZWECK 16), so the collapsed loops join the leisure trips at the place "
        "they start from. Both are fixed legs (fixed_legs_by_group, fixed_legs per evaluation): the same at every grid "
        "point, except a loop that starts at a solved leg's place.",
        "One solver pass: the passive joint links of the stage's two-pass mode are not applied; a linked child's "
        "joint activities are placed like any other leg.",
        "Legs the fallback places (unbounded chains, failed problems) are not measured: the scorer does not place "
        "them. Their share of all secondary legs is in fallback_by_purpose (baseline and selected); an unbounded leg "
        "carries only its eqasim purpose (no subtype is drawn for it), so fallback_by_group gives each group's exact "
        "failed and unplaced legs and the share of its purpose.",
        "The solver seed is drawn after the plans without the unbounded fallback: the realisation is not the "
        "production run's, but it is the same for every scorer compared here.",
    ]


# ---------------------------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------------------------

def _json_default(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (frozenset, set, tuple)):
        return sorted(value) if isinstance(value, (frozenset, set)) else list(value)
    return str(value)


def write_outputs(report: Mapping, output_dir, *, overwrite: bool = False) -> Dict[str, Path]:
    """Write the report, the two tables and the selected YAML; return their paths.

    Refuses to replace an existing output unless ``overwrite`` (then the replacement is logged).
    """
    import yaml

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {key: output_dir / name for key, name in OUTPUT_FILE_NAMES.items()}
    existing = [p.name for p in paths.values() if p.exists()]
    if existing and not overwrite:
        raise FileExistsError("%s outputs exist already (%s); pass --overwrite to replace them" % (_LOG_TAG, existing))
    if existing:
        logger.warning("%s replacing existing outputs %s (--overwrite)", _LOG_TAG, existing)
    report_body = {k: v for k, v in report.items() if k not in ("grid_points", "leave_home_by_kreis")}
    report_body["tables"] = {"grid_points": OUTPUT_FILE_NAMES["grid_points_csv"],
                             "leave_home_by_kreis": OUTPUT_FILE_NAMES["leave_home_by_kreis_csv"],
                             "selected_yaml": OUTPUT_FILE_NAMES["selected_yaml"]}
    with open(paths["report_json"], "w", encoding="utf-8") as fh:
        json.dump(report_body, fh, indent=2, default=_json_default)
    pd.DataFrame(report["grid_points"]).to_csv(paths["grid_points_csv"], index=False)
    pd.DataFrame(report["leave_home_by_kreis"]).to_csv(paths["leave_home_by_kreis_csv"], index=False)
    header = [
        "# Secondary scorer selected by scripts/calibrate_secondary_scorer.py (issue #748) on %s, commit %s."
        % (report["generated"], report["git_commit"]),
        "# Verdict against today's scorer re-measured on the same inputs: %s (rule and numbers in %s)."
        % (report["acceptance"]["verdict"], OUTPUT_FILE_NAMES["report_json"]),
        "# Not pinned: the owner decides from the report. REJECT means keep today's values.",
    ]
    with open(paths["selected_yaml"], "w", encoding="utf-8") as fh:
        fh.write("\n".join(header) + "\n")
        yaml.safe_dump(report["selected"]["config"], fh, sort_keys=False)
    logger.info("%s outputs written: %s", _LOG_TAG, ", ".join(p.name for p in paths.values()))
    return paths


# ---------------------------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------------------------

def calibrate(working_directory: str, config_path: str, output_dir: str, *, options: CalibrationOptions,
              sample_share: float, sample_seed: Optional[int], srv_destination_shares, srv_covered_municipalities,
              w12_table=None, overwrite: bool = False) -> dict:
    """Read the cached run, build its plans once, run the calibration and write the outputs."""
    import yaml

    if w12_table is None:
        w12_table = str(REPOSITORY_ROOT / DEFAULT_W12_TABLE)
    with open(config_path, "r", encoding="utf-8") as fh:
        run_config = yaml.safe_load(fh)
    if not isinstance(run_config, dict) or not isinstance(run_config.get("config"), dict):
        raise ValueError("%s %s has no 'config' section; pass the run's merged synpp config"
                         % (_LOG_TAG, _portable_path(config_path)))
    context = CachedStageContext(working_directory, run_config, sc.configure)
    seed = int(context.config("random_seed")) if sample_seed is None else int(sample_seed)
    # The W12 table is read before the (long) preparation, so a missing table fails at once.
    if os.path.basename(w12_table) != DEFAULT_W12_TABLE.name:
        raise ValueError("%s --w12-table must name %s (the loader reads that file name), got %s"
                         % (_LOG_TAG, DEFAULT_W12_TABLE.name, _portable_path(w12_table)))
    w12_targets = load_w12_band_shares(os.path.dirname(os.path.abspath(w12_table)))
    t0 = time.perf_counter()
    inputs = prepare_inputs(context, sample_share=sample_share, sample_seed=seed)
    preparation_seconds = time.perf_counter() - t0
    report = run_calibration(
        inputs, srv_shares=load_srv_destination_shares(srv_destination_shares),
        covered_municipalities=load_covered_municipalities(srv_covered_municipalities),
        w12_targets=w12_targets, options=options)
    report["inputs"].update({
        "working_directory": _portable_path(working_directory), "config": _portable_path(config_path),
        "loaded_stage_files": dict(context.loaded_files), "sample_share": sample_share, "sample_seed": seed,
        "srv_destination_shares": _portable_path(srv_destination_shares),
        "srv_covered_municipalities": _portable_path(srv_covered_municipalities),
        "w12_table": _portable_path(w12_table),
        "preparation_seconds": preparation_seconds,
    })
    write_outputs(report, output_dir, overwrite=overwrite)
    return report


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Calibrate the secondary scorer per activity group (log size term, one distance weight per "
                    "group) against the SrV 2023 leave-home shares on a cached run. Writes a report and the "
                    "selected YAML; pins nothing.")
    parser.add_argument("--working-directory", required=True, help="synpp working directory with the cached stages.")
    parser.add_argument("--config", required=True, help="The run's merged synpp config (.merged_config.yml).")
    parser.add_argument("--output-dir", required=True, help="Directory for the report, the tables and the YAML.")
    parser.add_argument("--sample-share", type=float, default=1.0,
                        help="Share of households whose chains are solved, in (0, 1] (default 1.0).")
    parser.add_argument("--sample-seed", type=int, default=None,
                        help="Seed of the household sample (default: the run config's random_seed).")
    parser.add_argument("--size-deviation-share", type=float, default=DEFAULT_SIZE_DEVIATION_SHARE,
                        help="ASSUMPTION, owner decision 2: the bound on the size-induced deviation as a share of the "
                             "group's mean desired distance (default %(default)s).")
    parser.add_argument("--se-floor", type=float, default=None,
                        help="Absolute floor of every standard error of the two-SE rule (default: 1/n_trips of the "
                             "cell, the binomial standard error of one trip).")
    parser.add_argument("--max-rounds", type=int, default=10, help="Rounds of the per-group descent (default 10).")
    parser.add_argument("--concentration-cell-m", type=float, default=DEFAULT_CONCENTRATION_CELL_M,
                        help="ASSUMPTION: square cell (m) of the concentration measure (default %(default)s).")
    parser.add_argument("--model-bootstrap-replicates", type=int, default=DEFAULT_BOOTSTRAP_REPLICATES,
                        help="Bootstrap replicates of the model's destination shares (default %(default)s, as the "
                             "SrV table).")
    parser.add_argument("--min-cell-trips", type=int, default=DEFAULT_MIN_CELL_TRIPS,
                        help="Trips a model (group, Kreis) cell needs before it is pooled (default %(default)s, as "
                             "the SrV table).")
    parser.add_argument("--srv-destination-shares", default=str(REPOSITORY_ROOT / DEFAULT_SRV_DESTINATION_SHARES),
                        help="The committed SrV destination share table.")
    parser.add_argument("--srv-covered-municipalities", default=str(REPOSITORY_ROOT / DEFAULT_SRV_COVERED_MUNICIPALITIES),
                        help="The committed list of SrV sample municipalities.")
    parser.add_argument("--w12-table", default=str(REPOSITORY_ROOT / DEFAULT_W12_TABLE),
                        help="MiD 2023 table W12 (trip length bands per purpose) for the acceptance check; "
                             "read before the input preparation so a missing table fails at once.")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing outputs in --output-dir.")
    return parser.parse_args(argv)


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = _parse_args(argv)
    options = CalibrationOptions(size_deviation_share=args.size_deviation_share, se_floor=args.se_floor,
                                 max_rounds=args.max_rounds, concentration_cell_m=args.concentration_cell_m,
                                 model_bootstrap_replicates=args.model_bootstrap_replicates,
                                 min_cell_trips=args.min_cell_trips)
    report = calibrate(args.working_directory, args.config, args.output_dir, options=options,
                       sample_share=args.sample_share, sample_seed=args.sample_seed,
                       srv_destination_shares=args.srv_destination_shares,
                       srv_covered_municipalities=args.srv_covered_municipalities, w12_table=args.w12_table,
                       overwrite=args.overwrite)
    print("\n" + "=" * 72)
    print("SECONDARY SCORER CALIBRATION (per activity group, log size term)")
    print("Verdict against today's scorer on the same inputs: %s" % report["acceptance"]["verdict"])
    for group in CALIBRATION_GROUPS:
        decision = report["selection_by_group"][group]
        print("  %-20s dist_dev_weight %-10g %s" % (group, decision["dist_dev_weight"],
                                                     "ASSUMPTION (no SrV row)" if decision["assumption"] else ""))
    timing = report["timing"]
    print("Grid points solved and measured: %d, mean %.1f s each, total %.1f s (preparation %.1f s)"
          % (timing["n_grid_points"], timing["mean_seconds_per_grid_point"], timing["total_seconds"],
             report["inputs"]["preparation_seconds"]))
    print("=" * 72)


if __name__ == "__main__":
    main()
