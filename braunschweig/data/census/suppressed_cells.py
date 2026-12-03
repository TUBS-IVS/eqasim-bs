"""Estimate suppressed municipal workplace counts from the district residual (#709).

GENESIS 13111-01-03-5 suppresses a few small-municipality cells (marker ".") but publishes the
Landkreis total. The district total minus the disclosed municipal values is therefore the sum of
the suppressed cells of that Landkreis (the "residual"). This module splits the residual over the
suppressed cells in proportion to a prior count per cell.

ASSUMPTION (recorded in the ADR of part A of #709): the relative size of the suppressed cells is
the relative size of their most recent published workplace counts (the priors table). The
estimates are model inputs, not published statistics.

Pure pandas, no I/O: the reader (``braunschweig.data.census.employees``) and the release script of
the building potentials both call :func:`estimate_suppressed_cells`.
"""

from __future__ import annotations

from fractions import Fraction

import pandas as pd

# A positive residual in a Landkreis without any suppressed cell means the disclosed cells do not add
# up to the published total (a parse or scope problem, not a suppression). Warn on any, raise above
# this share of the district total. ASSUMPTION: a bound that separates rounding-sized gaps between
# publication levels from a broken table, not a literature value; the employees stage passes the config
# key braunschweig.employees_max_unexplained_residual_share (default this value).
UNEXPLAINED_RESIDUAL_RAISE_FRACTION: float = 0.01

LEDGER_COLUMNS = ["kreis", "ags", "district_total", "disclosed_sum", "residual",
                  "prior_value", "share", "estimate"]


def _largest_remainder(residual: int, priors: pd.Series) -> pd.Series:
    """Integer split of ``residual`` proportional to ``priors``, summing exactly to ``residual``.

    Exact rational arithmetic (no float rounding at the floor); the units left after flooring go to
    the largest fractional remainders, ties to the lower AGS.
    """
    exact = {ags: Fraction(float(prior)) for ags, prior in priors.items()}
    total_prior = sum(exact.values())
    shares = {ags: value * residual / total_prior for ags, value in exact.items()}
    floors = {ags: int(share) for ags, share in shares.items()}  # shares are >= 0
    leftover = residual - sum(floors.values())
    order = sorted(shares, key=lambda ags: (-(shares[ags] - floors[ags]), ags))
    for ags in order[:leftover]:
        floors[ags] += 1
    return pd.Series(floors)


