"""Supplementary resident Kita and school memberships (#203), independent of the modelled day."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_flow
from scipy.spatial.distance import cdist

from braunschweig.data.schools.typing import SCHOOL_LEVELS
from braunschweig.synthesis.locations.education_gravity import (
    _largest_remainder, _xy, bbs_share_vector, slope_vector_for_level,
)
from braunschweig.synthesis.locations.education_gravity_model import _log_fallback, assign_by_decay
from braunschweig.synthesis.locations.education_routing import ADULT_MIN_AGE, BBS_ADULT, age_to_level

_LOCATION = "education_regular_location_id"
_LEVEL = "education_regular_level"
_KITA = "kindergarten"
_BATCH = 256
# Separate the register draw from the day RNG and the university register stream.
_SCHOOL_STREAM = 0x5343484C
_BALANCE_COLUMNS = ["level", "location_id", "capacity", "target", "retained", "fixed_overage",
                    "distance_assigned", "residual_quota", "quota_assigned", "achieved", "target_minus_achieved"]


def _repair(groups, remaining, choice, level):
    """Augment a partial matching. People with the same current site and options share one flow node."""
    n_sites = len(remaining)
    source = n_sites + len(groups)
    sink = source + 1
    edges = []

    for i, ((current, options), persons) in enumerate(groups.items(), n_sites):
        edges.append((source if current < 0 else current, i, len(persons)))
        allowed = np.unpackbits(np.frombuffer(options, dtype=np.uint8), count=n_sites)
        edges.extend((i, j, len(persons)) for j in np.flatnonzero(allowed) if j != current)
    edges.extend((j, sink, remaining[j]) for j in np.flatnonzero(remaining))
    rows, cols, counts = zip(*edges)
    graph = csr_matrix((counts, (rows, cols)), shape=(sink + 1, sink + 1))
    result = maximum_flow(graph, source, sink)
    shortfall = int((choice < 0).sum() - result.flow_value)
    if shortfall:
        raise ValueError(f"{level}: shortfall {shortfall} under the site quotas and distance rules")
    for i, persons in enumerate(groups.values(), n_sites):
        row = result.flow.getrow(i)
        offset = 0
        for site, count in zip(row.indices, row.data):
            if count > 0:
                choice[persons[offset:offset + count]] = site
                offset += count


def _draw_quotas(people, sites, quotas, cfg, level, rng):
    """Draw with distance decay times remaining places, then repair only blocked assignments."""
    people = people.iloc[rng.permutation(len(people))]
    homes, coords = _xy(people), _xy(sites)
    slopes = slope_vector_for_level(level, people.home_rs7, cfg.get("slope_by_level_rs7"), cfg["slope_by_level"])
    radius = cfg["max_radius_km_by_level"][level]
    remaining = quotas.copy()
    choice = np.full(len(people), -1)
    groups = defaultdict(list)
    fallback = 0
    for start in range(0, len(people), _BATCH):
        distances = cdist(homes[start:start + _BATCH], coords) / 1000
        allowed = distances <= radius
        outside = np.flatnonzero(~allowed.any(axis=1))
        allowed[outside, distances[outside].argmin(axis=1)] = True
        fallback += len(outside)
        options = np.packbits(allowed & (quotas > 0), axis=1)
        for k, distance in enumerate(distances):
            i = start + k
            candidates = np.flatnonzero(allowed[k] & (remaining > 0))
            if len(candidates):
                log_weights = slopes[i] * distance[candidates] + np.log(remaining[candidates])
                cumulative = np.exp(log_weights - log_weights.max()).cumsum()
                j = candidates[cumulative.searchsorted(rng.random() * cumulative[-1])]
                choice[i] = j
                remaining[j] -= 1
            groups[(choice[i], options[k].tobytes())].append(i)
    _log_fallback(f"regular education:{level}", len(people), fallback, "nearest-school")
    if (choice < 0).any():
        _repair(groups, remaining, choice, level)
    return pd.Series(sites.index.to_numpy()[choice], index=people.index)


def allocate_regular_schools(roles, persons, schools, kita, cfg, random_seed):
    """Return (new memberships, facility balance), with no edits to the day or the role frame.

    roles is the output of classify_education_roles. persons supplies person_id, age, home_rs7 and
    home Point geometry for supplement candidates. All spatial frames use EPSG:25832. schools and
    kita are the day-stage facility frames. cfg uses the resolved day-stage slope, radius and
    upper-secondary share keys. Balance is keyed by (level, location_id); both BBS routes use
    the same physical capacity. Distance-only draws precede the quota draw and remain visible.
    """
    for frame in (persons, schools, kita):
        if frame.crs is None or frame.crs.to_epsg() != 25832:
            raise ValueError("Regular education assignment requires EPSG:25832")
    roles = roles.set_index("person_id", verify_integrity=True)
    eligible = roles.education_supplement_eligible & roles.education_role.isin([_KITA, "pupil", "apprentice"])
    people = persons.set_index("person_id", verify_integrity=True).loc[roles.index[eligible]].sort_index()
    if people.age.isna().any() or not np.isfinite(_xy(people)).all():
        raise ValueError("Missing age or home coordinates for a regular school supplement")
    role = roles.education_role.reindex(people.index)
    levels = people.age.map(age_to_level).mask(role.eq(_KITA), _KITA)
    levels = levels.mask(role.eq("apprentice") | (role.eq("pupil") & people.age.ge(ADULT_MIN_AGE)), BBS_ADULT)
    rng = np.random.default_rng(np.random.SeedSequence([random_seed, _SCHOOL_STREAM]))
    upper = levels.eq("upper_secondary")
    if upper.any():
        share = bbs_share_vector(people.loc[upper, "age"], cfg.get("bbs_share_by_age"), cfg["bbs_share"])
        levels.loc[upper] = np.where(rng.random(upper.sum()) < share, "bbs", "oberstufe")
    location_ids = pd.Series(index=people.index, dtype="string", name=_LOCATION)

    fixed_levels = roles[_LEVEL].replace({BBS_ADULT: "bbs"})
    balances = []
    for level in (_KITA, *SCHOOL_LEVELS):
        sites = kita if level == _KITA else schools[schools.level == level].rename(columns={"school_id": "location_id"})
        sites = sites.set_index("location_id", verify_integrity=True).sort_index()
        fixed = roles.loc[fixed_levels.eq(level), _LOCATION]
        quota_people = people.loc[levels.eq(level)]
        vocational = people.loc[levels.eq(BBS_ADULT)] if level == "bbs" else people.iloc[:0]
        total = len(fixed) + len(quota_people) + len(vocational)
        if not fixed.isin(sites.index).all():
            raise ValueError(f"{level}: retained location missing from facility catalog")
        if not total and sites.empty:
            continue
        if sites.empty or (total and sites.capacity.sum() <= 0):
            raise ValueError(f"{level}: shortfall {len(quota_people) + len(vocational)}, no facility capacity")
        if not np.isfinite(sites.capacity).all() or (sites.capacity < 0).any() or not np.isfinite(_xy(sites)).all():
            raise ValueError(f"{level}: invalid capacity or facility coordinates")
        balance = sites[["capacity"]].copy()
        balance["level"] = level
        balance["target"] = _largest_remainder(total, sites.capacity, rng) if total else 0
        balance["retained"] = fixed.value_counts().reindex(sites.index, fill_value=0).astype(np.int64)
        balance["fixed_overage"] = (balance.retained - balance.target).clip(lower=0)
        distance_draws = []
        for start in range(0, len(vocational), _BATCH):
            batch = vocational.iloc[start:start + _BATCH]
            picked = assign_by_decay(_xy(batch), _xy(sites), sites.capacity.to_numpy(), cfg["slope_by_level"]["bbs"],
                                     cfg["max_radius_km_by_level"]["bbs"], rng, label="regular education:bbs_adult")
            location_ids.loc[batch.index] = sites.index.to_numpy()[picked]
            distance_draws.extend(picked)
        balance["distance_assigned"] = np.bincount(distance_draws, minlength=len(sites))
        balance["residual_quota"] = (balance.target - balance.retained - balance.distance_assigned).clip(lower=0)
        balance["quota_assigned"] = 0
        if len(quota_people):
            assigned = _draw_quotas(quota_people, sites, balance.residual_quota.to_numpy(dtype=np.int64), cfg, level, rng)
            location_ids.loc[assigned.index] = assigned
            balance["quota_assigned"] = assigned.value_counts().reindex(sites.index, fill_value=0)
        balance["achieved"] = balance.retained + balance.distance_assigned + balance.quota_assigned
        balance["target_minus_achieved"] = balance.target - balance.achieved
        balances.append(balance.reset_index())
    if location_ids.isna().any():
        raise ValueError("Unroutable pupil age in the regular school supplement")
    facility_balance = pd.concat(balances, ignore_index=True) if balances else pd.DataFrame(columns=_BALANCE_COLUMNS)
    memberships = pd.concat([levels.rename(_LEVEL), location_ids], axis=1)
    return memberships.reset_index(), facility_balance[_BALANCE_COLUMNS]
