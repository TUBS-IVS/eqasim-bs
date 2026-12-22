"""Fit and round whole-household multiplicities inside exact grid/size groups.

Each candidate belongs to one group (rows contiguous, in slot-count order).
The hard matrix has one column per margin. Every hard margin is an integer
count, met exactly after rounding; no margin has a tolerance. Soft goals are
counts too, each with its own penalty weight.
"""

import logging

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, linprog, milp, minimize

logger = logging.getLogger(__name__)


def _log_solver(name, solution):
    log = logger.warning if solution.status else logger.info
    log("[income_balance] %s status=%s gap=%s: %s", name, solution.status,
        getattr(solution, "mip_gap", None), solution.message)


def _entropy_weights(rows, slots, hard, totals, soft, strength, prior=None):
    """Solve the grouped entropy dual, optionally penalising soft-goal residuals.

    Subtract the first donor per group to remove fixed contributions. Scaling
    makes the gradient comparable across rare and common controls. For a soft
    goal g with weight w (one weight per soft column), the primal penalty is
    w * (count - g)**2 / (2 * g).
    """
    first = np.unique(rows, return_index=True)[1]
    delta = hard - hard[first[rows]]
    need = totals - slots @ hard[first]
    keep = (delta != 0).any(axis=0)
    if np.any(np.abs(need[~keep]) > 1e-6):
        raise ValueError("Fixed donor profiles cannot satisfy the requested margins")
    delta = np.ascontiguousarray(delta[:, keep])
    # Keep the pilot's order of floating-point operations for seeded rounding.
    root_count = np.sqrt(np.bincount(rows).astype(float))
    mass = slots[rows] / root_count[rows] ** 2
    norm = np.sqrt(mass @ np.square(delta)).clip(min=1.0)
    matrix = sparse.csr_matrix(delta / norm)
    target = need[keep] / norm
    penalty = np.zeros(len(target))
    if soft is not None:
        bands, goal = soft
        strength = np.asarray(strength, dtype=float)
        if goal.shape != (bands.shape[1],) or not (np.isfinite(goal) & (goal > 0)).all():
            raise ValueError("Every soft goal must be a positive count after fixing border households")
        if strength.shape != goal.shape or not (np.isfinite(strength) & (strength > 0)).all():
            raise ValueError("Every soft goal needs its own positive finite weight")
        extra = bands - bands[first[rows]]
        variance = goal / strength
        scale = np.sqrt(mass @ np.square(extra) + variance)
        matrix = sparse.hstack([matrix, sparse.csr_matrix(extra / scale)], format="csr")
        target = np.r_[target, (goal - slots @ bands[first]) / scale]
        penalty = np.r_[penalty, variance / scale**2]
        delta = np.column_stack([delta, extra])
        norm = np.r_[norm, scale]

    log_prior = 0. if prior is None else np.log(prior)

    def weights(prices):
        scores = matrix @ prices + log_prior
        top = np.maximum.reduceat(scores, first)
        rel = np.exp(scores - top[rows])
        den = np.add.reduceat(rel, first)
        return rel * (slots / den)[rows], top + np.log(den)

    def dual(prices):
        counts, part = weights(prices)
        value = part @ slots - prices @ target + 0.5 * prices @ (penalty * prices)
        return value, matrix.T @ counts - target + penalty * prices

    fit = minimize(
        dual,
        np.zeros(len(target)),
        jac=True,
        method="L-BFGS-B",
        options={"ftol": 1e-14, "gtol": 1e-9, "maxiter": 450, "maxcor": 30},
    )
    # Polish the gradient in count units. Dependent margins are common
    # (e.g. all age bins plus population), so use a least-squares step.
    prices = fit.x
    for _ in range(20):
        x, _ = weights(prices)
        error = (matrix.T @ x - target + penalty * prices) * norm
        if np.max(np.abs(error)) < 2e-6:
            break
        means = np.add.reduceat(x[:, None] * delta, first, axis=0) / slots[:, None]
        covariance = (
            delta.T @ (x[:, None] * delta) - means.T @ (slots[:, None] * means) + np.diag(penalty * norm**2)
        )
        # Keep rare employment margins resolvable even when a margin with a
        # large variance dominates the covariance.
        step = np.linalg.lstsq(covariance, error, rcond=1e-13)[0]
        prices -= step * norm
    x, _ = weights(prices)
    if (
        not np.allclose(hard.T @ x, totals, atol=2e-6, rtol=0)
        or not np.allclose(np.bincount(rows, x), slots, atol=2e-6, rtol=0)
        or not np.allclose((matrix.T @ x - target + penalty * prices) * norm, 0, atol=2e-6)
    ):
        raise ValueError(
            f"Income fit missed its margins ({fit.message}, max residual "
            f"{np.max(np.abs(hard.T @ x - totals)):.6g})"
        )
    return x


