"""Compare the register of regular work locations with the plans of the persons of ONE work site (issue #203).

Usage::

    python scripts/regular_work_site_comparison.py --register <prefix>regular_locations.parquet \
        --population <prepared population.xml.gz> --site <site_id> --out <csv>

Definitions (the owner of each is this docstring):

* **Fixed set**: the persons of the register whose ``work_day_site_id`` is the site, i.e. whose work location of the
  model day lies on the site (residents through the day work alias, in-commuters through their modelled workplace;
  business visitors of the day included, told apart by ``work_day_trip``).
* **Timed work arrival**: in the SELECTED plan of a fixed-set person, an activity of type ``work`` that has a
  ``start_time`` and whose facility resolves to the person's day work location. A facility id is resolved by
  stripping the suffix ``__access_<n>`` (the sub-facilities of ``LargeSiteAccessAssignment``, ADR-0169); a facility
  ``ic_work_<person_id>`` is the single-person facility of that in-commuter and resolves to the person's day work
  location, and a work activity at ``ic_work_<other id>`` in the plan of a person raises (a different owner).
* A fixed-set person WITHOUT a timed arrival is never called absent: the reason is told by what the plan holds
  (``work_activity_without_start_time``, ``work_activity_elsewhere``, ``no_work_activity``,
  ``no_selected_plan_in_population``), and the model-day states ``commute_day_state`` and ``day_absence_state`` of the
  register are counted beside it.
* **Regular members after the register**: the register rows whose ``work_site_id`` is the site. They are counted in the
  block ``register_site_members`` BESIDE the fixed-set blocks and never added to them: ``fixed_set_kept``,
  ``fixed_set_left_business_visitor`` (business visitors of the day who left through the supplement),
  ``fixed_set_left_other`` (any other fixed-set person without membership; expected 0), ``new_supplementary_members``
  (members outside the fixed set drawn by the supplement), ``new_members_other_source`` and
  ``regular_members_total``.

Output: a long CSV ``block, residence_group, category, persons`` with a ``#`` provenance header (inputs, site, seed and
schema version of the register sidecar, counts); counts only, no rates. The rows of ``all_groups`` are the sum of the
two residence groups (residents are synthesised, in-commuters modelled: never form a rate across them). The
population is read with ``xml.etree.ElementTree.iterparse``, one person at a time.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

RESIDENCE_GROUPS = ("resident", "incommuter")
ALL_GROUPS = "all_groups"
REGISTER_COLUMNS = ("person_id", "residence_group", "work_day_trip", "work_day_location_id", "work_day_site_id",
                    "work_site_id", "work_assignment_source", "commute_day_state", "day_absence_state")
OUTPUT_COLUMNS = ["block", "residence_group", "category", "persons"]

_ACCESS_SUFFIX = re.compile(r"__access_\d+$")
_INCOMMUTER_FACILITY = re.compile(r"^ic_work_(\d+)$")
_WORK = "work"
_NULL = "null"

REASON_UNTIMED = "work_activity_without_start_time"
REASON_ELSEWHERE = "work_activity_elsewhere"
REASON_NO_WORK = "no_work_activity"
REASON_NO_PLAN = "no_selected_plan_in_population"


def _log(message: str) -> None:
    print(f"[regular_work_site_comparison] {message}")


def read_fixed_set(register_path: str, site: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(register rows, fixed set)`` for the site; raises when the register lacks a column or the site is unknown."""
    register = pd.read_parquet(register_path)
    missing = [c for c in REGISTER_COLUMNS if c not in register.columns]
    if missing:
        raise ValueError(f"the register {register_path} lacks the column(s) {missing}")
    register = register[list(REGISTER_COLUMNS)].copy()
    if register["person_id"].duplicated().any():
        raise ValueError(f"the register {register_path} has duplicate person_id values")
    known = set(register["work_site_id"].dropna()) | set(register["work_day_site_id"].dropna())
    if site not in known:
        raise ValueError(f"site {site!r} is in neither work_site_id nor work_day_site_id of the register; "
                         f"{len(known)} sites exist, e.g. {sorted(known)[:5]}")
    fixed = register[register["work_day_site_id"] == site].copy()
    if fixed.empty:
        raise ValueError(f"site {site!r} has an empty fixed set (no person has it as work_day_site_id)")
    return register, fixed


def _open_text(path: str):
    return gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")


def _day_location(facility: str) -> str:
    return _ACCESS_SUFFIX.sub("", facility)


