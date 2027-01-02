"""Every source-hashing stage returns the shared structured token, and the audit still sees it.

The stage set is the AUDIT's own (``scripts/audit_synpp_helper_hash.py``), not a text grep, so a
stage that the closure gate treats as source-hashing cannot keep a private md5 loop unnoticed.
Stages whose token also covers data files (the ``_COMPOSITE_STAGES``) add that part under its
own key next to the module digests. The pre-refactor token is never kept as code in the
stages: the migration replays the validate() of the pre-refactor revision (task-13 ruling G).
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]

#: Measured 2026-10-21 at origin/main 205a0fb7 (``scripts/audit_synpp_helper_hash.py .``: "stages
#: whose validate() hashes source: 30"). The design spec's 26 was the 2026-10-16 count. Update this
#: number deliberately, together with the audit note, when a source-hashing stage is added or removed.
#: Re-measured 2026-10-22 on branch fix/i465-next-day-departures: 31 (+1 = braunschweig.matsim.scenario.supply_gtfs, #465).
#: 2026-10-23 on branch fix/i465-outside-pt-walks: 32 (+1 = braunschweig.synthesis.outside_tour_modes.activities_stage,
#: ADR-0159).
#: 2026-11-06 on branch fix/i574-portal-check-cut-supply: 33 (+1 = braunschweig.data.transit.cut_schedule, ADR-0186).
#: 2026-11-11 on branch worktree-agent-a359dd27d49867285: 34 (+1 = braunschweig.synthesis.cordon_gates, package B3).
#: 2026-11-11 on branch fix/audit-b4-home-slot-apportionment: 35 (+1 = braunschweig.synthesis.locations.home_cell, repository audit B4 F3).
#: 2026-11-12 on branch fix/audit-b8-b10-incommuter-income, after merging main: 36 (+1 = braunschweig.data.inkar.household_income, ADR-0191).
#: 2026-11-12 on branch fix/audit-c2-c3-stage-tokens: 48 (+12 production-reachable stages without a token, repository audit C2, group 1).
#: 2026-11-12 on branch fix/audit-c2-c3-stage-tokens: 61 (+13, group 2 of the production-reachable stages without a token, repository audit C2).
#: 2026-11-12 on branch fix/audit-c2-c3-stage-tokens: 69 (+8 production stages that run declared stages as libraries, ADR-0194).
#: 2026-11-26 on branch claude/i140-student-measurement-47cf6f: 70 (+1 braunschweig.analysis.synthesis.students_vs_srv, #140).
#: 2026-11-26 on branch feature/i688-emissions: +4 post-run emissions stages = braunschweig.data.hbefa,
#: braunschweig.emissions.inputs, braunschweig.emissions.events, braunschweig.emissions.summary, ADR-0209;
#: 74 after merging both into claude/i140-student-synthesis-2ddca2.
#: 2026-11-28 on branch claude/i140-student-flows-fde844: 71 (+1 braunschweig.analysis.synthesis.student_flows, #140).
#: 2026-11-28 on branch claude/i140-student-flows-fde844: 72 (+1 braunschweig.analysis.synthesis.student_out_commuters, #140).
#: 76 after merging claude/i140-student-synthesis-2ddca2 (74) into claude/i140-student-flows-fde844 (+2 student analysis stages).
#: 2026-12-02 on branch feature/i709-workplaces-2025: 77 (+1 braunschweig.data.census.employees, the suppressed-cell
#: estimator became a hashed helper, ADR-0215).
#: 2026-12-04 on branch claude/i709-shift-places-349342: 78 (+1 braunschweig.synthesis.shift_days.workplace_places_stage).
#: 2026-12-04 on branch claude/i709-shift-places-349342: 79 (+1 braunschweig.synthesis.shift_days.workplace_exchange_stage).
#: 2026-12-04 on branch claude/i709-shift-places-349342: 80 (+1 braunschweig.synthesis.shift_days.resident_class_shares_stage).
#: 2026-12-08 on branch feature/i728-indicator-catalogue: 82 (+2 braunschweig.indicators.compute,
#: braunschweig.indicators.climate, ADR-0221).
#: 2026-12-08 on branch feature/i692-emission-events-stage: 83 (+1 braunschweig.emissions.vehicle_link_events, #692).
#: 2026-12-10 on branch feature/i203-regular-work-locations: 84 (+1 braunschweig.synthesis.regular_locations.stage, #203).
#: 2026-12-10 on branch fix/i748-education-sites-once: 86 (+2 eqasim_common.data.osm.locations,
#: eqasim_common.locations.education; both hash the education site rule module, ADR-0229).
#: 2026-12-11 on branch feature/i709-work-time-classes-on-the-plans: 87 (+1
#: braunschweig.analysis.synthesis.work_time_classes_vs_srv, #709).
#: 2026-12-11 on branch feature/i746-adult-education: 88 (+1 braunschweig.data.schools.adult_learning_venues, ADR-0227).
#: 2026-12-11 on branch feature/i748-per-activity-scoring: 89 (+1 braunschweig.synthesis.locations.dwelling_slots, #748).
#: 2026-12-17 on test state F of #419 (commit 00ec83c75): 90 (+1 braunschweig.locations.synthesis.initial_primary,
#:   the joint far-commuter accounting; its token also holds the workday location table and, with VerBindungen
#:   workplaces on, their input digests).
#: 2026-12-23 on branch fix/pendler-pooled-flows: 91 (+1 braunschweig.data.census.pendler, ADR-0287).
#: 2026-12-24 on branch chore/i874-portable-configs: 92 (+1 braunschweig.data.census.households_type, which reads its
#: table with the functions of braunschweig.data.census.households_size_age, ADR-0078).
#: 2026-12-23 on branch feature/i760-gral-pilot: 98 (+6 braunschweig.immission.{meteorology,buildings,sources,
#:   dispersion,concentration,exposure}, ADR-0297).
#: 2027-01-02 on branch fix/i829-gates-by-travel-time: 99 (+1 braunschweig.data.cordon_gate_times, ADR-0322).
EXPECTED_SOURCE_HASHING_STAGES = 99

#: Stages whose token holds a non-source part (data files, sizes) next to the module digests.
_COMPOSITE_STAGES = {
    "braunschweig.parking.zones_stage",
    "braunschweig.data.vrb.zone_polygons",
    "braunschweig.data.inkar.household_income",
    "braunschweig.matsim.simulation.prepare",
    "braunschweig.synthesis.commute_day.home_office_donors_stage",
    "braunschweig.synthesis.outside_tour_modes.stage",
    "braunschweig.data.external_secondary_points",
    "braunschweig.data.external_workplaces",
    # Hold the VG250 archive's content digest next to the module digests (None while the cordon is off).
    "braunschweig.data.cordon_gemeinden",
    "braunschweig.data.cordon_pt_gates",
    "braunschweig.synthesis.incommuters",
    "braunschweig.synthesis.student_incommuters",
    "braunschweig.data.schools.facilities",
    "braunschweig.data.schools.kita_facilities",
    "braunschweig.data.schools.university_facilities",
    # Holds the content digest of the committed adult learning venue table next to the module digest (#746, ADR-0227).
    "braunschweig.data.schools.adult_learning_venues",
    "data.gtfs.cleaned",
    "data.osm.cleaned",
    # Holds the SrV location-type table digests next to the module digests while
    # secondary_srv_location_types is ON (repository audit C3).
    "braunschweig.synthesis.locations.secondary_chainsolvers",
    # Holds the digest of the SrV school split while the education escort candidates come from the
    # facilities and a school escort can be drawn (issue #748).
    "braunschweig.synthesis.locations.secondary_candidates",
    # Holds the digests of the committed Kreis target CSVs and MiD / Zensus tables next to the module
    # digests, the PopulationSim commit and the lock hash.
    "braunschweig.popsim.stage",
    # Hold the tool-jar inputs, the OSM extract size and the jar or source-tree digest next to the module
    # digests (ADR-0194).
    "braunschweig.freight.extraction_tool",
    "eqasim_common.data.osm.chunked",
    "matsim.runtime.eqasim",
    # Holds the VG250 / RegioStaR digests and the digests of the committed SrV student tables and
    # the Zensus employed-by-age file next to the module digests (#140).
    "braunschweig.analysis.synthesis.students_vs_srv",
    # Holds the digests of every SrV table the draw reads (the student cells' tables too while
    # day_absence_student_cells_enabled is ON) next to the module digests while the stage is ON (#140, ADR-0212).
    "braunschweig.synthesis.day_absence.absence_stage",
    # Holds the content digest of the GENESIS workbook and, in mode district_residual only, of the
    # suppressed-cell priors table next to the module digest (ADR-0215).
    "braunschweig.data.census.employees",
    "braunschweig.data.census.pendler",
    # Holds the size of the census table next to the module digest.
    "braunschweig.data.census.households_type",
    # Holds the raw-byte digest of the MiD person file next to the module digests while the fixed-workplace source
    # is the MiD (#203).
    "braunschweig.synthesis.regular_locations.stage",
}


def _load_audit():
    spec = importlib.util.spec_from_file_location("audit_synpp_helper_hash_cov",
                                                  REPO / "scripts" / "audit_synpp_helper_hash.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def source_hashing_stages(real_repository_audit_report):
    # The audit report of the repository is built once per session (tests/conftest.py).
    report = real_repository_audit_report
    names = sorted(name for name, entry in report.items() if entry["hashes_source"])
    paths = {}
    for name in names:
        base = REPO.joinpath(*name.split("."))
        paths[name] = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
    return paths


def _validate_node(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "validate":
            return node
    raise AssertionError(f"{path}: no top-level validate()")


def _attribute_calls(node):
    """Dotted names of every ``a.b(...)`` call inside ``node``."""
    calls = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            calls.add(ast.unparse(child.func))
    return calls


def test_the_audit_counts_exactly_the_known_source_hashing_stages(source_hashing_stages):
    assert len(source_hashing_stages) == EXPECTED_SOURCE_HASHING_STAGES


def test_every_source_hashing_stage_calls_the_shared_token_builder(source_hashing_stages):
    offenders = [name for name, path in source_hashing_stages.items()
                 if "synpp_tokens.source_token" not in _attribute_calls(_validate_node(path))]
    assert offenders == []


def test_no_validate_keeps_a_private_md5_or_source_loop(source_hashing_stages):
    """validate() itself must not hash text: it only builds the shared structured token."""
    offenders = {}
    for name, path in source_hashing_stages.items():
        calls = _attribute_calls(_validate_node(path))
        bad = sorted(call for call in calls if call in {"hashlib.md5", "inspect.getsource"})
        if bad:
            offenders[name] = bad
    assert offenders == {}


_HELPER_TUPLES = ("_HELPER_MODULES", "_DEFERRED_HELPER_MODULE_NAMES")


def _module_level_names(tree):
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def test_every_validate_reads_every_helper_tuple_its_module_defines(source_hashing_stages):
    """A helper tuple that validate() never reads hashes nothing: the token would silently ignore
    the modules it lists. A module without ``_DEFERRED_HELPER_MODULE_NAMES`` passes ``()`` (the
    commute_day trio, ruling E), which is why only DEFINED tuples are required."""
    offenders = {}
    for name, path in source_hashing_stages.items():
        defined = _module_level_names(ast.parse(path.read_text(encoding="utf-8")))
        read = {child.id for child in ast.walk(_validate_node(path))
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)}
        missing = sorted(t for t in _HELPER_TUPLES if t in defined and t not in read)
        if missing:
            offenders[name] = missing
    assert offenders == {}


def test_the_audit_still_recognises_the_structured_form(source_hashing_stages, real_repository_audit_report,
                                                        monkeypatch, capsys):
    # The command line entry point (``main``) still prints the count of source-hashing stages it
    # derives from the report; the report itself is the one built once per session, so the audit
    # is not walked a third time (about 30 s). ``main`` is called in process, ``build_report`` is
    # pinned to that shared report of this repository.
    audit = _load_audit()
    seen_roots = []

    def shared_report(repo):
        # main must hand the repository it was given to the audit, not another root
        seen_roots.append(pathlib.Path(repo).resolve())
        return real_repository_audit_report

    monkeypatch.setattr(audit, "build_report", shared_report)
    assert audit.main([str(REPO)]) == 0
    assert seen_roots == [REPO.resolve()]
    stdout = capsys.readouterr().out
    line = next(l for l in stdout.splitlines() if l.startswith("stages whose validate() hashes source:"))
    assert int(line.rsplit(":", 1)[1]) == EXPECTED_SOURCE_HASHING_STAGES


def test_the_legacy_loop_token_of_every_pure_stage_is_still_reproducible(source_hashing_stages):
    """``legacy_source_token`` still builds the old 32-hex md5 from the stage's own tuples."""
    from braunschweig import synpp_tokens
    for name in sorted(set(source_hashing_stages) - _COMPOSITE_STAGES):
        module = importlib.import_module(name)
        token = synpp_tokens.legacy_source_token(getattr(module, "_HELPER_MODULES", ()),
                                                 getattr(module, "_DEFERRED_HELPER_MODULE_NAMES", ()))
        assert len(token) == 32 and set(token) <= set("0123456789abcdef"), name


class _ConfigContext:
    """Minimal synpp validate() context: ``config(key)`` only."""

    def __init__(self, values):
        self._values = values

    def config(self, key):
        return self._values[key]


def test_a_composite_token_keeps_its_data_part_next_to_the_module_digests(tmp_path):
    """The composite stages are skipped by the legacy check above, so nothing else notices when a
    composite validate() drops its old data part while it adds the helper digests. One
    representative: the chunked OSM stage keeps the network file size and hashes osmconvert."""
    module = importlib.import_module("eqasim_common.data.osm.chunked")
    network = tmp_path / "network.osm.pbf"
    network.write_bytes(b"0123456789")
    token = module.validate(_ConfigContext({"data_path": str(tmp_path), "osm_network_path": network.name}))
    assert token["osm_network_size"] == 10
    assert "eqasim_common.data.osm.osmconvert" in token["helpers"]["modules"]
