"""Build the MiD 2023 B1 age increments for household cars (ADR-0238)."""

import argparse
from hashlib import sha256
import logging
from pathlib import Path
import sys

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from scripts.build_mid_age_by_segment_status import OEK_STATUS_MAP, SEG_KBA_MAP
from scripts.build_mid_antrieb_by_status import ANTRIEB_MAP

LOG = logging.getLogger(__name__)
DEFAULT_MID = REPO.parent / "popsimprep/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV"
SOURCE = "MiD2023_Autos.csv"
BANDS = list(ft.AGE_BAND_LABELS)
KEYS = ["segment", "status", "raumtyp", "powertrain", "holder_type"]
SEED = 1234
# Conservative publication screen for each component of a released vector.
MIN_BAND_HOUSEHOLDS = 5
N_BOOTSTRAP = 500


def _read(mid_path):
    path = mid_path / SOURCE if mid_path.is_dir() else mid_path
    digest = sha256(path.read_bytes()).hexdigest()
    LOG.info("MiD 2023 B1 v1.1 %s sha256=%s", path.resolve(), digest)
    df = pd.read_csv(path, usecols="H_ID A_ID ST_JAHR A_BAUJ A_GEW seg_kba oek_status "
                                  "RegioStaR7 A_ANTRIEB A_HALTER".split())
    ids = ["H_ID", "A_ID"]
    if df.empty or df[ids].isna().any().any() or df.duplicated(ids).any():
        raise ValueError(f"{path}: expected nonempty, unique H_ID,A_ID")
    if not (np.isfinite(df.A_GEW) & (df.A_GEW > 0)).all():
        raise ValueError(f"{path}: expected positive finite A_GEW")
    if not df.ST_JAHR.isin([2023, 2024]).all():
        raise ValueError(f"{path}: unexpected ST_JAHR for MiD 2023 B1")

    df["segment"] = df.seg_kba.where(df.seg_kba.between(1, 12)).map(SEG_KBA_MAP)
    df["status"] = df.oek_status.map(OEK_STATUS_MAP)
    df["raumtyp"] = df.RegioStaR7.where(df.RegioStaR7.isin(range(71, 78))).astype("Int64").astype("string")
    df["holder_type"] = df.A_HALTER.map({1: "private", 2: "company", 3: "other"})
    df["powertrain"] = df.A_ANTRIEB.map(ANTRIEB_MAP)
    valid = df.A_BAUJ.between(1900, 2024) & df.A_BAUJ.mod(1).eq(0)
    age = df.ST_JAHR - df.A_BAUJ
    df["age_band"] = pd.cut(age.where(valid), [0, 5, 10, 15, 20, 25, 30, np.inf],
                            labels=BANDS, right=False)
    for reason, mask in {
        "invalid_build_year": ~valid, "negative_age": valid & age.lt(0),
        "unknown_segment": df.segment.isna(), "unknown_status": df.status.isna(),
        "unknown_area": df.raumtyp.isna(), "unknown_fuel": df.powertrain.isna(),
        "holder_design": df.A_HALTER.isin([101, 202]),
        "holder_nonresponse": df.holder_type.isna() & ~df.A_HALTER.isin([101, 202]),
    }.items():
        LOG.info("Exclusions (overlapping) %s %d/%d (%.2f%%)", reason, mask.sum(), len(df), 100 * mask.mean())
    # Split once at source household level, independent of file order.
    households = np.sort(df.H_ID.unique())
    test = np.random.default_rng(SEED).permutation(households)[:len(households) // 5]
    df["held_out"] = df.H_ID.isin(test)
    return df, digest


def _pmf(df, keys):
    weights = df.groupby(keys + ["age_band"], observed=True).A_GEW.sum().unstack()
    weights = weights.reindex(columns=BANDS, fill_value=0).fillna(0)
    return weights.div(weights.sum(axis=1), axis=0)


def _support(df, keys):
    cars = df.groupby(keys).A_GEW
    household = df.groupby(keys + ["H_ID"]).A_GEW.sum()
    base = cars.sum()
    stats = pd.DataFrame({
        "base_weighted": base, "n_cars": cars.size(),
        "n_eff_cars": base**2 / df.A_GEW.pow(2).groupby([df[k] for k in keys]).sum(),
        "n_households": household.groupby(level=keys).size(),
        "n_eff_households": base**2 / household.pow(2).groupby(level=keys).sum(),
    })
    by_band = df.groupby(keys + ["age_band"], observed=True).H_ID.nunique().unstack()
    complete = by_band.reindex(columns=BANDS).ge(MIN_BAND_HOUSEHOLDS).all(axis=1)
    return stats[base.ge(MIN_CELL_WEIGHT) & complete]


def _contrast(df, keys):
    """Both distributions use the same response universe, including thin siblings."""
    stats = _support(df, keys)
    child = _pmf(df, keys).loc[stats.index]
    parent = _pmf(df, keys[:-1]).reindex(child.index.droplevel(-1))
    parent.index = child.index
    return child / parent, parent, stats


def _select(level, df, keys, pooled):
    """Compare nested models by paired ranked probability score on held-out households."""
    train = df.loc[~df.held_out]
    test = df.loc[df.held_out].copy()
    ratio, parent, _ = _contrast(train, keys)
    test = test.join(ratio, on=keys).dropna(subset=BANDS)
    if test.empty:
        LOG.warning("%s has no supported holdout, keeping parent", level)
        return False, ratio
    baseline = parent.reindex(pd.MultiIndex.from_frame(test[keys])).to_numpy()
    candidate = baseline * test[BANDS].to_numpy()
    if pooled is not None:
        # Compare the segment-specific correction against the accepted pooled
        # correction on the same segment-specific base distribution.
        pooled_keys = pd.MultiIndex.from_frame(test[["powertrain", "holder_type"]])
        baseline *= pooled.reindex(pooled_keys, fill_value=1).to_numpy()
        baseline /= baseline.sum(axis=1, keepdims=True)

    observed = test.age_band.cat.codes.to_numpy()[:, None] <= np.arange(len(BANDS) - 1)

    def rps(p):
        return ((p.cumsum(axis=1)[:, :-1] - observed) ** 2).sum(axis=1)

    test["gain"] = test.A_GEW * (rps(baseline) - rps(candidate))
    cluster = test.groupby("H_ID")[["gain", "A_GEW"]].sum()
    gain, weight = cluster.to_numpy().T
    rng = np.random.default_rng(SEED)
    samples = []
    for _ in range(N_BOOTSTRAP):
        idx = rng.integers(len(cluster), size=len(cluster))
        samples.append(gain[idx].sum() / weight[idx].sum())
    lo, hi = np.quantile(samples, [0.025, 0.975])
    LOG.info("%s holdout cars=%d/%d weight_coverage=%.2f%% households=%d n_eff=%.1f "
             "RPS gain=%.6f 95%% CI [%.6f, %.6f] selected=%s",
             level, len(test), df.held_out.sum(), 100 * weight.sum() / df.loc[df.held_out, "A_GEW"].sum(),
             len(cluster), weight.sum()**2 / (weight**2).sum(), gain.sum() / weight.sum(), lo, hi, lo > 0)
    return bool(lo > 0), ratio


def build(mid_path: Path) -> pd.DataFrame:
    raw, digest = _read(mid_path)
    tables = []
    pooled = None
    for level, keys in (
        ("area", ["segment", "status", "raumtyp"]),
        ("holder", ["powertrain", "holder_type"]),
        ("holder_segment", ["powertrain", "segment", "holder_type"]),
    ):
        df = raw.dropna(subset=["age_band", *keys])
        if df.empty:
            raise ValueError(f"{SOURCE}: no usable {level} responses")
        ratio, _, stats = _contrast(df, keys)
        LOG.info("%s eligible=%d/%d (%.2f%%) thin=%d/%d cars (%.2f%%)", level,
                 len(df), len(raw), 100 * len(df) / len(raw), len(df) - stats.n_cars.sum(),
                 len(df), 100 * (1 - stats.n_cars.sum() / len(df)))
        if stats.empty:
            if level == "holder_segment":
                continue
            raise ValueError(f"{SOURCE}: no supported {level} distribution")
        selected, training_ratio = _select(level, df, keys, pooled)
        if level == "holder" and selected:
            # Retain exactly the parent available in production, including
            # respondents with unknown segment. Never fit it on the holdout.
            pooled = training_ratio
        table = stats.join(ratio).reset_index()
        for key in set(KEYS) - set(keys):
            table[key] = "all"
        table["level"] = level
        table["selected"] = selected
        tables.append(table[["level", *KEYS, "selected", *stats.columns, *BANDS]])
    result = pd.concat(tables, ignore_index=True)
    result.attrs["sha256"] = digest
    return result


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="B1 CSV directory or Autos file")
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data/data")
    args = parser.parse_args()
    table = build(args.mid_path)
    output = args.data_path / ft.KBA_SUBDIR / "mid2023_age_by_area_holder.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as stream:
        stream.write(f"# MiD 2023 B1 v1.1 {SOURCE} sha256={table.attrs['sha256']}\n"
                     "# scripts/build_mid_age_by_area_holder.py (ADR-0238), A_GEW, ST_JAHR - A_BAUJ in years\n"
                     f"# Age columns are child/parent ratios. Household holdout seed={SEED}.\n")
        table.to_csv(stream, index=False, lineterminator="\n", float_format="%.10g")
    LOG.info("Wrote %d contrasts to %s", len(table), output)


if __name__ == "__main__":
    main()
