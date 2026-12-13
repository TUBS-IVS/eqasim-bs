"""Stock-weighted engine selection within strict family, drive and age pools."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np

from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.synthesis.vehicles.power import regional_proposal, vehicle_power_rng

logger = logging.getLogger(__name__)
TABLE = "fleet_variant_power.json"
MODEL_TABLE = "fleet_model_age.json"
# Retain the weak-match class boundaries except for the published A7.2 split.
CUTS_KW = (65, 100, 130, 180)
DRIVES = ("petrol", "diesel")


def registration_window(band):
    """Return inclusive registration years for one five-year household band."""
    from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR

    upper = REGISTER_YEAR - 5 * AGE_BAND_LABELS.index(band)
    return (0 if band == "30_plus" else upper - 4), upper


class Period(NamedTuple):
    stock: int
    start: int
    end: int
    source: str


def fit_classes(weights: np.ndarray, counts: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Rake class shares while preserving family sizes and unsupported mass.

    Each row is a family's prior distribution within one survey cell. Structural
    zeros and fixed families may prevent convergence to the requested shares.
    Bound work per cell and diagnose residuals on the resulting fleet.
    """
    supported = (target > 0) & (weights.sum(axis=0) > 0)
    if supported.sum() < 2:
        return weights
    result = weights.copy()
    active = weights[:, supported]
    mass = active.sum(axis=1, keepdims=True)
    desired = target[supported] * (counts @ mass[:, 0]) / target[supported].sum()
    for _ in range(30):
        observed = counts @ active
        if np.allclose(observed, desired, atol=1e-8, rtol=1e-7):
            break
        active *= desired / observed
        totals = active.sum(axis=1, keepdims=True)
        active *= np.divide(mass, totals, out=np.zeros_like(mass), where=totals > 0)
    result[:, supported] = active
    return result


