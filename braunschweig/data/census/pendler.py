"""BA Pendleratlas (employment statistics): Kreis-to-Kreis OD matrix for ZGB-8.

Source
------
``statistik.arbeitsagentur.de`` — two CSV exports, each requested for ALL
German Kreise:

    * ``statistik_pendler_*412.csv`` — *Einpendler* (own side = workplace).
    * ``statistik_pendler_*430.csv`` — *Auspendler* (own side = residence).
    * Gebietsstand June 2025, Datenstand January 2026.
    * Unit: ``sozialversicherungspflichtig Beschäftigte`` (SvB), counted
      at the workplace.

Output schema
-------------
A long ``DataFrame`` with one row per ordered Kreis pair::

    orig_ars  str  5-digit ARS of the residence Kreis
    dest_ars  str  5-digit ARS of the workplace Kreis
    flow      int  SvB commuter count

A flow below 10 persons is not published per Kreis: the BA pools it as
"Übrige" into the next higher level. ``braunschweig.pendler_share_out_pooled_flows``
(default on) shares these persons out among the unnamed Kreise (module
``pendler_pooled``, ADR-0287) for every pair with a side in the region, so a
flow below 10 in the output is an ESTIMATE. Off: only the named flows, and the
pooled persons are lost.

The Kreis level is chosen because the BA does not publish a
Gemeinde-to-Gemeinde matrix (privacy / small-cell suppression).

Downstream consumers
--------------------
* Validation of the gravity-model output
  (``braunschweig.gravity.model``) after aggregation to the Kreis level.
* Row-sum calibration of the gravity model: scale Gemeinde-level flows
  so that their Kreis aggregates match the BA totals.
* Workplace-sampling weights for synthetic commuters crossing the ZGB
  boundary (e.g. external inbound to Hannover).

The two source files name the same pairs, once in each export. Deduplication keeps the larger of the two flows
(see ``execute``); self-loops are dropped.
"""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.census import pendler_pooled as _pendler_pooled

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136).
_HELPER_MODULES = (_pendler_pooled,)
_DEFERRED_HELPER_MODULE_NAMES = ()

#: Persons stated, named, shared out and lost per direction, written into the stage directory.
REPORT_FILE_NAME = "pendler_report.json"
KEY_SHARE_OUT_POOLED_FLOWS = "braunschweig.pendler_share_out_pooled_flows"
#: Share of the pooled persons without room in any unnamed Kreis above which the stage fails: the exports then
#: contradict the BA rule (fewer than 10 per unnamed Kreis). ASSUMPTION: a guard, not a reference value.
MAX_SHARE_WITHOUT_ROOM = 0.05
#: Share of the pooled persons placed in pairs the IPF leaves at zero (the fallback, in effect an equal split) above
#: which the stage warns, and above which it fails because the fit no longer decides. ASSUMPTION: guards.
WARN_SHARE_WITHOUT_IPF_SUPPORT = 0.05
MAX_SHARE_WITHOUT_IPF_SUPPORT = 0.5
#: Persons missing beyond the known gaps, as a share of the pooled persons (stated minus named), above which the
#: stage warns. It leaves room for the rounding of every BA row to tens. ASSUMPTION: a guard.
WARN_SHARE_UNEXPLAINED = 0.10

# Data columns following the 4 ID columns (unit: persons).
NUMERIC_COLUMNS = ["total", "male", "female", "de", "foreign", "apprentice"]

# Share of rows dropped as suppressed ("." / "-" / unparsable total) above
# which the rate line is prefixed ``WARNING`` (audit D, P9-F5). Aggregate rows
# are expected in every export and are reported but never warned about.
FALLBACK_WARN_FRACTION: float = 0.05


def _read_raw(path: str, orientation: str) -> pd.DataFrame:
    """Read every row of one BA Pendler CSV as text, columns named by origin and destination.

    orientation == 'ein'  => own side = destination (workplace)
    orientation == 'aus'  => own side = origin (residence)
    """
    raw = pd.read_csv(
        path,
        sep=";",
        skiprows=10,
        encoding="utf-8",
        dtype=str,
    )

    if len(raw.columns) != 10:
        raise RuntimeError(
            f"Unexpected column count in {path}: got {len(raw.columns)}"
        )

    if orientation == "ein":
        # File layout: Arbeitsort;RS;Wohnort;RS;data...
        raw.columns = [
            "dest_name", "dest_ars",
            "orig_name", "orig_ars",
        ] + NUMERIC_COLUMNS
    elif orientation == "aus":
        # File layout: Wohnort;RS;Arbeitsort;RS;data...
        raw.columns = [
            "orig_name", "orig_ars",
            "dest_name", "dest_ars",
        ] + NUMERIC_COLUMNS
    else:
        raise ValueError(orientation)
    return raw


