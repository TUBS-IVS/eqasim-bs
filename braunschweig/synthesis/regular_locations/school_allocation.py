"""Supplementary resident Kita and school memberships (#203), independent of the modelled day."""
from __future__ import annotations

from collections import defaultdict
import logging

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_flow
from scipy.spatial.distance import cdist

from braunschweig.data.schools.typing import SCHOOL_LEVELS
from braunschweig.synthesis.locations.education_gravity import (
    _largest_remainder, _xy, bbs_share_vector, slope_vector_for_level,
)
from braunschweig.synthesis.locations.education_gravity_model import (
    FALLBACK_WARN_SHARE, _log_fallback, childcare_options, repair_kita_choices,
)
from braunschweig.synthesis.locations.education_routing import ADULT_MIN_AGE, BBS_ADULT, age_to_level

_LOCATION = "education_regular_location_id"
_LEVEL = "education_regular_level"
_KITA = "kindergarten"
_BATCH = 256
logger = logging.getLogger(__name__)
# Separate the register draw from the day RNG and the university register stream.
_SCHOOL_STREAM = 0x5343484C
_BALANCE_COLUMNS = ["level", "location_id", "capacity", "target", "retained", "fixed_overage",
                    "distance_assigned", "residual_quota", "quota_assigned", "achieved", "target_minus_achieved"]


def kita_residual_targets(total: int, weights: pd.Series, fixed: pd.Series,
                          rng: np.random.Generator) -> pd.Series:
    """Allocate a supply count by largest remainder. Missing fixed entries are free."""
    if (not weights.index.is_unique or not fixed.index.is_unique
            or not weights.index.symmetric_difference(fixed.index).empty
            or not np.isfinite(weights).all() or weights.lt(0).any()
            or total < 0 or int(total) != total):
        raise ValueError("Invalid childcare target or weights")
    known = fixed.dropna()
    if known.lt(0).any() or known.mod(1).ne(0).any():
        raise ValueError("Invalid fixed childcare places")
    residual = total - int(known.sum())
    if residual < 0:
        raise ValueError(f"Fixed childcare places exceed parent by {-residual}")
    result = fixed.reindex(weights.index).fillna(0).astype(np.int64)
    if residual:
        free = weights.drop(known.index).sort_index()
        if free.sum() <= 0:
            raise ValueError(f"No childcare support for {residual} residual places")
        result.loc[free.index] = _largest_remainder(residual, free, rng)
    return result


def scale_kita_limits(sites, sampling_rate, random_seed):
    """Sample verified places once per unit, preserving common limits across points."""
    if not 0 < sampling_rate <= 1:
        raise ValueError("Expected a sampling rate in (0, 1]")
    if sampling_rate == 1:
        return sites
    sample = sites.copy()
    cols = ["limit_total", "limit_u3", "limit_age3_5"]
    unique = sites.drop_duplicates("establishment_id").set_index("establishment_id").sort_index()
    rng = np.random.default_rng([random_seed, 0x4B495441])
    for unit, group in unique.dropna(subset=["limit_total"]).groupby("lsn_code"):
        sizes = group.limit_total
        parent = round(sampling_rate * sizes.sum())
        goals = kita_residual_targets(parent, sizes, pd.Series(index=sizes.index, dtype=float), rng)
        unique.loc[group.index, "limit_total"] = goals
        for key, ages in group[cols[1:]].dropna().iterrows():
            unique.loc[key, cols[1:]] = kita_residual_targets(
                goals[key], ages, pd.Series(index=ages.index, dtype=float), rng)
    sample[cols] = unique.loc[sample.establishment_id, cols].to_numpy()
    return sample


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


