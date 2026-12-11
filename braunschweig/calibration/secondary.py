"""Secondary-location scorer calibration: the pure optimiser, measures and selection rules.

Two generations live here.

* Issue #78 (first version): ``build_secondary_loss`` and ``coordinate_descent`` minimise the
  summed MiD W12 distance-band EMD over one global ``{attr_transform, pot_weight,
  dist_dev_weight}``. Kept for reuse; the tool no longer searches that way.
* Issue #748 (per activity group): the scorer runs with a log size term (``attr_transform``
  ``log``, ``pot_weight`` 1.0 for every purpose) and one distance-deviation weight per
  calibration group. ``scripts/calibrate_secondary_scorer.py`` re-solves the stage's own plans
  per grid point and hands the measured legs to the functions below:

  - :func:`group_measures`: per group the legs, their mean desired distance, the mean absolute
    deviation per leg between the realised straight-line distance and the desired distance the
    solver drew for that leg, and the concentration (share of the group's legs that end at the
    most-visited location of their square cell). A group without legs raises.
  - :func:`size_induced_deviation`: that deviation minus the deviation at the strictest grid
    point (the largest distance weight, where size only breaks ties). A consistency measure of
    how far the size term moves legs away from their desired distance; not a validation.
  - :func:`leave_home_comparison`: the share of trips that leave the home municipality,
    1 - ``share_own_municipality``, of the SrV 2023 table and of the model legs, both computed by
    :func:`braunschweig.calibration.srv_secondary_destinations.destination_shares`, aligned by
    :func:`~braunschweig.calibration.srv_secondary_destinations.comparable_rows` (a pooled or
    missing row on either side gives no reference).
  - :func:`select_dist_dev_weight`: the selection rule of one group (below).
  - :func:`select_by_coordinate_descent`: changes one group at a time, every grid value of that
    group with the other groups held, until a full round changes nothing.
  - :func:`acceptance_verdict`: the selection against today's scorer re-measured on the same
    inputs.

Selection rule of one group (owner decisions 1 and 2 of the plan of issue #748):

1. A grid point is inside the bound when its size-induced deviation is at most
   ``size_deviation_share`` (default :data:`DEFAULT_SIZE_DEVIATION_SHARE`, an ASSUMPTION the
   owner may change) times the mean desired distance of the group's legs the deviation is measured
   on (the solved legs of that grid point).
2. Among the points inside the bound, the one whose leave-home share is closest to the SrV
   share wins. Points whose difference to the SrV share lies within
   :data:`EQUALITY_STANDARD_ERRORS` standard errors of that difference count as equal, and among
   them the one with the smaller size-induced deviation wins. The standard error of the
   difference is ``sqrt(se_srv**2 + se_model**2)`` (ASSUMPTION: the survey sample and the
   synthetic sample are independent), each floored (see :func:`floored_standard_error`).
3. A group without a comparable SrV row takes the smallest distance weight inside the bound and
   is marked ASSUMPTION.
"""
from __future__ import annotations

import logging
from typing import Callable, Dict, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from braunschweig.calibration.metrics import emd_on_bands
from braunschweig.calibration.srv_secondary_destinations import (
    ALL_AREAS,
    GROUP_COLUMN,
    comparable_rows,
)

logger = logging.getLogger(__name__)

_LOG_TAG = "[secondary scorer calibration]"

#: The calibration groups: one distance weight each, named by the potential column the group's
#: legs are scored on (the SrV leisure and errand category columns join their parent group, see
#: the tool's ``CALIBRATION_GROUP_BY_POTENTIAL_COLUMN``).
CALIBRATION_GROUPS = ("pot_shop_daily", "pot_shop_non_daily", "pot_leisure", "pot_visit", "pot_other",
                      "pot_escort_edu")

#: The SrV 2023 activity group (``srv_secondary_destinations.ACTIVITY_GROUPS``) a calibration
#: group is compared with. The SrV escort purpose (V_ZWECK 12) covers every escort, so its share
#: is compared with all model escort legs, whatever potential they are scored on.
SRV_ACTIVITY_GROUP_BY_CALIBRATION_GROUP = {
    "pot_shop_daily": "shop_daily",
    "pot_shop_non_daily": "shop_non_daily",
    "pot_leisure": "leisure",
    "pot_visit": "visit",
    "pot_other": "errand",
    "pot_escort_edu": "escort",
}

