"""Stock-weighted engine selection within strict family, drive and age pools."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Optional

import numpy as np

from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS, EURO6_SUBSTAGE_LABELS
from braunschweig.synthesis.vehicles.power import (
    POWER_BIN_EDGES_KW, REGIONAL_THRESHOLD_KW, regional_proposal, vehicle_power_rng,
)
from braunschweig.synthesis.vehicles.registered_proportions import limit_shares

if TYPE_CHECKING:
    from braunschweig.data.kba.hsn_tsn import VariantPool

logger = logging.getLogger(__name__)
TABLE = "fleet_variant_power.json"
MODEL_TABLE = "fleet_model_age.json"
# Retain the weak-match class boundaries except for the published A7.2 split.
CUTS_KW = (65, 100, 130, 180)
DRIVES = ("petrol", "diesel")


def supports(groups, label):
    """Without a drawn substage any Euro 6 group supports the headline."""
    return label in groups or (label == "euro6" and any(g in EURO6_SUBSTAGE_LABELS for g in groups))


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


def fit_classes(weights: np.ndarray, counts: np.ndarray, target: np.ndarray, *, registered: Optional[np.ndarray] = None,
                max_ratio: Optional[float] = None) -> np.ndarray:
    """Rake class shares while preserving family sizes and unsupported mass.

    Each row is a family's prior distribution within one survey cell. Structural
    zeros and fixed families may prevent convergence to the requested shares.
    Bound work per cell and diagnose residuals on the resulting fleet.

    With ``max_ratio`` no class of a family gets more than this multiple of its
    ``registered`` share (default ``weights``). Other families take the rest.
    """
    supported = (target > 0) & (counts @ weights > 0)
    if supported.sum() < 2:
        return weights
    result = weights.copy()
    active = weights[:, supported]
    mass = active.sum(axis=1, keepdims=True)
    desired = target[supported] * (counts @ mass[:, 0]) / target[supported].sum()
    # The families below the limit need more rounds to take the rest.
    for _ in range(30 if max_ratio is None else 100):
        observed = counts @ active
        if np.allclose(observed, desired, atol=1e-8, rtol=1e-7):
            break
        active *= desired / observed
        totals = active.sum(axis=1, keepdims=True)
        active *= np.divide(mass, totals, out=np.zeros_like(mass), where=totals > 0)
        if max_ratio is not None:
            active = limit_shares(active, (weights if registered is None else registered)[:, supported], max_ratio)
    result[:, supported] = active
    return result


@dataclass
class _FamilyFit:
    pool: VariantPool
    indices: list[int]
    prior: np.ndarray
    bins: np.ndarray
    base: np.ndarray
    fitted: np.ndarray
    segment: str
    drive: str
    band: str
    source: str
    target: tuple[float, ...] | np.ndarray | None
    regional_factors: np.ndarray | None = None

    def probabilities(self, shares):
        """Retain the age-compatible stock ratios within each power class."""
        factors = np.divide(shares, self.base, out=np.zeros_like(self.base), where=self.base > 0)
        return self.prior * factors[self.bins]


@dataclass(frozen=True)
class VariantTargets:
    periods: dict[tuple[str, str, int], Period]
    shares: dict[tuple[str, str, str], tuple[float, ...]]
    fuel_codes: dict[tuple[str, str, int], str] = field(default_factory=dict)
    adac_years: dict[tuple[str, str, int], set[int]] = field(default_factory=dict)
    age_margins: dict[tuple[str, str], tuple[float, ...]] = field(default_factory=dict)
    segment_means: dict[tuple[str, str, str], float] = field(default_factory=dict)
    #: The survey and the Euro classes lift a power class, a type or an age to at most this multiple of its registered share
    #: within a series (ADR-0300). ``None``: no limit.
    max_ratio: Optional[float] = None

    @classmethod
    def read(cls, path: Path, *, model_age=False, age_margins=False) -> VariantTargets:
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
        shares, margins, means = {}, {}, {}
        for row in raw["targets"]:
            key = row["segment"], row["powertrain"], row["age_band"]
            values = np.asarray(row["shares"], dtype=float)
            if (key in shares or not key[0] or key[1] not in DRIVES
                    or key[2] not in (*AGE_BAND_LABELS, "all")
                    or values.shape != (len(CUTS_KW) + 1,) or not np.isfinite(values).all()
                    or (values < 0).any() or not np.isclose(values.sum(), 1, atol=1e-8, rtol=0)):
                raise ValueError(f"{path}: duplicate or invalid shares for {key}")
            segment, drive, band = key
            if segment == "all":
                if (drive, band) in margins or band == "all" or np.count_nonzero(values) < 2:
                    raise ValueError(f"{path}: invalid drive and age margin for {drive}, {band}")
                margins[drive, band] = tuple(values)
                continue
            shares[key] = tuple(values)
            if age_margins and band != "all":
                mean = row.get("mean_kw")
                if (not isinstance(mean, (float, int))
                        or not POWER_BIN_EDGES_KW[0] <= mean <= POWER_BIN_EDGES_KW[-1]):
                    raise ValueError(f"{path}: missing or invalid mean for {key}. "
                                     "Rebuild with scripts/build_fleet_variant_power.py")
                means[key] = mean
        if age_margins and not margins:
            raise ValueError(f"{path}: missing drive and age margins. "
                             "Rebuild with scripts/build_fleet_variant_power.py")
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
        return cls(periods, shares, codes, age_margins=margins if age_margins else {}, segment_means=means)

    def cars_by_age(self, key):
        """Registered cars of a type code per age band, in the order of ``AGE_BAND_LABELS``."""
        return np.array([self._cars_in(key, *registration_window(band)) for band in AGE_BAND_LABELS])

    def _listed_later(self, key):
        """Years after an assignment proxy in which the public catalogue still lists the type."""
        # Defer the import because fleet_sampling_de imports the HSN/TSN matcher.
        from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR

        period = self.periods[key]
        if period.source != "assignment":
            return []
        # The public catalogue lists individual trims. A missing trim
        # cannot establish that the engine was unavailable that year.
        return [y for y in self.adac_years.get(key, ()) if period.end < y <= REGISTER_YEAR]

    def _cars_in(self, key, lower, upper):
        from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR

        period, extra = self.periods[key], self._listed_later(key)
        overlap = max(0, min(upper, period.end) - max(lower, period.start) + 1) + sum(lower <= y <= upper for y in extra)
        if overlap <= 0:
            return 0.0
        # Uniform exposure over the observed or proxy interval up to
        # the fleet reference year. Never count future exposure.
        years = min(REGISTER_YEAR, period.end) - period.start + 1 + len(extra)
        return period.stock * overlap / years

    def _dated(self, pool):
        """``(row, key)`` of every type code of a pool with known years, once per code."""
        seen = set()
        for i, key in enumerate(zip(pool.hsn, pool.tsn, pool.power_kw)):
            if key in self.periods and key not in seen:
                seen.add(key)
                yield i, key

    def _registered(self, pool, band):
        """Registered cars of the age band per row of a pool."""
        lower, upper = registration_window(band)
        weights = np.zeros(len(pool.hsn))
        for i, key in self._dated(pool):
            weights[i] = self._cars_in(key, lower, upper)
        factors = getattr(pool, "stock_factors", None)
        if factors is not None:
            weights *= factors[:, AGE_BAND_LABELS.index(band)]
        return weights

    def registered_ages(self, pool):
        """Registered cars of a pool per age band, in the order of ``AGE_BAND_LABELS``."""
        return np.array([self._registered(pool, band).sum() for band in AGE_BAND_LABELS])

    def prior(self, pool, band):
        """Return stock mass per unique code overlapping the registration band."""
        weights = self._registered(pool, band)
        if not weights.any():
            return None, "no_overlap" if any(True for _ in self._dated(pool)) else "no_stock_period"
        return weights / weights.sum(), "stock"

    def _nearest(self, pool, band):
        """Shares of the types sold closest to the years of the band, by all their registered cars; ``None`` without a date."""
        lower, upper = registration_window(band)
        distance, cars = np.full(len(pool.hsn), np.inf), np.zeros(len(pool.hsn))
        for i, key in self._dated(pool):
            period = self.periods[key]
            years = [(period.start, period.end), *((y, y) for y in self._listed_later(key))]
            distance[i] = min(max(lower - last, first - upper, 0) for first, last in years)
            cars[i] = period.stock
        if not cars.any():
            return None
        cars[distance > distance.min()] = 0
        factors = getattr(pool, "stock_factors", None)
        if factors is not None and (counted := cars * factors[:, AGE_BAND_LABELS.index(band)]).any():
            cars = counted
        return cars / cars.sum()

    def common_enough(self, registered, drawn=1.0):
        """May cars move to something with this ``registered`` share, if its share of the fleet can become ``drawn`` by that?

        Types of a series and age can get all its cars, so ``drawn`` is 1 for them.
        """
        return self.max_ratio is None or registered * self.max_ratio >= drawn * (1 - 1e-9)

    def _balance(self, families, records, regional_rates, regional_kw):
        """Reconcile the segment fits with the survey margins at fixed family sizes."""
        by_age = defaultdict(list)
        by_drive = defaultdict(list)
        eligible = covered = limited = checked = 0
        for row in families:
            if row.drive in regional_rates:
                by_drive[row.drive].append(row)
            if row.target is None:
                continue
            eligible += len(row.indices)
            if (row.drive, row.band) in self.age_margins:
                by_age[row.drive, row.band].append(row)
                covered += len(row.indices)

        for key, group in by_age.items():
            target = np.asarray(self.age_margins[key])
            sizes = np.array([len(row.indices) for row in group])
            fitted = fit_classes(np.array([row.fitted for row in group]), sizes, target,
                                 registered=np.array([row.base for row in group]), max_ratio=self.max_ratio)
            # Only move towards the pooled margin as far as the segment's
            # observed mean allows. Calculate this before the regional step.
            segments = defaultdict(list)
            for i, row in enumerate(group):
                segments[row.segment].append(i)
            for segment, indices in segments.items():
                mean = self.segment_means.get((segment, *key))
                if mean is None:
                    continue
                checked += sizes[indices].sum()
                before = after = 0.0
                for i in indices:
                    row = group[i]
                    kw = row.pool.power_kw
                    before += sizes[i] * (row.probabilities(row.fitted) @ kw)
                    after += sizes[i] * (row.probabilities(fitted[i]) @ kw)
                if after != before:
                    fraction = np.clip((mean * sizes[indices].sum() - before) / (after - before), 0, 1)
                    if fraction < 1:
                        limited += sizes[indices].sum()
                        for i in indices:
                            fitted[i] = (1 - fraction) * group[i].fitted + fraction * fitted[i]
            for row, weights in zip(group, fitted):
                row.fitted = weights
                row.target = target
                row.source = "mid_drive_age"

        emit = logger.warning if covered < eligible / 2 else logger.info
        emit("[fleet_power_margins] covered=%d/%d (%.1f%%) segment fallback=%d cells=%d "
             "segment mean available=%d limited=%d no mean=%d",
             covered, eligible, 100 * covered / max(1, eligible), eligible - covered, len(by_age),
             checked, limited, covered - checked)

        # Build a paired proposal. The existing full-stock check still decides
        # whether to accept it. Count the weak matches under their proposal.
        high = np.r_[False, np.asarray(CUTS_KW) >= REGIONAL_THRESHOLD_KW]
        split = np.column_stack((~high, high)).astype(float)
        for drive, group in by_drive.items():
            target, _ = regional_rates[drive]
            outside = np.fromiter((r["powertrain"] == drive for r in records), dtype=bool)
            for row in group:
                outside[row.indices] = False
            locked = np.bincount((regional_kw[outside] >= REGIONAL_THRESHOLD_KW).astype(int),
                                 minlength=2).astype(float)
            # Unsupported age classes keep their probability. Include their
            # expected counts as fixed contributions to the regional margin.
            sizes = np.array([len(row.indices) for row in group])
            weights = np.array([row.fitted for row in group])
            # Stock-only families will still replace their provisional draws.
            # All of their expected mass belongs to the fixed contribution.
            supported = np.zeros_like(weights, dtype=bool)
            for i, row in enumerate(group):
                if row.target is not None:
                    supported[i] = np.asarray(row.target) > 0
            locked += sizes @ ((weights * ~supported) @ split)
            active = (weights * supported) @ split
            adjusted = fit_classes(np.vstack([active, np.eye(2)]), np.r_[sizes, locked],
                                   np.array([1 - target, target]))[:-2]
            for row, baseline, proposal in zip(group, active, adjusted):
                if (baseline > 0).all():
                    row.regional_factors = proposal / baseline

    def draws(self, groups, records, seed, sources, regional_rates, *, regional_kw=None, report=None):
        """Yield complete catalogue row indices for groups of exact matches.

        A car from years without a type of its series keeps its unweighted engine, or gets one of the nearest types by
        registered cars where a limit is set.
        """
        counts = Counter()
        mixed = defaultdict(Counter)
        rows = []
        for (segment, drive, band), families in groups.items():
            supported = []
            for pool, indices in families.values():
                prior, reason = self.prior(pool, band)
                if getattr(pool, "mixed_fuels", None) is not None:
                    n_fuels = len(set(pool.mixed_fuels[prior > 0])) if prior is not None else 0
                    mixed[drive][n_fuels] += len(indices)
                if prior is None and self.max_ratio is not None:
                    nearest = self._nearest(pool, band)
                    if nearest is not None:
                        bins = np.searchsorted(CUTS_KW, pool.power_kw, side="right")
                        base = np.bincount(bins, weights=nearest, minlength=len(CUTS_KW) + 1)
                        rows.append(_FamilyFit(pool, indices, nearest, bins, base, base, segment, drive, band,
                                               "stock_nearest", None))
                        continue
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
                fitted = fit_classes(weights, sizes, np.asarray(target), max_ratio=self.max_ratio)
            for (pool, indices, prior, bins), base, adjusted in zip(supported, weights, fitted):
                rows.append(_FamilyFit(pool, indices, prior, bins, base, adjusted, segment, drive, band,
                                       source, target))
        if self.age_margins:
            self._balance(rows, records, regional_rates, regional_kw)
        for row in rows:
            probabilities = row.probabilities(row.fitted)
            cdf = np.cumsum(probabilities)
            mode = row.source
            proposal = offsets = None
            if row.target is not None:
                supported = np.asarray(row.target) > 0
                if np.count_nonzero((row.base > 0) & supported) < 2:
                    mode = "fixed_class"
                elif row.drive in regional_rates:
                    common = (probabilities > 0) & supported[row.bins]
                    proposal, offsets = regional_proposal(
                        regional_rates[row.drive], probabilities, row.pool.power_kw, common,
                        factors=row.regional_factors)
            counts[mode] += len(row.indices)
            for i in row.indices:
                record = records[i]
                rng = vehicle_power_rng(seed, record["household_id"], record["vehicle_id"])
                draw = rng.random() * cdf[-1]
                j = int(np.searchsorted(cdf, draw, side="right"))
                alternative = None
                if proposal is not None and np.isfinite(offsets[j]):
                    paired = min(draw - offsets[j], np.nextafter(proposal[-1], 0))
                    alternative = int(np.searchsorted(proposal, max(0, paired), side="right"))
                sources[i] = mode
                yield i, row.pool, j, alternative
        total = sum(counts.values())
        fallback = counts["no_overlap"] + counts["no_stock_period"] + counts["stock_nearest"]
        age_specific = counts["mid_age"] + counts["mid_drive_age"]
        survey = age_specific + counts["mid_pooled"]
        if report is not None:
            report["variants"] = dict(exact=total, stock=total - fallback, fallback=fallback,
                                      sources=dict(counts), age_specific=age_specific, adjustable=survey)
        emit = logger.warning if fallback > total / 2 or counts["mid_pooled"] > survey / 2 else logger.info
        emit("[fleet_variants] exact=%d stock=%d (%.1f%%) fallback=%d (%.1f%%) "
             "sources=%s age-specific=%d/%d adjustable (%.1f%%)", total, total - fallback,
             100 * (total - fallback) / max(total, 1), fallback, 100 * fallback / max(total, 1),
             dict(counts), age_specific, survey, 100 * age_specific / max(survey, 1))
        for drive, support in mixed.items():
            n = sum(support.values())
            if report is not None:
                report.setdefault("mixed_fuels", {})[drive] = dict(
                    multiple_dated=n - support[0] - support[1], one_dated=support[1], undated=support[0])
            emit = logger.warning if support[0] > n / 2 else logger.info
            emit("[fleet_variants] %s mixed fuels=%d multiple dated=%d one dated=%d "
                 "undated=%d (%.1f%%)", drive, n, n - support[0] - support[1], support[1],
                 support[0], 100 * support[0] / n)

    def replacements(self, groups, records, seed, hsn, tsn, kw, supported_groups, *, report=None):
        """Resolve Euro conflicts after the regional decision, at fixed catalogue kW."""
        allowed = cache(supported_groups)
        counts = Counter()
        for (_, drive, band), families in groups.items():
            if drive not in DRIVES:
                continue
            for pool, indices in families.values():
                prior, _ = self.prior(pool, band)
                if prior is None:
                    continue
                # All fitted and regional factors are constant at a given kW.
                # The conditional probabilities are therefore the dated stock ratios.
                alternatives = {}
                for i in indices:
                    record = records[i]
                    group = record["euro_class"]
                    if group == "euro6" and record.get("euro6_substage") in EURO6_SUBSTAGE_LABELS:
                        group = record["euro6_substage"]
                    rating = int(kw[i])
                    supported = allowed((hsn[i], tsn[i], rating), band)
                    if not supported:
                        counts["unresolved"] += 1
                        continue
                    if supports(supported, group):
                        counts["compatible"] += 1
                        continue
                    if (rating, group) not in alternatives:
                        candidates = [j for j in np.flatnonzero((prior > 0) & (pool.power_kw == rating))
                                      if supports(allowed((pool.hsn[j], pool.tsn[j], rating), band), group)]
                        alternatives[rating, group] = candidates, np.cumsum(prior[candidates])
                    candidates, cdf = alternatives[rating, group]
                    if not candidates:
                        # No emission code of the KBA stands for "other".
                        counts["unresolved" if group == "other" else "no_alternative"] += 1
                        continue
                    if not self.common_enough(cdf[-1]):
                        counts["too_rare"] += 1
                        continue
                    counts["replaced"] += 1
                    j = candidates[0]
                    if len(candidates) > 1:
                        rng = vehicle_power_rng(seed, record["household_id"], record["vehicle_id"])
                        # The first variate selected the conflicting row and is
                        # no longer uniform conditional on that selection.
                        draw = rng.random(2)[1] * cdf[-1]
                        j = candidates[np.searchsorted(cdf, draw, side="right")]
                    yield i, pool, j
        n = sum(counts.values())
        fallback = counts["unresolved"] + counts["no_alternative"] + counts["too_rare"]
        if report is not None:
            keys = ["compatible", "replaced", "unresolved", "no_alternative"]
            report["euro_choices"] = {key: counts[key] for key in keys + ["too_rare"] * (self.max_ratio is not None)}
        emit = logger.warning if fallback > n / 2 else logger.info
        emit("[fleet_variants] dated conventional=%d Euro choices=%s retained without "
             "support=%d (%.1f%%)", n, dict(counts), fallback, 100 * fallback / max(n, 1))

    def period_source(self, key, band):
        """Return the date source used in the power provenance column."""
        source = self.periods[key].source
        if source == "assignment" and key in self.adac_years:
            lower, upper = registration_window(band)
            if any(lower <= y <= upper for y in self.adac_years[key]):
                return "adac"
        return source

    def label_periods(self, sources, tier, hsn, tsn, kw, records):
        """Report the selected dates after the full-stock regional decision."""
        dates = Counter()
        for i, mode in enumerate(sources):
            if tier[i] == "exact" and not mode.startswith("hsn_tsn_"):
                key = hsn[i], tsn[i], kw[i]
                source = self.period_source(key, records[i]["age_band"])
                sources[i] = f"{mode}_{source}"
                dates[source] += 1
        n = sum(dates.values())
        emit = logger.warning if dates["assignment"] > n / 2 else logger.info
        emit("[fleet_variants] period sources=%s assignment proxy=%d/%d (%.1f%%)",
             dict(dates), dates["assignment"], n, 100 * dates["assignment"] / max(n, 1))
