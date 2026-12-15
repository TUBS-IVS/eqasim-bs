"""Offline B5 comparison on a single frozen neutral C1 snapshot.

    python scripts/estimate_household_driver_preference.py c1.csv observed.csv

Restricted local inputs (UTF-8, comma, header, opaque string IDs). One row
per comparable household-day. Prepare both cohorts BEFORE looking at outcomes:
middle weekday, complete valid diaries, one car, two eligible active adults
with known unequal usual-use bands (H higher, L lower), same coverage and
activity screens. Never select survey rows on inferred conflicts. Pre-pool
stratum (broad RegioStaR x employment or supported geographic parent) under
M0. Exclude replacement diaries crossing mid_fold before generating C1.

c1.csv: run_id,household_id,source_id,stratum,weight,outcome,threshold,srv_covered
    One run_id identifying model, cohort and inputs. Unique synthetic household_id,
    original MiD attribute household source_id shared by clones. Use actual
    representation weight. srv_covered is 1 in covered municipalities, else 0.
    Neutral outcome H, L, both or neither (H and L denote sole drivers).
    Only for a switchable L win, supply threshold = V_L - V_H >= 0 in joint
    eqasim day utility units. Require one binding contest, two lawful fully
    priced alternatives, unchanged shocks and no protected decision. Empty
    otherwise, including fixed L wins. Zero means an ordinary tie won by L.
observed.csv: source,source_id,stratum,weight,outcome
    source mid or srv, once per original household in that survey. Use the
    same MiD source_id as above. Original H_GEW or GEWICHT_HH_ZENSUS once.
    Same outcomes from actual household drivers. SrV covers only the transfer
    area. No trip or person records. Keep input traces and JSON report local.

All shares are fractions. Each fold uses its own supported C1 masses. Apply
mid_fold to the original source_id before synthesis (60/20/20 assumption).
SrV checks covered C1 test households only. Only MiD train sets candidate_b.
The JSON reports total variation (tv) from the four survey shares and the
2.5/97.5 percentiles of paired squared contrast error reduction (gain_ci,
2,000 household bootstrap draws, seed 1234). Utility losses are per switch.
release_b stays zero even for an interior fit. A frozen snapshot cannot verify
utility parity, exclusions, diary replay, negative controls, SrV sensitivities
or live allocation and network feedback. Never export a production parameter.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT

OUTCOMES = {"H": 1, "L": -1, "both": 0, "neither": 0}
FOLDS = ("train", "selection", "test")
MIN_EFFECTIVE = 30  # Conservative M0 support guard also applied to C1 clusters.
REPLICATES = 2000


def _seed(key):
    data = key.encode("utf-8")
    digest = hashlib.sha256(b"1234:B5:v1:" + len(data).to_bytes(4, "big") + data)
    return int.from_bytes(digest.digest()[:8], "big")


def mid_fold(source_id: str) -> str:
    """Fixed 60/20/20 design split by original household, independent of row order."""
    return ("train", "train", "train", "selection", "test")[_seed(source_id) % 5]


def _read(path, extra):
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    for key in ["source_id", "stratum", "outcome", "weight", *extra]:
        if key not in rows or rows[key].str.strip().eq("").any():
            raise ValueError(f"{path}: missing {key}")
    rows["weight"] = pd.to_numeric(rows.weight, errors="coerce").astype(float)
    if not (np.isfinite(rows.weight) & (rows.weight > 0)).all():
        raise ValueError(f"{path}: expected positive finite weight")
    if not rows.outcome.isin(OUTCOMES).all():
        raise ValueError(f"{path}: invalid outcome")
    rows["fold"] = rows.source_id.map(mid_fold)
    return rows


def _inputs(snapshot, observed):
    c1 = _read(snapshot, ["run_id", "household_id", "srv_covered"])
    if c1.run_id.nunique() != 1 or c1.household_id.duplicated().any():
        raise ValueError("Expected one run_id and unique household_id")
    if not c1.srv_covered.isin(["0", "1"]).all():
        raise ValueError("Expected binary srv_covered")
    if "threshold" not in c1:
        raise ValueError("Missing threshold column")
    present = c1.threshold != ""
    # pd.to_numeric rounds some distinct double-precision gaps to the same value.
    try:
        c1["threshold"] = c1.threshold.where(present, np.nan).astype(float)
    except ValueError as exc:
        raise ValueError("Invalid threshold") from exc
    valid = (c1.outcome == "L") & np.isfinite(c1.threshold) & (c1.threshold >= 0)
    if (present & ~valid).any():
        raise ValueError("Expected finite nonnegative threshold only on L wins")
    survey = _read(observed, ["source"])
    if set(survey.source) != {"mid", "srv"} or survey.duplicated(["source", "source_id"]).any():
        raise ValueError("Expected unique source_id within each of mid and srv")
    survey.loc[survey.source == "srv", "fold"] = "srv"
    if set(c1.fold) != set(FOLDS) or set(survey.fold) != {*FOLDS, "srv"}:
        raise ValueError("Missing C1 or MiD train, selection or test households")
    return c1.sort_values("household_id"), survey.sort_values("source_id")


def fit_intervals(t_obs, t0, thresholds, weights):
    """Sweep eligible L winners with weights normalized over ALL comparable days.

    A finite upper bound is closed. None denotes infinity. Equal minima are
    returned in increasing order of assignments changed, including [0, 0]
    when a zero gap would be crossed by any positive b.
    """
    gaps, groups = np.unique(np.asarray(thresholds, dtype=float), return_inverse=True)
    jumps = np.bincount(groups, weights=weights)
    contrasts = t0 + 2 * np.r_[0, jumps.cumsum()]
    errors = abs(contrasts - t_obs)  # same minimizers as squared error
    best = np.flatnonzero(errors <= errors.min() + 1e-12)
    intervals = [
        dict(
            lower=gaps[i - 1] if i else 0.0,
            lower_closed=bool(i == 0),
            upper=gaps[i] if i < len(gaps) else None,
            contrast=contrasts[i],
        )
        for i in best
    ]
    first = intervals[0]
    candidate = 0.0
    if not len(gaps):
        reason = "no_switches"
    elif t_obs > contrasts[-1] + 1e-12:
        reason = "unreachable"
    elif best[0] == 0:
        reason = "zero_best"
    elif first["upper"] is None:
        reason = "unbounded"
    else:
        reason = "interior"
        candidate = first["lower"] + (first["upper"] - first["lower"]) / 2
    return dict(t_max=contrasts[-1], best_intervals=intervals, candidate_b=candidate, reason=reason)


def _support(rows):
    clusters = rows.groupby(["stratum", "source_id"]).weight.sum()
    stats = clusters.groupby(level=0).agg(["sum", "size"])
    stats["n_eff"] = stats["sum"] ** 2 / (clusters**2).groupby(level=0).sum()
    return stats


def _common(c1, obs, fold, report):
    """Hold synthetic composition fixed and standardize each survey separately."""
    sim, survey = _support(c1), _support(obs)
    supported = survey.n_eff >= MIN_EFFECTIVE
    if fold != "srv":
        supported &= survey["sum"] >= MIN_CELL_WEIGHT
    cells = sim[sim.n_eff >= MIN_EFFECTIVE].index.intersection(survey[supported].index)
    report["strata"] = dict(c1=sim.to_dict("index"), observed=survey.to_dict("index"), used=list(cells))
    samples = []
    for label, rows in (("c1", c1), ("observed", obs)):
        matched = rows[rows.stratum.isin(cells)].copy()
        report[label + "_coverage"] = matched.weight.sum() / rows.weight.sum() if len(rows) else 0
        samples.append(matched)
    c1, obs = samples
    if len(cells):
        c1["weight"] = c1.weight / c1.weight.sum()
        mass = c1.groupby("stratum").weight.sum()
        obs["weight"] = obs.weight * obs.stratum.map(mass / survey["sum"])
    return c1, obs


def _bootstrap(c1, obs, switched, fold):
    """Paired, fixed-standardization cluster bootstrap of squared error reduction.

    Pool clones before sampling. Keep shared MiD and C1 IDs paired, SrV
    independent. Stratify by source membership and origin stratum. A donor
    represented in multiple areas still gets one draw across all its clones.
    """
    sim = pd.DataFrame(
        dict(
            s=c1.weight,
            neutral=c1.weight * c1.outcome.map(OUTCOMES),
            change=2 * c1.weight * switched,
            stratum=c1.stratum,
        )
    )
    clusters = sim.groupby(c1.source_id)
    sim = clusters[["s", "neutral", "change"]].sum()
    # Keep multi-area clone clusters in a separate stratum.
    sim["stratum"] = clusters.stratum.first().where(clusters.stratum.nunique() == 1, "")
    survey = pd.DataFrame(
        dict(o=obs.weight, target=obs.weight * obs.outcome.map(OUTCOMES), area=obs.stratum)
    ).set_index(obs.source_id)
    if fold == "srv":
        survey.index = pd.MultiIndex.from_product([["srv"], survey.index])
        sim.index = pd.MultiIndex.from_product([["mid"], sim.index])
    paired = pd.concat([sim, survey], axis=1)
    rng = np.random.default_rng(_seed("bootstrap:" + fold))
    totals = np.zeros((REPLICATES, 5))
    for _, group in paired.groupby(["stratum", "area"], dropna=False):
        values = group[["s", "neutral", "change", "o", "target"]].fillna(0).to_numpy()
        n = len(values)
        for start in range(0, REPLICATES, 64):
            batch = totals[start : start + 64]
            batch += values[rng.integers(n, size=(len(batch), n))].sum(axis=1)
    s, neutral, change, o, target = totals.T
    gap = target / o - neutral / s
    gain = gap**2 - (gap - change / s) ** 2
    return np.quantile(gain, [0.025, 0.975]).tolist()


def _moments(rows):
    shares = rows.groupby("outcome").weight.sum().reindex(OUTCOMES, fill_value=0).to_dict()
    return dict(shares=shares, contrast=shares["H"] - shares["L"])


def _evaluate(c1, obs, fold, report, fit):
    sample = report[fold] = {}
    c1, obs = _common(c1, obs, fold, sample)
    if c1.empty:
        return fold + "_weak_support"
    observed = sample["observed"] = _moments(obs)
    switches = c1[c1.threshold.notna()]
    clusters = switches.groupby("source_id").weight.sum()
    sample["switchable_share"] = clusters.sum()
    sample["switchable_households"] = len(clusters)
    sample["switchable_n_eff"] = clusters.sum() ** 2 / (clusters @ clusters) if len(clusters) else 0

    def score(b):
        changed = c1.threshold < b
        mass = c1.weight[changed].sum()
        loss = c1.weight[changed] @ c1.threshold[changed]
        result = _moments(c1.assign(outcome=c1.outcome.mask(changed, "H")))
        result["tv"] = sum(abs(result["shares"][k] - observed["shares"][k]) for k in OUTCOMES) / 2
        result.update(b=b, switched_share=mass, mean_loss_switched=loss / mass if mass else None)
        return result

    neutral = sample["neutral"] = score(0.0)
    if fold == "train":
        fit.update(
            fit_intervals(observed["contrast"], neutral["contrast"], switches.threshold, switches.weight)
        )
    candidate = fit["candidate_b"]
    adjusted = sample["adjusted"] = score(candidate) if candidate else neutral
    if not candidate:
        return fit["reason"]
    interval = fit["best_intervals"][0]
    sample["lower"], sample["upper"] = score(interval["lower"]), score(interval["upper"])
    sample["gain_ci"] = _bootstrap(c1, obs, c1.threshold < candidate, fold)
    if sample["gain_ci"][0] <= 0:
        return fold + "_no_gain"
    if adjusted["tv"] > neutral["tv"] + 1e-12:
        return fold + "_worse_distribution"
    return None


def estimate(snapshot: Path, observed: Path) -> dict:
    """Return local diagnostics. Missing required inputs raise, weak evidence stays neutral."""
    c1, survey = _inputs(snapshot, observed)
    fit = {}
    report = dict(run_id=c1.run_id.iloc[0], release_b=0.0, fit=fit)
    reason = None
    for fold in (*FOLDS, "srv"):
        rows = c1[c1.fold == ("test" if fold == "srv" else fold)]
        if fold == "srv":
            rows = rows[rows.srv_covered == "1"]
        failure = _evaluate(rows, survey[survey.fold == fold], fold, report, fit)
        reason = reason or failure
        if not fit:
            break
    report["reason"] = reason or "external_checks_required"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("observed", type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(estimate(args.snapshot, args.observed), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
