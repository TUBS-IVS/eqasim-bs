"""Calibrate donor multiplicities after L2 placement, before expanding persons.

Keep the exact household size and every 100 m and 1 km contribution per slot.
A change of donor may alter district-only contributions, but only in combinations
that cancel exactly. Keep slots with different home and solve districts fixed.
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


def _validate_shares(shares):
    if (
        not np.isfinite(shares).all()
        or (shares < 0).any()
        or not np.isclose(shares.sum(), 1, atol=0.00025, rtol=0)
    ):
        raise ValueError("Invalid SrV income shares (allowing four-decimal publication rounding)")


def band_counts(shares, size, capacity):
    """Project the middle three shares onto the remainder after protecting both ends."""
    _validate_shares(shares)
    goal = shares * size
    goal[0] = min(capacity, round(goal[0]))
    goal[-1] = round(goal[-1])
    goal[1:4] += (size - goal.sum()) / 3
    counts = np.floor(goal).astype(int)
    rank = np.argsort(counts - goal, kind="stable")
    counts[rank[: size - counts.sum()]] += 1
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


def _fit(d, slots, district, target, total_eur, tolerance, seed, *, limits, extra=(), soft=None, strength=None):
    columns = [district.loc[d.H_ID].to_numpy(dtype=float)]
    totals = [target]
    for indicators, counts in extra:
        columns.append(indicators)
        totals.append(counts)
    columns.append(d.y.to_numpy() / 1000)
    totals.append([total_eur / 1000])
    totals = np.concatenate(totals)
    allowed = np.zeros(len(totals))
    allowed[-1] = tolerance / 1000
    chosen = income_selection.select(
        d.row.to_numpy(),
        slots,
        np.column_stack(columns),
        totals,
        seed=seed,
        tolerance=allowed,
        prior=d.prior.to_numpy(),
        **limits,
        soft=soft,
        strength=strength,
    )
    return d.H_ID.to_numpy()[chosen]


def _fit_distribution(
    city,
    d,
    slots,
    district,
    target,
    total_eur,
    tolerance,
    seed,
    *,
    current,
    frozen,
    donors,
    households,
    data_path,
    strength,
    initial,
    limits,
):
    """Derive the two comparison fits from this run. No frozen pilot counts."""
    size = len(current) + len(frozen)
    eur = label_expected_eur()
    fine = np.array([eur[name] for name in FINE])
    home_types = pd.concat([current.RegioStaR7, frozen.RegioStaR7])
    shares, reference = _reference(data_path, households, donors, city, home_types, fine)
    # Under-1500 donors all have status 1. Deduct profiles for which every
    # candidate uses a status-1 slot but earns at least EUR 1500.
    if not donors.loc[donors.y < 1500, "st"].eq(1).all():
        raise ValueError("MiD no longer supports the status-1 bound for incomes below EUR 1500")
    unavoidable = d.st.eq(1) & d.y.ge(1500)
    fixed = unavoidable.groupby(d.row).all()
    capacity = int(current.st.eq(1).sum() - slots[fixed.to_numpy()].sum() + frozen.y.lt(1500).sum())
    # An SrV target near this maximum would erase the higher-income status-1
    # donors in flexible profiles. Cap it at the MiD share below EUR 1500 by
    # household size, but not below pinned under-900 counts and forced
    # profiles. A target below the cap is still met (ADR-0277).
    structural = capacity
    if city != WOLFSBURG:
        low = donors[donors.st.eq(1)]
        below = low.prior.where(low.y < 1500, 0).groupby(low.size_h).sum()
        ratios = below / low.prior.groupby(low.size_h).sum()
        wanted = current.loc[current.st.eq(1), "size_h"].map(ratios).sum()
        forced = slots[d.y.lt(1500).groupby(d.row).all().to_numpy()].sum()
        floor = max(int(forced), int(donors.y.loc[initial].lt(900).sum()))
        capacity = min(capacity, int(frozen.y.lt(1500).sum()) + max(floor, round(wanted)))
    counts = band_counts(shares, size, capacity)
    remaining = counts - np.bincount(_bands(frozen.y), minlength=5)
    if (remaining < 0).any():
        raise ValueError("Frozen households exceed SrV class capacities")
    if city == WOLFSBURG:
        # Regional proxies are less specific than district observations. The
        # lower four shares guide the fit subject to the city's own mean.
        selected = [4]
    else:
        selected = [0, 1, 3, 4]
    pins = [eur[label] for label in ("under_500", "500_900", "over_7000")]
    y = d.y.to_numpy()[:, None]
    extra = [
        (np.eye(5)[_bands(d.y)][:, selected], remaining[selected]),
        (y == pins, donors.y.loc[initial].value_counts().reindex(pins, fill_value=0).to_numpy()),
    ]
    border = frozen.y.value_counts().reindex(fine, fill_value=0).to_numpy()
    if city == WOLFSBURG:
        baseline = initial
        fine_total = remaining[4] - (donors.y.loc[initial] >= 7000).sum() + border.sum()
        goal = reference * fine_total
        lower = shares[:4] * size - np.bincount(_bands(frozen.y), minlength=5)[:4]
        soft = (np.column_stack([np.eye(5)[_bands(d.y)][:, :4], y == fine]), np.r_[lower, goal - border])
    else:
        # The five-band solution supplies the guard for the next vulnerable
        # threshold and the donor diversity limits.
        baseline = _fit(d, slots, district, target, total_eur, tolerance, seed + 1, limits=limits, extra=extra)
        before = donors.y.loc[baseline].value_counts()
        guard = eur["3600_4000"]
        extra.append((y == guard, [before.get(guard, 0)]))
        goal = reference * (before.reindex(fine, fill_value=0).sum() + border.sum())
        soft = ((y == fine).astype(float), goal - border)
    previous = donors.y.loc[baseline].value_counts().reindex(fine, fill_value=0).to_numpy() + border
    result = _fit(
        d, slots, district, target, total_eur, tolerance, seed + 2, limits=limits, extra=extra, soft=soft, strength=strength
    )
    after = donors.y.loc[result].value_counts().reindex(fine, fill_value=0).to_numpy() + border
    if not previous.sum() or not after.sum():
        raise ValueError("No comparable households in the EUR 5600 to 7000 range")
    if abs(after / after.sum() - reference).sum() > abs(previous / previous.sum() - reference).sum():
        raise ValueError("The fine-band fit worsened the MiD distribution")
    guard_counts = pd.concat([pd.Series(baseline), frozen.H_ID]).value_counts()
    fitted = pd.Series(result, index=current.index).sort_index()
    result = income_selection.spread_copies(
        fitted,
        frozen.H_ID,
        donors,
        district,
        minimum=len(guard_counts),
        cap=int(guard_counts.max()),
        seed=seed + 3,
        **limits,
    )
    replaced = int((result != fitted).sum())
    result = result.reindex(current.index)
    copies = pd.concat([result, frozen.H_ID]).value_counts()
    full = pd.concat([donors.y.loc[result], frozen.y])
    achieved = np.bincount(_bands(full), minlength=5)
    if achieved[-1] != counts[-1] or (city != WOLFSBURG and not np.array_equal(achieved, counts)):
        raise ValueError("Protected income classes changed after rounding")
    return result.to_numpy(), {
        "source": "srv_region_total" if city == WOLFSBURG else "srv_kreis",
        "srv_shares": shares.tolist(),
        "band_counts": achieved.tolist(),
        "fine_before": previous.tolist(),
        "fine_after": after.tolist(),
        "fine_reference": reference.tolist(),
        "strength": strength,
        "min_donors": len(guard_counts),
        "max_copies_allowed": int(guard_counts.max()),
        "diversity_replacements": replaced,
        "missing_donors": max(0, len(guard_counts) - len(copies)),
        "copies_above_limit": int((copies - guard_counts.max()).clip(lower=0).sum()),
        "under_1500_capacity": capacity,
        "under_1500_structural_max": structural,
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
    city, homes, donors, district, target_mean, households, data_path, seed, strength, tolerance_eur, limits,
    controlled,
):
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
    target = district.loc[current.H_ID].sum().to_numpy(dtype=float)
    total_eur = target_mean * len(homes) - frozen.y.sum()
    tolerance = tolerance_eur * len(homes)
    # Stable slot order within every grid profile, including when a donor repeats.
    current = (
        current.reset_index(names="pos")
        .merge(mix, on=PROFILE, how="left")
        .sort_values(["row", "pos"])
        .set_index("pos")
    )
    ids = _fit(d, slots, district, target, total_eur, tolerance, seed, limits=limits)
    ids, report = _fit_distribution(
        city,
        d,
        slots,
        district,
        target,
        total_eur,
        tolerance,
        seed,
        current=current,
        frozen=frozen,
        donors=donors,
        households=households,
        data_path=data_path,
        strength=strength,
        initial=ids,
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
    ) or not np.array_equal(district.loc[ids].sum().to_numpy(), target):
        raise ValueError("Selected households changed a grid profile, size or district control")
    mean = (donors.y.loc[ids].sum() + frozen.y.sum()) / len(homes)
    if not np.isfinite(mean) or abs(mean - target_mean) > tolerance_eur:
        raise ValueError(f"Missed expected income target of EUR {target_mean} with EUR {mean}")
    copies = pd.concat([pd.Series(ids), frozen.H_ID]).value_counts()
    l2 = homes.H_ID.value_counts()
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
        realized_after_eur=float(mean),
        frozen=len(frozen),
        distinct=len(copies),
        max_copies=int(copies.max()),
        changed=int((current.H_ID != ids).sum()),
    )
    logger.info(
        "[income_balance] %s: %d households, target %.6f EUR, %s", city, len(homes), target_mean, report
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
    strength=4.0,
    wolfsburg_strength=16.0,
    tolerance_eur=0.008,
    node_limit=20000,
    maxiter=100000,
):
    """Return a verified donor ID per slot in input order and district diagnostics."""
    if not all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and np.isfinite(value) and value > 0
        for value in (strength, wolfsburg_strength, tolerance_eur)
    ):
        raise ValueError("Income strength and mean tolerance must be positive finite numbers")
    if any(type(x) is not int or x <= 0 for x in (node_limit, maxiter)):
        raise ValueError("Positive integer solver limits are required")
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
                wolfsburg_strength if city == WOLFSBURG else strength,
                tolerance_eur,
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
