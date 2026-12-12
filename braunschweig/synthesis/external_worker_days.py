"""Reporting-day participation of external registered employees (ADR-0234)."""
import logging

import numpy as np
import pandas as pd

from braunschweig.calibration import work_time_classes
from braunschweig.synthesis.shift_days import incommuter_classes

KEY_ENABLED = "braunschweig.incommuters.reporting_days_enabled"
REFERENCE = "braunschweig/mid/mid2023_external_worker_days.csv"
SRV_REFERENCE = "braunschweig/srv/srv2023_work_participation_by_kreis.csv"
STATES = ("onsite", "home", "home_visit", "free", "elsewhere", "elsewhere_visit")
VISITS = ("onsite", "home_visit", "elsewhere_visit")
HOME = ("home", "home_visit")
BANDS = ("lt10", "10_25", "25_50", "50_100", "100_200")
logger = logging.getLogger(__name__)


def _allocate_count(expected, capacity):
    """Nearest whole band total, distributed over Länder within eligibility limits."""
    target = int(np.floor(expected.sum() + 0.5))
    if target > capacity.sum():
        raise ValueError(f"Reporting-day quota infeasible: {target} people required, {capacity.sum()} available")
    counts = np.minimum(np.floor(expected).astype(int), capacity)
    while counts.sum() < target:
        priority = np.where(counts < capacity, expected - counts, -np.inf)
        counts[np.argmax(priority)] += 1
    return counts


def _quotas(rows, table):
    """Integer home/free quotas by origin, preserving the rounded totals in each commute band."""
    quotas = {}
    for band, group in rows.groupby("distance_class", sort=True):
        sizes = group.groupby("land").size()
        ordinary = group.groupby("land").protected_shift.apply(lambda x: (~x).sum()).to_numpy()
        source = group.groupby("land").reference_land.first()
        rates = table.loc[[(land, band) for land in source], list(STATES)].to_numpy(dtype=float)
        if not np.all(np.isfinite(rates) & (rates >= 0)) or not np.allclose(rates.sum(axis=1), 1):
            raise ValueError(f"Invalid workday shares for {band}")
        expected = sizes.to_numpy()[:, None] * rates
        try:
            homes = _allocate_count(expected[:, 1] + expected[:, 2], ordinary)
            free = _allocate_count(expected[:, 3], sizes.to_numpy() - homes)
        except ValueError as exc:
            raise ValueError(f"{band}: {exc}") from exc
        for i, land in enumerate(sizes.index):
            quotas[land, band] = (expected[i], homes[i], free[i])
    return quotas


def assign(stock, reference, seed):
    """Allocate whole persons within Land and distance, independently of stock input order."""
    rows = stock.sort_values("person_id").reset_index(drop=True).copy()
    if rows.person_id.duplicated().any() or rows.protected_shift.isna().any():
        raise ValueError("Invalid employee identifier or missing shift status")
    table = reference.set_index(["land", "distance_class"], verify_integrity=True)
    local = pd.MultiIndex.from_frame(rows[["land", "distance_class"]]).isin(table.index)
    rows["reference_land"] = rows.land.where(local, "DE")
    source = pd.MultiIndex.from_frame(rows[["reference_land", "distance_class"]])
    rows["regional_weight"] = table.regional_weight.reindex(source).to_numpy()
    rows["day_state"] = pd.Series(index=rows.index, dtype=object)
    rng = np.random.default_rng(int(seed) + 381709)
    quotas = _quotas(rows, table)
    for (land, band), cell in rows.groupby(["land", "distance_class"], sort=True):
        expected, home, free = quotas[land, band]
        home_expectation = expected[1] + expected[2]
        mixed = int(np.floor(home * expected[2] / home_expectation + .5)) if home_expectation else 0
        shift = rng.permutation(cell.index[cell.protected_shift])
        ordinary = rng.permutation(cell.index[~cell.protected_shift])
        n_shift_free = int(np.floor(free * len(shift) / len(cell) + 0.5))
        n_shift_free = max(n_shift_free, free - (len(ordinary) - home))
        n_regular_free = free - n_shift_free
        rows.loc[np.r_[shift[:n_shift_free], ordinary[:n_regular_free]], "day_state"] = "free"
        available = ordinary[n_regular_free:]
        rows.loc[available[:mixed], "day_state"] = "home_visit"
        rows.loc[available[mixed:home], "day_state"] = "home"
        remaining = rng.permutation(np.r_[shift[n_shift_free:], available[home:]])
        if len(remaining):
            other = expected[[0, 4, 5]]
            if other.sum() == 0:
                raise ValueError(f"No observed work locations for remaining workers in {land}/{band}")
            counts = _allocate_count(len(remaining) * other / other.sum(), np.full(3, len(remaining)))
            rows.loc[remaining, "day_state"] = np.repeat(["onsite", "elsewhere", "elsewhere_visit"], counts)
    if rows.day_state.isna().any() or (rows.protected_shift & rows.day_state.isin(HOME)).any():
        raise RuntimeError("Unassigned employee or home office on a protected shift")
    rows["workplace_visit"] = rows.day_state.isin(VISITS)
    return rows


