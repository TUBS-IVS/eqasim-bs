"""Assemble the integerizer-quality outputs: per-control error split by zone status,
per-cell error summary, feasibility aggregation, and the writers (CSV / GPKG / md)."""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.integerizer_quality import cell_geometry

logger = logging.getLogger(__name__)


#: Zone statuses whose rounding met every constraint (sequential OPTIMAL, simultaneous OPTIMAL or FEASIBLE).
EXACT_STATUSES = ("optimal", "feasible")
#: Status source text of zones that take their ZENSUS1km parent's simultaneous rounding outcome.
PARENT_OUTCOME_SOURCE = "simultaneous ZENSUS1km roundings (parent outcome)"
#: ``level`` of the stratum rows that count sequentially integerized 100 m zones in a log with both formats.
SEQUENTIAL_LEVEL = "ZENSUS100m_sequential"
UPPER_LEVEL_COLUMNS = ["level", "n_roundings", "n_unsolved", "status_counts", "zone_shortfall", "row_shortfall"]


def build_outputs(error_long: pd.DataFrame, zones: pd.DataFrame, *, roundings: pd.DataFrame | None = None,
                  regiostar=None) -> dict:
    """Build the analysis output dict from the long error frame.

    Parameters
    ----------
    error_long:
        Long frame from ``cell_error.cell_error_table`` with columns
        ``[zensus100m, control, realised, target, abs_error, batch]`` and
        optionally ``KREIS``.
    zones:
        Zone feasibility frame from ``zone_feasibility.classify_zones`` (sequential runs).
    roundings:
        Simultaneous rounding calls from ``zone_feasibility.classify_simultaneous_roundings`` (the
        production runs log no per-100 m status): a 100 m zone without a sequential status in ``zones``
        takes the outcome of its ZENSUS1km parent's rounding, and the stratum table counts the rounding
        calls (plus, in a log with both formats, the sequential zones as level ``SEQUENTIAL_LEVEL``).

    Returns
    -------
    dict with keys:
        ``error_by_control``, ``cell_summary``, ``feasibility_by_batch``,
        ``error_by_kreis`` (real per-Kreis aggregation when KREIS available), ``status_summary``,
        ``status_source`` and ``upper_level_shortfalls``: per rounding level above ZENSUS1km (STAAT,
        KREIS) the number of calls, how many of them ended with a status other than OPTIMAL / FEASIBLE
        (``n_unsolved``), the calls per status word (``status_counts``, text) and the summed zone and row
        shortfalls, whose round-ups no zone status carries (empty without simultaneous roundings).
    """
    has_zones = not zones.empty
    use_roundings = roundings is not None and not roundings.empty
    # A zone's own sequential line wins; the parent outcome fills the zones without one (a log holds
    # both formats when a simultaneous call fell back to the sequential path).
    status = (zones[["zensus100m", "status"]].drop_duplicates("zensus100m") if has_zones
              else pd.DataFrame(columns=["zensus100m", "status"]))
    upper_level_shortfalls = pd.DataFrame(columns=UPPER_LEVEL_COLUMNS)
    if use_roundings:
        from braunschweig.analysis.integerizer_quality.zone_feasibility import (
            PARENT_LEVEL, SOLVED_ROUNDING_STATUSES, zone_status_from_roundings)
        without_line = error_long.loc[~error_long["zensus100m"].isin(status["zensus100m"]), "zensus100m"]
        if len(without_line):
            status = pd.concat(
                [status, zone_status_from_roundings(without_line, roundings)[["zensus100m", "status"]]],
                ignore_index=True)
        # Round-ups above ZENSUS1km change the parent weights the ZENSUS1km roundings place but reach
        # no zone status (the log does not say which sub-zones got them): count them for the summary.
        # A call that ended with another status than OPTIMAL / FEASIBLE is counted too: its parent went
        # to the fallback path, so its logged shortfall (also a zero) says nothing about its rounding.
        upper_level_shortfalls = (roundings[roundings["level"] != PARENT_LEVEL]
                                  .groupby("level")
                                  .agg(n_roundings=("geography", "size"),
                                       n_unsolved=("status", lambda words: int(
                                           (~words.isin(SOLVED_ROUNDING_STATUSES)).sum())),
                                       status_counts=("status", lambda words: ", ".join(
                                           f"{word} {n}" for word, n in sorted(words.value_counts().items()))),
                                       zone_shortfall=("zone_shortfall", "sum"),
                                       row_shortfall=("row_shortfall", "sum"))
                                  .reset_index()[UPPER_LEVEL_COLUMNS])
        n_upper_flagged = int(upper_level_shortfalls["zone_shortfall"].sum()
                              + upper_level_shortfalls["row_shortfall"].sum()
                              + upper_level_shortfalls["n_unsolved"].sum())
        (logger.warning if n_upper_flagged else logger.info)(
            "[integerizer_quality] roundings above %s (attributed to no zone): %s", PARENT_LEVEL,
            upper_level_shortfalls.to_dict("records"))
    status_source = {(True, False): "sequential per-zone lines",
                     (False, True): PARENT_OUTCOME_SOURCE,
                     (True, True): "sequential per-zone lines where a zone has one, else " + PARENT_OUTCOME_SOURCE,
                     (False, False): "none"}[(has_zones, use_roundings)]
    err = error_long.merge(status, on="zensus100m", how="left")
    err["status"] = err["status"].fillna("unknown")
    n_zones = int(err["zensus100m"].nunique())
    n_unknown = int(err.loc[err["status"] == "unknown", "zensus100m"].nunique())
    if status_source == "none":
        logger.warning("[integerizer_quality] the batch logs hold neither sequential zone lines nor "
                       "simultaneous rounding summaries: every zone status is unknown")
    else:
        (logger.warning if n_unknown else logger.info)(
            "[integerizer_quality] zone status (%s): known %d/%d zones, unknown %d",
            status_source, n_zones - n_unknown, n_zones, n_unknown)

    def _stats(group):
        a = group["abs_error"].to_numpy(dtype=float)
        return pd.Series({
            "n_cells": int(group["zensus100m"].nunique()),
            "mean_abs_error": float(np.mean(a)) if a.size else np.nan,
            "max_abs_error": float(np.max(a)) if a.size else np.nan,
            "p90_abs_error": float(np.percentile(a, 90)) if a.size else np.nan,
        })

    error_by_control = (err.groupby(["control", "status"]).apply(_stats)
                        .reset_index())

    cell_summary = (err.groupby("zensus100m")
                    .agg(total_abs_error=("abs_error", "sum"),
                         n_controls=("control", "nunique"))
                    .reset_index())
    smart = set(status.loc[status["status"] == "smart_rounded", "zensus100m"])
    cell_summary["is_smart_rounded"] = cell_summary["zensus100m"].isin(smart)

    # Attach KREIS to cell_summary when available in the error frame (carried from
    # synthetic_households by cell_error_table).  Do NOT mutate the caller's frame.
    kreis_col = "KREIS" if "KREIS" in error_long.columns else None
    if kreis_col is not None:
        cell_kreis = (error_long[["zensus100m", kreis_col]]
                      .drop_duplicates("zensus100m")
                      .rename(columns={kreis_col: "kreis"}))
        cell_summary = cell_summary.merge(cell_kreis, on="zensus100m", how="left")
    else:
        cell_summary = cell_summary.copy()
        cell_summary["kreis"] = None

    if use_roundings:
        feasibility_by_batch = (roundings.groupby(["batch", "level", "status"])
                                .agg(n_roundings=("geography", "size"),
                                     zone_shortfall=("zone_shortfall", "sum"),
                                     row_shortfall=("row_shortfall", "sum"))
                                .reset_index())
        if has_zones:
            # The sequential lines carry no shortfall figure: those cells stay empty, never zero.
            sequential = (zones.groupby(["batch", "status"]).size().rename("n_roundings").reset_index()
                          .assign(level=SEQUENTIAL_LEVEL))
            feasibility_by_batch = pd.concat([feasibility_by_batch, sequential], ignore_index=True)
            for column in ("zone_shortfall", "row_shortfall"):
                feasibility_by_batch[column] = feasibility_by_batch[column].astype("Int64")
    else:
        feasibility_by_batch = (zones.groupby("batch")["status"]
                                .value_counts().unstack(fill_value=0).reset_index())

    # Error per status group over all (cell, control) rows, and the exactly rounded group as a whole.
    groups = {name: err[err["status"] == name] for name in sorted(err["status"].unique())}
    groups["exactly_rounded"] = err[err["status"].isin(EXACT_STATUSES)]
    status_summary = pd.DataFrame([
        {"status": name, "n_cells": int(frame["zensus100m"].nunique()), "n_rows": int(len(frame)),
         "mean_abs_error": float(frame["abs_error"].mean()) if len(frame) else np.nan}
        for name, frame in groups.items()])

    # Real per-Kreis error aggregation from the cell_summary kreis column.
    if cell_summary["kreis"].notna().any():
        error_by_kreis = (cell_summary.dropna(subset=["kreis"])
                          .groupby("kreis")
                          .agg(
                              mean_total_abs_error=("total_abs_error", "mean"),
                              sum_total_abs_error=("total_abs_error", "sum"),
                              n_cells=("zensus100m", "nunique"),
                          )
                          .reset_index())
    else:
        logger.info(
            "[integerizer_quality] no KREIS column in error frame; "
            "error_by_kreis will be empty."
        )
        error_by_kreis = pd.DataFrame(
            columns=["kreis", "mean_total_abs_error", "sum_total_abs_error", "n_cells"])

    return {
        "error_by_control": error_by_control,
        "cell_summary": cell_summary,
        "feasibility_by_batch": feasibility_by_batch,
        "error_by_kreis": error_by_kreis,
        "status_summary": status_summary,
        "status_source": status_source,
        "upper_level_shortfalls": upper_level_shortfalls,
    }


