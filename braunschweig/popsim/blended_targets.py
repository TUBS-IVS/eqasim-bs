"""Per-Kreis target blending: combine a MiD regional table, an SrV 2023 table
and an optional full-count register arbiter into ONE target frame per
attribute, per the 2026-07-08 control-sourcing rules.

Source hierarchy applied per Kreis: two-survey agreement -> precision blend;
disagreement + arbiter -> the survey whose Kreis RANK (on a scalar summary of
the category shares) is closer to the register rank; disagreement without
arbiter -> MiD shrunk toward the MiD region aggregate; Kreise without SrV
coverage (Wolfsburg) and the Gesamt row -> MiD unchanged. With ``BlendConfig.always_blend``
the sample-size mix replaces all of that for the covered Kreise (ADR-0286). Pure module: no
file IO, fully unit-testable. The emitted frames are FINAL targets — the
downstream kreis_attribute_control shrinkage (prior_n) must stay 0 for them.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BlendConfig:
    # Max per-category difference (percentage points) treated as agreement.
    tolerance_pp: float = 5.0
    # Pull toward the MiD Gesamt row when surveys disagree and no arbiter exists.
    disagreement_shrink_lambda: float = 0.3
    # Mix the two surveys by sample size whatever their difference (source "blend",
    # n_effective = n_mid + n_srv); the 5-point rule and the shrinkage are not used.
    # Not combinable with a register arbiter, which exists only for the disagreement case.
    always_blend: bool = False


def leave_one_out(total: float, total_weight: float, value_k: float, weight_k: float) -> float:
    """Region value without one Kreis, from the region total and the Kreis's own value and weight."""
    if total_weight - weight_k <= 0:
        raise ValueError(f"leave_one_out: no weight left without the Kreis ({total_weight} - {weight_k})")
    return (total * total_weight - value_k * weight_k) / (total_weight - weight_k)


def odds_transfer(anchor_share: float, mid_kreis: float, mid_anchor: float) -> float:
    """Anchor share moved by the MiD odds ratio of a Kreis to the anchor (ADR-0205).

    Used for a Kreis one survey does not cover: the covering survey's anchor share keeps its
    own level, the other survey contributes only the relative difference, as an odds ratio so
    the result stays inside (0, 1).
    """
    for name, share in (("anchor_share", anchor_share), ("mid_kreis", mid_kreis),
                        ("mid_anchor", mid_anchor)):
        if not 0.0 < share < 1.0:
            raise ValueError(f"odds_transfer: {name} = {share} is not a share strictly between 0 and 1")
    odds = (anchor_share / (1 - anchor_share)) * (mid_kreis / (1 - mid_kreis)) \
        / (mid_anchor / (1 - mid_anchor))
    return odds / (1 + odds)


def tilt_to_mean(shares: Sequence[float], values: Sequence[float], mean: float) -> np.ndarray:
    """Shares moved to a requested mean by an exponential tilt: ``p_i ~ q_i * exp(lambda * v_i)``.

    The tilt keeps the odds ratios between the categories (for equally spaced values
    ``p0 * p2 / p1^2`` is unchanged) and moves only the level. ``lambda`` is found by bisection,
    the tilted mean being strictly increasing in it. ``ValueError`` unless ``mean`` lies strictly
    between the smallest and the largest value that has a positive share: no tilt reaches the
    ends, and a mean outside them is not a mean of these categories.
    """
    q = np.asarray(shares, dtype=float)
    v = np.asarray(values, dtype=float)
    if q.shape != v.shape or q.ndim != 1:
        raise ValueError(f"tilt_to_mean: {q.shape} shares do not match {v.shape} values")
    if (q < 0).any() or q.sum() <= 0:
        raise ValueError(f"tilt_to_mean: shares must be non-negative with a positive sum: {q}")
    q = q / q.sum()
    support = v[q > 0]
    if not support.min() < mean < support.max():
        raise ValueError(f"tilt_to_mean: mean {mean} is not strictly between the smallest "
                         f"({support.min()}) and the largest ({support.max()}) value with a "
                         "positive share")
    with np.errstate(divide="ignore"):
        log_q = np.log(q)  # -inf for a zero share: it stays zero under any tilt

    def tilted(lam: float) -> np.ndarray:
        logits = log_q + lam * v
        p = np.exp(logits - logits.max())  # max subtracted: no overflow for a large lambda
        return p / p.sum()

    lo, hi = -1.0, 1.0
    while float(tilted(lo) @ v) > mean:
        lo *= 2.0
    while float(tilted(hi) @ v) < mean:
        hi *= 2.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if float(tilted(mid) @ v) < mean:
            lo = mid
        else:
            hi = mid
    return tilted(0.5 * (lo + hi))


