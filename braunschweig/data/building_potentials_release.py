"""Rules of the 2025 release of the building work potentials (#709, ADR-0216).

Pure pandas, no file I/O. The command line ``scripts/prepare_workplace_potentials.py`` reads the
delivered potentials and writes a release; this module holds the two rules it applies, so that the
author of the potentials pipeline can read them (and reimplement them) without the I/O around them.

Rule 1, :func:`municipal_targets`: a district total is split over its municipalities in proportion
to the 2025 employees at the workplace of each municipality.

Rule 2, :func:`apply_controls`: the building weights of each municipality are rescaled to its target.
A few pinned sites (evidenced headcounts, owner-edited table) first take their headcount, capped at
a share of the target; every other building of the municipality is multiplied by one common factor.
:func:`lower_bound_conflicts` lists the pinned sites whose headcount is a lower bound and that rule 2 would
set below it (or below their delivered weight); the script stops on any.

Units: the weights are the model's relative work potentials (persons, modelled); a headcount of a
pinned site is persons or full-time equivalents as stated in the pinned-sites table.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

#: Status of a municipality in the ledger of :func:`apply_controls`.
STATUS_OK = "ok"
STATUS_NO_TOTAL = "no_total"
STATUS_NO_BUILDING = "no_building"

#: Reason of a building row in the output of :func:`apply_controls`.
REASON_SCALED = "scaled"
REASON_NO_TOTAL_KEPT = "no_total_kept"

LEDGER_COLUMNS = ["ags", "weight_before", "target", "pinned_weight", "scale_free", "weight_after", "status"]

#: Value of the pinned-sites column ``bound`` that marks a headcount as a lower bound of the site.
BOUND_LOWER = "lower bound"
#: Pinned-sites column that names the exception of ADR-0216: an applied lower-bound row whose headcount may
#: lie below the delivered weight of its site (value ``LOWERING_ACCEPTED``; empty otherwise).
LOWERING_ACCEPTED_COLUMN = "below_delivered_weight_accepted"
LOWERING_ACCEPTED = "yes"
#: Relative tolerance of the lower-bound check (float sums of a site's buildings, not a modelling bound).
LOWER_BOUND_TOLERANCE_RELATIVE = 1e-9


def municipal_targets(svb: pd.DataFrame, kreis_totals: pd.Series) -> pd.DataFrame:
    """Split each district total over its municipalities by the municipal employee shares.

    ``svb``: ``ags``, ``kreis``, ``weight`` (employees at the workplace, estimates included).
    ``kreis_totals``: the total to distribute, indexed by Kreis. Returns ``ags, kreis, target`` with
    ``target = kreis_total * weight / sum of weight in the Kreis``.
    """
    missing = sorted(set(svb["kreis"]) - set(kreis_totals.index))
    if missing:
        raise RuntimeError(f"No district total for Kreis {missing}; every Kreis with a municipal value "
                           f"needs a total to distribute.")
    weight_sum = svb.groupby("kreis")["weight"].transform("sum")
    empty = sorted(set(svb.loc[~(weight_sum > 0), "kreis"]))
    if empty:
        raise RuntimeError(f"Kreis {empty} has no positive municipal employee weight; its total cannot "
                           f"be split.")
    out = svb[["ags", "kreis"]].copy()
    out["target"] = svb["kreis"].map(kreis_totals).astype(float) * svb["weight"] / weight_sum
    return out.reset_index(drop=True)


def parse_building_ids(value) -> list:
    """Building ids of a pinned site: ``id1|id2`` split, each id stripped, empty ones dropped, duplicates removed.

    The one parser of the pinned-sites column; the rules and the script both use it, so ``id1| id2`` and
    ``id1|id1`` mean the same in both.
    """
    return list(dict.fromkeys(item.strip() for item in str(value).split("|") if item.strip()))


def _pinned_weights(buildings: pd.DataFrame, targets: pd.Series, pinned_sites: pd.DataFrame,
                    max_site_share: float) -> tuple[pd.Series, pd.Series]:
    """New weight of every pinned building, and the site id of each (indexed like ``buildings``)."""
    position = pd.Series(np.arange(len(buildings)), index=buildings["building_id"].to_numpy())
    pinned = pd.Series(np.nan, index=buildings.index)
    site_of = pd.Series(pd.NA, index=buildings.index, dtype="object")
    for site in pinned_sites[pinned_sites["status"] == "apply"].itertuples(index=False):
        ids = parse_building_ids(site.building_ids)
        if not ids:
            raise RuntimeError(f"Pinned site {site.site_id}: status is 'apply' but building_ids is empty.")
        unknown = [item for item in ids if item not in position.index]
        if unknown:
            raise RuntimeError(f"Pinned site {site.site_id}: building ids not in the potentials file: "
                               f"{unknown[:5]}")
        rows = position[ids].to_numpy()
        if site_of.iloc[rows].notna().any():
            raise RuntimeError(f"Pinned site {site.site_id}: a building is already pinned by site "
                               f"{site_of.iloc[rows].dropna().iloc[0]}")
        wrong = buildings.iloc[rows]
        wrong = wrong.loc[wrong["ags"] != site.ags, "building_id"].tolist()
        if wrong:
            raise RuntimeError(f"Pinned site {site.site_id}: buildings {wrong[:5]} lie outside its "
                               f"municipality {site.ags}.")
        if site.ags not in targets.index:
            raise RuntimeError(f"Pinned site {site.site_id}: municipality {site.ags} has no target "
                               f"(no_total or no_building); the site cannot be placed.")
        headcount = float(site.headcount)
        if not np.isfinite(headcount) or headcount < 0:
            raise RuntimeError(f"Pinned site {site.site_id}: headcount must be finite and not negative.")
        site_weight = min(headcount, max_site_share * float(targets[site.ags]))
        previous = buildings["weight"].iloc[rows].to_numpy(dtype=float)
        if previous.sum() > 0:
            pinned.iloc[rows] = site_weight * previous / previous.sum()
        else:
            pinned.iloc[rows] = site_weight / len(rows)
        site_of.iloc[rows] = site.site_id
    return pinned, site_of


def apply_controls(buildings: pd.DataFrame, targets: pd.DataFrame, pinned_sites: pd.DataFrame,
                   *, max_site_share: float = 0.9) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rescale the building weights of every municipality to its target, pinned sites first.

    ``buildings``: ``building_id``, ``ags``, ``weight`` (further columns are kept). ``targets``:
    ``ags``, ``target``. ``pinned_sites``: ``site_id, ags, building_ids`` (ids separated by ``|``),
    ``headcount, status``; only rows with status ``apply`` act. Inside its municipality with target
    S a site gets ``min(headcount, max_site_share * S)``, split over its buildings in proportion to
    their previous weight (equal split when all are zero); every other building of the municipality
    is multiplied by one factor so that the municipality sums to S.

    Returns the buildings in input order with the new ``weight``, the old one as ``weight_before``
    and a ``reason`` per row, and a ledger per municipality (``LEDGER_COLUMNS``). A municipality
    without a target keeps its weights (status ``no_total``); one with a target but no building of
    positive weight stays empty and its target is unplaced (status ``no_building``).
    """
    if not 0 < max_site_share <= 1:
        raise ValueError(f"max_site_share must be in (0, 1], got {max_site_share}")
    if targets["ags"].duplicated().any():
        raise RuntimeError(f"Duplicate municipality in the targets: "
                           f"{sorted(targets.loc[targets['ags'].duplicated(), 'ags'])}")
    buildings = buildings.reset_index(drop=True).copy()
    buildings["weight"] = buildings["weight"].astype(float)
    target_of = targets.set_index("ags")["target"].astype(float)

    weight_by_ags = buildings.groupby("ags")["weight"].sum()
    placeable = target_of.index.intersection(weight_by_ags[weight_by_ags > 0].index)
    # Only municipalities that can carry their target take part in the pinning and scaling.
    pinned, site_of = _pinned_weights(buildings, target_of.loc[placeable], pinned_sites, max_site_share)
    is_pinned = pinned.notna()
    pinned_by_ags = pinned.fillna(0.0).groupby(buildings["ags"]).sum()
    free_before = buildings["weight"].where(~is_pinned, 0.0).groupby(buildings["ags"]).sum()

    ledger_rows = []
    new_weight = buildings["weight"].copy()
    reason = pd.Series(REASON_NO_TOTAL_KEPT, index=buildings.index, dtype="object")
    for ags in sorted(set(weight_by_ags.index) | set(target_of.index)):
        before = float(weight_by_ags.get(ags, 0.0))
        if ags not in target_of.index:
            ledger_rows.append((ags, before, np.nan, 0.0, np.nan, before, STATUS_NO_TOTAL))
            continue
        target = float(target_of[ags])
        rows = buildings.index[buildings["ags"] == ags]
        if ags not in placeable:
            new_weight[rows] = 0.0
            reason[rows] = STATUS_NO_BUILDING
            ledger_rows.append((ags, before, target, 0.0, np.nan, 0.0, STATUS_NO_BUILDING))
            continue
        pinned_weight = float(pinned_by_ags.get(ags, 0.0))
        remainder = target - pinned_weight
        free = float(free_before.get(ags, 0.0))
        if remainder < -1e-9 * target or (remainder > 1e-9 * target and free <= 0):
            raise RuntimeError(
                f"Municipality {ags}: pinned weight {pinned_weight:.3f} against target {target:.3f} leaves "
                f"{remainder:.3f} for the other buildings, whose weight is {free:.3f}; edit the pinned sites.")
        free_rows = rows[~is_pinned[rows].to_numpy()]
        # Multiply first, divide second: the exact quotient for round numbers, no factor rounding.
        new_weight[free_rows] = buildings.loc[free_rows, "weight"] * max(remainder, 0.0) / free if free > 0 else 0.0
        pinned_rows = rows[is_pinned[rows].to_numpy()]
        new_weight[pinned_rows] = pinned[pinned_rows]
        reason[free_rows] = REASON_SCALED
        reason[pinned_rows] = "pinned:" + site_of[pinned_rows].astype(str)
        scale_free = max(remainder, 0.0) / free if free > 0 else np.nan
        ledger_rows.append((ags, before, target, pinned_weight, scale_free,
                            float(new_weight[rows].sum()), STATUS_OK))

    out = buildings.rename(columns={"weight": "weight_before"})
    out.insert(list(out.columns).index("weight_before"), "weight", new_weight)
    out["reason"] = reason
    ledger = pd.DataFrame(ledger_rows, columns=LEDGER_COLUMNS)
    return out, ledger


