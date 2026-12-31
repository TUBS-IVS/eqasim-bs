"""Assign the sampled model stock to final age bands before drawing engines."""

import logging

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.data.kba.hsn_tsn import canonical_brand
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.synthesis.locations.university_assignment import controlled_round
from braunschweig.synthesis.vehicles.fleet_sampling_de import scale_joint
from braunschweig.synthesis.vehicles.registered_proportions import limit_shares

logger = logging.getLogger(__name__)

#: Share of an age band without registered cars of a series. It lets the table of :func:`_by_registered_cars` meet all counts,
#: and keeps a car there only where no other series has registered cars of this age.
NOT_REGISTERED = 1e-6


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
    problem = dict(c=cost.ravel(), A_eq=constraints, b_eq=margins,
                   bounds=np.column_stack((np.zeros(cost.size), capacity.ravel())), method="highs")
    result = linprog(**problem)
    if not result.success:
        # Keeping everything is feasible, so there is a solution. The presolver of the locked HiGHS version rarely misses it.
        logger.warning("[fleet_transport] solver stopped for %d cars (%s), solving again without the presolver",
                       len(current), result.message)
        result = linprog(**problem, options={"presolve": False})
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


def _fill(names, series, band, table):
    """New series per car from the cars per series (rows, ``names``) and age (columns). A car keeps its own where they allow it.

    ``series`` and ``band`` are the row and the column of every car, ``series`` is -1 for a car of a series without a row.
    """
    own, present = series >= 0, np.zeros_like(table)
    np.add.at(present, (series[own], band[own]), 1)
    keep = np.minimum(table, present)
    number = pd.Series(band).groupby([series, band]).cumcount().to_numpy()
    free = np.flatnonzero(~own | (number >= keep[series, band]))
    result = names[series]
    result[free[np.argsort(band[free], kind="stable")]] = np.repeat(np.tile(names, table.shape[1]), (table - keep).T.ravel())
    return result


def _of_marques(age, series, candidates, registered, rng):
    """New series per car among ``candidates``, by their registered cars of the same age (#910).

    Every age needs a candidate with registered cars. The counts are rounded at random without bias.
    """
    bands, band, slots = np.unique(age, return_inverse=True, return_counts=True)
    cars = registered[candidates][:, bands]
    table = controlled_round(pd.DataFrame(cars / cars.sum(axis=0) * slots), rng).to_numpy()
    row = np.full(len(registered), -1)
    row[candidates] = np.arange(len(candidates))
    return _fill(candidates, row[series], band, table)


def _by_registered_cars(age, series, registered, max_ratio, rng):
    """New series per car, so that every series has the ages of its registered cars (ADR-0300).

    ``registered`` holds the cars of every series (rows) per age band. They are scaled to the number of cars per series and
    per age (iterative proportional fitting). No series gets more than ``max_ratio`` times the cars of an age that its
    registered ages give it: others with cars of this age take the rest, so the number of cars of a series can change. If all
    of them together may not have enough, they all get the same multiple. The counts are rounded at random without bias.
    A car keeps its series where they allow it.

    Also returns the number of cars at the ages where the multiple rises above ``max_ratio``, and the highest multiple.
    """
    names, series, sizes = np.unique(series, return_inverse=True, return_counts=True)
    bands, band, slots = np.unique(age, return_inverse=True, return_counts=True)
    own = registered[names][:, bands] * (sizes / registered[names].sum(axis=1))[:, None]
    known = own.any(axis=0)
    ratio = np.maximum(max_ratio, slots[known] / own[:, known].sum(axis=0))
    raised = int(slots[known][ratio > max_ratio * (1 + 1e-9)].sum()), float(ratio.max(initial=max_ratio))
    if len(names) < 2:
        return names[series], *raised
    table = scale_joint(np.maximum(own, NOT_REGISTERED * sizes[:, None]), sizes, slots, 5000, 1e-6)
    table[:, known] = limit_shares(table[:, known].T, own[:, known].T, ratio[:, None]).T
    table = controlled_round(pd.DataFrame(table), rng).to_numpy()
    return _fill(names, series, band, table), *raised


