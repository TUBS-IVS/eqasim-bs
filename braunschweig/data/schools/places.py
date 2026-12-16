"""Whole education places for both childcare and flow cell totals."""
from __future__ import annotations

import numpy as np
import pandas as pd


def largest_remainder(n_persons: int, shares: pd.Series, rng: np.random.Generator) -> pd.Series:
    """Whole cell totals adding up to ``n_persons`` in proportion to ``shares`` (Hamilton's largest remainder).

    Each cell gets the floor of its quota ``n_persons x share``; the persons left go one each to the cells with
    the largest remainders, equal remainders in a seeded order of the cells (no destination favoured by name).
    """
    quotas = n_persons * shares.to_numpy(dtype=float) / float(shares.sum())
    totals = np.floor(quotas).astype(np.int64)
    n_left = n_persons - int(totals.sum())
    tie_order = rng.permutation(len(quotas))
    totals[np.lexsort((tie_order, -(quotas - totals)))[:n_left]] += 1
    return pd.Series(totals, index=shares.index)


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
        result.loc[free.index] = largest_remainder(residual, free, rng)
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


def round_estimated_limits(sites):
    """Use one rounded limit per estimated establishment. Keep all fractional weights."""
    result = sites.copy()
    size = sites.groupby("establishment_id").capacity.transform("sum")
    estimated = sites.limit_total.isna() & size.gt(0)
    result.loc[estimated, "limit_total"] = np.floor(size[estimated] + 0.5)
    return result
