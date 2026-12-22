"""Calibrate donor multiplicities after L2 placement, before expanding persons.

Keep the exact household size and every 100 m and 1 km contribution per slot.
A change of donor may alter district-only contributions, but only in combinations
that cancel exactly. Keep slots with different home and solve districts fixed.

The fit has no income total. SrV household bands and the MiD mix inside EUR 5600
to 7000 are its income goals. The placement (INKAR) target mean of each district
is reported next to the realised mean, never enforced: an exact mean conflicts
with the hard status controls and piles households up at the edges of every
status class.
"""

import logging
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.popsim import income_selection
from braunschweig.popsim.control_groups import evaluate_expression
from braunschweig.popsim.placement_income import label_expected_eur

logger = logging.getLogger(__name__)
WOLFSBURG = "03103"
SRV_TABLE = "braunschweig/srv/srv2023_income5_by_kreis.csv"
BANDS = ["income_lt_1500", "income_1500_2600", "income_2600_3600", "income_3600_5600", "income_ge_5600"]
PROFILE = ["grid", "size_h"]
FINE = ["5600_6000", "6000_6600", "6600_7000"]
# The goal of the fine mix is its reference share times the size of the EUR 5600
# to 7000 range. The size starts at the band-only fit and follows the fit result
# at most FINE_SIZE_UPDATES times, until it changes by less than FINE_SIZE_CHANGE.
FINE_SIZE_UPDATES = 2
FINE_SIZE_CHANGE = 0.01
# Slots tried per repeated donor in a cell. The search continues behind the last
# tried slot, so the next repeat sees others. Without this bound the time grows
# with the square of the slots of a profile that one donor dominates.
SWAP_CANDIDATES = 200
# Donor attributes in the district report, each labelled as fitted control or not.
REPORTED = ["RegioStaR7", "number_of_cars", "number_of_bicycles", "has_ebike"]


def _donor_tables(households, people, controls, expected):
    """Use actual rendered expressions, including optional and person controls."""
    if (
        not controls.control_field.is_unique
        or not households.H_ID.is_unique
        or not controls.geography.isin(["ZENSUS100m", "ZENSUS1km", "KREIS"]).all()
        or not controls.seed_table.isin(["households", "persons"]).all()
    ):
        raise ValueError("Invalid control catalogue or duplicate household IDs")
    donors = households.set_index("H_ID")[["H_GR", "oek_status"]].rename(
        columns={"H_GR": "size_h", "oek_status": "st"}
    )
    donors["y"] = expected
    donors["prior"] = households.set_index("H_ID").H_GEW
    if not (np.isfinite(donors.prior) & donors.prior.gt(0)).all():
        raise ValueError("Invalid MiD household weights")
    members = people.groupby("H_ID").size()
    if (
        not np.isfinite(donors).all().all()
        or (donors.y <= 0).any()
        or len(members) != len(donors)
        or not donors.size_h.eq(members.reindex(donors.index)).all()
    ):
        raise ValueError("Income calibration requires valid own incomes, status and complete MiD households")

    def hits(frame, table):
        masks = {
            r.control_field: evaluate_expression(r.expression, frame)
            for r in controls[controls.seed_table == table].itertuples()
        }
        return pd.DataFrame(masks, index=frame.index).groupby(frame.H_ID, sort=False).sum()

    matrix = hits(households, "households").join(hits(people, "persons"), validate="1:1")
    if matrix.isna().any().any() or len(matrix.columns) != len(controls):
        raise ValueError("Incomplete donor contributions to income calibration")
    district = controls.geography.eq("KREIS")
    # Factorize fixed-width rows by exact byte equality, not a lossy hash.
    grid = np.ascontiguousarray(matrix[controls.loc[~district, "control_field"]], dtype=np.int32)
    if not grid.shape[1] or not district.any():
        raise ValueError("Income calibration requires grid and district controls")
    donors["grid"] = pd.factorize(grid.view(f"S{grid.strides[0]}").ravel())[0]
    return donors, matrix[controls.loc[district, "control_field"]]


# The one rule per kind of setting of the step, shared by balance() and the stage's
# early check (braunschweig.popsim.stage._check_income_balance_settings).
SETTING_RULES = {
    "flag": ("a boolean", lambda value: isinstance(value, bool)),
    "weight": ("a positive finite number", lambda value: isinstance(value, (int, float))
               and not isinstance(value, bool) and bool(np.isfinite(value)) and value > 0),
    "limit": ("a positive integer", lambda value: type(value) is int and value > 0),
}