class _NoSwitches(ValueError):
    """No integer switches found that meet the protected margins."""


class _InfeasibleSwitches(_NoSwitches):
    """The proposed switches cannot jointly meet the protected margins."""


def _repair(changes, missing, *, node_limit=20000, maxiter=100000):
    """Group identical switches. A continuous relaxation identifies rare essential moves.

    Every margin is an integer count that the selected switches must close exactly.
    A switch costs one plus the absolute change it makes over all margins.
    """
    vectors, which, count = np.unique(changes, axis=0, return_inverse=True, return_counts=True)
    cost = 1 + np.abs(vectors).sum(axis=1)
    rank = np.argsort(cost / count, kind="stable")
    rank = rank[(vectors[rank] != 0).any(axis=1)]
    if not len(rank):
        raise _NoSwitches("No feasible household switches for rounding")
    lp = linprog(
        cost[rank],
        A_eq=sparse.csc_matrix(vectors[rank].T),
        b_eq=missing,
        bounds=np.c_[np.zeros(len(rank)), count[rank]],
        options={"maxiter": maxiter},
    )
    # If shortlisted moves are insufficient, use the full set. Never relax
    # a control.
    _log_solver("rounding relaxation", lp)
    support = rank[lp.x > 1e-8] if lp.success else rank
    if not lp.success:
        logger.warning("[income_balance] using all switches, relaxation failed: %s", lp.message)
    for size in (3500, 12000, len(rank)):
        ix = np.union1d(support, rank[:size])
        model = LinearConstraint(sparse.csc_matrix(vectors[ix].T), missing, missing)
        sol = milp(
            cost[ix],
            integrality=1,
            bounds=Bounds(0, count[ix]),
            constraints=model,
            options={"node_limit": node_limit, "mip_rel_gap": 0.1},
        )
        _log_solver("integer repair", sol)
        if sol.x is not None:
            take = np.zeros(len(count), dtype=int)
            take[ix] = np.rint(sol.x).astype(int)
            order = np.argsort(which, kind="stable")
            return order[np.arange(len(order)) - (count.cumsum() - count)[which[order]] < take[which[order]]]
        if len(ix) == len(rank):
            break
        logger.warning("[income_balance] expanding %d/%d switches: %s", len(ix), len(rank), sol.message)
    error = _InfeasibleSwitches if sol.status == 2 else _NoSwitches
    raise error(f"Cannot round household counts within the control margins: {sol.message}")


def _joint_direction(changes, missing, maxiter):
    """Find a combination of margins that the existing offers cannot cover.

    Minimize absolute shortfall only to price new offers. These fractional
    counts never enter the assignment. The integer repair still has to pass.
    """
    vectors, count = np.unique(changes, axis=0, return_counts=True)
    identity = sparse.eye(len(missing))
    cost = np.r_[np.zeros(len(count)), np.ones(2 * len(missing))]
    diagnostic = linprog(
        cost,
        A_eq=sparse.hstack([sparse.csr_matrix(vectors.T), identity, -identity]),
        b_eq=missing,
        bounds=np.c_[np.zeros(len(cost)), np.r_[count, np.full(2 * len(missing), np.inf)]],
        options={"maxiter": maxiter},
    )
    _log_solver("offer pricing", diagnostic)
    if not diagnostic.success or diagnostic.fun <= 1e-7:
        return None
    return diagnostic.eqlin.marginals


def _offer_improvements(values, rows, group, first, weights, selected, proposal):
    """Prefer the most likely donor attaining the best value in each profile."""
    best = np.maximum.reduceat(values, first)
    eligible = values == best[rows]
    score = np.where(eligible, weights, -np.inf)
    most_likely = score == np.maximum.reduceat(score, first)[rows]
    chosen = np.minimum.reduceat(np.where(most_likely, np.arange(len(rows)), len(rows)), first)
    offer = (best[group] > values[selected] + 1e-7) & (best[group] > values[proposal] + 1e-7)
    proposal[offer] = chosen[group[offer]]
    return offer


def _cover_missing_switches(hard, missing, rows, group, first, weights, selected, proposal):
    """Offer a real same-profile alternative for a missing direction of change.

    A rare district control can be off by one after systematic rounding,
    while all sampled proposals leave it unchanged. Include the most likely
    donor attaining the needed extreme for each eligible profile. These are
    only proposals. The integer solver still enforces every margin together.
    """
    changes = hard[proposal] - hard[selected]
    for col in np.flatnonzero(missing):
        direction = np.sign(missing[col])
        available = np.maximum(0, direction * changes[:, col]).sum()
        if available >= abs(missing[col]):
            continue
        values = direction * hard[:, col]
        offer = _offer_improvements(values, rows, group, first, weights, selected, proposal)
        logger.info("[income_balance] adding %d same-profile offers for margin %d", offer.sum(), col)
        changes[offer] = hard[proposal[offer]] - hard[selected[offer]]
    return changes


