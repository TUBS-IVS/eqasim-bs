"""Fit dated engine, age and Euro combinations to the realised household controls."""

from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cache
import logging

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix, vstack

from braunschweig.data.kba import hsn_tsn
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.synthesis.vehicles import age_assignment, emission_evidence
from braunschweig.synthesis.vehicles.emission_variants import dated_variants, preserves_dates
from braunschweig.synthesis.vehicles.fleet_sampling_de import AGE_BAND_MIDPOINT_YEARS
from braunschweig.synthesis.vehicles.power import vehicle_power_rng
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, supports

LOG = logging.getLogger(__name__)


def _pool(series, lookup):
    """The vehicle types of a series, given by brand, model, segment and drive type."""
    brand, model, segment, drive = series
    fuels = [name for name, value in FUEL_STRING_TO_POWERTRAIN.items() if value == drive]
    pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(brand), model, drive, fuels, segment)
    if tier != "exact":
        raise ValueError(f"Lost exact engine family for {brand} {model} ({drive})")
    return pool


def _candidates(family, bands, lookup, evidence):
    """Keep the age-specific stock prior within each admissible combination."""
    *series, fuel, period, listed = family
    pool, choices = _pool(series, lookup), defaultdict(list)
    for band in bands:
        for j, match, weight, source in dated_variants(pool, band, evidence):
            if match.fuel != fuel or not preserves_dates(period, listed, match, source):
                continue
            record = hsn_tsn._record_at(pool, j, row_fuel=True)
            for label in match.move_groups:
                choices[band, bisect_right(CUTS_KW, record.power_kw), label].append(
                    (record, match, weight, source))
    return {combination: options for combination, options in choices.items()
            if evidence.targets.common_enough(sum(option[2] for option in options))}


def _plan(existing, alternatives, limits=None):
    """Retain a feasible original inventory and minimise conflicts, then touched cars.

    A column consumes one family, one age and power class slot, and one Euro
    label. Only retained rows can be incompatible. Unlike two-way transport
    these three sets of equalities do not guarantee integral solutions.
    ``limits`` holds a matrix with one row per limited group of columns, and the most cars of each group.
    """
    retained = np.array([key[:3] for key in existing])
    triples = np.vstack((retained, alternatives))
    offsets = np.r_[0, np.cumsum(retained.max(axis=0)[:2] + 1)]
    columns = np.repeat(np.arange(len(triples)), 3)
    matrix = coo_matrix((np.ones(len(columns)), ((triples + offsets).ravel(), columns)))
    counts = np.array([len(rows) for rows in existing.values()])
    totals = matrix @ np.r_[counts, np.zeros(len(alternatives))]
    penalty = counts.sum() + 1
    costs = np.r_[[penalty * int(key[3]) for key in existing], np.ones(len(alternatives))]
    bounds = np.r_[counts, np.full(len(alternatives), np.inf)]
    rows, least, most = matrix, totals, totals
    if limits is not None:
        rows = vstack([matrix, limits[0]])
        least, most = np.r_[totals, np.zeros(len(limits[1]))], np.r_[totals, limits[1]]
    # The locked HiGHS presolver can report an infeasible problem even
    # when keeping all the original rows satisfies every equality.
    result = milp(costs, integrality=1, bounds=Bounds(0, bounds),
                  constraints=LinearConstraint(rows, least, most),
                  options={"presolve": False, "mip_rel_gap": 0.0})
    if not result.success:
        raise RuntimeError(f"Household fleet assignment failed: {result.message}")
    plan = np.rint(result.x).astype(int)
    cars = rows @ plan
    if (plan < 0).any() or (plan > bounds).any() or (cars < least).any() or (cars > most).any():
        raise RuntimeError("Household fleet assignment violated the calibrated counts")
    return counts - plan[:len(counts)], plan[len(counts):]


def _limits(existing, alternatives, families, slots, room):
    """The columns of each series at each age it can move to, and the most cars they may hold together (ADR-0300)."""
    series, ages = [family[:4] for family, _ in families], [band for _, band, _ in slots]
    places = [(series[h], ages[s]) for h, s, *_ in (*existing, *alternatives)]
    limited = {place: row for row, place in enumerate(dict.fromkeys(places[len(existing):]))}
    columns = [column for column, place in enumerate(places) if place in limited]
    matrix = coo_matrix((np.ones(len(columns)), ([limited[places[column]] for column in columns], columns)),
                        shape=(len(limited), len(places)))
    present = matrix @ np.r_[[len(cars) for cars in existing.values()], np.zeros(len(alternatives))]
    return matrix, present + [room(*place) for place in limited]


def _moves(rows, observations, candidates, room=None):
    """Map the grouped solution back to the original vehicles in seeded order.

    ``room`` gives the number of cars that a series may still get at an age. ``None``: any number.
    """
    existing = defaultdict(list)
    families, slots, labels = {}, {}, {}
    for i in rows:
        family, cell, band, power, label, conflict = observations[i]
        h = families.setdefault((family, cell), len(families))
        s = slots.setdefault((cell, band, power), len(slots))
        g = labels.setdefault(label, len(labels))
        existing[h, s, g, conflict].append(i)
    alternatives = []
    destinations = []
    for (family, cell), h in families.items():
        for band, power, label in candidates(family):
            s = slots.get((cell, band, power))
            if s is not None and label in labels:
                alternatives.append((h, s, labels[label]))
                destinations.append((band, power, label))
    if not alternatives:
        return
    limits = None if room is None else _limits(existing, alternatives, families, slots, room)
    removed, added = _plan(existing, alternatives, limits)
    free = defaultdict(list)
    for (h, _, _, _), indices, count in zip(existing, existing.values(), removed):
        free[h].extend(indices[:count])
    for (h, _, _), destination, count in zip(alternatives, destinations, added):
        for _ in range(count):
            yield free[h].pop(), destination