def check_setting(name, value, kind):
    """Raise a ValueError naming ``name`` unless ``value`` obeys the rule of ``kind``."""
    text, valid = SETTING_RULES[kind]
    if not valid(value):
        raise ValueError(f"{name} must be {text}, got {value!r}")


def _validate_shares(shares):
    if (
        not np.isfinite(shares).all()
        or (shares < 0).any()
        or not np.isclose(shares.sum(), 1, atol=0.00025, rtol=0)
    ):
        raise ValueError("Invalid SrV income shares (allowing four-decimal publication rounding)")


def band_counts(shares, size, capacity, floor=0):
    """Project the middle three shares onto the remainder after protecting both ends.

    The count below EUR 1500 is the SrV count, at most ``capacity`` and at least
    ``floor`` (the households that can only take donors below EUR 1500).
    """
    _validate_shares(shares)
    goal = shares * size
    goal[0] = max(floor, min(capacity, round(goal[0])))
    goal[-1] = round(goal[-1])
    goal[1:4] += (size - goal.sum()) / 3
    counts = np.floor(goal).astype(int)
    rank = np.argsort(counts - goal, kind="stable")
    counts[rank[: size - counts.sum()]] += 1
    if (counts < 0).any():
        raise ValueError(f"The middle SrV bands cannot absorb the counts at both ends: {counts.tolist()}")
    return counts


def _bands(values):
    return np.searchsorted([1500, 2600, 3600, 5600], values, side="right")


def validate_inputs(cells, cities, data_path):
    """Check all home districts before starting PopulationSim batches."""
    if "RegioStaR7" not in cells or cells.RegioStaR7.isna().any():
        raise ValueError("Income calibration requires complete home RegioStaR7 types")
    _require_cells(cells)
    for city in sorted(set(cities)):
        _validate_shares(_shares(data_path, city))


def _require_cells(frame):
    """The swap of repeated donors between cells needs the 100 m cell of every row."""
    if "ZENSUS100m" not in frame or frame.ZENSUS100m.isna().any():
        raise ValueError("Income calibration requires a complete ZENSUS100m column")


def _shares(data_path, city):
    """Use the published district shares or the region total for Wolfsburg (ADR-0269)."""
    srv = pd.read_csv(Path(data_path) / SRV_TABLE, comment="#", dtype={"code": str})
    level, code = ("total", "total") if city == WOLFSBURG else ("kreis", city)
    row = srv.loc[(srv.level == level) & (srv.code == code), BANDS]
    if len(row) != 1:
        raise ValueError(f"Expected one SrV {level} row for {code}")
    return row.iloc[0].to_numpy(dtype=float)


def _reference(data_path, households, donors, city, home_types, fine):
    if home_types.isna().any():
        raise ValueError("Income calibration requires complete home RegioStaR7 types")
    # MiD supplies the conditional mix only inside the 5600-7000 interval.
    # Weight each home type by its share of this district's placed households.
    share = home_types.value_counts(normalize=True)
    pool = households.loc[households.RegioStaR7.isin(share.index)].set_index("H_ID")
    if not (np.isfinite(pool.H_GEW) & (pool.H_GEW > 0)).all():
        raise ValueError("Invalid MiD household weights")
    weights = pool.H_GEW.groupby([pool.RegioStaR7, donors.y.reindex(pool.index)]).sum().unstack()
    weights = weights.reindex(index=share.index, columns=fine)
    if not weights.gt(0).all().all():
        raise ValueError("Missing comparable MiD households in the EUR 5600 to 7000 range")
    reference = share @ weights.div(weights.sum(axis=1), axis=0)
    return _shares(data_path, city), reference.to_numpy()


def _fit(d, slots, district, control_totals, seed, *, limits, extra=(), soft=None, strength=None):
    """Select one donor per slot: district controls and ``extra`` counts exact, ``soft`` as goals."""
    columns = [district.loc[d.H_ID].to_numpy(dtype=float)]
    totals = [control_totals]
    for indicators, counts in extra:
        columns.append(indicators)
        totals.append(counts)
    chosen = income_selection.select(
        d.row.to_numpy(),
        slots,
        np.column_stack(columns),
        np.concatenate(totals),
        seed=seed,
        prior=d.prior.to_numpy(),
        **limits,
        soft=soft,
        strength=strength,
    )
    return d.H_ID.to_numpy()[chosen]