def select(rows, slots, hard, totals, *, seed, soft=None, strength=None,
           prior=None, node_limit=20000, maxiter=100000):
    """Systematically sample each profile, then repair counts with integer switches.

    ``hard`` and ``totals`` are integer counts, met exactly. ``soft`` is an optional
    pair (indicator columns, goals) with one positive weight per column in ``strength``.
    """
    first = np.unique(rows, return_index=True)[1]
    if prior is None:
        prior = np.ones(len(rows))
    if prior.shape != rows.shape or not np.isfinite(prior).all() or (prior <= 0).any():
        raise ValueError("Invalid MiD household weights")
    if not (np.array_equal(hard, np.rint(hard)) and np.array_equal(totals, np.rint(totals))):
        raise ValueError("Hard margins must be integer counts")
    if soft is None and np.all(hard == hard[first[rows]]):
        if np.any(slots @ hard[first] != totals):
            raise ValueError("Fixed profiles cannot meet the hard margins")
        x = prior * (slots / np.add.reduceat(prior, first))[rows]
    else:
        x = _entropy_weights(rows, slots, hard, totals, soft, strength, prior)
    rng = np.random.RandomState(seed)
    cumulative = x.cumsum()
    start = slots.cumsum() - slots
    group = np.repeat(np.arange(len(slots)), slots)
    selected = np.searchsorted(cumulative, np.arange(len(group)) + rng.random_sample(len(slots))[group])
    proposal = np.searchsorted(cumulative, start[group] + rng.random_sample(len(group)) * slots[group])
    if not (np.array_equal(rows[selected], group) and np.array_equal(rows[proposal], group)):
        raise ValueError("Income rounding crossed a grid profile")
    switch = []
    missing = totals - hard[selected].sum(axis=0)
    if np.any(missing != 0):
        changes = _cover_missing_switches(hard, missing, rows, group, first, x, selected, proposal)
        try:
            switch = _repair(changes, missing, node_limit=node_limit, maxiter=maxiter)
        except _InfeasibleSwitches:
            # Individual margins can have enough offers that cannot be used together.
            direction = _joint_direction(changes, missing, maxiter)
            if direction is None:
                raise
            offer = _offer_improvements(hard @ direction, rows, group, first, x, selected, proposal)
            if not offer.any():
                raise
            logger.warning("[income_balance] replacing %d offers for coupled margins", offer.sum())
            changes[offer] = hard[proposal[offer]] - hard[selected[offer]]
            switch = _repair(changes, missing, node_limit=node_limit, maxiter=maxiter)
        selected[switch] = proposal[switch]
    if not np.array_equal(hard[selected].sum(axis=0), totals):
        raise ValueError("Integer household selection violated a protected margin")
    logger.info("[income_balance] rounding switches=%d", len(switch))
    # Systematic sampling yields sorted donor IDs. Randomise the slot order
    # independently for each profile without consuming the sampling stream.
    for index in np.flatnonzero(slots > 1):
        block = selected[start[index]:start[index] + slots[index]]
        np.random.default_rng([seed, 1, int(index)]).shuffle(block)
    return selected