def _plan_facts(person: ET.Element, person_id: int, day_location: str) -> dict | None:
    """What the selected plan of the person holds about its work activities; ``None`` without a selected plan."""
    selected = [plan for plan in person.findall("plan") if plan.get("selected") in ("yes", "true")]
    if len(selected) > 1:
        raise ValueError(f"person {person_id} has {len(selected)} selected plans")
    if not selected:
        return None
    facts = {"timed": False, "untimed_at_day_location": False, "elsewhere": False}
    for activity in selected[0].findall("activity"):
        if activity.get("type") != _WORK:
            continue
        facility = activity.get("facility")
        resolved = None
        if facility is not None:
            resolved = _day_location(facility)
            owner = _INCOMMUTER_FACILITY.match(resolved)
            if owner is not None:
                if int(owner.group(1)) != person_id:
                    raise ValueError(f"person {person_id} has a work activity at the facility {facility}, the "
                                     f"single-person facility of person {owner.group(1)}")
                resolved = day_location
        if resolved != day_location:
            facts["elsewhere"] = True
        elif activity.get("start_time"):
            facts["timed"] = True
        else:
            facts["untimed_at_day_location"] = True
    return facts


def scan_population(population_path: str, day_location_by_person: dict[int, str]) -> tuple[dict, int]:
    """``({person_id: plan facts or None}, persons read)`` for the wanted persons, streaming the plans file."""
    facts: dict[int, dict | None] = {}
    n_persons = 0
    root = None
    with _open_text(population_path) as handle:
        for event, element in ET.iterparse(handle, events=("start", "end")):
            if event == "start":
                if root is None:
                    root = element
                continue
            if element.tag != "person":
                continue
            n_persons += 1
            raw_id = element.get("id")
            # Freight and other non-synthetic agents carry non-numeric ids (e.g. freight_incoming_0);
            # they can never be in the register, whose person ids are integers.
            person_id = int(raw_id) if raw_id is not None and raw_id.isdigit() else None
            if person_id is not None and person_id in day_location_by_person:
                if person_id in facts:
                    raise ValueError(f"person {person_id} occurs twice in {population_path}")
                facts[person_id] = _plan_facts(element, person_id, day_location_by_person[person_id])
            element.clear()
            root.clear()  # drop the finished persons; nothing of the root is read after its start
    return facts, n_persons


def _reason(facts: dict | None) -> str:
    if facts is None:
        return REASON_NO_PLAN
    if facts["untimed_at_day_location"]:
        return REASON_UNTIMED
    if facts["elsewhere"]:
        return REASON_ELSEWHERE
    return REASON_NO_WORK


def _counts(block: str, frame: pd.DataFrame, column: str, categories=None) -> list[tuple]:
    rows = []
    for group in (*RESIDENCE_GROUPS, ALL_GROUPS):
        part = frame if group == ALL_GROUPS else frame[frame["residence_group"] == group]
        counts = part[column].astype(object).where(part[column].notna(), _NULL).value_counts()
        for category in (categories if categories is not None else sorted(counts.index)):
            rows.append((block, group, category, int(counts.get(category, 0))))
    return rows


