"""
Build the participation-universe Kreis control targets: work by employment, three education
age bands (issue #368, ADR-0109) and own work by employment status (issue #419).

Reads ONLY committed CSVs, never the raw SrV/MiD microdata:
    eqasim-data/data/braunschweig/targets/target2026_employment_status_by_kreis.csv
    eqasim-data/data/braunschweig/srv/srv2023_work_by_employment_by_kreis.csv
    eqasim-data/data/braunschweig/srv/srv2023_education_by_age_by_kreis.csv
    eqasim-data/data/braunschweig/srv/srv2023_own_work_by_status_by_kreis.csv

work_by_employment (decision Q1, spec section 2.2): MARGIN x CONDITIONAL. The employed margin
per Kreis is the sum of the employment_status classes decided in Q5
(attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES = vollzeit, teilzeit, geringfuegig, in_ausbildung)
read from the blended target2026_employment_status_by_kreis.csv; the conditional rates
p_work_employed = P(work trip | employed) and p_work_nonemployed = P(work trip | not employed)
come from the committed SrV aggregate srv2023_work_by_employment_by_kreis.csv. This construction
exists so the new work_by_employment control and the existing employment_status control cannot
disagree on the employed margin (see that aggregate's own registry note for the ~1.4pp SrV-vs-
blend employed-share gap this avoids).

education_by_age (decision Q2, spec section 2.3): no margin, no MiD blending -- the two shares
are the SrV conditional education-participation rate for the requested age band, read directly
from srv2023_education_by_age_by_kreis.csv.

Wolfsburg (03103) and Gesamt conventions (both documented ASSUMPTIONs, not silent choices):
  - work_by_employment: 03103 uses ITS OWN employment_status margin row combined with the
    03ZGB (region-total) conditional rates (source "employment_status_target x
    srv_region_total"); Gesamt uses the Gesamt margin row combined with the SAME 03ZGB
    conditional rates (source "employment_status_target x srv_region_total").
  - education_by_age: 03103 and Gesamt both take the 03ZGB row's p_education directly (the
    scripts/build_participation_target.py convention), sources "srv_region_total" / "srv".

ASSUMPTION (controller ruling R15, universe mismatch, NOT reconciled): the employment_status
margin's universe is persons 14+ with a valid V_ERW; the SrV conditional rates' universe is
persons 14+ INCLUDING the persons with a missing/implausible V_ERW code (classed non-employed
there). The two universes differ by AT MOST 11 persons of the 14,845-person 14+ universe (0.07pp
on the employed share) -- srv2023_work_by_employment_by_kreis.csv's own "# Exclusions:" header
line measures n_unreadable_employment_code (ADR-0117: those persons now LEAVE the universe
instead of being classed not employed) on the at-home-or-mobile universe, not
on the 14,845-person 14+ subset, so 11 is an upper bound on how many of them are 14+ (fix round
1, item 7). This gap is combined as-is and documented in the written target's header, never
silently absorbed.

Output (committed, FINAL targets -- consume via kreis_attribute_control.load_kreis_target with
prior_n = 0): eqasim-data/data/braunschweig/targets/target2026_work_by_employment_by_kreis.csv
(columns ars5, source, n_effective, employed_work, employed_nowork, nonemployed_work,
nonemployed_nowork) and target2026_education_{0_5,6_17,18plus}_by_kreis.csv (columns ars5,
source, n_effective, edu, noedu). Shares are rounded to 4 decimal places (the sibling
target2026_*_participation_by_kreis.csv convention; kreis_attribute_control.
TARGET_SHARE_TOLERANCE = 1e-3 accepts the resulting rounding slack).

Usage:
    python scripts/build_participation_universe_targets.py [--data <eqasim-data/data/braunschweig>]
        [--out-dir <targets dir>]
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.analysis import spatial  # noqa: E402
from braunschweig.calibration import srv_participation_universe as srv  # noqa: E402
from braunschweig.calibration.srv_participation_universe import (  # noqa: E402
    require_unique_kreis_codes, validated_kreis_counts)
from braunschweig.popsim.attributes import EMPLOYED_EMPLOYMENT_STATUS_CLASSES  # noqa: E402
from braunschweig.popsim.kreis_attribute_control import (  # noqa: E402
    EDUCATION_AGE_BOUNDS, EDUCATION_BY_AGE_ENTRY_NAMES, EDUCATION_FLAG_CATEGORIES,
    TARGET_SHARE_TOLERANCE, WORK_BY_EMPLOYMENT_CATEGORIES)
from scripts.build_work_time_class_target import shrink_towards_region  # noqa: E402

DATA_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("build_participation_universe_targets")

# Wolfsburg (kreisfreie Stadt) is not covered by SrV; the region-aggregate row label used by
# every committed target2026_* table (kreis_attribute_control._AGG_ARS5 accepts both).
WOLFSBURG_ARS5 = "03103"
GESAMT_ARS5 = "Gesamt"

# The 5-digit ARS codes of the 8 Kreis rows the SrV sources carry, derived from spatial.ZGB8
# (never re-listed literally) so a change to the canonical ZGB-8 set cannot silently drift out
# of sync with the coverage check below (fix round 1, item 3). All EIGHT since issue #405: the
# SrV aggregates emit one row per expected Kreis, an unsurveyed one as a ZERO row. Which Kreise
# carry measurable rates is therefore read from the data (n_unweighted > 0) instead of being
# hardcoded here as "ZGB8 minus Wolfsburg" -- a reader must not have to know the answer that its
# input already states.
_EXPECTED_SRV_KREIS_CODES = frozenset(spatial.ZGB8)

# Above this share of Kreise falling back to the region-total rates, the substitution stops being
# a documented exception for one unsurveyed Kreis and starts being a broken input (an empty join,
# a stale file): CLAUDE.md's fallback-transparency rule requires the rate to be logged every run
# and a high rate to be surfaced loudly rather than absorbed.
_REGION_TOTAL_FALLBACK_WARN_SHARE = 0.5

_EMPLOYMENT_STATUS_TARGET_RELPATH = "targets/target2026_employment_status_by_kreis.csv"
_SRV_WORK_BY_EMPLOYMENT_RELPATH = "srv/srv2023_work_by_employment_by_kreis.csv"
_SRV_EDUCATION_BY_AGE_RELPATH = "srv/srv2023_education_by_age_by_kreis.csv"
_SRV_OWN_WORK_RELPATH = f"srv/{srv.OWN_WORK_BY_STATUS_TABLE}"
_WORK_BY_EMPLOYMENT_TARGET_RELPATH = "targets/target2026_work_by_employment_by_kreis.csv"
OWN_WORK_BY_STATUS_TARGET = "target2026_own_work_by_status_by_kreis.csv"
OWN_WORK_TARGET_COLUMNS = ("full_time_own", "part_time_own", "marginal_own", "apprentice_own", "other")

# The region-total row's code every written header asserts the conditional rate came from
# (fix round 1, item 5): both builders must not silently accept a relabelled total row.
_REGION_TOTAL_CODE = "03ZGB"


# --------------------------------------------------------------------------- input readers
def read_employment_status_target(data: Path) -> pd.DataFrame:
    """The blended target2026_employment_status_by_kreis.csv, validated to carry every
    employed-class column the work_by_employment margin needs (decision Q5). Fails fast
    (never a silent default) if a class column is absent -- a broken join or a stale
    committed file must be visible immediately, not diluted into a wrong margin."""
    path = data / _EMPLOYMENT_STATUS_TARGET_RELPATH
    if not path.exists():
        raise FileNotFoundError(
            f"build_participation_universe_targets: required committed input missing: {path}")
    df = pd.read_csv(path, comment="#", dtype={"ars5": str})
    missing = [c for c in EMPLOYED_EMPLOYMENT_STATUS_CLASSES if c not in df.columns]
    if missing:
        raise ValueError(
            f"build_participation_universe_targets: employment_status target {path} is missing "
            f"employed-class column(s) {missing} (attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES = "
            f"{EMPLOYED_EMPLOYMENT_STATUS_CLASSES}); has {list(df.columns)}.")
    return df


def read_srv_work_by_employment(data: Path) -> pd.DataFrame:
    path = data / _SRV_WORK_BY_EMPLOYMENT_RELPATH
    if not path.exists():
        raise FileNotFoundError(
            f"build_participation_universe_targets: required committed input missing: {path}")
    return pd.read_csv(path, comment="#", dtype={"code": str})


def read_srv_education_by_age(data: Path) -> pd.DataFrame:
    path = data / _SRV_EDUCATION_BY_AGE_RELPATH
    if not path.exists():
        raise FileNotFoundError(
            f"build_participation_universe_targets: required committed input missing: {path}")
    return pd.read_csv(path, comment="#", dtype={"code": str})


def split_measured_and_empty_kreise(kreis_rows: pd.DataFrame, context: str) -> tuple:
    """Split the SrV Kreis rows into those with a measurable rate and those without.

    A Kreis the survey does not cover is a ZERO row with NaN shares (issue #405), so "does this
    Kreis have its own rates?" is a question about the data, not a fact the reader must carry.
    Returns ``(measured, empty_codes)``.

    Only an EXPLICIT zero routes a Kreis onto the fallback: the counts are validated first
    (:func:`srv_participation_universe.validated_kreis_counts`), so a missing, non-numeric or
    negative ``n_unweighted`` raises instead of being read as an empty Kreis -- otherwise a
    corrupted source would produce a plausible target built from the pooled region rate, with
    nothing in the output saying so. Duplicate Kreis codes are rejected for the same reason: the
    row convention is one row per expected Kreis, and a duplicate would reach the written target
    as an ambiguous ``ars5`` key.

    Logs the primary-vs-fallback rate on every run and warns above
    :data:`_REGION_TOTAL_FALLBACK_WARN_SHARE`, per CLAUDE.md's fallback-transparency rule: the
    region-total substitution used to be invisible outside the written header, so an input that
    lost several Kreise would have produced a target built almost entirely from one pooled rate
    without saying so anywhere.
    """
    require_unique_kreis_codes(kreis_rows, context)
    measurable = validated_kreis_counts(kreis_rows, context) > 0
    measured = kreis_rows[measurable]
    empty_codes = sorted(kreis_rows.loc[~measurable, "code"])
    n_total = len(kreis_rows)
    fallback_share = len(empty_codes) / n_total if n_total else 0.0
    message = ("%s: per-Kreis rates from SrV for %d/%d Kreise (%.1f%%), region-total (%s) "
               "fallback for %d (%.1f%%): %s")
    arguments = (context, len(measured), n_total, 100.0 * (1.0 - fallback_share),
                 _REGION_TOTAL_CODE, len(empty_codes), 100.0 * fallback_share,
                 empty_codes or "none")
    if fallback_share > _REGION_TOTAL_FALLBACK_WARN_SHARE:
        log.warning(message + " -- most Kreise carry no own rate; check the SrV source before "
                    "trusting this target", *arguments)
    else:
        log.info(message, *arguments)
    return measured, empty_codes


# --------------------------------------------------------------------------- validation
def _require_unit_interval(value: float, ars5: str, label: str, context: str) -> None:
    """Raise if `value` is not a finite number inside [0, 1]. `0.0 <= NaN <= 1.0` is False in
    Python, so this also rejects NaN -- the SrV aggregate's own header documents NaN as a
    LEGITIMATE value when a conditioning class is empty in a Kreis, and a NaN reaching a
    written share must fail loudly here rather than propagate into employed_work etc. and
    slip past a sum-based guard (fix round 1, item 1)."""
    if not (0.0 <= value <= 1.0):
        raise ValueError(f"{context}: {label} for Kreis {ars5!r} is out of [0, 1]: {value}.")


def _check_shares_sum_to_one(df: pd.DataFrame, categories, context: str) -> None:
    """Fail fast (no silent under/over-constrained control) if any row's category shares do not
    sum to 1 within kreis_attribute_control.TARGET_SHARE_TOLERANCE -- the same tolerance
    load_kreis_target enforces at consumption time, checked here so a bad build is caught at
    build time, not three stages downstream.

    Checks finiteness FIRST and separately (fix round 1, item 1): `abs(NaN - 1.0) >
    TARGET_SHARE_TOLERANCE` evaluates to False in numpy, so a NaN cell would otherwise pass this
    guard silently. In practice `_require_unit_interval` on every individual share already
    rejects NaN before a row reaches this function; this is a second, independent line of
    defence so the sum guard itself cannot be defeated even if a future cell type skips the
    per-share check."""
    sums = df[list(categories)].to_numpy(dtype=float).sum(axis=1)
    non_finite = ~np.isfinite(sums)
    if non_finite.any():
        raise ValueError(
            f"{context}: rows {df.loc[non_finite, 'ars5'].tolist()} have a non-finite share sum "
            f"(NaN or inf), not a value comparable to 1; got {sums[non_finite].tolist()}.")
    bad = np.abs(sums - 1.0) > TARGET_SHARE_TOLERANCE
    if bad.any():
        raise ValueError(
            f"{context}: rows {df.loc[bad, 'ars5'].tolist()} do not sum to 1 within "
            f"TARGET_SHARE_TOLERANCE ({TARGET_SHARE_TOLERANCE}); got {sums[bad].tolist()}.")


# --------------------------------------------------------------------------- work_by_employment
def _work_by_employment_row(ars5: str, source: str, n_effective: int, margin: float,
                             p_work_employed: float, p_work_nonemployed: float) -> dict:
    _context = "build_work_by_employment_target"
    _require_unit_interval(margin, ars5, "employed margin", _context)
    # Both conditional rates must be validated too (fix round 1, item 1): the SrV aggregate's
    # own header documents NaN as a legitimate value when a conditioning class (e.g. nobody
    # employed in a tiny Kreis) is empty, so an unvalidated conditional would otherwise reach
    # a written share silently -- the education builder's _education_row already range-checks
    # its single share; this closes the corresponding gap on the work side.
    _require_unit_interval(p_work_employed, ars5, "p_work_employed", _context)
    _require_unit_interval(p_work_nonemployed, ars5, "p_work_nonemployed", _context)
    return {
        "ars5": ars5,
        "source": source,
        "n_effective": n_effective,
        "employed_work": round(margin * p_work_employed, 4),
        "employed_nowork": round(margin * (1.0 - p_work_employed), 4),
        "nonemployed_work": round((1.0 - margin) * p_work_nonemployed, 4),
        "nonemployed_nowork": round((1.0 - margin) * (1.0 - p_work_nonemployed), 4),
    }


def build_work_by_employment_target(data: Path) -> pd.DataFrame:
    """Build the work_by_employment target frame (ars5, source, n_effective,
    employed_work, employed_nowork, nonemployed_work, nonemployed_nowork) as MARGIN x
    CONDITIONAL (decision Q1): the employed margin per Kreis from the blended
    target2026_employment_status_by_kreis.csv (decision Q5 classes) times the SrV conditional
    rates p_work_employed / p_work_nonemployed from srv2023_work_by_employment_by_kreis.csv.
    Wolfsburg (03103) uses its OWN margin row combined with the SrV region-total (03ZGB)
    conditional rates; Gesamt uses the Gesamt margin row combined with the same 03ZGB
    conditional rates. Fails fast if a required column, Kreis row or region-total row is
    missing (no under-constrained control)."""
    emp_path = data / _EMPLOYMENT_STATUS_TARGET_RELPATH
    emp = read_employment_status_target(data)
    emp = emp.copy()
    emp["ars5"] = emp["ars5"].astype(str)
    # Fix round 1, item 8: a duplicate ars5 key would make emp_by_ars5.loc[ars5, ...] return a
    # DataFrame instead of a Series, and .sum() on that DataFrame silently collapses the
    # duplicate rows into one number -- checked once, up front, rather than relying on the
    # ambiguous-truth-value error that lookup would eventually raise.
    duplicate_ars5 = sorted(set(emp["ars5"][emp["ars5"].duplicated()]))
    if duplicate_ars5:
        raise ValueError(
            f"build_work_by_employment_target: employment_status target {emp_path} has "
            f"duplicate ars5 row(s) {duplicate_ars5}; the employed-margin lookup requires a "
            "unique key per Kreis.")
    emp_by_ars5 = emp.set_index("ars5")

    work = read_srv_work_by_employment(data)
    work = work.copy()
    work["code"] = work["code"].astype(str).str.zfill(5)

    kreis_rows = work[work["level"] == "kreis"]
    if kreis_rows.empty:
        raise ValueError(
            "build_work_by_employment_target: no Kreis rows (level == 'kreis') in the SrV "
            "work-by-employment source.")
    # Fix round 1, item 3: a delivery missing one of the 7 SrV-surveyed Kreise must not
    # silently ship a short target -- the two-argument .empty check above only catches the
    # all-Kreise-missing case.
    present_codes = set(kreis_rows["code"])
    missing_codes = sorted(_EXPECTED_SRV_KREIS_CODES - present_codes)
    if missing_codes:
        raise ValueError(
            f"build_work_by_employment_target: SrV work-by-employment source is missing kreis "
            f"row(s) for {missing_codes} (expected all 8 ZGB Kreise, spatial.ZGB8 -- a Kreis SrV "
            f"does not survey is a zero row, not an absent one); present: {sorted(present_codes)}.")
    unexpected_codes = sorted(present_codes - _EXPECTED_SRV_KREIS_CODES)
    if unexpected_codes:
        raise ValueError(
            f"build_work_by_employment_target: SrV work-by-employment source has unexpected "
            f"kreis row code(s) {unexpected_codes}, not in the expected set "
            f"{sorted(_EXPECTED_SRV_KREIS_CODES)}.")
    total_rows = work[work["level"] == "total"]
    if len(total_rows) != 1:
        raise ValueError(
            "build_work_by_employment_target: expected exactly one region-total row "
            f"(level == 'total') in the SrV work-by-employment source, found {len(total_rows)}.")
    total_row = total_rows.iloc[0]
    # Fix round 1, item 5: every written header asserts the conditional rate came from 03ZGB;
    # a relabelled (or differently-coded) single total row must not be accepted silently.
    if str(total_row["code"]) != _REGION_TOTAL_CODE:
        raise ValueError(
            f"build_work_by_employment_target: expected the region-total row's code to be "
            f"{_REGION_TOTAL_CODE!r}, got {total_row['code']!r}.")

    def margin_for(ars5: str) -> float:
        if ars5 not in emp_by_ars5.index:
            raise ValueError(
                f"build_work_by_employment_target: employment_status target has no row for "
                f"Kreis {ars5!r}, needed as the employed margin for the work_by_employment cross.")
        row = emp_by_ars5.loc[ars5, list(EMPLOYED_EMPLOYMENT_STATUS_CLASSES)]
        # Fix round 1, item 2: pandas' .sum() defaults to skipna=True, so a NaN in one class
        # column would silently SHRINK the margin (e.g. a blank teilzeit contributes 0 instead
        # of failing) while the row can still sum to 1 downstream, defeating the sum guard. The
        # margin is this control's authoritative quantity, so a NaN class must raise, naming
        # the file, the Kreis and the column, rather than quietly disappear.
        nan_columns = [c for c in EMPLOYED_EMPLOYMENT_STATUS_CLASSES if pd.isna(row[c])]
        if nan_columns:
            raise ValueError(
                f"build_work_by_employment_target: employment_status target {emp_path} has "
                f"NaN in employed-class column(s) {nan_columns} for Kreis {ars5!r}; the "
                "employed margin cannot be computed without silently shrinking it.")
        return float(row.sum())

    measured, empty_codes = split_measured_and_empty_kreise(
        kreis_rows, "build_work_by_employment_target")
    rows = []
    for _, r in measured.iterrows():
        code = r["code"]
        rows.append(_work_by_employment_row(
            code, "employment_status_target x srv", int(r["n_unweighted"]), margin_for(code),
            float(r["p_work_employed"]), float(r["p_work_nonemployed"])))

    total_n = int(total_row["n_unweighted"])
    total_p_we = float(total_row["p_work_employed"])
    total_p_wn = float(total_row["p_work_nonemployed"])
    # A Kreis without own rates keeps ITS OWN employed margin and borrows only the region-total
    # conditional rates; Gesamt does the same with the Gesamt margin. Unchanged behaviour -- the
    # only difference is that the set of such Kreise now comes from the source's zero rows
    # instead of from the literal WOLFSBURG_ARS5.
    for ars5 in list(empty_codes) + [GESAMT_ARS5]:
        rows.append(_work_by_employment_row(
            ars5, "employment_status_target x srv_region_total", total_n, margin_for(ars5),
            total_p_we, total_p_wn))

    df = pd.DataFrame(rows, columns=["ars5", "source", "n_effective", *WORK_BY_EMPLOYMENT_CATEGORIES])
    _check_shares_sum_to_one(df, WORK_BY_EMPLOYMENT_CATEGORIES, "build_work_by_employment_target")
    return df


def _allocate_own_work(margins, own_rates, main_business_rates, other_broad_rate,
                       employed_work, population) -> tuple[float, float, float, float, float]:
    """Split the existing broad count in full-time, part-time, marginal and apprentice order."""
    if len(margins) != 4 or len(own_rates) != 4 or len(main_business_rates) != 2:
        raise ValueError("own-work allocation: expected four margins, four own rates and two business-only rates")
    counts = [*margins, employed_work, population]
    if not np.isfinite(counts).all() or min(counts) < 0:
        raise ValueError("own-work allocation: population, status and broad-work counts must be finite and non-negative")
    employed = sum(margins)
    tolerance = 1e-12 * population
    if employed > population + tolerance or employed_work > employed + tolerance:
        raise ValueError("own-work allocation: inconsistent population, employment and broad-work totals")
    rates = [*own_rates, *main_business_rates, other_broad_rate]
    if not np.isfinite(rates).all() or min(rates) < 0 or max(rates) > 1:
        raise ValueError("own-work allocation: all conditional rates must be inside [0, 1]")
    if any(p + b > 1 + 1e-12 for p, b in zip(own_rates[:2], main_business_rates)):
        raise ValueError("own-work allocation: own and business-only rates together exceed 1")
    if max(own_rates[2:]) > other_broad_rate + 1e-12:
        raise ValueError("own-work allocation: negative business-only remainder in other_employed")

    if employed_work == 0:
        return 0., 0., 0., 0., population
    # Keep the original denominator. The pooled broad reserve already includes both new cells.
    own = [margin * rate for margin, rate in zip(margins, own_rates)]
    reserve = (margins[0] * main_business_rates[0] + margins[1] * main_business_rates[1]
               + sum(margins[2:]) * other_broad_rate)
    estimated_broad = own[0] + own[1] + reserve
    if estimated_broad <= 0:
        raise ValueError("own-work allocation: a positive broad-work count requires positive estimated participation")
    scale = employed_work / estimated_broad
    scaled = tuple(count * scale for count in own)
    if any(count > margin + tolerance for count, margin in zip(scaled, margins)):
        raise ValueError("own-work allocation: a reconciled own count exceeds its status total")
    if sum(scaled) > employed_work + tolerance:
        raise ValueError("own-work allocation: negative business-only remainder")
    return (*scaled, population - sum(scaled))


def _read_own_work_reference(data: Path) -> pd.DataFrame:
    source = pd.read_csv(data / _SRV_OWN_WORK_RELPATH, comment="#", dtype={"code": str},
                         float_precision="round_trip")
    missing_columns = set([*srv.OWN_WORK_STATUS_COLUMNS, "weight_variant"]) - set(source)
    if missing_columns:
        raise ValueError(f"SrV own-work reference: missing columns {sorted(missing_columns)}")
    source = source.loc[source["weight_variant"].eq("school_corrected")].set_index(
        ["code", "level", "status"], verify_integrity=True)
    expected = {(code, srv.LEVEL_KREIS, label) for code in srv.ZGB_KREISE
                for label in srv.OWN_WORK_MAIN_STATUSES}
    expected.update((_REGION_TOTAL_CODE, srv.LEVEL_TOTAL, label) for label in (
        *srv.OWN_WORK_STATUS_CODES.values(), srv.OWN_WORK_OTHER_STATUS, "all_employed"))
    if set(source.index) != expected:
        raise ValueError(f"SrV own-work reference: missing rows {sorted(expected - set(source.index))}; "
                         f"unexpected rows {sorted(set(source.index) - expected)}")
    numeric = ["n_eligible", "n_effective", "p_own", "p_business_only", "p_broad"]
    source[numeric] = source[numeric].apply(pd.to_numeric, errors="raise")
    rates = source[numeric[2:]]
    if ((rates < 0) | (rates > 1)).any(axis=None):
        raise ValueError("SrV own-work reference: published conditional rates must be inside [0, 1]")
    return source


def _own_work_conditionals(reference: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    local = reference.xs(srv.LEVEL_KREIS, level="level").copy()
    regional = reference.xs((_REGION_TOTAL_CODE, srv.LEVEL_TOTAL), level=["code", "level"]).copy()
    suppressed = local["source"].eq("suppressed")
    if suppressed.any():
        raise ValueError(f"SrV own-work reference: necessary rates suppressed for {local.index[suppressed].tolist()}")
    sample = local["source"].eq("srv")
    empty = local["source"].isin(["unsurveyed", "zero_sample"])
    wolfsburg = local.index.get_level_values("code") == WOLFSBURG_ARS5
    if not (sample | empty).all() or not (local["source"].eq("unsurveyed") == wolfsburg).all():
        raise ValueError("SrV own-work reference: invalid district coverage status")
    if not (local.loc[empty, ["n_eligible", "n_effective"]].eq(0).all(axis=None)
            and local.loc[empty, "p_own"].isna().all()):
        raise ValueError("SrV own-work reference: unsurveyed and zero sample rows must have zero size and no rate")

    required_regional = regional.loc[[*srv.OWN_WORK_MAIN_STATUSES, srv.OWN_WORK_OTHER_STATUS]]
    unavailable = required_regional.index[~required_regional["source"].eq("srv")]
    if len(unavailable):
        raise ValueError(f"SrV own-work reference: missing or suppressed regional rates for {unavailable.tolist()}")
    sizes = pd.concat([local.loc[sample], required_regional])[["n_eligible", "n_effective"]]
    eligible, effective = sizes["n_eligible"], sizes["n_effective"]
    if (not np.isfinite(sizes).all(axis=None) or not eligible.mod(1).eq(0).all()
            or not effective.gt(0).all() or not (effective <= eligible + 1e-9).all()):
        raise ValueError("SrV own-work reference: an observed cell has invalid eligible/Kish sample size")
    main = regional.loc[list(srv.OWN_WORK_MAIN_STATUSES)]
    pooled = regional.loc[srv.OWN_WORK_OTHER_STATUS]
    components = [regional.loc[label] for label in ("marginal", "apprentice")]
    if not srv.can_release_own_work_pool(pooled, components):
        raise ValueError("SrV own-work reference: missing, inconsistent or disclosive other_employed rates")
    if (not np.isfinite(main[["p_own", "p_business_only", "p_broad"]]).all(axis=None)
            or not np.allclose(main["p_own"] + main["p_business_only"], main["p_broad"], rtol=0, atol=1e-12)):
        raise ValueError("SrV own-work reference: missing, suppressed or inconsistent regional participation rates")

    rates = {}
    for label in srv.OWN_WORK_MAIN_STATUSES:
        group = local.xs(label, level="status")
        district_n = group["n_effective"]
        is_local = district_n.gt(0)
        fallback = district_n.index[~is_local].tolist()
        report = log.warning if len(fallback) / len(district_n) > _REGION_TOTAL_FALLBACK_WARN_SHARE else log.info
        report("SrV own-work %s: %d/%d districts have local support (%.1f%%); regional fallback for %s",
               label, is_local.sum(), len(district_n), is_local.mean() * 100, fallback)
        rates[label], strength = shrink_towards_region(group["p_own"], district_n, main.at[label, "p_own"])
        rates[label].at[GESAMT_ARS5] = main.at[label, "p_own"]
        log.info("SrV own-work %s: district shrinkage strength %.4g", label, strength)
    return pd.DataFrame(rates), local, required_regional


def build_own_work_by_status_target(data: Path, *, work_target: pd.DataFrame | None = None) -> pd.DataFrame:
    """Reconcile SrV own arrivals within the existing employed-work shares on the 14+ base."""
    rates, local, regional = _own_work_conditionals(_read_own_work_reference(data))
    employment = read_employment_status_target(data).set_index("ars5", verify_integrity=True)
    if work_target is None:
        work_target = pd.read_csv(data / _WORK_BY_EMPLOYMENT_TARGET_RELPATH, comment="#", dtype={"ars5": str})
    work = work_target.set_index("ars5", verify_integrity=True)
    codes = [*srv.ZGB_KREISE, GESAMT_ARS5]
    for name, frame in (("employment_status", employment), ("work_by_employment", work)):
        if set(frame.index) != set(codes):
            raise ValueError(f"own-work allocation: {name} has missing rows {sorted(set(codes) - set(frame.index))} "
                             f"or unexpected rows {sorted(set(frame.index) - set(codes))}")
    margins = employment[list(EMPLOYED_EMPLOYMENT_STATUS_CLASSES)].apply(pd.to_numeric, errors="raise")
    if not (np.isfinite(margins) & margins.ge(0) & margins.le(1)).all(axis=None):
        raise ValueError("own-work allocation: employment-status margins must be inside [0, 1]")
    pooled = regional.loc[srv.OWN_WORK_OTHER_STATUS]
    business = tuple(regional.loc[list(srv.OWN_WORK_MAIN_STATUSES), "p_business_only"])
    regional_n = regional["n_effective"].min()
    rows = []
    for code in codes:
        own_rates = (*rates.loc[code], pooled["p_own"], pooled["p_own"])
        try:
            shares = _allocate_own_work(
                tuple(margins.loc[code]), own_rates, business, pooled["p_broad"],
                float(work.at[code, "employed_work"]), 1.0)
        except ValueError as exc:
            raise ValueError(f"{code}: {exc}") from exc

        sample_size = regional_n
        source = "srv_region_total"
        if code != GESAMT_ARS5:
            n = local.loc[code, "n_effective"]
            if n.gt(0).any():
                sample_size = min(regional_n, n[n.gt(0)].min())
            if code == WOLFSBURG_ARS5:
                source = "srv_region_unsurveyed"
            elif n.gt(0).all():
                source = "srv_district_shrunk"
            elif n.gt(0).any():
                source = "srv_district_plus_region_zero_sample"
            else:
                source = "srv_region_zero_sample"
        rows.append((code, source, sample_size, *shares))
    return pd.DataFrame(rows, columns=["ars5", "source", "n_effective", *OWN_WORK_TARGET_COLUMNS])


# --------------------------------------------------------------------------- education_by_age
def _education_row(ars5: str, source: str, n_effective: int, edu_share: float) -> dict:
    _require_unit_interval(edu_share, ars5, "p_education", "build_education_by_age_target")
    return {
        "ars5": ars5,
        "source": source,
        "n_effective": n_effective,
        "edu": round(edu_share, 4),
        "noedu": round(1.0 - edu_share, 4),
    }


def build_education_by_age_target(data: Path, entry_name: str) -> pd.DataFrame:
    """Build one education_by_age target frame (ars5, source, n_effective, edu, noedu) for the
    age band `entry_name` (one of kreis_attribute_control.EDUCATION_BY_AGE_ENTRY_NAMES). Shares
    are the SrV conditional education-participation rate directly (decision Q2: no margin, no
    MiD blending). Wolfsburg (03103) and Gesamt both take the 03ZGB region-total row's
    p_education directly (the build_participation_target.py convention). Fails fast if the
    band, a Kreis row or the region-total row is missing."""
    if entry_name not in EDUCATION_AGE_BOUNDS:
        raise ValueError(
            f"build_education_by_age_target: entry_name must be one of "
            f"{EDUCATION_BY_AGE_ENTRY_NAMES}, got {entry_name!r}.")

    edu = read_srv_education_by_age(data)
    edu = edu.copy()
    edu["code"] = edu["code"].astype(str).str.zfill(5)
    band = edu[edu["band"] == entry_name]
    if band.empty:
        raise ValueError(
            f"build_education_by_age_target: no rows for band {entry_name!r} in the SrV "
            "education-by-age source.")

    kreis_rows = band[band["level"] == "kreis"]
    if kreis_rows.empty:
        raise ValueError(
            f"build_education_by_age_target: no Kreis rows (level == 'kreis') for band "
            f"{entry_name!r} in the SrV education-by-age source.")
    # Fix round 1, item 3: a delivery missing one of the 7 SrV-surveyed Kreise for this band
    # must not silently ship a short target.
    present_codes = set(kreis_rows["code"])
    missing_codes = sorted(_EXPECTED_SRV_KREIS_CODES - present_codes)
    if missing_codes:
        raise ValueError(
            f"build_education_by_age_target: SrV education-by-age source is missing kreis "
            f"row(s) for band {entry_name!r}: {missing_codes} (expected all 8 ZGB Kreise, "
            f"spatial.ZGB8 -- a Kreis SrV does not survey is a zero row, not an absent one); "
            f"present: {sorted(present_codes)}.")
    unexpected_codes = sorted(present_codes - _EXPECTED_SRV_KREIS_CODES)
    if unexpected_codes:
        raise ValueError(
            f"build_education_by_age_target: SrV education-by-age source has unexpected kreis "
            f"row code(s) {unexpected_codes} for band {entry_name!r}, not in the expected set "
            f"{sorted(_EXPECTED_SRV_KREIS_CODES)}.")
    total_rows = band[band["level"] == "total"]
    if len(total_rows) != 1:
        raise ValueError(
            f"build_education_by_age_target: expected exactly one region-total row "
            f"(level == 'total') for band {entry_name!r}, found {len(total_rows)}.")
    total_row = total_rows.iloc[0]
    # Fix round 1, item 5: every written header asserts the conditional rate came from 03ZGB.
    if str(total_row["code"]) != _REGION_TOTAL_CODE:
        raise ValueError(
            f"build_education_by_age_target: expected the region-total row's code to be "
            f"{_REGION_TOTAL_CODE!r} for band {entry_name!r}, got {total_row['code']!r}.")

    measured, empty_codes = split_measured_and_empty_kreise(
        kreis_rows, f"build_education_by_age_target[{entry_name}]")
    rows = [
        _education_row(r["code"], "srv", int(r["n_unweighted"]), float(r["p_education"]))
        for _, r in measured.iterrows()
    ]
    total_share = float(total_row["p_education"])
    total_n = int(total_row["n_unweighted"])
    # A Kreis without own rates takes the region-total p_education directly (unchanged
    # behaviour; the set is now read from the source's zero rows, not hardcoded as Wolfsburg).
    for ars5 in empty_codes:
        rows.append(_education_row(ars5, "srv_region_total", total_n, total_share))
    rows.append(_education_row(GESAMT_ARS5, "srv", total_n, total_share))

    df = pd.DataFrame(rows, columns=["ars5", "source", "n_effective", *EDUCATION_FLAG_CATEGORIES])
    _check_shares_sum_to_one(df, EDUCATION_FLAG_CATEGORIES, f"build_education_by_age_target[{entry_name}]")
    return df


# --------------------------------------------------------------------------- headers + write
HEADER_OWN_WORK = """\
# Own workplace participation by employment status (issue #419), shares of residents aged 14+.
# Built with scripts/build_participation_universe_targets.py from the committed
# srv2023_own_work_by_status_by_kreis.csv, target2026_employment_status_by_kreis.csv and
# the existing employed_work share of target2026_work_by_employment_by_kreis.csv.
# Full-time and part-time SrV own rates are education-adjusted and shrunk once by status.
# Wolfsburg and explicit zero samples use regional rates with their own employment margins.
# Marginal workers and apprentices share one education-adjusted regional own rate estimated
# from their pooled respondents. The two targets apply it to separate local employment margins.
# All four counts scale jointly to employed_work using the original broad denominator, including
# full-time and part-time business-only rates and the pooled broad rate exactly once.
# other is the exhaustive remainder of the 14+ universe. This is a soft calibration target.
# n_effective is the minimum Kish base among the district and regional rates used.
# Consume this final target with prior_n=0 in kreis_attribute_control.
"""

HEADER_WORK = """\
# work_by_employment per-Kreis control target (Plan B, issue #368, ADR-0109; decisions Q1 and
# Q5 in .superpowers/sdd/2026-09-07-participation-universe-controls-plan-b/SPEC.md).
# Built by scripts/build_participation_universe_targets.py from TWO committed inputs, NO raw
# microdata:
#   - eqasim-data/data/braunschweig/targets/target2026_employment_status_by_kreis.csv (the
#     employed MARGIN = vollzeit + teilzeit + geringfuegig + in_ausbildung, i.e.
#     attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES; decision Q5 puts in_ausbildung IN the
#     employed set to match ADR-0060's MiD in_ausbildung / SrV V_ERW 8 apprentice equivalence).
#   - eqasim-data/data/braunschweig/srv/srv2023_work_by_employment_by_kreis.csv (the SrV
#     conditional rates p_work_employed = P(work trip | employed) and p_work_nonemployed =
#     P(work trip | not employed), per Kreis and for the 03ZGB region total).
#
# FORMULA (margin x conditional, decision Q1), per Kreis:
#   employed_work      = round(MARGIN * p_work_employed, 4)
#   employed_nowork     = round(MARGIN * (1 - p_work_employed), 4)
#   nonemployed_work    = round((1 - MARGIN) * p_work_nonemployed, 4)
#   nonemployed_nowork  = round((1 - MARGIN) * (1 - p_work_nonemployed), 4)
# The four cells partition to 1 exactly before rounding; independent 4-dp rounding of each cell
# can leave a row up to ~4e-4 off 1, inside kreis_attribute_control.TARGET_SHARE_TOLERANCE (1e-3).
#
# ASSUMPTION (controller ruling R15, universe mismatch -- documented, NOT reconciled): the
# employment_status margin's universe is persons 14+ with a valid V_ERW; the SrV conditional
# rates' universe is persons 14+ INCLUDING the persons with a missing/implausible V_ERW code
# (classed non-employed on the SrV side). The two universes differ by AT MOST
# the persons whose V_ERW could not be read, who since ADR-0117 leave the universe (0.07 pp on the
# employed share) -- srv2023_work_by_employment_by_kreis.csv's own "# Exclusions:" header line
# measures that count on the 17,269-person at-home-or-mobile universe, not on the 14,845-person
# 14+ subset, so 11 is an upper bound on how many of them are 14+ (fix round 1, item 7). The two
# universes are combined as-is; this is a small, explicitly documented gap, not a silently
# absorbed one.
#
# ASSUMPTION (Wolfsburg 03103, SrV region-total convention -- same as
# target2026_work_participation): 03103 is not covered by SrV, so its row uses ITS OWN
# employment_status margin row combined with the 03ZGB (region-total) conditional rates;
# source = "employment_status_target x srv_region_total".
# ASSUMPTION (Gesamt): the Gesamt row uses the Gesamt margin row combined with the SAME 03ZGB
# conditional rates as Wolfsburg (source = "employment_status_target x srv_region_total"), since
# 03ZGB is the only committed region-total conditional rate available.
#
# NOTE (n_effective, fix round 1 item 6): n_effective is the SrV CONDITIONAL row's n_unweighted
# (e.g. 03101: 3629), not the employment_status margin row's own n_effective (03101: 1902).
# n_effective exists to size kreis_attribute_control._shrunk_shares' Dirichlet shrinkage prior;
# while this control is consumed with prior_n = 0 (see CONSUMER NOTE below) the choice is INERT
# and changes no shipped value. If a future prior_n > 0 is ever set for this control, the SrV
# row's roughly 2x larger unweighted count would shrink with roughly twice the confidence the
# margin row alone would justify -- stated here so that trade-off is visible before prior_n is
# ever moved off 0, not discovered afterwards.
#
# CONSUMER NOTE: FINAL target - use with kreis_attribute_control prior_n = 0 (this control is
# registered tier="hard").
# Columns: ars5, source, n_effective (the SrV row's n_unweighted), employed_work, employed_nowork,
# nonemployed_work, nonemployed_nowork (kreis_attribute_control.WORK_BY_EMPLOYMENT_CATEGORIES).
"""


def _education_header(entry_name: str) -> str:
    min_age, max_age = EDUCATION_AGE_BOUNDS[entry_name]
    age_range = f"{min_age}-{max_age}" if max_age is not None else f"{min_age}+"
    return f"""\
# education_by_age per-Kreis control target for the '{entry_name}' age band ({age_range}),
# Plan B issue #368, ADR-0109, decision Q2 (three 2-cell age-range controls incl. 0-5).
# Built by scripts/build_participation_universe_targets.py from ONE committed input, NO raw
# microdata, NO MiD blending and NO margin (unlike work_by_employment, decision Q2's shares are
# a direct SrV conditional rate):
#   eqasim-data/data/braunschweig/srv/srv2023_education_by_age_by_kreis.csv, band == '{entry_name}'
#   (p_education = weighted share of the age band's persons with >= 1 education-purpose leg on
#   the reporting day, E_ZWECK_9 in {{3, 4}}).
#
# FORMULA: edu = round(p_education, 4); noedu = round(1 - p_education, 4).
#
# ASSUMPTION (Wolfsburg 03103, SrV region-total convention -- same as
# target2026_work_participation): 03103 is not covered by SrV; its row uses the 03ZGB
# (region-total) p_education directly (source = "srv_region_total").
# ASSUMPTION (Gesamt): the Gesamt row also uses the 03ZGB p_education directly (source = "srv"),
# the same convention as scripts/build_participation_target.py.
#
# CONSUMER NOTE: FINAL target - use with kreis_attribute_control prior_n = 0 (this control is
# registered tier="hard"). Age universe (KreisAttributeControl.min_age / max_age) must match
# kreis_attribute_control.EDUCATION_AGE_BOUNDS['{entry_name}'] = ({min_age}, {max_age}).
# Columns: ars5, source, n_effective (the SrV row's n_unweighted), edu, noedu
# (kreis_attribute_control.EDUCATION_FLAG_CATEGORIES).
"""


def write_target(df: pd.DataFrame, out_path: Path, header: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(header)
        df.to_csv(f, index=False, lineterminator="\n", float_format="%.10g")
    log.info("wrote %s (%d rows; sources: %s)", out_path, len(df), df["source"].value_counts().to_dict())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_DEFAULT)
    parser.add_argument("--out-dir", type=Path, default=DATA_DEFAULT / "targets")
    args = parser.parse_args(argv)

    work = build_work_by_employment_target(args.data)
    own = build_own_work_by_status_target(args.data, work_target=work)
    write_target(work, args.out_dir / "target2026_work_by_employment_by_kreis.csv", HEADER_WORK)

    for entry_name in EDUCATION_BY_AGE_ENTRY_NAMES:
        education = build_education_by_age_target(args.data, entry_name)
        write_target(
            education, args.out_dir / f"target2026_{entry_name}_by_kreis.csv",
            _education_header(entry_name))
    write_target(own, args.out_dir / OWN_WORK_BY_STATUS_TARGET, HEADER_OWN_WORK)

    return 0


if __name__ == "__main__":
    sys.exit(main())
