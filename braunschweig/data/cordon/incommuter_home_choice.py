"""Home municipality and entry gate of external employees, drawn from the workplace.

``incommuter_origins.incommuter_origin_homes`` draws the home Gemeinde inside the home Kreis by population alone,
although the workplace is known. This module draws it from the official municipality flows where the weight table of
``scripts/build_incommuter_origin_weights.py`` has them, and otherwise from population times a distance rule. Reasons,
evidence and decisions: ADR-0261.

The gate is drawn after the home, because a gate drawn from the Kreis alone leaves many ways home - gate - workplace
far longer than the direct way.

Pure functions, no I/O except :func:`load_weights`; deterministic given ``rng``. Distances are straight lines in
EPSG:25832, in km.

Fallbacks, counted and logged as primary and fallback rates:

- table draw (primary) versus distance rule only (``rule_only``): the workplace Gemeinde or the home Kreis has no rows;
  a high share raises (:data:`KEY_RULE_ONLY_MAX_SHARE`);
- in-ring home (primary) versus ``far``: the Kreis has no Gemeinde in the ring, the caller must place those persons;
- :func:`draw_homes_by_distance` (students, a caller-given weight): distance rule (primary) versus population alone
  (``population_only``): every candidate of a person had weight 0.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig.data.csv_header import read_header_value

_log = logging.getLogger(__name__)

_TABLE_COLUMNS = ("dest_ags", "origin_ags", "weight", "source")
_SOURCES = ("official", "fitted")
_GEMEINDEN_COLUMNS = ("ars5", "gem_ags", "ewz", "geometry")
# Bounds the persons x candidates matrix of one vectorised draw (about 16 MB of float64).
_MAX_MATRIX_CELLS = 2_000_000

#: Largest share of homes drawn without table rows, among the persons with a Gemeinde in the ring, before
#: :func:`draw_homes` raises: workplace keys that do not match the table (a changed key format) send their persons to
#: the distance rule, which still looks plausible. In (0, 1]. A home Kreis key that matches no Gemeinde does not count
#: here: its persons are ``far``, and ``braunschweig.synthesis.incommuters._check_commute_fallback`` stops the stage when
#: most persons are without a Gemeinde of their Kreis.
KEY_RULE_ONLY_MAX_SHARE = "braunschweig.incommuters.home_rule_only_max_share"
DEFAULT_RULE_ONLY_MAX_SHARE = 0.25  # ASSUMPTION: chosen, not sourced
#: The same share above which the log turns to a warning. ASSUMPTION: the warn rate of the other in-commuter fallbacks.
RULE_ONLY_WARN_SHARE = 0.05
#: Fewest persons for which the limit applies. ASSUMPTION: below it a share is no signal; the warning stays.
RULE_ONLY_LIMIT_MIN_PERSONS = 100


@dataclass(frozen=True)
class OriginWeights:
    """Weight table plus the distance rule fitted with it.

    The rule is kept with the table because the table was built for one ring and one rule: ``source_buffer_m`` lets
    :func:`draw_homes` refuse a ring that no longer matches.
    """

    table: pd.DataFrame  # [dest_ags, origin_ags, weight, source], weights sum to 1 per workplace Gemeinde and Kreis
    exp_slope_per_km: float  # weight factor exp(-slope * km)
    power_exponent: float  # weight factor km ** -exponent
    floor_km: float  # distances below this are raised to it, the rule diverges at 0
    source_buffer_m: float  # ring width the table was built for


def load_weights(path) -> OriginWeights:
    """Read the weight table written by ``scripts/build_incommuter_origin_weights.py``."""
    keys = ("exp_slope_per_km", "power_exponent", "floor_km", "source_buffer_m")
    params = {key: float(read_header_value(path, key)) for key in keys}
    table = pd.read_csv(path, comment="#", dtype={"dest_ags": str, "origin_ags": str, "source": str})
    _validate_table(table, path)
    return OriginWeights(table=table, **params)


def _validate_table(table: pd.DataFrame, label) -> None:
    missing = [c for c in _TABLE_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError("weight table %s lacks columns %s" % (label, missing))
    weight = table["weight"].to_numpy(dtype=float)
    if not np.isfinite(weight).all() or (weight < 0).any():
        raise ValueError("weight table %s has a missing or negative weight" % label)
    bad_source = sorted(set(table["source"]) - set(_SOURCES))
    if bad_source:
        raise ValueError("weight table %s has unknown source values %s, expected %s" % (label, bad_source, _SOURCES))
    if table.duplicated(["dest_ags", "origin_ags"]).any():
        raise ValueError("weight table %s lists a (dest_ags, origin_ags) pair more than once" % label)


def _row_draw(log_weight: np.ndarray, uniform: np.ndarray) -> np.ndarray:
    """One column index per row, drawn with probability proportional to ``exp(log_weight)``.

    The row maximum is subtracted first: ways of several hundred km would otherwise underflow every weight to zero.
    """
    top = log_weight.max(axis=1, keepdims=True)
    if not np.isfinite(top).all():
        raise ValueError("a draw has no candidate with positive weight")
    cdf = np.cumsum(np.exp(log_weight - top), axis=1)
    index = (cdf < uniform[:, None] * cdf[:, -1:]).sum(axis=1)
    return np.minimum(index, log_weight.shape[1] - 1)


def _km(x0, y0, x1, y1) -> np.ndarray:
    return np.hypot(np.asarray(x0) - np.asarray(x1), np.asarray(y0) - np.asarray(y1)) / 1000.0


def _check_equal_length(**arrays) -> int:
    lengths = {name: len(values) for name, values in arrays.items()}
    if len(set(lengths.values())) > 1:
        raise ValueError("input arrays differ in length: %s" % lengths)
    return next(iter(lengths.values()))


def _prepare_gemeinden(gemeinden: gpd.GeoDataFrame, zgb_polygon, source_buffer_m: float) -> pd.DataFrame:
    """Representative points and ring status of every Gemeinde.

    The ring is that of ``incommuter_origins.incommuter_origin_homes``, the candidates are not: there only a Gemeinde
    that gets at least one person of the Kreis flow counts, here every Gemeinde in the ring. A Kreis with a small flow
    whose only ring Gemeinden are small can therefore be far there and have a home in the ring here.
    """
    missing = [c for c in _GEMEINDEN_COLUMNS if c not in gemeinden.columns]
    if missing:
        raise ValueError("gemeinden lacks columns %s" % missing)
    ewz = pd.to_numeric(gemeinden["ewz"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(ewz).all() or (ewz < 0).any():
        raise ValueError("gemeinden has a missing or negative ewz")
    if gemeinden["gem_ags"].duplicated().any():
        raise ValueError("gemeinden lists a gem_ags more than once")
    points = gemeinden.geometry.representative_point()
    ring = zgb_polygon.buffer(source_buffer_m)
    return pd.DataFrame({
        "ags": gemeinden["gem_ags"].astype(str).to_numpy(),
        "kreis": gemeinden["ars5"].astype(str).str.zfill(5).to_numpy(),
        "ewz": ewz, "x": points.x.to_numpy(dtype=float), "y": points.y.to_numpy(dtype=float),
        "in_ring": points.within(ring).to_numpy(dtype=bool)})


def _table_groups(weights: OriginWeights, gem: pd.DataFrame) -> dict[tuple[str, str], tuple]:
    """``{(workplace Gemeinde, Kreis): (positions in gem, probabilities, is_official)}``, one pass over the table."""
    table = weights.table
    position = pd.Series(np.arange(len(gem)), index=gem["ags"].to_numpy())
    absent = sorted(set(table["origin_ags"]) - set(position.index))
    if absent:
        raise ValueError("weight table origins missing from gemeinden (vintage mismatch?): %s" % absent[:10])
    origins = pd.Series(sorted(set(table["origin_ags"])), dtype=str)
    outside = origins[~gem["in_ring"].to_numpy()[position.loc[origins].to_numpy()]].tolist()
    if outside:
        raise ValueError("weight table origins outside the ring of %.0f m (table and region no longer belong "
                         "together): %s" % (weights.source_buffer_m, outside[:10]))
    pos = position.loc[table["origin_ags"]].to_numpy()
    frame = pd.DataFrame({"dest": table["dest_ags"].to_numpy(), "kreis": gem["kreis"].to_numpy()[pos], "pos": pos,
                          "weight": table["weight"].to_numpy(dtype=float),
                          "official": (table["source"] == "official").to_numpy()})
    groups = {}
    for key, rows in frame.groupby(["dest", "kreis"], sort=True):
        total = rows["weight"].sum()
        if total <= 0:
            raise ValueError("weight table: workplace Gemeinde %s, Kreis %s has no positive weight" % key)
        groups[key] = (rows["pos"].to_numpy(), rows["weight"].to_numpy() / total, rows["official"].to_numpy())
    return groups


def _draw_by_distance(gem: pd.DataFrame, pos: np.ndarray, x, y, uniform: np.ndarray,
                      log_weight) -> tuple[np.ndarray, np.ndarray]:
    """Draw one candidate Gemeinde per person from its log weight, in chunks of at most ``_MAX_MATRIX_CELLS`` cells.

    The one place where homes are drawn by population and a distance rule, for the employees (:func:`draw_homes`) and
    the students (:func:`draw_homes_by_distance`).

    Args:
        gem: result of :func:`_prepare_gemeinden`.
        pos: rows of ``gem`` that are the candidates (at least one).
        x, y: the point each person's distance is measured to (EPSG:25832, m), one per person.
        uniform: one uniform draw per person, from the caller's generator.
        log_weight: ``log_weight(log_population, km)`` -> the full log weight of every person (row) and candidate
            (column); ``log_population`` has one value per candidate, ``km`` the straight line in km, persons x
            candidates. The caller owns the whole expression so that its order of floating-point operations, and with
            it the bits of the draw, stay its own.

    Returns:
        ``(drawn, population_only)``: the row of ``gem`` drawn per person, and the mask of the persons whose candidates
        all had weight 0 (``-inf`` log weight) and who were drawn by population alone instead, the only way left.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    drawn = np.empty(len(uniform), dtype=int)
    population_only = np.zeros(len(uniform), dtype=bool)
    with np.errstate(divide="ignore"):
        log_population = np.log(gem["ewz"].to_numpy()[pos])
    step = max(1, _MAX_MATRIX_CELLS // len(pos))
    for start in range(0, len(uniform), step):
        chunk = slice(start, start + step)
        km = _km(gem["x"].to_numpy()[pos][None, :], gem["y"].to_numpy()[pos][None, :], x[chunk][:, None],
                 y[chunk][:, None])
        with np.errstate(divide="ignore"):
            weight = log_weight(log_population, km)
        no_weight = np.isneginf(weight.max(axis=1))
        if no_weight.any():
            weight = np.where(no_weight[:, None], log_population[None, :], weight)
        drawn[chunk] = pos[_row_draw(weight, uniform[chunk])]
        population_only[chunk] = no_weight
    return drawn, population_only


def _employee_log_weight(weights: OriginWeights):
    """The distance rule fitted to the employees as a ``log_weight`` of :func:`_draw_by_distance`."""
    def log_weight(log_population: np.ndarray, km: np.ndarray) -> np.ndarray:
        distance = np.maximum(km, weights.floor_km)
        return log_population[None, :] - weights.exp_slope_per_km * distance - weights.power_exponent * np.log(distance)
    return log_weight


def draw_homes(orig_ars, work_ags, work_x, work_y, gemeinden: gpd.GeoDataFrame, zgb_polygon, source_buffer_m: float,
               weights: OriginWeights, rng: np.random.Generator, *,
               warn_rule_only_share: float = RULE_ONLY_WARN_SHARE, max_rule_only_share: float | None = None,
               kreise_without_rows=frozenset()):
    """Draw one in-ring home Gemeinde point per person from the workplace Gemeinde and the home Kreis.

    A person whose workplace Gemeinde and home Kreis have rows in the weight table draws a Gemeinde of that Kreis with
    the table weights. Otherwise the weight is population times ``exp(-slope km) * km ** -exponent``, ``km`` being the
    straight line from the Gemeinde point to the person's workplace (``rule_only``). Persons whose Kreis has no
    Gemeinde in the ring get NaN and ``is_in_ring=False`` (``far``); the caller places them, as before.

    Args:
        orig_ars: 5-digit home Kreis per person.
        work_ags: 8-digit workplace Gemeinde per person, the ``dest_ags`` of the table.
        work_x, work_y: workplace coordinates (EPSG:25832, m).
        gemeinden: GeoDataFrame ``[ars5, gem_ags, ewz, geometry]`` of the external Gemeinden (EPSG:25832).
        zgb_polygon: region polygon, buffered by ``source_buffer_m`` for the ring test.
        source_buffer_m: ring width; must equal the one the table was built for, else a ``ValueError``.
        weights: result of :func:`load_weights`.
        rng: seeded generator.
        warn_rule_only_share: ``rule_only`` share of the persons with a Gemeinde in the ring above which the log turns
            to a warning.
        max_rule_only_share: the same share above which the draw raises (:data:`KEY_RULE_ONLY_MAX_SHARE`), from
            :data:`RULE_ONLY_LIMIT_MIN_PERSONS` persons on; ``None``: no limit.
        kreise_without_rows: home Kreise the table cannot cover by construction; their persons are left out of the
            share the limit is compared with, not out of the log.

    Returns:
        ``(home_x, home_y, is_in_ring, counts)``. ``counts`` holds persons by outcome: ``official`` and ``fitted``
        (the ``source`` of the drawn table row), ``rule_only`` and ``far``; they sum to the number of persons.

    Raises:
        ValueError: ring mismatch, a table origin missing from ``gemeinden`` or outside the ring, invalid input.
        RuntimeError: the ``rule_only`` share is above ``max_rule_only_share``.
    """
    if float(source_buffer_m) != float(weights.source_buffer_m):
        raise ValueError("source_buffer_m=%s differs from the %s the weight table was built for; rebuild the table "
                         "with scripts/build_incommuter_origin_weights.py" % (source_buffer_m, weights.source_buffer_m))
    n = _check_equal_length(orig_ars=orig_ars, work_ags=work_ags, work_x=work_x, work_y=work_y)
    work_x = np.asarray(work_x, dtype=float)
    work_y = np.asarray(work_y, dtype=float)
    if not (np.isfinite(work_x).all() and np.isfinite(work_y).all()):
        raise ValueError("workplace coordinates must be finite")
    _validate_table(weights.table, "weights")
    gem = _prepare_gemeinden(gemeinden, zgb_polygon, source_buffer_m)
    groups = _table_groups(weights, gem)

    home_x = np.full(n, np.nan)
    home_y = np.full(n, np.nan)
    is_in_ring = np.zeros(n, dtype=bool)
    counts = {"official": 0, "fitted": 0, "rule_only": 0, "far": 0}
    if n == 0:
        return home_x, home_y, is_in_ring, counts

    persons = pd.DataFrame({"kreis": pd.Series(orig_ars).astype(str).str.zfill(5).to_numpy(),
                            "dest": pd.Series(work_ags).astype(str).str.zfill(8).to_numpy()})
    candidates = {kreis: np.flatnonzero((gem["kreis"].to_numpy() == kreis) & gem["in_ring"].to_numpy())
                  for kreis in persons["kreis"].unique()}
    rule_rows: dict[str, list[np.ndarray]] = {}
    n_uncovered_draws = 0
    missing_ags: set[str] = set()
    for (kreis, dest), rows in sorted(persons.groupby(["kreis", "dest"], sort=True).indices.items()):
        if len(candidates[kreis]) == 0:
            counts["far"] += len(rows)
            continue
        group = groups.get((dest, kreis))
        if group is None:
            rule_rows.setdefault(kreis, []).append(rows)
            continue
        pos, prob, official = group
        missing = np.setdiff1d(candidates[kreis], pos)
        if len(missing):
            n_uncovered_draws += len(rows)
            missing_ags.update(gem["ags"].to_numpy()[missing])
        drawn = rng.choice(len(pos), size=len(rows), p=prob)
        home_x[rows], home_y[rows] = gem["x"].to_numpy()[pos[drawn]], gem["y"].to_numpy()[pos[drawn]]
        is_in_ring[rows] = True
        counts["official"] += int(official[drawn].sum())
        counts["fitted"] += int((~official[drawn]).sum())

    for kreis, parts in sorted(rule_rows.items()):
        rows = np.concatenate(parts)
        uniform = rng.random(len(rows))
        drawn, population_only = _draw_by_distance(gem, candidates[kreis], work_x[rows], work_y[rows], uniform,
                                                   _employee_log_weight(weights))
        if population_only.any():
            raise RuntimeError("[incommuter_homes] the distance rule gave weight 0 to every Gemeinde of a home Kreis; "
                               "it never does for a populated Gemeinde")
        home_x[rows], home_y[rows] = gem["x"].to_numpy()[drawn], gem["y"].to_numpy()[drawn]
        is_in_ring[rows] = True
        counts["rule_only"] += len(rows)

    _log_rates(counts, n, n_uncovered_draws, sorted(missing_ags), warn_rule_only_share)
    limited = is_in_ring & ~persons["kreis"].isin(set(kreise_without_rows)).to_numpy()
    is_rule_only = np.zeros(n, dtype=bool)
    for parts in rule_rows.values():
        is_rule_only[np.concatenate(parts)] = True
    _check_rule_only_share(int((is_rule_only & limited).sum()), int(limited.sum()), max_rule_only_share)
    return home_x, home_y, is_in_ring, counts


def draw_homes_by_distance(orig_ars, dest_x, dest_y, gemeinden: gpd.GeoDataFrame, zgb_polygon, source_buffer_m: float,
                           distance_weight, rng: np.random.Generator):
    """Draw one in-ring home point per person by population times a weight of the distance to the destination.

    For persons whose destination is known but whose home Gemeinde is not, the students from outside: a Gemeinde of
    the home Kreis inside the ring (``source_buffer_m`` around ``zgb_polygon``) is drawn with probability proportional
    to ``ewz * distance_weight(km)``, ``km`` being the straight line from the Gemeinde's representative point to the
    person's destination. A Kreis without a Gemeinde in the ring gives ``far`` persons (NaN), as in
    :func:`draw_homes`.

    Fallback, counted and logged as primary and fallback rate: a person for whom every candidate has weight 0 is drawn
    by population alone (``population_only``). ``weight_share_outside_ring`` reports how much of the weight the ring
    cuts off; the Gemeinden beyond it are never drawn.

    Args:
        orig_ars: 5-digit home Kreis per person.
        dest_x, dest_y: destination coordinates per person (EPSG:25832, m).
        gemeinden: GeoDataFrame ``[ars5, gem_ags, ewz, geometry]`` of the external Gemeinden (EPSG:25832).
        zgb_polygon: region polygon, buffered by ``source_buffer_m`` for the ring test.
        source_buffer_m: ring width in m.
        distance_weight: ``distance_weight(km)`` -> weights >= 0 of the same shape; called with matrices.
        rng: seeded generator; one ``rng.random`` call per home Kreis with persons in the ring, in sorted Kreis order.

    Returns:
        ``(home_x, home_y, km, is_in_ring, counts)``. ``km`` is the straight line from the drawn point to the
        destination, NaN for persons without a Gemeinde in the ring. ``counts``: ``distance_rule``,
        ``population_only`` and ``far`` (persons by outcome, summing to the persons) and ``weight_share_outside_ring``,
        the mean over the persons in the ring with a positive weight of the share of their Kreis's weight that lies on
        Gemeinden beyond the ring (``None`` without such persons).

    Raises:
        ValueError: invalid input, or ``distance_weight`` gives a negative or non-finite weight.
    """
    n = _check_equal_length(orig_ars=orig_ars, dest_x=dest_x, dest_y=dest_y)
    dest_x = np.asarray(dest_x, dtype=float)
    dest_y = np.asarray(dest_y, dtype=float)
    if not (np.isfinite(dest_x).all() and np.isfinite(dest_y).all()):
        raise ValueError("destination coordinates must be finite")
    gem = _prepare_gemeinden(gemeinden, zgb_polygon, source_buffer_m)

    home_x = np.full(n, np.nan)
    home_y = np.full(n, np.nan)
    km = np.full(n, np.nan)
    is_in_ring = np.zeros(n, dtype=bool)
    counts = {"distance_rule": 0, "population_only": 0, "far": 0, "weight_share_outside_ring": None}
    if n == 0:
        return home_x, home_y, km, is_in_ring, counts

    def checked_weight(distance_km: np.ndarray) -> np.ndarray:
        weight = np.asarray(distance_weight(distance_km), dtype=float)
        if weight.shape != distance_km.shape or not np.isfinite(weight).all() or (weight < 0).any():
            raise ValueError("distance_weight must give a finite weight >= 0 for every distance")
        return weight

    def log_weight(log_population: np.ndarray, distance_km: np.ndarray) -> np.ndarray:
        return log_population[None, :] + np.log(checked_weight(distance_km))

    kreis_of_person = pd.Series(orig_ars).astype(str).str.zfill(5).to_numpy()
    in_ring = gem["in_ring"].to_numpy()
    share_sum, share_n = 0.0, 0
    for kreis, rows in sorted(pd.Series(np.arange(n)).groupby(kreis_of_person).indices.items()):
        own = gem["kreis"].to_numpy() == kreis
        pos = np.flatnonzero(own & in_ring)
        if len(pos) == 0:
            counts["far"] += len(rows)
            continue
        uniform = rng.random(len(rows))
        drawn, population_only = _draw_by_distance(gem, pos, dest_x[rows], dest_y[rows], uniform, log_weight)
        home_x[rows], home_y[rows] = gem["x"].to_numpy()[drawn], gem["y"].to_numpy()[drawn]
        km[rows] = _km(home_x[rows], home_y[rows], dest_x[rows], dest_y[rows])
        is_in_ring[rows] = True
        counts["population_only"] += int(population_only.sum())
        counts["distance_rule"] += int((~population_only).sum())
        part_sum, part_n = _weight_share_outside_ring(gem, np.flatnonzero(own), in_ring[own], dest_x[rows],
                                                      dest_y[rows], checked_weight)
        share_sum, share_n = share_sum + part_sum, share_n + part_n
    if share_n:
        counts["weight_share_outside_ring"] = share_sum / share_n
    _log_distance_rates(counts, n)
    return home_x, home_y, km, is_in_ring, counts


def _weight_share_outside_ring(gem: pd.DataFrame, pos: np.ndarray, pos_in_ring: np.ndarray, x: np.ndarray,
                               y: np.ndarray, weight_of_km) -> tuple[float, int]:
    """Sum and number of the per-person shares of the Kreis's weight (``ewz`` times the distance weight) on the
    Gemeinden ``pos`` that lie beyond the ring (``pos_in_ring`` False). Persons whose total weight is 0 are left out."""
    total_sum, total_n = 0.0, 0
    step = max(1, _MAX_MATRIX_CELLS // len(pos))
    for start in range(0, len(x), step):
        chunk = slice(start, start + step)
        km = _km(gem["x"].to_numpy()[pos][None, :], gem["y"].to_numpy()[pos][None, :], x[chunk][:, None],
                 y[chunk][:, None])
        weight = gem["ewz"].to_numpy()[pos][None, :] * weight_of_km(km)
        total = weight.sum(axis=1)
        beyond = weight[:, ~pos_in_ring].sum(axis=1)
        positive = total > 0
        total_sum += float((beyond[positive] / total[positive]).sum())
        total_n += int(positive.sum())
    return total_sum, total_n


def _log_distance_rates(counts: dict, n: int) -> None:
    """Primary (distance rule) versus fallback (population only) among the persons with a Gemeinde in the ring, and the
    far persons among all, CLAUDE.md "Fallback transparency"."""
    n_ring = counts["distance_rule"] + counts["population_only"]
    if n_ring:
        level = logging.WARNING if counts["population_only"] else logging.INFO
        _log.log(level, "[incommuter_homes] home with a Gemeinde in the ring: distance rule primary %d/%d (%.1f%%), "
                 "population only (fallback, every candidate had weight 0) %d/%d (%.1f%%)", counts["distance_rule"],
                 n_ring, 100.0 * counts["distance_rule"] / n_ring, counts["population_only"], n_ring,
                 100.0 * counts["population_only"] / n_ring)
    _log.info("[incommuter_homes] far, no Gemeinde in the ring (caller fallback) %d/%d (%.1f%%)", counts["far"], n,
              100.0 * counts["far"] / n)
    if counts["weight_share_outside_ring"] is not None:
        _log.info("[incommuter_homes] share of the Kreis weight beyond the ring, never drawn: %.1f%% on average",
                  100.0 * counts["weight_share_outside_ring"])


def _log_rates(counts: dict, n: int, n_uncovered_draws: int, missing_ags: list[str],
               warn_rule_only_share: float) -> None:
    """Primary (table) versus fallback (rule only) among the persons with a Gemeinde in the ring, and the far persons
    among all, CLAUDE.md "Fallback transparency". The far ones are no part of the first rate: they would dilute it."""
    table = counts["official"] + counts["fitted"]
    n_ring = table + counts["rule_only"]
    if n_ring:
        level = logging.WARNING if counts["rule_only"] / n_ring > warn_rule_only_share else logging.INFO
        _log.log(level, "[incommuter_homes] home with a Gemeinde in the ring: table primary %d/%d (%.1f%%; official "
                 "%d, fitted %d), distance rule only (fallback) %d/%d (%.1f%%)", table, n_ring, 100.0 * table / n_ring,
                 counts["official"], counts["fitted"], counts["rule_only"], n_ring,
                 100.0 * counts["rule_only"] / n_ring)
    _log.info("[incommuter_homes] far, no Gemeinde in the ring (caller fallback) %d/%d (%.1f%%)", counts["far"], n,
              100.0 * counts["far"] / n)
    if n_uncovered_draws:
        _log.warning("[incommuter_homes] %d/%d homes drawn from table rows that lack %d ring Gemeinde(n) of the home "
                     "Kreis (those Gemeinden get no weight): table and region may differ; missing, first 10: %s",
                     n_uncovered_draws, table, len(missing_ags), missing_ags[:10])


def _check_rule_only_share(n_rule_only: int, n_ring: int, max_rule_only_share: float | None) -> None:
    if max_rule_only_share is None or n_ring < RULE_ONLY_LIMIT_MIN_PERSONS:
        return
    if n_rule_only / n_ring > max_rule_only_share:
        raise RuntimeError(
            f"[incommuter_homes] {n_rule_only}/{n_ring} ({100.0 * n_rule_only / n_ring:.1f}%) homes drawn without rows "
            f"of the weight table, above {KEY_RULE_ONLY_MAX_SHARE} = {max_rule_only_share}: the keys of the "
            "workplace Gemeinden no longer match the table (a changed key format), or the table was built for another "
            "region")


def draw_gates(home_x, home_y, work_x, work_y, gates: gpd.GeoDataFrame, beta: float, capacity_exponent: float,
               rng: np.random.Generator) -> np.ndarray:
    """Draw the entry gate of each person from the way home - gate - workplace.

    Weight is ``capacity ** capacity_exponent * exp(beta * (km home-gate + km gate-workplace))``, the gate attraction of
    ``gate_assignment.population_gravity_gate_assignment`` with the two-part way: a gate drawn from the home alone sent
    many persons through a gate far off the direct way. A non-positive capacity counts as 1, as there. ``beta`` (per km,
    negative) belongs to the two-part way and is not the slope of that function; its fit is in ADR-0261. ASSUMPTION: the
    fastest gate at free flow, without congestion, is the target of the fit, and the capacity exponent of the gate stage
    also holds here; no observed gate counts by home Gemeinde exist to test either.

    Returns:
        ``gate_id`` per person; empty for no persons.
    """
    n = _check_equal_length(home_x=home_x, home_y=home_y, work_x=work_x, work_y=work_y)
    if "gate_id" not in gates.columns or "capacity" not in gates.columns or len(gates) == 0:
        raise ValueError("gates needs rows and the columns gate_id and capacity")
    coords = [np.asarray(a, dtype=float) for a in (home_x, home_y, work_x, work_y)]
    if not all(np.isfinite(a).all() for a in coords):
        raise ValueError("draw_gates needs finite home and workplace coordinates; place far persons first")
    hx, hy, wx, wy = coords
    gate_x, gate_y = gates.geometry.x.to_numpy(dtype=float), gates.geometry.y.to_numpy(dtype=float)
    capacity = pd.to_numeric(gates["capacity"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    log_capacity = capacity_exponent * np.log(np.where(capacity <= 0, 1.0, capacity))
    gate_ids = gates["gate_id"].to_numpy()
    uniform = rng.random(n)
    chosen = np.empty(n, dtype=int)
    step = max(1, _MAX_MATRIX_CELLS // len(gates))
    for start in range(0, n, step):
        s = slice(start, start + step)
        way = (_km(hx[s, None], hy[s, None], gate_x[None, :], gate_y[None, :])
               + _km(gate_x[None, :], gate_y[None, :], wx[s, None], wy[s, None]))
        chosen[s] = _row_draw(log_capacity[None, :] + beta * way, uniform[s])
    return gate_ids[chosen]
