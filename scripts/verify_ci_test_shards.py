"""Verify a platform's unmerged Actions shard artifacts and combine their pytest JUnit suites."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ci_test_shards as shards


def read_suite(data: bytes) -> ET.Element:
    """Check pytest's suite and case counts while keeping its original XML nodes."""
    root = ET.fromstring(data)
    if root.tag != "testsuites" or len(root) != 1 or root[0].tag != "testsuite":
        raise ValueError("expected a single pytest testsuite")
    suite = root[0]
    cases = suite.findall("testcase")
    if any(node.tag not in {"testcase", "properties"} for node in suite):
        raise ValueError("unexpected child in pytest testsuite")
    counts = {key: int(suite.attrib[key]) for key in ("tests", "errors", "failures", "skipped")}
    for case in cases:
        if "name" not in case.attrib or any(node.tag not in {
            "properties", "skipped", "failure", "error", "system-out", "system-err"
        } for node in case):
            raise ValueError("invalid pytest testcase")
    for tag, key in [("failure", "failures"), ("error", "errors"), ("skipped", "skipped")]:
        if sum(len(case.findall(tag)) for case in cases) != counts[key]:
            raise ValueError(f"{key} count differs from pytest cases")
    # Pytest emits two XML cases when both the call and teardown fail for one test.
    if not len(cases) - min(counts["errors"], counts["failures"]) <= counts["tests"] <= len(cases):
        raise ValueError("test count differs from pytest cases")
    return suite


def combine(target_os: str, count: int, artifacts: Path, output: Path, jobs_result: str,
            workers: int = 1) -> bool:
    output.unlink(missing_ok=True)
    if workers < 1:
        raise ValueError("--workers must be positive")
    if jobs_result not in {"success", "failure"}:
        raise ValueError(f"shard jobs were {jobs_result}")
    identity = shards.github_run()
    groups = shards.assign_shards(shards.discover_test_files(shards.REPO_ROOT),
                                  shards.load_weights(target_os), count * workers)
    prefix = "shard-{os}-{run_id}-{run_attempt}-{sha}-".format(os=target_os, **identity)
    expected = {prefix + str(index) for index in range(count)}
    actual = {entry.name for entry in artifacts.iterdir()}
    if expected != actual:
        raise ValueError(f"artifact mismatch: missing {sorted(expected - actual)}, "
                         f"unexpected {sorted(actual - expected)}")

    combined = ET.Element("testsuites", name="pytest tests")
    red = []
    for index, files in enumerate(groups):
        job, worker = divmod(index, workers)
        directory = artifacts / f"{prefix}{job}"
        try:
            if workers > 1:
                if worker == 0 and {p.name for p in directory.iterdir()} != {str(i) for i in range(workers)}:
                    raise ValueError("unexpected or missing worker directories")
                directory /= str(worker)
            report = directory / "test-results.xml"
            sidecar = directory / "test-results.xml.shard.json"
            if set(directory.iterdir()) != {report, sidecar}:
                raise ValueError("expected the JUnit report and its manifest")
            manifest = json.loads(sidecar.read_text(encoding="utf-8"))
            data = report.read_bytes()
            required = {**identity, "os": target_os, "index": index, "count": len(groups), "files": files,
                        "junit_sha256": hashlib.sha256(data).hexdigest()}
            if not isinstance(manifest, dict):
                raise ValueError("invalid manifest")
            for key, value in required.items():
                if type(manifest.get(key)) is not type(value) or manifest[key] != value:
                    raise ValueError(f"manifest {key} mismatch")
            exit_code = manifest.get("exit_code")
            if type(exit_code) is not int:
                raise ValueError("missing or invalid exit code")
            suite = read_suite(data)
        except (OSError, ValueError, KeyError, ET.ParseError) as error:
            raise ValueError(f"{directory.relative_to(artifacts)}: {error}") from error
        if (exit_code or int(suite.attrib["failures"]) or int(suite.attrib["errors"])
                or not int(suite.attrib["tests"])):
            red.append(index)
        combined.append(suite)

    output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(combined).write(output, encoding="utf-8", xml_declaration=True)
    if red or jobs_result != "success":
        print(f"platform failed: shard jobs={jobs_result}, unsuccessful reports={red}", file=sys.stderr)
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--os", required=True, choices=["linux", "windows"])
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--workers", type=int, default=1, help="Expected test processes per runner.")
    parser.add_argument("--artifacts", type=Path, required=True, help="Platform download directory.")
    parser.add_argument("--junit", type=Path, required=True, help="Combined output report.")
    parser.add_argument("--jobs-result", required=True, choices=["success", "failure", "skipped", "cancelled"],
                        help="Actual Actions needs result for this platform's shard jobs.")
    args = parser.parse_args(argv)
    try:
        return 0 if combine(args.os, args.count, args.artifacts, args.junit, args.jobs_result, args.workers) else 1
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"platform verification failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
