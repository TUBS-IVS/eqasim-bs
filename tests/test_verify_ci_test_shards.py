import hashlib
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree as ET

import pytest

from scripts import ci_test_shards as shards
from scripts import verify_ci_test_shards as verifier


@pytest.fixture(scope="module")
def sha():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=shards.REPO_ROOT, text=True).strip()


@pytest.fixture
def artifacts(tmp_path, monkeypatch, sha):
    for key, value in [("GITHUB_SHA", sha), ("GITHUB_RUN_ID", "91"), ("GITHUB_RUN_ATTEMPT", "2")]:
        monkeypatch.setenv(key, value)
    root = tmp_path / "download"
    output = tmp_path / "test-results.xml"
    paths = ["tests/test_a.py", "tests/test_b.py", "tests/test_pipeline_only.py"]
    monkeypatch.setattr(shards, "discover_test_files", lambda root: paths)
    monkeypatch.setattr(shards, "load_weights", lambda os: dict(zip(paths, [4, 2, 1])))
    groups = [[paths[0]], paths[1:]]
    reports = []
    for index, files in enumerate(groups):
        directory = root / f"shard-linux-91-2-{sha}-{index}"
        directory.mkdir(parents=True)
        report = directory / "test-results.xml"
        # Collection skips can have an empty classname. Repeated case names are legitimate.
        module = files[0][:-3].replace("/", ".")
        cases = (f'<testcase classname="" name="{module}"><skipped message="missing data" /></testcase>'
                 f'<testcase classname="{module}" name="param[1]" />' * 2)
        report.write_text(f'<testsuites><testsuite tests="4" failures="0" errors="0" skipped="2">'
                          f'{cases}</testsuite></testsuites>', encoding="utf-8")
        manifest = {"sha": sha, "run_id": "91", "run_attempt": "2", "os": "linux",
                    "count": 2, "index": index, "files": files, "exit_code": 0,
                    "junit_sha256": hashlib.sha256(report.read_bytes()).hexdigest()}
        sidecar = directory / "test-results.xml.shard.json"
        sidecar.write_text(json.dumps(manifest), encoding="utf-8")
        reports.append((report, sidecar))
    args = ["--os", "linux", "--count", "2", "--artifacts", str(root), "--junit", str(output)]
    return args, output, reports


@pytest.mark.parametrize("failed", [False, True])
def test_each_worker_must_finish_and_supply_its_own_cases(tmp_path, monkeypatch, failed):
    """Two workers sharing each checkout must not overwrite or hide a sibling's result."""
    platform = shards.platform.system().lower()
    identity = {"sha": "abc", "run_id": "91", "run_attempt": "2"}
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(shards, "github_run", lambda: identity)
    paths = [f"tests/test_{letter}.py" for letter in "abcd"]
    monkeypatch.setattr(shards, "discover_test_files", lambda root: paths)
    monkeypatch.setattr(shards, "load_weights", lambda os: dict.fromkeys(paths, 1))

    def run_tests(command, **kwargs):
        # Exercise the argument files and real report paths without starting eight interpreters.
        report = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("--junitxml=")))
        case, = Path(next(arg[1:] for arg in command if arg.startswith("@"))).read_text().splitlines()
        report.write_text('<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0">'
                          f'<testcase name="{case}"/></testsuite></testsuites>', encoding="utf-8")
        status = 2 if failed and case == "tests/test_c.py" else 0
        return subprocess.CompletedProcess(command, status, stdout=b"")

    monkeypatch.setattr(subprocess, "run", run_tests)
    root = tmp_path / "download"
    output = tmp_path / "combined.xml"
    common = ["--os", platform, "--count", "2", "--workers", "2"]
    for index in range(2):
        report = root / f"shard-{platform}-91-2-abc-{index}" / "test-results.xml"
        status = shards.main(["run", *common, "--index", str(index), "--junit", str(report)])
        assert (status != 0) == (failed and index == 1)

    verify = [*common, "--jobs-result", "success", "--artifacts", str(root), "--junit", str(output)]
    assert (verifier.main(verify) != 0) == failed
    assert sorted(case.get("name") for case in ET.parse(output).iter("testcase")) == paths
    next(root.rglob("*.shard.json")).unlink()
    assert verifier.main(verify) != 0
    assert not output.exists()


def test_platform_report_preserves_every_case_and_suite(artifacts):
    args, output, _ = artifacts
    assert verifier.main([*args, "--jobs-result", "success"]) == 0
    suites = ET.parse(output).getroot().findall("testsuite")
    assert [suite.get("tests") for suite in suites] == ["4", "4"]
    assert sum(len(s.findall("testcase[@name='param[1]']")) for s in suites) == 4
    assert sum(len(s.findall("testcase/skipped[@message='missing data']")) for s in suites) == 4


@pytest.mark.parametrize("defect", ["missing", "wrong_files", "repeated_index", "stale_attempt",
                                   "wrong_xml", "invalid_xml", "bad_total", "cancelled", "skipped"])
def test_incomplete_platform_cannot_pass(artifacts, defect):
    args, output, reports = artifacts
    report, sidecar = reports[0]
    meta = json.loads(sidecar.read_text())
    output.write_text("stale success")
    result = "success"
    if defect == "missing":
        report.unlink()
        sidecar.unlink()
        report.parent.rmdir()
    elif defect in {"cancelled", "skipped"}:
        result = defect  # A passing report cannot replace a completed job.
    elif defect == "wrong_xml":
        report.write_bytes(report.read_bytes() + b"\n")
    elif defect in {"invalid_xml", "bad_total"}:
        data = b"<truncated" if defect == "invalid_xml" else report.read_bytes().replace(b'tests="4"', b'tests="3"')
        report.write_bytes(data)
        meta["junit_sha256"] = hashlib.sha256(data).hexdigest()
    else:
        meta.update({"wrong_files": {"files": meta["files"][1:]}, "repeated_index": {"index": 1},
                     "stale_attempt": {"run_attempt": "1"}}[defect])
    if sidecar.exists():
        sidecar.write_text(json.dumps(meta))
    assert verifier.main([*args, "--jobs-result", result]) != 0
    assert not output.exists()


@pytest.mark.parametrize("exit_code, outcome", [(1, "failure"), (1, "error"), (2, None), (0, "failure")])
def test_completed_red_shard_keeps_diagnostics_and_fails_platform(artifacts, exit_code, outcome):
    args, output, reports = artifacts
    report, sidecar = reports[1]
    suite = ET.parse(report).getroot()[0]
    if outcome:
        ET.SubElement(suite.findall("testcase")[1], outcome).text = "deliberate fault"
        suite.set({"failure": "failures", "error": "errors"}[outcome], "1")
    root = ET.Element("testsuites")
    root.append(suite)
    ET.ElementTree(root).write(report)
    meta = json.loads(sidecar.read_text())
    meta.update(exit_code=exit_code, junit_sha256=hashlib.sha256(report.read_bytes()).hexdigest())
    sidecar.write_text(json.dumps(meta))
    assert verifier.main([*args, "--jobs-result", "success"]) != 0
    if outcome:
        assert ET.parse(output).find(f".//testcase/{outcome}").text == "deliberate fault"
