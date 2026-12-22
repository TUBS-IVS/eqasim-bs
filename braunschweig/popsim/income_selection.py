"""Fit and round whole-household multiplicities inside exact grid/size groups.

Each candidate belongs to one group (rows contiguous, in slot-count order).
The hard matrix has one column per margin. Every hard margin is an integer
count, met exactly after rounding; no margin has a tolerance. Soft goals are
counts too, each with its own penalty weight.
"""

import heapq
import logging
from collections import deque

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, linprog, milp, minimize

logger = logging.getLogger(__name__)
# Nearest target classes a source class of the diversity repair is offered first. A source
# that used them up gets twice as many, until it sees every target class of its profile.
OFFERS_PER_SOURCE = 16
# Source classes per block of the distance matrix; memory grows with block x target classes.
DISTANCE_BLOCK = 512
# Nearest compensating offers the integer repair of the diversity step sees first.
COMPENSATING_OFFERS = 2000


def _log_solver(name, solution, miss=logging.WARNING):
    """Log a solve; ``miss`` is the level of an unsuccessful one."""
    logger.log(miss if solution.status else logging.INFO, "[income_balance] %s status=%s gap=%s: %s",
               name, solution.status, getattr(solution, "mip_gap", None), solution.message)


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


def _repair(changes, missing, *, node_limit=20000, maxiter=100000, miss=logging.WARNING):
    """Group identical switches. A continuous relaxation identifies rare essential moves.

    Every margin is an integer count that the selected switches must close exactly.
    A switch costs one plus the absolute change it makes over all margins. ``miss`` is
    the log level of an unsuccessful solve: a caller that will retry with more switches
    passes INFO, because that miss is an expected step and no finding.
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
    _log_solver("rounding relaxation", lp, miss)
    support = rank[lp.x > 1e-8] if lp.success else rank
    if not lp.success:
        logger.log(miss, "[income_balance] using all switches, relaxation failed: %s", lp.message)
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
        _log_solver("integer repair", sol, miss)
        if sol.x is not None:
            take = np.zeros(len(count), dtype=int)
            take[ix] = np.rint(sol.x).astype(int)
            order = np.argsort(which, kind="stable")
            return order[np.arange(len(order)) - (count.cumsum() - count)[which[order]] < take[which[order]]]
        if len(ix) == len(rank):
            break
        logger.log(miss, "[income_balance] expanding %d/%d switches: %s", len(ix), len(rank), sol.message)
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


def _row_classes(matrix):
    """Number equal integer rows by exact byte equality."""
    matrix = np.ascontiguousarray(matrix, dtype=np.int64)
    return pd.factorize(matrix.view(f"S{matrix.strides[0]}").ravel())[0]


def _by_source(rows):
    """Yield source class, slots, donors and copy levels of ``rows`` per class, keeping their order."""
    if rows.empty:
        return
    source = rows.source.to_numpy()
    columns = rows.slot.to_numpy(), rows.donor.to_numpy(), rows.level.to_numpy()
    order = np.argsort(source, kind="stable")
    for part in np.split(order, np.flatnonzero(np.diff(source[order])) + 1):
        yield (source[part[0]], *(column[part] for column in columns))


class _ReplacementPool:
    """Repeated slots and replacement donors in the profiles that hold repeated donors.

    Donors with equal margins form one class, so equal donors need no enumeration.
    A source class holds the repeated slots of donors with equal margins in one
    profile. A target class holds the donors with room that share a profile, the
    margins and the kind (unused, or represented below the copy limit). It hands
    out its members heaviest first, an unused donor once and a represented one up
    to the limit. Remaining ties follow a seeded order.

    Cost for one district: the distances take O(sum over profiles of S * T * m) for
    S source classes, T target classes and m margins, in blocks of DISTANCE_BLOCK
    source rows (memory O(DISTANCE_BLOCK * T)). A source class keeps its nearest
    OFFERS_PER_SOURCE target classes and recomputes its row, O(T * m), with twice
    as many when they run out, at most log2(T) times. The passes take O(R log S)
    heap operations for R repeated slots, the compensating offers O(R * K) for the
    K target classes on a shortlist.
    """

    def __init__(self, ids, start, donors, margins, *, cap, seed):
        rng = np.random.RandomState(seed)
        copies = ids.value_counts()
        profile = donors.groupby(["grid", "size_h"]).ngroup()
        profile = profile[profile.isin(profile.loc[copies.index[copies > 1]])]
        profile = profile.iloc[rng.permutation(len(profile))]
        vectors = margins.loc[profile.index].to_numpy(dtype=float)
        total = start.reindex(profile.index, fill_value=0).to_numpy()
        frame = pd.DataFrame({
            "profile": profile.to_numpy(), "margins": _row_classes(vectors), "add": total == 0,
            "room": np.where(total == 0, 1, cap - total), "row": np.arange(len(profile)),
            "weight": donors.prior.loc[profile.index].to_numpy(dtype=float)}, index=profile.index)
        targets = frame[frame.room > 0].sort_values("weight", ascending=False, kind="stable")
        # Members of one target class are contiguous, heaviest first; t_next points at the
        # member that is handed out next, t_end behind the last.
        group = pd.factorize(pd.MultiIndex.from_frame(targets[["profile", "margins", "add"]]))[0]
        targets = targets.iloc[np.argsort(group, kind="stable")]
        group = np.sort(group, kind="stable")
        self.ids = targets.index.to_numpy()
        self.room = targets.room.to_numpy().copy()
        self.weight = targets.weight.to_numpy()
        self.t_next = np.searchsorted(group, np.arange(group.max() + 1 if len(group) else 0))
        self.t_end = np.r_[self.t_next[1:], len(group)].astype(int)
        first = targets.iloc[self.t_next]
        self.t_add = first["add"].to_numpy()
        self.t_vector = vectors[first.row.to_numpy()]
        self.t_norm = np.square(self.t_vector).sum(axis=1)
        self.t_top = first.weight.to_numpy()
        # Target classes per profile: all of them, and the unused ones for passes that add donors.
        # groupby().indices returns positions, which equal class numbers only for all classes.
        profiles, unused = first.profile.to_numpy(), np.flatnonzero(self.t_add)
        self.p_targets = {False: pd.Series(profiles).groupby(profiles).indices,
                          True: {p: unused[i] for p, i in pd.Series(profiles[unused]).groupby(profiles[unused]).indices.items()}}
        # Repeated slots, the most copied donors first (copies left at that removal).
        repeated = ids[ids.duplicated(keep="first")]
        info = frame.loc[repeated.to_numpy()]
        source, keys = pd.factorize(pd.MultiIndex.from_arrays([info.profile.to_numpy(), info.margins.to_numpy()]))
        level = start.loc[repeated.to_numpy()].to_numpy() - repeated.groupby(repeated).cumcount().to_numpy()
        self.slots = pd.DataFrame(
            {"slot": repeated.index, "donor": repeated.to_numpy(), "level": level, "source": source,
             "tie": rng.permutation(len(repeated)), "used": False}, index=repeated.index,
        ).sort_values(["level", "tie"], ascending=[False, True], kind="stable")
        rows = pd.Series(info.row.to_numpy()).groupby(source).first()
        self.s_vector = vectors[rows.to_numpy()]
        self.s_profile = np.asarray(keys.get_level_values(0), dtype=int)
        self.s_tie = rng.permutation(len(keys))
        self.offers = {}

    def _shortlist(self, gap, classes, k):
        """The ``k`` nearest classes and all tied with the last; at equal distance the heaviest first."""
        if k < len(gap):
            keep = gap <= np.partition(gap, k - 1)[k - 1]
            gap, classes = gap[keep], classes[keep]
        order = np.lexsort([-self.t_top[classes], gap])
        return classes[order], gap[order]

    def _targets(self, source, add_only):
        return self.p_targets[add_only].get(self.s_profile[source], np.zeros(0, dtype=int))

    def _prepare(self, sources, add_only):
        """Shortlist the nearest target classes of every source class that has none yet.

        ``add_only`` keeps a separate shortlist of unused donors only.
        """
        todo = pd.Series([s for s in sources if (s, add_only) not in self.offers], dtype=int)
        for _, group in todo.groupby(self.s_profile[todo.to_numpy()]):
            classes = self._targets(group.iloc[0], add_only)
            for block in np.array_split(group.to_numpy(), len(group) // DISTANCE_BLOCK + 1):
                x = self.s_vector[block]
                gaps = np.square(x).sum(axis=1)[:, None] + self.t_norm[classes] - 2 * (x @ self.t_vector[classes].T)
                for source, gap in zip(block, gaps):
                    self.offers[source, add_only] = (
                        *self._shortlist(gap, classes, OFFERS_PER_SOURCE), OFFERS_PER_SOURCE)

    def _extend(self, source, add_only):
        """Double a shortlist of ``source``; False once it holds every target class it may use."""
        classes, gap, k = self.offers[source, add_only]
        every = self._targets(source, add_only)
        if len(classes) == len(every):
            return False
        x = self.s_vector[source]
        more, more_gap = self._shortlist(x @ x + self.t_norm[every] - 2 * (self.t_vector[every] @ x), every, 2 * k)
        # Every class beyond the old shortlist is farther than all of it, so appending keeps the order.
        fresh = ~np.isin(more, classes)
        self.offers[source, add_only] = (np.r_[classes, more[fresh]], np.r_[gap, more_gap[fresh]], 2 * k)
        return True

    def _open(self, target):
        return self.t_next[target] < self.t_end[target]

    def _take(self, target):
        i = self.t_next[target]
        self.room[i] -= 1
        if not self.room[i]:
            self.t_next[target] += 1
        return self.ids[i]

    def _candidate(self, source, pointer, add_only):
        """Nearest open target class of ``source`` from its pass pointer on, or None."""
        while True:
            classes, gap, _ = self.offers[source, add_only]
            i = pointer.get(source, 0)
            while i < len(classes) and not self._open(classes[i]):
                i += 1
            pointer[source] = i
            if i < len(classes):
                return classes[i], gap[i]
            if not self._extend(source, add_only):
                return None

    def assign(self, rows, *, add_only, absent, until_added):
        """Replace the slots in ``rows``, the nearest replacement over all source classes first.

        At equal distance remove copies of the most copied donor and add the heaviest
        donor. ``add_only`` admits unused donors only; ``until_added`` stops once no
        donor is missing. Returns (slot, old donor, new donor) triples and the donors
        still missing.
        """
        queues = {source: deque(zip(slots, donors, levels)) for source, slots, donors, levels in _by_source(rows)}
        self._prepare(list(queues), add_only)
        pointer, heap, pairs = {}, [], []

        def key(source):
            found = self._candidate(source, pointer, add_only)
            if found is None:
                return None
            target, gap = found
            return gap, -queues[source][0][2], -self.weight[self.t_next[target]], self.s_tie[source]

        for source in queues:
            first = key(source)
            if first is not None:
                heapq.heappush(heap, (first, source))
        while heap and not (until_added and not absent):
            stale, source = heapq.heappop(heap)
            fresh = key(source)
            if fresh is None:
                continue
            if fresh != stale:
                heapq.heappush(heap, (fresh, source))
                continue
            target = self.offers[source, add_only][0][pointer[source]]
            slot, donor, _ = queues[source].popleft()
            pairs.append((slot, donor, self._take(target)))
            absent = max(0, absent - int(self.t_add[target]))
            if queues[source]:
                heapq.heappush(heap, (key(source), source))
        self.slots.loc[[slot for slot, _, _ in pairs], "used"] = True
        return pairs, absent

    def compensating(self):
        """One offer per unused repeated slot from its shortlist, never at distance zero.

        Successive slots of a source class take successive target classes, so the
        integer repair sees different changes. Each target keeps within its room, so
        any subset of the offers is admissible. Nearest offers first.
        """
        rows = self.slots[~self.slots.used]
        self._prepare(rows.source.unique(), False)
        offers = []
        for source, slots, donors, _ in _by_source(rows):
            classes, gap, _ = self.offers[source, False]
            usable = classes[gap > 0]
            for n, (slot, donor) in enumerate(zip(slots, donors)):
                for step in range(len(usable)):
                    target = usable[(n + step) % len(usable)]
                    if self._open(target):
                        offers.append((gap[classes == target][0], slot, donor, self._take(target)))
                        break
                else:
                    break
        offers.sort(key=lambda offer: offer[0])
        return [offer[1:] for offer in offers]


def spread_copies(ids, frozen, donors, district, *, minimum, cap, seed, district_code,
                  node_limit=20000, maxiter=100000):
    """Meet the donor-count and copy limits with few household replacements.

    Replace one copy per missing donor or copy above the limit. A removed surplus
    copy goes to a missing donor where possible. Then restore all district and
    fine income counts with the cheapest compensating moves. Size and grid
    profile of every slot stay the same.

    The limits guard diversity and are no controls. If the offers or the solver
    limits give no solution, warn with the shortfall and return the given
    assignment, whose margins are already verified. ``district_code`` names the
    home district in the log.
    """
    start = pd.concat([ids, frozen]).value_counts()
    surplus = (start - cap)[start > cap]
    min_new = max(0, minimum - len(start))
    if not min_new and surplus.empty:
        return ids

    def keep(reason):
        logger.warning(
            "[income_balance] %s: kept the preceding assignment, %d donors short of %d and %d copies above "
            "the limit of %d: %s", district_code, min_new, minimum, surplus.sum(), cap, reason)
        return ids

    if not ids.duplicated().any():
        return keep("no repeated household to replace")
    # District contributions plus one count per fine income class, each restored exactly.
    margins = district.join(pd.get_dummies(donors.y).astype(int))
    pool = _ReplacementPool(ids, start, donors, margins, cap=cap, seed=seed)
    left = surplus.copy()

    def surplus_slots():
        rows = pool.slots[~pool.slots.used & pool.slots.donor.isin(left.index[left > 0])]
        return rows[rows.groupby("donor").cumcount().to_numpy() < left.reindex(rows.donor).to_numpy()]

    required, absent = [], min_new
    # A surplus copy to a missing donor, a surplus copy to any donor, a missing donor from any repeat.
    for rows, add_only in ((surplus_slots, True), (surplus_slots, False), (lambda: pool.slots[~pool.slots.used], True)):
        if add_only and not absent:
            continue
        found, absent = pool.assign(rows(), add_only=add_only, absent=absent, until_added=add_only)
        for _, donor, _ in found:
            if donor in left.index:
                left[donor] -= 1
        required += found
    if absent or (left > 0).any():
        return keep("too few replacement candidates in the grid profiles")

    def gain(pairs):
        return margins.loc[[new for _, _, new in pairs]].to_numpy() - margins.loc[[old for _, old, _ in pairs]].to_numpy()

    chosen = list(required)
    residual = -gain(required).sum(axis=0)
    if residual.any():
        offers = pool.compensating()
        if not offers:
            return keep("no compensating replacement in the grid profiles")
        # The nearest offers change the fewest margins; all of them only if those fail.
        for size in sorted({min(COMPENSATING_OFFERS, len(offers)), len(offers)}):
            try:
                # A miss of the nearest offers is an expected step while all offers are still to come.
                moves = _repair(gain(offers[:size]), residual, node_limit=node_limit, maxiter=maxiter,
                                miss=logging.INFO if size < len(offers) else logging.WARNING)
                break
            except _NoSwitches as error:
                if size == len(offers):
                    return keep(error)
                logger.info("[income_balance] no compensation among the %d nearest of %d offers, trying all: %s",
                            size, len(offers), error)
        chosen += [offers[i] for i in moves]
    logger.info("[income_balance] %s diversity: %d replacements for %d missing donors and %d surplus copies, "
                "%d compensating moves", district_code, len(required), min_new, surplus.sum(),
                len(chosen) - len(required))
    if gain(chosen).sum(axis=0).any():
        raise ValueError("Donor diversity repair changed district controls or income classes")
    result = ids.copy()
    result.loc[[slot for slot, _, _ in chosen]] = [new for _, _, new in chosen]
    end = pd.concat([result, frozen]).value_counts()
    if end.max() > cap or len(end) < minimum:
        raise ValueError("Donor diversity repair missed the baseline donor count or copy cap")
    return result