def check_quotas(days, reference):
    """Recount completed assignments against weighted targets over all registered employees."""
    rates = reference.set_index(["land", "distance_class"], verify_integrity=True)
    audit = []
    for band, group in days.groupby("distance_class"):
        counts = group.reference_land.value_counts()
        r = rates.loc[[(land, band) for land in counts.index]]
        for state, expected, actual in (
                ("home", np.dot(counts, r.home + r.home_visit), group.day_state.isin(HOME).sum()),
                ("free", np.dot(counts, r.free), group.day_state.eq("free").sum())):
            target = int(np.floor(expected + .5))
            if target != actual:
                raise RuntimeError(f"{band}/{state}: {actual} assigned but {target} required")
            audit.append((band, state, len(group), expected, target, actual))
    return pd.DataFrame(audit, columns=["distance_class", "state", "registered", "expected", "target", "assigned"])


def compare_to_srv(days, survey):
    """External employee plans against surveyed region residents (different populations)."""
    row = survey.loc[survey.level.eq("zgb")].squeeze(axis=0)
    counts = {"work_trip": int(days.workplace_visit.sum()), "home_office_day": int(days.day_state.eq("home").sum())}
    counts["neither"] = len(days) - sum(counts.values())
    return pd.DataFrame([{"state": name, "external_registered": len(days), "model_count": n,
                          "model_share": n / len(days) if len(days) else np.nan,
                          "srv_residents": int(row.n_persons), "srv_share": row["share_" + name]}
                         for name, n in counts.items()]).assign(
        difference_pp=lambda d: 100 * (d.model_share - d.srv_share))


def apply(frames, commute_km, allocated, reference, seed):
    """Project complete employment stock to consistent workplace visitor frames, keeping stock for the register."""
    people = frames["persons"]
    pids = people.person_id
    distances = np.asarray(commute_km, dtype=float)
    if not np.all(np.isfinite(distances) & (distances >= 0)):
        raise ValueError("Invalid external home-to-work distance")
    validation = frames["validation"]
    if len(validation) != len(people):
        raise ValueError("External stock and gate records differ in length")
    final_class = (incommuter_classes.plan_work_time_classes(frames["activities"], pids) if len(people)
                   else np.array([], dtype=object))
    if (final_class == incommuter_classes.UNREADABLE_CLASS).any():
        raise ValueError("External worker has an unreadable planned work stay")
    stock = people[["person_id", "work_location_id"]].reset_index(drop=True).copy() if len(people) else pd.DataFrame(
        columns=["person_id", "work_location_id"])
    stock["ars5"] = validation.ars5.to_numpy()
    stock["land"] = stock.ars5.astype(str).str.zfill(5).str[:2]
    stock["distance_class"] = np.asarray(BANDS)[np.searchsorted([10, 25, 50, 100], distances, side="right")]
    stock["allocated_class"] = allocated
    stock["plan_class"] = final_class
    stock["protected_shift"] = (np.isin(allocated, work_time_classes.SHIFT_CLASSES)
                               | np.isin(final_class, work_time_classes.SHIFT_CLASSES))
    days = assign(stock, reference, seed)
    frames["day_quota_audit"] = check_quotas(days, reference)
    visitor_ids = days.loc[days.workplace_visit, "person_id"]
    visit = pids.isin(visitor_ids).to_numpy()
    frames["employment_days"] = days
    frames["stock_validation"] = validation
    frames["validation"] = validation.loc[visit].reset_index(drop=True)
    for name in ("persons", "trips", "activities", "locations", "households", "vehicles", "gate_times"):
        if name in frames:
            block = frames[name]
            key = "owner_id" if name == "vehicles" else "person_id"
            frames[name] = block.loc[block[key].isin(visitor_ids)].reset_index(drop=True)
    if set(frames["trips"].person_id) != set(visitor_ids):
        raise RuntimeError("Daily external traffic does not match the selected visitors")
    national = int(days.reference_land.eq("DE").sum())
    log = logger.warning if national > len(days) / 2 else logger.info
    log("External employee workdays: %d registered, %d visiting the workplace; %d national-only rates",
        len(days), len(visitor_ids), national)
    return frames
