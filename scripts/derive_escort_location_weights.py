"""Derive escort destination-type weights from SrV 2023 BS+RGB (issue #201).

SrV 2023 asks escort trips (V_ZWECK == 12, "Bringen oder Holen von Personen")
directly where the person was brought / picked up (V_ZWECK_BHOL). This script
computes the GEWICHT_W_ZENSUS-weighted share per candidate category and writes the
pinned reference CSV consumed as the default for the ``escort_locations_*``
config keys.

Usage:
    python scripts/derive_escort_location_weights.py [--wege <path>] [--out <path>]

Input : eqasim-data/data/braunschweig/srv/srv2023_raw/SrV2023_Wege.csv
        (cp1252 encoded, GEWICHT_W_ZENSUS uses a decimal comma)
Output: eqasim-data/data/braunschweig/srv/srv2023_escort_destination_types.csv
        srv2023_escort_school_level_shares.csv beside it (issue #748): the split of the
        edu_school legs between primary and other schools, which the education escort
        candidates of braunschweig.synthesis.locations.secondary_candidates read

Category mapping (SrV2023_Datenkodierung_SciUse.xlsx, variable V_ZWECK_BHOL):
    edu_kindergarten  3 (Kinderkrippe/-garten)
    edu_school        4 (Grundschule), 5 (weiterfuehrende Schule), 7 (andere Bildung)
    edu_university    6 (Berufs-/Fach-/Hochschule)
    shop              8 (Einkauf taeglich), 9 (sonstiger Einkauf)
    leisure           13 (Kultur), 14 (Gaststaette), 16 (Erholung im Freien),
                      17 (Sportstaette), 18 (andere Freizeit)
    residential       15 (privater Besuch, fremde Wohnung)
    other             1 (Arbeitsplatz), 2 (anderer Dienstort), 10 (Behoerde/Arzt),
                      11 (Dienstleistung), 70 (Sonstiges)

ASSUMPTION (documented, spec 2026-07-24-escort-purpose-design.md §2.2): work-type
destinations (codes 1, 2) fold into "other" because work facilities are not part
of the secondary candidate universe. Codes -8/-10 are "nicht erhoben"/"unplausibel"
and count as invalid (coverage is reported, ~98.8 % weighted on the real data).
Cross-check: the French eqasim-france #495 aggregate (education 60 / leisure 13 /
home 12 / rest 14 / shop 1) is closely consistent; it is NOT used as input.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WEGE_PATH = REPO / "eqasim-data" / "data" / "braunschweig" / "srv" / "srv2023_raw" / "SrV2023_Wege.csv"
DEFAULT_OUTPUT_PATH = REPO / "eqasim-data" / "data" / "braunschweig" / "srv" / "srv2023_escort_destination_types.csv"

ESCORT_V_ZWECK = 12

# Trip weight: the Zensus-2022 expansion weight, which ADR-0055 prescribes for every SrV
# aggregate across the BS+RGB strata (the stratum-internal GEWICHT_W must not be used).
WEIGHT_COLUMN = "GEWICHT_W_ZENSUS"

BHOL_CATEGORY = {
    3: "edu_kindergarten",
    4: "edu_school", 5: "edu_school", 7: "edu_school",
    6: "edu_university",
    8: "shop", 9: "shop",
    13: "leisure", 14: "leisure", 16: "leisure", 17: "leisure", 18: "leisure",
    15: "residential",
    1: "other", 2: "other", 10: "other", 11: "other", 70: "other",
}

CATEGORY_ORDER = (
    "edu_kindergarten", "edu_school", "edu_university",
    "other", "leisure", "residential", "shop",
)

# Split of the edu_school legs (BHOL 4, 5, 7) into the two school groups the education escort
# candidates weight separately (issue #748): SrV separates the Grundschule from the other schools.
# Each group names the school levels of braunschweig/data/schools/typing.py (SCHOOL_LEVELS) it
# covers; tests/test_derive_escort_location_weights.py checks that the groups partition those
# levels and that their codes are exactly the edu_school codes of BHOL_CATEGORY.
# ASSUMPTION: code 7 (andere Bildung) goes with the other schools, and the vocational schools
# (level bbs) are "other" schools, while code 6 (Berufs-/Fach-/Hochschule) stays edu_university.
SCHOOL_GROUP_BY_BHOL = {4: "primary", 5: "other", 7: "other"}
SCHOOL_GROUP_LEVELS = {
    "primary": ("grundschule",),
    "other": ("sekundar_1", "oberstufe", "bbs"),
}
SCHOOL_GROUP_ORDER = ("primary", "other")
SCHOOL_LEVEL_SHARES_FILENAME = "srv2023_escort_school_level_shares.csv"

# E_ZWECK_OBHOL is SrV's own derived purpose with Bringen/Holen split out; on
# valid escort legs it must (almost) always equal V_ZWECK_BHOL. Below this
# share the two derivations disagree and the mapping must be re-checked.
OBHOL_CONSISTENCY_WARN_SHARE = 0.99


DEFAULT_DISTANCE_FACTOR_MIN_OBS = 30

# W12 length bands (km upper edges) used for the SrV-vs-MiD coherence gate.
COHERENCE_BAND_EDGES = [0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, float("inf")]


def weighted_median(values, weights) -> float:
    """Cumulative-weight median: smallest value whose cumulative weight reaches
    half the total. Raises on empty input or non-positive total weight."""
    v = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    if len(v) == 0 or float(w.sum()) <= 0.0:
        raise ValueError("weighted_median: empty input or non-positive total weight.")
    order = np.argsort(v)
    v, w = v[order], w[order]
    cum = np.cumsum(w)
    return float(v[int(np.searchsorted(cum, 0.5 * cum[-1]))])


def derive_distance_factors(df: pd.DataFrame,
                            min_obs: int = DEFAULT_DISTANCE_FACTOR_MIN_OBS
                            ) -> tuple[pd.DataFrame, dict]:
    """Per-BHOL-category escort length factors from SrV GIS route lengths.

    Length source: ``GIS_LAENGE_GUELTIG`` -- SrV's valid-only COPY of the GIS route
    length in km (sentinel -7 where invalid; verified on the raw file 2026-08-11).
    Validity is therefore ``value > 0``, NOT a 0/1 flag. factor =
    weighted_median(length | category) / weighted_median(length | all escort legs),
    GEWICHT_W_ZENSUS-weighted, restricted to V_ZWECK == 12 legs with a valid BHOL
    destination. Categories with 0 < n < ``min_obs`` unweighted legs get
    factor_applied = 1.0 (documented neutralization, logged by the runtime);
    categories with n == 0 are reported SEPARATELY (``absent_categories`` -- on real
    data an absent category is a data problem worth its own loud signal). Fails
    early on < 50% GIS coverage or an implausible unit scale (overall median
    outside 0.1..100 km). Rows come out in CATEGORY_ORDER so the pinned CSV column
    can be copied straight into DEFAULT_ESCORT_DISTANCE_FACTORS.

    The table also carries ``gis_coverage_weighted`` (inserted right after
    ``n_legs_unweighted``): per category, weight(legs of that category with a
    valid GIS length) / weight(legs of that category with a valid BHOL
    destination, regardless of GIS length) -- how much of THAT category's valid
    destinations the GIS-length subsample actually covers. Summed over every
    category the numerators/denominators recover the same overall ratio as the
    scalar ``gis_coverage_weighted`` returned in ``stats`` (every valid-BHOL leg
    maps to exactly one category; ``BHOL_CATEGORY`` is exhaustive by
    construction, see ``test_category_map_covers_all_bhol_codes``). Categories
    with n == 0 in the GIS-valid subset (``sub``) land in ``absent_categories``,
    regardless of whether they hold any valid-BHOL legs at all: a category
    with NO valid-BHOL legs either (denominator 0 too) reports NaN, while a
    category with valid-BHOL legs but zero GIS-valid ones carries
    ``gis_coverage_weighted = 0.0`` (not NaN) -- a distinct, informative
    signal from a truly absent category rather than a silent drop.
    """
    escort = df[df["V_ZWECK"] == ESCORT_V_ZWECK].copy()
    if len(escort) == 0:
        raise ValueError("[derive_distance_factors] no V_ZWECK == 12 legs found.")
    length_km = pd.to_numeric(escort["GIS_LAENGE_GUELTIG"], errors="coerce")
    valid_dest = escort["V_ZWECK_BHOL"] >= 1
    gis_ok = length_km.notna() & (length_km > 0)
    sub = escort[valid_dest & gis_ok].copy()
    sub["length_km"] = length_km[valid_dest & gis_ok]

    weight_all = escort.loc[valid_dest, WEIGHT_COLUMN].astype(float).sum()
    coverage = float(sub[WEIGHT_COLUMN].astype(float).sum() / weight_all) if weight_all else 0.0
    if coverage < 0.5:
        raise ValueError(
            f"[derive_distance_factors] GIS length coverage {coverage:.1%} < 50% of "
            "escort legs; refusing to derive factors from a minority subsample."
        )

    overall_median = weighted_median(sub["length_km"], sub[WEIGHT_COLUMN])
    if not (0.1 <= overall_median <= 100.0):
        raise ValueError(
            f"[derive_distance_factors] implausible overall median {overall_median} "
            "for km-scaled GIS_LAENGE_GUELTIG; check the unit of the input column."
        )

    unmapped = sorted(set(sub["V_ZWECK_BHOL"].astype(int)) - set(BHOL_CATEGORY))
    if unmapped:
        raise ValueError(
            f"[derive_distance_factors] unmapped V_ZWECK_BHOL code(s) "
            f"{unmapped}; extend BHOL_CATEGORY explicitly (no silent bucket)."
        )
    sub["category"] = sub["V_ZWECK_BHOL"].astype(int).map(BHOL_CATEGORY)

    # Denominator universe for gis_coverage_weighted below: every valid-BHOL leg
    # regardless of GIS length validity -- a superset of "sub" (which additionally
    # requires gis_ok). Checked for unmapped codes independently of the check
    # above: a leg can be valid-BHOL without being GIS-valid, so this row set is
    # not guaranteed to carry the same codes as sub's, and a silently unmapped
    # code here would silently drop weight from the per-category denominator
    # instead of raising (CLAUDE.md: no silent bucket).
    dest_only = escort[valid_dest].copy()
    unmapped_dest = sorted(set(dest_only["V_ZWECK_BHOL"].astype(int)) - set(BHOL_CATEGORY))
    if unmapped_dest:
        raise ValueError(
            f"[derive_distance_factors] unmapped V_ZWECK_BHOL code(s) "
            f"{unmapped_dest}; extend BHOL_CATEGORY explicitly (no silent bucket)."
        )
    dest_only["category"] = dest_only["V_ZWECK_BHOL"].astype(int).map(BHOL_CATEGORY)
    dest_only[WEIGHT_COLUMN] = dest_only[WEIGHT_COLUMN].astype(float)
    denom_weight_by_category = dest_only.groupby("category")[WEIGHT_COLUMN].sum()

    rows, neutralized, absent = [], [], []
    for category in CATEGORY_ORDER:
        cat = sub[sub["category"] == category]
        n = int(len(cat))
        denom_weight = float(denom_weight_by_category.get(category, 0.0))
        numer_weight = float(cat[WEIGHT_COLUMN].astype(float).sum())
        gis_coverage = (numer_weight / denom_weight) if denom_weight > 0.0 else float("nan")
        if n == 0:
            median_km, factor = float("nan"), float("nan")
            applied = 1.0
            absent.append(category)
        else:
            median_km = weighted_median(cat["length_km"], cat[WEIGHT_COLUMN])
            factor = median_km / overall_median
            applied = factor if n >= min_obs else 1.0
            if n < min_obs:
                neutralized.append(category)
        rows.append({
            "category": category,
            "n_legs_unweighted": n,
            "gis_coverage_weighted": round(gis_coverage, 4) if denom_weight > 0.0 else gis_coverage,
            "weighted_median_km": round(median_km, 4) if n else median_km,
            "factor": round(factor, 4) if n else factor,
            "factor_applied": round(applied, 4),
        })
    table = pd.DataFrame(rows,
        columns=["category", "n_legs_unweighted", "gis_coverage_weighted",
                 "weighted_median_km", "factor", "factor_applied"])
    stats = {
        "gis_coverage_weighted": coverage,
        "overall_weighted_median_km": overall_median,
        "n_valid": int(len(sub)),
        "min_obs": int(min_obs),
        "neutralized_categories": neutralized,
        "absent_categories": absent,
    }
    return table, stats


def _sniff_separator(path) -> str:
    with open(path, "r", encoding="cp1252") as handle:
        first = handle.readline()
    return ";" if first.count(";") > first.count(",") else ","


def compute_length_coherence(df_srv: pd.DataFrame, mid_wege_path,
                             l1_threshold_pp: float = 25.0,
                             ratio_low: float = 0.67,
                             ratio_high: float = 1.5) -> dict:
    """Coherence gate (spec section 3): do SrV GIS lengths and MiD reported lengths
    scale similarly for the ACTIVE escort side? Compares SrV V_ZWECK == 12
    (GIS_LAENGE_GUELTIG > 0 as the valid-only km length, GEWICHT_W_ZENSUS) against MiD
    W_ZWECK == 6 (wegkm_imp, W_GEW) on the nine W12 bands + overall weighted
    medians. Zero-length legs are excluded on both sides (symmetric validity:
    ``> 0``, not ``>= 0``) so a leg reported as zero distance on one survey but
    missing on the other cannot skew the band comparison. Thresholds are
    ASSUMPTIONS (documented, configurable); PASS enables the SrV factors, FAIL
    pivots to the A1 layer aliases.
    """
    srv = df_srv[df_srv["V_ZWECK"] == ESCORT_V_ZWECK].copy()
    srv["length_km"] = pd.to_numeric(srv["GIS_LAENGE_GUELTIG"], errors="coerce")
    srv = srv[srv["length_km"].notna() & (srv["length_km"] > 0)]
    mid = pd.read_csv(mid_wege_path, sep=_sniff_separator(mid_wege_path),
                      usecols=["W_ZWECK", "W_GEW", "wegkm_imp"], low_memory=False)
    for column in ("W_ZWECK", "W_GEW", "wegkm_imp"):
        mid[column] = pd.to_numeric(mid[column], errors="coerce")
    mid = mid[(mid["W_ZWECK"] == 6) & mid["wegkm_imp"].notna()
              & (mid["wegkm_imp"] > 0) & (mid["wegkm_imp"] < 1000.0)]

    def band_shares(values, weights):
        bins = pd.cut(np.asarray(values, dtype=float), COHERENCE_BAND_EDGES, right=False)
        share = pd.DataFrame({"b": bins, "w": np.asarray(weights, dtype=float)}) \
            .groupby("b", observed=False)["w"].sum()
        return (share / share.sum()).to_numpy()

    srv_shares = band_shares(srv["length_km"], srv[WEIGHT_COLUMN])
    mid_shares = band_shares(mid["wegkm_imp"], mid["W_GEW"])
    band_l1_pp = float(np.abs(srv_shares - mid_shares).sum() * 100.0)
    srv_median = weighted_median(srv["length_km"], srv[WEIGHT_COLUMN])
    mid_median = weighted_median(mid["wegkm_imp"], mid["W_GEW"])
    median_ratio = srv_median / mid_median
    return {
        "band_l1_pp": band_l1_pp,
        "median_ratio": median_ratio,
        "srv_median_km": srv_median,
        "mid_median_km": mid_median,
        "passed": bool(band_l1_pp <= l1_threshold_pp
                       and ratio_low <= median_ratio <= ratio_high),
    }


def derive_weights(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Weighted escort destination-category shares + coverage stats.

    Parameters
    ----------
    df:
        SrV Wege frame with numeric columns V_ZWECK, V_ZWECK_BHOL,
        E_ZWECK_OBHOL and float GEWICHT_W_ZENSUS (decimal point, already parsed).

    Returns
    -------
    (table, stats):
        table: DataFrame [category, weight_share, n_legs_unweighted] in
        CATEGORY_ORDER, weight_share summing to 1.0 over valid legs.
        stats: dict with n_escort_legs, n_valid, coverage_weighted,
        obhol_consistency_share.
    """
    escort = df[df["V_ZWECK"] == ESCORT_V_ZWECK].copy()
    n_escort_legs = len(escort)
    if n_escort_legs == 0:
        raise ValueError(
            "[derive_escort_location_weights] no V_ZWECK == 12 legs found; "
            "wrong input file or broken V_ZWECK parsing."
        )

    weight = escort[WEIGHT_COLUMN].astype(float)
    valid = escort["V_ZWECK_BHOL"] >= 1
    coverage_weighted = float(weight[valid].sum() / weight.sum())

    sub = escort[valid].copy()
    unmapped = sorted(set(sub["V_ZWECK_BHOL"].astype(int)) - set(BHOL_CATEGORY))
    if unmapped:
        raise ValueError(
            f"[derive_escort_location_weights] unmapped V_ZWECK_BHOL code(s) "
            f"{unmapped}; extend BHOL_CATEGORY explicitly (no silent bucket)."
        )
    sub["category"] = sub["V_ZWECK_BHOL"].astype(int).map(BHOL_CATEGORY)

    obhol_match = (sub["E_ZWECK_OBHOL"].astype(int) == sub["V_ZWECK_BHOL"].astype(int))
    obhol_consistency_share = float(obhol_match.mean()) if len(sub) else float("nan")
    if obhol_consistency_share < OBHOL_CONSISTENCY_WARN_SHARE:
        logger.warning(
            "[derive_escort_location_weights] E_ZWECK_OBHOL agrees with "
            "V_ZWECK_BHOL on only %.1f%% of valid escort legs (expected >= %.0f%%); "
            "re-check the category mapping against the codebook.",
            100.0 * obhol_consistency_share, 100.0 * OBHOL_CONSISTENCY_WARN_SHARE,
        )

    w_total = float(sub[WEIGHT_COLUMN].astype(float).sum())
    if not len(sub) or w_total <= 0.0:
        raise ValueError(
            "[derive_escort_location_weights] no escort legs with a valid "
            "V_ZWECK_BHOL remain (or their GEWICHT_W_ZENSUS sums to zero); cannot "
            "derive destination-type shares from zero valid observations."
        )
    rows = []
    for category in CATEGORY_ORDER:
        mask = sub["category"] == category
        rows.append({
            "category": category,
            "weight_share": float(sub.loc[mask, WEIGHT_COLUMN].astype(float).sum() / w_total),
            "n_legs_unweighted": int(mask.sum()),
        })
    table = pd.DataFrame(rows, columns=["category", "weight_share", "n_legs_unweighted"])

    stats = {
        "n_escort_legs": n_escort_legs,
        "n_valid": int(valid.sum()),
        "coverage_weighted": coverage_weighted,
        "obhol_consistency_share": obhol_consistency_share,
    }
    return table, stats