def _low_income_floor(d, slots, frozen):
    """Return the households that can only hold an income below EUR 1500.

    These are the slots of profiles whose every candidate earns below EUR 1500,
    plus the border households below EUR 1500.
    """
    forced = int(slots[d.y.lt(1500).groupby(d.row).all().to_numpy()].sum())
    return forced + int(frozen.y.lt(1500).sum())


def _low_income_capacity(d, slots, current, frozen, donors):
    """Return the structural maximum below EUR 1500 and the size-based cap below it."""
    # Under-1500 donors all have status 1. Deduct profiles for which every
    # candidate uses a status-1 slot but earns at least EUR 1500.
    if not donors.loc[donors.y < 1500, "st"].eq(1).all():
        raise ValueError("MiD no longer supports the status-1 bound for incomes below EUR 1500")
    unavoidable = d.st.eq(1) & d.y.ge(1500)
    fixed = unavoidable.groupby(d.row).all()
    frozen_low = int(frozen.y.lt(1500).sum())
    structural = int(current.st.eq(1).sum() - slots[fixed.to_numpy()].sum()) + frozen_low
    # A goal near the structural maximum would erase the higher-income status-1
    # donors in flexible profiles. Cap it at the MiD share below EUR 1500 among
    # status-1 donors by household size (H_GEW-weighted, mixed by the L2 sizes of
    # the status-1 slots), but not below the profiles forced below EUR 1500.
    low = donors[donors.st.eq(1)]
    below = low.prior.where(low.y < 1500, 0).groupby(low.size_h).sum()
    ratios = below / low.prior.groupby(low.size_h).sum()
    wanted = current.loc[current.st.eq(1), "size_h"].map(ratios).sum()
    floor = _low_income_floor(d, slots, frozen)
    return structural, min(structural, max(floor, frozen_low + round(wanted)))


