"""Reconcile KBA emission groups with the realised household Euro margins."""

import logging

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles import age_assignment, hbefa
from braunschweig.synthesis.vehicles.model_age import _assign

logger = logging.getLogger(__name__)
HEADLINES = ft.EURO_CLASS_LABELS + (hbefa.ELECTRIC_EURO,)
SUBSTAGES = ft.EURO6_SUBSTAGE_LABELS
EURO6 = HEADLINES.index("euro6")
# Use one bit per effective group, with the three substage bits above the headlines.
GROUPS = HEADLINES + SUBSTAGES


def _support(cars, allowed):
    """Encode each distinct tuple once. Hybrids use only the headline Euro class."""
    if len(allowed) != len(cars) or any(not isinstance(groups, tuple) for groups in allowed):
        raise ValueError("Expected one allowed group tuple per car")
    masks = {}
    for groups in set(allowed):
        if set(groups).difference(("euro3", "euro4", "euro5", "euro6", *SUBSTAGES)):
            raise ValueError(f"Unknown technical emission group in {groups}")
        masks[groups] = sum(1 << GROUPS.index(group) for group in set(groups))
    full = np.fromiter(map(masks.__getitem__, allowed), dtype=int, count=len(cars))
    sub = full >> len(HEADLINES)
    head = full & ((1 << len(HEADLINES)) - 1)
    head[sub != 0] |= 1 << EURO6
    # A missing substage can only be checked at headline resolution. A
    # detailed packet still checks its individual substage bit below.
    full |= head
    return full, head, sub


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


def _allocate(cars, age, head, sub, allowed, seed):
    """Carry the substage with its headline, then exchange only Euro 6 substages."""
    n = len(cars)
    full, head_masks, sub_masks = _support(cars, allowed)
    if full[head == HEADLINES.index(hbefa.ELECTRIC_EURO)].any():
        raise ValueError("Electric cars cannot have combustion evidence")
    group = np.where(sub < len(SUBSTAGES), len(HEADLINES) + sub, head)
    packet = 1 << group
    conflicts = (full != 0) & ((full & packet) == 0)
    donor = np.arange(n)
    rejected = 0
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
    supported = n - frozen - unresolved
    emit = logger.warning if supported < n / 2 else logger.info
    emit("[fleet_emission] cars=%d supported=%d (%.1f%%) frozen=%d (%.1f%%) conflicts=%d "
         "moved=%d rejected_stocks=%d unresolved=%d (%.1f%%)", n, supported, 100 * supported / n,
         frozen, 100 * frozen / n, conflicts.sum(), np.count_nonzero(packet != packet[donor]),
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


def reconcile(cars, allowed, seed, size_map=None):
    """Return a copy of the real cars and their HBEFA types before routing defaults.

    Each positional tuple in allowed lists compatible groups. An empty tuple
    freezes the original label. Pass euro6 when substage sampling is disabled.
    """
    if cars.empty and not len(allowed):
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
    donor, groups = _allocate(cars, age, head, sub, allowed, seed)
    result = cars.copy()
    for key in labels:
        result[key] = cars[key].array.take(donor)
    types = _rebuild_types(result, groups, size_map)
    return result, types
