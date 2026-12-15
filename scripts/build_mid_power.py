"""Build local MiD 2023 B1 weighted engine-power targets and a provenance audit."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.power import (
    KW_PER_METRIC_HP,
    POWER_BIN_EDGES_KW,
    POWER_TARGETS_RELATIVE_PATH,
    POWER_TARGETS_SCHEMA,
    power_bin,
)
from scripts.build_mid_age_by_segment_status import SEG_KBA_MAP
from scripts.build_mid_antrieb_by_status import ANTRIEB_MAP, _DEFAULT_MID_PATH

logger = logging.getLogger(__name__)
SOURCE_NAME = "MiD2023_Autos.csv"
SOURCE_RELEASE = "MiD 2023 B1, standard codebook v1.1"
MIN_HOUSEHOLDS = 30
MAX_ROUNDING_DIFFERENCE_KW = 1.0
KW_EXCLUSION_CODES = {999: "item_nonresponse", 1101: "module_not_received", 2202: "paper_questionnaire"}
HOLDOUT_SEED = 1234
BOOTSTRAP_REPLICATES = 999
N_BINS = len(POWER_BIN_EDGES_KW) - 1


def _read_cars(mid_path: Path) -> tuple[pd.DataFrame, dict]:
    columns = ["H_ID", "A_ID", "A_KW", "A_PS", "A_GEW", "seg_kba", "A_ANTRIEB"]
    raw = pd.read_csv(mid_path, usecols=columns)
    if raw[["H_ID", "A_ID"]].isna().any().any() or raw.duplicated(["H_ID", "A_ID"]).any():
        raise ValueError(f"{mid_path}: vehicle keys (H_ID, A_ID) must be present and unique")
    if not (raw["H_ID"].gt(0).all() and raw["A_ID"].isin([1, 2, 3]).all()):
        raise ValueError(f"{mid_path}: invalid household or vehicle slot key")
    valid_kw = raw["A_KW"].between(POWER_BIN_EDGES_KW[0], POWER_BIN_EDGES_KW[-1])
    valid_ps = raw["A_PS"].between(20, 816)
    consistent = (raw["A_KW"] - KW_PER_METRIC_HP * raw["A_PS"]).abs().le(MAX_ROUNDING_DIFFERENCE_KW)
    cars = raw.loc[valid_kw & valid_ps & consistent].copy()
    if not (np.isfinite(cars["A_GEW"]) & cars["A_GEW"].gt(0)).all():
        raise ValueError(f"{mid_path}: missing or non-positive A_GEW on eligible cars")
    cars["segment"] = cars["seg_kba"].map(SEG_KBA_MAP)
    cars["powertrain"] = cars["A_ANTRIEB"].map(ANTRIEB_MAP).fillna("unknown")
    audit = {
        "rows": len(raw),
        "valid_kw": int(valid_kw.sum()),
        "invalid_kw": int((~valid_kw).sum()),
        "kw_exclusions": {
            **{name: int(raw["A_KW"].eq(code).sum()) for code, name in KW_EXCLUSION_CODES.items()},
            "other_invalid": int((~valid_kw & ~raw["A_KW"].isin(KW_EXCLUSION_CODES)).sum()),
        },
        "missing_or_invalid_ps": int((valid_kw & ~valid_ps).sum()),
        "inconsistent_kw_ps": int((valid_kw & valid_ps & ~consistent).sum()),
        "unknown_segment": int(cars["segment"].isna().sum()),
        "unknown_powertrain": int(cars["powertrain"].eq("unknown").sum()),
    }
    cars = cars.dropna(subset=["segment"])
    cars["bin"] = power_bin(cars["A_KW"].to_numpy())
    if cars.empty:
        raise ValueError(f"{mid_path}: no usable power observations")
    return cars, audit


def _supported_histogram(cars: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame, float]:
    bins = cars.groupby("bin")
    supported = bins["H_ID"].nunique().ge(MIN_HOUSEHOLDS) & bins["A_GEW"].sum().ge(MIN_CELL_WEIGHT)
    kept = cars.loc[cars["bin"].isin(supported[supported].index)]
    household_weight = kept.groupby("H_ID")["A_GEW"].sum().to_numpy()
    base = household_weight.sum()
    effective = base ** 2 / np.square(household_weight).sum() if base else 0.0
    histogram = np.zeros(N_BINS)
    if effective >= MIN_HOUSEHOLDS and kept["bin"].nunique() >= 2:
        histogram = kept.groupby("bin")["A_GEW"].sum().reindex(range(N_BINS), fill_value=0).to_numpy() / base
    return histogram, kept, effective


def _firmly_improves(fine: np.ndarray, parent: np.ndarray, test: pd.DataFrame) -> dict | None:
    common = (fine > 0) & (parent > 0)
    if common.sum() < 2:
        return None
    selection = test.loc[common[test["bin"].to_numpy()]]
    if selection["H_ID"].nunique() < MIN_HOUSEHOLDS:
        return None
    observed = selection["bin"].to_numpy()[:, None] <= np.arange(N_BINS - 1)
    fine_cdf = np.cumsum(np.where(common, fine, 0) / fine[common].sum())[:-1]
    parent_cdf = np.cumsum(np.where(common, parent, 0) / parent[common].sum())[:-1]
    difference = (np.square(fine_cdf - observed) - np.square(parent_cdf - observed)).mean(axis=1)
    households = selection.assign(loss=selection["A_GEW"] * difference).groupby("H_ID")[
        ["loss", "A_GEW"]
    ].sum()
    weight = households["A_GEW"].to_numpy()
    effective = weight.sum() ** 2 / np.square(weight).sum()
    if effective < MIN_HOUSEHOLDS:
        return None
    loss = households["loss"].to_numpy()
    rng = np.random.default_rng(HOLDOUT_SEED)
    resampled = []
    for _ in range(BOOTSTRAP_REPLICATES):
        sample = rng.integers(len(households), size=len(households))
        resampled.append(float(loss[sample].sum() / weight[sample].sum()))
    lower, upper = np.quantile(resampled, [0.025, 0.975])
    return {
        "rps_difference": round(float(loss.sum() / weight.sum()), 8),
        "paired_household_bootstrap_ci95": [round(float(lower), 8), round(float(upper), 8)],
        "covered_holdout_weight_share": round(float(weight.sum() / test["A_GEW"].sum()), 6),
        "effective_holdout_households": round(float(effective), 2),
        "improves": bool(upper < 0),
    }


def _output_rows(segment: str, powertrain: str, histogram: np.ndarray,
                 kept: pd.DataFrame, effective: float) -> list[dict]:
    ordered = kept.sort_values("A_KW")
    cumulative = ordered["A_GEW"].cumsum().to_numpy()
    quantiles = ordered["A_KW"].to_numpy()[np.searchsorted(cumulative, cumulative[-1] * np.array([0.1, 0.5, 0.9]))]
    support = {
        "vehicles": len(kept),
        "households": kept["H_ID"].nunique(),
        "base_weighted": float(cumulative[-1]),
        "effective_vehicles": cumulative[-1] ** 2 / np.square(ordered["A_GEW"]).sum(),
        "effective_households": effective,
        "p10_kw": round(float(quantiles[0]) / 5) * 5,
        "p50_kw": round(float(quantiles[1]) / 5) * 5,
        "p90_kw": round(float(quantiles[2]) / 5) * 5,
    }
    return [
        {"segment": segment, "powertrain": powertrain, "bin_lower_kw": POWER_BIN_EDGES_KW[i],
         "bin_upper_kw": POWER_BIN_EDGES_KW[i + 1], "share": histogram[i], **support}
        for i in np.flatnonzero(histogram)
    ]


def build(mid_path: Path) -> tuple[pd.DataFrame, dict]:
    cars, audit = _read_cars(mid_path)
    held_out = {
        household for household in cars["H_ID"].unique()
        if int.from_bytes(sha256(f"{POWER_TARGETS_SCHEMA}:{HOLDOUT_SEED}:{household}".encode()).digest()[:8], "big") % 5 == 0
    }
    cars["holdout"] = cars["H_ID"].isin(held_out)
    audit.update(eligible_vehicles=len(cars), eligible_households=cars["H_ID"].nunique(),
                 eligible_weight=float(cars["A_GEW"].sum()), holdout_comparisons={},
                 emitted_segments=0, emitted_powertrains=0, eligible_powertrains=0)
    rows = []
    parent_weight = finer_weight = 0.0
    for segment, group in cars.groupby("segment"):
        parent, kept, effective = _supported_histogram(group)
        if not parent.any():
            continue
        rows.extend(_output_rows(segment, "all", parent, kept, effective))
        parent_weight += kept["A_GEW"].sum()
        audit["emitted_segments"] += 1
        parent_training, _, _ = _supported_histogram(group.loc[~group["holdout"]])
        for powertrain, finer in group.groupby("powertrain"):
            if powertrain in ("unknown", "other"):
                continue
            audit["eligible_powertrains"] += 1
            fine_training, _, _ = _supported_histogram(finer.loc[~finer["holdout"]])
            result = _firmly_improves(fine_training, parent_training, finer.loc[finer["holdout"]])
            if result is None:
                continue
            audit["holdout_comparisons"][f"{segment}/{powertrain}"] = result
            if result["improves"]:
                fine, kept, effective = _supported_histogram(finer)
                if fine.any():
                    rows.extend(_output_rows(segment, powertrain, fine, kept, effective))
                    audit["emitted_powertrains"] += 1
                    finer_weight += kept["A_GEW"].sum()
    if not rows:
        raise ValueError(f"{mid_path}: no supported segment-level power distribution")
    audit["segment_histogram_weight_coverage"] = parent_weight / audit["eligible_weight"]
    audit["segment_powertrain_histogram_weight_coverage"] = finer_weight / audit["eligible_weight"]
    return pd.DataFrame(rows), audit


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=_DEFAULT_MID_PATH,
                        help="Path to MiD2023_Autos.csv or its directory (default: %(default)s).")
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data",
                        help="Data root for local aggregate outputs (default: %(default)s).")
    args = parser.parse_args()
    source = args.mid_path.resolve()
    if source.is_dir():
        source /= SOURCE_NAME
    if not source.is_file():
        raise FileNotFoundError(f"MiD Autos CSV not found: {source}")
    digest = sha256()
    with source.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    logger.info("[build_mid_power] %s from %s (SHA-256 %s)", SOURCE_RELEASE, source, digest.hexdigest())
    histogram, audit = build(source)
    audit.update(schema=POWER_TARGETS_SCHEMA, source=source.name, release=SOURCE_RELEASE,
                 source_sha256=digest.hexdigest(), weight="A_GEW", bin_edges_kw=POWER_BIN_EDGES_KW,
                 minimum_cell_weight=MIN_CELL_WEIGHT, minimum_households=MIN_HOUSEHOLDS,
                 kw_per_metric_hp=KW_PER_METRIC_HP, max_rounding_difference_kw=MAX_ROUNDING_DIFFERENCE_KW,
                 holdout_seed=HOLDOUT_SEED, holdout_fraction=0.2, bootstrap_replicates=BOOTSTRAP_REPLICATES)
    output = args.data_path / POWER_TARGETS_RELATIVE_PATH
    output.parent.mkdir(parents=True, exist_ok=True)
    audit_path = output.with_suffix(".audit.json")
    with TemporaryDirectory(dir=output.parent) as temp:
        temp_csv = Path(temp) / output.name
        temp_audit = Path(temp) / audit_path.name
        with temp_csv.open("w", encoding="utf-8", newline="") as handle:
            handle.write(f"# {POWER_TARGETS_SCHEMA}\n# {SOURCE_RELEASE}, {source.name}, A_GEW-weighted.\n"
                         f"# Source SHA-256 {digest.hexdigest()}\n# Shares are conditional on supported bins.\n")
            histogram.to_csv(handle, index=False, float_format="%.12g", lineterminator="\n")
        audit["target_sha256"] = sha256(temp_csv.read_bytes()).hexdigest()
        temp_audit.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temp_audit.replace(audit_path)
        temp_csv.replace(output)
    logger.info("[build_mid_power] retained power for %d/%d vehicles (%.1f%%); released %d segment "
                "and %d segment/powertrain targets in %s",
                audit["eligible_vehicles"], audit["rows"], 100 * audit["eligible_vehicles"] / audit["rows"],
                audit["emitted_segments"], audit["emitted_powertrains"], output)


if __name__ == "__main__":
    main()