#: Distance-deviation weights searched per group, per metre of deviation (owner decision 2).
#: The largest is the strictest grid point: with a log size term size then only breaks ties.
DIST_DEV_WEIGHT_GRID_PER_METRE = (1.0, 1.0 / 100, 1.0 / 300, 1.0 / 1000, 1.0 / 3000)

#: ASSUMPTION (owner decision 2 of the plan of issue #748, the owner may change it): size may move
#: a leg, on average, at most this share of the group's mean desired distance further from its
#: desired distance than the strictest grid point does.
DEFAULT_SIZE_DEVIATION_SHARE = 0.10

#: Grid points whose difference to the SrV share lies within this many standard errors of the
#: difference count as equal.
EQUALITY_STANDARD_ERRORS = 2.0

#: Tolerance of the #78 rule: a main purpose's W12 EMD may exceed its reference by at most this.
EMD_REGRESSION_TOLERANCE = 1e-4

#: ASSUMPTION: the square cell (metres, EPSG:25832) inside which the concentration takes the
#: most-visited location; the candidates carry no traffic zone, and 1 km is about the size of an
#: inner-city traffic zone. A measurement parameter, not a reference value.
DEFAULT_CONCENTRATION_CELL_M = 1000.0

#: The main purposes with a MiD W12 distance-band target (``targets.load_w12_band_shares``).
SECONDARY_MAIN_PURPOSES = ("shop", "leisure", "other")

# Absolute tolerance of float comparisons against the bound and between grid points.
_EPSILON = 1e-12


def build_secondary_loss(per_purpose_realised_fn, w12_targets, *,
                         concentration_fn=None, conc_weight=0.0):
    """Return loss(weights) = sum_purpose EMD(realised_p, target_p) [+ conc_weight*concentration].

    per_purpose_realised_fn(weights) -> {purpose: realised_band_shares}; w12_targets
    is {purpose: target_band_shares}. Pure; deterministic given the realised fn.

    Parameters
    ----------
    per_purpose_realised_fn : callable
        weights -> {purpose: array-like band shares}. Called on each loss evaluation.
    w12_targets : dict
        {purpose: array-like band shares}. Must include the same purposes
        (shop, leisure, other) as used by the calibrator.
    concentration_fn : callable, optional
        weights -> float concentration penalty (e.g. mean excess_tv / top-1 share).
        Only applied when conc_weight > 0.
    conc_weight : float
        Weight on the concentration penalty term. Default 0.0 (no penalty).
    """
    def loss(weights):
        realised = per_purpose_realised_fn(weights)
        total = 0.0
        for purpose, target in w12_targets.items():
            if purpose in realised:
                total += emd_on_bands(realised[purpose], target)
        if concentration_fn is not None and conc_weight:
            total += conc_weight * float(concentration_fn(weights))
        return total
    return loss


def coordinate_descent(objective, init, grid, max_rounds=10):
    """Minimise ``objective(weights)`` by axis-wise grid coordinate descent.

    weights/init/grid are dicts keyed by parameter name. Returns
    {"weights","loss","history"}. Deterministic; ties keep the lower grid value.
    """
    current = dict(init)
    best_loss = objective(current)
    history = [{"weights": dict(current), "loss": best_loss}]
    for _ in range(max_rounds):
        improved = False
        for key, values in grid.items():
            for v in values:
                trial = dict(current)
                trial[key] = v
                loss = objective(trial)
                if loss < best_loss - 1e-12:
                    best_loss, current, improved = loss, trial, True
                    history.append({"weights": dict(current), "loss": loss})
        if not improved:
            break
    return {"weights": current, "loss": best_loss, "history": history}


# ---------------------------------------------------------------------------------------------
# Per-group measures
# ---------------------------------------------------------------------------------------------

_LEG_COLUMNS = ("calibration_group", "desired_km", "realised_km", "location_id", "x_m", "y_m")


