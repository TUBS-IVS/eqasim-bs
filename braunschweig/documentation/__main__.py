"""CLI for the model registry and documentation system.

    python -m braunschweig.documentation check [--quiet] [--no-dag] [--strict-views]
    python -m braunschweig.documentation build
    python -m braunschweig.documentation dag [pipeline ...]
    python -m braunschweig.documentation usage [--pipeline popsim_open]
    python -m braunschweig.documentation handbook <command> ...

``check`` resolves every declared pointer (registries, ADRs, run manifests,
resolved production config, DAG snapshots, README references) and exits 1 when
any finding is FAIL; WARN and SKIP never fail the command -- an honest "not
measured yet" must stay reportable. A stale generated view is WARN on a branch
and FAIL with ``--strict-views`` (ADR-0168). ``build`` regenerates
docs/generated/*; only main's generated-views workflow commits them.
``dag`` re-extracts the synpp DAG snapshots (requires the scientific env).
``handbook`` runs the commands of the model handbook (handbook/cli.py).
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

#: Repository root: this file is <root>/braunschweig/documentation/__main__.py
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m braunschweig.documentation",
                                     description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "build", "dag", "usage"))
    parser.add_argument("pipelines", nargs="*",
                        help="dag only: subset of pipeline snapshots to re-extract")
    parser.add_argument("--pipeline", help="usage: only the datasets this pipeline needs")
    parser.add_argument("--repo-root", default=REPO_ROOT)
    parser.add_argument("--quiet", action="store_true",
                        help="check: print only WARN and FAIL findings")
    parser.add_argument("--no-dag", action="store_true",
                        help="check: skip the DAG-freshness re-extraction (CI mode)")
    parser.add_argument("--strict-views", action="store_true",
                        help="check: a stale generated view is FAIL, not WARN (main, ADR-0168)")
    return parser


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    handbook = argv[:1] == ["handbook"]  # has commands and options of its own
    args = None if handbook else _build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # Registry notes legitimately quote Unicode from the historical documents;
    # Windows consoles default to a legacy code page that cannot print them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")

    if handbook:
        from braunschweig.documentation.handbook import cli
        return cli.main(argv[1:])

    if args.command == "dag":
        from braunschweig.documentation import dag
        written = dag.write_snapshots(args.repo_root, args.pipelines or None)
        print(f"extracted {len(written)} DAG snapshot(s)")
        return 0

    from braunschweig.documentation.checks import (FAIL, OK, SKIP, WARN,
                                                   CheckContext, run_all_checks)

    context = CheckContext(args.repo_root, use_dag_extraction=not args.no_dag,
                           strict_views=args.strict_views)

    if args.command == "build":
        from braunschweig.documentation import render
        written = render.write_all(context, args.repo_root)
        for path in written:
            print(f"wrote {path}")
        return 0

    if args.command == "usage":
        from braunschweig.documentation import distribution
        return distribution.print_usage(context, args.pipeline)

    findings = run_all_checks(context)
    for finding in findings:
        if args.quiet and finding.severity in (OK, SKIP):
            continue
        print(finding)
    counts = {level: sum(1 for f in findings if f.severity == level)
              for level in (OK, WARN, FAIL, SKIP)}
    print(f"\n{len(context.features)} features, {len(context.stages)} stages, "
          f"{len(context.datasets)} datasets, {len(context.adrs)} ADRs, "
          f"{len(context.manifests)} run manifests")
    print(f"{counts[OK]} OK, {counts[WARN]} WARN, {counts[FAIL]} FAIL, "
          f"{counts[SKIP]} SKIP")
    _record_check_evidence(args, counts[FAIL], counts[WARN])
    return 1 if counts[FAIL] else 0


def _record_check_evidence(args, fail_count: int, warn_count: int) -> None:
    """Write ``.claude/gate/docs-check.json`` for the local push gate.

    The gate (docs/codebase/notes/agent-process-automation.md) accepts it only for a
    clean HEAD with ``fail_count == 0``; a writer failure never changes the exit code.
    """
    from braunschweig import gate_evidence
    try:
        payload = {**gate_evidence.git_state(args.repo_root), "fail_count": fail_count,
                   "warn_count": warn_count, "no_dag": args.no_dag,
                   "command": [sys.executable, "-m", "braunschweig.documentation", "check"]
                   + (["--no-dag"] if args.no_dag else []),
                   "finished_at": gate_evidence.now_iso()}
        path = gate_evidence.write_evidence(args.repo_root, "docs-check.json", payload)
        print(f"evidence: {path} (fail={fail_count}, head={payload['head']}, "
              f"dirty={payload['dirty']})")
    except Exception as error:  # evidence is advisory here; never mask the check result
        print(f"could not write documentation-check evidence: {error}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
