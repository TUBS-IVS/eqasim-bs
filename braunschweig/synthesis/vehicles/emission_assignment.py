"""Reconcile KBA emission groups with the realised household Euro margins."""

from collections import Counter
import logging

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles import age_assignment, hbefa
from braunschweig.synthesis.vehicles.model_age import _assign
from braunschweig.synthesis.vehicles.variant_power import DRIVES

logger = logging.getLogger(__name__)
HEADLINES = ft.EURO_CLASS_LABELS + (hbefa.ELECTRIC_EURO,)
SUBSTAGES = ft.EURO6_SUBSTAGE_LABELS
EURO6 = HEADLINES.index("euro6")
# Use one bit per effective group, with the three substage bits above the headlines.
GROUPS = HEADLINES + SUBSTAGES


def _group_bits(cars, allowed):
    """Encode each distinct tuple once, without inferring any headline support."""
    if len(allowed) != len(cars) or any(not isinstance(groups, tuple) for groups in allowed):
        raise ValueError("Expected one allowed group tuple per car")
    masks = {}
    for groups in set(allowed):
        if set(groups).difference(("euro3", "euro4", "euro5", "euro6", *SUBSTAGES)):
            raise ValueError(f"Unknown technical emission group in {groups}")
        masks[groups] = sum(1 << GROUPS.index(group) for group in set(groups))
    return np.fromiter(map(masks.__getitem__, allowed), dtype=int, count=len(cars))


def _support(cars, allowed, move_groups):
    """Check dated destinations against explicit evidence before adding headline bits."""
    full = _group_bits(cars, allowed)
    dated = None
    if move_groups is not None:
        dated = _group_bits(cars, move_groups)
        if (dated & ~full).any():
            raise ValueError("Move groups must be a subset of each car's allowed groups")
    sub = full >> len(HEADLINES)
    head = full & ((1 << len(HEADLINES)) - 1)
    head[sub != 0] |= 1 << EURO6
    # A missing substage can only be checked at headline resolution. A
    # detailed packet still checks its individual substage bit below.
    full |= head
    return full, head, sub, dated


def _exchange(rows, donor, labels, masks, n_categories):
    """Permute only changed packets, matching each destination to a donor of that class."""
    current = labels[donor[rows]]
    destination = _assign(current, masks[rows], n_categories)
    moving = destination != current
    if moving.any():
        changed = rows[moving]
        recipients = changed[np.argsort(destination[moving], kind="stable")]
        sources = changed[np.argsort(current[moving], kind="stable")]
        donor[recipients] = donor[sources]


def _cross_age(cars, stocks, donor, group, full, dated, report):
    """Exchange effective labels, scoring both arms against the same B29 evidence."""
    current = group[donor]
    covered = cars.powertrain.isin(DRIVES).to_numpy() & (full != 0)
    credit = full & (1 << current)
    before = covered & (credit == 0)
    # A generic Euro 6 is an unknown substage in a detailed inventory.
    detailed = (current >= len(HEADLINES)).any()
    frozen = covered & (current == EURO6) & detailed
    eligible = covered & ~frozen
    destinations = dated | credit
    for rows in stocks:
        rows = rows[eligible[rows]]
        conflicts = rows[before[rows]]
        if not len(conflicts):
            continue
        available = np.bitwise_or.reduce(1 << current[rows])
        if not (dated[conflicts] & available).any():
            continue
        _exchange(rows, donor, group, destinations, len(GROUPS))
        if not np.array_equal(np.bincount(current[rows]), np.bincount(group[donor[rows]])):
            raise RuntimeError("Cross-age exchange changed effective Euro counts within a stock")

    final = group[donor]
    moved = current != final
    final_bits = 1 << final
    after = covered & ((full & final_bits) == 0)
    if (after & ~before).any():
        raise RuntimeError("Cross-age exchange introduced a B29 conflict")
    if (moved & (~eligible | ((dated & final_bits) == 0))).any():
        raise RuntimeError("Cross-age exchange used an ineligible car or undated destination")

    if report is not None:
        credited = covered & (credit != 0)
        changes = Counter(zip(cars.age_band.to_numpy()[moved], cars.powertrain.to_numpy()[moved],
                              current[moved], final[moved]))
        report.update(
            cars=len(cars), covered=np.count_nonzero(covered),
            credited=np.count_nonzero(credited),
            credited_only=np.count_nonzero(credited & ((credit & dated) == 0)),
            conflicts_before=np.count_nonzero(before), conflicts_after=np.count_nonzero(after),
            blocked=np.count_nonzero(before & (dated == 0)), moved=np.count_nonzero(moved),
            frozen_generic_euro6=np.count_nonzero(frozen),
            changes=[dict(age_band=band, powertrain=drive, from_group=GROUPS[source],
                          to_group=GROUPS[target], cars=count)
                     for (band, drive, source, target), count in sorted(changes.items())],
        )


