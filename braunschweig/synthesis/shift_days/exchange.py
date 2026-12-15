"""Workplace exchange inside origin zone and distance band towards shift places (issue #709, ADR-0219 decision 10).

Pure rules of the exchange of ADR-0219 decision 10; the synpp plumbing, the joins, the weights table and the reports
live in :mod:`braunschweig.synthesis.shift_days.workplace_exchange_stage`.

Nobody's day changes: the exchange only swaps the workplaces of two persons of the same CELL. A cell is the origin
zone of the assignment, the commute-distance band of the commute-day state and the side of the far-class bound of
the assignment (:func:`cell_of`). One row of ``workers`` is one person and one workplace SLOT (a building with
thirty workers supplies thirty slots).

Per cell and per class in the order of ``work_time_classes.SHIFT_CLASSES`` (evening, late, early):

1. ``n`` = persons of the cell with the class.
2. The class can be served only by a SERVICEABLE slot: one that is still free (in no pair) and whose occupant has
   the class itself or the class ``other``. A slot held by another shift class cannot be given up.
3. ``n`` of those slots with a positive class weight are drawn without replacement, with probability proportional
   to the weight (successive sampling, drawn as the ``n`` smallest keys ``E / w`` with ``E`` standard exponential,
   Efraimidis and Spirakis 2006). Fewer than ``n`` such slots: all of them are drawn.
4. A person with the class on a drawn slot stays; that slot is out of every later draw.
5. Each other person with the class (by ``person_id``) is paired with the first person of class ``other`` on a drawn
   slot (by ``person_id``) for whom both new commutes stay in the cell's band and on the same side of the far
   threshold of the commute-day state (``state.is_far_commute``, the strict greater-than of the state draw); the
   far side of the assignment holds by construction, because both slots belong to the same cell. No fitting
   partner leaves the person where the assignment put them; they are listed in ``attrs["no_partner"]`` with the
   reason (:data:`REASON_TOO_FEW_SLOTS`, :data:`REASON_DISTANCE_RULES`, :data:`REASON_PARTNER_TAKEN`).

Reserved slots at the shift sites (issue #709 part 2; the reservations come from
``site_floors.allocate_site_floors`` on :func:`cell_supply`). In a cell and class with reservations, step 3 changes:

3a. Before any weighted draw of the cell, the reserved slots of ALL classes are picked, classes in the order above
    and, per class, sites in sorted order: among the slots at the site whose occupant has the class or the class
    ``other``, with a positive class weight and not reserved for an earlier class, first the slots whose occupant
    has the class (by ``person_id``), then the rest of the reservation by the weighted draw of step 3 among the
    site's slots held by ``other``. A reservation is cut to the slots present. So a free slot serves one class only,
    as in the allocation, and a later class's reservation is drawn whenever its slots exist.
3b. In the pass of each class, the remaining ``n`` minus its reserved slots are drawn as in step 3 among the
    candidates reserved for no class still to come (the site's other slots included).
5'. In the pairing, the persons of class ``other`` on reserved slots are offered before those on the other drawn
    slots (each group by ``person_id``), so that a pair the distance rules reject costs an ordinary slot first.
    With ``optimize_reservations``, solve the compatible pairs of that class jointly on these same draws.
    Maximise served reservations, then the total number of pairs, then agreement with the original pairing.
    Classify shortages from all partners committed by that solution, independent of reporting order.

A cell without any reservation draws exactly as before: not one additional random number, the same order of
partners, the same pairs. In a cell with a reservation for some class, every class draws differently from before
(the reserved slots are picked first and kept out of the other draws), also a class without a reservation of its
own. Nobody's day changes for a floor; the floor only decides which workplaces are swapped.

The draw of a cell uses its own generator, seeded with ``random_seed + SEED_OFFSET`` and the SHA-256 digest of the
cell key, and works on the cell's rows sorted by ``person_id``: the result does not depend on the row order of the
input nor on which other cells exist.

The distance of a commute is the one of the commute-day state (``state.assigned_distance_class``): the straight line
between home and workplace in metres (EPSG:25832), divided by 1000 and multiplied by the detour factor. The band is
``commute_day_state_reference.classify_commute_distance`` with ``topcode_km=None`` on that distance
(:func:`distance_band`, which returns the class index and -1 where that function returns ``None``).
"""
from __future__ import annotations

import hashlib
import logging
from typing import Sequence

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from braunschweig.calibration.work_time_classes import SHIFT_CLASSES
from braunschweig.synthesis.commute_day.state import is_far_commute

logger = logging.getLogger(__name__)

