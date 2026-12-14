"""Residential parking, household charging access and plug-in use (ADR-0240)."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, POWERTRAIN_LABELS, ZGB_KREISE_AGS5
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.holder import fit_binary_share

LOG = logging.getLogger(__name__)
REGIONAL_FILE = "mid2023_regional_parking_charging.csv"
DISTRICT_FILE = "mid2023_regional_district_cars.csv"
PARKING_FILES = ("mid2023_residential_parking.csv", "mid2023_home_charging.csv",
                 "srv2023_residential_parking.json")
PARKING = ("street", "permit_street", "garage_facility", "private", "other")
ACCESS = ("station", "socket", "none", "planned")
HOUSING = ("ein_zweifamilienhaus", "mehrfamilienhaus")
NON_HOME = ("public_near_home", "employer", "retail", "charging_park", "other_non_home")
HOME_USE = ("home_station", "away")
PARK_KEYS = ("area", "holder", "count")
ACCESS_KEYS = ("drive", "parking", "area", "status")
USE_KEYS = ("holder", "drive")
MIN_EFFECTIVE_HH = 30
WARN_SHARE = .5


def uniform(seed, operation, household, slot=""):
    """53-bit uniform from SHA-256, with unsigned big-endian UTF-8 byte lengths."""
    digest = hashlib.sha256()
    for field in (seed, "v1", "fleet_home_parking", operation, household, slot):
        data = str(field).encode("utf-8")
        digest.update(len(data).to_bytes(4, "big"))
        digest.update(data)
    return (int.from_bytes(digest.digest()[:8], "big") >> 11) / 2**53


def parking_joint(a, b, association):
    """Scale SrV dependence on overlapping categories to both MiD marginals."""
    factors = np.ones((5, 5))
    # SrV order: private, street. No distinction between street permits.
    factors[np.ix_([3, 0, 1], [3, 0, 1])] = association[np.ix_([0, 1, 1], [0, 1, 1])]
    joint = np.outer(a, b) * factors
    for _ in range(500):
        for target, axis in ((a, 1), (b, 0)):
            total = joint.sum(axis=axis)
            if ((total == 0) & (target > 0)).any():
                raise ValueError("Infeasible residential parking margins")
            scale = np.divide(target, total, out=np.zeros_like(total), where=total > 0)
            joint *= np.expand_dims(scale, axis=axis)
        if np.max(np.abs(joint.sum(axis=1) - a)) < 1e-12:
            return joint
    raise ValueError("Residential parking scaling did not converge")


def _rate(name, count, total):
    share = count / total if total else 0
    log = LOG.warning if share > WARN_SHARE else LOG.info
    log("[home_parking] %s primary=%d/%d (%.2f%%) fallback=%d/%d (%.2f%%)",
        name, total - count, total, 100 * (1 - share) if total else 0,
        count, total, 100 * share)


def _lookup(inputs, table, keys, labels, name, regional=False, *, report=None):
    """Match by explicit levels, never using a null or pooled key as an observation."""
    if regional and table.empty:
        if report is not None:
            report[name] = {"unknown": len(inputs)}
        _rate(name + " unknown", len(inputs), len(inputs))
        return None
    cols = list(labels)
    probs = table[cols].to_numpy(dtype=float)
    support = table.n_eff_hh.ge(MIN_EFFECTIVE_HH) if regional else table.sum_w.ge(MIN_CELL_WEIGHT)
    if (not support.all() or not table.n_hh.ge(MIN_EFFECTIVE_HH).all()
            or not np.isfinite(table[["sum_w", "n_eff_hh"]]).all().all()
            or not np.isfinite(probs).all() or (probs < 0).any()
            or not np.allclose(probs.sum(axis=1), 1., atol=1e-10, rtol=0)
            or (table.level == "pool").sum() != 1):
        raise ValueError(f"Invalid or missing supported distribution in {name}")
    positions = np.full(len(inputs), -1)
    levels = {}
    for size in range(len(keys) + 1):
        for housing in ([False] if regional else [False, True]):
            group = list(keys[:size]) + (["housing"] if housing else [])
            level = "_".join(group) or "pool"
            rows = table.loc[table.level == level]
            if rows.empty:
                continue
            levels[level] = group
            if not group:
                positions.fill(rows.index[0])
                continue
            if rows.duplicated(group).any() or rows[group].isna().any().any():
                raise ValueError(f"Invalid or duplicate keys in {name} at {level}")
            matched = inputs[group].merge(rows[group].assign(row=rows.index), how="left", on=group)
            mask = matched.row.notna().to_numpy()
            positions[mask] = matched.row[mask].to_numpy(dtype=int)
    if not table.level.isin(levels).all() or (positions < 0).any():
        raise ValueError(f"Unresolved support level in {name}")
    used = table.level.iloc[positions].value_counts()
    if report is not None:
        report[name] = used.to_dict()
    LOG.info("[home_parking] %s levels=%s", name, used.to_dict())
    _rate(name, len(inputs) - used.get(next(reversed(levels)), 0), len(inputs))
    return positions


def _draw(probabilities, u):
    return (u[:, None] >= probabilities.cumsum(axis=1)[:, :-1]).sum(axis=1)


def _regional_controls(path):
    """Read only published regional cells, with vehicle and household bases kept separate."""
    table = pd.read_csv(path, comment="#").set_index(["table", "scope"], verify_integrity=True)
    parking = table.loc["A8"]
    plug = parking.loc[["bev", "phev"]]
    access = table.loc[[("A9", "bev"), ("A9", "phev"), ("H10", "all")],
                       ["station_pct", "socket_pct"]].to_numpy(dtype=float) / 100
    rates = parking.private_pct.to_numpy(dtype=float) / 100
    if (len(table) != 6 or not (table.raw_n >= 30).all() or not (table.weighted_n > 0).all()
            or not ((rates > 0) & (rates < 1)).all() or not (access > 0).all()
            or not (access.sum(axis=1) < 1).all()):
        raise ValueError(f"Invalid published regional parking or charging controls in {path}")
    # Published vehicle weights, not the number of records or the synthetic fleet mix.
    plug_rate = np.average(plug.private_pct, weights=plug.weighted_n) / 100
    LOG.info("[home_parking] Regional MiD published margins, effective household counts unavailable")
    return (plug_rate, parking.at["all", "private_pct"] / 100), access


def _match_margin(probs, column, weights, free, target, label, fixed=()):
    """Move one margin on the remaining probability mass, leaving fixed cells intact."""
    mass = weights.sum()
    if not mass:
        return
    p = probs[:, column]
    rest = [j for j in range(probs.shape[1]) if j != column and j not in fixed]
    other = probs[:, rest].sum(axis=1)
    adjust = free & (weights > 0) & (p > 0) & (other > 0)
    capacity = p[adjust] + other[adjust]
    w = weights[adjust] * capacity
    required = target * mass - weights[~adjust] @ p[~adjust]
    before = weights @ p / mass
    if 0 < required < w.sum():
        fitted = fit_binary_share(p[adjust] / capacity, w, required / w.sum())
        probs[np.ix_(adjust, rest)] *= ((1 - fitted) * capacity / other[adjust])[:, None]
        p[adjust] = fitted * capacity
    elif abs(before - target) > 1e-10:
        LOG.warning("[home_parking] %s infeasible with fixed responses, retaining conditional probabilities", label)
    LOG.info("[home_parking] %s n=%d prior=%.5f target=%.5f expected=%.5f",
             label, mass, before, target, weights @ p / mass)


def _parking_probabilities(probs, positions, plug, targets):
    """A8 private parking per car. Keep the plug-in margin fixed when fitting the total."""
    size = len(probs)
    slots = positions + size * plug.astype(int)
    weights = np.bincount(slots, minlength=2 * size)
    is_plug = np.arange(2 * size) >= size
    fitted = np.tile(probs, (2, 1))
    private = PARKING.index("private")
    _match_margin(fitted, private, weights * is_plug, is_plug, targets[0], "A8 plug-ins")
    _match_margin(fitted, private, weights, ~is_plug, targets[1], "A8 all cars")
    return fitted, slots


def read_district_car_controls(path) -> pd.DataFrame:
    """Read and validate the published A6 and A8 controls for all eight districts."""
    table = pd.read_csv(path, comment="#", dtype={"kreis_ags5": str})
    percentages = ["private_parking_pct", "private_holder_pct", "company_holder_pct"]
    required = ["kreis_ags5", "weighted_n", "raw_n", *percentages]
    if not set(required).issubset(table):
        raise ValueError(f"Missing district car columns in {path}")
    values = table[required[1:]].to_numpy(dtype=float)
    if (len(table) != len(ZGB_KREISE_AGS5) or set(table.kreis_ags5) != set(ZGB_KREISE_AGS5)
            or not np.isfinite(values).all() or (values[:, :2] <= 0).any()
            or (values[:, 2:] < 0).any() or (values[:, 2:] > 100).any()):
        raise ValueError(f"Invalid published district car controls in {path}")
    return table


def _district_controls(path):
    """Return the published A8 parking shares as fractions by district AGS."""
    table = read_district_car_controls(path)
    return (table.set_index("kreis_ags5").private_parking_pct / 100).to_dict()


def _district_parking(probs, positions, plug, kreis, rates, plug_rate) -> tuple[np.ndarray, np.ndarray]:
    """Fit A8 on distinct (prior, district, plug-in) rows before the SrV pair draw."""
    codes = pd.Index(ZGB_KREISE_AGS5).get_indexer(kreis)
    size = len(probs)
    keys = positions + size * (2 * (codes + 1) + np.asarray(plug, dtype=int))
    cells, slots, weights = np.unique(keys, return_inverse=True, return_counts=True)
    fitted = probs[cells % size].copy()
    district = cells // size // 2 - 1
    is_plug = cells // size % 2 == 1
    private = PARKING.index("private")
    p = fitted[:, private].copy()
    groups = {code: (district == i, rates[code]) for i, code in enumerate(ZGB_KREISE_AGS5)
              if (district == i).any()}
    missing = (codes < 0).sum()
    _rate("A8 district geography", missing, len(positions))
    LOG.info("[home_parking] A8 districts=%d/%d", len(groups), len(ZGB_KREISE_AGS5))

    def shift(mask, target):
        # A prior or a preceding shift can put a cell exactly on a boundary.
        adjustable = mask & (p > 0) & (p < 1)
        w = weights[adjustable]
        if not w.size:
            return
        required = target * weights[mask].sum() - weights[mask & (p == 1)].sum()
        share = required / w.sum()
        if 0 < share < 1:
            p[adjustable] = fit_binary_share(p[adjustable], w, share)
        else:
            p[adjustable] = np.clip(share, 0, 1)

    def residual(mask, target):
        return abs(np.average(p[mask], weights=weights[mask]) - target)

    tolerance = 1e-8
    district_error = 0.
    for code, (mask, target) in groups.items():
        shift(mask, target)
        error = residual(mask, target)
        district_error = max(district_error, error)
        log = LOG.warning if error >= tolerance else LOG.info
        log("[home_parking] A8 district=%s n=%d target=%.5f residual=%.9g",
            code, weights[mask].sum(), target, error)

    full_area = not missing and len(groups) == len(ZGB_KREISE_AGS5)
    if full_area and is_plug.any():
        # Alternating common odds shifts preserve the conditional housing signal.
        district_only = p.copy()
        plug_error = residual(is_plug, plug_rate)
        for _ in range(100):
            if district_error >= tolerance or plug_error < tolerance or is_plug.all():
                break
            if not (is_plug & (p > 0) & (p < 1)).any():
                break
            shift(is_plug, plug_rate)
            for mask, target in groups.values():
                shift(mask, target)
            district_error = max(residual(*group) for group in groups.values())
            plug_error = residual(is_plug, plug_rate)
        failed = max(district_error, plug_error) >= tolerance
        if failed:
            LOG.warning("[home_parking] A8 joint fit infeasible or unconverged, district-only fallback "
                        "district residual=%.9g plug-in residual=%.9g", district_error, plug_error)
            p = district_only
        _rate("A8 joint fit", weights.sum() if failed else 0, weights.sum())
        LOG.info("[home_parking] A8 plug-ins n=%d target=%.6f expected=%.6f",
                 weights[is_plug].sum(), plug_rate, np.average(p[is_plug], weights=weights[is_plug]))
    if full_area:
        LOG.info("[home_parking] A8 full-area diagnostic expected=%.6f", np.average(p, weights=weights))

    changed = p != fitted[:, private]
    scale = (1 - p[changed]) / (1 - fitted[changed, private])
    fitted[changed] *= scale[:, None]
    fitted[:, private] = p
    return fitted, slots


def regional_probabilities(probs, positions, bev, phev, targets):
    """A9 counts every plug-in. H10 counts each car-owning household exactly once.

    Fit BEV homes first. Mixed homes count toward both A9 margins but keep
    their first probability. Only PHEV-only homes can absorb the residual.
    The final H10 adjustment affects homes without plug-ins.
    """
    group = np.select([bev > 0, phev > 0], [0, 1], default=2)
    slots = positions + len(probs) * group
    fitted = np.tile(probs, (3, 1))
    for index, (label, weights, rates) in enumerate(zip(
            ("A9 BEV", "A9 PHEV", "H10 households"), (bev, phev, None), targets)):
        cells = np.bincount(slots, weights=weights, minlength=len(fitted))
        free = np.arange(len(fitted)) // len(probs) == index
        _match_margin(fitted, ACCESS.index("station"), cells, free, rates[0], label + " station")
        _match_margin(fitted, ACCESS.index("socket"), cells, free, rates[1], label + " socket",
                      fixed=(ACCESS.index("station"),))
    return fitted, slots


def _parking(frame, probs, positions, pairs, seed, household, counts):
    """Draw a random first car, then a partner and optionally a third car."""
    hh, slots = frame.household_id.to_numpy(), frame.car_slot.to_numpy()
    u = np.fromiter((uniform(seed, "parking", h, s) for h, s in zip(hh, slots)), float, len(hh))
    result = _draw(probs[positions], u)
    n_pairs = (counts - 1).sum()
    if not pairs["selected"] or not n_pairs:
        _rate("SrV coupling (fallback independent)", n_pairs, n_pairs)
        return result
    association = np.array(pairs["factors"], dtype=float)
    if (pairs["n_eff_hh"] < MIN_EFFECTIVE_HH or association.shape != (2, 2)
            or not np.isfinite(association).all() or (association <= 0).any()
            or not np.allclose(association, association.T)):
        raise ValueError("Invalid SrV residential parking association")
    order = np.fromiter((uniform(seed, "order", h, s) for h, s in zip(hh, slots)), float, len(hh))
    shuffled = np.lexsort((slots, order, household))
    starts = counts.cumsum() - counts
    for rank in (1, 2):
        offsets = starts[counts > rank]
        if not len(offsets):
            continue
        target = shuffled[offsets + rank]
        if rank == 2:
            offsets += [int(uniform(seed, "partner", h) >= .5) for h in hh[target]]
        partner = shuffled[offsets]
        # One IPF solve per distinct ordered pair of conditional distributions.
        groups = pd.DataFrame(dict(a=positions[partner], b=positions[target])).groupby(["a", "b"])
        for (i, j), ix in groups.indices.items():
            joint = parking_joint(probs[i], probs[j], association)
            rows = joint[result[partner[ix]]]
            result[target[ix]] = _draw(rows / rows.sum(axis=1, keepdims=True), u[target[ix]])
    _rate("SrV coupling (fallback independent)", 0, n_pairs)
    return result


def _log_socket_sensitivity(cars, home, socket):
    counts = (
        cars.assign(home=home, socket=socket, socket_private=socket & cars.private_parking)
        .groupby(["holder", "drive"], dropna=False)
        .agg(n=("drive", "size"), h=("home", lambda values: values.sum(min_count=1)), s=("socket", "sum"),
             s_private=("socket_private", "sum"))
    )
    for (holder, drive), (n, h, s, s_private) in counts.iterrows():
        home_count, scenario = "unknown", "unknown"
        if pd.notna(h):
            home_count = str(int(h))
            scenario = f"{100 * h / n:.1f}%–{100 * (h + s) / n:.1f}%"
        LOG.info("[home_parking] socket sensitivity holder=%s drive=%s "
                 "N=%d H=%s S=%d S_private=%d additional=0.0%%–%.1f%% scenario=%s",
                 "missing" if pd.isna(holder) else holder, drive, n, home_count, s, s_private,
                 100 * s / n, scenario)


def _locations(frame, access, regional, seed, *, socket_unknown=False, report=None):
    result = np.full(len(frame), "not_applicable", dtype=object)
    plug = frame.drive.isin(["bev", "phev"]).to_numpy(dtype=bool)
    if not plug.any():
        return result
    cars = frame.loc[plug]
    result[plug] = "unknown"
    use = pd.DataFrame(regional["use"])
    groups = _lookup(cars, use, USE_KEYS, HOME_USE, "SrV home use", regional=True, report=report)
    available = access[plug] == "station"
    home = np.zeros(len(cars), dtype=bool)
    hh, slot = cars.household_id.to_numpy(), cars.car_slot.to_numpy()
    if groups is not None:
        for pos in np.unique(groups):
            mask = groups == pos
            eligible = np.flatnonzero(mask & available)
            s, h = len(eligible) / mask.sum(), use.at[pos, "home_station"]
            if s:
                home[eligible] = [uniform(seed, "home_use", hh[i], slot[i]) < min(1., h / s)
                                  for i in eligible]
            LOG.info("[home_parking] use=%s/%s plugs=%d station_access=%.5f srv_home_use=%.5f "
                     "unmet=%.5f sampled=%d",
                     use.at[pos, "holder"], use.at[pos, "drive"], mask.sum(), s, h, max(0., h - s),
                     home[mask].sum())
            # Report each propulsion even where only the pooled holder model was supported.
            for drive in ("bev", "phev"):
                subset = mask & cars.drive.eq(drive).to_numpy(dtype=bool)
                if subset.any():
                    LOG.info("[home_parking] holder=%s drive=%s cars=%d station_access=%d home_use=%d",
                             use.at[pos, "holder"], drive, subset.sum(), available[subset].sum(),
                             home[subset].sum())
    away_eligible = ~home
    if socket_unknown:
        socket = access[plug] == "socket"
        _log_socket_sensitivity(cars, home if groups is not None else None, socket)
        away_eligible &= ~socket
    if groups is None:
        return result
    indices = np.flatnonzero(plug)
    result[indices[home]] = "home_station"
    if socket_unknown and not away_eligible.any():
        return result
    away = pd.DataFrame(regional["non_home"])
    groups = _lookup(cars.loc[away_eligible], away, USE_KEYS, NON_HOME, "SrV non-home",
                     regional=True, report=report)
    if groups is not None:
        u = np.array([uniform(seed, "away", hh[i], slot[i]) for i in np.flatnonzero(away_eligible)])
        result[indices[away_eligible]] = np.array(NON_HOME)[_draw(away[list(NON_HOME)].to_numpy()[groups], u)]
    return result


def apply_home_parking(df_cars, data_path, random_seed, *, regional_targets=False, socket_unknown=False,
                       district_targets=False, report=None):
    """Add three categorical columns to real household cars after fleet sampling."""
    result = df_cars.copy()
    if result.empty:
        return result.assign(home_parking_type="", home_charging_access="", main_charging_location="")
    required = ["household_id", "car_slot", "raumtyp", "economic_status", "powertrain"]
    frame = df_cars[required].reset_index(drop=True).copy()
    if frame.household_id.isna().any() or not frame.powertrain.isin(POWERTRAIN_LABELS).all():
        raise ValueError("Missing household_id or invalid powertrain")
    household, ids = pd.factorize(frame.household_id)
    counts = np.bincount(household)
    if (not frame.car_slot.isin([0, 1, 2]).all() or (frame.car_slot >= counts[household]).any()
            or frame.duplicated(["household_id", "car_slot"]).any()):
        raise ValueError("Expected unique zero-based car_slot values for one to three cars")
    frame["car_slot"] = frame.car_slot.astype(int)
    frame["count"] = counts[household].astype(str)
    frame["area"] = frame.raumtyp.astype("Int64").astype("string")
    frame["status"] = frame.economic_status.astype("string")
    frame["drive"] = frame.powertrain
    frame["holder"] = (df_cars.holder_type.astype("string").to_numpy()
                       if "holder_type" in df_cars else None)
    if not frame.holder.dropna().isin(["private", "company", "other"]).all():
        raise ValueError("Unexpected holder_type")
    frame["housing"] = None
    if "building_type_3class" in df_cars:
        building = df_cars.building_type_3class
        frame["housing"] = building.where(building.isin(HOUSING)).astype("string").to_numpy()
    common = ["area", "status", "housing"]
    if (frame.groupby(household)[common].nunique(dropna=False) > 1).any().any():
        raise ValueError("Conflicting area, status or housing within a household")
    owners = frame.drop_duplicates("household_id")[common].reset_index(drop=True)
    _rate("housing available", owners.housing.isna().sum(), len(owners))
    _rate("holder available", frame.holder.isna().sum(), len(frame))
    if "kreis_ags5" in df_cars:
        LOG.info("[home_parking] pooled SrV transfer to Wolfsburg cars=%d/%d",
                 df_cars.kreis_ags5.astype(str).str.zfill(5).eq("03103").sum(), len(frame))

    parking_path, access_path, srv_path = [Path(data_path) / KBA_SUBDIR / name for name in PARKING_FILES]
    parking = pd.read_csv(parking_path, comment="#", dtype={"area": str, "count": str})
    access = pd.read_csv(access_path, comment="#", dtype={"area": str})
    regional = json.loads(srv_path.read_text(encoding="utf-8"))
    positions = _lookup(frame, parking, PARK_KEYS, PARKING, parking_path.name, report=report)
    probs = parking[list(PARKING)].to_numpy()
    if regional_targets:
        parking_rates, access_rates = _regional_controls(Path(data_path) / KBA_SUBDIR / REGIONAL_FILE)
        plug = frame.drive.isin(["bev", "phev"]).to_numpy()
        if district_targets:
            rates = _district_controls(Path(data_path) / KBA_SUBDIR / DISTRICT_FILE)
            kreis = (df_cars.kreis_ags5.astype("string").str.zfill(5) if "kreis_ags5" in df_cars
                     else pd.Series(pd.NA, index=frame.index, dtype="string"))
            probs, positions = _district_parking(probs, positions, plug, kreis, rates, parking_rates[0])
            if set(kreis) == set(rates):
                LOG.info("[home_parking] A8 full-area diagnostic published=%.1f%%", 100 * parking_rates[1])
        else:
            probs, positions = _parking_probabilities(probs, positions, plug, parking_rates)
    drawn = _parking(frame, probs, positions, regional["pairs"], random_seed, household, counts)
    result["home_parking_type"] = np.array(PARKING)[drawn]
    frame["private_parking"] = drawn == PARKING.index("private")

    def car_count(mask):
        return np.bincount(household[np.asarray(mask, dtype=bool)], minlength=len(ids))

    owners["parking"] = np.where(car_count(frame.private_parking) > 0, "private", "no_private")
    bev, phev = car_count(frame.drive.eq("bev")), car_count(frame.drive.eq("phev"))
    owners["drive"] = np.select([bev > 0, phev > 0], ["bev", "phev"], default="neither")
    positions = _lookup(owners, access, ACCESS_KEYS, ACCESS, access_path.name, report=report)
    u = np.fromiter((uniform(random_seed, "access", h) for h in ids), float, len(ids))
    probs = access[list(ACCESS)].to_numpy()
    if regional_targets:
        probs, positions = regional_probabilities(probs, positions, bev, phev, access_rates)
    answers = np.array(ACCESS)[_draw(probs[positions], u)]
    result["home_charging_access"] = answers[household]
    result["main_charging_location"] = _locations(
        frame, answers[household], regional, random_seed, socket_unknown=socket_unknown, report=report)
    return result
