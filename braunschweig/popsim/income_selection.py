"""Fit and round whole-household multiplicities inside exact grid/size groups.

Each candidate belongs to one group (rows contiguous, in slot-count order).
The hard matrix has one column per margin, ending with income in thousands
of EUR for conditioning. Only that last margin permits rounding error.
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
    """Solve the grouped entropy dual, optionally penalising fine-band residuals.

    Subtract the first donor per group to remove fixed contributions. Scaling
    makes the gradient comparable across rare and common controls. For a soft
    goal g, the primal penalty is strength * (count - g)**2 / (2 * g).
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
        if not (np.isfinite(goal) & (goal > 0)).all():
            raise ValueError("Invalid MiD fine-band targets after fixing border households")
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
        # Keep rare employment margins resolvable even when the district
        # income variance dominates the covariance in the mean-only fit.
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


class _InfeasibleSwitches(ValueError):
    """The proposed switches cannot jointly meet the protected margins."""


def _repair(changes, missing, tolerance, *, node_limit=20000, maxiter=100000):
    """Group identical switches. A continuous relaxation identifies rare essential moves."""
    vectors, which, count = np.unique(changes, axis=0, return_inverse=True, return_counts=True)
    cost = 1 + np.abs(vectors[:, :-1]).sum(axis=1)
    rank = np.argsort(cost / count, kind="stable")
    rank = rank[(vectors[rank] != 0).any(axis=1)]
    if not len(rank):
        raise ValueError("No feasible household switches for rounding")
    lp = linprog(
        cost[rank],
        A_eq=sparse.csc_matrix(vectors[rank].T),
        b_eq=missing,
        bounds=np.c_[np.zeros(len(rank)), count[rank]],
        options={"maxiter": maxiter},
    )
    # If shortlisted moves are insufficient, use the full set. Never relax
    # a control. An exact continuous income equality can be infeasible even
    # when an integer solution within the specified euro tolerance exists.
    _log_solver("rounding relaxation", lp)
    support = rank[lp.x > 1e-8] if lp.success else rank
    if not lp.success:
        logger.warning("[income_balance] using all switches, relaxation failed: %s", lp.message)
    for size in (3500, 12000, len(rank)):
        ix = np.union1d(support, rank[:size])
        model = LinearConstraint(sparse.csc_matrix(vectors[ix].T), missing - tolerance, missing + tolerance)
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
    error = _InfeasibleSwitches if sol.status == 2 else ValueError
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
    for col in np.flatnonzero(missing[:-1]):
        direction = np.sign(missing[col])
        available = np.maximum(0, direction * changes[:, col]).sum()
        if available >= abs(missing[col]):
            continue
        values = direction * hard[:, col]
        offer = _offer_improvements(values, rows, group, first, weights, selected, proposal)
        logger.info("[income_balance] adding %d same-profile offers for margin %d", offer.sum(), col)
        changes[offer] = hard[proposal[offer]] - hard[selected[offer]]
    return changes


def select(rows, slots, hard, totals, *, seed, tolerance, soft=None, strength=None,
           prior=None, node_limit=20000, maxiter=100000):
    """Systematically sample each profile, then repair counts with integer switches."""
    first = np.unique(rows, return_index=True)[1]
    if prior is None:
        prior = np.ones(len(rows))
    if prior.shape != rows.shape or not np.isfinite(prior).all() or (prior <= 0).any():
        raise ValueError("Invalid MiD household weights")
    if soft is None and np.all(hard == hard[first[rows]]):
        if np.any(np.abs(slots @ hard[first] - totals) > tolerance):
            raise ValueError("Fixed profiles cannot meet the income target")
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
    if np.any(np.abs(missing) > tolerance):
        changes = _cover_missing_switches(hard, missing, rows, group, first, x, selected, proposal)
        try:
            switch = _repair(changes, missing, tolerance, node_limit=node_limit, maxiter=maxiter)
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
            switch = _repair(changes, missing, tolerance, node_limit=node_limit, maxiter=maxiter)
        selected[switch] = proposal[switch]
    if np.any(np.abs(hard[selected].sum(axis=0) - totals) > tolerance):
        raise ValueError("Integer household selection violated a protected margin")
    logger.info("[income_balance] rounding switches=%d", len(switch))
    # Systematic sampling yields sorted donor IDs. Randomise the slot order
    # independently for each profile without consuming the sampling stream.
    for index in np.flatnonzero(slots > 1):
        block = selected[start[index]:start[index] + slots[index]]
        np.random.default_rng([seed, 1, int(index)]).shuffle(block)
    return selected