_LOG_TAG = "[workplace exchange]"

#: Added to the pipeline's ``random_seed`` for the draws of the exchange (own stream, no collision with another
#: stage that uses the same base seed).
SEED_OFFSET = 90421
OTHER = "other"
WEIGHT_COLUMN = {name: "weight_" + name for name in SHIFT_CLASSES}
WORKER_COLUMNS = ("person_id", "origin_zone", "location_id", "has_place", "work_time_class", "weight_early",
                  "weight_late", "weight_evening", "home_x", "home_y", "work_x", "work_y", "far_side")
PAIR_COLUMNS = ["person_id_a", "person_id_b", "shift_class"]
NO_PARTNER_COLUMNS = ["person_id", "shift_class", "n_fitting_partners", "reason", "cell"]
#: Columns of a reservation table (``site_floors.RESERVATION_COLUMNS``).
RESERVATION_COLUMNS = ["cell", "shift_class", "site_id", "reserved"]
#: ``attrs["reserved"]`` of :func:`exchange_pairs`: per reservation the slots actually reserved in the cell (``drawn``)
#: and, of those, the slots a person of the class ends on (``paired``: holders who stay plus paired partners).
RESERVED_RESULT_COLUMNS = RESERVATION_COLUMNS + ["drawn", "paired"]
#: ``places.NO_SITE``, repeated here so the pure rules need no import of the places module.
NO_SITE = ""

#: No partner was left after the joint assignment, or at this person's turn in a sequential pass.
REASON_TOO_FEW_SLOTS = "too_few_slots"
#: Partners were left, but none of the persons of class ``other`` on a drawn slot ever fitted the distance rules.
REASON_DISTANCE_RULES = "distance_rules"
#: Partners were left, but all fitting partners were assigned to other people.
REASON_PARTNER_TAKEN = "partner_taken"
REASONS = (REASON_TOO_FEW_SLOTS, REASON_DISTANCE_RULES, REASON_PARTNER_TAKEN)


