"""Schema and writer of the register of regular locations (issue #203).

The register holds one row per modelled person (residents and in-commuters) with that person's ONE regular work
location, kept apart from what the person does on the model day. It is assembled by the sink stage
``braunschweig.synthesis.regular_locations.stage`` and written by the synthesis output
(``braunschweig.synthesis.commute_day.output_day``) when ``braunschweig.regular_locations.enabled`` is true.

Schema 2 appends EDUCATION_COLUMNS and adds the modelled student in-commuters to the population.
Its counts field and work reports use the schema 1 work cohort. population_rows counts all register rows.
Education eligibility, actual day/course visits, facility quotas and resident university stock balances
are reported separately. External university counts describe modelled memberships.

The columns come in per-purpose blocks (:data:`REGISTER_PURPOSES`; every purpose column is prefixed with the
purpose). REGISTER_SCHEMA_VERSION identifies the original work-only layout. EDUCATION_SCHEMA_VERSION
identifies the extended layout in the sidecar and in the provenance of its reports.

Columns (:data:`REGISTER_COLUMNS`):

* ``person_id`` (int64), ``residence_group`` (``resident`` / ``incommuter``), ``home_district`` (5-digit Kreis code
  with its leading zero, nullable string).
* The role block of ``braunschweig.synthesis.regular_locations.roles`` (``work_role`` ... ``work_supplement_eligible``).
  ``work_role_source`` holds the values of ``roles.ROLE_SOURCES`` for residents and :data:`INCOMMUTER_ROLE_SOURCE`
  (``incommuter``) for every in-commuter, whose role is taken over from the in-commuter model.
* ``work_regular_location_id``, ``work_site_id`` (pinned site of the regular location), ``work_day_site_id`` (pinned
  site of the model-day work location), ``work_regular_zone_id`` (zone of the regular location),
  ``work_resolution`` (:data:`WORK_RESOLUTIONS`), ``work_assignment_source`` (:data:`WORK_ASSIGNMENT_SOURCES`),
  ``work_unresolved_reason``.
* ``commute_day_state``, ``day_absence_state``: the model-day states of the commute-day and day-absence stages.

All ids are nullable strings; a missing value is a null, never an empty string or ``"nan"``.

Files (:func:`write_register`): ``<prefix>regular_locations.parquet`` and the JSON sidecar
``<prefix>regular_locations.json`` (schema version, purposes, seed, configuration and the counts of
:func:`register_counts`), each written through a temporary file in the target directory and ``os.replace``, so a
crash never leaves a half-written file under the final name.

Reports (:func:`write_reports`): three work CSVs and, for schema 2, five education CSVs in
``<output_path>/analysis/regular_locations/``, each with a ``#`` provenance header. Rates are only ever taken inside ONE residence group and Kreis (residents
are synthesised and drawn, in-commuters are taken over as modelled: their shares are not comparable); the site report
holds counts only.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

_LOG_TAG = "[regular locations output]"

REGISTER_SCHEMA_VERSION = 1
EDUCATION_SCHEMA_VERSION = 2
REGISTER_PURPOSES = ("work",)
REGISTER_FILE_STEM = "regular_locations"

RESIDENCE_GROUPS = ("resident", "incommuter")
#: ``work_resolution``: how precise the regular location is (the three levels of ``work_allocation.RESOLUTIONS``),
#: or why there is none.
WORK_RESOLUTIONS = ("building", "municipality", "district", "no_fixed_workplace", "unresolved")
WORK_ASSIGNMENT_SOURCES = ("fixed_day_location", "supplementary_gravity", "incommuter", "none")
#: ``work_role_source`` of an in-commuter (the residents' values are ``roles.ROLE_SOURCES``).
INCOMMUTER_ROLE_SOURCE = "incommuter"

#: Role block (``roles._OUTPUT_COLUMNS`` without ``person_id``).
ROLE_COLUMNS = (
    "work_role", "work_role_source", "employment_status_conflict", "work_day_trip", "work_day_location_id",
    "work_fixed", "fixed_workplace_state", "fixed_workplace_evidence", "work_supplement_eligible",
)
ID_COLUMNS = (
    "home_district", "work_day_location_id", "work_regular_location_id", "work_site_id", "work_day_site_id",
    "work_regular_zone_id",
)
REGISTER_COLUMNS = (
    ("person_id", "residence_group", "home_district")
    + ROLE_COLUMNS
    + ("work_regular_location_id", "work_site_id", "work_day_site_id", "work_regular_zone_id", "work_resolution",
       "work_assignment_source", "work_unresolved_reason", "commute_day_state", "day_absence_state")
)
_BOOL_COLUMNS = ("employment_status_conflict", "work_fixed", "work_supplement_eligible")
_STRING_COLUMNS = tuple(c for c in REGISTER_COLUMNS if c != "person_id" and c not in _BOOL_COLUMNS)

#: Report files written by :func:`write_reports`, in this order (the keys of its return value's file names).
REPORT_FILES = ("work_coverage.csv", "work_allocation_balance.csv", "work_by_site.csv")
#: Keys the caller of :func:`write_reports` must give as ``provenance``.
PROVENANCE_KEYS = ("output_prefix", "random_seed", "population")
#: Values of ``commute_day_state`` the report counts (``braunschweig.synthesis.commute_day.state_stage``); a null is
#: counted as ``none``, any other value raises.
COMMUTE_DAY_STATES = ("at_workplace", "home", "absent")
#: Label of a null in the coverage report (the same label as :func:`register_counts`).
_NULL_LABEL = "null"
#: ``residence_group`` value of the summed row of the site report.
MODELLED_TOTAL = "modelled_total"
#: The coverage breakdown: one row per combination of these columns inside a residence group and Kreis.
COVERAGE_BREAKDOWN = (
    "work_role", "work_role_source", "fixed_workplace_state", "fixed_workplace_evidence", "work_assignment_source",
    "work_resolution", "work_unresolved_reason",
)


EDUCATION_COLUMNS = (
    "education_role", "education_role_source", "education_day_location_id", "education_day_level",
    "education_day_level_conflict", "education_regular_location_id", "education_regular_level",
    "education_supplement_eligible", "education_assignment_source", "education_site_id", "education_unresolved_reason",
)
EDUCATION_BOOL = ("education_day_level_conflict", "education_supplement_eligible")


_EDUCATION_COVERAGE = "education_coverage.csv"
_ADULT_COURSE_VISITS = "education_adult_course_visits.csv"
_FACILITY_BALANCE = "education_facility_balance.csv"
_UNIVERSITY_BY_ORIGIN_SITE = "education_university_by_origin_site.csv"
_UNIVERSITY_BY_SITE = "education_university_by_site.csv"
EDUCATION_REPORT_FILES = (_EDUCATION_COVERAGE, _ADULT_COURSE_VISITS, _FACILITY_BALANCE,
                          _UNIVERSITY_BY_ORIGIN_SITE, _UNIVERSITY_BY_SITE)


def _schema_version(register):
    return EDUCATION_SCHEMA_VERSION if "education_role" in register else REGISTER_SCHEMA_VERSION


def _work_population(register):
    if "education_role_source" in register:
        return register.loc[~register.education_role_source.eq("modelled_incommuter").fillna(False)]
    return register


def education_reports(register, facilities, sites):
    """Build the membership and allocation reports from the register stage."""
    group = ["residence_group", "home_district"]
    members = register.loc[register.education_role.notna() & register.education_role.ne("none")].copy()
    members["level"] = members.education_regular_level
    unresolved = members.education_assignment_source.eq("unresolved")
    members.loc[unresolved & members.education_role.eq("student"), "level"] = "university"
    sources = ["retained", "supplemented", "modelled_incommuter", "unresolved"]
    coverage = members.groupby([*group, "level", "education_assignment_source"], dropna=False).size().unstack(
        fill_value=0).reindex(columns=sources, fill_value=0)
    coverage["eligible"] = coverage.sum(axis=1)
    external = members.loc[members.education_role_source.eq("modelled_incommuter")]
    external = external.groupby(["home_district", "education_site_id"]).size().rename("modelled_incommuter")
    external.index.names = ["home_ars5", "destination_id"]
    sites = sites.set_index(["home_ars5", "destination_id"]).join(external, how="outer").fillna(0).reset_index()
    totals = sites.groupby("destination_id", dropna=False).sum(numeric_only=True).reset_index()
    return {_EDUCATION_COVERAGE: coverage.reset_index(),
            _FACILITY_BALANCE: facilities, _UNIVERSITY_BY_ORIGIN_SITE: sites, _UNIVERSITY_BY_SITE: totals}


def _adult_course_visits(register, day_activities):
    """Count finished education activities for residents routed to an adult course, by home district."""
    group = ["residence_group", "home_district"]
    routed = register.loc[register.residence_group.eq("resident") & register.education_day_level.eq("adult_education"),
                          ["person_id", *group]]
    activities = day_activities.loc[day_activities.purpose.eq("education"), ["person_id"]]
    visits = activities.merge(routed, on="person_id", validate="many_to_one")
    return visits.groupby(group, dropna=False).size().rename("visits").reset_index()


def register_counts(register: pd.DataFrame) -> dict:
    """Counts per residence group: rows, role, role source, assignment source, resolution, unresolved reason.

    Every count is taken within ONE residence group; nothing is summed over residents and in-commuters together,
    because the two groups come from different sources (synthesised residents, modelled in-commuters).
    """
    register = _work_population(register)
    counts = {}
    for group in RESIDENCE_GROUPS:
        rows = register[register["residence_group"] == group]
        counts[group] = {"rows": int(len(rows))}
        for column in ("work_role", "work_role_source", "work_assignment_source", "work_resolution",
                       "work_unresolved_reason", "fixed_workplace_state"):
            values = rows[column].astype(object).where(rows[column].notna(), "null")
            counts[group][column] = {str(k): int(v) for k, v in sorted(values.value_counts().items())}
    return counts


def _check_register(register: pd.DataFrame) -> None:
    missing = [c for c in REGISTER_COLUMNS if c not in register.columns]
    if missing:
        raise ValueError(f"{_LOG_TAG} the register lacks the column(s) {missing}")
    if register["person_id"].duplicated().any():
        raise ValueError(f"{_LOG_TAG} the register has {int(register['person_id'].duplicated().sum())} duplicate "
                         "person_id value(s)")
    for column, allowed in (("residence_group", RESIDENCE_GROUPS), ("work_resolution", WORK_RESOLUTIONS),
                            ("work_assignment_source", WORK_ASSIGNMENT_SOURCES)):
        bad = sorted(set(register[column].dropna().astype(str)) - set(allowed))
        if bad:
            raise ValueError(f"{_LOG_TAG} {column} value(s) {bad} are outside {allowed}")
    for column in ID_COLUMNS:
        if (register[column].astype(object) == "nan").any() or (register[column].astype(object) == "").any():
            raise ValueError(f"{_LOG_TAG} {column} holds 'nan' or '' strings; a missing id must be a null")


def _replace_atomically(path: str, write) -> None:
    """Write through a temporary file in the target directory, then ``os.replace`` it onto ``path``."""
    directory = os.path.dirname(os.path.abspath(path))
    handle, temporary = tempfile.mkstemp(prefix=".tmp_", suffix=os.path.splitext(path)[1], dir=directory)
    os.close(handle)
    try:
        write(temporary)
        # mkstemp creates the file with mode 0600; give the output the permissions a plain open() would
        # (0666 minus the process umask) so other users of the run directory can read it.
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(temporary, 0o666 & ~umask)
        os.replace(temporary, path)
    except BaseException:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise


def write_register(register: pd.DataFrame, diagnostics: dict, output_path: str, prefix: str) -> list[str]:
    """Write ``<prefix>regular_locations.parquet`` and ``<prefix>regular_locations.json``; return both paths.

    ``register`` has :data:`REGISTER_COLUMNS` (extra columns are dropped); ``diagnostics`` is the dict of the
    register stage (``random_seed``, ``config`` and the stage's own counts). Raises ``ValueError`` on a missing
    column, a duplicate ``person_id``, a value outside the documented sets or an id written as ``"nan"`` / ``""``.
    """
    _check_register(register)
    education = "education_role" in register
    columns = REGISTER_COLUMNS + EDUCATION_COLUMNS if education else REGISTER_COLUMNS
    frame = register[list(columns)].copy()
    frame["person_id"] = frame["person_id"].astype("int64")
    frame = frame.astype({c: "string" for c in _STRING_COLUMNS})
    if education:
        frame = frame.astype({c: "string" for c in EDUCATION_COLUMNS if c not in EDUCATION_BOOL})
        frame = frame.astype({c: "boolean" for c in (*_BOOL_COLUMNS, *EDUCATION_BOOL)})
    else:
        frame = frame.astype({c: "bool" for c in _BOOL_COLUMNS})
    frame = frame.sort_values("person_id", kind="mergesort").reset_index(drop=True)

    stem = os.path.join(output_path, f"{prefix}{REGISTER_FILE_STEM}")
    parquet_path, sidecar_path = f"{stem}.parquet", f"{stem}.json"
    _replace_atomically(parquet_path, lambda path: frame.to_parquet(path, index=False, engine="pyarrow"))

    sidecar = {
        "schema_version": _schema_version(register),
        "purposes": ["work", "education"] if education else list(REGISTER_PURPOSES),
        "random_seed": diagnostics.get("random_seed"),
        "config": diagnostics.get("config", {}),
        "counts": register_counts(frame),
        "diagnostics": {k: v for k, v in diagnostics.items() if k not in ("random_seed", "config")},
    }
    if education:
        sidecar["population_rows"] = {str(k): int(v) for k, v in frame.residence_group.value_counts().items()}
    text = json.dumps(sidecar, indent=1, sort_keys=True, allow_nan=False) + "\n"

    def _write_text(path):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)

    _replace_atomically(sidecar_path, _write_text)
    logger.info("%s wrote %s (%d rows: %s) and %s", _LOG_TAG, parquet_path, len(frame),
                ", ".join(f"{g} {sidecar['counts'][g]['rows']}" for g in RESIDENCE_GROUPS), sidecar_path)
    return [parquet_path, sidecar_path]


# --------------------------------------------------------------------------- reports


def _provenance_header(file_name: str, what: str, register: pd.DataFrame, provenance: dict) -> str:
    missing = [k for k in PROVENANCE_KEYS if k not in provenance]
    if missing:
        raise ValueError(f"{_LOG_TAG} the report provenance lacks the key(s) {missing}")
    counts = register["residence_group"].value_counts()
    version = _schema_version(register)
    population_label = "Persons in the work population" if version == EDUCATION_SCHEMA_VERSION else "Persons in the register"
    lines = [
        f"# {file_name}: {what}",
        "# Regular work locations (issue #203); source: the register of braunschweig.synthesis.regular_locations.stage.",
        f"# Output prefix: {provenance['output_prefix']}",
        f"# Register schema version {version}; random seed {provenance['random_seed']}",
        f"# Population counted: {provenance['population']}",
        f"# {population_label}: " + ", ".join(
            f"{'residents' if g == RESIDENCE_GROUPS[0] else 'incommuters'} {int(counts.get(g, 0))}"
            for g in RESIDENCE_GROUPS),
    ]
    return "\n".join(lines) + "\n"


def _write_csv(path: str, header: str, frame: pd.DataFrame) -> None:
    def _write(temporary):
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(header)
            frame.to_csv(handle, index=False, lineterminator="\n")

    _replace_atomically(path, _write)


def _coverage(register: pd.DataFrame) -> pd.DataFrame:
    """Persons per residence group, Kreis and breakdown cell, with the share of the group's persons in the Kreis."""
    keys = ["residence_group", "home_district", *COVERAGE_BREAKDOWN]
    labelled = register[keys].astype(object).where(register[keys].notna(), _NULL_LABEL)
    counts = labelled.groupby(keys, sort=True).size().rename("persons").reset_index()
    # The denominator is the same residence group AND Kreis as the row; groups are never pooled.
    counts["group_persons"] = counts.groupby(["residence_group", "home_district"])["persons"].transform("sum")
    counts["share_of_group"] = counts["persons"] / counts["group_persons"]
    return counts[["residence_group", "home_district", *COVERAGE_BREAKDOWN, "persons", "group_persons",
                   "share_of_group"]]


_SITE_COUNT_COLUMNS = (
    "regular_members", "fixed_day_location", "supplementary_gravity", "incommuter_modelled",
    "business_visitors_without_membership", "state_at_workplace", "state_home", "state_absent", "state_none",
)


def _by_site(register: pd.DataFrame) -> pd.DataFrame:
    """Counts per ``work_site_id`` and residence group, plus the :data:`MODELLED_TOTAL` row (no rates).

    ``regular_members``: persons whose regular location is on the site (``fixed_day_location``,
    ``supplementary_gravity`` and ``incommuter_modelled`` split them by assignment source);
    ``business_visitors_without_membership``: persons whose model-day work location is on the site with day evidence
    ``business_only`` and whose regular site is another one or none; ``state_*``: the members by commute-day state.
    """
    states = register["commute_day_state"].astype(object)
    bad = sorted(set(states.dropna()) - set(COMMUTE_DAY_STATES))
    if bad:
        raise ValueError(f"{_LOG_TAG} commute_day_state value(s) {bad} are outside {COMMUTE_DAY_STATES}")
    members = register[register["work_site_id"].notna()]
    member_states = members["commute_day_state"].astype(object)
    indicators = pd.DataFrame({
        "work_site_id": members["work_site_id"].astype(object).to_numpy(),
        "residence_group": members["residence_group"].astype(object).to_numpy(),
        "regular_members": 1,
        "fixed_day_location": (members["work_assignment_source"] == "fixed_day_location").to_numpy(dtype=int),
        "supplementary_gravity": (members["work_assignment_source"] == "supplementary_gravity").to_numpy(dtype=int),
        "incommuter_modelled": (members["work_assignment_source"] == "incommuter").to_numpy(dtype=int),
        **{f"state_{s}": (member_states == s).to_numpy(dtype=int) for s in COMMUTE_DAY_STATES},
        "state_none": member_states.isna().to_numpy(dtype=int),
    })
    per_member = indicators.groupby(["work_site_id", "residence_group"]).sum()

    visitors = register[(register["work_day_trip"] == "business_only") & register["work_day_site_id"].notna()
                        & (register["work_day_site_id"] != register["work_site_id"]).fillna(True).astype(bool)]
    per_visitor = visitors.groupby([visitors["work_day_site_id"].astype(object), visitors["residence_group"].astype(object)]
                                   ).size().rename("business_visitors_without_membership")
    per_visitor.index = per_visitor.index.set_names(["work_site_id", "residence_group"])

    sites = sorted(set(per_member.index.get_level_values(0)) | set(per_visitor.index.get_level_values(0)))
    full = pd.MultiIndex.from_product([sites, RESIDENCE_GROUPS], names=["work_site_id", "residence_group"])
    table = per_member.reindex(full).join(per_visitor.reindex(full)).fillna(0).astype("int64")
    table = table[list(_SITE_COUNT_COLUMNS)]
    total = table.groupby(level="work_site_id").sum()
    total["residence_group"] = MODELLED_TOTAL
    total = total.reset_index().set_index(["work_site_id", "residence_group"])
    out = pd.concat([table, total]).sort_index(level=0, sort_remaining=False)
    out = out.reset_index()
    order = {g: i for i, g in enumerate((*RESIDENCE_GROUPS, MODELLED_TOTAL))}
    out = out.assign(_o=out["residence_group"].map(order)).sort_values(["work_site_id", "_o"], kind="mergesort")
    return out.drop(columns="_o").reset_index(drop=True)


def write_reports(register: pd.DataFrame, balance: pd.DataFrame, directory: str, *, provenance: dict,
                  education_reports=None, day_activities=None) -> list[str]:
    """Write the work and active education reports and return their paths.

    Active education reports take their course visits from the finished resident day in ``day_activities``.
    A work-only re-export removes the five education reports from a previous schema-2 export.

    ``directory`` is ``<output_path>/analysis/regular_locations`` (created); every file starts with ``#`` lines naming
    the file, the output prefix, the schema version, the seed and the population counted, so ``pandas.read_csv(...,
    comment="#")`` reads it. ``provenance`` must hold :data:`PROVENANCE_KEYS`.

    * ``work_coverage.csv``: persons per residence group, Kreis and (role, role source, fixed-workplace state and
      evidence, assignment source, resolution, unresolved reason); ``share_of_group`` is ``persons / group_persons``
      with the persons of the same residence group and Kreis as denominator, never a pooled one.
    * ``work_allocation_balance.csv``: the balance of ``work_allocation.allocate_regular_work`` as given.
    * ``work_by_site.csv``: counts only per site (:func:`_by_site`).

    Raises ``ValueError`` for a register that fails :func:`_check_register`, a missing provenance key or a
    ``commute_day_state`` outside :data:`COMMUTE_DAY_STATES`.
    """
    _check_register(register)
    if education_reports is not None:
        if day_activities is None:
            raise ValueError("The adult course report requires the finished day activities")
        visits = _adult_course_visits(register, day_activities)
        education_reports = {**education_reports, _ADULT_COURSE_VISITS: visits}
    os.makedirs(directory, exist_ok=True)
    register = _work_population(register)
    coverage, by_site = _coverage(register), _by_site(register)
    content = (
        ("work_coverage.csv", "persons per residence group, Kreis and role / source / assignment cell, with the share "
                              "of the same residence group and Kreis (never pooled)", coverage),
        ("work_allocation_balance.csv", "expected, fixed and added residents per origin zone and destination zone of "
                                        "the gravity residual (residents only)", balance),
        ("work_by_site.csv", "counts only per work site and residence group, plus modelled_total", by_site),
    )
    paths = []
    for name, what, frame in content:
        path = os.path.join(directory, name)
        _write_csv(path, _provenance_header(name, what, register, provenance), frame)
        paths.append(path)
    if education_reports is None:
        for name in EDUCATION_REPORT_FILES:
            (Path(directory) / name).unlink(missing_ok=True)
    for name, frame in (education_reports or {}).items():
        header = (f"# {name}; regular education locations schema {EDUCATION_SCHEMA_VERSION}; "
                  f"output prefix {provenance['output_prefix']}; seed {provenance['random_seed']}\n")
        if name == _ADULT_COURSE_VISITS:
            header += ("# Population: residents with education_day_level adult_education in the register, "
                       "grouped by home district.\n"
                       "# Source: synthesis.population.activities.simulated. Unit: one visit per education "
                       "activity on the finished model day.\n")
        else:
            header += "# Modelled memberships; university targets use the resident allocation stock table.\n"
        path = os.path.join(directory, name)
        _write_csv(path, header, frame)
        paths.append(path)
    logger.info("%s wrote %s (coverage %d rows, balance %d rows, sites %d rows)", _LOG_TAG, ", ".join(paths),
                len(coverage), len(balance), len(by_site))
    return paths
