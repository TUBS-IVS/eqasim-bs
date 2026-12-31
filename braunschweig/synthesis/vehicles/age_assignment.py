"""Redistribute complete age and emission records within realised stock (ADR-0238)."""

from collections import Counter
from hashlib import blake2b
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.locations.university_assignment import controlled_round
from braunschweig.synthesis.vehicles import hbefa
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.fleet_sampling_de import AGE_BAND_MIDPOINT_YEARS, scale_joint

LOG = logging.getLogger(__name__)
TABLE = "mid2023_age_by_area_holder.csv"
STOCK = ["kreis_ags5", "segment", "powertrain", "economic_status"]
TYPE = ["type_id", "hbefa_cat", "hbefa_tech", "hbefa_size", "hbefa_emission"]
BANDS = list(ft.AGE_BAND_LABELS)
HOLDERS = ("private", "company", "other")
AREA_CODES = range(71, 78)


def _load(data_path):
    path = Path(data_path) / ft.KBA_SUBDIR / TABLE
    keys = ["level", "segment", "status", "raumtyp", "powertrain", "holder_type"]
    table = pd.read_csv(path, comment="#", dtype={"raumtyp": str})
    required = keys + BANDS + ["selected", "base_weighted"]
    if set(required) - set(table) or table[required].isna().any().any():
        raise ValueError(f"{path}: missing age contrast columns or values")
    ft.require_unique_keys(table, keys, TABLE)
    if (not {"area", "holder"} <= set(table.level)
            or table.selected.dtype != bool or table.groupby("level").selected.nunique().max() != 1
            or not np.isfinite(table.base_weighted).all() or not table.base_weighted.ge(MIN_CELL_WEIGHT).all()
            or not np.isfinite(table[BANDS]).all().all() or not table[BANDS].gt(0).all().all()):
        raise ValueError(f"{path}: invalid or unsupported age contrasts")
    ratios = {}
    selected = set(table.loc[table.selected, "level"])
    for key, values in table.set_index(keys)[BANDS].iterrows():
        level, segment, status, area, fuel, holder = key
        if level == "area":
            valid = (segment in ft.SEGMENT_LABELS and status in ft.STATUS_LABELS
                     and area in {str(a) for a in AREA_CODES} and fuel == holder == "all")
        else:
            valid = (status == area == "all" and fuel in ft.POWERTRAIN_LABELS and holder in HOLDERS
                     and ((level == "holder" and segment == "all")
                          or (level == "holder_segment" and segment in ft.SEGMENT_LABELS)))
        if not valid:
            raise ValueError(f"{path}: invalid age contrast {key}")
        if level in selected:
            ratios[key] = values.to_numpy()
    return ratios, selected


def _seed(*parts):
    """BLAKE2b-128 over length-prefixed UTF-8 fields (four-byte big-endian lengths)."""
    digest = blake2b(digest_size=16)
    for part in ("fleet_area_age", 1, *parts):
        data = str(part).encode("utf-8")
        digest.update(len(data).to_bytes(4, "big"))
        digest.update(data)
    return int.from_bytes(digest.digest(), "big")


def fit_age_counts(seed, rows, columns, rng):
    """Scale in cars and round only a converged fit. Never substitute independence."""
    if (not seed.size or np.any(seed < 0) or not np.isfinite(seed).all()
            or not seed.any() or rows.sum() != columns.sum()):
        raise ValueError("Invalid age fit support or margins")
    tol = 1e-10
    fit = scale_joint(seed, rows, columns, iterations=1000, tol=tol)
    if (not np.isfinite(fit).all() or np.max(abs(fit.sum(axis=1) - rows)) >= tol
            or np.max(abs(fit.sum(axis=0) - columns)) >= tol):
        raise ValueError("Infeasible or non-converged age fit")
    counts = controlled_round(pd.DataFrame(fit), rng).to_numpy()
    if not (np.array_equal(counts.sum(axis=1), rows) and np.array_equal(counts.sum(axis=0), columns)):
        raise ValueError("Controlled rounding changed the age fit margins")
    return counts


def _check_packets(cars):
    """Respect the sampler's configured size class and effective Euro concept."""
    if not cars.age.eq(cars.age_band.map(AGE_BAND_MIDPOINT_YEARS)).all():
        raise ValueError("Inconsistent age band midpoint")
    cols = ["segment", "powertrain", "euro_class", *TYPE]
    if "euro6_substage" in cars:
        cols.append("euro6_substage")
    for row in cars[cols].drop_duplicates().itertuples(index=False):
        substage = getattr(row, "euro6_substage", ft.EURO6_SUBSTAGE_NOT_APPLICABLE)
        euro = row.euro_class
        if substage != ft.EURO6_SUBSTAGE_NOT_APPLICABLE:
            if (substage not in ft.EURO6_SUBSTAGE_LABELS or euro != "euro6"
                    or row.powertrain not in hbefa.COMBUSTION_POWERTRAINS):
                raise ValueError("Invalid Euro 6 substage")
            euro = substage
        vt = hbefa.vehicle_type_for(row.powertrain, euro, row.segment, size_map={row.segment: row.hbefa_size})
        record = vt.as_record()
        if any(record[key] != getattr(row, key) for key in TYPE):
            raise ValueError(f"Inconsistent HBEFA packet for {row.type_id}")