def estimate_suppressed_cells(municipal: pd.DataFrame, district_totals: pd.Series, priors: pd.DataFrame,
                              unexplained_residual_raise_fraction: float = UNEXPLAINED_RESIDUAL_RAISE_FRACTION
                              ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Fill every suppressed municipal cell from the residual of its district.

    ``municipal``: columns ``ags`` (8-digit string, one row per municipality), ``value`` (float, NaN
    where suppressed; NaN in a row that is not suppressed raises) and ``suppressed`` (bool).
    ``district_totals``: published totals indexed by the 5-digit Kreis code.
    ``priors``: columns ``ags`` and ``prior_value`` (> 0), one row per suppressed cell at least.
    ``unexplained_residual_raise_fraction``: a positive residual without a suppressed cell above this
    share of the district total raises (below it only warns).

    Returns ``municipal`` with an integer ``value`` in every suppressed row plus the bool column
    ``estimated``, and a ledger with one row per suppressed cell (``LEDGER_COLUMNS``).
    """
    municipal = municipal.reset_index(drop=True).copy()
    # A municipality listed twice (also one that only becomes a duplicate when a kreisfreie Stadt is
    # normalised to 8 digits) would be summed into the disclosed sum and shrink the residual.
    duplicated = municipal[municipal["ags"].duplicated(keep=False)]
    if len(duplicated):
        rows_by_ags = {ags: rows["value"].tolist() for ags, rows in duplicated.groupby("ags", sort=True)}
        raise RuntimeError(
            f"Duplicate municipal AGS after normalising the codes: {rows_by_ags} "
            f"(AGS: values of its rows, NaN for '.'); a municipality must have exactly one row, otherwise "
            f"its count would be summed into the district residual.")
    suppressed = municipal["suppressed"].astype(bool)
    no_value = municipal.loc[~suppressed & municipal["value"].isna(), "ags"]
    if len(no_value):
        by_kreis = {kreis: sorted(group) for kreis, group in no_value.groupby(no_value.str[:5], sort=True)}
        raise RuntimeError(
            f"Municipal cells that are empty or not a number (neither a count, nor the zero marker '-', "
            f"nor the suppression marker '.'), by Kreis: {by_kreis}. Read as 0 they would move their "
            f"count into the residual of the suppressed cells; correct the workbook, or set "
            f"braunschweig.employees_suppressed_cells = zero to count them as 0 (ADR-0215).")

    prior_by_ags = priors.set_index("ags")["prior_value"] if len(priors) else pd.Series(dtype=float)
    if prior_by_ags.index.duplicated().any():
        raise RuntimeError(f"Duplicate AGS in the suppressed-cell priors: "
                           f"{sorted(prior_by_ags.index[prior_by_ags.index.duplicated()].unique())}")

    # A suppressed cell needs a district total to take a residual from. A kreisfreie Stadt has none
    # (it is its own district), and a Landkreis whose total row is missing has none either.
    no_total = municipal.loc[suppressed & ~municipal["ags"].str[:5].isin(district_totals.index), "ags"]
    if len(no_total):
        raise RuntimeError(
            f"Suppressed cells {sorted(no_total)} have no district total to estimate a residual from "
            f"(a kreisfreie Stadt has no Landkreis total row, or the Landkreis row is missing from the "
            f"workbook). They are not estimated and not silently set to 0: correct the input, or set "
            f"braunschweig.employees_suppressed_cells = zero to count them as 0 (ADR-0215).")

    missing = sorted(set(municipal.loc[suppressed, "ags"]) - set(prior_by_ags.index))
    if missing:
        raise RuntimeError(
            f"Suppressed municipal cells without a prior value: {missing}. Add them to the "
            f"suppressed-cell priors table; refusing to estimate them from nothing.")
    used_priors = prior_by_ags.reindex(municipal.loc[suppressed, "ags"])
    if not (used_priors > 0).all():
        raise RuntimeError("Suppressed-cell priors must be > 0, got: "
                           f"{used_priors[~(used_priors > 0)].to_dict()}")

    municipal["kreis"] = municipal["ags"].str[:5]
    estimates = pd.Series(dtype=int)
    ledger_rows = []
    for kreis, group in municipal.groupby("kreis", sort=True):
        if kreis not in district_totals.index:
            continue  # no suppressed cell here (checked above): nothing to estimate or reconcile
        district_total = int(district_totals[kreis])
        cells = group[group["suppressed"]]
        disclosed_sum = int(group.loc[~group["suppressed"], "value"].sum())
        residual = district_total - disclosed_sum
        if residual < 0:
            raise RuntimeError(
                f"Kreis {kreis}: negative residual {residual} (district total {district_total} < "
                f"disclosed municipal sum {disclosed_sum}); the workbook is inconsistent or the "
                f"scope is wrong.")
        if cells.empty:
            if residual > 0:
                fraction = residual / district_total if district_total else 1.0
                print(f"[braunschweig.employees] WARNING: Kreis {kreis} has no suppressed cell but "
                      f"the district total exceeds the municipal sum by {residual} "
                      f"({100.0 * fraction:.2f}% of the district total).")
                if fraction > unexplained_residual_raise_fraction:
                    raise RuntimeError(
                        f"Kreis {kreis}: positive residual {residual} "
                        f"({100.0 * fraction:.2f}% of the district total) without any suppressed "
                        f"cell, above {100.0 * unexplained_residual_raise_fraction:.1f}% "
                        f"(braunschweig.employees_max_unexplained_residual_share).")
            continue
        cell_priors = prior_by_ags.reindex(cells["ags"])
        split = _largest_remainder(residual, cell_priors)
        total_prior = float(cell_priors.sum())
        estimates = pd.concat([estimates, split])
        for ags in sorted(cells["ags"]):
            ledger_rows.append({
                "kreis": kreis, "ags": ags, "district_total": district_total,
                "disclosed_sum": disclosed_sum, "residual": residual,
                "prior_value": float(cell_priors[ags]),
                "share": float(cell_priors[ags]) / total_prior,
                "estimate": int(split[ags]),
            })

    ledger = pd.DataFrame(ledger_rows, columns=LEDGER_COLUMNS)
    municipal["estimated"] = suppressed
    filled = municipal["value"].copy()
    filled[suppressed] = municipal.loc[suppressed, "ags"].map(estimates)
    municipal["value"] = filled.astype("int64")
    return municipal.drop(columns="kreis"), ledger