def lower_bound_conflicts(controlled: pd.DataFrame, pinned_sites: pd.DataFrame) -> pd.DataFrame:
    """Applied lower-bound sites that the rules would set below their evidence (ADR-0216).

    A headcount marked ``bound = lower bound`` says the site holds at least that many: no rule may lower
    the site below it. ``controlled`` is the first output of :func:`apply_controls` (``building_id``,
    ``weight_before``, ``weight``); ``pinned_sites`` needs ``site_id, building_ids, headcount, status,
    bound`` and ``LOWERING_ACCEPTED_COLUMN``. A conflict is a site whose new weight lies

    - below its headcount (the cap ``max_site_share`` x municipal target cut it), always; or
    - below its delivered weight, unless the row carries ``LOWERING_ACCEPTED`` in
      ``LOWERING_ACCEPTED_COLUMN`` (the exception that ADR-0216 names: a lower bound applied on purpose
      although the delivered file holds more at the site).

    Returns one row per conflicting site (``site_id, headcount, weight_before, weight_after, conflict``),
    empty when there is none; the caller stops for review on any row.
    """
    by_building = controlled.set_index("building_id")
    rows = []
    lower = pinned_sites[(pinned_sites["status"] == "apply") & (pinned_sites["bound"] == BOUND_LOWER)]
    for site in lower.to_dict("records"):
        sub = by_building.loc[parse_building_ids(site["building_ids"])]
        before, after = float(sub["weight_before"].sum()), float(sub["weight"].sum())
        headcount = float(site["headcount"])
        conflicts = []
        if after < headcount * (1 - LOWER_BOUND_TOLERANCE_RELATIVE):
            conflicts.append("below its headcount")
        if (after < before * (1 - LOWER_BOUND_TOLERANCE_RELATIVE)
                and site[LOWERING_ACCEPTED_COLUMN] != LOWERING_ACCEPTED):
            conflicts.append("below its delivered weight")
        if conflicts:
            rows.append({"site_id": site["site_id"], "headcount": headcount, "weight_before": before,
                         "weight_after": after, "conflict": " and ".join(conflicts)})
    return pd.DataFrame(rows, columns=["site_id", "headcount", "weight_before", "weight_after", "conflict"])