@dataclass(frozen=True)
class VariantTargets:
    periods: dict[tuple[str, str, int], Period]
    shares: dict[tuple[str, str, str], tuple[float, ...]]
    fuel_codes: dict[tuple[str, str, int], str] = field(default_factory=dict)
    adac_years: dict[tuple[str, str, int], set[int]] = field(default_factory=dict)

    @classmethod
    def read(cls, path: Path, *, model_age=False) -> VariantTargets:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["schema"] != (2 if model_age else 1):
            raise ValueError(f"{path}: unsupported variant table version")
        periods = {}
        for hsn, tsn, kw, stock, start, end, source in raw["periods"]:
            key = hsn, tsn, kw
            if (key in periods or not re.fullmatch(r"[A-Z0-9]{4}", hsn)
                    or not re.fullmatch(r"[A-Z0-9]{3}", tsn)
                    or any(type(x) is not int or x <= 0 for x in (kw, stock, start, end))
                    or not 1886 <= start <= end <= 2100
                    or source not in ("engine", "generation", "assignment")):
                raise ValueError(f"{path}: duplicate or invalid period for {key}")
            periods[key] = Period(stock, start, end, source)
        shares = {}
        for row in raw["targets"]:
            key = row["segment"], row["powertrain"], row["age_band"]
            values = np.asarray(row["shares"], dtype=float)
            if (key in shares or not key[0] or key[1] not in DRIVES
                    or key[2] not in (*AGE_BAND_LABELS, "all")
                    or values.shape != (len(CUTS_KW) + 1,) or not np.isfinite(values).all()
                    or (values < 0).any() or not np.isclose(values.sum(), 1, atol=1e-8, rtol=0)):
                raise ValueError(f"{path}: duplicate or invalid shares for {key}")
            shares[key] = tuple(values)
        if not periods or not shares:
            raise ValueError(f"{path}: empty stock or survey targets")
        codes = {}
        if model_age:
            from braunschweig.data.kba.hsn_tsn import ELECTRIFIED_FUELS

            for hsn, tsn, kw, code in raw["fuel_codes"]:
                key = hsn, tsn, kw
                if (key in codes or not re.fullmatch(r"[A-Z0-9]{4}", hsn)
                        or not re.fullmatch(r"[A-Z0-9]{3}", tsn)
                        or type(kw) is not int or kw <= 0 or code not in ELECTRIFIED_FUELS):
                    raise ValueError(f"{path}: invalid or duplicate SV 4.2 fuel for {key}")
                codes[key] = code
            if not codes:
                raise ValueError(f"{path}: missing SV 4.2 fuel codes")
        return cls(periods, shares, codes)

    def prior(self, pool, band):
        """Return stock mass per unique code overlapping the registration band."""
        # Defer the import because fleet_sampling_de imports the HSN/TSN matcher.
        from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR

        lower, upper = registration_window(band)
        weights = np.zeros(len(pool.hsn))
        seen = set()
        for i, key in enumerate(zip(pool.hsn, pool.tsn, pool.power_kw)):
            period = self.periods.get(key)
            if period is None or key in seen:
                continue
            seen.add(key)
            overlap = max(0, min(upper, period.end) - max(lower, period.start) + 1)
            extra = ()
            if period.source == "assignment" and key in self.adac_years:
                # The public catalogue lists individual trims. A missing trim
                # cannot establish that the engine was unavailable that year.
                extra = [y for y in self.adac_years[key] if period.end < y <= REGISTER_YEAR]
                overlap += sum(lower <= y <= upper for y in extra)
            if overlap > 0:
                # Uniform exposure over the observed or proxy interval up to
                # the fleet reference year. Never count future exposure.
                years = min(REGISTER_YEAR, period.end) - period.start + 1 + len(extra)
                weights[i] = period.stock * overlap / years
        if not weights.any():
            return None, "no_overlap" if seen else "no_stock_period"
        return weights / weights.sum(), "stock"

    def draws(self, groups, records, seed, sources, regional_rates):
        """Yield complete catalogue row indices for groups of exact matches."""
        counts = Counter()
        for (segment, drive, band), families in groups.items():
            supported = []
            for pool, indices in families.values():
                prior, reason = self.prior(pool, band)
                if prior is None:
                    counts[reason] += len(indices)
                    for i in indices:
                        sources[i] = f"hsn_tsn_exact_{reason}"
                    continue
                bins = np.searchsorted(CUTS_KW, pool.power_kw, side="right")
                supported.append((pool, indices, prior, bins))
            if not supported:
                continue
            weights = np.array([np.bincount(bins, weights=w, minlength=len(CUTS_KW) + 1)
                                for _, _, w, bins in supported])
            target = self.shares.get((segment, drive, band))
            source = "mid_age"
            if target is None:
                target = self.shares.get((segment, drive, "all"))
                source = "mid_pooled"
            if target is None:
                source = "stock_only" if drive in DRIVES else "stock_other_drive"
                fitted = weights
            else:
                sizes = np.array([len(indices) for _, indices, _, _ in supported])
                fitted = fit_classes(weights, sizes, np.asarray(target))
            for (pool, indices, prior, bins), base, adjusted in zip(supported, weights, fitted):
                factors = np.divide(adjusted, base, out=np.zeros_like(base), where=base > 0)
                probabilities = prior * factors[bins]
                cdf = np.cumsum(probabilities)
                mode = source
                proposal = offsets = None
                if target is not None and np.count_nonzero((base > 0) & (np.asarray(target) > 0)) < 2:
                    mode = "fixed_class"
                elif target is not None and drive in regional_rates:
                    common = (probabilities > 0) & (np.asarray(target)[bins] > 0)
                    proposal, offsets = regional_proposal(
                        regional_rates[drive], probabilities, pool.power_kw, common)
                counts[mode] += len(indices)
                for i in indices:
                    row = records[i]
                    rng = vehicle_power_rng(seed, row["household_id"], row["vehicle_id"])
                    draw = rng.random() * cdf[-1]
                    j = int(np.searchsorted(cdf, draw, side="right"))
                    alternative = None
                    if proposal is not None and np.isfinite(offsets[j]):
                        paired = min(draw - offsets[j], np.nextafter(proposal[-1], 0))
                        alternative = int(np.searchsorted(proposal, max(0, paired), side="right"))
                    sources[i] = mode
                    yield i, pool, j, alternative
        total = sum(counts.values())
        fallback = counts["no_overlap"] + counts["no_stock_period"]
        survey = counts["mid_age"] + counts["mid_pooled"]
        emit = logger.warning if fallback > total / 2 or counts["mid_pooled"] > survey / 2 else logger.info
        emit("[fleet_variants] exact=%d stock=%d (%.1f%%) fallback=%d (%.1f%%) "
             "sources=%s age-specific=%d/%d adjustable (%.1f%%)", total, total - fallback,
             100 * (total - fallback) / max(total, 1), fallback, 100 * fallback / max(total, 1),
             dict(counts), counts["mid_age"], survey, 100 * counts["mid_age"] / max(survey, 1))

    def label_periods(self, sources, tier, hsn, tsn, kw, records):
        """Report the selected dates after the full-stock regional decision."""
        dates = Counter()
        for i, mode in enumerate(sources):
            if tier[i] == "exact" and not mode.startswith("hsn_tsn_"):
                key = hsn[i], tsn[i], kw[i]
                source = self.periods[key].source
                if source == "assignment" and key in self.adac_years:
                    lower, upper = registration_window(records[i]["age_band"])
                    if any(lower <= y <= upper for y in self.adac_years[key]):
                        source = "adac"
                sources[i] = f"{mode}_{source}"
                dates[source] += 1
        n = sum(dates.values())
        emit = logger.warning if dates["assignment"] > n / 2 else logger.info
        emit("[fleet_variants] period sources=%s assignment proxy=%d/%d (%.1f%%)",
             dict(dates), dates["assignment"], n, 100 * dates["assignment"] / max(n, 1))
