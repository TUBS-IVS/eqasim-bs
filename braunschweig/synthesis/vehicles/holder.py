"""Enrich sampled passenger cars with holder type, never with driver permissions."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, POWERTRAIN_LABELS, SEGMENT_LABELS
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT

LOG = logging.getLogger(__name__)
HOLDERS = ("private", "company", "other")
LEVELS = {
    "national": [],
    "powertrain": ["powertrain"],
    "segment": ["powertrain", "segment"],
    "status": ["powertrain", "segment", "economic_status"],
    "area": ["powertrain", "segment", "economic_status", "raumtyp"],
}
HOLDER_FILES = ("mid2023_holder.csv", "srv2023_holder.json")
MIN_EFFECTIVE_HH = 30
FALLBACK_WARN_SHARE = 0.1


def holder_digest(seed, *fields):
    """SHA-256 over length-prefixed UTF-8 fields, with unsigned big-endian byte lengths."""
    digest = hashlib.sha256()
    for value in (seed, "v1", "fleet_holder", *fields):
        data = str(value).encode("utf-8")
        digest.update(len(data).to_bytes(4, "big"))
        digest.update(data)
    return digest.digest()


def adjust_company(q, other, target):
    """Fit one intercept on private + company mass, keeping MiD other fixed."""
    return fit_binary_share(q, 1 - other, target)


def fit_binary_share(q, weights, target):
    """Fit one common log-odds shift while preserving relative odds between cells."""
    if not 0 < target < 1 or not ((q > 0) & (q < 1)).all():
        raise ValueError("Unreachable or boundary target")
    logits = logit(q)
    left, right = logit(target) - logits.max(), logit(target) - logits.min()
    for _ in range(60):
        intercept = (left + right) / 2
        adjusted = expit(logits + intercept)
        error = np.average(adjusted, weights=weights) - target
        if abs(error) < 1e-12:
            return adjusted
        if error < 0:
            left = intercept
        else:
            right = intercept
    raise ValueError("Binary share intercept did not converge")


def read_tables(data_path):
    """The metadata and the table of ``mid2023_holder.csv`` and the content of ``srv2023_holder.json``."""
    path = Path(data_path) / KBA_SUBDIR
    with (path / HOLDER_FILES[0]).open(encoding="utf-8") as stream:
        metadata = json.loads(stream.readline().removeprefix("# "))
        table = pd.read_csv(stream, dtype={"raumtyp": str})
    return metadata, table, json.loads((path / HOLDER_FILES[1]).read_text(encoding="utf-8"))


def coverage(regional):
    """``stratum`` and ``area`` of every home municipality (8-digit code) that SrV 2023 covers."""
    geography = pd.DataFrame.from_dict(regional["coverage"], orient="index")
    if (geography.empty or not geography.index.str.fullmatch(r"[0-9]{8}").all()
            or geography.stratum.isna().any() or not geography.area.between(71, 77).all()):
        raise ValueError("Invalid SrV holder coverage")
    return geography


def national_other_share(table):
    """The MiD share of cars held by neither a private person nor a company, among all cars."""
    _require_valid(table)
    return float(table.loc[table.level == "national", "other"].iloc[0])


def _require_valid(table):
    if (not table.level.isin(LEVELS).all() or (table.level == "national").sum() != 1
            or not table.sum_w.ge(MIN_CELL_WEIGHT).all() or not np.isfinite(table.sum_w).all()
            or not (table[list(HOLDERS)] > 0).all().all()
            or not np.allclose(table[list(HOLDERS)].sum(axis=1), 1., atol=1e-10, rtol=0)):
        raise ValueError("Invalid or missing supported MiD holder distribution in mid2023_holder.csv")


def _national(cars, table):
    """Look up the most specific published cell, starting at the mandatory base."""
    _require_valid(table)
    inputs = cars[LEVELS["area"]].copy()
    inputs["raumtyp"] = inputs.raumtyp.astype("Int64").astype("string")
    positions = np.empty(len(cars), dtype=int)
    for level, keys in LEVELS.items():
        rows = table.loc[table.level == level]
        if rows.empty:
            continue
        if not keys:
            positions[:] = rows.index[0]
            continue
        if rows.duplicated(keys).any():
            raise ValueError(f"Duplicate MiD holder cells at {level}")
        match = inputs[keys].merge(rows[keys].assign(position=rows.index), how="left", on=keys)
        found = match.position.notna().to_numpy()
        positions[found] = match.position[found].to_numpy(dtype=int)
    return table.iloc[positions].reset_index(drop=True)


def _calibrate(cars, regional, mid):
    q = (mid.company / (mid.company + mid.private)).to_numpy()
    other = mid.other.to_numpy()
    source = mid.level.to_numpy(copy=True)
    geo = coverage(regional).reindex(cars.ags8).reset_index(drop=True)
    covered = geo.stratum.notna().to_numpy()
    remaining = covered.copy()
    fuel = cars.powertrain.to_numpy()
    # Targets were fitted in this order on the corresponding SrV residuals.
    cells = []
    seen = set()
    for row in regional["targets"]:
        level = row["level"]
        key = (level, row.get(level), row["powertrain"])
        if (level not in ("stratum", "area", "pooled") or key in seen
                or not MIN_EFFECTIVE_HH <= row["n_eff_hh"] <= row["n_hh"] + 1e-8
                or not 0 < row["share"] < 1 or row["share"] != row["company"]):
            raise ValueError("Invalid SrV holder target")
        seen.add(key)
        mask = remaining & (fuel == row["powertrain"])
        if level != "pooled":
            mask &= geo[level].to_numpy() == row[level]
        if not mask.any():
            continue
        remaining[mask] = False
        cells.append((np.flatnonzero(mask), row))
    for mask, row in cells:
        q[mask] = adjust_company(q[mask], other[mask], row["share"])
        source[mask] = source[mask] + "+srv_" + row["level"]
    return q, source, geo.area, remaining, cells


def _regional_counts(cells, sampled, company, other):
    results = []
    for idx, row in cells:
        draws = sampled[idx]
        comparable = int((draws != "other").sum())
        level = row["level"]
        results.append(dict(
            level=level, group=row.get(level, "all"), powertrain=row["powertrain"],
            n=len(idx), comparable=comparable, target=row["share"],
            expected_rate=float(company[idx].sum() / (1 - other[idx]).sum()),
            sampled_rate=float((draws == "company").sum() / comparable) if comparable else None))
    return results


def registration_exposure(holders, area, regional):
    """Expected count given sampled holders, with household-clustered survey uncertainty."""
    counts = pd.DataFrame({"holder": holders, "area": area}).groupby(["holder", "area"]).size()
    rates = {(r["holder"], r["area"]): r for r in regional["registration"]}
    if (len(rates) != len(regional["registration"])
            or any((h, "all") not in rates for h in HOLDERS[:2])):
        raise ValueError("Duplicate or missing SrV registration cell")
    for row in rates.values():
        if (not 0 < row["share"] < 1 or not np.isfinite(row["se"]) or row["se"] < 0
                or not row["n_eff_hh"] >= MIN_EFFECTIVE_HH):
            raise ValueError("Invalid SrV registration probability, support or standard error")
    estimated = 0
    expected = se_bound = 0.
    by_cell = {}
    for (holder, code), n in counts.items():
        if holder == "other":
            continue
        row = rates.get((holder, code), rates[(holder, "all")])
        expected += n * row["share"]
        # A sum of standard errors bounds the total SE even with shared respondents.
        se_bound += n * row["se"]
        estimated += n
        key = f"{holder}_{row['area']}"
        by_cell[key] = by_cell.get(key, 0) + int(n)
    return dict(expected_elsewhere=expected, se_upper_bound=se_bound,
                estimated=int(estimated), unestimated=int(len(holders) - estimated), cells=by_cell,
                deregistered=regional["audit"]["deregistered"],
                unknown_registration=regional["audit"]["unknown_registration"])


def company_counts(cars, sampled, covered, mid, regional):
    """Company cars per one-car and multi-car household, sampled against MiD (all) and SrV (covered homes)."""
    counts = pd.DataFrame({"hh": cars.household_id, "company": sampled == "company",
                           "covered": covered}).groupby("hh").agg(
                               size=("company", "size"), company=("company", "sum"),
                               covered=("covered", "all"))
    comparisons = {}
    for source, scope, data in (("mid", counts, mid), ("srv", counts[counts.covered], regional)):
        for size, one in (("one", True), ("multi", False)):
            group = scope.loc[(scope["size"] == 1) == one, "company"].clip(upper=2)
            observed = data["company_counts"][size]
            comparisons[f"{source}_{size}"] = dict(
                households=len(group), sampled=group.value_counts().to_dict(),
                observed_n=observed["n"], observed_share=observed["share"])
    return comparisons


def apply_holder(df_cars: pd.DataFrame, data_path, random_seed: int) -> pd.DataFrame:
    """Assign holder types to stable household slots after sample_fleet (ADR-0250).

    The caller gates this entire operation with fleet_holder_enabled. Input AGS
    is the exact eight-digit home municipality. Return a copy in original order.
    """
    required = ["household_id", "car_slot", "ags8", *LEVELS["area"]]
    cars = df_cars[required].reset_index(drop=True)
    keys = ["household_id", "car_slot"]
    if cars[keys].isna().any().any() or cars.duplicated(keys).any():
        raise ValueError("Missing or duplicate household car slot")
    cars["ags8"] = cars.ags8.astype(str)
    if not cars.ags8.str.fullmatch(r"[0-9]{8}").all():
        raise ValueError("Expected eight-digit home ags8")
    if not cars.powertrain.isin(POWERTRAIN_LABELS).all() or not cars.segment.isin(SEGMENT_LABELS).all():
        raise ValueError("Unknown fleet powertrain or segment")
    metadata, table, regional = read_tables(data_path)
    mid = _national(cars, table)
    q, source, area, unsupported, cells = _calibrate(cars, regional, mid)
    other = mid.other.to_numpy()
    company = (1 - other) * q
    # Draw other first so a regional odds adjustment cannot change even its realization.
    draws = np.fromiter(
        ((int.from_bytes(holder_digest(random_seed, hh, slot)[:8], "big") >> 11) / 2**53
         for hh, slot in zip(cars.household_id, cars.car_slot)), float, count=len(cars))
    sampled = np.where(draws < other, "other", np.where(draws < other + company, "company", "private"))
    out = df_cars.copy()
    out["holder_type"] = sampled
    out["holder_source_level"] = source
    covered = area.notna()
    expected = dict(private=float((1 - other - company).sum()), company=float(company.sum()),
                    other=float(other.sum()))
    realized = {key: int((sampled == key).sum()) for key in HOLDERS}
    n = len(cars)
    levels = out.holder_source_level.value_counts().to_dict()
    summary = dict(n=n, covered=int(covered.sum()), uncovered=int((~covered).sum()),
                   covered_rate=float(covered.mean()) if n else None,
                   unsupported_rate=float(unsupported.sum() / covered.sum()) if covered.any() else None,
                   unsupported=int(unsupported.sum()), levels=levels,
                   level_rates={k: v / n for k, v in levels.items()},
                   expected=expected, sampled=realized, mid_other=float(mid.other.sum()),
                   expected_rates={k: v / n for k, v in expected.items()} if n else {},
                   sampled_rates={k: v / n for k, v in realized.items()} if n else {},
                   regional_cells=_regional_counts(cells, sampled, company, other),
                   registration=registration_exposure(sampled, area, regional),
                   company_counts=company_counts(cars, sampled, covered, metadata, regional))
    out.attrs["holder_summary"] = summary
    LOG.info("[fleet_holder] %s", summary)
    if ((mid.level == "national").mean() > FALLBACK_WARN_SHARE
            or unsupported.sum() > FALLBACK_WARN_SHARE * covered.sum()):
        LOG.warning("[fleet_holder] Over %.0f%% national-only MiD fallback or unsupported covered SrV cars",
                    100 * FALLBACK_WARN_SHARE)
    return out
