"""Assign the sampled model stock to final age bands before drawing engines."""

import logging

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.data.kba.hsn_tsn import canonical_brand

logger = logging.getLogger(__name__)


def _assign(age, masks):
    """Minimise unsupported matches, then moves, with fixed age and model margins."""
    if len(age) < 2 or np.all(masks & (1 << age)) or np.all(age == age[0]):
        return age
    bands = np.arange(len(AGE_BAND_LABELS))
    # Aggregate interchangeable donors by current age and supported age bands.
    groups, inverse, counts = np.unique(
        np.column_stack((age, masks)), axis=0, return_inverse=True, return_counts=True)
    valid = (groups[:, 1, None] & (1 << bands)) != 0
    move = groups[:, 0, None] != bands
    # A model without a feasible destination stays put. Never move a conflict.
    capacity = np.where(valid | ~move, counts[:, None], 0)
    cost = (~valid) * (len(age) + 1) + move
    margins = np.r_[counts, np.bincount(age, minlength=len(bands))]
    constraints = np.vstack((np.repeat(np.eye(len(groups)), len(bands), axis=1),
                             np.tile(np.eye(len(bands)), len(groups))))
    result = linprog(cost.ravel(), A_eq=constraints, b_eq=margins,
                     bounds=np.column_stack((np.zeros(cost.size), capacity.ravel())), method="highs")
    if not result.success:
        raise RuntimeError(f"Model/age transport failed: {result.message}")
    # Transportation with integer margins has integral basic solutions.
    plan = np.rint(result.x).astype(int)
    if (np.any(plan < 0) or np.any(plan > capacity.ravel())
            or not np.array_equal(constraints @ plan, margins)):
        raise RuntimeError("Model/age transport violated stock or age constraints")
    destination = np.empty_like(age)
    destination[np.argsort(inverse, kind="stable")] = np.repeat(np.tile(bands, len(groups)), plan)
    return destination


def match_models(cars, targets, lookup, seed):
    """Exchange model records within district, segment and drive. Leave weak pools fixed."""
    if cars.empty:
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