def _fit_distribution(
    city,
    d,
    slots,
    district,
    control_totals,
    seed,
    *,
    current,
    frozen,
    donors,
    households,
    data_path,
    srv_strength,
    fine_strength,
    limits,
):
    """Fit the SrV bands, then the MiD mix inside EUR 5600 to 7000. No income total.

    A surveyed district keeps its count below EUR 1500 exact; its four other bands
    are soft goals. Wolfsburg's five regional bands are all soft goals (ADR-0269).
    The goal below EUR 1500 lies between the households forced below EUR 1500 and
    the size-based cap.
    The band-only fit is the baseline of the fine mix and of the diversity guard.
    """
    size = len(current) + len(frozen)
    eur = label_expected_eur()
    fine = np.array([eur[name] for name in FINE])
    home_types = pd.concat([current.RegioStaR7, frozen.RegioStaR7])
    shares, reference = _reference(data_path, households, donors, city, home_types, fine)
    structural, capacity = _low_income_capacity(d, slots, current, frozen, donors)
    # An SrV count below the households that can only take incomes under EUR 1500
    # has no feasible fit. Raise the goal to them; the middle bands give way.
    floor = _low_income_floor(d, slots, frozen)
    srv_low = round(shares[0] * size)
    if floor > min(capacity, srv_low):
        logger.warning(
            "[income_balance] %s: the SrV count below EUR 1500 (%d households) lies under the %d households "
            "that can only take donors below EUR 1500 (forced profiles and border households); the goal is "
            "raised to this floor", city, srv_low, floor)
    counts = band_counts(shares, size, capacity, floor)
    remaining = counts - np.bincount(_bands(frozen.y), minlength=5)
    if (remaining < 0).any():
        raise ValueError("Frozen households exceed SrV class capacities")
    surveyed = city != WOLFSBURG
    # Regional proxies are less specific than district observations, so no
    # Wolfsburg band is an exact count.
    hard_bands = [0] if surveyed else []
    soft_bands = [1, 2, 3, 4] if surveyed else [0, 1, 2, 3, 4]
    indicator = np.eye(5)[_bands(d.y)]
    extra = [(indicator[:, hard_bands], remaining[hard_bands])] if hard_bands else []
    band_goal = remaining[soft_bands].astype(float)
    band_weight = np.full(len(soft_bands), float(srv_strength))
    baseline = _fit(d, slots, district, control_totals, seed + 1, limits=limits, extra=extra,
                    soft=(indicator[:, soft_bands], band_goal), strength=band_weight)
    border = frozen.y.value_counts().reindex(fine, fill_value=0).to_numpy()

    def fine_counts(ids):
        return donors.y.loc[ids].value_counts().reindex(fine, fill_value=0).to_numpy() + border

    previous = fine_counts(baseline)
    if not previous.sum():
        raise ValueError("No comparable households in the EUR 5600 to 7000 range")
    columns = np.column_stack([indicator[:, soft_bands], d.y.to_numpy()[:, None] == fine])
    weights = np.r_[band_weight, np.full(len(fine), float(fine_strength))]
    sizes = [int(previous.sum())]
    for update in range(FINE_SIZE_UPDATES + 1):
        goal = reference * sizes[-1]
        result = _fit(d, slots, district, control_totals, seed + 2, limits=limits, extra=extra,
                      soft=(columns, np.r_[band_goal, goal - border]), strength=weights)
        after = fine_counts(result)
        if update == FINE_SIZE_UPDATES or abs(after.sum() - sizes[-1]) < FINE_SIZE_CHANGE * sizes[-1]:
            break
        sizes.append(int(after.sum()))
    if not after.sum():
        raise ValueError("No comparable households in the EUR 5600 to 7000 range")
    distance_before, distance_after = (
        float(abs(counts / counts.sum() - reference).sum()) for counts in (previous, after))
    if distance_after > distance_before:
        # Both fits meet every exact margin. Close to the reference they differ by rounding
        # alone, so a larger distance is reported and warned about, never an error.
        logger.warning(
            "[income_balance] %s: the mix between EUR 5600 and 7000 is farther from its MiD reference after "
            "the fine fit (sum of absolute share differences %.4f, band-only fit %.4f)",
            city, distance_after, distance_before)
    guard_counts = pd.concat([pd.Series(baseline), frozen.H_ID]).value_counts()
    fitted = pd.Series(result, index=current.index).sort_index()
    # The margins of the diversity step include every income class, so it keeps
    # each class count of the fit and every district control.
    result = income_selection.spread_copies(
        fitted,
        frozen.H_ID,
        donors,
        district,
        minimum=len(guard_counts),
        cap=int(guard_counts.max()),
        seed=seed + 3,
        district_code=city,
        **limits,
    )
    replaced = int((result != fitted).sum())
    result = result.reindex(current.index)
    copies = pd.concat([result, frozen.H_ID]).value_counts()
    full = pd.concat([donors.y.loc[result], frozen.y])
    achieved = np.bincount(_bands(full), minlength=5)
    if not np.array_equal(achieved[hard_bands], counts[hard_bands]):
        raise ValueError("The SrV count below EUR 1500 changed after rounding")
    return result.to_numpy(), {
        "source": "srv_kreis" if surveyed else "srv_region_total",
        "srv_shares": shares.tolist(),
        "hard_bands": hard_bands,
        "band_goals": counts.tolist(),
        "band_counts": achieved.tolist(),
        "srv_band_strength": srv_strength,
        "fine_band_strength": fine_strength,
        "fine_range_sizes": sizes,
        "fine_updates": len(sizes) - 1,
        "fine_before": previous.tolist(),
        "fine_after": after.tolist(),
        "fine_reference": reference.tolist(),
        "fine_distance_before": distance_before,
        "fine_distance_after": distance_after,
        "min_donors": len(guard_counts),
        "max_copies_allowed": int(guard_counts.max()),
        "diversity_replacements": replaced,
        "missing_donors": max(0, len(guard_counts) - len(copies)),
        "copies_above_limit": int((copies - guard_counts.max()).clip(lower=0).sum()),
        "under_1500_capacity": capacity,
        "under_1500_structural_max": structural,
        "under_1500_floor": floor,
    }