def compare(register_path: str, population_path: str, site: str) -> tuple[pd.DataFrame, dict]:
    """The comparison table (columns :data:`OUTPUT_COLUMNS`) and its provenance dict (counts and inputs)."""
    register, fixed = read_fixed_set(register_path, site)
    missing_location = fixed["work_day_location_id"].isna()
    if missing_location.any():
        raise ValueError(f"{int(missing_location.sum())} fixed-set person(s) have no work_day_location_id")
    wanted = {int(p): str(loc) for p, loc in zip(fixed["person_id"], fixed["work_day_location_id"])}
    facts, n_scanned = scan_population(population_path, wanted)

    fixed = fixed.assign(
        facts=[facts.get(int(p)) for p in fixed["person_id"]],
    )
    fixed["timed_arrival"] = [f is not None and f["timed"] for f in fixed["facts"]]
    fixed["arrival"] = fixed["timed_arrival"].map({True: "with_timed_arrival", False: "without_timed_arrival"})
    fixed["reason"] = [_reason(f) for f in fixed["facts"]]
    without = fixed[~fixed["timed_arrival"]]
    with_arrival = fixed[fixed["timed_arrival"]]

    rows = []
    rows += _counts("fixed_set_by_work_day_trip", fixed, "work_day_trip")
    rows += _counts("fixed_set_by_arrival", fixed, "arrival", ["with_timed_arrival", "without_timed_arrival"])
    rows += _counts("without_arrival_by_reason", without, "reason")
    rows += _counts("without_arrival_by_commute_day_state", without, "commute_day_state")
    rows += _counts("without_arrival_by_day_absence_state", without, "day_absence_state")
    rows += _counts("with_arrival_by_commute_day_state", with_arrival, "commute_day_state")

    members = register[register["work_site_id"] == site]
    fixed_ids = set(fixed["person_id"])
    in_fixed = members["person_id"].isin(fixed_ids)
    left = fixed[~fixed["person_id"].isin(set(members["person_id"]))]
    category = pd.Series(index=members.index, dtype=object)
    category[in_fixed] = "fixed_set_kept"
    category[~in_fixed] = members.loc[~in_fixed, "work_assignment_source"].map(
        lambda source: "new_supplementary_members" if source == "supplementary_gravity" else "new_members_other_source")
    members = members.assign(category=category)
    left = left.assign(category=left["work_day_trip"].map(
        lambda trip: "fixed_set_left_business_visitor" if trip == "business_only" else "fixed_set_left_other"))
    both = pd.concat([members[["residence_group", "category"]], left[["residence_group", "category"]]])
    rows += _counts("register_site_members", both, "category",
                    ["fixed_set_kept", "fixed_set_left_business_visitor", "fixed_set_left_other",
                     "new_supplementary_members", "new_members_other_source"])
    rows += [("register_site_members", group, "regular_members_total",
              int(len(members) if group == ALL_GROUPS else (members["residence_group"] == group).sum()))
             for group in (*RESIDENCE_GROUPS, ALL_GROUPS)]

    provenance = {
        "register": str(register_path), "population": str(population_path), "site": site,
        "fixed_set_persons": int(len(fixed)),
        "fixed_set_by_group": {g: int((fixed["residence_group"] == g).sum()) for g in RESIDENCE_GROUPS},
        "fixed_set_without_plan": int(sum(f is None for f in fixed["facts"])),
        "population_persons_read": n_scanned, "register_persons": int(len(register)),
        "timed_arrivals": int(fixed["timed_arrival"].sum()),
    }
    provenance.update(_sidecar(register_path))
    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS), provenance


def _sidecar(register_path: str) -> dict:
    sidecar = Path(register_path).with_suffix(".json")
    if not sidecar.is_file():
        return {"sidecar": "not found next to the register"}
    content = json.loads(sidecar.read_text(encoding="utf-8"))
    return {"sidecar": str(sidecar), "register_schema_version": content.get("schema_version"),
            "random_seed": content.get("random_seed")}


def header_lines(provenance: dict) -> list[str]:
    lines = ["# regular_work_site_comparison.py (issue #203): the fixed set of one work site against the register",
             f"# Site: {provenance['site']}", f"# Register: {provenance['register']} "
             f"(schema version {provenance.get('register_schema_version', 'unknown')}, random seed "
             f"{provenance.get('random_seed', 'unknown')}; sidecar: {provenance['sidecar']})",
             f"# Population: {provenance['population']} ({provenance['population_persons_read']} persons read)",
             f"# Fixed set: persons whose work_day_site_id is the site: {provenance['fixed_set_persons']} "
             f"({', '.join(f'{g} {n}' for g, n in provenance['fixed_set_by_group'].items())}); "
             f"{provenance['fixed_set_without_plan']} without a selected plan in the population",
             f"# Timed work arrivals (selected plan, work activity with a start time at the day work location): "
             f"{provenance['timed_arrivals']}",
             "# Counts only; all_groups sums the two residence groups. register_site_members is reported beside the "
             "fixed-set blocks, never added to them. Without a timed arrival is not 'absent'."]
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--register", required=True, help="<prefix>regular_locations.parquet")
    parser.add_argument("--population", required=True, help="prepared population.xml.gz (MATSim plans)")
    parser.add_argument("--site", required=True, help="work_site_id, e.g. the pinned site to compare")
    parser.add_argument("--out", required=True, help="output CSV")
    args = parser.parse_args(argv)
    for name in (args.register, args.population):
        if not os.path.isfile(name):
            raise FileNotFoundError(f"input file not found: {name}")

    table, provenance = compare(args.register, args.population, args.site)
    header = header_lines(provenance)
    for line in header:
        _log(line.lstrip("# "))
    if provenance["fixed_set_without_plan"]:
        _log(f"WARNING: {provenance['fixed_set_without_plan']} of {provenance['fixed_set_persons']} fixed-set persons "
             f"have no selected plan in the population (category {REASON_NO_PLAN}); is it the population of the "
             "run the register was made from?")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(header) + "\n")
        table.to_csv(handle, index=False, lineterminator="\n")
    _log(f"wrote {args.out} ({len(table)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
