"""Exchange Euro packets with a choice of dated, equal-power engine variants."""

from collections import defaultdict
import logging

import numpy as np
import pandas as pd

from braunschweig.data.kba import hsn_tsn
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.synthesis.vehicles import age_assignment, emission_evidence
from braunschweig.synthesis.vehicles.emission_assignment import GROUPS, EURO6, HEADLINES, _support
from braunschweig.synthesis.vehicles.model_age import _assign
from braunschweig.synthesis.vehicles.power import vehicle_power_rng
from braunschweig.synthesis.vehicles.variant_power import DRIVES

LOG = logging.getLogger(__name__)


def dated_variants(pool, band, evidence):
    """Yield catalogue indices with positive exposure and a valid destination year."""
    prior, _ = evidence.targets.prior(pool, band)
    if prior is None:
        return
    for j in np.flatnonzero(prior > 0):
        key = pool.hsn[j], pool.tsn[j], pool.power_kw[j]
        match = evidence.match(key, band)
        if not match.move_groups:
            continue
        # The displacement of a type from the lists of the KBA can be unknown (NaN).
        if not (np.isfinite(pool.power_ps[j]) and pool.power_ps[j] > 0) or pool.displacement[j] <= 0:
            raise ValueError(f"Incomplete conventional engine variant: {key}")
        yield j, match, prior[j], evidence.targets.period_source(key, band)


def preserves_dates(period, listed, match, source):
    # The power fit also records ADAC years inside the proxy interval.
    # B29 records only years that extend the proxy.
    return (period == "assignment" or period == match.period) and (not listed or source == "adac")


def _options(cars, rows, matches, evidence, lookup, choices):
    """Build positive-stock choices once per family, band, rating and date source."""
    fields = ["brand", "model", "segment", "powertrain", "age_band"]
    ratings = cars.engine_power_kw.to_numpy()
    listed = cars.power_source.str.endswith("_adac").to_numpy()
    options = {}
    families = cars[fields].iloc[rows].groupby(fields, observed=True, sort=False).indices
    for (brand, model, segment, drive, band), positions in families.items():
        fuels = [fuel for fuel, name in FUEL_STRING_TO_POWERTRAIN.items() if name == drive]
        pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(brand), model, drive, fuels, segment)
        if tier != "exact":
            raise ValueError(f"Lost exact engine family for {brand} {model} ({drive})")
        by_rating = defaultdict(list)
        for j, match, weight, source in dated_variants(pool, band, evidence):
            by_rating[pool.power_kw[j], match.fuel].append((j, match, weight, source))

        cache = {}
        for i in rows[positions]:
            old = matches[i]
            key = ratings[i], old.fuel, old.period, listed[i]
            if key not in cache:
                candidates = defaultdict(list)
                for j, match, weight, source in by_rating[ratings[i], old.fuel]:
                    if not preserves_dates(old.period, listed[i], match, source):
                        continue
                    for label in match.move_groups:
                        candidates[GROUPS.index(label)].append((j, match, weight, source))
                candidates = {group: variants for group, variants in candidates.items()
                              if evidence.targets.common_enough(sum(v[2] for v in variants))}
                cache[key] = sum(1 << group for group in candidates), candidates
            bits, candidates = cache[key]
            if bits & ~choices[i]:
                options[i] = pool, candidates
                choices[i] |= bits
    return options


def _replace(cars, matches, options, selected, rows, seed):
    """Update complete catalogue rows and their provenance before the final B29 audit."""
    updates = []
    for i in rows:
        pool, candidates = options[i]
        variants = candidates[selected[i]]
        # Earlier conditional draws used the first two variates. At fixed kW
        # all fitted power factors cancel and only the dated stock ratios remain.
        j, match, _, source = variants[0]
        if len(variants) > 1:
            rng = vehicle_power_rng(seed, cars.household_id.iat[i], cars.vehicle_id.iat[i])
            cdf = np.cumsum([v[2] for v in variants])
            j, match, _, source = variants[np.searchsorted(cdf, rng.random(3)[2] * cdf[-1], side="right")]
        record = hsn_tsn._record_at(pool, j, row_fuel=True)
        if record.power_kw != cars.engine_power_kw.iat[i] or record.fuel_detail != cars.fuel_detail.iat[i]:
            raise RuntimeError("Variant exchange changed engine power or fuel")
        mode = cars.power_source.iat[i].rsplit("_", 1)[0]
        updates.append(dict(record.as_columns(), power_source=f"{mode}_{source}"))
        matches[i] = match
    if updates:
        frame = pd.DataFrame.from_records(updates)
        for col in frame:
            cars.iloc[rows, cars.columns.get_loc(col)] = frame[col].to_numpy()


def exchange(cars, matches, evidence, lookup, seed):
    """Improve the ADR-0247 result in place, keeping a feasible identity for every car."""
    labels = emission_evidence.labels(cars)
    current = pd.Categorical(labels, categories=GROUPS).codes.astype(int)
    full, _, _, dated = _support(cars, [m.groups for m in matches], [m.move_groups for m in matches])
    covered = cars.powertrain.isin(DRIVES).to_numpy() & (full != 0)
    credit = full & (1 << current)
    conflicts = covered & (credit == 0)
    before = int(conflicts.sum())
    summary = dict(conflicts_before=before, conflicts_after=before, keys_changed=0, labels_changed=0)
    if not before:
        return summary
    eligible = covered.copy()
    if (current >= len(HEADLINES)).any():
        eligible &= current != EURO6
    stocks = []
    for rows in cars.groupby(age_assignment.STOCK, observed=True, sort=False).indices.values():
        if conflicts[rows].any():
            stocks.append(rows[eligible[rows]])

    existing = dated | credit
    choices = existing.copy()
    options = _options(cars, np.concatenate(stocks), matches, evidence, lookup, choices)
    rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(316, 4)))
    order = np.empty(len(cars), dtype=int)
    order[np.argsort(cars.vehicle_id.to_numpy())] = rng.permutation(len(cars))
    selected = current.copy()
    donor = np.arange(len(cars))
    for rows in stocks:
        if np.array_equal(choices[rows], existing[rows]):
            continue
        rows = rows[np.argsort(order[rows])]
        selected[rows] = _assign(current[rows], choices[rows], len(GROUPS), preferred=existing[rows])
        moving = rows[current[rows] != selected[rows]]
        recipients = moving[np.argsort(selected[moving], kind="stable")]
        donor[recipients] = moving[np.argsort(current[moving], kind="stable")]

    supported = (choices & (1 << selected)) != 0
    replaced = np.flatnonzero(supported & ((existing & (1 << selected)) == 0))
    _replace(cars, matches, options, selected, replaced, seed)
    moved = np.flatnonzero(current != selected)
    packet = ["euro_class", *age_assignment.TYPE]
    if "euro6_substage" in cars:
        packet.append("euro6_substage")
    for col in packet:
        cars.iloc[moved, cars.columns.get_loc(col)] = cars[col].array.take(donor[moved])

    for i in np.union1d(moved, replaced):
        if not eligible[i] or GROUPS[selected[i]] not in matches[i].move_groups:
            raise RuntimeError("Missing common registration year for exchanged variant")
    if not np.array_equal(current[donor], selected) or (covered & ~supported & ~conflicts).any():
        raise RuntimeError("Variant exchange violated stock counts or introduced a conflict")
    summary.update(conflicts_after=int((covered & ~supported).sum()),
                   keys_changed=len(replaced), labels_changed=len(moved))
    LOG.info("[fleet_euro_variants] %s", summary)
    return summary