def group_measures(legs: pd.DataFrame, *, concentration_cell_m: float = DEFAULT_CONCENTRATION_CELL_M) -> pd.DataFrame:
    """Per calibration group: legs, mean desired and deviation (km), concentration.

    ``legs`` holds one row per solved secondary leg with :data:`_LEG_COLUMNS`
    (``calibration_group`` NaN for a leg no group calibrates; those are left out here). Returns one
    row per :data:`CALIBRATION_GROUPS` entry, indexed by group, with ``n_legs``,
    ``mean_desired_km``, ``mean_abs_deviation_km`` (mean of ``|realised_km - desired_km|``) and
    ``concentration`` (the share of the group's legs that end at the most-visited location of
    their ``concentration_cell_m`` square cell, i.e. the sum over cells of the top location's legs
    divided by the group's legs; 1.0 means every leg of a cell goes to one building). Raises when
    a group has no legs: its measures, and so its selection, would be undefined (no uniform
    fallback).
    """
    missing_columns = [c for c in _LEG_COLUMNS if c not in legs.columns]
    if missing_columns:
        raise ValueError("%s legs: missing column(s) %s" % (_LOG_TAG, missing_columns))
    if not concentration_cell_m > 0:
        raise ValueError("%s concentration_cell_m must be positive, got %r" % (_LOG_TAG, concentration_cell_m))
    counts = legs["calibration_group"].value_counts()
    empty = [g for g in CALIBRATION_GROUPS if counts.get(g, 0) == 0]
    if empty:
        raise ValueError(
            "%s activity group(s) %s have no solved legs: the measures and the selection of a group need "
            "its legs (no uniform fallback). Check that the subtype splits, escort_purpose and the visit "
            "potential are on in the run config and that the sample share leaves legs in every group."
            % (_LOG_TAG, empty))
    calibrated = legs.loc[legs["calibration_group"].isin(CALIBRATION_GROUPS)]
    deviation = (calibrated["realised_km"] - calibrated["desired_km"]).abs()
    cells = pd.DataFrame({
        "calibration_group": calibrated["calibration_group"].to_numpy(),
        "cell_x": np.floor(calibrated["x_m"].to_numpy(dtype=float) / concentration_cell_m),
        "cell_y": np.floor(calibrated["y_m"].to_numpy(dtype=float) / concentration_cell_m),
        "location_id": calibrated["location_id"].astype(str).to_numpy(),
    })
    per_location = cells.groupby(["calibration_group", "cell_x", "cell_y", "location_id"]).size()
    top_per_cell = per_location.groupby(level=["calibration_group", "cell_x", "cell_y"]).max()
    top_legs = top_per_cell.groupby(level="calibration_group").sum()
    frame = pd.DataFrame({
        "n_legs": calibrated.groupby("calibration_group").size(),
        "mean_desired_km": calibrated.groupby("calibration_group")["desired_km"].mean(),
        "mean_abs_deviation_km": deviation.groupby(calibrated["calibration_group"]).mean(),
    })
    frame["concentration"] = top_legs / frame["n_legs"]
    return frame.reindex(list(CALIBRATION_GROUPS))


def size_induced_deviation(deviation_by_weight: Mapping[float, float], *, strictest_weight: float) -> Dict[float, float]:
    """The size-induced part of the mean deviation per grid point (km).

    ``deviation_by_weight`` maps each distance weight of one group's sweep (the other groups
    held) to the group's mean absolute deviation; the result subtracts the deviation at
    ``strictest_weight`` (the largest weight of the grid, where size only breaks ties). Raises when
    the strictest point was not measured, since nothing else is a defensible zero.
    """
    if strictest_weight not in deviation_by_weight:
        raise ValueError("%s the strictest grid point %r was not measured in this sweep (have %s)"
                         % (_LOG_TAG, strictest_weight, sorted(deviation_by_weight)))
    reference = float(deviation_by_weight[strictest_weight])
    return {weight: float(value) - reference for weight, value in deviation_by_weight.items()}


# ---------------------------------------------------------------------------------------------
# SrV comparison and selection
# ---------------------------------------------------------------------------------------------