def assign(cars, matches, evidence, lookup, seed):
    """Reassign covered conventional cars in place before the final B29 audit."""
    labels = emission_evidence.labels(cars).to_numpy()
    covered = cars.powertrain.isin(DRIVES).to_numpy() & np.array([bool(m.groups) for m in matches])
    conflicts = covered & np.array([not supports(m.groups, label) for m, label in zip(matches, labels)])
    before = int(conflicts.sum())
    summary = dict(conflicts_before=before, conflicts_after=before, changed=0, age_changes=0,
                   power_changes=0, label_changes=0)
    if not before:
        return summary
    eligible = covered.copy()
    if "euro6_substage" in cars and (labels != cars.euro_class.to_numpy()).any():
        eligible &= labels != "euro6"
    bands = sorted(set(cars.age_band[eligible]))
    cells = [c for c in ("raumtyp", "holder_type") if c in cars]
    cell = cars.groupby(cells, dropna=False).ngroup() if cells else np.zeros(len(cars), dtype=int)
    names = list(cars[["brand", "model", "segment", "powertrain"]].itertuples(index=False, name=None))
    families = [(*name, m.fuel, m.period, listed) for name, m, listed in
                zip(names, matches, cars.power_source.str.endswith("_adac"))]
    classes = np.searchsorted(CUTS_KW, cars.engine_power_kw, side="right")
    observations = list(zip(families, cell, cars.age_band, classes, labels, conflicts))

    @cache
    def candidates(family):
        return _candidates(family, bands, lookup, evidence)

    targets, of_series, at_age = evidence.targets, Counter(names), Counter(zip(names, cars.age_band))
    at_first = at_age.copy()

    @cache
    def most(series, band):
        """The cars that a limit allows a series at an age, by its registered cars. The cars it has there may always stay."""
        registered = targets.registered_ages(_pool(series, lookup))
        share = registered[AGE_BAND_LABELS.index(band)] / registered.sum()
        return max(at_first[series, band], int(targets.max_ratio * share * of_series[series] + 1e-9))

    def room(series, band):
        return most(series, band) - at_age[series, band]

    order = np.empty(len(cars), dtype=int)
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316, 5)))
    order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(len(cars))
    selected = labels.copy()
    donor = np.arange(len(cars))
    changed, updates = [], []
    stocks = list(cars.groupby(age_assignment.STOCK, observed=True).indices.values())
    # All stocks of the region share the places under a limit. In a fixed order the same district would always choose first.
    for stock in rng.permutation(len(stocks)):
        rows = stocks[stock]
        if not conflicts[rows].any():
            continue
        rows = rows[eligible[rows]]
        rows = rows[np.argsort(order[rows])]
        for i, destination in _moves(rows, observations, candidates, None if targets.max_ratio is None else room):
            band, _, label = destination
            at_age[names[i], cars.age_band.iat[i]] -= 1
            at_age[names[i], band] += 1
            options = candidates(families[i])[destination]
            # The first three draws belong to prior engine and Euro choices.
            vehicle_rng = vehicle_power_rng(seed, cars.household_id.iat[i], cars.vehicle_id.iat[i])
            cdf = np.cumsum([opt[2] for opt in options])
            j = np.searchsorted(cdf, vehicle_rng.random(4)[3] * cdf[-1], side="right")
            record, match, _, source = options[j]
            if record.fuel_detail != cars.fuel_detail.iat[i] or label not in match.move_groups:
                raise RuntimeError("Invalid catalogue destination in household fleet assignment")
            matches[i] = match
            summary["age_changes"] += int(band != cars.age_band.iat[i])
            summary["power_changes"] += int(record.power_kw != cars.engine_power_kw.iat[i])
            summary["label_changes"] += int(label != labels[i])
            summary["conflicts_after"] -= int(conflicts[i])
            changed.append(i)
            power_source = f"joint_class_{source}"
            if (band == cars.age_band.iat[i] and record.power_kw == cars.engine_power_kw.iat[i]
                    and record.hsn == cars.hsn.iat[i] and record.tsn == cars.tsn.iat[i]):
                power_source = cars.power_source.iat[i]
            updates.append(dict(record.as_columns(), age_band=band, age=AGE_BAND_MIDPOINT_YEARS[band],
                                power_source=power_source))
            selected[i] = label
        moving = rows[labels[rows] != selected[rows]]
        recipients = moving[np.argsort(selected[moving], kind="stable")]
        donor[recipients] = moving[np.argsort(labels[moving], kind="stable")]
    if not np.array_equal(labels[donor], selected):
        raise RuntimeError("Household fleet assignment changed stock Euro counts")
    if changed:
        packet = ["euro_class", *age_assignment.TYPE]
        if "euro6_substage" in cars:
            packet.append("euro6_substage")
        for col in packet:
            cars.iloc[changed, cars.columns.get_loc(col)] = cars[col].array.take(donor[changed])
        frame = pd.DataFrame.from_records(updates)
        for col in frame:
            cars.iloc[changed, cars.columns.get_loc(col)] = frame[col].to_numpy()
    summary["changed"] = len(changed)
    LOG.info("[fleet_joint] %s", summary)
    return summary
