"""MiD 2023 power targets for the "fleet_power_conditioning_enabled" option."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

POWER_TARGETS_RELATIVE_PATH = Path("braunschweig/kba/derived/mid2023_power.csv")
POWER_BIN_EDGES_KW = (15, 65, 95, 130, 180, 600)
POWER_TARGETS_SCHEMA = "mid2023-power-v1"
KW_PER_METRIC_HP = 0.73549875


def power_bin(power_kw: np.ndarray) -> np.ndarray:
    """Return left-closed bin indices, including 600 kW in the final bin."""
    return np.searchsorted(POWER_BIN_EDGES_KW[1:-1], power_kw, side="right")


@dataclass(frozen=True)
class PowerTargets:
    shares: dict[tuple[str, str], tuple[float, ...]]

    def __post_init__(self) -> None:
        for key, shares in self.shares.items():
            if (len(shares) != len(POWER_BIN_EDGES_KW) - 1
                    or not np.isfinite(shares).all() or np.any(np.asarray(shares) < 0)
                    or not np.isclose(sum(shares), 1.0, atol=1e-8, rtol=0)):
                raise ValueError(f"Invalid MiD power shares for {key}")
        if not self.shares or any((segment, "all") not in self.shares for segment, _ in self.shares):
            raise ValueError("MiD power targets require a segment parent for each represented segment")

    @classmethod
    def from_data_path(cls, data_path: str | Path) -> PowerTargets:
        path = Path(data_path) / POWER_TARGETS_RELATIVE_PATH
        if not path.is_file():
            raise FileNotFoundError(f"MiD power targets missing: {path}. Run scripts/build_mid_power.py.")
        with path.open(encoding="utf-8") as source:
            if source.readline().strip() != f"# {POWER_TARGETS_SCHEMA}":
                raise ValueError(f"{path}: expected power target schema {POWER_TARGETS_SCHEMA}")
        columns = ["segment", "powertrain", "bin_lower_kw", "bin_upper_kw", "share"]
        table = pd.read_csv(path, comment="#", usecols=columns)
        valid_edges = dict(zip(POWER_BIN_EDGES_KW[:-1], POWER_BIN_EDGES_KW[1:]))
        if (table.isna().any().any()
                or not table["bin_lower_kw"].map(valid_edges).eq(table["bin_upper_kw"]).all()
                or not table["share"].gt(0).all()
                or table.duplicated(columns[:3]).any()):
            raise ValueError(f"{path}: invalid or duplicate power bin")
        shares = {
            key: tuple(group.set_index("bin_lower_kw")["share"].reindex(valid_edges, fill_value=0))
            for key, group in table.groupby(["segment", "powertrain"])
        }
        try:
            return cls(shares)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc

    def weights_for(self, segment: str | None, powertrain: str, power_kw: np.ndarray,
                    viable: np.ndarray) -> VariantWeights:
        """Change the mix on shared support, keeping its total candidate mass."""
        bins = power_bin(power_kw)
        in_range = viable & (power_kw >= POWER_BIN_EDGES_KW[0]) & (power_kw <= POWER_BIN_EDGES_KW[-1])
        count = np.bincount(bins[in_range], minlength=len(POWER_BIN_EDGES_KW) - 1)
        candidate_mass = count / viable.sum()
        fallback = VariantWeights("legacy_no_target")
        for group, source in ((powertrain, "mid_segment_powertrain"), ("all", "mid_segment")):
            shares = self.shares.get((segment, group))
            if shares is None:
                continue
            target_mass = np.asarray(shares)
            common = (target_mass > 0) & (count > 0)
            uncovered_bins = tuple(np.flatnonzero((target_mass > 0) & (count == 0)))
            target_coverage = float(target_mass[common].sum())
            candidate_coverage = float(candidate_mass[common].sum())
            fallback = VariantWeights("legacy_no_informative_overlap", target_coverage,
                                      candidate_coverage, uncovered_bins)
            if common.sum() < 2:
                continue
            ratio = target_mass[common] / candidate_mass[common] * candidate_coverage / target_coverage
            if np.allclose(ratio, 1.0):
                continue
            multipliers = np.ones(len(count))
            multipliers[common] = ratio
            weights = viable.astype(float)
            weights[in_range] *= multipliers[bins[in_range]]
            return VariantWeights(source, target_coverage, candidate_coverage,
                                  uncovered_bins, np.cumsum(weights))
        return fallback


@dataclass(frozen=True)
class VariantWeights:
    source: str
    target_coverage: float | None = None
    candidate_coverage: float | None = None
    uncovered_bins: tuple[int, ...] = ()
    cumulative_weights: np.ndarray | None = None


def vehicle_power_rng(random_seed: int, household_id: object, vehicle_id: object) -> np.random.Generator:
    """Hash length-prefixed UTF-8 fields with SHA-256 for a per-vehicle stream."""
    digest = sha256()
    for field in (random_seed, POWER_TARGETS_SCHEMA, "engine-variant", household_id, vehicle_id):
        encoded = str(field).encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
    return np.random.default_rng(int.from_bytes(digest.digest()[:16], "big"))
