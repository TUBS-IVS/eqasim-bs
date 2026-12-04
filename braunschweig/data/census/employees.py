"""Employees-at-workplace per municipality from GENESIS 13111-01-03-5.

Used by `braunschweig.gravity.model`
as the attraction vector for the work-flow gravity model.

Input (XLSX) 13111-01-03-5 — SvB **am Arbeitsort** nach Geschlecht und
Nationalitaet (Gemeinden, Stichtag 30.06.):
    col 0  AGS (8-digit Gemeinde, or 5-digit kreisfreie Stadt, or aggregates)
    col 1  name
    col 2  all_total (Insgesamt, Insgesamt)
    col 3  all_male
    col 4  all_female
    col 5  foreign_total
    col 6  foreign_male
    col 7  foreign_female

Output schema:
    (commune_id, weight)
"""

import json
import os

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.census import suppressed_cells as _suppressed_cells
from braunschweig.data.census.suppressed_cells import estimate_suppressed_cells

# Helper whose code this stage runs: synpp hashes only this module's source, so the source of
# the estimator goes into the stage token (ADR-0136, ADR-0215). Without it an edit of the
# estimator would silently reuse the stage's cached attraction vector.
_HELPER_MODULES = (_suppressed_cells,)
_DEFERRED_HELPER_MODULE_NAMES = ()

# Kept equal to braunschweig.data.census.employment; same GENESIS policy.
GENESIS_SUPPRESSION_MARKERS = {".", "-"}
EMPLOYMENT_COERCE_WARN_FRACTION: float = 0.05
EMPLOYMENT_COERCE_RAISE_FRACTION: float = 0.50


# Stage report (written into context.path(), both modes): the counts of every step that drops, filters or
# replaces records, so a run keeps them after its console is gone.
REPORT_FILE_NAME = "employees_report.json"

# GENESIS marker of a cell withheld for confidentiality; "-" is a disclosed zero and stays 0.
SUPPRESSED_CELL_MARKER = "."
# "district_residual": estimate suppressed cells from the Landkreis total (default, #709);
# "zero": previous behaviour, every suppressed cell counts as 0.
SUPPRESSED_CELL_MODES = ("district_residual", "zero")

COLUMN_NAMES = [
    "ags", "name",
    "all_total", "all_male", "all_female",
    "foreign_total", "foreign_male", "foreign_female",
]

# An 8-digit AGS from the GENESIS export that does not match a ``commune_id``
# in the eqasim_common codes table is dropped by the inner merge below without
# any signal -- its SvB-Arbeitsort total simply disappears from the attraction
# vector. A small drop rate is expected (Gemeinde mergers / territorial
# reform lag between the two sources); a large one means the AGS scope
# filtering above is broken and the gravity model would run on an incomplete
# attraction vector.
EMPLOYEES_AGS_DROP_WARN_FRACTION: float = 0.02
EMPLOYEES_AGS_DROP_RAISE_FRACTION: float = 0.25


# Defaults of the two bounds of the district_residual mode (ADR-0215; ASSUMPTIONS, not literature values).
# This module owns them: configure() and scripts/prepare_workplace_potentials.py (when its config lacks the
# keys) both use these names. The estimated-cell share: largest share of the in-scope total that may rest on
# estimates. The unexplained residual: the bound of suppressed_cells, whose constant owns the value.
DEFAULT_MAX_ESTIMATED_WEIGHT_SHARE: float = 0.02
DEFAULT_MAX_UNEXPLAINED_RESIDUAL_SHARE: float = _suppressed_cells.UNEXPLAINED_RESIDUAL_RAISE_FRACTION


def configure(context):
    context.config("data_path")
    context.config("braunschweig.employees_path",
                   "braunschweig/13111-01-03-5.xlsx")
    context.config("braunschweig.employees_suppressed_cells", "district_residual")
    context.config("braunschweig.employees_suppressed_priors_path",
                   "braunschweig/svb/svb_workplace_suppressed_cell_priors.csv")
    context.config("braunschweig.employees_max_estimated_weight_share", DEFAULT_MAX_ESTIMATED_WEIGHT_SHARE)
    context.config("braunschweig.employees_max_unexplained_residual_share", DEFAULT_MAX_UNEXPLAINED_RESIDUAL_SHARE)
    context.stage("eqasim_common.spatial.codes")


