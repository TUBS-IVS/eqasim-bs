"""Share out the small commuter flows the BA Pendleratlas pools ("Uebrige") among the unnamed districts.

The rule of the register (its own header): a region with fewer than 10 commuters is pooled as "Uebrige" into the next
higher level. One export therefore holds, per own district and beside the named flows,

* a pooled district row (code ``032xx``): the commuters of all unnamed districts of a region that has named ones;
* a region row (code ``092``) WITHOUT district rows, where every district of the region is below 10: only the region
  total is printed, there is no "Uebrige" row;
* the same one and two levels up: ``09x`` for regions below 10 and the second ``00`` row for states below 10.

All these persons are additional to the named flows; none is a repeated total. The remainders say how many persons
belong to one own district and one region, not to which district.

Method (ADR-0287). An unnamed pair (home, work) is unnamed in both exports, so two remainders are known for it: the
out-commuter export gives the persons of the home over the unnamed work districts of a region, the in-commuter export
the persons of the work district over the unnamed homes of a region. :func:`share_out_pooled_flows` fits all unnamed
pairs to both by iterative proportional fitting (IPF), each pair at most :data:`MAX_UNNAMED_PERSONS`, and rounds to
whole persons so that the remainder of the scope side is met: homes in scope keep the out-commuter export, workplaces
in scope the in-commuter export. The result per pair is an ESTIMATE; the sums per district are register figures.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

#: The register names a flow from 10 persons on, so an unnamed pair holds at most 9.
MAX_UNNAMED_PERSONS = 9
#: IPF stops when no remainder changes a pair by more than this many persons, or after the iteration limit.
IPF_TOLERANCE_PERSONS = 0.01
IPF_MAX_ITERATIONS = 500
#: Weight of a pair both remainders leave at zero, so that a remainder without any other pair can still be placed.
_ZERO_SUPPORT_WEIGHT = 1e-6

TOTAL_CODE = "0"
GERMANY_CODE = "00"


def _persons(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values.astype(str).str.replace(".", "", regex=False), errors="coerce")


def _split_evenly(persons: int, n_parts: int) -> list[int]:
    base, extra = divmod(int(persons), n_parts)
    return [base + (1 if i < extra else 0) for i in range(n_parts)]


def region_lookup(raw: pd.DataFrame, own: str, other: str, districts) -> dict:
    """District -> region code of the register. States without regions carry one region ``<state>0``, which is not
    always the start of the district code (Rhineland-Palatinate 07111 -> 070, Saxony 14511 -> 140)."""
    regions = set(raw.loc[raw[other].str.fullmatch(r"\d{3}", na=False), other])
    return {d: d[:3] if d[:3] in regions else d[:2] + "0" for d in districts}


def stated_totals(raw: pd.DataFrame, own: str, other: str) -> pd.DataFrame:
    """Per own district: ``stated`` = commuters within Germany, ``abroad`` = the rest of the grand total."""
    rows = raw.assign(persons=_persons(raw["total"]))
    germany = rows[(rows[other] == GERMANY_CODE) & ~rows["other_name"].str.contains("brige", na=False)]
    grand = rows[rows[other] == TOTAL_CODE]
    result = pd.DataFrame({"stated": germany.groupby(own)["persons"].sum(),
                           "grand": grand.groupby(own)["persons"].sum()})
    result["abroad"] = result["grand"] - result["stated"]
    return result


def remainders(raw: pd.DataFrame, own: str, other: str, region_of: dict, mixes_countries: bool):
    """Persons per (own district, region) that the export does not assign to a named district.

    ``mixes_countries``: the ``00`` pool of the in-commuter export holds small states AND small countries in one
    figure. Its persons cannot be told apart, so they are returned beside the remainders and never shared out.

    Returns ``(remainder, mixed)``: two Series of whole persons, by (own, region) and by own district.
    """
    districts = pd.Series(region_of)
    size = districts.value_counts()
    regions_of_state = {s: sorted(r for r in size.index if r[:2] == s) for s in sorted({r[:2] for r in size.index})}
    rows = raw.assign(persons=_persons(raw["total"])).dropna(subset=["persons"])
    remainder, mixed = {}, {}
    for home, frame in rows.groupby(own):
        amount = dict(zip(frame[other], frame["persons"].astype(int)))   # unique but for "00" and foreign countries
        named = frame[frame[other].str.fullmatch(r"\d{5}", na=False)]
        named_region = named[other].map(region_of)
        named_sum = named.groupby(named_region)["persons"].sum()
        named_count = named_region.value_counts()
        state_pool = frame[(frame[other] == GERMANY_CODE) & frame["other_name"].str.contains("brige", na=False)]
        state_pool = int(state_pool["persons"].sum())

        def has_unnamed(region):
            return size[region] - int(named_count.get(region, 0)) - (region_of[home] == region) > 0

        hidden_states = []
        for state, regions in regions_of_state.items():
            hidden = [r for r in regions if r not in amount and has_unnamed(r)]
            if state not in amount:
                hidden_states.append(hidden)
                continue
            for region in regions:
                if region in amount and has_unnamed(region):
                    pooled = amount.get(region + "xx")
                    if pooled is None:   # no "Uebrige" row: the region total is the only statement
                        pooled = max(amount[region] - int(named_sum.get(region, 0)), 0)
                    remainder[home, region] = pooled
            if hidden:
                pooled = amount.get(state + "x")
                if pooled is None:
                    pooled = max(amount[state] - sum(amount.get(r, 0) for r in regions), 0)
                remainder.update({(home, r): n for r, n in zip(hidden, _split_evenly(pooled, len(hidden)))})
        hidden = [r for state in hidden_states for r in state]
        if mixes_countries or not hidden:
            mixed[home] = state_pool
        else:
            mixed[home] = 0
            remainder.update({(home, r): n for r, n in zip(hidden, _split_evenly(state_pool, len(hidden)))})
    index = pd.MultiIndex.from_tuples(remainder.keys(), names=["own", "region"])
    return pd.Series(list(remainder.values()), index=index, dtype=float), pd.Series(mixed, dtype=int)


def _capped_shares(weights: np.ndarray, persons: float, cap: float) -> np.ndarray:
    """``persons`` in proportion to ``weights`` (> 0), no share above ``cap`` (needs ``persons <= cap * n``)."""
    shares = np.zeros(len(weights))
    is_open = np.ones(len(weights), dtype=bool)
    left = float(persons)
    while left > 1e-9 and is_open.any():
        trial = left * weights[is_open] / weights[is_open].sum()
        over = trial >= cap
        members = np.flatnonzero(is_open)
        if not over.any():
            shares[members] = trial
            break
        shares[members[over]] = cap
        is_open[members[over]] = False
        left -= cap * int(over.sum())
    return shares


def _whole_persons(weights: np.ndarray, persons: int, cap: int) -> np.ndarray:
    """Largest-remainder rounding of :func:`_capped_shares`; ties go to the first pair."""
    shares = _capped_shares(weights, persons, cap)
    result = np.floor(shares + 1e-9).astype(int)
    missing = int(persons - result.sum())
    order = np.argsort(-(shares - result), kind="stable")
    order = order[result[order] < cap]
    result[order[:missing]] += 1
    return result


def fit_pairs(cells: pd.DataFrame, home_key: np.ndarray, work_key: np.ndarray, cap: float = MAX_UNNAMED_PERSONS):
    """IPF of the pairs to both remainders (columns ``by_home``, ``by_work``), no pair above ``cap`` persons.

    The keys number the remainder each pair belongs to. Returns ``(persons per pair, iterations, last change)``.
    """
    by_home = cells.groupby(home_key)["by_home"].first().to_numpy()
    by_work = cells.groupby(work_key)["by_work"].first().to_numpy()

    def scaled(persons, key, target):
        current = np.bincount(key, persons, minlength=len(target))
        factor = np.divide(target, current, out=np.zeros_like(target), where=current > 0)
        return np.minimum(persons * factor[key], cap)

    persons = np.ones(len(cells))
    change = np.inf
    for iteration in range(1, IPF_MAX_ITERATIONS + 1):
        updated = scaled(scaled(persons, work_key, by_work), home_key, by_home)
        change = float(np.abs(updated - persons).max())
        persons = updated
        if change < IPF_TOLERANCE_PERSONS:
            break
    return persons, iteration, change


def share_out_pooled_flows(raw_in: pd.DataFrame, raw_out: pd.DataFrame, scope):
    """Estimate the unnamed flows from and to the districts of ``scope``.

    ``raw_in`` / ``raw_out`` are the two complete exports with the columns ``orig_ars``, ``dest_ars``,
    ``other_name``, ``total`` (text as published). Both must cover all German districts: the unnamed districts are
    those the export does not name, and an export of single districts does not say which exist.

    Returns ``(flows, stats)``: ``flows`` = ``orig_ars, dest_ars, flow`` of the pairs that receive persons (never a
    named pair), ``stats`` = counts for the log and the report.
    """
    scope = sorted(str(s) for s in scope)
    five = re.compile(r"\d{5}")
    own_in = {c for c in raw_in["dest_ars"].dropna().unique() if five.fullmatch(c)}
    own_out = {c for c in raw_out["orig_ars"].dropna().unique() if five.fullmatch(c)}
    partners = {c for c in pd.concat([raw_in["orig_ars"], raw_out["dest_ars"]]).dropna().unique() if five.fullmatch(c)}
    districts = sorted(own_in | own_out)
    if own_in != own_out or not partners <= own_in or not set(scope) <= own_in:
        raise RuntimeError(
            "[braunschweig.data.census.pendler] the pooled flows can only be shared out with exports of all German "
            f"districts: {len(own_out)} districts report out-commuters, {len(own_in)} in-commuters, and "
            f"{len(partners - (own_in & own_out))} named partner districts report nothing themselves. Request both "
            "exports for every district, or set braunschweig.pendler_share_out_pooled_flows to false.")

    region_of = region_lookup(raw_out, "orig_ars", "dest_ars", districts)
    by_home, _ = remainders(raw_out, "orig_ars", "dest_ars", region_of, mixes_countries=False)
    by_work, mixed = remainders(raw_in, "dest_ars", "orig_ars", region_of, mixes_countries=True)

    named = set()
    for raw in (raw_in, raw_out):
        pairs = raw[raw["orig_ars"].str.fullmatch(five, na=False) & raw["dest_ars"].str.fullmatch(five, na=False)]
        named |= set(zip(pairs["orig_ars"], pairs["dest_ars"]))
    cells = pd.MultiIndex.from_product([districts, districts], names=["orig_ars", "dest_ars"]).to_frame(index=False)
    keep = [o != d and (o, d) not in named for o, d in zip(cells["orig_ars"], cells["dest_ars"])]
    cells = cells[keep].reset_index(drop=True)
    cells["orig_region"] = cells["orig_ars"].map(region_of)
    cells["dest_region"] = cells["dest_ars"].map(region_of)
    cells["by_home"] = by_home.reindex(pd.MultiIndex.from_frame(cells[["orig_ars", "dest_region"]])).fillna(0).to_numpy()
    cells["by_work"] = by_work.reindex(pd.MultiIndex.from_frame(cells[["dest_ars", "orig_region"]])).fillna(0).to_numpy()
    home_key = cells.groupby(["orig_ars", "dest_region"]).ngroup().to_numpy()
    work_key = cells.groupby(["dest_ars", "orig_region"]).ngroup().to_numpy()
    cells["fitted"], iterations, change = fit_pairs(cells, home_key, work_key)
    # A small last change only says that the fit stands still. What it misses of each export is a second question:
    # the two exports state different remainders for the same pair of regions (and different totals), and a pair holds
    # at most 9 persons, so no fit meets both. The contradiction between the exports is a lower bound of the misses.
    missed = {}
    for name, key, margin in (("out", home_key, "by_home"), ("in", work_key, "by_work")):
        target = cells.groupby(key)[margin].first()
        missed[f"ipf_persons_{name}_commuter_export"] = float(target.sum())
        missed[f"ipf_persons_missed_{name}_commuter_export"] = float(
            (cells["fitted"].groupby(key).sum() - target).abs().sum())
    by_regions = [cells.drop_duplicates(own + [other]).groupby(["orig_region", "dest_region"])[margin].sum()
                  for own, other, margin in ((["orig_ars"], "dest_region", "by_home"),
                                             (["dest_ars"], "orig_region", "by_work"))]
    missed["ipf_persons_exports_contradict"] = float((by_regions[0] - by_regions[1]).abs().sum())

    # Whole persons, each scope side against its own export. A pair inside the region belongs to its home.
    cells["home_in_scope"] = cells["orig_ars"].isin(scope)
    cells["flow"] = 0
    stats = {"ipf_iterations": iterations, "ipf_last_change_persons": change,
             "ipf_stands_still": change < IPF_TOLERANCE_PERSONS, **missed}
    sides = (("outbound", cells["home_in_scope"], home_key, "by_home"),
             ("inbound", cells["dest_ars"].isin(scope) & ~cells["home_in_scope"], work_key, "by_work"))
    for side, selected, key, margin in sides:
        to_place = without_fit = unplaced = 0
        for _, group in cells[selected].groupby(key[selected.to_numpy()]):
            persons = int(group[margin].iloc[0])
            if side == "inbound":   # pairs of the same remainder already placed from their home side
                same = (cells["dest_ars"] == group["dest_ars"].iloc[0]) & cells["home_in_scope"] \
                    & (cells["orig_region"] == group["orig_region"].iloc[0])
                persons = max(persons - int(cells.loc[same, "flow"].sum()), 0)
            if persons == 0:
                continue
            placeable = min(persons, MAX_UNNAMED_PERSONS * len(group))
            weights = group["fitted"].to_numpy() + _ZERO_SUPPORT_WEIGHT
            flow = _whole_persons(weights, placeable, MAX_UNNAMED_PERSONS)
            cells.loc[group.index, "flow"] = flow
            to_place += persons
            unplaced += persons - placeable
            without_fit += int(flow[group["fitted"].to_numpy() <= 0].sum())
        stats[side] = {"persons_unnamed": to_place, "persons_without_room": unplaced,
                       "persons_placed_without_ipf_support": without_fit}
    stats["inbound"]["persons_other_states_or_countries"] = int(mixed.reindex(scope).fillna(0).sum())
    flows = cells.loc[cells["flow"] > 0, ["orig_ars", "dest_ars", "flow"]].reset_index(drop=True)
    return flows, stats
