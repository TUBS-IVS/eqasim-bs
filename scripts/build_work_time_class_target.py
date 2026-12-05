"""
Build the per-district target of the work-time class control (issue #709, shift days, ADR-0219):
eqasim-data/data/braunschweig/targets/target2026_work_time_class_by_kreis.csv.

Reads ONLY committed tables under ``--data`` (eqasim-data/data/braunschweig), never raw microdata:
    targets/target2026_work_by_employment_by_kreis.csv   (the work control's own target)
    srv/srv2023_work_time_class_by_home_kreis.csv         (SrV class shares by home district)
    srv/srv2023_work_time_class_wolfsburg_inputs.csv      (SrV inputs for Wolfsburg, by school class)
    popsim/zensus2022_school_degree_by_kreis_age.csv      (census school mix, ages 20-69)

Rule (each step is written into the table's comment header):
* ``work_share[k]`` = ``employed_work + nonemployed_work`` of district ``k`` in the work target.
  Its region row (``Gesamt``) and the SrV region row (``03ZGB``) are brought to one spelling,
  :data:`REGION_ROW`, at the join; exactly eight district rows and one region row are required. Every
  row must be a probability row (finite, nonnegative shares summing to one within the rounding of its
  four 4-decimal values) with ``work_share`` in [0, 1] (:func:`_work_share`), before it is used.
* Conditional shares among the persons with a work trip, from the SrV table by home district
  (school-corrected weight): ``early`` and ``late`` per district through
  :func:`shrink_towards_region`, ``evening`` the region share in every district.
* ``share[class][k] = work_share[k] x conditional[class][k]``, ``other = 1 - sum``; 4 decimals.
* Input check: every surveyed district needs a finite, nonnegative ``n_effective``; one with
  ``n_effective > 0`` needs a finite ``share_early`` and ``share_late`` in [0, 1] (raises otherwise);
  ``n_effective == 0`` is the explicit zero-sample rule (the district takes the region share).
  The region row needs finite shares of all three classes.
* The classes exclude each other, so the conditional shares are checked jointly before they are
  aggregated: early + late + evening at most one for the region row, for every surveyed district with a
  sample (:func:`check_surveyed_inputs`), for every Wolfsburg school class with a positive mixture
  weight, whose shares must also lie in [0, 1] (:func:`wolfsburg_conditional_shares`), and for the
  conditional shares every district ends with (:func:`check_conditional_shares`).
* Output check before writing (:func:`validate_target_shares`): every share finite, nonnegative,
  each row summing to one within :data:`SHARE_SUM_TOLERANCE`, and early + late + evening inside the
  share with a work trip within :data:`SHIFT_WITHIN_WORK_TOLERANCE`.
* Wolfsburg (not surveyed) by ``--wolfsburg-rule``: ``destination`` (default,
  :func:`wolfsburg_conditional_shares`), ``salzgitter`` (Salzgitter's shares in use) or ``region``
  (the region shares, the standing rule of ADR-0205). The evening share is regional in all three.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.append(str(REPO))

from braunschweig.calibration.srv_school_weight import AGE_BANDS, _band_label, pooled_share_with  # noqa: E402

logger = logging.getLogger(__name__)

DATA_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig"
WORK_TARGET = "targets/target2026_work_by_employment_by_kreis.csv"
BY_HOME = "srv/srv2023_work_time_class_by_home_kreis.csv"
WOLFSBURG_INPUTS = "srv/srv2023_work_time_class_wolfsburg_inputs.csv"
CENSUS = "popsim/zensus2022_school_degree_by_kreis_age.csv"
OUT_NAME = "target2026_work_time_class_by_kreis.csv"

#: The one spelling of the region row in the output (the spelling of the other target2026 tables).
REGION_ROW = "Gesamt"
REGION_SPELLINGS = ("Gesamt", "03ZGB")
WOLFSBURG = "03103"
SALZGITTER = "03102"
N_DISTRICTS = 8
CLASSES = ("early", "late", "evening", "other")
SHRUNK_CLASSES = ("early", "late")
WOLFSBURG_RULES = ("destination", "salzgitter", "region")
#: Bounds of the prior strength (persons); ASSUMPTION: set here, not measured.
STRENGTH_BOUNDS = (0.0, 5000.0)
#: Largest |row sum - 1| of the written shares. ``other = round(1 - sum, 4)`` of shares rounded to 4
#: decimals sums to one up to float error, so any larger gap means a missing or broken share.
SHARE_SUM_TOLERANCE = 1e-9
#: Slack of "early + late + evening <= share with a work trip" on the WRITTEN shares: each of the three is
#: rounded to 4 decimals (the header's FORMULA line), so their sum can exceed the unrounded work share by at
#: most three half units of the last decimal.
SHIFT_WITHIN_WORK_TOLERANCE = 3 * 0.5e-4 + SHARE_SUM_TOLERANCE
#: The four cells of the work target row (the work control's categories, each rounded to 4 decimals there).
WORK_TARGET_CATEGORIES = ("employed_work", "employed_nowork", "nonemployed_work", "nonemployed_nowork")
#: Largest |row sum - 1| of a work target row: four values each rounded to 4 decimals (its header's FORMULA).
WORK_ROW_SUM_TOLERANCE = len(WORK_TARGET_CATEGORIES) * 0.5e-4 + SHARE_SUM_TOLERANCE
#: The census bands of the Wolfsburg school mix: ages 20-69, a proxy for the control's 14+ universe.
SCHOOL_MIX_BANDS = tuple(_band_label(low, high) for low, high in AGE_BANDS)


def _shrunk(raw: float, n: float, region: float, strength: float) -> float:
    """``(n x raw + strength x region) / (n + strength)``; a district with ``n == 0`` takes ``region``."""
    if n == 0:
        return float(region)
    return float((n * raw + strength * region) / (n + strength))


def shrink_towards_region(raw: pd.Series, n_effective: pd.Series,
                          region_share: float) -> tuple[pd.Series, float]:
    """District shares pulled towards ``region_share`` with one prior strength from their spread.

    Method of moments over the districts with ``n > 0`` (a district with ``n == 0`` enters neither
    term): ``s2`` = the ``n``-weighted variance of the raw shares around ``region_share``,
    ``v = K x region x (1 - region) / sum(n)`` over the ``K`` districts used (the sampling noise
    of that same ``n``-weighted mean: each district's noise ``region x (1 - region) / n`` weighted
    by ``n / sum(n)``), ``tau2 = max(0, s2 - v)``, strength =
    ``region x (1 - region) / tau2 - 1`` clipped to :data:`STRENGTH_BOUNDS`. With ``tau2 == 0``
    (no spread between the districts beyond sampling noise) every district takes the region share
    itself and the strength returned is ``inf``.
    """
    n = n_effective.reindex(raw.index).astype(float)
    bad_n = sorted(n.index[~(np.isfinite(n) & (n >= 0))])
    if bad_n:
        raise ValueError(f"shrink_towards_region: n_effective of {bad_n} is missing or negative; a missing "
                         "sample size must not read as 'no sample' (n > 0 is False for NaN)")
    used = n > 0
    raw_used = raw[used].astype(float)
    bad_raw = sorted(raw_used.index[~(np.isfinite(raw_used) & (raw_used >= 0) & (raw_used <= 1))])
    if bad_raw:
        # pandas' sum() would skip a missing share and the district would leave s2 unnoticed
        raise ValueError(f"shrink_towards_region: the raw share of {bad_raw} (n_effective > 0) is missing or "
                         "outside [0, 1]")
    if not used.any():
        raise ValueError("shrink_towards_region: no district with n_effective > 0")
    r = float(region_share)
    s2 = float((n[used] * (raw[used] - r) ** 2).sum() / n[used].sum())
    v = float(used.sum() * r * (1 - r) / n[used].sum())
    tau2 = max(0.0, s2 - v)
    if tau2 == 0.0:
        return pd.Series(r, index=raw.index, dtype=float), float("inf")
    strength = float(np.clip(r * (1 - r) / tau2 - 1, *STRENGTH_BOUNDS))
    shrunk = pd.Series({k: _shrunk(raw[k], n[k], r, strength) for k in raw.index}, dtype=float)
    return shrunk, strength


def wolfsburg_conditional_shares(inputs: pd.DataFrame, census_share_with: float, *,
                                 rate_column: str = "work_trip_rate_20_69",
                                 evening_share: float = 0.0) -> pd.Series:
    """Early and late shares among Wolfsburg residents with a work trip (the ``destination`` rule).

    ``sum over school classes of p_school x share[class | school class, workplace in Wolfsburg]``,
    with ``p_school`` proportional to (census share of the class in Wolfsburg) x (regional work-trip
    rate of the class, ``rate_column``), normalised over the two classes. The 20-69 rate matches
    the census school mix of ages 20-69 (the committed inputs table's header).

    The classes exclude each other, so every school class with a positive mixture weight needs an early
    and a late share in [0, 1] whose sum with ``evening_share`` (the evening share the target gives
    Wolfsburg: the region's) is at most one; anything else raises before the mixture is formed (a share of
    1.5 in one class would still give a finite, plausible-looking mixture).
    """
    rows = inputs.set_index("school_class")
    missing = sorted({"with", "without"} - set(rows.index))
    if missing:
        raise ValueError(f"wolfsburg_conditional_shares: school class row(s) {missing} missing")
    weight = pd.Series({"with": census_share_with * rows.loc["with", rate_column],
                        "without": (1.0 - census_share_with) * rows.loc["without", rate_column]},
                       dtype=float)
    # pandas' sum() skips NaN, so an undefined weight or class share would silently drop a school
    # stratum from the mixture and shrink the target; no fallback, the inputs must be complete.
    total = float(weight.sum(skipna=False))
    if not (np.isfinite(weight).all() and (weight >= 0).all() and np.isfinite(total) and total > 0):
        raise ValueError(
            f"wolfsburg_conditional_shares: the mixture weights {weight.to_dict()} (census share "
            f"with = {census_share_with}, '{rate_column}') must be finite and non-negative with a "
            "positive total; check the Wolfsburg inputs table and the census school mix.")
    positive = weight.index[weight > 0]
    for c in SHRUNK_CLASSES:
        shares = pd.to_numeric(rows.loc[positive, f"share_{c}"], errors="coerce")
        undefined = sorted(shares.index[shares.isna()])
        if undefined:
            raise ValueError(
                f"wolfsburg_conditional_shares: 'share_{c}' is missing for the school class(es) "
                f"{undefined}, which carry {float(weight[undefined].sum() / total):.1%} of the "
                "mixture weight; a stratum without an observed share cannot enter the Wolfsburg "
                "target.")
    strata = rows.loc[positive, [f"share_{c}" for c in SHRUNK_CLASSES]].astype(float)
    outside = sorted(strata.index[((strata < 0) | (strata > 1)).any(axis=1)])
    joint = strata.sum(axis=1) + float(evening_share)
    above = sorted(joint.index[joint > 1.0 + SHARE_SUM_TOLERANCE])
    if outside or above:
        raise ValueError(
            "wolfsburg_conditional_shares: the classes exclude each other, so every school class with a positive "
            "mixture weight needs shares in [0, 1] with early + late + evening <= 1 (evening = "
            f"{float(evening_share):.6f}); outside [0, 1]: {outside}, sum above one: {above} "
            f"(shares {strata.loc[sorted(set(outside) | set(above))].to_dict('index')}).")
    p_school = weight / total
    return pd.Series({c: float((p_school[positive] * rows.loc[positive, f"share_{c}"].astype(float)).sum())
                      for c in SHRUNK_CLASSES})


def check_surveyed_inputs(srv: pd.DataFrame, surveyed: list, region) -> None:
    """Refuse an SrV table by home district that cannot give every surveyed district its shares.

    ``srv``: indexed by district code. Every surveyed district needs a finite, nonnegative
    ``n_effective``; one with ``n_effective > 0`` needs a finite ``share_early`` and ``share_late`` in
    [0, 1]. ``n_effective == 0`` is the explicit zero-sample rule (the district takes the region share,
    :func:`_shrunk`), so its shares may be missing. ``region``: the region row, which needs finite
    shares of all three classes in [0, 1]. The classes exclude each other: early + late + evening must be
    at most one for the region row and, with the region's evening share (the one the target gives every
    district), for every surveyed district with ``n_effective > 0``. Raises ``ValueError`` naming every
    district and column.
    """
    problems = []
    n_eff = pd.to_numeric(srv.loc[surveyed, "n_effective"], errors="coerce")
    for k in surveyed:
        n = float(n_eff[k])
        if not (np.isfinite(n) and n >= 0):
            problems.append(f"{k}: n_effective {srv.loc[k, 'n_effective']!r} is missing or negative")
            continue
        if n == 0:
            continue
        for c in SHRUNK_CLASSES:
            value = pd.to_numeric(pd.Series([srv.loc[k, f"share_{c}"]]), errors="coerce").iloc[0]
            if not (np.isfinite(value) and 0.0 <= value <= 1.0):
                problems.append(f"{k}: share_{c} {srv.loc[k, f'share_{c}']!r} is missing or outside [0, 1] "
                                f"although n_effective is {n:.2f}")
    for c in CLASSES[:3]:
        value = pd.to_numeric(pd.Series([region[f"share_{c}"]]), errors="coerce").iloc[0]
        if not (np.isfinite(value) and 0.0 <= value <= 1.0):
            problems.append(f"{REGION_ROW}: share_{c} {region[f'share_{c}']!r} is missing or outside [0, 1]")
    if not problems:
        # every single share is a finite number in [0, 1] here, so the sums are defined
        evening = float(region["share_evening"])
        joint = {REGION_ROW: sum(float(region[f"share_{c}"]) for c in CLASSES[:3])}
        joint.update({k: float(srv.loc[k, "share_early"]) + float(srv.loc[k, "share_late"]) + evening
                      for k in surveyed if float(n_eff[k]) > 0})
        for k, total in joint.items():
            if total > 1.0 + SHARE_SUM_TOLERANCE:
                problems.append(f"{k}: early + late + evening = {total:.6f} is above one although the classes "
                                "exclude each other (evening: the region share)")
    if problems:
        raise ValueError("build_target: the SrV table by home district cannot give every surveyed district its "
                         "shares (a district with n_effective > 0 needs observed shares; n_effective 0 is the "
                         "zero-sample rule): " + "; ".join(problems))


def check_conditional_shares(conditional: pd.DataFrame) -> None:
    """Refuse conditional shares (among the persons with a work trip) that cannot describe exclusive classes.

    ``conditional``: one row per district with ``early``, ``late`` and ``evening`` as they enter the target
    (after the shrinkage and the Wolfsburg rule). Each must be finite and in [0, 1] and their sum at most
    one; the two classes are shrunk with different strengths, so valid inputs alone do not bound the sum.
    Raises ``ValueError`` naming the districts.
    """
    values = conditional[list(CLASSES[:3])].astype(float)
    outside = sorted(values.index[~(np.isfinite(values) & (values >= 0) & (values <= 1)).all(axis=1)])
    above = sorted(values.index[values.sum(axis=1, skipna=False) > 1.0 + SHARE_SUM_TOLERANCE])
    if outside or above:
        raise ValueError("build_target: the conditional shares among the persons with a work trip must lie in "
                         f"[0, 1] with early + late + evening <= 1; outside [0, 1] or missing: {outside}, sum "
                         f"above one: {above}")


def validate_target_shares(table: pd.DataFrame, work_share: pd.Series | None = None) -> None:
    """Refuse a target table with a share that is not finite, is negative, a row not summing to one, or
    more shift workers than persons with a work trip.

    Checked on every row (the districts and the region row) over :data:`CLASSES`, before the table is
    written; ``|row sum - 1| <= SHARE_SUM_TOLERANCE``. The shift classes are a part of the persons with a
    work trip: ``early + late + evening <= work_share`` per row within
    :data:`SHIFT_WITHIN_WORK_TOLERANCE` (the rounding of the three written shares). ``work_share``: the
    share with a work trip per ``ars5``; by default the one :func:`build_target` used
    (``table.attrs["header"]["work_share"]``); a table without it raises (the check is never skipped).
    Raises ``ValueError`` naming the rows.
    """
    shares = table.set_index("ars5")[list(CLASSES)].apply(pd.to_numeric, errors="coerce")
    not_finite = sorted(shares.index[~np.isfinite(shares).all(axis=1)])
    negative = sorted(shares.index[(shares < 0).any(axis=1)])
    gap = (shares.sum(axis=1, skipna=False) - 1.0).abs()
    off_sum = sorted(gap.index[gap > SHARE_SUM_TOLERANCE])
    problems = [f"{label}: {rows}" for label, rows in (
        ("shares not finite", not_finite), ("negative shares", negative),
        (f"row sum not 1 within {SHARE_SUM_TOLERANCE:g}", off_sum)) if rows]
    if problems:
        raise ValueError("work_time_class target: refusing to publish the table; " + "; ".join(problems))
    if work_share is None:
        work_share = table.attrs.get("header", {}).get("work_share")
    if work_share is None:
        raise ValueError("work_time_class target: refusing to publish the table; no work share to check the shift "
                         "shares against (pass work_share, or a table built by build_target)")
    work = pd.to_numeric(work_share.reindex(shares.index), errors="coerce")
    excess = shares[list(CLASSES[:3])].sum(axis=1) - work
    beyond = sorted(excess.index[~(excess <= SHIFT_WITHIN_WORK_TOLERANCE)])  # a missing work share fails too
    if beyond:
        raise ValueError(
            "work_time_class target: refusing to publish the table; early + late + evening is above the work share "
            f"(or the work share is missing) in {beyond}: shift shares "
            f"{shares.loc[beyond, list(CLASSES[:3])].sum(axis=1).round(4).to_dict()} against work shares "
            f"{work.loc[beyond].round(4).to_dict()}")
    logger.info("[work_time_class_target] share check: %d rows finite, nonnegative, max |row sum - 1| %.2e; "
                "largest (shift share - work share) %.2e (limit %.2e)", len(shares), float(gap.max()),
                float(excess.max()), SHIFT_WITHIN_WORK_TOLERANCE)


def _region_spelled(codes: pd.Series) -> pd.Series:
    codes = codes.astype(str)
    return codes.where(~codes.isin(REGION_SPELLINGS), REGION_ROW)


def _work_share(work_target: pd.DataFrame) -> pd.Series:
    """The share with a work trip per row of the work target, ``employed_work + nonemployed_work``.

    The work target is a probability row per district over :data:`WORK_TARGET_CATEGORIES`; each value is
    rounded to 4 decimals, so the row sums to one within :data:`WORK_ROW_SUM_TOLERANCE`. Every category share
    must be finite and nonnegative and the work share in [0, 1]; two shares that are each plausible but give
    more residents with a work trip than residents (0.90 + 0.40) would multiply and bound every class share,
    so such a row raises ``ValueError`` naming the rows before the share is used.
    """
    work = work_target.assign(ars5=_region_spelled(work_target["ars5"])).set_index("ars5")
    n_region = int((work.index == REGION_ROW).sum())
    n_district = int((work.index != REGION_ROW).sum())
    if n_region != 1 or n_district != N_DISTRICTS or not work.index.is_unique:
        raise ValueError(
            f"build_target: the work target must have exactly eight district rows and one region "
            f"row; has {n_district} district and {n_region} region rows ({sorted(work.index)})")
    missing = [c for c in WORK_TARGET_CATEGORIES if c not in work.columns]
    if missing:
        raise ValueError(f"build_target: the work target lacks column(s) {missing}")
    cells = work[list(WORK_TARGET_CATEGORIES)].apply(pd.to_numeric, errors="coerce").astype(float)
    not_finite = sorted(cells.index[~np.isfinite(cells).all(axis=1)])
    negative = sorted(cells.index[(cells < 0).any(axis=1)])
    gap = (cells.sum(axis=1, skipna=False) - 1.0).abs()
    off_sum = sorted(gap.index[~(gap <= WORK_ROW_SUM_TOLERANCE)])
    share = cells["employed_work"] + cells["nonemployed_work"]
    outside = sorted(share.index[~((share >= 0.0) & (share <= 1.0))])
    problems = [f"{label}: {rows}" for label, rows in (
        ("category shares not finite", not_finite), ("negative category shares", negative),
        (f"row sum not 1 within the rounding of four 4-decimal shares ({WORK_ROW_SUM_TOLERANCE:g})", off_sum),
        ("work share (employed_work + nonemployed_work) outside [0, 1]", outside)) if rows]
    if problems:
        rows = sorted(set(not_finite) | set(negative) | set(off_sum) | set(outside))
        raise ValueError(
            "build_target: the work target is no probability row per district, so its work share cannot multiply or "
            "bound the class shares; " + "; ".join(problems) + f" (rows {cells.loc[rows].to_dict('index')})")
    logger.info("[work_time_class_target] work target: %d rows finite and nonnegative, max |row sum - 1| %.2e "
                "(limit %.2e), work share in [%.4f, %.4f]", len(cells), float(gap.max()), WORK_ROW_SUM_TOLERANCE,
                float(share.min()), float(share.max()))
    return share


def build_target(work_target: pd.DataFrame, by_home: pd.DataFrame, wolfsburg_inputs: pd.DataFrame,
                 census: pd.DataFrame, *, wolfsburg_rule: str = "destination") -> pd.DataFrame:
    """The target table (``ars5, source, n_effective, early, late, evening, other``).

    ``attrs["header"]`` holds the values the comment header reports: raw and shrunk shares with
    ``n`` per district, the strength per class and the three Wolfsburg variants.
    """
    if wolfsburg_rule not in WOLFSBURG_RULES:
        raise ValueError(f"build_target: wolfsburg_rule must be one of {WOLFSBURG_RULES}, got {wolfsburg_rule!r}")
    work_share = _work_share(work_target)
    srv = by_home.assign(code=_region_spelled(by_home["code"])).set_index("code")
    if REGION_ROW not in srv.index:
        raise ValueError("build_target: the SrV table by home district has no region row")
    districts = [k for k in work_share.index if k != REGION_ROW]
    missing = sorted(set(districts) - set(srv.index))
    if missing:
        raise ValueError(f"build_target: the SrV table by home district lacks district rows {missing}")
    region = srv.loc[REGION_ROW]
    surveyed = [k for k in districts if k != WOLFSBURG]
    check_surveyed_inputs(srv, surveyed, region)
    n_eff = srv.loc[districts, "n_effective"].astype(float)

    conditional = pd.DataFrame(index=districts, columns=list(CLASSES[:3]), dtype=float)
    strengths, raw_shares = {}, {}
    for c in SHRUNK_CLASSES:
        raw = srv.loc[districts, f"share_{c}"].astype(float)
        _, strength = shrink_towards_region(raw[surveyed], n_eff[surveyed], float(region[f"share_{c}"]))
        strengths[c] = strength
        raw_shares[c] = raw
        if np.isinf(strength):
            conditional[c] = float(region[f"share_{c}"])
        else:
            conditional[c] = [_shrunk(raw[k], n_eff[k], float(region[f"share_{c}"]), strength)
                              for k in districts]
    conditional["evening"] = float(region["share_evening"])

    # Wolfsburg: all three variants are computed and reported; the rule picks the one in use.
    census_share_with = pooled_share_with(census, WOLFSBURG, SCHOOL_MIX_BANDS)
    rows = wolfsburg_inputs.set_index("school_class").loc[["with", "without"]]
    destination = wolfsburg_conditional_shares(wolfsburg_inputs, census_share_with,
                                               evening_share=float(region["share_evening"]))
    variants = {
        "destination": (destination["early"], destination["late"], int(rows["n_persons"].sum()),
                        float(rows["n_effective"].sum()), "srv_wolfsburg_workplace_by_school_class"),
        "salzgitter": (conditional.loc[SALZGITTER, "early"], conditional.loc[SALZGITTER, "late"],
                       int(srv.loc[SALZGITTER, "n_persons"]), float(srv.loc[SALZGITTER, "n_effective"]),
                       "srv_salzgitter_shrunk"),
        "region": (float(region["share_early"]), float(region["share_late"]), int(region["n_persons"]),
                   float(region["n_effective"]), "srv_region"),
    }
    early, late, _, n_effective_wob, source_wob = variants[wolfsburg_rule]
    conditional.loc[WOLFSBURG, ["early", "late"]] = [early, late]
    check_conditional_shares(conditional)

    records = []
    for k in districts + [REGION_ROW]:
        if k == REGION_ROW:
            cond = {c: float(region[f"share_{c}"]) for c in CLASSES[:3]}
            source, n_effective = "srv_region", float(region["n_effective"])
        else:
            cond = conditional.loc[k].to_dict()
            source = source_wob if k == WOLFSBURG else "srv_home_kreis_shrunk"
            n_effective = n_effective_wob if k == WOLFSBURG else float(n_eff[k])
        shares = {c: round(work_share[k] * cond[c], 4) for c in CLASSES[:3]}
        shares["other"] = round(1.0 - sum(shares.values()), 4)
        records.append({"ars5": k, "source": source, "n_effective": round(n_effective, 1), **shares})
    table = pd.DataFrame(records, columns=["ars5", "source", "n_effective", *CLASSES])
    table.attrs["header"] = {
        "strengths": strengths, "raw": raw_shares, "n_effective": n_eff, "conditional": conditional,
        "work_share": work_share, "variants": {
            rule: {"early": e, "late": l, "n_persons": n, "n_effective": ne,
                   "share_early": round(work_share[WOLFSBURG] * e, 4),
                   "share_late": round(work_share[WOLFSBURG] * l, 4)}
            for rule, (e, l, n, ne, _src) in variants.items()},
        "census_share_with": census_share_with, "region": region,
    }
    logger.info("[work_time_class_target] strength per class %s; Wolfsburg rule %s", strengths, wolfsburg_rule)
    validate_target_shares(table, work_share)
    return table


def _strength_text(value: float) -> str:
    return "inf (no spread between the districts: every district takes the region share)" \
        if np.isinf(value) else f"{value:.1f}"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _input_sha256(path: Path) -> str:
    """Digest of a committed generated input table with only its build date blanked
    (``braunschweig.generated_table_digest``), so a rebuild of the input on another day names the same digest."""
    from braunschweig.generated_table_digest import generated_table_sha256
    return generated_table_sha256(path)


def header_lines(table: pd.DataFrame, wolfsburg_rule: str, inputs: dict) -> list[str]:
    h = table.attrs["header"]
    region = h["region"]
    lines = [
        "work_time_class per-Kreis control target (issue #709, shift days, ADR-0219); hard control, "
        "use with kreis_attribute_control prior_n = 0.",
        "Universe: persons aged 14 and older (the universe of the work_by_employment control). "
        "Columns: ars5, source, n_effective (SrV Kish effective sample size behind the conditional "
        "shares), early, late, evening, other (kreis_attribute_control.WORK_TIME_CLASS_CATEGORIES).",
        "FORMULA: share[class][k] = work_share[k] x conditional[class][k], other = 1 - sum, each share "
        "rounded to 4 decimals; work_share[k] = employed_work + nonemployed_work of district k in "
        "target2026_work_by_employment_by_kreis.csv (region row Gesamt there, 03ZGB in SrV: one "
        "spelling, Gesamt, at the join).",
        "APPLIED: this file is the file-level target. With employment_level_source zensus the "
        "PopulationSim batch assembly multiplies early, late and evening of each Kreis part by the "
        "change of the work persons of work_by_employment under the Zensus employment level, other "
        "takes the rest (employment_level.follow_work_level_with_work_time_classes, ADR-0219).",
        "Conditional shares among the persons with a work trip of the home district, SrV 2023, "
        "school-corrected weight (srv2023_work_time_class_by_home_kreis.csv). early and late: "
        "shrunk towards the region, (n x raw + strength x region) / (n + strength) with n = "
        "n_effective; a district with n = 0 takes the region share. evening: the region share in "
        "every district (ASSUMPTION: the few evening persons per district, column n_evening of "
        "srv2023_work_time_class_by_home_kreis.csv, carry no district value).",
        "Strength per class by the method of moments over the seven surveyed districts (region row "
        "and Wolfsburg excluded): s2 = n-weighted variance of the raw shares around the region share, "
        "v = K x region x (1 - region) / sum of n over the K districts (the sampling noise of the "
        "n-weighted s2), tau2 = max(0, s2 - v), strength = region x (1 - "
        f"region) / tau2 - 1 clipped to [{STRENGTH_BOUNDS[0]:g}, {STRENGTH_BOUNDS[1]:g}] (ASSUMPTION: "
        "bounds set here); tau2 = 0 means every district takes the region share.",
        "Strength: " + "; ".join(f"{c} {_strength_text(h['strengths'][c])}" for c in SHRUNK_CLASSES),
        "Region shares (03ZGB, n_effective %.1f, n_persons %d): early %.6f, late %.6f, evening %.6f" % (
            float(region["n_effective"]), int(region["n_persons"]), float(region["share_early"]),
            float(region["share_late"]), float(region["share_evening"])),
    ]
    for k in h["n_effective"].index:
        if k == WOLFSBURG:
            continue
        lines.append(
            "District %s: n_effective %.1f; early raw %.6f shrunk %.6f; late raw %.6f shrunk %.6f" % (
                k, h["n_effective"][k], h["raw"]["early"][k], h["conditional"].loc[k, "early"],
                h["raw"]["late"][k], h["conditional"].loc[k, "late"]))
    lines.append(
        "Wolfsburg 03103 (not surveyed; ASSUMPTION, amends ADR-0205 for this control): rule in use "
        f"'{wolfsburg_rule}'. destination = sum over the two school classes of p_school x SrV share "
        "among the workers of that class whose workplace lies in Wolfsburg "
        "(srv2023_work_time_class_wolfsburg_inputs.csv); p_school proportional to the census share "
        "of the class in Wolfsburg (ages 20-69, completed degrees, summed counts of "
        "zensus2022_school_degree_by_kreis_age.csv: %.6f with Fachhochschul- or Hochschulreife; a "
        "proxy for the control's 14+ universe) x the regional work-trip rate of the class at ages "
        "20-69 (work_trip_rate_20_69), normalised. salzgitter = Salzgitter's shrunk shares. region = "
        "the region shares (standing rule of ADR-0205). The evening share is the region share in all "
        "three." % h["census_share_with"])
    for rule, v in h["variants"].items():
        lines.append(
            "Wolfsburg variant %s: conditional early %.6f, late %.6f; target share early %.4f, late "
            "%.4f; SrV persons %d, n_effective %.1f%s" % (
                rule, v["early"], v["late"], v["share_early"], v["share_late"], v["n_persons"],
                v["n_effective"],
                " (sum of the two school-class rows; the Wolfsburg workers without a completed or "
                "known degree are in neither, counted in the header of "
                "srv2023_work_time_class_wolfsburg_inputs.csv)" if rule == "destination" else ""))
    lines.append(f"Built {date.today().isoformat()} by scripts/build_work_time_class_target.py "
                 f"--wolfsburg-rule {wolfsburg_rule} (text sha256 {_sha256(Path(__file__))})")
    lines.append("Inputs (sha256 of the LF-normalised text with its build date blanked): " + ", ".join(
        f"{name} {digest}" for name, digest in inputs.items()))
    return lines


def write_target(table: pd.DataFrame, path: Path, lines: list[str]) -> None:
    """Write ``lines`` as the comment header and ``table``; the shares are checked first (no file on failure)."""
    validate_target_shares(table)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(f"# {line}\n")
        table.to_csv(handle, index=False, lineterminator="\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DATA_DEFAULT,
                        help="eqasim-data/data/braunschweig (committed tables only)")
    parser.add_argument("--out-dir", type=Path, default=DATA_DEFAULT / "targets")
    parser.add_argument("--wolfsburg-rule", choices=WOLFSBURG_RULES, default="destination")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    paths = {rel: args.data / rel for rel in (WORK_TARGET, BY_HOME, WOLFSBURG_INPUTS, CENSUS)}
    for rel, path in paths.items():
        if not path.is_file():
            raise FileNotFoundError(f"build_work_time_class_target: committed input {rel} not found at {path}")
    work = pd.read_csv(paths[WORK_TARGET], comment="#", dtype={"ars5": str})
    by_home = pd.read_csv(paths[BY_HOME], comment="#", dtype={"code": str})
    wolfsburg = pd.read_csv(paths[WOLFSBURG_INPUTS], comment="#")
    census = pd.read_csv(paths[CENSUS], comment="#", dtype={"kreis": str, "age_band": str})
    table = build_target(work, by_home, wolfsburg, census, wolfsburg_rule=args.wolfsburg_rule)
    inputs = {Path(rel).name: _input_sha256(path) for rel, path in paths.items()}
    out = args.out_dir / OUT_NAME
    write_target(table, out, header_lines(table, args.wolfsburg_rule, inputs))
    logger.info("[work_time_class_target] wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