def _coerce_int(series: pd.Series, column_name: str = "", stats: dict = None) -> pd.Series:
    """Coerce a GENESIS column to int, counting unexplained non-numeric cells.

    Mirrors ``braunschweig.data.census.employment._coerce_int``: "." and "-"
    are documented GENESIS suppression markers (coerce to 0 silently); any
    other non-numeric, non-empty cell is a parse failure that is counted,
    printed, warned about and, above the raise fraction, fatal. ``stats``, if given, receives the counts
    (cells, marker cells coerced to 0 by marker, empty cells, unexplained non-numeric cells).
    """
    numeric = pd.to_numeric(series, errors="coerce")
    text = series.astype(str).str.strip()
    unexplained_mask = numeric.isna() & ~text.isin(
        GENESIS_SUPPRESSION_MARKERS | {"", "nan", "None"}
    )
    unexplained_count = int(unexplained_mask.sum())
    total = len(series)
    if stats is not None:
        stats.update({"column": column_name, "cells": int(total),
                      "marker_dot_coerced_to_zero": int((numeric.isna() & (text == ".")).sum()),
                      "marker_dash_coerced_to_zero": int((numeric.isna() & (text == "-")).sum()),
                      "empty_coerced_to_zero": int((numeric.isna() & text.isin({"", "nan", "None"})).sum()),
                      "unexplained_non_numeric_coerced_to_zero": unexplained_count})
    if unexplained_count:
        fraction = unexplained_count / total if total else 0.0
        label = f" in column '{column_name}'" if column_name else ""
        print(f"[braunschweig.employees] _coerce_int{label}: {unexplained_count}/{total} "
              f"({100.0 * fraction:.1f}%) cells were non-numeric and NOT a recognised "
              f"GENESIS suppression marker ({sorted(GENESIS_SUPPRESSION_MARKERS)}); "
              f"coerced to 0 anyway, which silently masks a genuine parse failure.")
        if fraction >= EMPLOYMENT_COERCE_RAISE_FRACTION:
            raise RuntimeError(
                f"_coerce_int{label} coerced {100.0 * fraction:.1f}% of cells to 0 for "
                f"reasons other than the recognised GENESIS suppression markers (limit "
                f"{100.0 * EMPLOYMENT_COERCE_RAISE_FRACTION:.0f}%). This almost certainly "
                f"means the table format/column offsets changed -- refusing to continue "
                f"with a corrupted attraction vector."
            )
        if fraction >= EMPLOYMENT_COERCE_WARN_FRACTION:
            print(f"[braunschweig.employees] WARNING: _coerce_int{label} unexplained-zero "
                  f"rate {100.0 * fraction:.1f}% exceeds the "
                  f"{100.0 * EMPLOYMENT_COERCE_WARN_FRACTION:.0f}% threshold; verify the "
                  f"input table still matches the documented column layout.")
    return numeric.fillna(0).astype(int)