def _separate_neighbours(ids, current, frozen, *, seed):
    """Swap same-profile slots only when neither incoming donor is in its new cell."""
    cells = current.ZENSUS100m.to_numpy()
    counts = Counter(zip(cells, ids))
    counts.update(zip(frozen.ZENSUS100m, frozen.H_ID))

    def repeated():
        return sum(count - 1 for count in counts.values() if count > 1)

    initial, stopped = repeated(), 0
    for profile, positions in current.groupby("row", sort=False).indices.items():
        if len(positions) < 2:
            continue
        repeats = [i for i in positions if counts[cells[i], ids[i]] > 1]
        if not repeats or len(set(ids[positions])) == 1:
            continue
        candidates = np.random.default_rng([seed, 2, int(profile)]).permutation(positions)
        tries, start = min(len(candidates), SWAP_CANDIDATES), 0
        for i in repeats:
            a, x = cells[i], ids[i]
            if counts[a, x] < 2:
                continue
            for step in range(tries):
                j = candidates[(start + step) % len(candidates)]
                b, y = cells[j], ids[j]
                if counts[a, y] or counts[b, x]:
                    continue
                counts[a, x] -= 1
                counts[b, y] -= 1
                counts[a, y] += 1
                counts[b, x] += 1
                ids[i], ids[j] = y, x
                break
            else:
                stopped += tries < len(candidates)
            start += step + 1
    logger.info(
        "[income_balance] repeated donors within a cell: %d before the swaps, %d remaining, "
        "%d searches stopped after %d slots", initial, repeated(), stopped, SWAP_CANDIDATES)
    return ids


def _district(
    city, homes, donors, district, target_mean, households, data_path, seed, srv_strength, fine_strength, limits,
    controlled,
):
    """Refit one home district; ``target_mean`` (EUR) is reported, not enforced."""
    interior = homes.solve_ars5.eq(city)
    current, frozen = homes[interior], homes[~interior]
    if current.empty:
        raise ValueError("No households with matching home and solve districts")
    mix = current.groupby(PROFILE).size().rename("slots").reset_index()
    mix["row"] = np.arange(len(mix))
    d = (
        donors.reset_index()
        .merge(mix, on=PROFILE, how="inner")
        .sort_values(["row", "H_ID"])
        .reset_index(drop=True)
    )
    slots = mix.slots.to_numpy()
    control_totals = district.loc[current.H_ID].sum().to_numpy(dtype=float)
    # Stable slot order within every grid profile, including when a donor repeats.
    current = (
        current.reset_index(names="pos")
        .merge(mix, on=PROFILE, how="left")
        .sort_values(["row", "pos"])
        .set_index("pos")
    )
    ids, report = _fit_distribution(
        city,
        d,
        slots,
        district,
        control_totals,
        seed,
        current=current,
        frozen=frozen,
        donors=donors,
        households=households,
        data_path=data_path,
        srv_strength=srv_strength,
        fine_strength=fine_strength,
        limits=limits,
    )
    ids = _separate_neighbours(ids, current, frozen, seed=seed)
    balanced = homes.H_ID.copy()
    balanced.loc[current.index] = ids
    report.update(
        repeats_in_cell_l2=int(homes.duplicated(["ZENSUS100m", "H_ID"]).sum()),
        repeats_in_cell_balanced=int(homes.assign(H_ID=balanced).duplicated(["ZENSUS100m", "H_ID"]).sum()),
    )
    if not np.array_equal(
        donors.loc[ids, PROFILE].to_numpy(), current[PROFILE].to_numpy()
    ) or not np.array_equal(district.loc[ids].sum().to_numpy(), control_totals):
        raise ValueError("Selected households changed a grid profile, size or district control")
    before = float(homes.y.mean())
    after = float((donors.y.loc[ids].sum() + frozen.y.sum()) / len(homes))
    if not np.isfinite(after):
        raise ValueError("Invalid expected district income after the balance")
    copies = pd.concat([pd.Series(ids), frozen.H_ID]).value_counts()
    l2 = homes.H_ID.value_counts()
    # Households whose donor changed: the copies gained over all donors. A donor sits
    # in one profile, so this sums the gains per profile; moved slots do not count.
    replaced = int(copies.sub(l2, fill_value=0).clip(lower=0).sum())
    survey = households.set_index("H_ID")

    def composition(chosen):
        selected = donors.loc[chosen]
        low = selected[selected.st.eq(1)]
        by_size = {str(int(n)): {"total": len(group), "under_1500": int(group.y.lt(1500).sum())}
                   for n, group in low.groupby("size_h")}
        # Controls fix the ownership counts, so only an attribute without a control
        # (normally the donor's own settlement type) can show the survey weights.
        types = survey.loc[chosen, "RegioStaR7"].value_counts(normalize=True).sort_index()
        attributes = {"RegioStaR7": {"shares": {str(int(k)): float(v) for k, v in types.items()}}}
        for name in REPORTED[1:]:
            if name in survey:
                attributes[name] = {"mean": float(survey.loc[chosen, name].mean())}
        for name, values in attributes.items():
            values["controlled"] = controlled[name]
        return {"status1_by_size": by_size, "attributes": attributes}

    report.update(
        distinct_l2=len(l2), max_copies_l2=int(l2.max()),
        l2=composition(homes.H_ID), balanced=composition(np.r_[ids, frozen.H_ID.to_numpy()]),
        target_eur=float(target_mean),
        realized_l2_eur=before,
        realized_after_eur=after,
        target_gap_eur=after - float(target_mean),
        frozen=len(frozen),
        distinct=len(copies),
        max_copies=int(copies.max()),
        replaced_households=replaced,
    )
    logger.info(
        "[income_balance] %s: %d households, expected mean EUR %.2f before (L2) and EUR %.2f after; "
        "placement target EUR %.2f is reported, not enforced (gap after %+.2f); %s",
        city, len(homes), before, after, target_mean, after - target_mean, report,
    )
    return pd.Series(ids, index=current.index), report