def _draw_quotas(pupils, vocational, sites, quotas, cfg, level, rng, retained=None):
    """Draw both routes against shared places and repair blocked assignments across routes."""
    pupils = pupils.iloc[rng.permutation(len(pupils))]
    vocational = vocational.iloc[rng.permutation(len(vocational))]
    index = vocational.index.append(pupils.index)
    coords = _xy(sites)
    capacity = sites.capacity.to_numpy()
    radius = cfg["max_radius_km_by_level"][level]
    remaining = quotas.copy()
    choice = np.full(len(index), -1)
    groups = defaultdict(list)
    kita_distances = []
    routes = ((BBS_ADULT, vocational, 0), (level, pupils, len(vocational)))
    counts = {}
    for route, people, offset in routes:
        if people.empty:
            continue
        homes = _xy(people)
        scalar_fallback = 0
        if route == BBS_ADULT:
            slopes = np.full(len(people), cfg["slope_by_level"][level])
        else:
            slopes = slope_vector_for_level(level, people.home_rs7, cfg.get("slope_by_level_rs7"),
                                            cfg["slope_by_level"])
            overrides = (cfg.get("slope_by_level_rs7") or {}).get(level)
            if overrides is not None:
                scalar_fallback = int((~people.home_rs7.isin([int(code) for code in overrides])).sum())
        fallback = 0
        for start in range(0, len(people), _BATCH):
            distances = cdist(homes[start:start + _BATCH], coords) / 1000
            if level == _KITA:
                options = childcare_options(people.age.iloc[start:start + _BATCH], sites)
                if options is not None:
                    distances[~options] = np.inf
            allowed = distances <= radius
            outside = np.flatnonzero(~allowed.any(axis=1))
            allowed[outside, distances[outside].argmin(axis=1)] = True
            fallback += len(outside)
            if retained is not None:
                kita_distances.append(np.where(allowed, distances, np.inf))
            else:
                options = np.packbits(allowed & (quotas > 0), axis=1)
            for k, distance in enumerate(distances):
                i = offset + start + k
                candidates = np.flatnonzero(allowed[k] if retained is not None else allowed[k] & (remaining > 0))
                if len(candidates):
                    weights = capacity if retained is not None or route == BBS_ADULT else remaining
                    log_weights = slopes[start + k] * distance[candidates] + np.log(weights[candidates])
                    cumulative = np.exp(log_weights - log_weights.max()).cumsum()
                    j = candidates[cumulative.searchsorted(rng.random() * cumulative[-1])]
                    choice[i] = j
                    if retained is None:
                        remaining[j] -= 1
                if retained is None:
                    groups[(choice[i], options[k].tobytes())].append(i)
        _log_fallback(f"regular education:{route}", len(people), fallback, "nearest-school")
        counts[route] = {"supplements": len(people), "nearest_school": fallback,
                         "scalar_slope_fallback": scalar_fallback}
    before_repair = choice.copy()
    if retained is not None:
        distance = np.vstack(kita_distances)
        choice = repair_kita_choices(choice, pupils.age, np.isfinite(distance), sites,
                                     retained, distances=distance)
    elif (choice < 0).any():
        _repair(groups, remaining, choice, level)
    for route, people, offset in routes:
        if people.empty:
            continue
        rows = slice(offset, offset + len(people))
        original = before_repair[rows]
        blocked = int((original < 0).sum())
        reassigned = int(((original >= 0) & (original != choice[rows])).sum())
        touched = blocked + reassigned
        share = touched / len(people)
        counts[route].update(blocked=blocked, reassigned=reassigned, repair_share=share)
        log = logger.warning if share > cfg.get("fallback_warn_share", FALLBACK_WARN_SHARE) else logger.info
        log("Regular school %s: %d/%d kept their draw; quota repair placed %d blocked and moved %d "
            "(%.1f%% of supplements affected)", route, len(people) - touched, len(people),
            blocked, reassigned, 100 * share)
    return pd.Series(sites.index.to_numpy()[choice], index=index), counts


def allocate_regular_schools(roles, persons, schools, kita, cfg, random_seed, *, diagnostics=None,
                             retained_ages=None):
    """Return (new memberships, facility balance), with no edits to the day or the role frame.

    roles is the output of classify_education_roles. persons supplies person_id, age, home_rs7 and
    home Point geometry for supplement candidates. All spatial frames use EPSG:25832. schools and
    kita are the day-stage facility frames. cfg uses the resolved day-stage slope, radius and
    upper-secondary share keys. Balance is keyed by (level, location_id); both BBS routes use
    the same physical capacity. The balance counts final assignments separately for each route.
    When supplied, diagnostics receives counts for each route with supplements.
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
        balance["residual_quota"] = (balance.target - balance.retained).clip(lower=0)
        balance["distance_assigned"] = 0
        balance["quota_assigned"] = 0
        retained = None
        if level == _KITA and "limit_total" in sites:
            if len(fixed) and retained_ages is None:
                raise ValueError("Missing ages of retained childcare members")
            retained = (sites.index.get_indexer(fixed), retained_ages.loc[fixed.index] if len(fixed) else [])
            if quota_people.empty:
                repair_kita_choices([], [], np.zeros((0, len(sites)), bool), sites, retained)
        if len(quota_people) or len(vocational):
            assigned, counts = _draw_quotas(quota_people, vocational, sites,
                                            balance.residual_quota.to_numpy(dtype=np.int64), cfg, level, rng, retained)
            if diagnostics is not None:
                diagnostics.update(counts)
            location_ids.loc[assigned.index] = assigned
            for column, cohort in (("distance_assigned", vocational), ("quota_assigned", quota_people)):
                balance[column] = assigned.loc[cohort.index].value_counts().reindex(sites.index, fill_value=0)
        balance["achieved"] = balance.retained + balance.distance_assigned + balance.quota_assigned
        balance["target_minus_achieved"] = balance.target - balance.achieved
        balances.append(balance.reset_index())
    if location_ids.isna().any():
        raise ValueError("Unroutable pupil age in the regular school supplement")
    facility_balance = pd.concat(balances, ignore_index=True) if balances else pd.DataFrame(columns=_BALANCE_COLUMNS)
    memberships = pd.concat([levels.rename(_LEVEL), location_ids], axis=1)
    return memberships.reset_index(), facility_balance[_BALANCE_COLUMNS]