def read_municipal_rows(df_raw: pd.DataFrame, scope_kreise: set, valid_gemeinde_ags: set,
                        stats: dict = None,
                        read_district_totals: bool = True) -> tuple[pd.DataFrame, pd.Series]:
    """Split the raw workbook frame into the in-scope municipal rows and the district totals.

    Returns ``(municipal, district_totals)``. ``municipal`` has the columns ``ags`` (8-digit),
    ``value`` (float, NaN where the cell is the GENESIS marker "." and where it is empty or not a
    number) and ``suppressed`` (True for ".", so the "-" cells stay a disclosed zero and an empty or
    unparseable cell is a NaN that is not suppressed). ``district_totals`` holds the ``all_total`` of
    the 5-digit Landkreis rows in scope, indexed by the 5-digit code. Kreisfreie Staedte are normalised
    to 8 digits and come out as ordinary municipal rows.

    ``read_district_totals=False`` skips the checks of the Landkreis rows and returns an empty
    ``district_totals``: the mode ``zero`` never uses them and must behave as the reader did before
    ADR-0215 (no new raise). ``stats``, if given, receives the counts of the rows read, dropped and kept.
    """
    df = df_raw.dropna(subset=["ags"]).copy()
    n_rows_read = len(df_raw)
    n_rows_without_ags = n_rows_read - len(df)
    df["ags"] = df["ags"].astype(str).str.strip()

    # Keep only Gemeinde rows (8 digits) and kreisfreie Staedte (5 digits).
    # Aggregate levels (Bundesland=2, Regbz=3, Kreis=5) overlap with kreisfreie
    # (also 5-digit AGS) — distinguish by whether the 5-digit entry is in scope.
    # Normalize 5-digit kreisfreie AGS to 8-digit (BS 03101 -> 03101000). Only
    # a 5-digit AGS whose padded form is a real Gemeinde in the codes table is
    # a kreisfreie Stadt. Other 5-digit scope rows are LANDKREIS aggregate
    # totals; padding those fabricates non-existent AGS that the merge below
    # would drop and the loss accounting would misreport as lost SvB weight
    # (~27% on the full ZGB-8 scope -> spurious raise, #128 follow-up).
    mask_5digit_scope = (df["ags"].str.len() == 5) & df["ags"].isin(scope_kreise)
    mask_krfr = mask_5digit_scope & (df["ags"] + "000").isin(valid_gemeinde_ags)
    mask_district = mask_5digit_scope & ~mask_krfr
    n_aggregate_rows = int(mask_district.sum())
    if n_aggregate_rows:
        print(f"[braunschweig.employees] excluded {n_aggregate_rows} five-digit "
              f"Landkreis aggregate rows (Kreis totals, not Gemeinden)")

    district = df[mask_district]
    if read_district_totals:
        duplicated_kreise = sorted(district.loc[district["ags"].duplicated(keep=False), "ags"].unique())
        if duplicated_kreise:
            raise RuntimeError(f"Duplicate Landkreis total rows for Kreis {duplicated_kreise} in the "
                               f"workbook; a Kreis must have exactly one total row.")
        district_numeric = pd.to_numeric(district["all_total"], errors="coerce")
        if district_numeric.isna().any():
            raise RuntimeError(
                f"Landkreis total rows without a numeric all_total: "
                f"{sorted(district.loc[district_numeric.isna(), 'ags'])}")
        district_totals = pd.Series(district_numeric.astype("int64").to_numpy(),
                                    index=district["ags"].to_numpy())
    else:
        district_totals = pd.Series(dtype="int64")

    df.loc[mask_krfr, "ags"] = df.loc[mask_krfr, "ags"] + "000"

    # Restrict to 8-digit AGS inside ZGB scope.
    n_before_scope = len(df)
    df = df[
        (df["ags"].str.len() == 8)
        & df["ags"].str[:5].isin(scope_kreise)
    ].copy()

    coerce_stats = {}
    weight = _coerce_int(df["all_total"], column_name="all_total", stats=coerce_stats)
    cell_text = df["all_total"].astype(str).str.strip()
    suppressed = cell_text == SUPPRESSED_CELL_MARKER
    # A cell that is neither a number nor a GENESIS marker (empty, or text) has no known count: unlike
    # the disclosed zero "-" it must not enter the residual as 0. Its value stays NaN here; the residual
    # estimator raises on it, mode zero fills it with 0 as the reader always did.
    unknown = pd.to_numeric(df["all_total"], errors="coerce").isna() & ~cell_text.isin(GENESIS_SUPPRESSION_MARKERS)
    if stats is not None:
        stats.update({
            "rows_read": int(n_rows_read), "rows_without_ags_dropped": int(n_rows_without_ags),
            "landkreis_aggregate_rows_excluded": n_aggregate_rows,
            "kreisfreie_rows_normalised": int(mask_krfr.sum()),
            # rows that are neither a municipality in scope nor a Landkreis aggregate (other Kreise,
            # Bundeslaender, Regierungsbezirke, malformed AGS)
            "rows_outside_scope_dropped": int(n_before_scope - len(df) - n_aggregate_rows),
            "municipal_rows": int(len(df)),
            "dash_rows_kept_as_zero": int((cell_text == "-").sum()),
            "dot_cells_found": int(suppressed.sum()),
            "coerce_int": coerce_stats})
    municipal = pd.DataFrame({
        "ags": df["ags"].to_numpy(),
        "value": weight.astype(float).where(~(suppressed | unknown)).to_numpy(),
        "suppressed": suppressed.to_numpy(),
    })
    return municipal, district_totals


