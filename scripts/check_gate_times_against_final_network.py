"""Check the in-commuter gate times against the network the simulation finally drives on (ADR-0217).

``braunschweig.synthesis.incommuters`` times the car in-commuters on the enlarged, pre-cut network (the simulation's
network is cut with the finished population, so it cannot be an input of their synthesis) and keeps every
gate-workplace pair in ``incommuter_gate_times.csv``. This script builds the same lookup
(``braunschweig.data.cordon.network_times.GateTimeLookup``) on the network the preparation stage wrote, with the
entry links and start rules the pairs file holds, and searches the SAME pairs again.

Every pair gets an outcome: ``same`` (both links exist on the final network and a route was found), ``remapped`` (the
entry link or the snapped link is missing there and the search had to use another; the pair row names both), ``lost``
(a time upstream, none on the final network), ``gained`` (none upstream, one on the final network), ``neither`` (no
time on either network). The verdict is one for the region, over the driving agents (final entry mode ``car``) with a
time upstream; the rows per gate and realised district show where it fails locally.

Tolerance, set before any comparison is read (parameters, not literature values): of the driving agents with a time
upstream at most ``MAX_SHARE_LOST`` have none on the final network, and at least ``MIN_SHARE_WITHIN`` differ by at
most ``WITHIN_MINUTES``. The check covers the part from the gate to the site only; for ``entry_kind`` ``real_origin``
the simulation is not bound to the sampled gate, so the summary shows the two kinds apart; a driver with a
``direct_time_s`` (ADR-0262) does not depart by the checked part at all. Both sides are network
times to the workplace's snap link (``time_s`` of the pairs file and of the final search): the gap from the workplace
to that link (``work_gap_m``), which the stage adds to the departure, is excluded on both sides, so like is compared
with like.

Usage::

    python scripts/check_gate_times_against_final_network.py --pairs <incommuter_gate_times.csv>
        --report <incommuters_report.json> --final-network <prepared network.xml.gz> --out-dir <dir>
        [--population <population.xml.gz the preparation stage wrote>]

The snap rule (``max_snap_distance_m``, ``snap_excluded_highway_parts``) and the crossing penalty are read from the
stage's report, so the check searches exactly as the stage did and no second copy of those values exists. A ``same`` outcome means both searches
agree for the stage's snapped link; it does not mean the simulation's workplace sits on that link: the facility
placement of the preparation picks the link by its midpoint. With ``--population`` the check compares each pair's
snapped link with the link of the person's work activity in that file (``prepared_work_link_id``,
``work_link_agrees``) and reports the agreement in its own section, apart from the time verdict.

Writes ``gate_time_check.csv`` (one row per gate and realised district), ``gate_time_check_pairs.csv`` (one row per
pair with its outcome) and ``gate_time_check_summary.md`` to ``--out-dir``, and exits with status 1 for a
failed verdict (0 for a passed one or no verdict).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from braunschweig.data.cordon import network_times as T  # noqa: E402

logger = logging.getLogger(__name__)

#: Tolerance of the check (ADR-0217): parameters set before any comparison, not literature values.
MAX_SHARE_LOST, MIN_SHARE_WITHIN, WITHIN_MINUTES = 0.01, 0.95, 2.0

SAME, REMAPPED, LOST, GAINED, NEITHER = "same", "remapped", "lost", "gained", "neither"
TABLE_COLUMNS = ["gate_id", "realised_district", "n_driving_with_time", "n_same", "n_remapped", "n_lost", "n_gained",
                 "median_abs_diff_min", "p95_abs_diff_min", "share_lost", "share_within", "passed"]


def read_snap_rule(report_path: str) -> dict:
    """``max_snap_distance_m``, ``snap_excluded_highway_parts`` and ``crossing_penalty_s`` of the stage's
    ``incommuters_report.json``. A report from before ADR-0320 names no penalty: its times have none, so it is 0."""
    import json  # noqa: PLC0415

    with open(report_path, encoding="utf-8") as handle:
        gate_time = json.load(handle).get("gate_time", {})
    missing = [key for key in ("max_snap_distance_m", "snap_excluded_highway_parts") if key not in gate_time]
    if missing:
        raise ValueError(f"[check_gate_times] {os.path.basename(report_path)} has no {missing} under gate_time: it was "
                         "not written by the network gate time model")
    return {**{key: gate_time[key] for key in ("max_snap_distance_m", "snap_excluded_highway_parts")},
            "crossing_penalty_s": gate_time.get("crossing_penalty_s", 0.0)}


def search_final_network(pairs: pd.DataFrame, network_path: str, *, max_snap_distance_m: float,
                         snap_excluded_highway_parts, crossing_penalty_s: float = 0.0) -> pd.DataFrame:
    """The same pairs searched on ``network_path`` with the stage's snap rule: ``final_time_s``, ``final_reason``,
    ``final_entry_link_id``, ``final_snap_link_id`` per pair (index of ``pairs``). A gate whose entry link the cut
    removed starts on the car link nearest to its point (``gate_x``/``gate_y`` columns) under ``BOTH_ENDS`` (the
    nearest link may be the outbound twin) and is counted as ``remapped``."""
    node_xy, links = T.read_car_link_times(network_path, crossing_penalty_s=crossing_penalty_s)
    per_gate = pairs.drop_duplicates("gate_id").set_index("gate_id")
    gate_points = ({g: (float(r.gate_x), float(r.gate_y)) for g, r in per_gate.iterrows()}
                   if {"gate_x", "gate_y"} <= set(pairs.columns) else None)
    lookup = T.GateTimeLookup(node_xy, links, per_gate["entry_link_id"].astype(str).to_dict(),
                              max_snap_distance_m=max_snap_distance_m, start_rule=per_gate["start_rule"].to_dict(),
                              gate_points=gate_points, snap_excluded_highway_parts=snap_excluded_highway_parts)
    details = lookup.evaluate(pairs["gate_id"].to_numpy(dtype=object), pairs["work_x"].to_numpy(dtype=float),
                              pairs["work_y"].to_numpy(dtype=float))
    return pd.DataFrame({"final_time_s": details["time_s"].to_numpy(), "final_reason": details["reason"].to_numpy(),
                         "final_entry_link_id": details["start_link_id"].to_numpy(),
                         "final_snap_link_id": details["snap_link_id"].to_numpy()}, index=pairs.index)


#: Why a pair's work link could not be compared (``work_link_missing``): its person is not in the population file,
#: has no ``work`` activity in the selected plan, or that activity carries no ``link``.
NOT_IN_POPULATION, NO_WORK_ACTIVITY, NO_WORK_LINK = "not_in_population", "no_work_activity", "no_work_link"
_MISS_REASONS = (NOT_IN_POPULATION, NO_WORK_ACTIVITY, NO_WORK_LINK)


def read_work_links(population_path: str, person_ids) -> tuple[dict, dict]:
    """``(links, missing)`` for the persons in ``person_ids`` (compared as strings), streamed from a MATSim population
    file (plain or gzipped XML): ``links`` maps a person to the link of the first ``work`` activity of its selected
    plan; ``missing`` maps a person found in the file without such a link to ``NO_WORK_ACTIVITY`` or
    ``NO_WORK_LINK``. The preparation stage writes the file with the link of every activity's facility (eqasim
    ``LinkAssignment``)."""
    import gzip  # noqa: PLC0415
    import xml.etree.ElementTree as ElementTree  # noqa: PLC0415

    wanted = {str(pid) for pid in person_ids}
    links, missing = {}, {}
    opener = gzip.open if population_path.endswith(".gz") else open
    with opener(population_path, "rb") as handle:
        person_id, in_plan, root = None, False, None
        for event, element in ElementTree.iterparse(handle, events=("start", "end")):
            tag = element.tag
            if event == "start":
                if root is None:
                    root = element
                elif tag == "person":
                    person_id = element.get("id")
                    if person_id in wanted:
                        missing[person_id] = NO_WORK_ACTIVITY
                elif tag == "plan":
                    in_plan = element.get("selected", "yes") == "yes"
                elif (tag == "activity" and in_plan and person_id in wanted and person_id not in links
                      and element.get("type") == "work"):
                    if element.get("link"):
                        links[person_id] = element.get("link")
                        missing.pop(person_id, None)
                    else:
                        missing[person_id] = NO_WORK_LINK
            elif tag == "person":
                person_id = None
                root.clear()          # stream: drop the finished persons, a full population does not fit in memory
    return links, missing


def compare_work_links(pairs: pd.DataFrame, work_links: dict,
                       missing: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """``prepared_work_link_id``, ``work_link_agrees`` and ``work_link_missing`` per pair, and their counts.

    The stage snaps a workplace to the car link nearest to it as a segment (ADR-0217, decision 5); eqasim's facility
    placement (``FacilityPlacement``) puts the workplace facility on the eligible link with the nearest midpoint, and
    the work activity takes that link. Both can differ for a workplace beside a long link. ``work_link_agrees`` is
    empty for a pair without a snapped link upstream or without a work link in the population; for the latter
    ``work_link_missing`` says why (``missing`` of :func:`read_work_links`, else ``NOT_IN_POPULATION``). Logs a
    WARNING with the counts when a pair misses its work link, and another when no pair could be compared at all (a
    wrong file). The time verdict does not use any of it."""
    missing = missing or {}
    pairs = pairs.copy()
    prepared = pairs["person_id"].map(lambda pid: work_links.get(str(pid)))
    snapped = pairs["snap_link_id"]
    compared = snapped.notna() & prepared.notna()
    unmatched = snapped.notna() & prepared.isna()
    pairs["prepared_work_link_id"] = prepared
    pairs["work_link_agrees"] = pd.Series(np.where(compared, snapped.astype(str) == prepared.astype(str), None),
                                          index=pairs.index, dtype=object)
    reasons = [missing.get(str(pid), NOT_IN_POPULATION) for pid in pairs["person_id"]]
    pairs["work_link_missing"] = pd.Series(np.where(unmatched, reasons, None), index=pairs.index, dtype=object)
    n_compared = int(compared.sum())
    n_agree = int((pairs.loc[compared, "work_link_agrees"] == True).sum())  # noqa: E712
    counts = {"n_snapped": int(snapped.notna().sum()), "n_compared": n_compared, "n_agree": n_agree,
              "share_agree": n_agree / n_compared if n_compared else np.nan,
              **{f"n_{reason}": int((pairs["work_link_missing"] == reason).sum()) for reason in _MISS_REASONS}}
    n_unmatched = int(unmatched.sum())
    if n_unmatched:
        logger.warning("[check_gate_times] %d of %d in-commuters with a snapped link have no work link in the "
                       "population: %s", n_unmatched, counts["n_snapped"], _miss_text(counts))
    if counts["n_snapped"] and not n_compared:
        logger.warning("[check_gate_times] no work link was compared: none of the %d in-commuters with a snapped "
                       "link has one in the population (a wrong population file?)", counts["n_snapped"])
    return pairs, counts


def _miss_text(counts: dict) -> str:
    return (f"not in the population {counts['n_' + NOT_IN_POPULATION]}, no work activity "
            f"{counts['n_' + NO_WORK_ACTIVITY]}, work activity without a link {counts['n_' + NO_WORK_LINK]}")


def _work_link_lines(pairs: pd.DataFrame | None, counts: dict | None) -> list:
    lines = ["", "## Work link of the prepared scenario", "",
             "Separate from the time verdict: the stage snaps a workplace to the nearest car link as a segment, the "
             "facility placement of the preparation to the eligible link with the nearest midpoint.", ""]
    if counts is None:
        return lines + ["The work link comparison was not run (no `--population`).", ""]
    if counts["n_snapped"] and not counts["n_compared"]:
        return lines + [f"**No work link was compared**: none of the {counts['n_snapped']} in-commuters with a "
                        f"snapped link has a work link in the population file (a wrong file?); {_miss_text(counts)}.",
                        ""]
    lines.append(f"The work link agrees for {counts['n_agree']} of {counts['n_compared']} in-commuters with a snapped "
                 f"link found in the prepared population ({counts['share_agree']:.4f}); {_miss_text(counts)}.")
    disagreeing = pairs[pairs["work_link_agrees"] == False]  # noqa: E712
    if len(disagreeing):
        lines += ["", "| person_id | gate_id | snap_link_id | prepared_work_link_id |", "|---|---|---|---|"]
        lines += [f"| {row.person_id} | {row.gate_id} | {row.snap_link_id} | {row.prepared_work_link_id} |"
                  for row in disagreeing.itertuples()]
    return lines + [""]


def _outcomes(pairs, final_time_s, final_reason):
    upstream_ok = (pairs["reason"].to_numpy(dtype=object) == T.OK)
    final_ok = (np.asarray(final_reason, dtype=object) == T.OK)
    remapped = np.zeros(len(pairs), dtype=bool)
    for upstream, final in (("entry_link_id", "final_entry_link_id"), ("snap_link_id", "final_snap_link_id")):
        if final in pairs.columns:
            remapped |= upstream_ok & final_ok & (pairs[upstream].astype(str).to_numpy()
                                                  != pairs[final].astype(str).to_numpy())
    return np.select([upstream_ok & final_ok & remapped, upstream_ok & final_ok, upstream_ok, final_ok],
                     [REMAPPED, SAME, LOST, GAINED], default=NEITHER)


def _rates(group: pd.DataFrame) -> dict:
    with_time = group[group["outcome"].isin([SAME, REMAPPED, LOST])]
    n = len(with_time)
    abs_diff = with_time["abs_diff_min"].dropna()
    share_lost = float((with_time["outcome"] == LOST).sum() / n) if n else np.nan
    share_within = float((abs_diff <= WITHIN_MINUTES).sum() / n) if n else np.nan
    return {"n_driving_with_time": n,
            **{f"n_{kind}": int((group["outcome"] == kind).sum()) for kind in (SAME, REMAPPED, LOST, GAINED)},
            "median_abs_diff_min": float(abs_diff.median()) if len(abs_diff) else np.nan,
            "p95_abs_diff_min": float(abs_diff.quantile(0.95)) if len(abs_diff) else np.nan,
            "share_lost": share_lost, "share_within": share_within,
            "passed": (None if not n else bool(share_lost <= MAX_SHARE_LOST and share_within >= MIN_SHARE_WITHIN))}


def annotate_outcomes(pairs: pd.DataFrame, final_time_s: np.ndarray, final_reason: np.ndarray) -> pd.DataFrame:
    """A copy of ``pairs`` with the per-pair ``outcome`` and the absolute difference ``abs_diff_min`` (minutes; only
    for ``same`` and ``remapped``)."""
    pairs = pairs.copy()
    pairs["outcome"] = _outcomes(pairs, final_time_s, final_reason)
    pairs["abs_diff_min"] = np.abs(np.asarray(final_time_s, dtype=float) - pairs["time_s"].to_numpy(dtype=float)) / 60.0
    pairs.loc[~pairs["outcome"].isin([SAME, REMAPPED]), "abs_diff_min"] = np.nan
    return pairs


def compare_gate_times(pairs: pd.DataFrame, final_time_s: np.ndarray,
                       final_reason: np.ndarray) -> tuple[pd.DataFrame, dict]:
    """Outcome per pair and the verdict (module docstring).

    ``pairs`` holds the columns of ``incommuter_gate_times.csv`` (optionally ``final_entry_link_id`` and
    ``final_snap_link_id`` to detect remapped links). Returns ``(table, verdict)``: ``table`` one row per gate and
    realised district over the driving agents (``TABLE_COLUMNS``); ``verdict`` the regional rates, ``passed``
    (``None`` without a driving agent with a time upstream), the gates that fail locally, and the rates per
    ``entry_kind`` (per-pair outcomes: :func:`annotate_outcomes`).
    """
    pairs = annotate_outcomes(pairs, final_time_s, final_reason)
    driving = pairs[pairs["final_entry_mode"] == "car"]
    rows = [{"gate_id": gate, "realised_district": district, **_rates(group)}
            for (gate, district), group in driving.groupby(["gate_id", "realised_district"], sort=True)]
    table = pd.DataFrame(rows, columns=TABLE_COLUMNS)
    verdict = _rates(driving)
    verdict["failing_gates"] = sorted({gate for gate, group in driving.groupby("gate_id")
                                       if _rates(group)["passed"] is False})
    verdict["by_entry_kind"] = {kind: _rates(group) for kind, group in driving.groupby("entry_kind", sort=True)}
    verdict.update(max_share_lost=MAX_SHARE_LOST, min_share_within=MIN_SHARE_WITHIN, within_minutes=WITHIN_MINUTES)
    return table, verdict


def summary_markdown(verdict: dict, table: pd.DataFrame, *, pairs_file: str = "", network_file: str = "",
                     work_link_pairs: pd.DataFrame | None = None, work_link_counts: dict | None = None) -> str:
    """The summary file's text; names files by their base name only. ``work_link_pairs`` and ``work_link_counts``
    (:func:`compare_work_links`; ``None``: not run) fill the section on the prepared scenario's work link."""
    lines = ["# In-commuter gate times on the simulation's network (ADR-0217)", ""]
    if pairs_file or network_file:
        lines += [f"- pairs: `{os.path.basename(pairs_file)}`", f"- final network: `{os.path.basename(network_file)}`"]
    lines += [f"- tolerance (parameters, set before the comparison): lost share <= {MAX_SHARE_LOST}, share within "
              f"{WITHIN_MINUTES} min >= {MIN_SHARE_WITHIN}", ""]
    if verdict["passed"] is None:
        lines.append("**no verdict**: no driving in-commuter has a time on the upstream graph.")
    else:
        lines.append(f"**verdict: {'passed' if verdict['passed'] else 'failed'}** over "
                     f"{verdict['n_driving_with_time']} driving in-commuters with an upstream time: lost share "
                     f"{verdict['share_lost']:.4f}, share within {WITHIN_MINUTES} min {verdict['share_within']:.4f}; "
                     f"same {verdict['n_same']}, remapped {verdict['n_remapped']}, lost {verdict['n_lost']}, "
                     f"gained {verdict['n_gained']}.")
        if verdict["failing_gates"]:
            lines.append(f"Gates failing locally: {', '.join(map(str, verdict['failing_gates']))}.")
    lines += ["", "## By entry kind", "",
              "For `real_origin` the simulation is not bound to the sampled gate: agreement of the two searches says "
              "nothing about that agent's whole way. The outside part (real home -> gate) is not checked, nor is the "
              "direct way home -> workplace, by which a driver with a `direct_time_s` departs (ADR-0262).", "",
              "Both sides are network times to the workplace's car link; the gap from the workplace to that link "
              "(`work_gap_m`) is excluded on both sides.", "", "| entry_kind | n | lost share | share within | passed |",
              "|---|---|---|---|---|"]
    for kind, rates in verdict["by_entry_kind"].items():
        lines.append(f"| {kind} | {rates['n_driving_with_time']} | {rates['share_lost']:.4f} | "
                     f"{rates['share_within']:.4f} | {rates['passed']} |")
    lines += ["", f"Rows per gate and realised district: `gate_time_check.csv` ({len(table)} rows)."]
    lines += _work_link_lines(work_link_pairs, work_link_counts)
    return "\n".join(lines)