def _renorm(row: pd.Series, categories: list) -> pd.Series:
    total = row[categories].sum()
    if total <= 0:
        raise ValueError(f"target row sums to {total}: {row.to_dict()}")
    row[categories] = row[categories] / total
    return row


def _ranks(scores: pd.Series) -> pd.Series:
    # rank 1 = highest score; average ranks on ties keep distances symmetric.
    return scores.rank(ascending=False, method="average")


def blend_kreis_target(mid_df: pd.DataFrame, srv_df: pd.DataFrame,
                       categories: list, *, arbiter: pd.Series | None = None,
                       rank_score_columns: list | None = None,
                       config: BlendConfig = BlendConfig()) -> pd.DataFrame:
    if arbiter is not None and not rank_score_columns:
        raise ValueError("rank_score_columns is required when an arbiter is given.")
    if config.always_blend and arbiter is not None:
        raise ValueError("always_blend cannot be combined with an arbiter: the arbiter only "
                         "decides the disagreement case, which always_blend does not have.")
    mid = mid_df.set_index("ars5")
    srv = srv_df.set_index("code")
    covered = [k for k in mid.index if k != "Gesamt" and k in srv.index]

    rank_dist_mid = rank_dist_srv = None
    if arbiter is not None:
        score = lambda frame: frame.loc[covered, rank_score_columns].sum(axis=1)
        arb_ranks = _ranks(arbiter.loc[covered])
        rank_dist_mid = (_ranks(score(mid)) - arb_ranks).abs()
        rank_dist_srv = (_ranks(score(srv)) - arb_ranks).abs()

    out = []
    for ars5, mrow in mid.iterrows():
        rec = {"ars5": ars5, **{c: float(mrow[c]) for c in categories}}
        if ars5 == "Gesamt" or ars5 not in srv.index:
            rec.update(source="mid",
                       n_effective=int(mrow.get("n_unweighted", 0) or 0)
                       if ars5 != "Gesamt" else 0)
            out.append(rec)
            continue
        srow = srv.loc[ars5]
        n_srv = int(srow["n_unweighted"])
        if "n_unweighted" in mid.columns and pd.notna(mrow.get("n_unweighted")):
            n_mid = int(mrow["n_unweighted"])
        else:
            # ASSUMPTION: MiD table carries no n -> equal precision weights.
            n_mid = n_srv
            log.warning("blend[%s]: MiD n_unweighted missing, assuming "
                        "n_mid = n_srv = %d", ars5, n_srv)
        max_diff_pp = max(abs(float(mrow[c]) - float(srow[c])) * 100.0
                          for c in categories)

        def apply_blend():
            for c in categories:
                rec[c] = (n_mid * float(mrow[c]) + n_srv * float(srow[c])) / (n_mid + n_srv)
            rec.update(source="blend", n_effective=n_mid + n_srv)

        if config.always_blend or max_diff_pp <= config.tolerance_pp:
            apply_blend()
        elif arbiter is not None:
            d_mid, d_srv = float(rank_dist_mid[ars5]), float(rank_dist_srv[ars5])
            if d_mid < d_srv:
                rec.update(source="mid_arbitrated", n_effective=n_mid)
            elif d_srv < d_mid:
                for c in categories:
                    rec[c] = float(srow[c])
                rec.update(source="srv_arbitrated", n_effective=n_srv)
            else:
                apply_blend()
        else:
            lam = config.disagreement_shrink_lambda
            gesamt = mid.loc["Gesamt"]
            for c in categories:
                rec[c] = (1.0 - lam) * float(mrow[c]) + lam * float(gesamt[c])
            rec.update(source="mid_shrunk", n_effective=n_mid)
        out.append(rec)

    frame = pd.DataFrame(out).apply(_renorm, axis=1, categories=categories)
    counts = frame["source"].value_counts().to_dict()
    log.info("blend sources: %s", counts)  # fallback-transparency: which rule fired
    return frame[["ars5", "source", "n_effective", *categories]]