def check_estimated_weight_share(municipal: pd.DataFrame, limit: float, summary: dict = None) -> dict:
    """Log the share of the in-scope weight that rests on estimated cells and raise above ``limit``.

    ``municipal`` is the first output of ``estimate_suppressed_cells`` (``value``, ``estimated``);
    ``limit`` is the config key ``braunschweig.employees_max_estimated_weight_share``. The counts go into
    ``summary`` (a new dict when None) before any raise, so a stage report keeps them; it is returned.
    The stage and ``scripts/prepare_workplace_potentials.py`` share this bound.
    """
    summary = {} if summary is None else summary
    estimated_weight = float(municipal.loc[municipal["estimated"], "value"].sum())
    in_scope_weight = float(municipal["value"].sum())
    share = estimated_weight / in_scope_weight if in_scope_weight else 0.0
    summary.update({
        "cells_estimated": int(municipal["estimated"].sum()), "estimated_weight": estimated_weight,
        "in_scope_weight": in_scope_weight, "estimated_share": share, "limit_share": limit})
    print(f"[braunschweig.employees] suppressed municipal cells: "
          f"{int(municipal['estimated'].sum())}/{len(municipal)} rows estimated from the district residual, "
          f"estimated weight {estimated_weight:,.0f} of {in_scope_weight:,.0f} "
          f"({100.0 * share:.2f}%, limit {100.0 * limit:.1f}%)")
    if share > limit:
        raise RuntimeError(
            f"Estimated suppressed-cell weight is {100.0 * share:.1f}% of the in-scope "
            f"SvB Arbeitsort total (limit {100.0 * limit:.1f}%, "
            f"braunschweig.employees_max_estimated_weight_share). The attraction vector would "
            f"rest too much on estimates; check the priors table and the workbook scope.")
    return summary


def _read_priors(context) -> pd.DataFrame:
    path = os.path.join(context.config("data_path"),
                        context.config("braunschweig.employees_suppressed_priors_path"))
    if not os.path.exists(path):
        raise RuntimeError(f"Suppressed-cell priors table missing: {path}")
    priors = pd.read_csv(path, dtype={"ags": str})
    missing = {"ags", "prior_value"} - set(priors.columns)
    if missing:
        raise RuntimeError(f"Suppressed-cell priors table {path} lacks columns {sorted(missing)}")
    return priors


def execute(context):
    path = os.path.join(context.config("data_path"),
                        context.config("braunschweig.employees_path"))
    mode = context.config("braunschweig.employees_suppressed_cells")
    if mode not in SUPPRESSED_CELL_MODES:
        raise ValueError(f"braunschweig.employees_suppressed_cells must be one of "
                         f"{SUPPRESSED_CELL_MODES}, got {mode!r}")

    report = {"mode": mode, "completed": False}
    try:
        out = _execute(context, path, mode, report)
    except BaseException:
        # The stage's own failure must stay the raised exception: a report that cannot be written
        # is logged, not allowed to replace it.
        try:
            _write_report(context, report)
        except OSError as error:
            print(f"[braunschweig.employees] WARNING: could not write {REPORT_FILE_NAME} "
                  f"after the stage failed: {error}")
        raise
    report["completed"] = True
    _write_report(context, report)
    return out


def _write_report(context, report):
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)