def _allocate(cars, age, head, sub, allowed, seed, move_groups, report, first_pass):
    """Reconcile headlines and substages before any dated cross-age exchange."""
    n = len(cars)
    full, head_masks, sub_masks, dated = _support(cars, allowed, move_groups)
    if full[head == HEADLINES.index(hbefa.ELECTRIC_EURO)].any():
        raise ValueError("Electric cars cannot have combustion evidence")
    group = np.where(sub < len(SUBSTAGES), len(HEADLINES) + sub, head)
    packet = 1 << group
    conflicts = (full != 0) & ((full & packet) == 0)
    donor = np.arange(n)
    rejected = 0
    stocks = []
    if conflicts.any():
        rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316, 3)))
        order = np.empty(n, dtype=int)
        order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(n)
        wrong_head = (head_masks & (1 << head)) == 0
        for rows in cars.groupby(age_assignment.STOCK, observed=True, sort=False).indices.values():
            if not conflicts[rows].any():
                continue
            rows = rows[full[rows] != 0]
            rows = rows[np.argsort(order[rows])]
            if dated is not None:
                # Retain this seeded order even if the first pass rolls back.
                stocks.append(rows)
            for band in np.unique(age[rows[wrong_head[rows]]]):
                _exchange(rows[age[rows] == band], donor, head, head_masks, len(ft.EURO_CLASS_LABELS))
            detailed = rows[sub[donor[rows]] < len(SUBSTAGES)]
            _exchange(detailed, donor, sub, sub_masks, len(SUBSTAGES))
            if np.array_equal(donor[rows], rows):
                continue
            # A headline swap may have handed a supported car the wrong substage.
            # Also prefer identity to any change without a net improvement.
            # Roll back the whole stock because the second pass links age bands.
            unsupported = (full[rows] & packet[donor[rows]]) == 0
            if (unsupported & ~conflicts[rows]).any() or unsupported.sum() >= conflicts[rows].sum():
                donor[rows] = rows
                rejected += 1

    frozen = np.count_nonzero(full == 0)
    unresolved = np.count_nonzero((full != 0) & ((full & packet[donor]) == 0))
    moved = np.count_nonzero(packet != packet[donor])
    if first_pass is not None:
        first_pass.update(cars=n, supported=n - frozen - unresolved, frozen=frozen,
                          conflicts=int(conflicts.sum()), moved=moved, rejected_stocks=rejected,
                          unresolved=unresolved)
    if dated is not None:
        _cross_age(cars, stocks, donor, group, full, dated, report)
        unresolved = np.count_nonzero((full != 0) & ((full & packet[donor]) == 0))
        moved = np.count_nonzero(packet != packet[donor])

    supported = n - frozen - unresolved
    emit = logger.warning if supported < n / 2 else logger.info
    emit("[fleet_emission] cars=%d supported=%d (%.1f%%) frozen=%d (%.1f%%) conflicts=%d "
         "moved=%d rejected_stocks=%d unresolved=%d (%.1f%%)", n, supported, 100 * supported / n,
         frozen, 100 * frozen / n, conflicts.sum(), moved,
         rejected, unresolved, 100 * unresolved / n)
    return donor, group[donor]