def spread_copies(ids, frozen, donors, district, *, minimum, cap, seed,
                  node_limit=20000, maxiter=100000):
    """Replace duplicates to guard diversity without changing any fine income count.

    Each candidate slot is used once at most. Each unused donor can enter once.
    Spare capacity on represented donors permits compensating district moves.
    """
    start = pd.concat([ids, frozen]).value_counts()
    if len(start) >= minimum and start.max() <= cap:
        return ids
    high = start[start > cap]
    extra = ids[ids.duplicated(keep="first")]
    unused = donors.index.difference(start.index)
    # Match first on income. Use remaining repeated households for balancing moves.
    a = extra.reset_index()
    a.columns = ["slot", "donor"]
    a = a.join(donors[["grid", "size_h", "y"]], on="donor")
    a["freq"] = a.donor.map(start)
    a = a.sort_values("freq", ascending=False, kind="stable")
    b = (
        donors.loc[unused, ["grid", "size_h", "y"]]
        .rename_axis("H_ID")
        .sample(frac=1, random_state=seed)
        .reset_index()
    )
    strata = ["grid", "size_h"]

    def pair_on(df, offers, keys):
        return df.assign(rank=df.groupby(keys).cumcount()).merge(
            offers.assign(rank=offers.groupby(keys).cumcount()),
            on=keys + ["rank"],
            suffixes=("_from", "_to"),
        )

    primary = pair_on(a, b, strata + ["y"])
    rest = a[~a.slot.isin(primary.slot)]
    # Match other slots to one alternative per unused household and to spare
    # copies of already represented donors, excluding those at the cap.
    other = pair_on(rest, b[~b.H_ID.isin(primary.H_ID)], strata)
    rest = rest[~rest.slot.isin(other.slot)]
    spare = start[start < cap]
    count = np.minimum(cap - spare.values, spare.values)
    opts = (
        donors.loc[np.repeat(spare.index.values, count), strata]
        .rename_axis("H_ID")
        .sample(frac=1, random_state=seed)
        .reset_index()
    )
    balance = pair_on(rest, opts, strata)
    pair = pd.concat([primary.assign(add=1), other.assign(add=1), balance.assign(add=0)], ignore_index=True)
    pair = pair[pair.donor != pair.H_ID].reset_index(drop=True)
    if pair.empty or not pair.slot.is_unique or not pair.loc[pair["add"] == 1, "H_ID"].is_unique:
        raise ValueError("Invalid replacement candidates for the donor diversity guard")
    old = pair.donor.values
    new = pair.H_ID.values
    # Compare district contributions and all fine income classes.
    midpoint = np.sort(donors.y.unique())

    def features(ident):
        return np.column_stack(
            [
                district.loc[ident].values,
                np.eye(len(midpoint), dtype=int)[np.searchsorted(midpoint, donors.y.loc[ident].to_numpy())],
            ]
        )

    gain = features(new) - features(old)
    # Prefer removing copies from the most frequently repeated donors.
    min_new = max(0, minimum - len(start))
    # A conservative reward for reducing the number of repeated pairs.
    removals = pair.groupby("donor").cumcount()
    additions = pair.groupby("H_ID").cumcount()
    weights = (pair["freq"] - removals - pair.H_ID.map(start).fillna(0) - additions - 1).to_numpy(dtype=float)
    M = sparse.csc_matrix(gain.T)
    A = sparse.vstack(
        [
            M,
            sparse.csr_matrix(pair["add"].to_numpy()[None, :]),
            sparse.csr_matrix((old[:, None] == high.index.values).T.astype(float)),
        ],
        format="csc",
    )
    lb = np.r_[np.zeros(M.shape[0]), min_new, high.values - cap]
    ub = np.r_[np.zeros(M.shape[0]), min_new, np.full(len(high), np.inf)]
    Aineq = A[M.shape[0] + 1 :]
    lp = linprog(
        -weights,
        A_eq=A[: M.shape[0] + 1],
        b_eq=lb[: M.shape[0] + 1],
        A_ub=-Aineq,
        b_ub=-lb[M.shape[0] + 1 :],
        bounds=(0, 1),
        options={"maxiter": maxiter},
    )
    _log_solver("diversity relaxation", lp)
    if not lp.success:
        raise ValueError(f"No continuous donor diversity solution: {lp.message}")
    reduced = np.union1d(np.where(lp.x > 1e-8)[0], np.argsort(lp.lower.marginals, kind="stable")[:5000])
    sol = milp(
        -weights[reduced],
        integrality=1,
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(A[:, reduced], lb, ub),
        options={"node_limit": node_limit, "mip_rel_gap": 0.02},
    )
    _log_solver("diversity repair", sol)
    if sol.x is None:
        raise ValueError(f"No integer donor diversity solution: {sol.message}")
    mask = reduced[sol.x > 0.5]
    logger.info("[income_balance] diversity switches=%d", len(mask))
    if gain[mask].sum(axis=0).any():
        raise ValueError("Donor diversity repair changed district controls or income classes")
    result = ids.copy()
    result.loc[pair.slot.values[mask]] = new[mask]
    end = pd.concat([result, frozen]).value_counts()
    if end.max() > cap or len(end) < minimum:
        raise ValueError("Donor diversity repair missed the baseline donor count or copy cap")
    return result