def floored_standard_error(standard_error: float, n_trips: float, se_floor: Optional[float] = None) -> float:
    """A share's standard error, floored for the two-SE rule.

    A share of 0 that is a sampling zero has a bootstrap error of 0 (no replicate can draw an
    unreported trip), which says nothing about the true share. ``se_floor`` ``None`` floors at
    ``1 / n_trips``, the binomial standard error of one trip in the cell (ASSUMPTION: one trip is
    the resolution of the share); a number floors at that absolute value.
    """
    if se_floor is None:
        if not n_trips > 0:
            raise ValueError("%s cannot floor a standard error by a cell of %r trips" % (_LOG_TAG, n_trips))
        floor = 1.0 / float(n_trips)
    else:
        if se_floor < 0:
            raise ValueError("%s se_floor must be >= 0, got %r" % (_LOG_TAG, se_floor))
        floor = float(se_floor)
    value = float(standard_error) if standard_error == standard_error else 0.0
    return max(value, floor)


def leave_home_comparison(srv: pd.DataFrame, model: pd.DataFrame) -> pd.DataFrame:
    """Leave-home share (1 - ``share_own_municipality``) of the model next to the SrV, per row.

    Both tables come from ``destination_shares``. One row per model (activity group, home area)
    with ``model_leave_share``, ``model_leave_se``, ``model_n_trips`` and, when
    ``comparable_rows`` keeps the key (present in both, pooled in neither), ``comparable`` True
    with ``srv_leave_share``, ``srv_leave_se``, ``srv_n_trips``; otherwise the SrV columns are NaN.
    The standard error of the leave-home share is the one of ``share_own_municipality``.
    """
    srv_rows, _model_rows = comparable_rows(srv, model)
    srv_by_key = srv_rows.set_index([GROUP_COLUMN, "home_area"])
    out = pd.DataFrame({
        GROUP_COLUMN: model[GROUP_COLUMN].to_numpy(),
        "home_area": model["home_area"].astype(str).to_numpy(),
        "model_leave_share": 1.0 - model["share_own_municipality"].to_numpy(dtype=float),
        "model_leave_se": model["share_own_municipality_se"].to_numpy(dtype=float),
        "model_n_trips": model["n_trips"].to_numpy(),
        "model_pooled": model["pooled"].astype(bool).to_numpy(),
    })
    keys = pd.MultiIndex.from_frame(out[[GROUP_COLUMN, "home_area"]])
    comparable = keys.isin(srv_by_key.index)
    out["comparable"] = comparable
    aligned = srv_by_key.reindex(keys)
    out["srv_leave_share"] = np.where(comparable, 1.0 - aligned["share_own_municipality"].to_numpy(dtype=float),
                                      np.nan)
    out["srv_leave_se"] = np.where(comparable, aligned["share_own_municipality_se"].to_numpy(dtype=float), np.nan)
    out["srv_n_trips"] = np.where(comparable, aligned["n_trips"].to_numpy(dtype=float), np.nan)
    return out


