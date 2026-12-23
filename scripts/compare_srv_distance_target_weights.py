"""Compare the SrV 2023 distance targets under the plain and the school-corrected survey weight (#357).

Reads two target folders written by ``scripts/extract_srv_primary_distance_targets.py`` (one
with ``--plain-weight`` and one with the default school-corrected weight, ADR-0285) and measures,
for every row of the commute, sensitivity and education tables, how far the weighting choice
moves the band shares:

- ``emd_raw`` / ``emd_shrunk``: 1-D EMD between the two arms (normalised to [0, 1]);
- ``noise_95``: the bootstrap noise floor of the plain arm (95th percentile of the EMD a model
  reaches by sampling noise alone);
- ``emd_shrunk_over_noise``: ``emd_shrunk / noise_95`` (empty when the noise floor is 0);
- ``max_change_pp`` / ``max_change_band``: the largest shrunk-share change in percentage points
  and the band where it occurs.

The header of every input table must fit its arm: a corrected table names the school factor file, a plain one does
not; anything else raises (the same folder twice would report that the weighting changes nothing).

Rows with fewer than ``MIN_DISCLOSURE_HOUSEHOLDS`` persons (the ten-household rule of ``srv_participation_universe``)
are written without their distance-derived values and marked in ``values_withheld``. The input tables carry no household
counts, so the rule reads the persons; a row of fewer persons always has fewer households. An education row whose values
or shrunk shares are withheld in either input table (``srv_education_withheld_cells``, by households) is withheld too and
is not compared. The education rows are
written without their means: education levels and areas overlap, so the mean of a withheld row could be approximated
from the means of its neighbours. The comparison itself does not need them.

This is a measurement of a weighting choice. It is not a validation of the targets.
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
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_distance_targets as T  # noqa: E402
from braunschweig.calibration.srv_education_withheld_cells import WITHHELD_COLUMN  # noqa: E402
from braunschweig.calibration.srv_participation_universe import MIN_DISCLOSURE_HOUSEHOLDS  # noqa: E402

logger = logging.getLogger("compare_srv_distance_target_weights")

SCRIPT_NAME = "scripts/compare_srv_distance_target_weights.py"
OUT_COLUMNS = [
    "table", "scope_or_level", "level_geo", "code", "source", "n_persons", "noise_95",
    "emd_raw", "emd_shrunk", "emd_shrunk_over_noise", "max_change_pp", "max_change_band",
    "mean_km_plain", "mean_km_corrected",
]
MEAN_COLUMNS = ["mean_km_plain", "mean_km_corrected"]    # empty in every education row, see the module docstring
KEY_COLUMNS = ("table", "scope_or_level", "level_geo", "code", "source", "n_persons")    # shown in every row
COMPARED_TABLES = (T.COMMUTE_TABLE, T.SENSITIVITY_TABLE, T.EDUCATION_TABLE)
# Header line of a table written with the school factor (srv_weight_options.provenance); absent under --plain-weight.
SCHOOL_FACTOR_HEADER = "# Factors: "
WEIGHT_PLAIN = "GEWICHT_W_ZENSUS"
WEIGHT_CORRECTED = "GEWICHT_W_ZENSUS x school weight factor (school-corrected survey weight)"


def _block(df, n_col, noise_col, raw_prefix, shrunk_prefix, labels, mean_km, withheld=False):
    """One row per target cell: keys, person count, noise floor, raw and shrunk band shares, and whether the input table
    withholds them (``withheld``)."""
    raw_cols = [raw_prefix + lbl for lbl in labels]
    shrunk_cols = [shrunk_prefix + lbl for lbl in labels]
    return pd.DataFrame({
        "level_geo": df["level_geo"].values,
        "code": df["code"].values,
        "source": df["source"].values,
        "n_persons": pd.to_numeric(df[n_col]).astype(int).values,
        "noise_95": pd.to_numeric(df[noise_col]).astype(float).values,
        "mean_km": np.asarray(mean_km, dtype=float),
        "raw": [np.asarray(r, dtype=float) for r in df[raw_cols].values],
        "shrunk": [np.asarray(r, dtype=float) for r in df[shrunk_cols].values],
        "withheld": withheld,
    })


def _blocks(folder: Path):
    """All (table, scope_or_level, block, band labels) of one target folder, in a fixed order."""
    labels_work = T.WORK_BAND_LABELS
    commute = T.load_commute_targets(folder)
    out = []
    for scope in ("all", "inter", "intra"):
        n_col = "n_persons" if scope == "all" else f"n_persons_{scope}"
        mean = commute["mean_km"].values if scope == "all" else np.full(len(commute), np.nan)
        block = _block(commute, n_col, f"emd_noise_95_{scope}", f"share_{scope}_",
                       f"share_{scope}_shrunk_", labels_work, mean)
        out.append(("commute", scope, block, labels_work))
    sensitivity = T.load_commute_sensitivity(folder)
    for variant, sub in sensitivity.groupby("variant", sort=False):
        block = _block(sub, "n_persons", "emd_noise_95", "share_", "share_shrunk_", labels_work,
                       np.full(len(sub), np.nan))
        out.append(("sensitivity", variant, block, labels_work))
    education = T.load_education_targets(folder)
    for level, sub in education.groupby("education_level", sort=False):
        without_shrunk = sub[[f"share_shrunk_{lbl}" for lbl in T.EDUCATION_BAND_LABELS]].isna().any(axis=1)
        block = _block(sub, "n_persons", "emd_noise_95", "share_", "share_shrunk_", T.EDUCATION_BAND_LABELS,
                       sub["mean_km"].values, withheld=(sub[WITHHELD_COLUMN].astype(bool) | without_shrunk).values)
        out.append(("education", level, block, T.EDUCATION_BAND_LABELS))
    return out


def _compare_block(table, scope, plain, corrected, labels):
    keys_plain = list(zip(plain["level_geo"], plain["code"]))
    keys_corr = list(zip(corrected["level_geo"], corrected["code"]))
    if keys_plain != keys_corr:
        raise ValueError(f"{table}/{scope}: the two arms do not have the same rows")
    rows = []
    for p, c in zip(plain.itertuples(index=False), corrected.itertuples(index=False)):
        if p.n_persons != c.n_persons:
            raise ValueError(
                f"{table}/{scope} {p.level_geo} {p.code}: person counts differ between arms "
                f"({p.n_persons} plain, {c.n_persons} corrected); the weight must not change the sample")
        if p.source != c.source:
            raise ValueError(f"{table}/{scope} {p.level_geo} {p.code}: source differs ({p.source}, {c.source})")
        keys = {"table": table, "scope_or_level": scope, "level_geo": p.level_geo, "code": p.code, "source": p.source,
                "n_persons": p.n_persons}
        if p.withheld or c.withheld:
            rows.append({**keys, WITHHELD_COLUMN: True})       # every value stays empty
            continue
        emd_raw = T.emd_on_shares(p.raw, c.raw) if p.n_persons > 0 else float("nan")
        emd_shrunk = T.emd_on_shares(p.shrunk, c.shrunk)
        diff = c.shrunk - p.shrunk
        i_max = int(np.argmax(np.abs(diff)))
        ratio = emd_shrunk / p.noise_95 if p.noise_95 > 0 else float("nan")
        rows.append({
            **keys,
            "noise_95": p.noise_95,
            "emd_raw": emd_raw,
            "emd_shrunk": emd_shrunk,
            "emd_shrunk_over_noise": ratio,
            "max_change_pp": 100.0 * abs(float(diff[i_max])),
            "max_change_band": labels[i_max],
            "mean_km_plain": p.mean_km,
            "mean_km_corrected": c.mean_km,
            WITHHELD_COLUMN: False,
        })
    return rows


def _check_arm(folder: Path, corrected: bool):
    """Raise unless the header of every compared table in ``folder`` fits the arm it is passed as."""
    for name in COMPARED_TABLES:
        with open(folder / name, encoding="utf-8") as handle:
            names_factors = any(line.startswith(SCHOOL_FACTOR_HEADER) for line in handle)
        if names_factors != corrected:
            raise ValueError(
                f"{name} in the {'--corrected-dir' if corrected else '--plain-dir'} folder "
                f"{'names a' if names_factors else 'does not name the'} school factor file in its header; the plain arm "
                "is written with --plain-weight, the corrected arm without it (same folder twice, or swapped?)")


def compare_arms(plain_dir, corrected_dir) -> pd.DataFrame:
    """Compare the commute, sensitivity and education tables of two target folders row by row.

    The noise floor (``noise_95``) is the plain arm's bootstrap value. Raises ValueError when the
    two arms differ in rows, in source, or in person count of any row, or when the header of a table does
    not fit its arm. A row withheld in an input table has no values and ``values_withheld`` true.
    """
    _check_arm(Path(plain_dir), corrected=False)
    _check_arm(Path(corrected_dir), corrected=True)
    plain_blocks = _blocks(Path(plain_dir))
    corrected_blocks = _blocks(Path(corrected_dir))
    if [b[:2] for b in plain_blocks] != [b[:2] for b in corrected_blocks]:
        raise ValueError("the two arms do not have the same tables and scopes")
    rows = []
    for (table, scope, plain, labels), (_, _, corrected, _) in zip(plain_blocks, corrected_blocks):
        rows.extend(_compare_block(table, scope, plain, corrected, labels))
    result = pd.DataFrame(rows, columns=OUT_COLUMNS + [WITHHELD_COLUMN])
    logger.info("[compare_srv_distance_target_weights] %d rows, %d of them not compared because an input table withholds "
                "them (%s)", len(result), int(result[WITHHELD_COLUMN].sum()), ", ".join(f"{t} {int((result['table'] == t).sum())}"
                                       for t in ("commute", "sensitivity", "education")))
    return result


def withhold_small_rows(result: pd.DataFrame) -> pd.DataFrame:
    """``result`` with the rows below ten persons marked in ``values_withheld`` too; a marked row keeps only
    :data:`KEY_COLUMNS`.

    The education rows lose :data:`MEAN_COLUMNS` whatever their size (see the module docstring)."""
    small = result["n_persons"].between(1, MIN_DISCLOSURE_HOUSEHOLDS - 1)
    withheld = small | result[WITHHELD_COLUMN]
    values = [column for column in OUT_COLUMNS if column not in KEY_COLUMNS]
    published = result.assign(**{column: result[column].mask(withheld) for column in values}, values_withheld=withheld)
    published.loc[published["table"] == "education", MEAN_COLUMNS] = np.nan
    logger.info("[compare_srv_distance_target_weights] values withheld in %d of %d rows (%d with fewer than %d persons)",
                int(withheld.sum()), len(result), int(small.sum()), MIN_DISCLOSURE_HOUSEHOLDS)
    return published


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _header_lines(plain_dir: Path, corrected_dir: Path, result: pd.DataFrame, run_date: str):
    lines = [
        f"# Script: {SCRIPT_NAME}",
        f"# Date: {run_date}",
        "# Purpose: measurement of a weighting choice (plain vs school-corrected SrV weight), "
        "not a validation of the targets.",
        f"# Weight plain arm: {WEIGHT_PLAIN}",
        f"# Weight corrected arm: {WEIGHT_CORRECTED}",
        "# Units: band shares as fractions 0-1; emd_* normalised to [0, 1]; max_change_pp in "
        "percentage points; mean_km in km; noise_95 = bootstrap 95th percentile of the plain arm.",
        "# Selection: all rows of the commute (scopes all, inter, intra), sensitivity (all variants) "
        "and education tables; none excluded.",
    ]
    for label, folder in (("plain", plain_dir), ("corrected", corrected_dir)):
        for name in COMPARED_TABLES:
            lines.append(f"# Input {label}: {name} sha256={_sha256(folder / name)}")
    n_withheld = int(result["values_withheld"].sum())
    n_empty = int((result["n_persons"] == 0).sum())
    n_proxy = int((result["source"] != "srv").sum())
    lines.append(f"# Rows: {len(result)}; rows with 0 persons kept (emd_raw empty): {n_empty}; "
                 f"rows from the Wolfsburg proxy (source column, Wolfsburg not surveyed): {n_proxy}")
    n_small = int(result["n_persons"].between(1, MIN_DISCLOSURE_HOUSEHOLDS - 1).sum())
    lines.append(f"# Withheld: {n_withheld} rows keep their keys and n_persons; every value derived from distances is empty "
                 f"and values_withheld is True: {n_small} rows with 1 to {MIN_DISCLOSURE_HOUSEHOLDS - 1} persons (hence fewer "
                 f"than {MIN_DISCLOSURE_HOUSEHOLDS} households) and {n_withheld - n_small} further education rows whose values "
                 f"or shrunk shares are withheld in the input table (rule in the header of {T.EDUCATION_TABLE}).")
    lines.append("# Means: mean_km_plain and mean_km_corrected are empty in every education row, because education levels "
                 "and areas overlap and the mean of a withheld row could be approximated from its neighbours.")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plain-dir", type=Path, required=True)
    parser.add_argument("--corrected-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--date", default=date.today().isoformat(), help="ISO date written in the header")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    result = withhold_small_rows(compare_arms(args.plain_dir, args.corrected_dir))
    header = _header_lines(args.plain_dir, args.corrected_dir, result, args.date)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(line + "\n" for line in header))
        result.to_csv(fh, index=False, lineterminator="\n")
    logger.info("[compare_srv_distance_target_weights] wrote %d rows to %s", len(result), args.out.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