def write_report(outputs: dict, output_dir, *, regiostar=None) -> None:
    out = Path(output_dir) / "integerizer_quality"
    out.mkdir(parents=True, exist_ok=True)
    outputs["error_by_control"].to_csv(out / "error_by_control.csv", index=False)
    outputs["feasibility_by_batch"].to_csv(out / "feasibility_by_stratum.csv", index=False)

    # Write the real per-Kreis breakdown (may be empty when KREIS absent).
    outputs["error_by_kreis"].to_csv(out / "error_by_kreis.csv", index=False)

    # GPKG: per-cell error map (operate on a copy to avoid mutating the caller's dict).
    cell_summary = outputs["cell_summary"].copy()
    gdf = cell_geometry.cells_geodataframe(cell_summary["zensus100m"].tolist(), target_epsg=25832)
    gdf = gdf.merge(cell_summary, on="zensus100m", how="left")
    gdf.to_file(out / "cell_error.gpkg", driver="GPKG")

    _write_summary_md(outputs, out)


def _write_summary_md(outputs: dict, out: Path) -> None:
    summary = outputs["status_summary"].set_index("status")

    def _mean(name):
        return summary.loc[name, "mean_abs_error"] if name in summary.index and summary.loc[name, "n_rows"] else None

    smart, exact = _mean("smart_rounded"), _mean("exactly_rounded")
    lines = ["# Integerizer / smart-rounding error analysis", "",
             f"Zone status source: {outputs['status_source']}.", ""]
    for name, row in summary.iterrows():
        mean = "n/a" if not row["n_rows"] else f"{row['mean_abs_error']:.3f}"
        lines.append(f"- mean abs error, {name} zones ({int(row['n_cells'])} cells): {mean}")
    if smart is not None and exact is not None:
        lines.append(f"- smart-rounding-attributable gap (smart_rounded minus exactly_rounded): {smart - exact:.3f}")
    else:
        missing = [n for n, v in (("smart_rounded", smart), ("exactly_rounded", exact)) if v is None]
        lines.append("- smart-rounding-attributable gap: unavailable (no " + " and no ".join(missing)
                     + " zones in this run; a missing group is not a zero gap)")
    parent_outcome = PARENT_OUTCOME_SOURCE in outputs["status_source"]
    if parent_outcome:
        lines.append("- Under the parent outcome, smart_rounded names EVERY 100 m zone of a 1 km parent whose "
                     "ZENSUS1km rounding left a zone or row shortfall: an upper bound on the zones the "
                     "ZENSUS1km round-ups changed, so the gap above is a property of those parents, not of "
                     "single zones.")
        lines.append(_upper_level_line(outputs["upper_level_shortfalls"]))
    lines += [
        "",
        "Error sources (only (a) is smart-rounding):",
        "- (a) integerizer smart-rounding = the smart_rounded vs exactly_rounded gap above"
        + (" (ZENSUS1km round-ups only; higher levels: see the line on the roundings above ZENSUS1km)."
           if parent_outcome else "."),
        "- (b) irreducible MiD-margin inconsistency (margins rounded to integer percent).",
        "- (c) IPU non-convergence (zones logged 'converged False iter 1000').",
        "",
        "Fit metric vs the run's OWN control inputs (not an external ground truth).",
    ]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def _upper_level_line(upper: pd.DataFrame) -> str:
    """Summary line on the roundings above ZENSUS1km: shortfall totals and calls per solver status.

    Zero is a stated number. The all-clear verdict needs both: no shortfall AND every call OPTIMAL or
    FEASIBLE (a call with another status logs a shortfall that says nothing about its rounding).
    """
    if upper.empty:
        return ("- Roundings above ZENSUS1km: no rounding line in the logs, so whether higher-level "
                "round-ups changed zones is unknown.")
    totals = "; ".join(f"{row.level} {int(row.n_roundings)} roundings, zone shortfall {int(row.zone_shortfall)}, "
                       f"row shortfall {int(row.row_shortfall)}, status {row.status_counts}"
                       for row in upper.itertuples(index=False))
    verdicts = []
    if (upper["zone_shortfall"] > 0).any() or (upper["row_shortfall"] > 0).any():
        verdicts.append("their round-ups reach no zone status, yet they change the parent weights the ZENSUS1km "
                        "roundings place: part of the smart-rounding error sits in the exactly_rounded group, "
                        "so the gap above understates it")
    n_unsolved = int(upper["n_unsolved"].sum())
    if n_unsolved:
        verdicts.append(f"{n_unsolved} rounding(s) ended with a status other than OPTIMAL / FEASIBLE: such a "
                        "parent is rounded by the fallback path, its logged shortfall says nothing about that "
                        "rounding and no zone status shows it, so rounding error of those parents may sit "
                        "unseen in the exactly_rounded group and the gap above may be too small")
    if not verdicts:
        verdicts.append("no shortfall there and every rounding ended OPTIMAL or FEASIBLE, so no higher-level "
                        "round-up is left out of the zone statuses")
    return f"- Roundings above ZENSUS1km ({totals}): {'; '.join(verdicts)}."