def derive_school_level_shares(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Weighted split of the edu_school escort legs between primary and other schools (#748).

    The legs are exactly the ``edu_school`` legs of :func:`derive_weights`: V_ZWECK == 12 with
    V_ZWECK_BHOL 4, 5 or 7, weighted by GEWICHT_W_ZENSUS. ``weight_share`` is a group's weight over
    the weight of all those legs, so the two shares sum to 1. Without any school leg (or with a
    zero weight total) both shares are NaN and a WARNING is logged, as for an absent category of
    :func:`derive_distance_factors`; the stage that reads the table raises on a non-finite share.

    Returns
    -------
    (table, stats):
        table: DataFrame [school_group, srv_bhol_codes, school_levels, weight_share,
        n_legs_unweighted] in SCHOOL_GROUP_ORDER; the codes and levels are ";"-joined.
        stats: dict with n_school_legs and weight_total.
    """
    escort = df[df["V_ZWECK"] == ESCORT_V_ZWECK]
    school = escort[escort["V_ZWECK_BHOL"].isin(SCHOOL_GROUP_BY_BHOL)].copy()
    school["school_group"] = school["V_ZWECK_BHOL"].astype(int).map(SCHOOL_GROUP_BY_BHOL)
    weight = school[WEIGHT_COLUMN].astype(float)
    w_total = float(weight.sum())
    if not len(school) or w_total <= 0.0:
        logger.warning(
            "[derive_escort_location_weights] no escort leg to a school (V_ZWECK_BHOL 4, 5, 7) "
            "with a positive weight: the school-level shares are NaN.")
    rows = []
    for group in SCHOOL_GROUP_ORDER:
        mask = school["school_group"] == group
        rows.append({
            "school_group": group,
            "srv_bhol_codes": ";".join(
                str(code) for code, name in sorted(SCHOOL_GROUP_BY_BHOL.items()) if name == group),
            "school_levels": ";".join(SCHOOL_GROUP_LEVELS[group]),
            "weight_share": float(weight[mask].sum() / w_total) if w_total > 0.0 else float("nan"),
            "n_legs_unweighted": int(mask.sum()),
        })
    table = pd.DataFrame(rows, columns=["school_group", "srv_bhol_codes", "school_levels",
                                        "weight_share", "n_legs_unweighted"])
    return table, {"n_school_legs": int(len(school)), "weight_total": w_total}


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wege",
        type=Path,
        default=DEFAULT_WEGE_PATH,
        help=f"Path to SrV2023_Wege.csv input (default: {DEFAULT_WEGE_PATH})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help=f"Path to output CSV (default: {DEFAULT_OUTPUT_PATH})",
    )
    parser.add_argument("--mid-wege-path", type=Path,
        default=REPO / "eqasim-data" / "data" / "braunschweig" / "popsim"
                / "mid2023_raw" / "MiD2023_Wege.csv",
        help="MiD Wege CSV for the SrV-vs-MiD length coherence gate.")
    parser.add_argument("--distance-factors-output", type=Path,
        default=REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
                / "srv2023_escort_distance_factors.csv")
    parser.add_argument("--school-level-shares-output", type=Path, default=None,
        help=f"Output of the primary/other school split (default: {SCHOOL_LEVEL_SHARES_FILENAME} "
             "in the folder of --out).")
    parser.add_argument("--distance-factor-min-obs", type=int,
        default=DEFAULT_DISTANCE_FACTOR_MIN_OBS)
    parser.add_argument("--coherence-l1-threshold-pp", type=float, default=25.0,
        help="Gate ASSUMPTION threshold: max W12-band L1 (pp).")
    parser.add_argument("--coherence-ratio-low", type=float, default=0.67)
    parser.add_argument("--coherence-ratio-high", type=float, default=1.5)
    args = parser.parse_args(argv)

    if not args.wege.exists():
        raise FileNotFoundError(
            f"[derive_escort_location_weights] input not found: {args.wege} "
            "(local-only SrV raw data; see eqasim-data README)."
        )
    df = pd.read_csv(
        args.wege, sep=None, engine="python", encoding="cp1252",
        usecols=["V_ZWECK", "V_ZWECK_BHOL", "E_ZWECK_OBHOL", WEIGHT_COLUMN,
                 "GIS_LAENGE_GUELTIG"],
    )
    # An expansion weight must be present for every leg (ADR-0055); a leg silently
    # dropped or zero-weighted would bias the shares, so fail early instead.
    df[WEIGHT_COLUMN] = pd.to_numeric(
        df[WEIGHT_COLUMN].astype("string").str.replace(",", ".", regex=False),
        errors="coerce")
    invalid_weight = df[WEIGHT_COLUMN].isna() | (df[WEIGHT_COLUMN] <= 0.0)
    if invalid_weight.any():
        raise ValueError(
            f"[derive_escort_location_weights] {int(invalid_weight.sum())}/{len(df)} legs "
            f"in {args.wege} have a missing or non-positive {WEIGHT_COLUMN}; every leg "
            "needs its expansion weight (ADR-0055)."
        )
    # GIS_LAENGE_GUELTIG: valid-only GIS route length in km (decimal comma) or
    # the -7 sentinel -- convert to float; derive_distance_factors treats
    # "value > 0" as valid (see its docstring).
    df["GIS_LAENGE_GUELTIG"] = pd.to_numeric(
        df["GIS_LAENGE_GUELTIG"].astype(str).str.replace(",", ".", regex=False),
        errors="coerce")
    table, stats = derive_weights(df)

    logger.info(
        "[derive_escort_location_weights] escort legs %d, valid BHOL %d, "
        "weighted coverage %.1f%%, OBHOL consistency %.1f%%",
        stats["n_escort_legs"], stats["n_valid"],
        100.0 * stats["coverage_weighted"], 100.0 * stats["obhol_consistency_share"],
    )
    for _, row in table.iterrows():
        logger.info("  %-18s %.3f (n=%d)", row["category"], row["weight_share"],
                    row["n_legs_unweighted"])

    header = (
        "# Source: SrV 2023 Braunschweig+RGB SciUse (TU Dresden), Wege table, "
        "V_ZWECK==12 legs with valid V_ZWECK_BHOL, GEWICHT_W_ZENSUS-weighted.\n"
        f"# Generated by scripts/derive_escort_location_weights.py; "
        f"coverage_weighted={stats['coverage_weighted']:.4f}, "
        f"n_valid={stats['n_valid']}/{stats['n_escort_legs']}, "
        f"obhol_consistency={stats['obhol_consistency_share']:.4f}.\n"
        "# Categories: edu_* from BHOL codes 3-7; shop 8/9; leisure 13/14/16/17/18; "
        "residential 15; other 1/2/10/11/70 (work folded into other: ASSUMPTION, "
        "no work facilities in the secondary candidate universe).\n"
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        handle.write(header)
        table.to_csv(handle, index=False)
    logger.info("[derive_escort_location_weights] wrote %s", args.out)

    school_table, school_stats = derive_school_level_shares(df)
    school_output = (args.school_level_shares_output
                     or args.out.parent / SCHOOL_LEVEL_SHARES_FILENAME)
    school_header = (
        "# Source: SrV 2023 Braunschweig+RGB SciUse (TU Dresden), Wege table, V_ZWECK==12 legs with "
        "V_ZWECK_BHOL 4, 5 or 7 (the edu_school legs of srv2023_escort_destination_types.csv), "
        "GEWICHT_W_ZENSUS-weighted.\n"
        f"# Generated by scripts/derive_escort_location_weights.py; "
        f"n_school_legs={school_stats['n_school_legs']}; weight_share sums to 1 over the groups.\n"
        "# school_group primary = BHOL 4 (Grundschule); other = BHOL 5 (weiterfuehrende Schule) and "
        "7 (andere Bildung). school_levels: the school levels of braunschweig/data/schools/typing.py "
        "in the group (ASSUMPTION: andere Bildung and the vocational schools (bbs) are other schools; "
        "BHOL 6 Berufs-/Fach-/Hochschule stays edu_university). Read by "
        "braunschweig.synthesis.locations.secondary_candidates (issue #748).\n"
    )
    school_output.parent.mkdir(parents=True, exist_ok=True)
    with open(school_output, "w", encoding="utf-8", newline="") as handle:
        handle.write(school_header)
        # LF on every platform, so the file is the same bytes as git stores it.
        school_table.to_csv(handle, index=False, lineterminator="\n")
    for _, row in school_table.iterrows():
        logger.info("  school group %-8s %.3f (n=%d)", row["school_group"], row["weight_share"],
                    row["n_legs_unweighted"])
    logger.info("[derive_escort_location_weights] wrote %s", school_output)

    factors_table, factor_stats = derive_distance_factors(
        df, min_obs=args.distance_factor_min_obs)
    if not args.mid_wege_path.exists():
        raise FileNotFoundError(
            f"[derive_escort_location_weights] MiD Wege input not found: "
            f"{args.mid_wege_path} (required for the SrV-vs-MiD length "
            "coherence gate; see compute_length_coherence)."
        )
    gate = compute_length_coherence(
        df, args.mid_wege_path,
        l1_threshold_pp=args.coherence_l1_threshold_pp,
        ratio_low=args.coherence_ratio_low,
        ratio_high=args.coherence_ratio_high)
    gate_line = ("PASS" if gate["passed"] else "FAIL")
    factors_header = (
        "# Source: SrV 2023 Braunschweig+RGB SciUse (TU Dresden), Wege table, V_ZWECK==12,\n"
        "# length = GIS_LAENGE_GUELTIG (valid-only GIS route length, km; -7 sentinel = invalid;\n"
        "# validity = value > 0), GEWICHT_W_ZENSUS-weighted.\n"
        f"# factor = category weighted median / overall weighted median "
        f"({factor_stats['overall_weighted_median_km']:.3f} km); "
        f"gis_coverage_weighted={factor_stats['gis_coverage_weighted']:.4f}; "
        f"n_valid={factor_stats['n_valid']}.\n"
        f"# min_obs={factor_stats['min_obs']}: thin categories get factor_applied=1.0 "
        f"(neutralized: {', '.join(factor_stats['neutralized_categories']) or 'none'}; "
        f"absent: {', '.join(factor_stats['absent_categories']) or 'none'}).\n"
        f"# Coherence gate vs MiD W_ZWECK==6 wegkm_imp (ASSUMPTION thresholds "
        f"L1<={args.coherence_l1_threshold_pp}pp, ratio in "
        f"[{args.coherence_ratio_low},{args.coherence_ratio_high}]): {gate_line} -- "
        f"band_l1_pp={gate['band_l1_pp']:.2f}, median_ratio={gate['median_ratio']:.3f} "
        f"(SrV {gate['srv_median_km']:.2f} km / MiD {gate['mid_median_km']:.2f} km).\n"
        "# Generated by scripts/derive_escort_location_weights.py; regenerate there, never edit.\n"
    )
    args.distance_factors_output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.distance_factors_output, "w", encoding="utf-8", newline="") as handle:
        handle.write(factors_header)
        factors_table.to_csv(handle, index=False)
    logger.info(
        f"[derive_escort_location_weights] distance factors -> "
        f"{args.distance_factors_output} (gate: {gate_line})"
    )
    if not gate["passed"]:
        fail_message = (
            "[derive_escort_location_weights] WARNING: coherence gate FAILED -- "
            "do not ship the SrV factors; pivot to A1 (spec section 3)."
        )
        print(fail_message)
        logger.warning(fail_message)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
