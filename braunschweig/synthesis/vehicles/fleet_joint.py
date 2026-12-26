"""Fit dated engine, age and Euro combinations to the realised household controls."""

from bisect import bisect_right
from collections import defaultdict
from functools import cache
import logging

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from braunschweig.data.kba import hsn_tsn
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.synthesis.vehicles import age_assignment, emission_evidence
from braunschweig.synthesis.vehicles.emission_variants import dated_variants, preserves_dates
from braunschweig.synthesis.vehicles.fleet_sampling_de import AGE_BAND_MIDPOINT_YEARS
from braunschweig.synthesis.vehicles.power import vehicle_power_rng
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, supports

LOG = logging.getLogger(__name__)


def _candidates(family, segment_ages, lookup, evidence):
    """Keep the age-specific stock prior within each admissible combination.

    ``segment_ages`` holds the share of each age band in the cars of the segment and drive type. With a limit in the targets no
    car takes an age that is too rare among the registered cars of its series, compared with these shares (ADR-0300).
    """
    brand, model, segment, drive, fuel, period, listed = family
    fuels = [name for name, value in FUEL_STRING_TO_POWERTRAIN.items() if value == drive]
    pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(brand), model, drive, fuels, segment)
    if tier != "exact":
        raise ValueError(f"Lost exact engine family for {brand} {model} ({drive})")
    targets, choices = evidence.targets, defaultdict(list)
    registered = targets.registered_ages(pool)
    for band, share in segment_ages.items():
        if not targets.common_enough(registered[AGE_BAND_LABELS.index(band)], share * registered.sum()):
            continue
        for j, match, weight, source in dated_variants(pool, band, evidence):
            if match.fuel != fuel or not preserves_dates(period, listed, match, source):
                continue
            record = hsn_tsn._record_at(pool, j, row_fuel=True)
            for label in match.move_groups:
                choices[band, bisect_right(CUTS_KW, record.power_kw), label].append(
                    (record, match, weight, source))
    return {combination: options for combination, options in choices.items()
            if targets.common_enough(sum(option[2] for option in options))}


def _plan(existing, alternatives):
    """Retain a feasible original inventory and minimise conflicts, then touched cars.

    A column consumes one family, one age and power class slot, and one Euro
    label. Only retained rows can be incompatible. Unlike two-way transport
    these three sets of equalities do not guarantee integral solutions.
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
    # The locked HiGHS presolver can report an infeasible problem even
    # when keeping all the original rows satisfies every equality.
    result = milp(costs, integrality=1, bounds=Bounds(0, bounds),
                  constraints=LinearConstraint(matrix, totals, totals),
                  options={"presolve": False, "mip_rel_gap": 0.0})
    if not result.success:
        raise RuntimeError(f"Household fleet assignment failed: {result.message}")
    plan = np.rint(result.x).astype(int)
    if (plan < 0).any() or (plan > bounds).any() or not np.array_equal(matrix @ plan, totals):
        raise RuntimeError("Household fleet assignment violated the calibrated counts")
    return counts - plan[:len(counts)], plan[len(counts):]


def _moves(rows, observations, candidates):
    """Map the grouped solution back to the original vehicles in seeded order."""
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
    removed, added = _plan(existing, alternatives)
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
    ages = cars.groupby(["segment", "powertrain"], observed=True).age_band.value_counts(normalize=True)
    cells = [c for c in ("raumtyp", "holder_type") if c in cars]
    cell = cars.groupby(cells, dropna=False).ngroup() if cells else np.zeros(len(cars), dtype=int)
    names = cars[["brand", "model", "segment", "powertrain"]].itertuples(index=False, name=None)
    families = [(*name, m.fuel, m.period, listed) for name, m, listed in
                zip(names, matches, cars.power_source.str.endswith("_adac"))]
    classes = np.searchsorted(CUTS_KW, cars.engine_power_kw, side="right")
    observations = list(zip(families, cell, cars.age_band, classes, labels, conflicts))

    @cache
    def candidates(family):
        return _candidates(family, ages[family[2], family[3]].reindex(bands).dropna(), lookup, evidence)

    order = np.empty(len(cars), dtype=int)
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316, 5)))
    order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(len(cars))
    selected = labels.copy()
    donor = np.arange(len(cars))
    changed, updates = [], []
    for rows in cars.groupby(age_assignment.STOCK, observed=True, sort=False).indices.values():
        if not conflicts[rows].any():
            continue
        rows = rows[eligible[rows]]
        rows = rows[np.argsort(order[rows])]
        for i, destination in _moves(rows, observations, candidates):
            band, _, label = destination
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
