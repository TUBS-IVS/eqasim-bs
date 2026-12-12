"""Plan or run duration-weighted groups of regression test files.

The baseline CSV sums JUnit case times per file in milliseconds from serial Actions
run 48982412761 (https://github.com/TUBS-IVS/eqasim-bs/actions/runs/48982412761).
The weights include pytest fixture setup and exclude runner setup and collection.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from configparser import ConfigParser
import csv
from fnmatch import fnmatch
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from braunschweig.parallelism import SINGLE_THREAD_BLAS_ENV  # noqa: E402

WEIGHTS_PATH = REPO_ROOT / "scripts" / "ci_test_weights.csv"
# Serial timings charge expensive session fixtures to their first consumer.
# Keep full fleet draws and the local HSN/TSN lookup together. A second group
# shares just the committed sampler, to avoid one oversized fleet worker.
SHARED_FIXTURE_GROUPS = (
    ("tests/test_regular_locations_stage.py", "tests/test_synpp_fork_order_after.py"),
    ("tests/test_audit_synpp_helper_hash.py", "tests/test_token_refactor_coverage.py"),
    (
        "tests/test_feasible_fuels.py", "tests/test_fleet_consistency_e2e.py",
        "tests/test_fleet_sampling_de.py", "tests/test_hsn_tsn_match.py", "tests/test_run_fleet_stage.py",
    ),
    (
        "tests/test_braunschweig_data.py", "tests/test_electric_euro.py", "tests/test_fleet_b1_euro_kreis.py",
        "tests/test_fleet_b1_fuel_marginal.py", "tests/test_fleet_ev_income_tilt.py",
        "tests/test_fleet_grid_tilt_wiring.py", "tests/test_fleet_model_fuel_weight.py",
        "tests/test_vehicles_per_household.py", "tests/test_wohnmobile_age_tilt.py",
    ),
)
# pytest.ini inherits these defaults from pytest's Python collection and recursion rules.
PYTHON_FILES = ("test_*.py", "*_test.py")
NORECURSEDIRS = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")


def github_run() -> dict[str, str]:
    """Bind both producer and verifier to the checked-out Actions commit and attempt."""
    identity = {key: os.environ.get(f"GITHUB_{key.upper()}", "")
                for key in ("sha", "run_id", "run_attempt")}
    if not all(identity.values()):
        raise ValueError("GITHUB_SHA, GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT are required")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    if identity["sha"] != head:
        raise ValueError(f"GITHUB_SHA does not match checked-out HEAD {head}")
    return identity


def discover_test_files(root: Path) -> list[str]:
    """Discover Python test files using the repository pytest.ini patterns."""
    config = ConfigParser(interpolation=None)
    with (root / "pytest.ini").open(encoding="utf-8") as source:
        config.read_file(source)
    settings = config["pytest"]
    patterns = shlex.split(settings["python_files"]) if "python_files" in settings else PYTHON_FILES
    ignored = shlex.split(settings["norecursedirs"]) if "norecursedirs" in settings else NORECURSEDIRS
    tests = root / "tests"

    def matches(path, patterns):
        return any(fnmatch(path.as_posix() if "/" in pattern else path.name, pattern)
                   for pattern in patterns)

    pending = [tests]
    files = []
    while pending:
        for path in pending.pop().iterdir():
            if path.is_dir() and not path.is_symlink() and not matches(path, ignored):
                pending.append(path)
            elif path.suffix == ".py" and path.is_file() and matches(path, patterns):
                files.append(path.relative_to(root).as_posix())
    return sorted(files)


def load_weights(target_os: str) -> dict[str, int]:
    """Read the selected platform's duration per file in integer milliseconds."""
    column = f"{target_os}_ms"
    weights = {}
    with WEIGHTS_PATH.open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            path = row["path"]
            duration = int(row[column])
            if not path or path in weights or duration < 0:
                raise ValueError(f"{WEIGHTS_PATH}: invalid or duplicate weight for {path!r}")
            weights[path] = duration
    return weights


def assign_shards(
    files: Iterable[str], weights: Mapping[str, int], count: int
) -> list[list[str]]:
    """Partition distinct paths by longest processing time first, using current measured files.

    Equal-duration files are ordered by path. Equal shard loads are resolved by file
    count, then by zero-based shard index. Files within each group run in path order.
    """
    paths = set(files)
    if not 1 <= count <= len(paths):
        raise ValueError(f"shard count must be between 1 and {len(paths)}, got {count}")
    durations: dict[str, int | float] = {path: weights[path] for path in paths if path in weights}
    if not durations:
        raise ValueError("no measured weights for the discovered tests")
    typical = median(durations.values())
    for path in paths - durations.keys():
        durations[path] = typical

    units = []
    for consumers in SHARED_FIXTURE_GROUPS:
        group = tuple(path for path in consumers if path in paths)
        # Keep enough independent units to fill even one-shard-per-file diagnostics.
        if len(group) > 1 and len(paths) - len(group) + len(units) + 1 >= count:
            units.append(group)
            paths.difference_update(group)
    units.extend((path,) for path in paths)

    groups = [[] for _ in range(count)]
    loads = [0] * count
    weighted_units = [(sum(durations[path] for path in unit), unit) for unit in units]
    for duration, unit in sorted(weighted_units, key=lambda item: (-item[0], item[1])):
        index = min(range(count), key=lambda index: (loads[index], len(groups[index]), index))
        groups[index].extend(unit)
        loads[index] += duration
    return [sorted(group) for group in groups]


