"""Compare each control's realised synthetic shares against its target, per geo
cell, and summarise the deviations (PopulationSim-style)."""
from __future__ import annotations

import logging
import numpy as np
import pandas as pd

LOGGER = logging.getLogger("braunschweig.analysis.control_validation")


def evaluate_control(control, frames, geo, data_path: str) -> pd.DataFrame:
    """Return the long deviation table for one control, or an empty frame
    (logged) when the control has no target or no realised data."""
    realized = control.realized(frames, geo)
    if realized.empty:
        LOGGER.warning("control %s: no realised data; skipped", control.name)
        return pd.DataFrame()
    if control.target is None:
        LOGGER.info("control %s: descriptive only (no target); deviation not computed",
                    control.name)
        return pd.DataFrame()

    target = control.target(data_path)

    realized = realized.copy()
    realized["category"] = realized["category"].astype(str)
    target = target.copy()
    target["category"] = target["category"].astype(str)

    # Per-geo synthetic totals from the FULL realised frame (including any
    # categories not present in the target), so shares use a stable denominator
    # and zero-count target categories are not lost.
    totals = realized.groupby("geo_id")["synthetic_count"].sum()

    # No silent fallback: log synthetic (geo, category) cells that have no target
    # category (out-of-vocabulary). They stay in the `totals` denominator but
    # cannot be compared to a target, so they are excluded from the deviation.
    realized_cats = set(zip(realized["geo_id"], realized["category"]))
    target_cats = set(zip(target["geo_id"], target["category"]))
    oov = realized_cats - target_cats
    if oov:
        LOGGER.warning(
            "control %s: %d synthetic (geo, category) cell(s) have no matching "
            "target category and are excluded from the deviation; examples: %s",
            control.name, len(oov), sorted(oov)[:3],
        )

    # Restrict the target to geo cells that actually carry synthetic data, then
    # RIGHT-join so every target category is evaluated -- filling synthetic_count
    # = 0 where the synthetic population produced none (the key validation case
    # the previous inner join silently dropped).
    # No-silent-fallback rule: target geos WITHOUT any synthetic data are
    # excluded from the deviation (their per-geo shares would be 0/0). Log
    # them: an unexpectedly missing commune means an empty synthetic area,
    # which must be visible, not silently absent from the score.
    dropped_geos = sorted(set(target["geo_id"]) - set(totals.index))
    if dropped_geos:
        LOGGER.warning(
            "control %s: %d target geo(s) carry NO synthetic data and are "
            "excluded from the deviation; examples: %s",
            control.name, len(dropped_geos), dropped_geos[:3],
        )
    target = target[target["geo_id"].isin(totals.index)]
    merged = realized.merge(target, on=["geo_id", "category"], how="right")
    merged["synthetic_count"] = merged["synthetic_count"].fillna(0).astype(int)

    merged["geo_total"] = merged["geo_id"].map(totals)
    merged["synthetic_pct"] = 100.0 * merged["synthetic_count"] / merged["geo_total"]
    merged["target_pct"] = 100.0 * merged["target_share"]
    merged["target_count"] = merged["target_share"] * merged["geo_total"]
    merged["delta_pp"] = merged["synthetic_pct"] - merged["target_pct"]
    with np.errstate(divide="ignore", invalid="ignore"):
        merged["pct_diff"] = np.where(
            merged["target_count"] > 0,
            100.0 * (merged["synthetic_count"] - merged["target_count"]) / merged["target_count"],
            np.nan,
        )
    merged["control"] = control.name
    merged["family"] = control.family
    merged["geography"] = control.geography
    # fit_check / partially_independent / independent -- carried through to
    # quality_summary so fit checks are never graded as independent validation.
    merged["independence"] = getattr(control, "independence", "independent")
    return merged[[
        "control", "family", "geography", "independence", "geo_id", "category",
        "synthetic_count", "synthetic_pct", "target_pct", "target_count",
        "delta_pp", "pct_diff",
    ]]