def _increments(stock, area, holder, ratios, selected, stats, n):
    _, segment, fuel, status = stock
    geo = ratios.get(("area", segment, status, str(area), "all", "all"))
    if geo is not None:
        stats["area"] += n
    elif "area" not in selected:
        stats["area_rejected"] += n
    else:
        stats["area_unsupported"] += n
    factors = geo if geo is not None else np.ones(len(BANDS))
    if holder == "all":
        stats["holder_absent"] += n
        return factors
    for level, seg in (("holder_segment", segment), ("holder", "all")):
        effect = ratios.get((level, seg, "all", "all", fuel, holder))
        if effect is not None:
            stats[level] += n
            return factors * effect
    stats["holder_neutral"] += n
    return factors


def apply_area_age(df_cars: pd.DataFrame, data_path, random_seed: int, *, report=None,
                   expect_area: bool = True) -> pd.DataFrame:
    """Assign whole sampled packets before engine matching, retaining the original row order.

    ``expect_area=False``: the cars belong to homes outside the region, which have no RegioStaR code. Cars without an area
    are then still counted in ``report`` and in the log, but they are no warning.
    """
    ratios, selected = _load(data_path)
    packet = ["age_band", "age", "euro_class", *TYPE]
    if "euro6_substage" in df_cars:
        packet.append("euro6_substage")
    required = [*STOCK, *packet, "vehicle_id", "household_id"]
    missing = set(required + ["raumtyp"]) - set(df_cars)
    if missing:
        raise ValueError(f"Missing fleet columns: {sorted(missing)}")
    if (df_cars[required].isna().any().any() or df_cars.vehicle_id.duplicated().any()
            or not df_cars.economic_status.isin(ft.STATUS_LABELS).all()
            or not df_cars.segment.isin(ft.SEGMENT_LABELS).all()
            or not df_cars.powertrain.isin(ft.POWERTRAIN_LABELS).all()
            or not df_cars.age_band.isin(BANDS).all()
            or not df_cars.raumtyp.dropna().isin(AREA_CODES).all()):
        raise ValueError("Invalid stock, vehicle ID, age band or RegioStaR code")
    n = len(df_cars)
    labels = (*HOLDERS, "all") if "holder_type" not in df_cars else HOLDERS
    holders = df_cars.holder_type if "holder_type" in df_cars else np.full(n, "all")
    codes = pd.Categorical(holders, categories=labels).codes
    if (codes < 0).any():
        raise ValueError("Invalid holder_type")
    # Missing home classification has no geographic increment. It remains a
    # separate row in the count matrix and can use a supported holder signal.
    areas = df_cars.raumtyp.fillna(0).to_numpy(dtype=int)
    row_code = len(labels) * areas + codes
    age = pd.Categorical(df_cars.age_band, categories=BANDS).codes
    households = df_cars.household_id.to_numpy()
    vehicles = df_cars.vehicle_id.to_numpy()
    source = np.arange(n)
    stats = Counter()
    for stock, idx in df_cars.groupby(STOCK, observed=True, sort=False).indices.items():
        cells, row, rows = np.unique(row_code[idx], return_inverse=True, return_counts=True)
        weights = []
        for cell, count in zip(cells, rows):
            area, code = divmod(cell, len(labels))
            weights.append(_increments(stock, area, labels[code], ratios, selected, stats, count))
        bands, col, columns = np.unique(age[idx], return_inverse=True, return_counts=True)
        if len(idx) == 1:
            stats["singleton"] += 1
            continue
        if len(rows) == 1 or len(columns) == 1:
            stats["no_variation"] += len(idx)
            continue
        weights = np.array(weights)[:, bands]
        relative = weights / weights[:, :1]
        if np.allclose(relative, relative[0], rtol=1e-12, atol=0):
            stats["no_contrast"] += len(idx)
            continue
        seed = np.outer(rows, columns / len(idx)) * weights
        rng = np.random.default_rng(_seed(random_seed, "round", *stock))
        counts = fit_age_counts(seed, rows, columns, rng)
        # Two independent 64-bit priorities per vehicle. Tie-break by unique ID.
        priorities = [_seed(random_seed, "shuffle", households[i], vehicles[i]) for i in idx]
        slot_keys = np.array([p >> 64 for p in priorities], dtype=np.uint64)
        packet_keys = np.array([p & ((1 << 64) - 1) for p in priorities], dtype=np.uint64)
        slots = np.lexsort((vehicles[idx], slot_keys, row))
        packets = np.lexsort((vehicles[idx], packet_keys, col))
        # In row order, repeat each target band by its rounded quota. A stable
        # sort then pairs each band with its own shuffled packet pool.
        target = np.repeat(np.tile(np.arange(len(columns)), len(rows)), counts.ravel())
        source[idx[slots[np.argsort(target, kind="stable")]]] = idx[packets]
        stats["fitted"] += len(idx)

    result = df_cars.copy()
    for key in packet:
        result[key] = df_cars[key].array.take(source)
    _check_packets(result)
    stats["missing_area"] = int((areas == 0).sum())
    stats["age_changed"] = int((age != age[source]).sum())
    if report is not None:
        report.update(cars=n, selected=sorted(selected))
        report.update({key: int(count) for key, count in stats.items()})
    # As in the fleet sampler, flag a majority fallback. A rejected refinement
    # or intentionally absent holder module is a model choice, not missing data.
    fallbacks = ("holder_neutral", *(("missing_area", "area_unsupported") if expect_area else ()))
    majority_fallback = any(stats[key] > n / 2 for key in fallbacks)
    log = LOG.warning if majority_fallback else LOG.info
    log("[area_age] cars=%d selected=%s %s", n, sorted(selected), " ".join(
        f"{key}={value} ({value / max(n, 1):.2%})" for key, value in sorted(stats.items())))
    return result