def main(argv=None) -> int:
    """Runs the check (module docstring) and returns the process exit status: 1 for a failed verdict (a confirmed
    tolerance breach must stop a job running the check), 0 for a passed one or no verdict. The CSV and Markdown
    files are written in every case."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pairs", required=True, help="incommuter_gate_times.csv of the in-commuter stage")
    parser.add_argument("--final-network", required=True, help="network file the preparation stage wrote")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--report", required=True, help="incommuters_report.json of the same stage run (snap rule)")
    parser.add_argument("--population", default=None,
                        help="optional: population file the preparation stage wrote (prepared or routed plans), for "
                             "the comparison of each pair's snapped link with the person's work link there")
    args = parser.parse_args(argv)
    for path in (args.pairs, args.final_network, args.report, args.population):
        if path is not None and not os.path.isfile(path):
            raise FileNotFoundError(f"[check_gate_times] input file not found: {os.path.basename(path)}")
    pairs = pd.read_csv(args.pairs, dtype={"gate_id": str, "entry_link_id": str, "snap_link_id": str,
                                           "requested_district": str, "realised_district": str})
    final = search_final_network(pairs, args.final_network, **read_snap_rule(args.report))
    pairs = pd.concat([pairs, final], axis=1)
    table, verdict = compare_gate_times(pairs, final["final_time_s"].to_numpy(), final["final_reason"].to_numpy())
    details = annotate_outcomes(pairs, final["final_time_s"].to_numpy(), final["final_reason"].to_numpy())
    link_counts = None
    if args.population is not None:
        details, link_counts = compare_work_links(
            details, *read_work_links(args.population, details["person_id"]))
        logger.info("[check_gate_times] work link agrees for %d of %d in-commuters with a snapped link in the "
                    "prepared population; %s", link_counts["n_agree"], link_counts["n_compared"],
                    _miss_text(link_counts))
    os.makedirs(args.out_dir, exist_ok=True)
    table.to_csv(os.path.join(args.out_dir, "gate_time_check.csv"), index=False)
    details.to_csv(os.path.join(args.out_dir, "gate_time_check_pairs.csv"), index=False)
    with open(os.path.join(args.out_dir, "gate_time_check_summary.md"), "w", encoding="utf-8") as handle:
        handle.write(summary_markdown(verdict, table, pairs_file=args.pairs, network_file=args.final_network,
                                      work_link_pairs=details if link_counts else None,
                                      work_link_counts=link_counts))
    logger.info("[check_gate_times] verdict %s over %d driving in-commuters with an upstream time",
                verdict["passed"], verdict["n_driving_with_time"])
    return 1 if verdict["passed"] is False else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
