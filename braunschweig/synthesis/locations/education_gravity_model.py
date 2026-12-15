"""Capacity-constrained distance-decay assignment for school-age pupils.

The doubly-constrained Furness balancing is the rectangular generalisation of
``braunschweig.gravity.model.evaluate_gravity`` (square N x N): pupils are rows
(production target 1 each -> everyone is placed), schools are columns (attraction
target = capacity scaled to the pupil count -> schools fill in proportion to real
Schuelerplaetze). The distance-decay friction shapes who-goes-where within that.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial.distance import cdist

# Fallback share above which the per-call log line is prefixed "WARNING: ".
# A handful of out-of-radius pupils/students is expected at the catchment edge;
# a large share signals a mis-calibrated radius or slope (the primary
# distance-decay / capacity model is then NOT what placed most items).
FALLBACK_WARN_SHARE = 0.10


def _log_fallback(label, n_total, n_fallback, fallback_name):
    """Emit a single PRIMARY-vs-FALLBACK observability line for one assignment
    call. ``label`` identifies the call site (e.g. an education level), ``n_total``
    is the number of assigned items, ``n_fallback`` the count that took the
    fallback path, and ``fallback_name`` names the fallback (e.g.
    "nearest-school"). The line is prefixed "WARNING: " when the fallback share
    exceeds ``FALLBACK_WARN_SHARE`` so a mis-calibrated radius/slope is visible
    in the run log. Returns the integer fallback count for convenience."""
    n_total = int(n_total)
    n_fallback = int(n_fallback)
    n_primary = n_total - n_fallback
    share = (n_fallback / n_total) if n_total > 0 else 0.0
    primary_pct = (100.0 * n_primary / n_total) if n_total > 0 else 0.0
    fallback_pct = 100.0 * share
    prefix = "WARNING: " if share > FALLBACK_WARN_SHARE else ""
    print("%s[%s] primary %d/%d (%.1f%%), %s fallback %d (%.1f%%)"
          % (prefix, label, n_primary, n_total, primary_pct,
             fallback_name, n_fallback, fallback_pct))
    return n_fallback


def balance_doubly_constrained(production, attraction, friction,
                               max_iterations=50, tolerance=1e-3):
    """Rectangular doubly-constrained gravity balancing.

    production: (R,) row targets; attraction: (C,) column targets (sum should
    equal sum(production)); friction: (R, C) >= 0. Returns flow T (R, C) whose
    row sums approach ``production`` and column sums approach ``attraction``.
    """
    production = np.asarray(production, dtype=float)
    attraction = np.asarray(attraction, dtype=float)
    friction = np.asarray(friction, dtype=float)

    a = np.ones(friction.shape[0])
    b = np.ones(friction.shape[1])
    for _ in range(int(max_iterations)):
        denom_r = friction @ (b * attraction)
        a = np.divide(1.0, denom_r, out=np.zeros_like(denom_r),
                      where=denom_r > 0)
        denom_c = friction.T @ (a * production)
        b = np.divide(1.0, denom_c, out=np.zeros_like(denom_c),
                      where=denom_c > 0)
        # Convergence residuals are computed from matrix-vector products instead
        # of the full R x C flow matrix (which used to be rebuilt every
        # iteration just to sum its rows/columns). For the flow matrix
        # T = (a*production)[:,None] * friction * (b*attraction)[None,:] formed
        # from the *current* a and b:
        #   T.sum(axis=1) = (a*production) * (friction @ (b*attraction))
        #   T.sum(axis=0) = (b*attraction) * (friction.T @ (a*production))
        #                 = (b*attraction) * denom_c
        # The column sum reuses denom_c (built from the current a). The row sum
        # needs a fresh matvec with the *updated* b -- note this is NOT
        # (a*production)*denom_r, because denom_r used the previous b, whereas T
        # is built with the new b; using denom_r would understate the residual
        # and change the iteration count. These two expressions are exactly
        # T.sum(axis=1) / T.sum(axis=0) of the old per-iteration T, so the
        # tolerance check is bit-identical without materialising T.
        row_sum = (a * production) * (friction @ (b * attraction))
        col_sum = (b * attraction) * denom_c
        row_err = np.max(np.abs(row_sum - production))
        col_err = np.max(np.abs(col_sum - attraction))
        if max(row_err, col_err) < tolerance:
            break
    # Build the dense flow matrix once, after convergence (or max_iterations),
    # from the final scaling factors -- identical to the old final-iteration T.
    T = (a * production)[:, None] * friction * (b * attraction)[None, :]
    return T


def _draw_from_rows(T, rng):
    """One column index per row, drawn proportional to that row of the balanced
    flow matrix T (doubly-constrained probabilities)."""
    totals = T.sum(axis=1, keepdims=True)
    totals[totals == 0] = 1.0
    cdf = np.cumsum(T / totals, axis=1)
    u = rng.random_sample(size=T.shape[0])
    return (u[:, None] > cdf).sum(axis=1).clip(max=T.shape[1] - 1)


def childcare_options(ages, sites):
    """Eligible sites before the distance cutoff, or None for the legacy catalogue."""
    if "min_age" not in sites:
        return None
    age = np.asarray(ages)[:, None]
    allowed = ((age >= sites.min_age.to_numpy()) & (age <= sites.max_age.to_numpy())
               & (sites.capacity.to_numpy() > 0))
    if not allowed.any(axis=1).all():
        raise ValueError("No age-eligible childcare facility for at least one child")
    return allowed


def childcare_mass(friction, capacity, max_iterations, tolerance):
    """Only decrease attraction when expected demand exceeds the available size."""
    size = np.asarray(capacity, dtype=float)
    weight = size.copy()
    for _ in range(max_iterations):
        denominator = friction @ weight
        if (denominator <= 0).any():
            raise ValueError("No positive childcare choice weight")
        pressure = friction.T @ (1.0 / denominator)
        updated = np.minimum(weight, np.divide(size, pressure, out=weight.copy(), where=pressure > 0))
        change = np.max(weight - updated)
        weight = updated
        if change <= tolerance:
            break
    return friction * weight


def repair_kita_choices(choices, ages, allowed, sites, retained=((), ()), *, distances=None, report=None):
    """Keep feasible draws. Augment only when a shared establishment or age limit binds.

    Retained members are immutable (point positions, ages). Each call represents one
    ledger, day visits or memberships. Unknown limits impose no physical ceiling.
    """
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import maximum_flow

    choices = np.asarray(choices, dtype=int).copy()
    ages = np.asarray(ages)
    n = len(choices)
    points = sites.establishment_id
    keys = points.drop_duplicates()
    index = {key: i for i, key in enumerate(keys)}
    group = points.map(index).to_numpy()
    cols = ["limit_total", "limit_u3", "limit_age3_5"]
    fixed, fixed_age = (np.asarray(x, dtype=int) for x in retained)
    limits = sites.drop_duplicates("establishment_id")[cols].fillna(n + len(fixed)).to_numpy(int)
    if (len(ages) != n or allowed.shape != (n, len(sites)) or (choices < -1).any()
            or (choices >= len(sites)).any() or (fixed < 0).any() or (fixed >= len(sites)).any()
            or len(fixed) != len(fixed_age)):
        raise ValueError("Invalid childcare assignment inputs")
    bands = np.where(ages < 3, 1, 2)
    np.add.at(limits[:, 0], group[fixed], -1)
    np.add.at(limits, (group[fixed], np.where(fixed_age < 3, 1, 2)), -1)
    if (limits < 0).any():
        raise ValueError("Retained childcare memberships exceed verified places")

    # Retain the initial draw in the caller's seeded order. A vacancy has no cost.
    for i, j in enumerate(choices):
        if j < 0:
            continue
        if not allowed[i, j]:
            raise ValueError("Ineligible initial childcare choice")
        row = limits[group[j]]
        if row[0] and row[bands[i]]:
            row[0] -= 1
            row[bands[i]] -= 1
        else:
            choices[i] = -1
    initially_blocked = choices < 0
    if report is not None:
        report.update(blocked=int(initially_blocked.sum()), reassigned=0)
    for i in np.flatnonzero(initially_blocked):
        available = (limits[:, 0] > 0) & (limits[:, bands[i]] > 0)
        options = np.flatnonzero(allowed[i] & available[group])
        if len(options):
            j = options[0] if distances is None else options[distances[i, options].argmin()]
            choices[i] = j
            limits[group[j], 0] -= 1
            limits[group[j], bands[i]] -= 1
    blocked = np.flatnonzero(choices < 0)
    if not len(blocked):
        return choices

    # Residual network. Each establishment has a total node and two age nodes.
    # Reverse arcs let a flexible member vacate a place for a more constrained one.
    parent = n + 3 * np.arange(len(keys))
    source = n + 3 * len(keys)
    sink = source + 1
    movable = (choices < 0) | sites.limit_total.notna().to_numpy()[choices]
    i, j = np.nonzero(allowed & movable[:, None])
    slots = parent[group[j]] + bands[i]
    assigned = np.flatnonzero((choices >= 0) & movable)
    used = parent[group[choices[assigned]]] + bands[assigned]
    alt = (choices[i] < 0) | (group[j] != group[choices[i]])
    arcs = np.unique(np.column_stack((i[alt], slots[alt])), axis=0)
    edges = [(source, p, 1) for p in blocked]
    edges.extend((p, a, 1) for p, a in arcs)
    edges.extend((a, p, 1) for a, p in zip(used, assigned))
    edges.extend((p, sink, places) for p, places in zip(parent, limits[:, 0]))
    load = np.bincount(used, minlength=sink + 1)
    for band in (1, 2):
        edges.extend((p + band, p, places) for p, places in zip(parent, limits[:, band]))
        edges.extend((p, p + band, load[p + band]) for p in parent)
    rows, cols, values = zip(*edges)
    graph = csr_matrix((values, (rows, cols)), shape=(sink + 1, sink + 1))
    flow = maximum_flow(graph, source, sink)
    if flow.flow_value < len(blocked):
        raise ValueError(f"kindergarten: shortfall {len(blocked) - flow.flow_value} under verified "
                         "limits, retained memberships and eligible distances")
    moves = flow.flow[:n, n:source].tocoo()
    if report is not None:
        # Count each child once, even if a greedy replacement moves again.
        report["reassigned"] = int(((moves.data > 0) & ~initially_blocked[moves.row]).sum())
    for person, slot, value in zip(moves.row, moves.col, moves.data):
        if value > 0:
            options = np.flatnonzero(allowed[person] & (group == slot // 3))
            choices[person] = options[0] if distances is None else options[distances[person, options].argmin()]
    return choices


def assign_by_capacity_gravity(pupil_xy, school_xy, capacity, slope,
                               max_radius_km, max_iterations, tolerance, rng,
                               label="education_gravity", eligible=None, childcare=None, kita_report=None):
    """Assign one destination per pupil using distance and capacity.

    With ``childcare=(sites, ages)``, reduce attraction only under excess
    demand, then repair the draw against verified age and shared limits.
    Sites may remain empty. Other callers use the balanced draw below.

    Builds a friction matrix from distance-decay, scales school attraction
    targets to the pupil count (so column sums match capacity proportions),
    runs Furness balancing (``balance_doubly_constrained``) to satisfy both
    the per-pupil row constraint (everyone is placed exactly once) and the
    per-school column constraint (schools fill in proportion to their real
    Schuelerplaetze), then draws each pupil's school proportional to the
    balanced flow row. This is the doubly-constrained guarantee that prevents
    a tiny-capacity school from absorbing all nearby pupils ("no 2-vs-10000").

    pupil_xy: (R, 2) metric coords; school_xy: (C, 2); capacity: (C,) > 0;
    slope: decay (1/km, negative) -- scalar OR per-pupil array of length R so
        pupils in different RegioStaR-7 home areas decay at their own rate;
    max_radius_km: candidate cutoff;
    eligible: optional pupil by school mask, binding even for the nearest fallback;
    label: identifies the call site in the PRIMARY-vs-FALLBACK log line
        (e.g. an education level). Returns
    (choice (R,) school index, fallback (R,) bool = no candidate in radius).

    Both draws use eligible destinations within ``max_radius_km``.
    The fallback selects the nearest eligible destination for
    pupils with no school in range. Both the per-call counts and the share are
    logged via ``_log_fallback`` so the fallback rate is observable in the run
    log (WARNING-prefixed above ``FALLBACK_WARN_SHARE``).
    """
    d_km = cdist(pupil_xy, school_xy) / 1000.0
    n_pupils = int(pupil_xy.shape[0])

    # slope may be a scalar (same decay for all pupils) or a per-pupil vector
    # (length n_pupils) so pupils in different RegioStaR-7 home areas decay at
    # their own rate. Normalise to a column vector for broadcasting; a wrong-
    # length vector raises here, which is the desired guard.
    slope_vec = np.broadcast_to(np.asarray(slope, dtype=float),
                                (n_pupils,)).reshape(-1, 1)

    friction = np.where(d_km <= max_radius_km, np.exp(slope_vec * d_km), 0.0)
    if eligible is not None:
        friction[~eligible] = 0.0
        d_km[~eligible] = np.inf

    fallback = friction.sum(axis=1) == 0
    if fallback.any():
        rows = np.where(fallback)[0]
        nearest = np.argmin(d_km[rows], axis=1)
        friction[rows, nearest] = np.exp(
            slope_vec[rows, 0] * d_km[rows, nearest])

    if childcare is not None:
        # A site's size influences each choice. No prescribed column sum or minimum occupancy.
        sites, ages = childcare
        mass = childcare_mass(friction, capacity, max_iterations, tolerance)
        choice = _draw_from_rows(mass, rng)
        bad = mass[np.arange(n_pupils), choice] <= 0
        if bad.any():
            if not (mass[bad] > 0).any(axis=1).all():
                raise ValueError("No positive childcare choice weight")
            choice[bad] = mass[bad].argmax(axis=1)
        _log_fallback(label, n_pupils, int(fallback.sum()), "nearest-school")
        report = {} if kita_report is None else kita_report
        choice = repair_kita_choices(choice, ages, mass > 0, sites, distances=d_km, report=report)
        affected = report["blocked"] + report["reassigned"]
        report.update(draws=n_pupils, repair_share=affected / n_pupils if n_pupils else 0.)
        _log_fallback(label, n_pupils, affected,
                      "capacity repair (%d blocked, %d reassigned)" % (report["blocked"], report["reassigned"]))
        return choice, fallback

    # Scale attraction so that column targets sum to the pupil count, preserving
    # capacity proportions: each school's target = n_pupils * cap_j / sum(cap).
    capacity = np.asarray(capacity, dtype=float)
    attraction = n_pupils * capacity / capacity.sum()
    production = np.ones(n_pupils)

    T = balance_doubly_constrained(production, attraction, friction,
                                   max_iterations=max_iterations,
                                   tolerance=tolerance)
    # Traceability: report how well the balancing met both margins (a large
    # col residual means some schools could not be filled to capacity within
    # the radius -- a slope/radius calibration signal), plus the fallback count.
    row_err = float(np.max(np.abs(T.sum(axis=1) - production)))
    col_err = float(np.max(np.abs(T.sum(axis=0) - attraction)))
    print("[%s] %d pupils, %d schools: Furness residual "
          "row=%.3g col=%.3g"
          % (label, n_pupils, friction.shape[1], row_err, col_err))
    # PRIMARY (in-radius doubly-constrained draw) vs FALLBACK (nearest-school)
    # observability: count and log the share that took the nearest-school path.
    _log_fallback(label, n_pupils, int(fallback.sum()), "nearest-school")
    choice = _draw_from_rows(T, rng)
    if eligible is not None:
        # A zero uniform or a CDF ending just below one can hit a zero-mass endpoint.
        bad = T[np.arange(n_pupils), choice] <= 0
        if bad.any():
            if not (T[bad] > 0).any(axis=1).all():
                raise ValueError("Childcare draw has a row without eligible probability mass")
            choice[bad] = T[bad].argmax(axis=1)
    return choice, fallback


def assign_by_decay(pupil_xy, school_xy, weight, slope, max_radius_km, rng,
                    label="university"):
    """Singly-constrained gravity draw: each pupil picks a destination with
    probability proportional to ``weight_j * exp(slope * d_ij)`` among
    destinations within ``max_radius_km`` (nearest-destination fallback when
    none are in range). Unlike the doubly-constrained school model there is NO
    capacity balancing -- used for universities, where far institutions' large
    enrollment is mostly non-resident and only the distance decay should govern
    how far the local tail commutes.

    The "primary" path is the in-radius weighted distance-decay draw; the
    fallback is the nearest-campus assignment for students with no campus in
    range. ``label`` names the call site in the PRIMARY-vs-FALLBACK log line.
    The count and share are logged via ``_log_fallback`` (WARNING-prefixed above
    ``FALLBACK_WARN_SHARE``) so the fallback rate is observable in the run log.
    """
    d_km = cdist(pupil_xy, school_xy) / 1000.0
    weight = np.asarray(weight, dtype=float)
    attract = weight[None, :] * np.exp(slope * d_km)
    attract = np.where(d_km <= max_radius_km, attract, 0.0)

    none_in_radius = attract.sum(axis=1) == 0
    if none_in_radius.any():
        rows = np.where(none_in_radius)[0]
        nearest = np.argmin(d_km[rows], axis=1)
        attract[rows, :] = 0.0
        attract[rows, nearest] = 1.0

    # PRIMARY (in-radius weighted decay draw) vs FALLBACK (nearest-campus)
    # observability: count and log the share that took the nearest-campus path.
    _log_fallback(label, attract.shape[0], int(none_in_radius.sum()),
                  "nearest-campus")

    totals = attract.sum(axis=1, keepdims=True)
    cdf = np.cumsum(attract / totals, axis=1)
    u = rng.random(size=attract.shape[0])
    return (u[:, None] > cdf).sum(axis=1).clip(max=attract.shape[1] - 1)


def assign_by_radius(pupil_xy, school_xy, weight, radius_m, rng,
                     label="radius_sampler"):
    """Capacity-weighted draw within ``radius_m`` (nearest fallback). Mirrors the
    existing eqasim_common education sampler; used for kindergarten + university.

    The "primary" path is the capacity-weighted draw among facilities within
    ``radius_m``; the fallback is the nearest-facility assignment for pupils with
    none in range. The count and share are logged via ``_log_fallback``
    (WARNING-prefixed above ``FALLBACK_WARN_SHARE``) under ``label`` so the
    fallback rate is observable in the run log."""
    from sklearn.neighbors import KDTree

    tree = KDTree(school_xy)
    nearest = tree.query(pupil_xy, return_distance=False).flatten()
    candidates = tree.query_radius(pupil_xy, radius_m)
    weight = np.asarray(weight, dtype=float)

    u = rng.random_sample(size=len(candidates))
    choice = np.empty(len(candidates), dtype=int)
    n_fallback = 0
    for k in range(len(candidates)):
        idx = candidates[k]
        if len(idx) == 0:
            choice[k] = nearest[k]
            n_fallback += 1
            continue
        w = weight[idx]
        cdf = np.cumsum(w) / np.sum(w)
        choice[k] = idx[np.count_nonzero(u[k] > cdf)]
    # PRIMARY (in-radius weighted draw) vs FALLBACK (nearest-facility)
    # observability: count and log the share that took the nearest path.
    _log_fallback(label, len(candidates), n_fallback, "nearest-facility")
    return choice
