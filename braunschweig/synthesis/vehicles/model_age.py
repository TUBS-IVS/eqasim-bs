"""Assign the sampled model stock to final age bands before drawing engines."""

import logging

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.data.kba.hsn_tsn import canonical_brand

logger = logging.getLogger(__name__)


def _assign(current, masks, n_categories=len(AGE_BAND_LABELS), *, preferred=None):
    """Minimise conflicts, then optional variant changes, then category moves."""
    existing = masks if preferred is None else preferred
    if len(current) < 2 or np.all(existing & (1 << current)) or np.all(current == current[0]):
        return current
    labels = np.arange(n_categories)
    # Aggregate interchangeable donors by current and supported categories.
    columns = (current, masks) if preferred is None else (current, masks, preferred)
    groups, inverse, counts = np.unique(
        np.column_stack(columns), axis=0, return_inverse=True, return_counts=True)
    valid = (groups[:, 1, None] & (1 << labels)) != 0
    move = groups[:, 0, None] != labels
    # Always allow identity. Never move a conflict to another unsupported label.
    capacity = np.where(valid | ~move, counts[:, None], 0)
    # One unit at a higher priority outweighs the entire lower-priority sum.
    scale = len(current) + 1
    cost = (~valid).astype(np.int64)
    if preferred is not None:
        replace = valid & ((groups[:, 2, None] & (1 << labels)) == 0)
        cost = cost * scale + replace
    cost = cost * scale + move
    margins = np.r_[counts, np.bincount(current, minlength=n_categories)]
    constraints = np.vstack((np.repeat(np.eye(len(groups)), n_categories, axis=1),
                             np.tile(np.eye(n_categories), len(groups))))
    result = linprog(cost.ravel(), A_eq=constraints, b_eq=margins,
                     bounds=np.column_stack((np.zeros(cost.size), capacity.ravel())), method="highs")
    if not result.success:
        raise RuntimeError(f"Fleet transport failed: {result.message}")
    # Transportation with integer margins has integral basic solutions.
    plan = np.rint(result.x).astype(int)
    if (np.any(plan < 0) or np.any(plan > capacity.ravel())
            or not np.array_equal(constraints @ plan, margins)):
        raise RuntimeError("Fleet transport violated stock or category constraints")
    destination = np.empty_like(current)
    destination[np.argsort(inverse, kind="stable")] = np.repeat(np.tile(labels, len(groups)), plan)
    return destination


def match_models(cars, targets, lookup, seed, *, report=None):
    """Exchange model records within district, segment and drive. Leave weak pools fixed."""
    if cars.empty:
        if report is not None:
            report.update(cars=0, exact=0, weak_or_other=0, conflicts=0, moved=0, unresolved=0, supported=0)
        return cars
    age = pd.Categorical(cars.age_band, categories=AGE_BAND_LABELS).codes.astype(int)
    if (age < 0).any() or cars.kreis_ags5.isna().any() or not cars.vehicle_id.is_unique:
        raise ValueError("Model/age matching requires known ages, districts and unique vehicle IDs")
    families = ["brand", "model", "segment", "powertrain"]
    masks = np.zeros(len(cars), dtype=int)
    exact = 0
    for (brand, model, segment, drive), rows in cars.groupby(
            families, observed=True, sort=False).indices.items():
        fuels = [fuel for fuel, name in FUEL_STRING_TO_POWERTRAIN.items() if name == drive]
        if not fuels:
            continue
        pool, tier = lookup._strict_pool(canonical_brand(brand), model, drive, fuels, segment)
        if tier == "exact":
            exact += len(rows)
            masks[rows] = sum(1 << i for i, band in enumerate(AGE_BAND_LABELS)
                              if targets.prior(pool, band)[0] is not None)

    # Break ties independently of frame order and the engine RNG.
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316,)))
    order = np.empty(len(cars), dtype=int)
    order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(len(cars))
    donor = np.arange(len(cars))
    for rows in cars.groupby(["kreis_ags5", "segment", "powertrain"], observed=True).indices.values():
        rows = rows[masks[rows] != 0]
        rows = rows[np.argsort(order[rows])]
        destination = _assign(age[rows], masks[rows])
        moving = destination != age[rows]
        if moving.any():
            models = rows[moving]
            slots = models[np.argsort(age[models], kind="stable")]
            donor[slots] = models[np.argsort(destination[moving], kind="stable")]

    moved = int((donor != np.arange(len(cars))).sum())
    unsupported = (masks[donor] & (1 << age)) == 0
    unresolved = int(unsupported.sum()) - (len(cars) - exact)
    initial = int(((masks & (1 << age)) == 0).sum()) - (len(cars) - exact)
    if report is not None:
        report.update(cars=len(cars), exact=exact, weak_or_other=len(cars) - exact,
                      conflicts=initial, moved=moved, unresolved=unresolved, supported=exact - unresolved)
    emit = logger.warning if unsupported.sum() > len(cars) / 2 else logger.info
    emit("[fleet_model_age] total=%d exact=%d weak_or_other=%d conflicts=%d moved=%d (%.1f%%) "
         "unresolved=%d (%.1f%% of exact) supported=%d (%.1f%%)", len(cars), exact,
         len(cars) - exact, initial, moved, 100 * moved / len(cars), unresolved,
         100 * unresolved / max(1, exact), exact - unresolved, 100 * (exact - unresolved) / len(cars))
    result = cars.copy()
    for col in ("brand", "model", "brand_source", "powertrain_feasibility"):
        if col in cars:
            result[col] = cars[col].array.take(donor)
    return result