def balance(
    *,
    slots,
    households,
    people,
    controls,
    expected,
    targets,
    seed,
    data_path,
    srv_band_strength=16.0,
    fine_band_strength=4.0,
    node_limit=20000,
    maxiter=100000,
):
    """Return a verified donor ID per slot in input order and district diagnostics.

    ``targets`` maps each home district to its placement target mean in EUR. It is
    reported against the realised mean (``target_gap_eur``), never fitted.
    ``srv_band_strength`` weighs the soft SrV band goals and ``fine_band_strength``
    the MiD mix inside EUR 5600 to 7000; each penalises weight * (count - goal)**2
    / (2 * goal) against the entropy of the donor weights.
    """
    for name, value, kind in (("srv_band_strength", srv_band_strength, "weight"),
                              ("fine_band_strength", fine_band_strength, "weight"),
                              ("node_limit", node_limit, "limit"), ("maxiter", maxiter, "limit")):
        check_setting(name, value, kind)
    _require_cells(slots)
    donors, district = _donor_tables(households, people, controls, expected)
    controlled = {name: bool(controls.expression.str.contains(rf"\bhouseholds\.{name}\b").any()) for name in REPORTED}
    homes = slots.reset_index(drop=True).join(donors, on="H_ID", validate="m:1")
    homes["solve_ars5"] = homes.KREIS.astype(str).str.zfill(5)
    if (
        homes[["ars5", "grid", "size_h", "y"]].isna().any().any()
        or not homes.solve_ars5.str.fullmatch(r"[0-9]{5}").all()
        or set(homes.ars5) != set(targets)
        or not all(np.isfinite(v) and v > 0 for v in targets.values())
    ):
        raise ValueError("Missing donor, invalid district or incomplete income targets")
    result = homes.H_ID.copy()
    reports = {}
    for city, group in homes.groupby("ars5"):
        try:
            # Dedicated income stream, independent of district order and other stages.
            district_seed = int(np.random.SeedSequence([seed, 277, int(city)]).generate_state(1)[0])
            logger.info("[income_balance] solving district %s", city)
            chosen, reports[city] = _district(
                city,
                group,
                donors,
                district,
                targets[city],
                households,
                data_path,
                district_seed % (2**32 - 3),
                srv_band_strength,
                fine_band_strength,
                {"node_limit": node_limit, "maxiter": maxiter},
                controlled,
            )
        except ValueError as exc:
            raise ValueError(f"[income_balance] {city}: {exc}") from exc
        result.loc[chosen.index] = chosen
    result.index = slots.index
    logger.info(
        "[income_balance] SrV district references %d/%d, region substitute %d/%d (ADR-0269)",
        len(reports) - int(WOLFSBURG in reports),
        len(reports),
        int(WOLFSBURG in reports),
        len(reports),
    )
    kept = sum(bool(report["missing_donors"] or report["copies_above_limit"]) for report in reports.values())
    log = logger.warning if kept else logger.info
    log("[income_balance] donor diversity limits met in %d/%d districts, preceding assignment kept in %d",
        len(reports) - kept, len(reports), kept)
    return result, reports
