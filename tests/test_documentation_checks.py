"""Guards over the documentation checker (braunschweig.documentation.checks).

The decisive test runs the FULL deterministic check battery over the real
repository and requires zero FAIL findings -- a renamed test, a dead flag, an
unreachable 'active' claim, a stale generated view or an uncommitted 'committed'
reference breaks the suite instead of degrading silently (readiness-register
design generalized). WARN findings are the honest unproven states and must stay
reportable without failing.

DAG re-extraction (K4) is excluded here: it needs the full scientific stack and
minutes of configure() work; the committed-snapshot guards live in
test_documentation_dag.py and K4 runs in the CLI when synpp is available.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

from braunschweig.documentation import checks, render

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ("README.md", "docs/HOW_IT_WORKS.md", "docs/USAGE.md", "braunschweig/analysis/readme_showcase/README.md")


@pytest.fixture(scope="module")
def context():
    return checks.CheckContext(REPO_ROOT, use_dag_extraction=False)


@pytest.fixture(scope="module")
def findings(context):
    return checks.run_all_checks(context)


def test_no_fail_findings(findings):
    failures = [finding for finding in findings if finding.severity == checks.FAIL]
    details = "\n".join(str(finding) for finding in failures)
    assert not failures, f"documentation check FAILs:\n{details}"


@pytest.mark.parametrize("strict, severity", [(False, checks.WARN), (True, checks.FAIL)])
def test_a_stale_view_warns_on_a_branch_and_fails_in_strict_mode(context, monkeypatch, strict, severity):
    # ADR-0168: a branch keeps main's views, so staleness there is expected; main's workflow
    # checks with strict_views after its rebuild, where a stale view is a defect.
    monkeypatch.setattr(context, "strict_views", strict)
    monkeypatch.setattr(context, "read_repo_text", lambda path: "stale\n")
    stale = checks.check_generated_freshness(context)
    assert len(stale) == len(render.render_all(context))
    assert {finding.severity for finding in stale} == {severity}


@pytest.mark.parametrize("change", ["new stage", "turned link", "other layer"])
def test_a_changed_production_graph_only_warns_about_the_readme_pictures(context, monkeypatch, change):
    # A FAIL would force every branch that touches the graph to redraw the same files. A turned link
    # and another layer keep the number of stages and links, which was all the check once compared.
    graph, stages = context.snapshots["production"], context.stages
    (source, target), *links = graph["edges"]
    if change == "new stage":
        graph = {**graph, "nodes": graph["nodes"] + ["a.new.stage"]}
    elif change == "turned link":
        graph = {**graph, "edges": [[target, source], *links]}
    else:
        stages = [{**stage, "layer": "another"} if stage["stage"] == source else stage for stage in stages]
    monkeypatch.setitem(context.snapshots, "production", graph)
    monkeypatch.setattr(context, "stages", stages)
    assert [finding.severity for finding in checks.check_readme_pictures(context)] == [checks.WARN]


def test_registry_counts_hold_the_migration_baseline(context):
    assert len(context.features) >= 69
    assert len(context.stages) >= 114
    assert len(context.datasets) >= 52
    assert len(context.adrs) >= 76
    assert len(context.manifests) >= 20


def test_canonical_production_config_resolves(context):
    values = context.config_values
    assert values, "the canonical production config must compose in the dev env"
    assert values.get("braunschweig.population.method") == "popsim_mid"
    assert values.get("mode_choice") is False, (
        "mode_choice flipped in the canonical config -- if intentional, this is a "
        "major model change: update the registries and the ADR record first")


def test_issue_255_state_is_encoded(context):
    """The readiness branch's core discovery stays encoded until issue #255 is
    resolved: the seven legacy enrichment features must not claim production."""
    seven = {"economic_status_bayes", "household_income_distribution",
             "pt_subscription_conditioned", "driving_licence_enrichment",
             "consistent_car_availability", "income_aware_cars",
             "reactivated_person_attributes"}
    for feature in context.features:
        if feature["feature"] in seven:
            assert feature["production"]["enabled"] is False
            assert feature["pipelines"]["popsim_mid"] != "active"


def test_render_is_deterministic(context):
    first = render.render_all(context)
    second = render.render_all(context)
    assert first == second
    assert set(first) == {"STATUS.md", "PIPELINE.md", "STAGES.md", "FEATURES.md",
                          "DATA.md", "LINEAGE.md", "DECISIONS.md", "RUNS.md", "DOWNLOADS.md"}
    for text in first.values():
        assert text.startswith("<!-- THIS FILE IS GENERATED.")


def _dataset(production="required", committed=False, entry=None):
    verification = {"verifier_entry": entry} if entry else {}
    return {"dataset": "synthetic", "requirements": {"production": production},
            "storage": {"committed": committed}, "verification": verification}


@pytest.mark.parametrize("record, expected", [
    (_dataset(), checks.FAIL),
    (_dataset(production="optional"), checks.OK),
    (_dataset(committed=True), checks.OK),
    (_dataset(entry="H1a"), checks.OK),
])
def test_verifier_entry_rule_fails_only_a_required_uncommitted_record_without_entry(record, expected):
    from types import SimpleNamespace
    result = checks.check_verifier_entries(SimpleNamespace(datasets=[record]))
    assert {finding.severity for finding in result} == {expected}
    if expected == checks.FAIL:
        assert result[0].record == "synthetic"


def _prose(path: Path) -> str:
    """Markdown without code, where brackets and hash signs are no links and headings."""
    text = re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)
    return re.sub(r"`[^`\n]*`", lambda code: code[0].strip("`").replace("[", "").replace("](", ""), text)


def _anchors(path: Path) -> set:
    """Heading ids as GitHub builds them, and the marks ``<a id="...">`` that keep old links to the page alive."""
    text = _prose(path)
    found = set(re.findall(r'<a id="([^"]+)"></a>', text))
    for heading in re.findall(r"^#{1,6} (.+?)\s*$", text, flags=re.M):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug, number = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"), 0
        while f"{slug}-{number}" if number else slug in found:
            number += 1
            if f"{slug}-{number}" not in found:
                break
        found.add(f"{slug}-{number}" if number else slug)
    return found


@pytest.mark.parametrize("page", PAGES)
def test_every_link_and_picture_of_the_page_exists(page):
    text = _prose(Path(REPO_ROOT) / page)
    targets = [a or b for a, b in re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", text)]
    broken = []
    for target in targets:
        if re.match(r"[a-z]+:", target):
            continue  # another website
        name, _, anchor = target.partition("#")
        file = (Path(REPO_ROOT) / page).parent / unquote(name) if name else Path(REPO_ROOT) / page
        if not file.exists() or anchor and anchor not in _anchors(file):
            broken.append(target)
    assert broken == []
    assert [image for image in re.findall(r"<img [^>]*>", text) if not re.search(r'alt="[^"]{15,}"', image)] == []


@pytest.mark.parametrize("yaml_text, lost", [
    ("notes: fixed in PR #871 and later\n", [(1, "#871 and later")]),
    ("notes:\n  - see issue #12\n", [(2, "#12")]),
    ('notes: "fixed in PR #871"\n', []),
    ("notes: >\n  fixed in PR #871\n", []),
    ("value: 3  # chosen by hand\n", []),
    ("notes: fixed in PR (#871)\n", []),
    ("notes: fixed in PR\n  #871 and later\n", [(2, "#871 and later")]),
    ("value: 3\n#1 a comment line\nother: 4\n", []),
])
def test_cut_texts_finds_what_yaml_drops(yaml_text, lost):
    assert checks.cut_texts(yaml_text) == lost


def test_check_cut_texts_reports_one_failure_per_cut_record(tmp_path):
    """Guards the file patterns: a mistyped pattern would find 0 records and stay green."""
    from types import SimpleNamespace
    cut = {"docs/registry/data/cut_dataset.yml": b"notes: fixed in PR #871 and later\n",
           # CRLF, plain text over two lines, cut on its last line
           "docs/runs/cut_run.yml": b"notes: first line\r\n  second line fixed in PR #12\r\n"}
    for relative, body in cut.items():
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_bytes(body)
    context = SimpleNamespace(
        repo_root=str(tmp_path),
        read_repo_text=lambda relative: (tmp_path / relative).read_bytes().decode("utf-8"))
    findings = checks.check_cut_texts(context)
    assert sorted((finding.record, finding.severity) for finding in findings) == sorted(
        (relative, checks.FAIL) for relative in cut)


# -- D9-route: every input a pipeline reads has a route, and the route fits the record ----- #

def _route_context(datasets, tracked=(), needed=("popsim_mid",)):
    from types import SimpleNamespace
    stages = [{"stage": "demo.stage", "inputs": [record["dataset"] for record in datasets]}]
    return SimpleNamespace(
        datasets=datasets, stages=stages,
        pipeline_nodes={"popsim_mid": {"demo.stage"} if "popsim_mid" in needed else set(),
                        "popsim_open": set(), "simple_ipf_open": set()},
        is_tracked=lambda path: path in tracked)


def _routed(route="download", committed=False, path="eqasim-data/data/demo.csv", read=True):
    record = {"dataset": "demo", "used_by": [], "storage": {"expected_path": path, "committed": committed}}
    if route:
        record["distribution"] = {"route": route}
    return record


@pytest.mark.parametrize("record, tracked, severity", [
    (_routed(), (), checks.OK),
    (_routed(route=None), (), checks.FAIL),
    (_routed(route="provided"), (), checks.FAIL),
    (_routed(route="provided", committed=True), (), checks.OK),
    (_routed(route="download", committed=True), (), checks.FAIL),
    (_routed(path="downloads/demo.csv"), (), checks.FAIL),
    (_routed(path="see the README"), (), checks.FAIL),
    (_routed(route="provided", committed=True, path="docs/data/demo.csv"), ("docs/data/demo.csv",), checks.OK),
    (_routed(route="provided", committed=True, path="docs/data/demo.csv"), (), checks.FAIL),
])
def test_route_check_rules(record, tracked, severity):
    findings = checks.check_distribution_routes(_route_context([record], tracked))
    assert ({finding.severity for finding in findings if finding.record == "demo"} or {checks.OK}) == {severity}
    assert {finding.check for finding in findings} == {"D9-route"}


def test_route_check_ignores_a_dataset_no_pipeline_reads():
    record = _routed(route=None)
    findings = checks.check_distribution_routes(_route_context([record], needed=()))
    assert checks.FAIL not in {finding.severity for finding in findings}


def test_route_check_is_registered_before_the_freshness_check():
    names = [check.__name__ for check in checks.ALL_CHECKS]
    assert names.index("check_distribution_routes") < names.index("check_generated_freshness")


def test_every_dataset_a_pipeline_reads_has_a_route_in_the_real_registries(context):
    findings = checks.check_distribution_routes(context)
    assert [finding for finding in findings if finding.severity == checks.FAIL] == []
    assert sum(1 for record in context.datasets if (record.get("distribution") or {}).get("route")) >= 113


@pytest.mark.parametrize("config, pipeline", [
    ("config_smoke_simple_ipf.yml", "simple_ipf_open"),
    ("config_smoke_popsim_open_mini.yml", "popsim_open"),
])
def test_an_open_smoke_needs_no_applied_or_requested_dataset(context, config, pipeline):
    """The download guide promises that these two smokes read neither the MiD package nor a request-only table."""
    pytest.importorskip("synpp", reason="DAG extraction requires synpp (eqasim env)")
    from braunschweig.documentation import dag, distribution
    nodes = set(dag.extract(REPO_ROOT, os.path.join("configs", "fixtures", config), None)["nodes"])
    stages = {stage["stage"]: stage for stage in context.stages}
    blocked = sorted(record["dataset"] for record in context.datasets
                     if (record.get("distribution") or {}).get("route") in ("apply", "on_request")
                     and distribution.needed_in_graph(record["dataset"], pipeline, nodes, context))
    assert blocked == []
    assert stages, "stage records must load"


# -- D10-download-guide: the record holds what the guide page needs ----------------------- #

def _guide(route, **block):
    record = _routed(route=route)
    record["distribution"] = {"route": route, **block}
    return record


_STEP = {"action": "Open it.", "page": "https://example.org"}
_VERSION = {"label": "x", "files": [{"path": "eqasim-data/data/a", "sha256": "a" * 64, "bytes": 1}]}
_COMPLETE = [
    _guide("provided", recompute="public_sources"),
    _guide("download", steps=[_STEP], version_used=_VERSION, verified="2026-12-28"),
    _guide("download", steps=[{"action": "Get it.", "file": "https://example.org/a", "save_as": "eqasim-data/data/a"}],
           version_used=_VERSION, verified="unverified: no account"),
    _guide("generate", prepare="python scripts/x.py", verified="2026-12-28"),
    _guide("generate", steps=[{"action": "Run it."}], verified="2026-12-28"),
    _guide("apply", steps=[_STEP]),
    _guide("on_request", steps=[_STEP]),
]
_INCOMPLETE = [
    (_guide("provided"), ["recompute"]),
    (_guide("download"), ["steps", "version_used", "verified"]),
    (_guide("download", steps=[{"action": "Do it."}], version_used={"label": "x"}, verified="2026-12-28"),
     ["steps"]),
    (_guide("generate"), ["prepare or steps", "verified"]),
    (_guide("apply", steps=[{"action": "Ask."}]), ["steps"]),
    (_guide("on_request"), ["steps"]),
]


@pytest.mark.parametrize("record", _COMPLETE)
def test_a_complete_record_passes_the_guide_check(record):
    findings = checks.check_distribution_complete(_route_context([record]))
    assert [(finding.check, finding.severity) for finding in findings] == [("D10-download-guide", checks.OK)]


@pytest.mark.parametrize("record, missing", _INCOMPLETE)
def test_an_incomplete_record_gets_one_failure_that_lists_everything_missing(record, missing):
    findings = checks.check_distribution_complete(_route_context([record]))
    assert [(finding.record, finding.check, finding.severity) for finding in findings] == [
        ("demo", "D10-download-guide", checks.FAIL)]
    assert all(word in findings[0].message for word in missing)


def test_the_guide_check_ignores_a_dataset_no_pipeline_reads():
    findings = checks.check_distribution_complete(_route_context([_guide("download")], needed=()))
    assert [finding.severity for finding in findings] == [checks.OK]


def test_the_guide_check_is_registered_before_the_freshness_check_and_passes_the_repository(context):
    names = [check.__name__ for check in checks.ALL_CHECKS]
    assert names.index("check_distribution_complete") < names.index("check_generated_freshness")
    assert checks.FAIL not in {finding.severity for finding in checks.check_distribution_complete(context)}


@pytest.mark.parametrize("strict, severity", [(False, checks.WARN), (True, checks.FAIL)])
def test_a_view_that_main_does_not_have_yet_warns_on_a_branch_and_fails_in_strict_mode(
        context, monkeypatch, strict, severity):
    # A branch may not commit a new view (ADR-0168), so a view absent from the branch is expected there.
    views = render.render_all(context)
    monkeypatch.setattr(context, "strict_views", strict)
    monkeypatch.setattr(context, "exists", lambda path: not path.endswith("DOWNLOADS.md"))
    monkeypatch.setattr(context, "read_repo_text", lambda path: views[os.path.basename(path)])
    findings = checks.check_generated_freshness(context)
    assert [(finding.record, finding.severity) for finding in findings] == [
        ("docs/generated/DOWNLOADS.md".replace("/", os.sep), severity)]