def select_dist_dev_weight(points: pd.DataFrame, *, srv: Optional[Mapping], size_deviation_share: float,
                           mean_desired_km: Optional[float] = None, se_floor: Optional[float] = None,
                           equality_standard_errors: float = EQUALITY_STANDARD_ERRORS) -> dict:
    """Select one group's distance weight from its sweep (rule in the module docstring).

    ``points`` has one row per grid value with ``dist_dev_weight``, ``size_induced_deviation_km``,
    ``model_leave_share``, ``model_leave_se`` and ``model_n_trips`` (the model's ``all`` row of the
    group's SrV activity group). The bound is ``size_deviation_share`` times the mean desired
    distance of the legs the deviation is measured on: ``mean_desired_km`` when given, else each
    point's own ``mean_desired_km`` column (the measured legs of that grid point). ``srv`` is
    ``{"leave_share", "se", "n_trips"}`` of the comparable SrV ``all`` row, or ``None`` when there
    is none. Returns ``dist_dev_weight``, ``assumption`` (True when no SrV row decided), ``reason``,
    ``bound_km`` (of the chosen point) and ``table`` (the points with ``bound_km``, ``in_bound``
    and, with an SrV row, ``difference_to_srv``, ``standard_error_of_difference`` and
    ``equal_to_srv``). Raises when no grid point lies inside the bound.
    """
    required = ["dist_dev_weight", "size_induced_deviation_km", "model_leave_share", "model_leave_se",
                "model_n_trips"] + ([] if mean_desired_km is not None else ["mean_desired_km"])
    missing = [c for c in required if c not in points.columns]
    if missing:
        raise ValueError("%s grid points: missing column(s) %s" % (_LOG_TAG, missing))
    if points.empty:
        raise ValueError("%s no grid point to select from" % _LOG_TAG)
    table = points.reset_index(drop=True).copy()
    if mean_desired_km is not None:
        table["mean_desired_km"] = float(mean_desired_km)
    if not size_deviation_share >= 0 or not (table["mean_desired_km"] > 0).all():
        raise ValueError("%s size_deviation_share must be >= 0 and every mean desired distance > 0, got %r and %s"
                         % (_LOG_TAG, size_deviation_share, table["mean_desired_km"].tolist()))
    table["bound_km"] = float(size_deviation_share) * table["mean_desired_km"]
    table["in_bound"] = table["size_induced_deviation_km"] <= table["bound_km"] + _EPSILON
    inside = table.loc[table["in_bound"]]
    if inside.empty:
        raise ValueError("%s no grid point keeps its size-induced deviation inside its bound (%s km); the grid must "
                         "contain the strictest point, whose size-induced deviation is 0"
                         % (_LOG_TAG, table["bound_km"].round(4).tolist()))
    if srv is None:
        chosen = inside.sort_values("dist_dev_weight").iloc[0]
        return {"dist_dev_weight": float(chosen["dist_dev_weight"]), "assumption": True,
                "bound_km": float(chosen["bound_km"]), "table": table,
                "reason": "ASSUMPTION: no comparable SrV row (pooled or missing on either side); the smallest "
                          "distance weight inside the size bound is taken"}

    srv_se = floored_standard_error(srv["se"], srv["n_trips"], se_floor)
    model_se = np.array([floored_standard_error(se, n, se_floor)
                         for se, n in zip(table["model_leave_se"], table["model_n_trips"])])
    table["difference_to_srv"] = (table["model_leave_share"] - float(srv["leave_share"])).abs()
    table["standard_error_of_difference"] = np.sqrt(srv_se ** 2 + model_se ** 2)
    table["equal_to_srv"] = (table["difference_to_srv"]
                             <= equality_standard_errors * table["standard_error_of_difference"] + _EPSILON)
    inside = table.loc[table["in_bound"]]
    equal = inside.loc[inside["equal_to_srv"]]
    if len(equal):
        # Equal to the SrV share within sampling noise: the smaller size effect wins; then the
        # closer share; then the stricter (larger) weight, so the result never depends on row order.
        chosen = equal.sort_values(["size_induced_deviation_km", "difference_to_srv", "dist_dev_weight"],
                                   ascending=[True, True, False]).iloc[0]
        reason = ("%d grid point(s) inside the bound lie within %.0f standard errors of the SrV share; the one "
                  "with the smallest size-induced deviation is taken" % (len(equal), equality_standard_errors))
    else:
        chosen = inside.sort_values(["difference_to_srv", "size_induced_deviation_km", "dist_dev_weight"],
                                    ascending=[True, True, False]).iloc[0]
        reason = ("no grid point inside the bound lies within %.0f standard errors of the SrV share; the closest "
                  "one is taken" % equality_standard_errors)
    return {"dist_dev_weight": float(chosen["dist_dev_weight"]), "assumption": False,
            "bound_km": float(chosen["bound_km"]), "table": table, "reason": reason}