def _closest_replacements(ids, start, donors, margins, *, cap, seed):
    """Offer each repeated slot a donor of its profile with similar fixed margins.

    A replacement changes fewer margins the closer both donors are, so it
    needs fewer compensating moves. Serve donors above the limit first, then
    sort by squared distance, by the copies of the replaced donor and by the
    survey weight of the new one (equal weights in seeded order). Each slot
    and each unused donor occurs once. A represented donor occurs at most as
    often as the limit allows.
    """
    copies = ids.value_counts()
    profile = donors.groupby(["grid", "size_h"]).ngroup()
    profile = profile[profile.isin(profile.loc[copies.index[copies > 1]])]
    profile = profile.sample(frac=1, random_state=seed)
    x = margins.loc[profile.index].to_numpy(dtype=np.float32)
    total = start.reindex(profile.index, fill_value=0).to_numpy()
    weight = donors.prior.loc[profile.index].to_numpy()
    extra = copies.reindex(profile.index, fill_value=0).to_numpy() - 1
    room = np.where(total == 0, 1, cap - total)
    norm = np.square(x).sum(axis=1)
    old, new, distance = [], [], []
    for members in profile.reset_index(drop=True).groupby(profile.to_numpy()).indices.values():
        # Heaviest first, so the stable sort by distance keeps that order.
        members = members[np.argsort(-weight[members], kind="stable")]
        sources, targets = members[extra[members] > 0], members[room[members] > 0]
        close = x[targets].T
        for block in np.array_split(sources, len(sources) // 500 + 1):
            gaps = norm[block, None] + norm[targets] - 2 * (x[block] @ close)
            for source, gap in zip(block, gaps):
                # A few spare offers, since close sources compete for the same donor.
                nearest = np.argsort(gap, kind="stable")[: max(extra[source], 10) + 1]
                nearest = nearest[targets[nearest] != source]
                old.append(np.full(len(nearest), source))
                new.append(targets[nearest])
                distance.append(gap[nearest])
    if not old:
        return pd.DataFrame(columns=["slot", "donor", "H_ID", "distance", "add"])
    old, new, distance = np.concatenate(old), np.concatenate(new), np.concatenate(distance)
    order = np.lexsort([-weight[new], -total[old], distance, total[old] <= cap])
    pair = pd.DataFrame({"donor": profile.index[old[order]], "H_ID": profile.index[new[order]],
                         "distance": distance[order], "add": total[new[order]] == 0})
    pair = pair[pair.groupby("H_ID").cumcount().to_numpy() < room[new[order]]]
    slots = ids[ids.duplicated(keep="first")].rename("donor").rename_axis("slot").reset_index()
    slots["rank"] = slots.groupby("donor").cumcount()
    pair = pair.assign(rank=pair.groupby("donor").cumcount())
    return pair.merge(slots, on=["donor", "rank"], validate="1:1")


def spread_copies(ids, frozen, donors, district, *, minimum, cap, seed,
                  node_limit=20000, maxiter=100000):
    """Meet the donor-count and copy limits with few household replacements.

    Replace one copy per missing donor or copy above the limit. A removed
    surplus copy makes room for a missing donor where possible. Then restore
    all district and fine income counts with the cheapest compensating moves.
    Size and grid profile of every slot stay the same.

    The limits guard diversity and are no controls. If the offers or the
    solver limits give no solution, warn with the shortfall and return the
    given assignment, whose margins are already verified.
    """
    start = pd.concat([ids, frozen]).value_counts()
    excess = (start - cap).clip(lower=0)
    min_new = max(0, minimum - len(start))
    if not min_new and not excess.any():
        return ids

    def keep(reason):
        logger.warning(
            "[income_balance] kept the preceding assignment, %d donors short of %d and %d copies above "
            "the limit of %d: %s", min_new, minimum, excess.sum(), cap, reason)
        return ids

    # District contributions plus one count per fine income class, each restored exactly.
    margins = district.join(pd.get_dummies(donors.y).astype(int))
    pair = _closest_replacements(ids, start, donors, margins, cap=cap, seed=seed)
    surplus, absent = excess.to_dict(), min_new
    chosen = np.zeros(len(pair), dtype=bool)
    # A missing donor first replaces a surplus copy, which meets both limits at once.
    for add_only, surplus_only in ((True, True), (False, True), (True, False)):
        for i, (donor, add) in enumerate(zip(pair.donor, pair["add"])):
            if (chosen[i] or (add_only and not (add and absent))
                    or (surplus_only and not surplus.get(donor))):
                continue
            chosen[i] = True
            surplus[donor] = max(0, surplus.get(donor, 0) - 1)
            absent = max(0, absent - add)
    if absent or any(surplus.values()):
        return keep("too few replacement candidates in the grid profiles")
    gain = margins.loc[pair.H_ID].to_numpy() - margins.loc[pair.donor].to_numpy()
    needed = int(chosen.sum())
    residual = -gain[chosen].sum(axis=0)
    if residual.any():
        others = np.flatnonzero(~chosen)
        try:
            moves = _repair(gain[others], residual, node_limit=node_limit, maxiter=maxiter)
        except _NoSwitches as error:
            return keep(error)
        chosen[others[moves]] = True
    logger.info("[income_balance] diversity: %d replacements for %d missing donors and %d surplus copies, "
                "%d compensating moves", needed, min_new, excess.sum(), chosen.sum() - needed)
    if gain[chosen].sum(axis=0).any():
        raise ValueError("Donor diversity repair changed district controls or income classes")
    result = ids.copy()
    result.loc[pair.slot[chosen]] = pair.H_ID[chosen].to_numpy()
    end = pd.concat([result, frozen]).value_counts()
    if end.max() > cap or len(end) < minimum:
        raise ValueError("Donor diversity repair missed the baseline donor count or copy cap")
    return result