def evaluate_all(registry, frames, geo, data_path: str) -> pd.DataFrame:
    parts = [evaluate_control(c, frames, geo, data_path) for c in registry]
    parts = [p for p in parts if not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def summarize(long: pd.DataFrame) -> pd.DataFrame:
    """One row per (control, family, category): n_cells + deviation statistics.
    STDEV is the population standard deviation (ddof=0) so a single-cell control
    is well defined (0)."""
    if long.empty:
        return pd.DataFrame()
    rows = []
    for (control, family, category), sub in long.groupby(["control", "family", "category"]):
        pd_ = sub["pct_diff"].to_numpy(dtype=float)
        pd_valid = pd_[~np.isnan(pd_)]
        dp = sub["delta_pp"].to_numpy(dtype=float)
        rows.append({
            "control": control, "family": family, "category": category,
            "n_cells": int(len(sub)),
            "mean_pct_diff": float(np.mean(pd_valid)) if pd_valid.size else np.nan,
            "stdev_pct_diff": float(np.std(pd_valid, ddof=0)) if pd_valid.size else np.nan,
            "rmse_pct_diff": float(np.sqrt(np.mean(pd_valid ** 2))) if pd_valid.size else np.nan,
            "mean_delta_pp": float(np.mean(dp)),
            "max_abs_delta_pp": float(np.max(np.abs(dp))),
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- coverage (issue #771)

COVERAGE_COLUMNS = ("control", "family", "measured", "reason", "persons_with_empty_values")
#: Both sides are named: evaluate_control also returns no rows when the realised values are fine but no target has the
#: same geography key. Its log line says which of the two it was.
REASON_NO_COMPARABLE_ROWS = "no comparable rows: no usable realised values or no matching target (see the log)"
REASON_COLUMNS_NOT_DECLARED = REASON_NO_COMPARABLE_ROWS + "; required columns not declared"


def _persons_with_empty_values(persons: pd.DataFrame, columns) -> int:
    """Persons with an empty value (missing, or an empty text) in at least one of the ``columns`` that exist."""
    empty = pd.Series(False, index=persons.index)
    for column in columns:
        if column not in persons.columns:
            continue
        values = persons[column]
        empty |= values.isna()
        if values.dtype == object:
            empty |= values.astype(str).str.strip() == ""
    return int(empty.sum())


def control_coverage(registry, long: pd.DataFrame, persons: pd.DataFrame) -> pd.DataFrame:
    """One row per control with a target: was it measured, why not, and how many persons have empty values.

    ``measured`` means the control has rows in ``long`` (the output of :func:`evaluate_all`, which has no columns at
    all when nothing was measured). The reason of a control that was not measured is ``"missing column(s): a, b"``
    when columns it declares in ``required_person_columns`` are absent from ``persons``; else
    :data:`REASON_NO_COMPARABLE_ROWS`, which names both the realised and the target side, because the rows alone do not
    tell them apart; a control that declares no columns gets :data:`REASON_COLUMNS_NOT_DECLARED`. A control without a target is descriptive, never expected to produce a
    deviation, and has no row.

    ``persons_with_empty_values`` (nullable integer) counts the persons with an empty value in at least one declared
    column that exists. A control that declares no columns (the general population validation) has no count at all
    (missing, blank in the CSV): "not checked" is not "0 empty values". A control with empty values can still be
    measured, because an extractor may class an empty value into a category (``_realized_employed`` counts an empty
    ``P_TAET`` as not employed); the count makes that visible without changing what "measured" means.
    """
    measured_names = set(long["control"]) if "control" in long.columns else set()
    rows = []
    for control in registry:
        if control.target is None:
            continue
        declared = tuple(getattr(control, "required_person_columns", ()))
        measured = control.name in measured_names
        reason = ""
        if not measured:
            missing = [column for column in declared if column not in persons.columns]
            if missing:
                reason = f"missing column(s): {', '.join(missing)}"
            else:
                reason = REASON_NO_COMPARABLE_ROWS if declared else REASON_COLUMNS_NOT_DECLARED
        rows.append({"control": control.name, "family": control.family, "measured": measured, "reason": reason,
                     "persons_with_empty_values": _persons_with_empty_values(persons, declared) if declared else None})
    table = pd.DataFrame(rows, columns=list(COVERAGE_COLUMNS))
    table["persons_with_empty_values"] = table["persons_with_empty_values"].astype("Int64")
    return table


def coverage_report(coverage: pd.DataFrame, n_persons: int) -> dict:
    """The coverage table as the ``control_coverage`` entry of ``report.json``.

    ``share`` is measured / expected as a fraction, ``None`` when no control is expected (no division by zero).
    ``empty_values`` lists every control with persons that have an empty value in a declared column, with their
    number and their share of all ``n_persons`` persons. ``empty_values_not_checked`` names the controls that
    declare no columns, for which the empty-value count does not exist (none for the PopulationSim controls).
    """
    expected = int(len(coverage))
    measured = int(coverage["measured"].sum()) if expected else 0
    not_measured = coverage[~coverage["measured"].astype(bool)]
    counts = coverage["persons_with_empty_values"]
    with_empty = coverage[counts.fillna(0) > 0]
    return {
        "measured": measured,
        "expected": expected,
        "share": measured / expected if expected else None,
        "not_measured": [{"control": row.control, "reason": row.reason} for row in not_measured.itertuples()],
        "empty_values": [{"control": row.control, "persons": int(row.persons_with_empty_values),
                          "share": int(row.persons_with_empty_values) / n_persons}
                         for row in with_empty.itertuples()],
        "empty_values_not_checked": [str(name) for name in coverage.loc[counts.isna(), "control"]],
    }


def coverage_markdown(coverage: pd.DataFrame, n_persons: int) -> list[str]:
    """The ``summary.md`` section of :func:`coverage_report`: the measured share, each unmeasured control, each
    control with empty values and the number of controls whose empty values were not checked."""
    report = coverage_report(coverage, n_persons)
    if report["expected"]:
        headline = (f"Controls measured: {report['measured']} of {report['expected']} "
                    f"({100 * report['share']:.1f} %)")
    else:
        headline = "Controls measured: 0 of 0 (no control with a target in the registry)"
    lines = ["## Control coverage", "", headline, ""]
    lines += [f"- not measured: `{row['control']}` ({row['reason']})" for row in report["not_measured"]]
    lines += [f"- empty values: `{row['control']}` ({row['persons']} of {n_persons} persons, "
              f"{100 * row['share']:.1f} %)" for row in report["empty_values"]]
    not_checked = len(report["empty_values_not_checked"])
    if not_checked:
        lines.append(f"- empty values not checked: {not_checked} control(s) without declared columns")
    if len(lines) > 4:
        lines.append("")
    return lines


def log_coverage(report: dict, label: str) -> None:
    """Log the coverage as an explicit rate: WARNING below 100 % or when a control has empty values, else INFO.

    Controls whose empty values were not checked (no declared columns) are counted, never reported as "none"; they
    are no reason to warn.
    """
    if not report["expected"]:
        LOGGER.info("[%s] control coverage: 0 of 0 controls expected (none with a target)", label)
        return
    empty = report.get("empty_values") or []
    not_checked = len(report.get("empty_values_not_checked") or [])
    level = logging.INFO if report["measured"] == report["expected"] and not empty else logging.WARNING
    if not_checked == report["expected"]:
        empty_text = f"empty values: not checked for {not_checked} of {report['expected']} controls"
    else:
        empty_text = "empty values in: " + ("; ".join(
            f"{row['control']} ({row['persons']} persons, {100 * row['share']:.1f} %)" for row in empty) or "none")
        if not_checked:
            empty_text += f" (not checked for {not_checked} of {report['expected']} controls)"
    LOGGER.log(level, "[%s] control coverage: measured %d of %d (%.1f %%); not measured: %s; %s", label,
               report["measured"], report["expected"], 100 * report["share"],
               "; ".join(f"{row['control']} ({row['reason']})" for row in report["not_measured"]) or "none",
               empty_text)
