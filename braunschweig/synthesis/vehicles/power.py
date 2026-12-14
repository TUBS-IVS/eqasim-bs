"""MiD 2023 power targets for the "fleet_power_conditioning_enabled" option."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

POWER_TARGETS_RELATIVE_PATH = Path("braunschweig/kba/derived/mid2023_power.csv")
REGIONAL_POWER_FILE = "mid2023_regional_power.csv"
REGIONAL_THRESHOLD_KW = 100  # Published A7.2 boundary inside the national 95–130 kW bin.
POWER_BIN_EDGES_KW = (15, 65, 95, 130, 180, 600)
POWER_TARGETS_SCHEMA = "mid2023-power-v1"
KW_PER_METRIC_HP = 0.73549875
PLUG_IN_POWER_FILE = "plug_in_power_examples.csv"
PLUG_IN_SUPPLEMENT = "plug_in_power_supplement.csv"
PLUG_IN_BASIS = {"bev": "rated", "phev": "combustion"}
ELECTRIFIED_BASIS = {**PLUG_IN_BASIS, "hybrid": "catalogue"}
logger = logging.getLogger(__name__)


def attach_plug_in_power(cars: pd.DataFrame, path: Path, *, distinguish_hybrids=False,
                         supplement: Path | None = None, adac=None) -> pd.DataFrame:
    """Add documented BEV maximum or hybrid system power only to matching catalogue variants."""
    basis = ELECTRIFIED_BASIS if distinguish_hybrids else PLUG_IN_BASIS
    keys = ["hsn", "tsn", "powertrain", "engine_power_kw"]
    paths = [path] if supplement is None else [path, supplement]
    parts = [pd.read_csv(p, comment="#", dtype={"hsn": str, "tsn": str},
                         usecols=keys + ["peak_power_kw", "source_url"]) for p in paths]
    examples = pd.concat(parts, ignore_index=True)
    kw = examples[["engine_power_kw", "peak_power_kw"]].to_numpy(dtype=float)
    if (any(part.empty for part in parts) or examples.isna().any().any() or examples.duplicated(keys).any()
            or not examples.hsn.str.fullmatch(r"[0-9]{4}").all()
            or not examples.tsn.str.fullmatch(r"[A-Z0-9]{3}").all()
            or not examples.powertrain.isin(basis).all()
            or not examples.source_url.str.fullmatch(r"https://\S+").all()
            or not np.isfinite(kw).all() or (kw[:, 0] <= 0).any() or (kw[:, 1] < kw[:, 0]).any()):
        raise ValueError(f"Invalid or ambiguous plug-in power reference in {paths}")

    # Keep index, vehicle order and repeated occurrences of the same type key.
    eligible = cars.powertrain.isin(basis) & cars.hsn_tsn_match_tier.eq("exact")
    selected = cars.loc[eligible, keys]
    matched = examples.set_index(keys).reindex(pd.MultiIndex.from_frame(selected))
    if adac is not None:
        adac.apply_maxima(matched, cars.loc[eligible, keys + ["age_band"]])
    result = cars.assign(peak_power_kw=np.nan, peak_power_source="", engine_power_basis="")
    result.loc[eligible, "peak_power_kw"] = matched.peak_power_kw.to_numpy(dtype=float)
    result.loc[eligible, "peak_power_source"] = matched.source_url.fillna("").to_numpy()
    covered = result.peak_power_kw.notna()
    if distinguish_hybrids:
        # A catalogue rating alone does not establish a system maximum, even
        # when both values happen to be equal for a documented vehicle.
        result["engine_power_basis"] = cars.powertrain.map(basis).fillna("")
        result.loc[covered & cars.powertrain.eq("hybrid"), "engine_power_basis"] = "combustion"
    else:
        result.loc[covered, "engine_power_basis"] = result.loc[covered, "powertrain"].map(PLUG_IN_BASIS)
    for drive in basis:
        mask = cars.powertrain.eq(drive)
        n = int(mask.sum())
        if n:
            known = result.loc[mask & covered, "peak_power_kw"]
            log = logger.warning if len(known) < n / 2 else logger.info
            log("[fleet_power] %s covered=%d/%d exact=%d unknown=%d peak_ge100=%d/%d",
                drive, len(known), n, (mask & eligible).sum(), n - len(known),
                known.ge(REGIONAL_THRESHOLD_KW).sum(), len(known))
    return result


def power_bin(power_kw: np.ndarray) -> np.ndarray:
    """Return left-closed bin indices, including 600 kW in the final bin."""
    return np.searchsorted(POWER_BIN_EDGES_KW[1:-1], power_kw, side="right")


def _regional_rates(path: Path) -> dict[str, tuple[float, float]]:
    """Return regional and national A7.2 shares among valid power responses."""
    columns = ["powertrain", "regional_ge100_pct", "regional_valid_pct",
               "national_ge100_pct", "national_valid_pct"]
    table = pd.read_csv(path, comment="#", usecols=columns).set_index("powertrain", verify_integrity=True)
    if set(table.index) != {"petrol", "diesel", "bev", "phev"}:
        raise ValueError(f"{path}: expected A7.2 rows for petrol, diesel, bev and phev")
    rates = {}
    for drive, row in table.astype(float).iterrows():
        if not (np.isfinite(row).all()
                and 0 < row.regional_ge100_pct < row.regional_valid_pct
                and 0 < row.national_ge100_pct < row.national_valid_pct):
            raise ValueError(f"{path}: invalid A7.2 shares for {drive}")
        rates[drive] = (row.regional_ge100_pct / row.regional_valid_pct,
                        row.national_ge100_pct / row.national_valid_pct)
    return rates


@dataclass(frozen=True)
class PowerTargets:
    shares: dict[tuple[str, str], tuple[float, ...]]
    regional_rates: dict[str, tuple[float, float]] = field(default_factory=dict)
    separate_plug_in_power: bool = False
    separate_hybrid_power: bool = False

    def __post_init__(self) -> None:
        for key, shares in self.shares.items():
            if (len(shares) != len(POWER_BIN_EDGES_KW) - 1
                    or not np.isfinite(shares).all() or np.any(np.asarray(shares) < 0)
                    or not np.isclose(sum(shares), 1.0, atol=1e-8, rtol=0)):
                raise ValueError(f"Invalid MiD power shares for {key}")
        if not self.shares or any((segment, "all") not in self.shares for segment, _ in self.shares):
            raise ValueError("MiD power targets require a segment parent for each represented segment")

    @classmethod
    def from_data_path(cls, data_path: str | Path, *, regional: bool = False,
                       separate_plug_in_power: bool = False, separate_hybrid_power=False) -> PowerTargets:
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
        rates = _regional_rates(path.with_name(REGIONAL_POWER_FILE)) if regional else {}
        if separate_plug_in_power:
            for drive in PLUG_IN_BASIS:
                if drive in rates:
                    logger.info("[fleet_power] %s regional MiD reported >=100 kW %.2f%% (comparison only)",
                                drive, 100 * rates.pop(drive)[0])
        try:
            return cls(shares, rates, separate_plug_in_power, separate_hybrid_power)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc

    def weights_for(self, segment: str | None, powertrain: str, power_kw: np.ndarray,
                    viable: np.ndarray) -> VariantWeights:
        """Change the mix on shared support, keeping its total candidate mass."""
        # MiD responses do not distinguish rated, combustion and maximum system power.
        if self.separate_plug_in_power and powertrain in PLUG_IN_BASIS:
            return VariantWeights("catalogue_plug_in")
        if self.separate_hybrid_power and powertrain == "hybrid":
            return VariantWeights("catalogue_hybrid")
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
            regional_cdf, offsets = regional_proposal(
                self.regional_rates.get(powertrain), weights, power_kw, in_range & common[bins])
            return VariantWeights(source, target_coverage, candidate_coverage,
                                  uncovered_bins, np.cumsum(weights), regional_cdf, offsets)
        return fallback


def regional_proposal(rates, weights, power_kw, supported, *, factors=None):
    """Construct a paired A7.2 proposal restricted to the common support."""
    if rates is None:
        return None, None
    high = power_kw >= REGIONAL_THRESHOLD_KW
    if not ((supported & high).any() and (supported & ~high).any()):
        return None, None
    # Subtract preceding unsupported mass to reuse the original draw.
    offsets = np.cumsum(weights * ~supported)
    offsets[~supported] = np.nan
    proposal = weights * supported
    if factors is None:
        regional, national = rates
        proposal[high] *= (regional / (1 - regional)) / (national / (1 - national))
    else:
        # A family with a fitted regional margin already includes the shift.
        proposal[~high] *= factors[0]
        proposal[high] *= factors[1]
    proposal *= weights[supported].sum() / proposal.sum()
    return np.cumsum(proposal), offsets


@dataclass(frozen=True)
class VariantWeights:
    source: str
    target_coverage: float | None = None
    candidate_coverage: float | None = None
    uncovered_bins: tuple[int, ...] = ()
    cumulative_weights: np.ndarray | None = None
    regional_cdf: np.ndarray | None = None
    regional_offsets: np.ndarray | None = None


def vehicle_power_rng(random_seed: int, household_id: object, vehicle_id: object) -> np.random.Generator:
    """Hash length-prefixed UTF-8 fields with SHA-256 for a per-vehicle stream."""
    digest = sha256()
    for field in (random_seed, POWER_TARGETS_SCHEMA, "engine-variant", household_id, vehicle_id):
        encoded = str(field).encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
    return np.random.default_rng(int.from_bytes(digest.digest()[:16], "big"))