def _require_columns(frame: pd.DataFrame, columns, what: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError("%s %s lacks the column(s) %s" % (_LOG_TAG, what, missing))


def _check_edges(band_edges_km: Sequence[float]) -> np.ndarray:
    edges = np.asarray(band_edges_km, dtype=float)
    if len(edges) < 2 or edges[0] != 0.0 or edges[-1] != np.inf or np.any(np.diff(edges) <= 0):
        raise ValueError("%s band edges must rise strictly from 0 to inf, got %r" % (_LOG_TAG, list(band_edges_km)))
    return edges


def commute_distance_km(home_x, home_y, work_x, work_y, detour_factor: float) -> np.ndarray:
    """Routed commute distance in km: straight line in metres / 1000 x detour factor (``state.assigned_distance_class``).

    ``sqrt(dx * dx + dy * dy)`` is the planar point distance GEOS computes, in the same order of operations as the
    commute-day state, so a distance on a band edge falls on the same side in both.
    """
    dx = np.asarray(work_x, dtype=float) - np.asarray(home_x, dtype=float)
    dy = np.asarray(work_y, dtype=float) - np.asarray(home_y, dtype=float)
    return np.sqrt(dx * dx + dy * dy) / 1000.0 * float(detour_factor)


def distance_band(distance_km, band_edges_km: Sequence[float]) -> np.ndarray:
    """Band index of each distance; -1 for a missing or non-positive distance.

    With ``commute_day_state_reference.COMMUTE_CLASS_EDGES_KM`` the index points into ``COMMUTE_CLASS_LABELS`` and
    agrees with ``classify_commute_distance(km, topcode_km=None)`` (left-inclusive classes; ``None`` is -1).
    """
    edges = _check_edges(band_edges_km)
    km = np.asarray(distance_km, dtype=float)
    band = np.digitize(np.where(np.isfinite(km), km, 0.0), edges[1:-1])
    return np.where(np.isfinite(km) & (km > 0.0), band, -1).astype(int)


def cell_of(workers: pd.DataFrame) -> pd.Series:
    """Cell key of every row: ``origin_zone``, the band of the present commute (column ``band``, see
    :func:`prepare_workers`) and ``far_side``, joined as one string.
    """
    _require_columns(workers, ("origin_zone", "band", "far_side"), "the frame of cell_of")
    far = np.where(workers["far_side"].astype(bool).to_numpy(), "far", "near")
    return pd.Series([str(zone) + "|" + str(int(band)) + "|" + side
                      for zone, band, side in zip(workers["origin_zone"], workers["band"], far)],
                     index=workers.index, name="cell")


def prepare_workers(workers: pd.DataFrame, *, band_edges_km: Sequence[float], far_threshold_km: float,
                    detour_factor: float) -> pd.DataFrame:
    """The rows with a place, with ``distance_km``, ``band``, ``far_threshold_side`` and ``cell`` added.

    Raises on a missing column, a duplicated ``person_id``, a missing ``has_place`` or class, a class outside
    ``SHIFT_CLASSES + ('other',)`` and a negative or missing weight of a row with a place.
    """
    _require_columns(workers, WORKER_COLUMNS, "workers")
    if workers["person_id"].duplicated().any():
        raise ValueError("%s person id(s) %s appear twice among the workers"
                         % (_LOG_TAG, workers["person_id"][workers["person_id"].duplicated()].tolist()[:5]))
    if workers["has_place"].isna().any():
        raise ValueError("%s has_place is missing for %d worker(s)" % (_LOG_TAG, int(workers["has_place"].isna().sum())))
    frame = workers.loc[workers["has_place"].astype(bool).to_numpy()].copy()
    unknown = sorted(set(frame["work_time_class"].astype(str)) - set(SHIFT_CLASSES) - {OTHER})
    if unknown or frame["work_time_class"].isna().any():
        raise ValueError("%s work-time class(es) %s are not in %s" % (_LOG_TAG, unknown, SHIFT_CLASSES + (OTHER,)))
    for column in WEIGHT_COLUMN.values():
        weight = frame[column].astype(float)
        if weight.isna().any() or (weight < 0).any() or np.isinf(weight).any():
            raise ValueError("%s %s must be finite and non-negative for every worker with a place" % (_LOG_TAG, column))
    frame["distance_km"] = commute_distance_km(frame["home_x"], frame["home_y"], frame["work_x"], frame["work_y"],
                                               detour_factor)
    frame["band"] = distance_band(frame["distance_km"], band_edges_km)
    frame["far_threshold_side"] = is_far_commute(frame["distance_km"], far_threshold_km)
    frame["cell"] = cell_of(frame)
    return frame


def _cell_generator(cell: str, random_seed: int) -> np.random.Generator:
    words = np.frombuffer(hashlib.sha256(cell.encode("utf-8")).digest()[:16], dtype="<u4")
    return np.random.default_rng([int(random_seed) + SEED_OFFSET] + [int(word) for word in words])


def _draw(candidates: np.ndarray, weight: np.ndarray, n: int, rng: np.random.Generator) -> np.ndarray:
    """``n`` of ``candidates`` without replacement, proportional to ``weight`` (all when there are not more)."""
    if len(candidates) <= n:
        return candidates
    keys = rng.standard_exponential(len(candidates)) / weight[candidates]
    return np.sort(candidates[np.argsort(keys, kind="stable")[:n]])


def _draw_reserved(name: str, candidates: np.ndarray, weight: np.ndarray, work_class: np.ndarray,
                   site_id: np.ndarray, reservations: dict, rng: np.random.Generator) -> list:
    """Step 3a: ``[(site_id, reserved, slots drawn for the site)]`` per site of ``reservations`` (sorted)."""
    taken = np.zeros(len(work_class), dtype=bool)
    out = []
    for site in sorted(reservations):
        reserved = reservations[site]
        at_site = candidates[(site_id[candidates] == site) & ~taken[candidates]]
        own = at_site[work_class[at_site] == name][:reserved]  # rows are sorted by person_id
        rest = reserved - len(own)
        others = at_site[work_class[at_site] == OTHER]
        drawn_other = _draw(others, weight, rest, rng) if rest > 0 else others[:0]
        site_drawn = np.sort(np.concatenate([own, drawn_other]))
        taken[site_drawn] = True
        out.append((site, reserved, site_drawn))
    return out


def _reserve_all_classes(cell: str, group: pd.DataFrame, work_class: np.ndarray, reservations: dict,
                         rng: np.random.Generator) -> dict:
    """Step 3a for every class of the cell before any weighted draw: ``{shift_class: [(site_id, reserved, rows)]}``.

    Classes in the order of ``SHIFT_CLASSES``; the candidates of a class are the rows whose occupant has the class or
    the class ``other``, with a positive class weight, not yet reserved for an earlier class. A class without persons
    in the cell reserves nothing (its reservation is reported with ``drawn`` 0). Raises when the reservations of a
    class exceed its persons in the cell.
    """
    site_id = group["site_id"].astype(str).to_numpy()
    taken = np.zeros(len(group), dtype=bool)
    out = {}
    for name in SHIFT_CLASSES:
        class_reservations = reservations.get(name)
        n_holders = int((work_class == name).sum())
        if not class_reservations or not n_holders:
            continue
        total = sum(class_reservations.values())
        if total > n_holders:
            raise ValueError("%s cell %s reserves %d slots for class %s, which has only %d persons there"
                             % (_LOG_TAG, cell, total, name, n_holders))
        weight = group[WEIGHT_COLUMN[name]].to_numpy(float)
        candidates = np.flatnonzero(((work_class == name) | (work_class == OTHER)) & (weight > 0) & ~taken)
        by_site = _draw_reserved(name, candidates, weight, work_class, site_id, class_reservations, rng)
        for _, _, rows in by_site:
            taken[rows] = True
        out[name] = by_site
    return out


def _reservation_assignment(feasible: np.ndarray, n_reserved: int) -> np.ndarray:
    """Maximise served reservations, then all pairs. Keep the greedy solution on ties.

    Reserved partners occupy the first columns. An invalid edge has score zero
    and only pads a partial matching. One more reservation outweighs every
    possible change in total pairs. Rows and columns already have stable order.
    """
    greedy = np.full(len(feasible), -1, dtype=int)
    available = np.ones(feasible.shape[1], dtype=bool)
    for row, fits in enumerate(feasible):
        options = np.flatnonzero(fits & available)
        if options.size:
            greedy[row] = options[0]
            available[options[0]] = False
    limit = min(feasible.shape)
    if not available[:n_reserved].any() and (greedy >= 0).sum() == limit:
        return greedy
    score = feasible.astype(float)
    score[:, :n_reserved] *= limit + 2
    matched = np.flatnonzero(greedy >= 0)
    score[matched, greedy[matched]] += 1.0 / (limit + 1)
    rows, cols = linear_sum_assignment(score, maximize=True)
    result = np.full(len(feasible), -1, dtype=int)
    valid = feasible[rows, cols]
    result[rows[valid]] = cols[valid]
    return result


def _exchange_in_cell(cell: str, group: pd.DataFrame, rng: np.random.Generator, edges: np.ndarray,
                      far_threshold_km: float, detour_factor: float, out: dict,
                      reservations: dict | None = None, optimize_reservations: bool = False) -> None:
    """Run the passes of all classes in one cell (rows sorted by ``person_id``) and append to ``out``.

    ``reservations``: ``{shift_class: {site_id: reserved}}`` of this cell, or ``None`` (today's draw)."""
    person = group["person_id"].to_numpy()
    work_class = group["work_time_class"].astype(str).to_numpy()
    home_x, home_y = group["home_x"].to_numpy(float), group["home_y"].to_numpy(float)
    work_x, work_y = group["work_x"].to_numpy(float), group["work_y"].to_numpy(float)
    far_side = group["far_side"].astype(bool).to_numpy()
    far_threshold_side = group["far_threshold_side"].to_numpy(bool)
    band = int(group["band"].iloc[0])
    free = np.ones(len(group), dtype=bool)  # in no pair and not holding a person served by an earlier class
    reserved_by_class = _reserve_all_classes(cell, group, work_class, reservations, rng) if reservations else {}
    # rows reserved for a class whose pass has not run yet: out of every weighted draw before that pass
    pending = np.zeros(len(group), dtype=bool)
    for by_site in reserved_by_class.values():
        for _, _, rows in by_site:
            pending[rows] = True

    for name in SHIFT_CLASSES:
        holders = np.flatnonzero(work_class == name)
        if not len(holders):
            continue
        weight = group[WEIGHT_COLUMN[name]].to_numpy(float)
        serviceable = free & ((work_class == name) | (work_class == OTHER))
        candidates = np.flatnonzero(serviceable & (weight > 0))
        if name in reserved_by_class:
            by_site = reserved_by_class[name]
            reserved_rows = np.sort(np.concatenate([rows for _, _, rows in by_site])).astype(int)
            pending[reserved_rows] = False
            on_reserved = np.zeros(len(group), dtype=bool)
            on_reserved[reserved_rows] = True
            remaining = len(holders) - len(reserved_rows)
            rest = candidates[~on_reserved[candidates] & ~pending[candidates]]
            drawn_rest = _draw(rest, weight, remaining, rng) if remaining > 0 else rest[:0]
            drawn = np.sort(np.concatenate([reserved_rows, drawn_rest]))
            # step 5': partners on reserved slots first, then the other drawn partners (each by person_id)
            partners = np.concatenate([reserved_rows[work_class[reserved_rows] == OTHER],
                                       drawn_rest[work_class[drawn_rest] == OTHER]])
        else:
            by_site = []
            # a cell without any reservation has no pending row: exactly today's draw
            drawn = _draw(candidates[~pending[candidates]], weight, len(holders), rng)
            partners = drawn[work_class[drawn] == OTHER]
        on_drawn = np.zeros(len(group), dtype=bool)
        on_drawn[drawn] = True
        stays = holders[on_drawn[holders]]
        free[stays] = False
        seekers = holders[~on_drawn[holders]]
        used = np.zeros(len(partners), dtype=bool)
        n_pairs = 0

        def compatible(i):
            new_a = commute_distance_km(home_x[i], home_y[i], work_x[partners], work_y[partners], detour_factor)
            new_b = commute_distance_km(home_x[partners], home_y[partners], work_x[i], work_y[i], detour_factor)
            return ((distance_band(new_a, edges) == band) & (distance_band(new_b, edges) == band)
                    & (is_far_commute(new_a, far_threshold_km) == far_threshold_side[i])
                    & (is_far_commute(new_b, far_threshold_km) == far_threshold_side[partners])
                    & (far_side[partners] == far_side[i]))

        assignment = None
        if optimize_reservations and by_site and len(seekers) and on_reserved[partners].any():
            feasible = np.stack([compatible(i) for i in seekers])
            assignment = _reservation_assignment(feasible, int(on_reserved[partners].sum()))
            # The joint pass has already committed even the pairs reported after an unmatched row.
            used[assignment[assignment >= 0]] = True
        for row, i in enumerate(seekers):
            if assignment is None:
                fit = compatible(i)
                options = np.flatnonzero(fit & ~used)
                j = int(options[0]) if options.size else -1
                if j >= 0:
                    used[j] = True
            else:
                fit = feasible[row]
                j = assignment[row]
            if j >= 0:
                free[i] = free[partners[j]] = False
                out["pairs"].append((person[i], person[partners[j]], name))
                n_pairs += 1
                continue
            if used.all():
                reason = REASON_TOO_FEW_SLOTS
            elif not fit.any():
                reason = REASON_DISTANCE_RULES
            else:
                reason = REASON_PARTNER_TAKEN
            out["no_partner"].append((person[i], name, int(fit.sum()), reason, cell))
        out["drawn_stays"].extend((person[i], name) for i in stays)
        # the slots the class can choose from: its candidates without those held back for a class still to come
        n_candidates = int((~pending[candidates]).sum())
        out["cells"].append((cell, name, len(holders), n_candidates, len(drawn), len(stays), n_pairs,
                             len(seekers) - n_pairs, max(len(holders) - len(drawn), 0)))
        if by_site:
            paired_partner = np.zeros(len(group), dtype=bool)
            paired_partner[partners[used]] = True
            for site, reserved, rows in by_site:
                ends_with_class = (work_class[rows] == name) | paired_partner[rows]
                out["reserved"][(cell, name, site)] = (reserved, len(rows), int(ends_with_class.sum()))


def cell_supply(workers: pd.DataFrame, *, band_edges_km: Sequence[float], far_threshold_km: float,
                detour_factor: float) -> tuple:
    """The inputs of ``site_floors.allocate_site_floors``: ``(holders, own_slots, other_slots)``.

    On the frame of :func:`prepare_workers` (``workers`` also needs ``site_id``, :data:`NO_SITE` at no site):

    * ``holders``: ``cell, shift_class, persons``, the persons of each class of ``SHIFT_CLASSES`` per cell (rows with
      at least one person).
    * ``own_slots``: ``cell, shift_class, site_id, slots``, rows at a site whose occupant has the class and a
      positive weight of that class there (a class whose weight at the row is 0 has no slot there).
    * ``other_slots``: ``cell, site_id, slots``, rows at a site whose occupant has the class ``other`` and a positive
      weight of at least one class there. A class with weight 0 at such a row would find the slot missing in
      :func:`exchange_pairs`, which cuts the reservation to the slots present; the stage therefore reserves nothing
      for a class whose shift-place weight is 0.

    Only rows at a site (``site_id != NO_SITE``) are listed as slots.
    """
    _require_columns(workers, ("site_id",), "workers")
    frame = prepare_workers(workers, band_edges_km=band_edges_km, far_threshold_km=far_threshold_km,
                            detour_factor=detour_factor)
    if frame["site_id"].isna().any():
        raise ValueError("%s site_id is missing for %d worker(s) with a place; a row at no site carries %r"
                         % (_LOG_TAG, int(frame["site_id"].isna().sum()), NO_SITE))
    work_class = frame["work_time_class"].astype(str)
    site = frame["site_id"].astype(str)
    at_site = site != NO_SITE
    in_class = work_class.isin(SHIFT_CLASSES)
    holders = frame[in_class].groupby(["cell", "work_time_class"], sort=True).size() \
        .rename("persons").reset_index().rename(columns={"work_time_class": "shift_class"})
    own_weight = pd.Series(0.0, index=frame.index)
    for name in SHIFT_CLASSES:
        mask = work_class == name
        own_weight[mask] = frame.loc[mask, WEIGHT_COLUMN[name]].astype(float)
    own = frame[at_site & in_class & (own_weight > 0)]
    own_slots = own.groupby(["cell", "work_time_class", "site_id"], sort=True).size().rename("slots").reset_index() \
        .rename(columns={"work_time_class": "shift_class"})
    any_weight = (frame[list(WEIGHT_COLUMN.values())].astype(float) > 0).any(axis=1)
    other = frame[at_site & (work_class == OTHER) & any_weight]
    other_slots = other.groupby(["cell", "site_id"], sort=True).size().rename("slots").reset_index()
    holders = holders[["cell", "shift_class", "persons"]].astype({"persons": np.int64})
    own_slots = own_slots[["cell", "shift_class", "site_id", "slots"]].astype({"slots": np.int64})
    other_slots = other_slots[["cell", "site_id", "slots"]].astype({"slots": np.int64})
    logger.info("%s supply for the site floors: %d slots at sites held by a shift class with a positive weight, %d "
                "held by class other, in %d cells", _LOG_TAG, int(own_slots["slots"].sum()),
                int(other_slots["slots"].sum()), frame.loc[at_site, "cell"].nunique())
    return holders, own_slots, other_slots


def _reservations_by_cell(site_reservations: pd.DataFrame) -> dict:
    """``{cell: {shift_class: {site_id: reserved}}}``; raises on a missing column, an unknown class, a duplicated
    key or a count that is not a non-negative whole number. Rows with ``reserved == 0`` are dropped."""
    _require_columns(site_reservations, RESERVATION_COLUMNS, "the site reservations")
    frame = site_reservations[RESERVATION_COLUMNS]
    if frame[["cell", "shift_class", "site_id"]].isna().any().any():
        raise ValueError("%s the site reservations miss a cell, class or site" % _LOG_TAG)
    unknown = sorted(set(frame["shift_class"].astype(str)) - set(SHIFT_CLASSES))
    if unknown:
        raise ValueError("%s the site reservations name the class(es) %s; allowed: %s" % (_LOG_TAG, unknown,
                                                                                         SHIFT_CLASSES))
    if frame.duplicated(subset=["cell", "shift_class", "site_id"]).any():
        raise ValueError("%s the site reservations list a cell, class and site twice" % _LOG_TAG)
    reserved = pd.to_numeric(frame["reserved"], errors="coerce").to_numpy(dtype=float)
    if (~np.isfinite(reserved) | (reserved < 0) | (reserved != np.floor(reserved))).any():
        raise ValueError("%s a reservation must be a non-negative whole number" % _LOG_TAG)
    if (frame["site_id"].astype(str) == NO_SITE).any():
        raise ValueError("%s a reservation names no site" % _LOG_TAG)
    out: dict = {}
    for cell, name, site, value in zip(frame["cell"].astype(str), frame["shift_class"].astype(str),
                                       frame["site_id"].astype(str), reserved.astype(np.int64)):
        if value > 0:
            out.setdefault(cell, {}).setdefault(name, {})[site] = int(value)
    return out


def _rate(count: int, total: int) -> str:
    return "%d/%d (%.1f%%)" % (count, total, 100.0 * count / total) if total else "%d/0 (n/a)" % count


def _log_reserved(reserved: pd.DataFrame, no_partner: pd.DataFrame) -> None:
    """Per class: reserved, drawn, paired (rates), reserved slots not drawn, drawn slots left without a person of the
    class, and the persons without a partner by reason in the cells with a reservation of the class."""
    for name in SHIFT_CLASSES:
        rows = reserved[reserved["shift_class"] == name]
        n_reserved, n_drawn, n_paired = (int(rows[column].sum()) for column in ("reserved", "drawn", "paired"))
        open_ = no_partner[(no_partner["shift_class"] == name) & no_partner["cell"].isin(set(rows["cell"]))]
        logger.info("%s %s: reserved slots %d; drawn %s of the reserved (not drawn %s: too few slots at the site in "
                    "the cell); with a person of the class %s of the drawn (left without one %s); in the cells with a "
                    "reservation %d persons without a partner %s", _LOG_TAG, name, n_reserved,
                    _rate(n_drawn, n_reserved), _rate(n_reserved - n_drawn, n_reserved), _rate(n_paired, n_drawn),
                    _rate(n_drawn - n_paired, n_drawn), len(open_), no_partner_counts(open_)[name])


def exchange_pairs(workers: pd.DataFrame, *, band_edges_km: Sequence[float], far_threshold_km: float,
                   detour_factor: float, random_seed: int,
                   site_reservations: pd.DataFrame | None = None, optimize_reservations: bool = False) -> pd.DataFrame:
    """The pairs of the exchange (see the module docstring for the rules).

    Parameters
    ----------
    workers : pandas.DataFrame
        One row per person with a workplace: ``person_id, origin_zone, location_id, has_place, work_time_class,
        weight_early, weight_late, weight_evening, home_x, home_y, work_x, work_y, far_side`` (coordinates in
        metres; ``far_side``: the workplace lies beyond the far-class bound of the assignment from the origin zone's
        mean home). Rows without a place take no part.
    band_edges_km, far_threshold_km, detour_factor
        The distance classes, the far threshold (km, strict greater-than) and the detour factor of the commute-day
        state.
    random_seed : int
        The pipeline seed; the draws use ``random_seed + SEED_OFFSET`` and the cell key.
    site_reservations : pandas.DataFrame or None
        :data:`RESERVATION_COLUMNS` (``site_floors.allocate_site_floors``): slots at a site reserved for persons of
        a class in a cell (steps 3a, 3b and 5' of the module docstring); ``workers`` then needs ``site_id``. ``None``
        or no row for a cell: that cell draws as without reservations. The reservations of a cell and class must not
        exceed its persons of the class (raises).
    optimize_reservations : bool
        Solve compatible pairs jointly where there are drawn reservations held by ordinary workers.

    Returns
    -------
    pandas.DataFrame
        ``person_id_a`` (the person with the class), ``person_id_b`` (the person of class ``other`` whose workplace
        ``a`` takes), ``shift_class``. ``attrs``: ``no_partner`` (``person_id, shift_class, n_fitting_partners,
        reason, cell``: persons with a class on no drawn slot without a partner; ``n_fitting_partners`` counts the
        partners on the drawn slots that fitted before the pass), ``drawn_stays`` (``person_id, shift_class``:
        persons whose own slot was drawn), ``cells`` (per cell and class: persons, serviceable slots with a
        positive weight, drawn slots, stays, pairs, open persons, shortage of slots) and ``reserved``
        (:data:`RESERVED_RESULT_COLUMNS`, one row per positive reservation; empty without reservations).
    """
    edges = _check_edges(band_edges_km)
    by_cell = None
    if site_reservations is not None:
        _require_columns(workers, ("site_id",), "workers")
        by_cell = _reservations_by_cell(site_reservations)
    frame = prepare_workers(workers, band_edges_km=edges, far_threshold_km=far_threshold_km,
                            detour_factor=detour_factor)
    out = {"pairs": [], "no_partner": [], "drawn_stays": [], "cells": [], "reserved": {}}
    # every positive reservation is reported, also one whose cell or class has nobody (drawn 0)
    for cell, classes in (by_cell or {}).items():
        for name, sites in classes.items():
            for site, value in sites.items():
                out["reserved"][(cell, name, site)] = (value, 0, 0)
    for cell, group in frame.groupby("cell", sort=True):
        group = group.sort_values("person_id", kind="mergesort").reset_index(drop=True)
        _exchange_in_cell(cell, group, _cell_generator(cell, random_seed), edges, far_threshold_km, detour_factor,
                          out, (by_cell or {}).get(cell), optimize_reservations)
    pairs = pd.DataFrame(out["pairs"], columns=PAIR_COLUMNS)
    order = {name: index for index, name in enumerate(SHIFT_CLASSES)}
    reserved = pd.DataFrame([key + value for key, value in
                             sorted(out["reserved"].items(), key=lambda item: (order[item[0][1]], item[0][0],
                                                                               item[0][2]))],
                            columns=RESERVED_RESULT_COLUMNS)
    pairs.attrs["reserved"] = reserved.astype({"reserved": np.int64, "drawn": np.int64, "paired": np.int64})
    pairs.attrs["no_partner"] = pd.DataFrame(out["no_partner"], columns=NO_PARTNER_COLUMNS)
    pairs.attrs["drawn_stays"] = pd.DataFrame(out["drawn_stays"], columns=["person_id", "shift_class"])
    pairs.attrs["cells"] = pd.DataFrame(out["cells"], columns=[
        "cell", "shift_class", "persons", "serviceable_positive_slots", "drawn_slots", "stays", "pairs", "open",
        "slot_shortage"])
    logger.info("%s %d workers with a place in %d cells: %d pairs %s, %d without a partner %s", _LOG_TAG, len(frame),
                frame["cell"].nunique(), len(pairs), pairs["shift_class"].value_counts().to_dict(),
                len(pairs.attrs["no_partner"]), no_partner_counts(pairs.attrs["no_partner"]))
    if by_cell:
        _log_reserved(pairs.attrs["reserved"], pairs.attrs["no_partner"])
    return pairs


def no_partner_counts(no_partner: pd.DataFrame) -> dict:
    """``{class: {reason: persons}}`` over every class of ``SHIFT_CLASSES`` and every reason (zeros included)."""
    counts = {name: {reason: 0 for reason in REASONS} for name in SHIFT_CLASSES}
    for (name, reason), size in no_partner.groupby(["shift_class", "reason"]).size().items():
        counts[name][reason] = int(size)
    return counts


def final_locations(workers: pd.DataFrame, pairs: pd.DataFrame) -> pd.Series:
    """``location_id`` of every person after the pairs are applied (indexed by ``person_id``)."""
    location = pd.Series(workers["location_id"].to_numpy(), index=workers["person_id"].to_numpy())
    after = location.copy()
    a, b = pairs["person_id_a"].to_numpy(), pairs["person_id_b"].to_numpy()
    after.loc[a] = location.loc[b].to_numpy()
    after.loc[b] = location.loc[a].to_numpy()
    return after


def swap_permutation(person_ids: pd.Series, pairs: pd.DataFrame) -> np.ndarray:
    """Row positions such that ``frame.iloc[permutation]`` gives every row the workplace of its pair partner.

    Raises when a person of a pair is not in ``person_ids`` or appears in two pairs.
    """
    position = pd.Series(np.arange(len(person_ids)), index=person_ids.to_numpy())
    if not position.index.is_unique:
        raise ValueError("%s the work frame names a person twice" % _LOG_TAG)
    members = np.concatenate([pairs["person_id_a"].to_numpy(), pairs["person_id_b"].to_numpy()])
    if len(set(members.tolist())) != len(members):
        raise ValueError("%s a person takes part in two pairs" % _LOG_TAG)
    missing = sorted(set(members.tolist()) - set(position.index))
    if missing:
        raise ValueError("%s pair member(s) %s are not in the work frame" % (_LOG_TAG, missing[:5]))
    permutation = np.arange(len(person_ids))
    pos_a = position.loc[pairs["person_id_a"].to_numpy()].to_numpy()
    pos_b = position.loc[pairs["person_id_b"].to_numpy()].to_numpy()
    permutation[pos_a], permutation[pos_b] = pos_b, pos_a
    return permutation


def expected_share_free_draw(workers: pd.DataFrame, *, band_edges_km: Sequence[float], far_threshold_km: float,
                             detour_factor: float) -> dict:
    """Per class the share of its persons with a place at shift places that a free draw by the weights would give.

    Every person of the class draws one slot of their cell with replacement, proportional to the class weight over
    the slots that are serviceable for the class in the ORIGINAL assignment (occupant of the class or of class
    ``other``), without the distance rules, the order of the classes or the pairing. A cell without such a slot with
    a positive weight keeps its persons where they are. ``workers`` needs ``is_shift_place`` besides
    :data:`WORKER_COLUMNS`. The fitted weight is a ratio of rates; this share is what it would mean without the
    constraints of the exchange, shown next to what the exchange reaches.
    """
    _require_columns(workers, ("is_shift_place",), "workers")
    frame = prepare_workers(workers, band_edges_km=band_edges_km, far_threshold_km=far_threshold_km,
                            detour_factor=detour_factor)
    shares = {}
    for name in SHIFT_CLASSES:
        expected, persons = 0.0, 0
        for _, group in frame.groupby("cell", sort=True):
            n = int((group["work_time_class"] == name).sum())
            if not n:
                continue
            serviceable = group["work_time_class"].isin([name, OTHER]).to_numpy()
            weight = group[WEIGHT_COLUMN[name]].to_numpy(float) * serviceable
            shift = group["is_shift_place"].astype(bool).to_numpy()
            if weight.sum() > 0:
                expected += n * weight[shift].sum() / weight.sum()
            else:
                expected += float(shift[group["work_time_class"].to_numpy() == name].sum())
            persons += n
        shares[name] = expected / persons if persons else float("nan")
    return shares