def run_worker(
    target_os: str, index: int, groups: list[list[str]], junit: Path,
    identity: dict[str, str], parallel: bool,
) -> int:
    """Run one file group in its own pytest process and attest its result."""
    selected = groups[index]
    junit.parent.mkdir(parents=True, exist_ok=True)
    junit.unlink(missing_ok=True)
    manifest = {**identity, "os": target_os, "count": len(groups), "index": index, "files": selected}
    manifest_path = junit.with_name(junit.name + ".shard.json")
    manifest_path.unlink(missing_ok=True)
    print(f"{target_os} shard {index}/{len(groups)} (zero-based): {len(selected)} files, "
          f"{manifest_path}", flush=True)

    with TemporaryDirectory(prefix="eqasim-ci-shard-") as directory:
        arguments = Path(directory) / "tests.txt"
        arguments.write_text("\n".join(selected) + "\n", encoding="utf-8")
        command = [sys.executable, str(REPO_ROOT / "scripts" / "run_tests.py"),
                   "--durations=30", f"--junitxml={junit}", f"@{arguments}"]
        if parallel:
            # The checkout-wide local evidence and pytest cache are single-writer.
            # CI verifies each worker's manifest and JUnit instead.
            command.extend(["--no-evidence", "-o", f"cache_dir={directory}/cache"])
            result = subprocess.run(command, cwd=REPO_ROOT, env={**os.environ, **SINGLE_THREAD_BLAS_ENV},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            print(result.stdout.decode("utf-8", errors="replace"), end="", flush=True)
            exit_code = result.returncode
        else:
            exit_code = subprocess.call(command, cwd=REPO_ROOT)
    # A cancelled invocation cannot leave a previous manifest or attest completion.
    manifest.update(exit_code=exit_code,
                    junit_sha256=hashlib.sha256(junit.read_bytes()).hexdigest() if junit.is_file() else None)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--os", required=True, choices=["windows", "linux"])
    common.add_argument("--count", required=True, type=int, help="Number of runners on this platform.")
    common.add_argument("--workers", type=int, default=1, help="Concurrent test processes per runner.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", parents=[common], help="Print all file groups as JSON.")
    run = commands.add_parser("run", parents=[common], help="Run the groups assigned to one runner and write JUnit.")
    run.add_argument("--index", required=True, type=int, help="Zero-based runner index.")
    run.add_argument("--junit", required=True, type=Path,
                     help="Report path. Parallel workers each use a numbered subdirectory.")
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be positive")

    try:
        files = discover_test_files(REPO_ROOT)
        weights = load_weights(args.os)
        groups = assign_shards(files, weights, args.count * args.workers)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))

    # Keep plan stdout machine-readable. Report drift on both plan and run.
    missing = sorted(set(files) - weights.keys())
    stale = sorted(weights.keys() - set(files))
    print(f"{args.os} timings: {len(files) - len(missing)}/{len(files)} measured, "
          f"{len(missing)} unmeasured ({len(missing) / len(files):.1%}) using the median, "
          f"{len(stale)} stale rows", file=sys.stderr)
    # Timing drift affects load balance only. Report it once per platform.
    if len(missing) * len(groups) >= len(files) and (args.command == "plan" or args.index == 0):
        print(f"::warning::{args.os}: {len(missing)}/{len(files)} files have no measured timings. "
              "Refresh scripts/ci_test_weights.csv from a forced serial run (ADR-0236).", file=sys.stderr)
    if missing:
        print(f"Unmeasured: {missing}", file=sys.stderr)
    if stale:
        print(f"Stale: {stale}", file=sys.stderr)

    if args.command == "plan":
        print(json.dumps({"os": args.os, "count": len(groups), "shards": groups}))
        return 0
    if not 0 <= args.index < args.count:
        parser.error(f"shard index must be between 0 and {args.count - 1}, got {args.index}")

    identity = {}
    if os.environ.get("GITHUB_ACTIONS") or os.environ.get("GITHUB_SHA"):
        identity = github_run()
        if args.os != platform.system().lower():
            parser.error(f"--os {args.os} does not match this {platform.system()} runner")

    junit = args.junit.resolve()
    if args.workers == 1:
        return run_worker(args.os, args.index, groups, junit, identity, False)

    # Partition once across all workers. Each runner owns a contiguous range.
    def launch(worker):
        index = args.index * args.workers + worker
        report = junit.parent / str(worker) / junit.name
        return run_worker(args.os, index, groups, report, identity, True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(launch, range(args.workers)))
    return int(any(results))


if __name__ == "__main__":
    raise SystemExit(main())