def _read_one(path: str, orientation: str) -> pd.DataFrame:
    """The NAMED Kreis-to-Kreis flows of one BA Pendler CSV (see :func:`_read_raw`)."""
    return _named_flows(_read_raw(path, orientation), path, orientation)


def _named_flows(raw: pd.DataFrame, path: str, orientation: str) -> pd.DataFrame:
    """Rows between two named Kreise, with the rate of the rows left out."""
    # The other rows are of two kinds: totals of a Bundesland or
    # Regierungsbezirk, which would count people twice, and pooled remainders
    # ("031xx", "Übrige Kreise"), which hold people no named row contains
    # (shared out in ``pendler_pooled``). Both can have five characters, so a
    # plain length filter is not sufficient. We require all-digit ARS.
    kreis_mask = (
        raw["orig_ars"].str.fullmatch(r"\d{5}", na=False)
        & raw["dest_ars"].str.fullmatch(r"\d{5}", na=False)
    )
    df = raw[kreis_mask].copy()
    n_raw = len(raw)
    n_aggregate = int((~kreis_mask).sum())

    # Numeric conversion. German format: "68.380" means 68380 (thousand sep).
    for col in NUMERIC_COLUMNS:
        df[col] = pd.to_numeric(
            df[col].astype(str).str.replace(".", "", regex=False),
            errors="coerce",
        )

    n_before_suppressed = len(df)
    df = df.dropna(subset=["total"])
    n_suppressed = n_before_suppressed - len(df)
    df["total"] = df["total"].astype(int)

    # Fallback transparency (audit D, P9-F5): rows kept (primary) versus rows
    # dropped as BA aggregates or as suppressed / unparsable totals.
    suppressed_fraction = n_suppressed / n_before_suppressed if n_before_suppressed else 0.0
    tag = "WARNING " if suppressed_fraction > FALLBACK_WARN_FRACTION else ""
    print(
        "[braunschweig.data.census.pendler] {}{} ({}): kept {}/{} rows, "
        "dropped {} aggregate rows, dropped {} suppressed rows ({:.1f}% of "
        "Kreis rows)".format(
            tag, os.path.basename(path), orientation, len(df), n_raw,
            n_aggregate, n_suppressed, 100.0 * suppressed_fraction,
        )
    )

    df["source"] = orientation
    return df[["orig_ars", "dest_ars", "total", "source"]].rename(
        columns={"total": "flow"}
    )


def configure(context):
    context.config("data_path")
    context.config(
        "braunschweig.pendler_ein_path",
        "braunschweig/statistik_pendler_2026042493412.csv",
    )
    context.config(
        "braunschweig.pendler_aus_path",
        "braunschweig/statistik_pendler_2026042493430.csv",
    )
    context.config("braunschweig.political_prefix")
    context.config(KEY_SHARE_OUT_POOLED_FLOWS, True)


def _paths(context) -> tuple[str, str]:
    base = context.config("data_path")
    return (
        os.path.join(base, context.config("braunschweig.pendler_ein_path")),
        os.path.join(base, context.config("braunschweig.pendler_aus_path")),
    )


