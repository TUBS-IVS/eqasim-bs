"""Experimental variants of ``income_balance._fit_distribution`` (harness only, never production).

``make(options, production)`` returns a drop-in replacement. With empty options it must
reproduce the production function exactly; the runner proves that by comparing assignments.

Options (all optional), applied only to the districts in ``cities`` (default Braunschweig):
    hard_bands     list of SrV band indices kept as exact counts (default [0, 1, 3, 4])
    soft_bands     {band index: strength} SrV bands used as soft goals instead
    pins           income labels whose counts are held at the mean-only fit
                   (default under_500, 500_900, over_7000)
    guard          hold the 3600_4000 count at the intermediate fit (default true)
    fine_labels    labels of the MiD fine reference (default 5600_6000, 6000_6600, 6600_7000)
    fine_strength  penalty weight of the fine reference (default: the district strength)
    refits         extra fits that update the size of the fine range (default 0)
    tolerate_diversity_failure  keep the fit if the donor diversity step finds no solution
    cap_always     apply the household-size cap on incomes below EUR 1500 unconditionally
"""

import logging

import numpy as np
import pandas as pd

from braunschweig.popsim import income_balance as ib
from braunschweig.popsim import income_selection
from braunschweig.popsim.placement_income import label_expected_eur

logger = logging.getLogger("peak.expfit")
DEFAULT_PINS = ["under_500", "500_900", "over_7000"]