def select_by_coordinate_descent(evaluate: Callable[[dict], object], init: Mapping[str, float],
                                 grid: Sequence[float], select: Callable[[str, dict], dict],
                                 max_rounds: int = 10) -> dict:
    """Choose one grid value per group, one group at a time, until a round changes nothing.

    ``init`` maps every group to its start value; ``evaluate(state)`` measures a full state
    (group -> value) and is called once per distinct state (cached); ``select(group, {value:
    measurement})`` returns a dict whose ``dist_dev_weight`` is the group's new value, chosen from
    the sweep of that group over ``grid`` with every other group held at its current value.
    Returns ``weights`` (the final state), ``converged`` (False when ``max_rounds`` ended a round
    that still changed a value; logged as a warning), ``rounds``, ``n_evaluations`` and ``sweeps``
    (per group and round: ``start_state``, ``evaluated_states``, ``decision``).
    """
    grid = tuple(grid)
    groups = list(init)
    off_grid = {g: v for g, v in init.items() if v not in grid}
    if off_grid:
        raise ValueError("%s start values %s are not grid values %s" % (_LOG_TAG, off_grid, grid))
    cache: Dict[tuple, object] = {}

    def measured(state):
        key = tuple(state[g] for g in groups)
        if key not in cache:
            cache[key] = evaluate(dict(state))
        return cache[key]

    current = dict(init)
    sweeps = []
    converged = False
    rounds = 0
    for rounds in range(1, max_rounds + 1):
        changed = False
        for group in groups:
            start = dict(current)
            states = [{**start, group: value} for value in grid]
            decision = select(group, {value: measured(state) for value, state in zip(grid, states)})
            chosen = decision["dist_dev_weight"]
            if chosen not in grid:
                raise ValueError("%s selection of %s returned %r, not a grid value" % (_LOG_TAG, group, chosen))
            sweeps.append({"round": rounds, "group": group, "start_state": start, "evaluated_states": states,
                           "decision": decision})
            if chosen != current[group]:
                current[group] = chosen
                changed = True
        if not changed:
            converged = True
            break
    if not converged:
        logger.warning("%s WARNING: no convergence after %d rounds (the last round still changed a group); the "
                       "last state is reported and marked unconverged", _LOG_TAG, max_rounds)
    return {"weights": current, "converged": converged, "rounds": rounds, "n_evaluations": len(cache),
            "sweeps": sweeps}


def acceptance_verdict(baseline: Mapping, selected: Mapping, *,
                       emd_tolerance: float = EMD_REGRESSION_TOLERANCE) -> dict:
    """Pin the selection only if it keeps today's distance fit and concentration.

    ``baseline`` is today's scorer re-measured on the same inputs, ``selected`` the selection;
    each holds ``emd_by_purpose`` (W12 EMD per main purpose) and ``concentration_by_group``.
    ``ACCEPT`` when no main purpose's EMD exceeds the baseline by more than ``emd_tolerance`` (the
    #78 rule's tolerance) and no group's concentration is higher than the baseline's; otherwise
    ``REJECT``. Returns the verdict and the per-item checks.
    """
    emd_checks = {}
    for purpose in SECONDARY_MAIN_PURPOSES:
        base = float(baseline["emd_by_purpose"][purpose])
        value = float(selected["emd_by_purpose"][purpose])
        emd_checks[purpose] = {"baseline": base, "selected": value, "ok": value <= base + emd_tolerance}
    concentration_checks = {}
    for group in CALIBRATION_GROUPS:
        base = float(baseline["concentration_by_group"][group])
        value = float(selected["concentration_by_group"][group])
        concentration_checks[group] = {"baseline": base, "selected": value, "ok": value <= base + _EPSILON}
    accepted = all(c["ok"] for c in emd_checks.values()) and all(c["ok"] for c in concentration_checks.values())
    return {"verdict": "ACCEPT" if accepted else "REJECT", "emd_tolerance": emd_tolerance,
            "emd_checks": emd_checks, "concentration_checks": concentration_checks}


def all_area_reference(comparison: pd.DataFrame, srv_activity_group: str) -> Optional[dict]:
    """The comparable SrV ``all`` row of one SrV activity group as ``select_dist_dev_weight`` takes it."""
    rows = comparison.loc[(comparison[GROUP_COLUMN] == srv_activity_group) & (comparison["home_area"] == ALL_AREAS)]
    if rows.empty or not bool(rows["comparable"].iloc[0]):
        return None
    row = rows.iloc[0]
    return {"leave_share": float(row["srv_leave_share"]), "se": float(row["srv_leave_se"]),
            "n_trips": float(row["srv_n_trips"])}