def execute(context) -> pd.DataFrame:
    path_ein, path_aus = _paths(context)

    raw_ein = _read_raw(path_ein, "ein")
    raw_aus = _read_raw(path_aus, "aus")
    df_ein = _named_flows(raw_ein, path_ein, "ein")
    df_aus = _named_flows(raw_aus, path_aus, "aus")

    # Concatenate. The two files overlap on ZGB↔ZGB pairs — the same pair
    # appears once in the *Einpendler* export (workplace-side view) and
    # once in the *Auspendler* export (residence-side view). The two
    # numbers are identical when both reports cover the full population,
    # so we deduplicate by keeping the maximum flow per ordered pair (a
    # safety against zero rows that the BA emits when the count falls
    # below the suppression threshold in only one of the two views).
    df = pd.concat([df_ein, df_aus], ignore_index=True)
    n_before_dedup = len(df)
    # A 0 in one view is the expected BA suppression artefact (see above); only two
    # different POSITIVE values for one pair are a genuine disagreement.
    n_differing_any = int(
        (df.groupby(["orig_ars", "dest_ars"])["flow"].nunique() > 1).sum()
    )
    n_conflicting = int(
        (df[df["flow"] > 0].groupby(["orig_ars", "dest_ars"])["flow"].nunique() > 1).sum()
    )
    n_zero_vs_positive = n_differing_any - n_conflicting
    # Only pairs present in BOTH exports (ZGB<->ZGB) can conflict; they are the
    # denominator of the conflict rate (a share of all pairs could never exceed the
    # warn threshold on real exports, where most pairs appear in one file only).
    n_in_both = int((df.groupby(["orig_ars", "dest_ars"]).size() > 1).sum())
    df = (
        df.groupby(["orig_ars", "dest_ars"], as_index=False)
          .agg(flow=("flow", "max"))
    )
    # Fallback transparency (audit D, P9-F5): the max-dedup is silent about how
    # many pairs it collapsed and how many of them disagreed between the files.
    n_collapsed = n_before_dedup - len(df)
    conflict_fraction = n_conflicting / n_in_both if n_in_both else 0.0
    # The two views should be identical (module docstring): ANY both-positive
    # disagreement is a warning, the rate only sizes it.
    tag = "WARNING " if n_conflicting > 0 else ""
    print(
        "[braunschweig.data.census.pendler] {}dedup: {} rows -> {} pairs "
        "({} collapsed by max, {} pairs with differing flows = {:.1f}% of the {} "
        "pairs present in both files)".format(
            tag, n_before_dedup, len(df), n_collapsed, n_conflicting,
            100.0 * conflict_fraction, n_in_both,
        )
    )
    print(
        "[braunschweig.data.census.pendler] dedup info: {} pairs with a zero in "
        "one view and a positive flow in the other (expected, not warned)".format(
            n_zero_vs_positive
        )
    )

    # Drop self-loops; they are always zero in the BA exports.
    df = df[df["orig_ars"] != df["dest_ars"]].copy()

    # Diagnostics: print inbound / outbound / intra-ZGB SvB totals against
    # the configured ZGB Kreis scope (``braunschweig.political_prefix``).
    scope = [str(p) for p in context.config("braunschweig.political_prefix")]
    df = _add_pooled_flows(context, df, raw_ein, raw_aus, scope)
    total_in = df.loc[df["dest_ars"].isin(scope), "flow"].sum()
    total_out = df.loc[df["orig_ars"].isin(scope), "flow"].sum()
    total_internal = df.loc[
        df["dest_ars"].isin(scope) & df["orig_ars"].isin(scope), "flow"
    ].sum()

    print(
        "[braunschweig.data.census.pendler] "
        "{:,} Kreis-to-Kreis flows | inbound to ZGB: {:,} | outbound: {:,} | "
        "intra-ZGB: {:,}".format(
            len(df),
            int(total_in),
            int(total_out),
            int(total_internal),
        )
    )

    return df[["orig_ars", "dest_ars", "flow"]]