def _rebuild_types(cars, groups, size_map):
    """Set each car's HBEFA attributes and return the unique writer records."""
    if size_map is None and "hbefa_size" in cars:
        sizes = cars[["segment", "hbefa_size"]].drop_duplicates()
        size_map = sizes.set_index("segment", verify_integrity=True).hbefa_size.to_dict()
    keys = ["segment", "powertrain", groups]
    records = []
    index = np.empty(len(cars), dtype=int)
    for (segment, drive, group), rows in cars.groupby(keys, observed=True, sort=False).indices.items():
        vt = hbefa.vehicle_type_for(drive, GROUPS[group], segment, size_map=size_map)
        index[rows] = len(records)
        records.append(vt.as_record())
    types = pd.DataFrame.from_records(records)
    for key in age_assignment.TYPE:
        cars[key] = types[key].to_numpy()[index]
    age_assignment._check_packets(cars)
    return types.drop_duplicates("type_id", ignore_index=True)


def reconcile(cars, allowed, seed, size_map=None, *, move_groups=None, report=None, first_pass=None):
    """Return a copy of the real cars and their HBEFA types before routing defaults.

    Each positional tuple in allowed lists compatible groups. An empty tuple
    freezes the original label. Pass euro6 when substage sampling is disabled.

    Supplying aligned move_groups enables a second, cross-age exchange for
    petrol and diesel. Only these dated subsets may be new destinations.
    If provided, first_pass receives counts before the optional cross-age exchange.
    The existing report records only the changes made by that exchange.
    The covered petrol and diesel cars split into conflicts_before and credited
    labels. The latter include those without a dated match (credited_only).
    Blocked conflicts have no dated group at all and remain in conflicts_after.
    """
    if cars.empty and not len(allowed):
        if move_groups is not None and len(move_groups):
            raise ValueError("Expected one move group tuple per car")
        if first_pass is not None:
            first_pass.update(cars=0, supported=0, frozen=0, conflicts=0, moved=0,
                              rejected_stocks=0, unresolved=0)
        if move_groups is not None and report is not None:
            report.update(cars=0, covered=0, credited=0, credited_only=0, conflicts_before=0,
                          conflicts_after=0, blocked=0, moved=0, frozen_generic_euro6=0, changes=[])
        return cars.copy(), pd.DataFrame(columns=["type_id", "length", "width", "mode", *age_assignment.TYPE[1:]])
    labels = ["euro_class"]
    if "euro6_substage" in cars:
        labels.append("euro6_substage")
    required = [*age_assignment.STOCK, "vehicle_id", "age_band", "age", *labels]
    if set(required) - set(cars) or cars[required].isna().any().any() or not cars.vehicle_id.is_unique:
        raise ValueError("Euro assignment requires complete stock, age, Euro labels and unique vehicle IDs")
    age = pd.Categorical(cars.age_band, categories=ft.AGE_BAND_LABELS).codes
    head = pd.Categorical(cars.euro_class, categories=HEADLINES).codes.astype(int)
    if "euro6_substage" in cars:
        categories = (*SUBSTAGES, ft.EURO6_SUBSTAGE_NOT_APPLICABLE)
        sub = pd.Categorical(cars.euro6_substage, categories=categories).codes.astype(int)
    else:
        sub = np.full(len(cars), len(SUBSTAGES), dtype=int)
    electric = cars.powertrain.isin(hbefa.ELECTRIC_EURO_POWERTRAINS).to_numpy()
    if ((age < 0).any() or (head < 0).any() or (sub < 0).any()
            or not cars.economic_status.isin(ft.STATUS_LABELS).all()
            or not cars.segment.isin(ft.SEGMENT_LABELS).all()
            or not np.array_equal(electric, cars.euro_class.eq(hbefa.ELECTRIC_EURO))):
        raise ValueError("Invalid fleet stock, age or Euro class")
    donor, groups = _allocate(cars, age, head, sub, allowed, seed, move_groups, report, first_pass)
    result = cars.copy()
    for key in labels:
        result[key] = cars[key].array.take(donor)
    types = _rebuild_types(result, groups, size_map)
    return result, types