def match_models(cars, targets, lookup, seed, *, report=None):
    """Match the model series of the cars to their ages. Leave weak pools fixed.

    Without a limit in ``targets`` as few model records as possible change places, only to avoid ages without a type of the
    series, and each district keeps its number of cars per series. With one the series take the ages of their registered cars
    in the region. The series are drawn from national counts, so they say nothing about a district.

    The optional column ``marque_group`` holds the marques a car may have, joined with ``|`` and written like ``brand`` (#910).
    With or without a limit, such cars of a segment and drive type get the series of these marques in proportion to their
    registered cars of the same age. They are company cars, so they are young, and the numbers per series of a draw that knows
    no age cannot hold among them. At an age without registered cars of these marques a car is matched like the ones without a
    value. The report then has ``marque_groups``: the cars with a value, how many of them moved and how many had to be matched
    ``to_all_marques``. ``to_all_marques_for_their_age`` are those of them whose marques have series in ``cars`` for the segment
    and drive type; the marques of the others have none at any age. ``to_other_series`` and ``limit_raised`` leave out the cars
    that get a series of their marques.
    """
    if cars.empty:
        if report is not None:
            report.update(cars=0, exact=0, weak_or_other=0, conflicts=0, moved=0, unresolved=0, supported=0)
        return cars
    age = pd.Categorical(cars.age_band, categories=AGE_BAND_LABELS).codes.astype(int)
    if (age < 0).any() or cars.kreis_ags5.isna().any() or not cars.vehicle_id.is_unique:
        raise ValueError("Model/age matching requires known ages, districts and unique vehicle IDs")
    families = ["brand", "model", "segment", "powertrain"]
    masks, series = np.zeros((2, len(cars)), dtype=int)
    registered, a_car_of, kinds = [], [], []
    exact = 0
    for (brand, model, segment, drive), rows in sorted(cars.groupby(families, observed=True).indices.items()):
        fuels = [fuel for fuel, name in FUEL_STRING_TO_POWERTRAIN.items() if name == drive]
        if not fuels:
            continue
        pool, tier = lookup._strict_pool(canonical_brand(brand), model, drive, fuels, segment)
        if tier == "exact":
            exact += len(rows)
            series[rows] = len(registered)
            registered.append(targets.registered_ages(pool))
            a_car_of.append(rows[0])
            kinds.append((segment, drive, brand))
            masks[rows] = sum(1 << i for i in np.flatnonzero(registered[-1]))
    registered, a_car_of = np.array(registered), np.array(a_car_of)

    # Break ties independently of frame order and the engine RNG.
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316,)))
    order = np.empty(len(cars), dtype=int)
    order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(len(cars))
    donor = np.arange(len(cars))
    limited, to_other_series, raised, highest = targets.max_ratio is not None, 0, 0, targets.max_ratio
    pools = ["segment", "powertrain"] if limited else ["kreis_ags5", "segment", "powertrain"]
    grouped = cars.marque_group.notna().to_numpy() if "marque_group" in cars else np.zeros(len(cars), dtype=bool)
    of_marques, with_candidates = np.zeros((2, len(cars)), dtype=bool)
    if grouped.any():
        # A generator of its own, so that these cars take no random numbers from the pools below. Sorted, so that the order of
        # the rows does not decide which pool takes the first ones.
        rng_of_marques = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316, 1)))
        families = ["segment", "powertrain", "marque_group"]
        for (segment, drive, marques), rows in sorted(cars.groupby(families, observed=True).indices.items()):
            rows = rows[masks[rows] != 0]
            if not len(rows):
                continue
            # Brand and marques are both first words of KBA series. The names of the type catalogue differ (Skoda for SKODA).
            candidates = np.array([i for i, kind in enumerate(kinds)
                                   if kind[:2] == (segment, drive) and kind[2] in marques.split("|")], dtype=int)
            with_candidates[rows] = len(candidates) > 0
            rows = rows[registered[candidates][:, age[rows]].any(axis=0)]
            if not len(rows):
                continue
            rows = rows[np.argsort(order[rows])]
            new = _of_marques(age[rows], series[rows], candidates, registered, rng_of_marques)
            moving = new != series[rows]
            donor[rows[moving]] = a_car_of[new[moving]]
            of_marques[rows] = True
    for rows in cars.groupby(pools, observed=True).indices.values():
        rows = rows[(masks[rows] != 0) & ~of_marques[rows]]
        if not len(rows):
            continue
        rows = rows[np.argsort(order[rows])]
        if limited:
            new, cars_above, multiple = _by_registered_cars(age[rows], series[rows], registered, targets.max_ratio, rng)
            raised, highest = raised + cars_above, max(highest, multiple)
            moving = new != series[rows]
            donor[rows[moving]] = a_car_of[new[moving]]
            more = np.bincount(new, minlength=len(registered)) - np.bincount(series[rows], minlength=len(registered))
            to_other_series += int(np.maximum(more, 0).sum())
            continue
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
        if limited:
            report.update(to_other_series=to_other_series, limit_raised=dict(cars=raised, highest=highest))
    if grouped.any():
        matched = grouped & (masks != 0)
        to_all = matched & ~of_marques
        of_groups = dict(cars=int(grouped.sum()), moved=int((donor != np.arange(len(cars)))[grouped].sum()),
                         to_all_marques=int(to_all.sum()), to_all_marques_for_their_age=int((to_all & with_candidates).sum()))
        if report is not None:
            report["marque_groups"] = of_groups
        log_fallback_rate(logger, "fleet_model_age.marque_groups", of_groups["to_all_marques"], matched.sum(),
                          what=f"cars with a marque group matched to series of all marques, "
                               f"{of_groups['to_all_marques_for_their_age']} because the series of its marques have no registered "
                               f"cars of their age, the others because it has no series for segment and drive type. "
                               f"Without a type of their series and left as they are: {(grouped & ~matched).sum()}")
    emit = logger.warning if unsupported.sum() > len(cars) / 2 else logger.info
    emit("[fleet_model_age] total=%d exact=%d weak_or_other=%d conflicts=%d moved=%d (%.1f%%) "
         "unresolved=%d (%.1f%% of exact) supported=%d (%.1f%%)", len(cars), exact,
         len(cars) - exact, initial, moved, 100 * moved / len(cars), unresolved,
         100 * unresolved / max(1, exact), exact - unresolved, 100 * (exact - unresolved) / len(cars))
    if limited:
        emit = logger.warning if raised > 0.05 * len(cars) else logger.info
        emit("[fleet_model_age] the limit gives %d cars (%.2f%%) to other series than the draw. It had to rise for %d cars "
             "(%.2f%%), to %.1f at most: all series together have too few registered cars of their age", to_other_series,
             100 * to_other_series / len(cars), raised, 100 * raised / len(cars), highest)
    result = cars.copy()
    for col in ("brand", "model"):
        if col in cars:
            result[col] = cars[col].array.take(donor)
    if not limited:
        # They tell how a car got its segment and drive type, so they stay with the car if only its series changes.
        exchanged = np.where(of_marques, np.arange(len(cars)), donor)
        for col in ("brand_source", "powertrain_feasibility"):
            if col in cars:
                result[col] = cars[col].array.take(exchanged)
    return result