def _add_pooled_flows(context, df_named, raw_ein, raw_aus, scope):
    """Append the shared-out pooled flows (switch on); log and report persons stated, named, shared out and missing."""
    share_out = bool(context.config(KEY_SHARE_OUT_POOLED_FLOWS))
    raw_ein = raw_ein.rename(columns={"orig_name": "other_name"})
    raw_aus = raw_aus.rename(columns={"dest_name": "other_name"})
    df, stats = df_named, {}
    if share_out:
        df_pooled, stats = _pendler_pooled.share_out_pooled_flows(raw_ein, raw_aus, scope)
        df = (pd.concat([df_named, df_pooled], ignore_index=True)
              .sort_values(["orig_ars", "dest_ars"]).reset_index(drop=True))

    report = {"share_out_pooled_flows": share_out,
              "ipf": {k: v for k, v in stats.items() if k.startswith("ipf_")}}
    failures = []
    for side, raw, own, other in (("outbound", raw_aus, "orig_ars", "dest_ars"),
                                  ("inbound", raw_ein, "dest_ars", "orig_ars")):
        totals = _pendler_pooled.stated_totals(raw, own, other).reindex(scope).fillna(0)
        by_kreis = pd.DataFrame({
            "stated": totals["stated"],
            "named": df_named.groupby(own)["flow"].sum().reindex(scope),
            "passed_on": df.groupby(own)["flow"].sum().reindex(scope),
        }).fillna(0).astype(int)
        persons = by_kreis.sum()
        detail = stats.get(side, {})
        # Persons of the BA total that reach no flow. A small difference of either sign is the rounding of every
        # BA row to tens on its own.
        report[side] = {
            "persons_stated": int(persons["stated"]),
            "persons_named": int(persons["named"]),
            "persons_shared_out": int(persons["passed_on"] - persons["named"]),
            "persons_not_shared_out": int(persons["stated"] - persons["passed_on"]),
            "persons_abroad": int(totals["abroad"].sum()),
            **detail,
            "by_kreis": by_kreis.to_dict(orient="index"),
        }
        numbers = report[side]
        without_room = detail.get("persons_without_room", 0)
        mixed = detail.get("persons_other_states_or_countries", 0)
        unnamed = detail.get("persons_unnamed", 0)
        without_support = detail.get("persons_placed_without_ipf_support", 0)
        support_gap = without_support / unnamed if unnamed else 0.0
        if share_out:
            # The mixed row explains a gap of any size up to its own (its split by state and country is unknown).
            missing = numbers["persons_not_shared_out"] - without_room
            unexplained = max(missing - mixed, -missing)
            warn = (support_gap > WARN_SHARE_WITHOUT_IPF_SUPPORT
                    or unexplained > WARN_SHARE_UNEXPLAINED * max(numbers["persons_stated"]
                                                                  - numbers["persons_named"], 0))
        else:
            warn = numbers["persons_not_shared_out"] > 0
        print(
            "[braunschweig.data.census.pendler] {}{}: {:,} persons stated by the BA, {:,} kept in named flows, {:,} "
            "pooled persons shared out ({:,} of them without IPF support = {:.1f}%), {:,} without room, {:,} not passed on "
            "(difference to the BA total){}".format(
                "WARNING " if warn else "", side, numbers["persons_stated"], numbers["persons_named"],
                numbers["persons_shared_out"], without_support, 100.0 * support_gap, without_room,
                numbers["persons_not_shared_out"], "" if share_out else "; sharing out is switched off"))
        if mixed:
            print("[braunschweig.data.census.pendler] {}: {:,} persons of the row that mixes small German states and "
                  "countries are not shared out".format(side, mixed))
        if without_room > MAX_SHARE_WITHOUT_ROOM * unnamed:
            failures.append(f"{without_room} of {unnamed} pooled {side} persons fit into no unnamed Kreis with fewer "
                            "than 10 persons each: the exports do not follow the BA pooling rule.")
        if support_gap > MAX_SHARE_WITHOUT_IPF_SUPPORT:
            failures.append(f"{without_support} of {unnamed} pooled {side} persons lie in pairs the IPF leaves at zero: "
                            "the two exports do not state the same pooled persons, so the fit cannot locate them.")
    if share_out:
        # Reported, no limit: the remainders cover all of Germany, and the rounding afterwards meets the remainders of
        # the region's own side whatever the fit misses.
        for name in ("out", "in"):
            stated = stats[f"ipf_persons_{name}_commuter_export"]
            missed = stats[f"ipf_persons_missed_{name}_commuter_export"]
            print("[braunschweig.data.census.pendler] IPF of the pooled flows misses the remainders of the {}-commuter "
                  "export by {:,.0f} of {:,.0f} persons ({:.1f}%, sum of absolute differences, all German Kreise)".format(
                      name, missed, stated, 100.0 * missed / stated if stated else 0.0))
        print("[braunschweig.data.census.pendler] the two exports contradict each other by {:,.0f} persons, summed over "
              "the pairs of home region and work region; every fit misses at least that many".format(
                  stats["ipf_persons_exports_contradict"]))
    if share_out and not stats["ipf_stands_still"]:
        print("[braunschweig.data.census.pendler] WARNING IPF of the pooled flows stopped after {} iterations, last "
              "change {:.3f} persons".format(stats["ipf_iterations"], stats["ipf_last_change_persons"]))
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    if failures:
        raise RuntimeError("[braunschweig.data.census.pendler] " + " ".join(failures))
    return df


def validate(context):
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    token["files"] = {name: synpp_tokens.input_file_sha256(path, "Pendler file")
                      for name, path in zip(("ein", "aus"), _paths(context))}
    return token