def _execute(context, path, mode, report):
    df_raw = pd.read_excel(path, header=None, skiprows=8, names=COLUMN_NAMES)

    df_codes = context.stage("eqasim_common.spatial.codes")
    scope_kreise = set(df_codes["departement_id"].astype(str).unique())
    valid_gemeinde_ags = set(df_codes["ags"].astype(str))
    # Mode zero never uses the Landkreis totals: it must not raise on them (the previous reader did not).
    df, district_totals = read_municipal_rows(df_raw, scope_kreise, valid_gemeinde_ags, stats=report,
                                              read_district_totals=(mode == "district_residual"))

    n_suppressed = int(df["suppressed"].sum())
    if mode == "district_residual":
        df, ledger = estimate_suppressed_cells(
            df, district_totals, _read_priors(context),
            unexplained_residual_raise_fraction=context.config(
                "braunschweig.employees_max_unexplained_residual_share"))
        ledger.to_csv(os.path.join(context.path(), "suppressed_cells_ledger.csv"), index=False)
        report["suppressed_cells"] = {}
        check_estimated_weight_share(
            df, context.config("braunschweig.employees_max_estimated_weight_share"),
            summary=report["suppressed_cells"])
    else:
        report["suppressed_cells"] = {"cells_estimated": 0, "cells_coerced_to_zero": n_suppressed}
        print(f"[braunschweig.employees] suppressed municipal cells: {n_suppressed}/{len(df)} rows "
              f"coerced to 0 (braunschweig.employees_suppressed_cells = zero)")
        df["value"] = df["value"].fillna(0.0)

    df["weight"] = df["value"].astype("int64")

    # Map AGS (8-digit) -> ARS/commune_id (12-digit) via the codes table.
    df_codes_scope = df_codes[df_codes["departement_id"].astype(str).isin(scope_kreise)]
    rows_before = len(df)
    ags_before = set(df["ags"].unique())
    weight_before = df["weight"].sum()
    df = df.merge(
        df_codes_scope[["ags", "commune_id"]].astype(str),
        on="ags", how="inner",
    )

    ags_unmatched = sorted(ags_before - set(df["ags"].unique()))
    weight_after = df["weight"].sum()
    lost_weight = weight_before - weight_after
    report["ags_merge"] = {"rows_before": int(rows_before), "rows_matched": int(len(df)),
                           "ags_unmatched": len(ags_unmatched), "ags_unmatched_sample": ags_unmatched[:20],
                           "weight_before": float(weight_before), "weight_lost": float(lost_weight)}
    if weight_before == 0:
        # An all-zero (or empty) input would make the loss fraction 0/0 and
        # pass every check below with an empty attraction vector.
        raise RuntimeError(
            f"Employees input has zero total SvB Arbeitsort weight over {rows_before} "
            f"in-scope rows -- the file is empty, mis-parsed or outside the ZGB scope; "
            f"refusing to continue with an empty attraction vector."
        )
    lost_fraction = lost_weight / weight_before
    print(f"[braunschweig.employees] AGS->commune_id merge: {len(df)}/{rows_before} rows "
          f"matched, {len(ags_unmatched)} AGS unmatched, lost SvB Arbeitsort = "
          f"{lost_weight:,.0f} ({100.0 * lost_fraction:.2f}%)")
    if ags_unmatched:
        print(f"[braunschweig.employees] unmatched AGS (sample up to 20): "
              f"{ags_unmatched[:20]}")
    if lost_fraction >= EMPLOYEES_AGS_DROP_RAISE_FRACTION:
        raise RuntimeError(
            f"AGS->commune_id merge lost {100.0 * lost_fraction:.1f}% of the SvB "
            f"Arbeitsort total (limit {100.0 * EMPLOYEES_AGS_DROP_RAISE_FRACTION:.0f}%). "
            f"This implausibly high loss almost certainly means the eqasim_common codes "
            f"table does not cover the ZGB Gemeinden -- refusing to continue with a "
            f"corrupted attraction vector."
        )
    if lost_fraction >= EMPLOYEES_AGS_DROP_WARN_FRACTION:
        print(f"[braunschweig.employees] WARNING: AGS->commune_id merge dropped "
              f"{100.0 * lost_fraction:.2f}% of the SvB Arbeitsort total, above the "
              f"{100.0 * EMPLOYEES_AGS_DROP_WARN_FRACTION:.0f}% threshold. Verify the "
              f"eqasim_common codes table is complete for the ZGB scope.")

    df = df[["commune_id", "weight"]].copy()
    df["weight"] = df["weight"].astype(float)

    total = df["weight"].sum()
    report["output"] = {"communes": int(len(df)), "total_weight": float(total)}
    print(f"[braunschweig.employees] {len(df)} communes, "
          f"total SvB Arbeitsort = {total:,.0f}")

    return df


def validate(context):
    path = os.path.join(context.config("data_path"),
                        context.config("braunschweig.employees_path"))
    if not os.path.exists(path):
        raise RuntimeError(f"GENESIS 13111-01-03-5 XLSX missing: {path}")
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    # Content digests, not sizes: an edited cell of equal length must invalidate the cached
    # attraction vector, and a committed text file has another size in a CRLF and an LF checkout.
    token["files"] = {"employees_workbook": synpp_tokens.file_sha256(path)}
    # The priors table is read (and so hashed) only in the mode that uses it.
    if context.config("braunschweig.employees_suppressed_cells") == "district_residual":
        priors_path = os.path.join(context.config("data_path"),
                                   context.config("braunschweig.employees_suppressed_priors_path"))
        if not os.path.exists(priors_path):
            raise RuntimeError(f"Suppressed-cell priors table missing: {priors_path}")
        token["files"]["suppressed_cell_priors"] = synpp_tokens.text_file_sha256(priors_path)
    return token