def make(options, production):
    cities = set(options.get("cities", ["03101"]))

    def fit_distribution(city, d, slots, district, target, total_eur, tolerance, seed, *, current, frozen,
                         donors, households, data_path, strength, initial, limits):
        if city not in cities:
            return production(city, d, slots, district, target, total_eur, tolerance, seed, current=current,
                              frozen=frozen, donors=donors, households=households, data_path=data_path,
                              strength=strength, initial=initial, limits=limits)
        size = len(current) + len(frozen)
        eur = label_expected_eur()
        fine_labels = list(options.get("fine_labels", ib.FINE))
        fine = np.array([eur[name] for name in fine_labels])
        home_types = pd.concat([current.RegioStaR7, frozen.RegioStaR7])
        shares, reference = ib._reference(data_path, households, donors, city, home_types, fine)
        if not donors.loc[donors.y < 1500, "st"].eq(1).all():
            raise ValueError("MiD no longer supports the status-1 bound for incomes below EUR 1500")
        unavoidable = d.st.eq(1) & d.y.ge(1500)
        fixed = unavoidable.groupby(d.row).all()
        capacity = int(current.st.eq(1).sum() - slots[fixed.to_numpy()].sum() + frozen.y.lt(1500).sum())
        structural = capacity
        if options.get("cap_always", False) or round(shares[0] * size) >= capacity:
            low = donors[donors.st.eq(1)]
            below = low.prior.where(low.y < 1500, 0).groupby(low.size_h).sum()
            ratios = below / low.prior.groupby(low.size_h).sum()
            wanted = current.loc[current.st.eq(1), "size_h"].map(ratios).sum()
            forced = slots[d.y.lt(1500).groupby(d.row).all().to_numpy()].sum()
            floor = max(int(forced), int(donors.y.loc[initial].lt(900).sum()))
            capacity = min(capacity, int(frozen.y.lt(1500).sum()) + max(floor, round(wanted)))
        counts = ib.band_counts(shares, size, capacity)
        remaining = counts - np.bincount(ib._bands(frozen.y), minlength=5)
        if (remaining < 0).any():
            raise ValueError("Frozen households exceed SrV class capacities")
        hard = [int(b) for b in options.get("hard_bands", [0, 1, 3, 4])]
        soft_bands = {int(b): float(s) for b, s in options.get("soft_bands", {}).items()}
        if set(hard) & set(soft_bands):
            raise ValueError("A band cannot be hard and soft")
        pin_labels = list(options.get("pins", DEFAULT_PINS))
        y = d.y.to_numpy()[:, None]
        band_indicator = np.eye(5)[ib._bands(d.y)]
        extra = []
        if hard:
            extra.append((band_indicator[:, hard], remaining[hard]))
        if pin_labels:
            pins = [eur[label] for label in pin_labels]
            extra.append(
                (y == pins, donors.y.loc[initial].value_counts().reindex(pins, fill_value=0).to_numpy()))
        border = frozen.y.value_counts().reindex(fine, fill_value=0).to_numpy()
        ordered = sorted(soft_bands)
        band_strength = np.array([soft_bands[b] for b in ordered], dtype=float)
        if ordered:
            band_soft = (band_indicator[:, ordered], remaining[ordered].astype(float))
            baseline = ib._fit(d, slots, district, target, total_eur, tolerance, seed + 1, limits=limits,
                               extra=extra, soft=band_soft, strength=band_strength)
        else:
            band_soft = None
            baseline = ib._fit(d, slots, district, target, total_eur, tolerance, seed + 1, limits=limits,
                               extra=extra)
        before = donors.y.loc[baseline].value_counts()
        if options.get("guard", True):
            guard = eur["3600_4000"]
            extra.append((y == guard, [before.get(guard, 0)]))
        fine_strength = options.get("fine_strength", strength)
        fine_total = before.reindex(fine, fill_value=0).sum() + border.sum()
        previous = donors.y.loc[baseline].value_counts().reindex(fine, fill_value=0).to_numpy() + border
        rounds = 0
        while True:
            goal = reference * fine_total
            columns = (y == fine).astype(float)
            if band_soft is None:
                soft, weight = (columns, goal - border), fine_strength
            else:
                soft = (np.column_stack([band_soft[0], columns]), np.r_[band_soft[1], goal - border])
                weight = np.r_[band_strength, np.full(len(fine), float(fine_strength))]
            result = ib._fit(d, slots, district, target, total_eur, tolerance, seed + 2, limits=limits,
                             extra=extra, soft=soft, strength=weight)
            after = donors.y.loc[result].value_counts().reindex(fine, fill_value=0).to_numpy() + border
            if rounds >= int(options.get("refits", 0)) or abs(after.sum() - fine_total) <= 0.01 * fine_total:
                break
            fine_total = after.sum()
            rounds += 1
        if not previous.sum() or not after.sum():
            raise ValueError("No comparable households in the fine range")
        worsened = bool(
            abs(after / after.sum() - reference).sum() > abs(previous / previous.sum() - reference).sum())
        if worsened and not options:
            raise ValueError("The fine-band fit worsened the MiD distribution")
        guard_counts = pd.concat([pd.Series(baseline), frozen.H_ID]).value_counts()
        diversity_failed = None
        try:
            result = income_selection.spread_copies(
                pd.Series(result, index=current.index).sort_index(), frozen.H_ID, donors, district,
                minimum=len(guard_counts), cap=int(guard_counts.max()), seed=seed + 3, **limits,
            ).reindex(current.index)
        except ValueError as error:
            if not options.get("tolerate_diversity_failure", False):
                raise
            diversity_failed = str(error)
            logger.warning("[expfit] diversity step failed, keeping the fit: %s", error)
            result = pd.Series(result, index=current.index)
        full = pd.concat([donors.y.loc[result], frozen.y])
        achieved = np.bincount(ib._bands(full), minlength=5)
        if hard and not np.array_equal(achieved[hard], counts[hard]):
            raise ValueError("Protected income classes changed after rounding")
        if len(hard) == 4 and not np.array_equal(achieved, counts):
            raise ValueError("Protected income classes changed after rounding")
        return result.to_numpy(), {
            "source": "srv_kreis",
            "srv_shares": shares.tolist(),
            "band_counts": achieved.tolist(),
            "band_goals": counts.tolist(),
            "fine_before": previous.tolist(),
            "fine_after": after.tolist(),
            "fine_reference": reference.tolist(),
            "strength": strength,
            "min_donors": len(guard_counts),
            "max_copies_allowed": int(guard_counts.max()),
            "under_1500_capacity": capacity,
            "under_1500_structural_max": structural,
            "experiment": dict(options),
            "fine_worsened": worsened,
            "fine_refits": rounds,
            "diversity_failed": diversity_failed,
        }

    return fit_distribution
