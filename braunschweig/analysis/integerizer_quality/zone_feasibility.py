"""Classify each 100m PopulationSim sub-zone by how the integerizer rounded it, from the batch logs.

Two log formats exist, one per integerizing mode:

* **Sequential** (``sequential_integerizing zone_id <id>``): one rounding per 100 m zone. A zone is
  ``smart_rounded`` iff its ZENSUS100m id appears in an ``Integerizer failed for ... status <S>`` line,
  otherwise ``optimal`` (:func:`classify_zones`). The PopulationSim fork's
  ``populationsim.integerizing.wrappers.do_integerizing`` writes that line for EVERY status outside
  OPTIMAL / FEASIBLE (INFEASIBLE, UNBOUNDED, ABNORMAL, NOT_SOLVED after the time limit) and then returns
  smart-rounded weights, so the status word does not matter. This extends the counting in
  ``braunschweig.popsim.mid.summarize_integerizer_feasibility`` to a per-zone table.
* **Simultaneous controlled** (``[simul controlled] <geography>: method ..., status S, ..., zone shortfall
  Z, row shortfall R``): one rounding per PARENT geography (STAAT, KREIS, ZENSUS1km) that places all its
  sub-zones jointly (:func:`classify_simultaneous_roundings`). The production runs use this mode, and
  their logs carry no per-100 m status line. A 100 m zone takes the outcome of its ZENSUS1km parent's
  rounding (:func:`zone_status_from_roundings`): ``smart_rounded`` when that rounding left a zone or row
  shortfall (the log says smart_round then adds round-ups outside the search, the counterpart of the
  sequential smart-rounding fallback), else ``optimal`` (status OPTIMAL), ``feasible`` (status
  FEASIBLE: the search met every constraint, optimality not proven) or ``unsolved`` (any other status).
  ``smart_rounded`` is here an UPPER BOUND on the zones the ZENSUS1km round-ups changed: every zone of
  such a parent carries it, although the round-ups touch only some of them, and a row shortfall (parent
  weight not placed) is no round-up. A shortfall of a HIGHER-level rounding (STAAT, KREIS) is attributed
  to no zone: the log does not say which sub-zones its round-ups reached, yet they change the parent
  weight that a ZENSUS1km rounding then places, so a zone below them can carry smart-rounding error under
  an exact status. The same holds for a higher-level call that ended with another status than OPTIMAL /
  FEASIBLE: its parent is rounded by the fallback path, and its logged shortfall says nothing about that.
  The report therefore states, per level, those shortfall totals and the calls per status word
  (``report.build_outputs``, key ``upper_level_shortfalls``).

One log may hold both formats: a simultaneous call that does not succeed is integerized by the sequential
path (``braunschweig.popsim.stage.solver_path_gate``), which then logs its sub-zones one by one. The
report therefore takes the sequential status where a zone has one and the parent outcome otherwise.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Union

import pandas as pd

from braunschweig.popsim import cells

logger = logging.getLogger(__name__)

_ZONE_SEEN = re.compile(r"sequential_integerizing zone_id (CRS3035RES100m\S+)")
# Any status word: the fork writes this ERROR line only for a status outside OPTIMAL / FEASIBLE.
_ZONE_FAILED = re.compile(r"Integerizer failed for \S*?(CRS3035RES100m\S+?) status (\w+)")
_CONVERGED_FALSE = re.compile(r"converged False iter")
# The INFO summary of one simultaneous controlled rounding. The WARNING line that repeats the shortfall
# carries no "method ..., status" part and is therefore not matched (one row per rounding call).
_SIMUL_SUMMARY = re.compile(
    r"\[simul controlled\] (?P<geography>\S+): method (?P<method>[^,]+), status (?P<status>\w+),"
    r".*?zone shortfall (?P<zone_shortfall>\d+), row shortfall (?P<row_shortfall>\d+)")
#: Zone status per status word of a simultaneous rounding without a shortfall; any other word is
#: :data:`STATUS_UNSOLVED` (never counted as exactly rounded).
_ROUNDING_STATUS = {"OPTIMAL": "optimal", "FEASIBLE": "feasible"}
STATUS_UNSOLVED = "unsolved"
#: Status words of a rounding call the solver finished; a call with any other word left its parent to
#: the fork's fallback path (``braunschweig.popsim.stage.solver_path_gate``, ``FALLBACK_OUTCOMES``).
SOLVED_ROUNDING_STATUSES = tuple(_ROUNDING_STATUS)
#: ``level`` of the rounding calls whose outcome a 100 m zone takes; every other level is a higher one.
PARENT_LEVEL = "ZENSUS1km"

ROUNDING_COLUMNS = ["batch", "geography", "level", "status", "zone_shortfall", "row_shortfall"]


def _batch_logs(work_dir: Path):
    for batch_dir in sorted(work_dir.glob("batch_*")):
        log = batch_dir / "output" / "populationsim.log"
        if log.is_file():
            yield batch_dir.name, log.read_text(encoding="utf-8", errors="replace")


def classify_zones(work_dir: Union[str, Path]) -> pd.DataFrame:
    """Per-100 m zone status from the SEQUENTIAL integerizing lines (empty for simultaneous runs)."""
    rows = []
    failed_by_status: dict[str, int] = {}
    for batch, text in _batch_logs(Path(work_dir)):
        seen = set(_ZONE_SEEN.findall(text))
        failed = dict(_ZONE_FAILED.findall(text))  # zone id -> status word of its failed line
        for word in failed.values():
            failed_by_status[word] = failed_by_status.get(word, 0) + 1
        seen |= set(failed)  # a failed zone is also a real zone even if its "seen" line was truncated
        for zid in sorted(seen):
            rows.append({
                "zensus100m": zid,
                "status": "smart_rounded" if zid in failed else "optimal",
                "converged_false": bool(_CONVERGED_FALSE.search(text)),
                "batch": batch,
            })
    if rows:
        logger.info("[integerizer_quality] sequential 100 m zones: %d, smart-rounded after a failed "
                    "integerizer %d (by status: %s)", len(rows), sum(failed_by_status.values()),
                    dict(sorted(failed_by_status.items())))
    return pd.DataFrame(rows, columns=["zensus100m", "status", "converged_false", "batch"])


def classify_simultaneous_roundings(work_dir: Union[str, Path]) -> pd.DataFrame:
    """One row per simultaneous controlled rounding call: batch, geography, level, status, shortfalls.

    ``level`` is the geography prefix before the first underscore (``STAAT``, ``KREIS``, ``ZENSUS1km``).
    Empty (with the columns) when the logs hold no such line, e.g. for sequential runs.
    """
    rows = []
    for batch, text in _batch_logs(Path(work_dir)):
        for match in _SIMUL_SUMMARY.finditer(text):
            geography = match.group("geography")
            rows.append({
                "batch": batch,
                "geography": geography,
                "level": geography.split("_", 1)[0],
                "status": match.group("status"),
                "zone_shortfall": int(match.group("zone_shortfall")),
                "row_shortfall": int(match.group("row_shortfall")),
            })
    return pd.DataFrame(rows, columns=ROUNDING_COLUMNS)


def parent_1km_geography(zensus100m: str) -> str | None:
    """The ZENSUS1km rounding geography that contains a ZENSUS100m cell id, or ``None`` for another form."""
    try:
        return "ZENSUS1km_" + cells.derive_1km_parent_id(str(zensus100m))
    except ValueError:  # not a 100 m INSPIRE id
        return None


def zone_status_from_roundings(zensus100m_ids, roundings: pd.DataFrame) -> pd.DataFrame:
    """Per-100 m zone status from the rounding of its ZENSUS1km parent (see the module docstring).

    Zones whose parent has no rounding line get ``not_logged``; their count is logged at WARNING.
    """
    ids = pd.Series(sorted(set(zensus100m_ids)), dtype=object)
    km = roundings[roundings["level"] == PARENT_LEVEL].drop_duplicates("geography", keep="last")
    km = km.set_index("geography")
    parents = ids.map(parent_1km_geography)
    status = []
    for parent in parents:
        if parent is None or parent not in km.index:
            status.append("not_logged")
            continue
        row = km.loc[parent]
        if row["zone_shortfall"] > 0 or row["row_shortfall"] > 0:
            status.append("smart_rounded")
        else:
            status.append(_ROUNDING_STATUS.get(row["status"], STATUS_UNSOLVED))
    frame = pd.DataFrame({"zensus100m": ids, "status": status, "parent_1km": parents})
    n_missing = int((frame["status"] == "not_logged").sum())
    level = logging.WARNING if n_missing else logging.INFO
    logger.log(level, "[integerizer_quality] 100 m zone status from the ZENSUS1km rounding: primary %d/%d "
               "zones, no parent rounding line %d", len(frame) - n_missing, len(frame), n_missing)
    return frame
