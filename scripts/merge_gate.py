"""Merge gate: merge a low-risk pull request without a person (ADR-0237, issue #797).

The decision is model-free and has two parts:

1. **Class.** A pull request is *automatic* only if every changed file matches
   ``automatic_paths`` and none matches ``manual_paths`` of ``.github/merge-gate.yml``, no changed
   file of a guarded package is one that code outside those packages depends on, it comes from a
   branch of this repository, its author has write access, it targets the default branch, is no
   draft, carries no manual label and has a filled "Behaviour change?" section. Everything else
   is *manual*.
2. **Readiness.** An automatic pull request is *ready* once every required check has passed on
   its head commit, no workflow run for that commit is still unfinished, the newest run of the
   handbook workflow for it, if there is one, has not failed, every run of the advisory review
   workflow for it has finished successfully, the review holds no open finding, no other
   review thread is unresolved, no person requested changes, and, where it changes code, the
   review has completed a round on the head commit itself.

A ready automatic pull request is merged in the same run, bound to the head commit the run read.
The gate keeps no standing request: nothing it did earlier can merge a later commit, and a run
that fails for any reason merges nothing.

The gate needs a token of its own to merge (``MERGE_GATE_TOKEN``): a merge caused by the workflow
token starts no workflow, so neither the regression run on main nor the rebuild of the generated
views would follow. Without the token the gate only reports its decision.

It uses the standard library and ``gh`` only: the job that holds the token installs no package.

Usage (the workflow passes the event through the environment, never through the command line):
    python scripts/merge_gate.py evaluate --repo OWNER/NAME --pr 123            # report only
    python scripts/merge_gate.py evaluate --repo OWNER/NAME --pr 123 --apply    # merge when ready
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / ".github" / "merge-gate.yml"

#: Keys ``.github/merge-gate.yml`` must hold, with the type of their value.
CONFIG_KEYS = {
    "automatic_paths": list,
    "manual_paths": list,
    "import_guarded_packages": list,
    "import_guard_ignored_roots": list,
    "review_required_paths": list,
    "required_checks": list,
    "required_body_section": str,
    "manual_label": str,
    "review_workflow_file": str,
    "merge_method": str,
}
#: The one list that may be empty; any other empty list or text would switch a part of the gate
#: off without a word.
_MAY_BE_EMPTY = ("import_guard_ignored_roots",)
#: Permissions on the repository (GitHub's legacy names) with which a person could merge by hand.
WRITE_PERMISSIONS = ("admin", "write")
#: The gate's own workflow, as GitHub names it in a run's ``path``.
GATE_WORKFLOW_PATH = ".github/workflows/merge-gate.yml"
#: The workflow that builds and checks the model handbook. It cannot be a required check: a pull
#: request that touches none of its paths has no run, and a required check without a run blocks.
HANDBOOK_WORKFLOW_PATH = ".github/workflows/handbook.yml"
MERGE_METHODS = ("merge", "squash", "rebase")

#: The review's own record in its summary comment (TUBS-IVS/claude-pr-review, schema 1).
_REVIEW_STATE_MARKER = "<!-- claude-pr-review:state "
_REVIEW_STATE_PATTERN = re.compile(re.escape(_REVIEW_STATE_MARKER) + r"(\{.*\}) -->", re.DOTALL)
REVIEW_STATE_SCHEMA = 1
REVIEW_COMMENT_AUTHOR = "github-actions[bot]"

#: App whose check runs count as the required checks (GitHub Actions; the ruleset pins the same app).
CHECK_APP = "github-actions"

#: Name of the environment variable that holds the token the gate merges with.
TOKEN_VARIABLE = "MERGE_GATE_TOKEN"


@dataclasses.dataclass(frozen=True)
class Decision:
    """Outcome of one evaluation. ``manual_reasons`` empty means the automatic class."""

    manual_reasons: List[str]
    waiting_reasons: List[str]

    @property
    def automatic(self) -> bool:
        return not self.manual_reasons

    @property
    def ready(self) -> bool:
        return self.automatic and not self.waiting_reasons


# --- the rule file ------------------------------------------------------------------------------

_RULE_SCALAR = re.compile(r'([a-z_]+): "([^"\\]*)"')
_RULE_LIST_KEY = re.compile(r"([a-z_]+):")
_RULE_LIST_ITEM = re.compile(r'  - "([^"\\]*)"')


def parse_rule(text: str, source: str = "rule") -> Dict[str, Any]:
    """Read the rule file's small subset of YAML without a YAML library.

    The job that holds the merge token must not install a package, so the rule is restricted to
    what this reads: comment lines, ``key: "text"`` and ``key:`` followed by ``  - "text"`` items,
    all strings in double quotes without a backslash. Any other line fails the gate; a test
    compares this reader with a YAML library on the real file.
    """
    config: Dict[str, Any] = {}
    items: Optional[List[str]] = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        scalar, list_key, item = (pattern.fullmatch(line) for pattern in (_RULE_SCALAR, _RULE_LIST_KEY, _RULE_LIST_ITEM))
        if item and items is not None:
            items.append(item.group(1))
            continue
        if scalar:
            key, value, items = scalar.group(1), scalar.group(2), None
        elif list_key:
            items = []
            key, value = list_key.group(1), items
        else:
            raise ValueError(f"{source}, line {number}: {raw!r} is not understood. The rule file allows only comment "
                             'lines, `key: "text"` and `key:` followed by `  - "text"` items.')
        if key in config:
            raise ValueError(f"{source}, line {number}: the key '{key}' appears twice.")
        config[key] = value
    return config


def load_config(path: Path = CONFIG_PATH) -> Dict[str, Any]:
    """Read and validate the gate's rule; a malformed rule fails the gate instead of guessing."""
    config = parse_rule(path.read_text(encoding="utf-8"), str(path))
    problems = [f"key '{key}' must be a {kind.__name__}" for key, kind in CONFIG_KEYS.items()
                if not isinstance(config.get(key), kind)]
    problems += [f"unknown key '{key}'" for key in config if key not in CONFIG_KEYS]
    for key, kind in CONFIG_KEYS.items():
        if kind is list and isinstance(config.get(key), list) and any(not entry.strip() for entry in config[key]):
            problems.append(f"'{key}' holds an empty entry")
    if isinstance(config.get("merge_method"), str) and config["merge_method"] not in MERGE_METHODS:
        problems.append(f"'merge_method' must be one of {MERGE_METHODS}, got {config['merge_method']!r}")
    for key in CONFIG_KEYS:
        value = config.get(key)
        if (value == [] or (isinstance(value, str) and not value.strip())) and key not in _MAY_BE_EMPTY:
            problems.append(f"'{key}' is empty: remove the workflow instead of emptying a part of the rule")
    if problems:
        raise ValueError(f"{path}: " + "; ".join(problems) + ".")
    return config


def path_matches(path: str, pattern: str) -> bool:
    """Glob match: ``**`` crosses directories, ``*`` and ``?`` stay within one path segment."""
    regex = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**", index):
            regex += ".*"
            index += 2
        elif pattern[index] == "*":
            regex += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            regex += "[^/]"
            index += 1
        else:
            regex += re.escape(pattern[index])
            index += 1
    return re.fullmatch(regex, path) is not None


def _matches_any(path: str, patterns: Iterable[str], ignore_case: bool = False) -> bool:
    if ignore_case:
        return any(path_matches(path.lower(), pattern.lower()) for pattern in patterns)
    return any(path_matches(path, pattern) for pattern in patterns)


def body_section_text(body: Optional[str], heading: str) -> str:
    """Text of the ``## <heading>`` section of a pull request body, without HTML comments."""
    lines = (body or "").replace("\r\n", "\n").split("\n")
    collected: List[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip().lower() == heading.strip().lower()
            continue
        if inside:
            collected.append(line)
    return re.sub(r"<!--.*?-->", "", "\n".join(collected), flags=re.DOTALL).strip()


# --- which files of the guarded packages does other code depend on? -------------------------------

@dataclasses.dataclass(frozen=True)
class ExternalUse:
    """What code outside the guarded packages depends on inside them, computed on main.

    ``files`` are the existing files other code imports, directly or through another file of the
    packages. ``names`` are all dotted names under the packages that this code refers to, also
    those that are no file yet. ``dynamic_packages`` are packages some reference completes only at
    run time (``f"package.{name}"``), so every module below them counts.
    """

    files: FrozenSet[str]
    names: FrozenSet[str]
    dynamic_packages: FrozenSet[str]

    def covers(self, path: str) -> bool:
        """Whether a change to ``path`` can change the behaviour of that other code.

        More than the used files themselves: a new package directory named like a used module
        replaces it on import, a module other code already names is used as soon as it exists,
        and a file of another kind beside a used module may be a table that module reads or a
        compiled module that replaces it.
        """
        # Without regard to case: on a file system that ignores case, `Spatial.py` is `spatial.py`.
        path = path.lower()
        files = {file.lower() for file in self.files}
        if path in files:
            return True
        modules = [file for file in files if not file.endswith("/__init__.py")]
        if any(path.startswith(file[: -len(".py")] + "/") for file in modules):
            return True
        if not path.endswith(".py"):
            return path.rpartition("/")[0] in {file.rpartition("/")[0] for file in modules}
        name = _module_name(path)
        return (name in {known.lower() for known in self.names}
                or any(name.startswith(package.lower() + ".") for package in self.dynamic_packages))


def tracked_python_files(root: Path) -> List[str]:
    """Repository paths of the Python files git tracks in ``root`` (exactly main in the workflow)."""
    completed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "*.py"], capture_output=True,
                               check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"git ls-files failed in {root}: {completed.stderr.decode('utf-8', 'replace').strip()}")
    return [name for name in completed.stdout.decode("utf-8").split("\0") if name]


def _module_name(path: str) -> str:
    """Dotted module name of a Python file's repository path (a package for its ``__init__``)."""
    name = path[: -len(".py")].replace("/", ".")
    return name[: -len(".__init__")] if name.endswith(".__init__") else name


def _module_file(root: Path, dotted: str) -> Optional[str]:
    """Repository path of the module or package ``dotted``, or None if it is not a file here."""
    parts = dotted.split(".")
    if not all(parts):
        return None
    base = root.joinpath(*parts)
    for candidate in (base.parent / (base.name + ".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate.relative_to(root).as_posix()
    return None


def _resolved_files(root: Path, dotted: str) -> Set[str]:
    """The module a dotted name leads to and the package ``__init__`` files that run on its import.

    The name may run past the module (an attribute, a class and its method, a ``.py`` suffix
    taken from a path), so every leading part that is a file here counts.
    """
    parts = dotted.split(".")
    return {file for end in range(1, len(parts) + 1)
            for file in [_module_file(root, ".".join(parts[:end]))] if file}


_DOTTED = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
#: A string that is one module reference: its dotted name, alone or with an object after a colon.
_STRING_MODULE = re.compile(rf"({_DOTTED})(?::[\w.]+)?")
#: A module name whose rest is filled in at run time: "pkg.post." of an f-string, "pkg.post.%s",
#: "pkg.post.{}".
_STRING_PREFIX = re.compile(rf"({_DOTTED})\.(?:[%{{].*)?")
#: The repository path of a Python file, with either separator.
_STRING_PATH = re.compile(r"((?:[A-Za-z_]\w*[/\\])+[A-Za-z_]\w*)\.py")


def _string_reference(text: str) -> Tuple[Set[str], bool]:
    """Module names a string refers to as a whole, and whether the name is completed at run time.

    Recognised: ``"pkg.post.x"``, ``"pkg.post.x:Thing"``, ``"pkg/post/x.py"``, a module after
    ``-m`` in a command line (``"python -m pkg.post.x --flag"``), and a prefix whose rest is
    filled in at run time (``f"pkg.post.{name}"``, ``"pkg.post.%s"``).
    """
    text = text.strip()
    module = _STRING_MODULE.fullmatch(text)
    if module:
        return {module.group(1)}, False
    path = _STRING_PATH.fullmatch(text)
    if path:
        return {re.sub(r"[/\\]", ".", path.group(1))}, False
    prefix = _STRING_PREFIX.fullmatch(text)
    if prefix:
        return {prefix.group(1)}, True
    words = text.split()
    return {word for previous, word in zip(words, words[1:])
            if previous == "-m" and re.fullmatch(_DOTTED, word)}, False


def _references(path: Path, root: Path, prefixes: List[str]) -> Tuple[Set[str], Set[str]]:
    """Dotted names under ``prefixes`` that the file refers to, and those it completes at run time.

    Counted as a reference: an import (absolute or relative), an attribute chain that starts at
    an imported name (``import pkg`` then ``pkg.post.x.run()``), and a string that is a module
    reference as a whole (:func:`_string_reference`; a pipeline stage is named by a string). A
    sentence that merely mentions a module is none: counting those made 71 files "used" instead of
    32 on 2026-12-13, all through three mentions in help texts and a documentation pointer.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _module_name(path.relative_to(root).as_posix())
    if path.name != "__init__.py":
        package = package.rpartition(".")[0]
    names: Set[str] = set()
    dynamic: Set[str] = set()
    imported: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
                top = alias.name.split(".")[0]
                imported[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                base = ".".join(parent + ([node.module] if node.module else []))
            names.add(base)
            for alias in node.names:
                names.add(f"{base}.{alias.name}")
                imported[alias.asname or alias.name] = f"{base}.{alias.name}"
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found, completed_at_run_time = _string_reference(node.value)
            names.update(found)
            dynamic.update(found if completed_at_run_time else ())
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            attributes: List[str] = []
            current: ast.AST = node
            while isinstance(current, ast.Attribute):
                attributes.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name) and current.id in imported:
                names.add(".".join([imported[current.id], *reversed(attributes)]))

    def under(name: str) -> bool:
        return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)

    return {name for name in names if under(name)}, {name for name in dynamic if under(name)}


def externally_used(root: Path, python_files: Iterable[str], guarded_packages: List[str],
                    ignored_roots: Iterable[str]) -> ExternalUse:
    """Find what code outside the guarded packages depends on inside them.

    ``python_files`` are the repository's Python files (:func:`tracked_python_files`),
    ``guarded_packages`` package directories (``braunschweig/emissions``). Importers are searched
    in every Python file outside the guarded packages and outside ``ignored_roots`` (top-level
    directories whose code the model does not run, such as the tests). A file that
    does not parse fails the gate: it cannot be shown to be no importer.
    """
    python_files = sorted(set(python_files))
    for package in guarded_packages:
        if not (root / package).is_dir():
            raise ValueError(f"import_guarded_packages: '{package}' is no directory in {root}; a wrong name "
                             "would switch the import guard off.")
    prefixes = [package.replace("/", ".") for package in guarded_packages]
    ignored = set(ignored_roots)

    def guarded(path: str) -> bool:
        return any(path.startswith(package + "/") for package in guarded_packages)

    importers = [path for path in python_files if not guarded(path) and path.split("/")[0] not in ignored]
    if not importers:
        raise ValueError(f"The import guard found no Python file outside {guarded_packages} to search in {root}.")

    names: Set[str] = set()
    dynamic: Set[str] = set()
    pending: List[str] = []

    def read(path: str) -> None:
        found, completed_at_run_time = _references(root / path, root, prefixes)
        names.update(found)
        dynamic.update(completed_at_run_time)
        pending.extend(found)

    # A reference of any form spells the package's own name, so a file without that word cannot
    # refer to it and is not parsed.
    words = {package.rsplit("/", 1)[-1] for package in guarded_packages}
    for path in importers:
        if any(word in (root / path).read_text(encoding="utf-8") for word in words):
            read(path)

    used: Set[str] = set()
    dynamic_packages: Set[str] = set()
    while pending:
        for found in _resolved_files(root, pending.pop()):
            if found not in used and guarded(found):
                used.add(found)
                read(found)
        if not pending:
            # A package completed at run time: every module below it may be the one imported.
            for name in sorted(dynamic - dynamic_packages):
                directory = name.replace(".", "/")
                if (root / directory).is_dir():  # also a package without an __init__
                    dynamic_packages.add(name)
                    pending.extend(_module_name(path) for path in python_files if path.startswith(directory + "/"))
    # Importing a module runs the `__init__` of every package above it, also one that does not exist yet.
    parents = {".".join(name.split(".")[:end]) for name in names for end in range(1, name.count(".") + 1)}
    names.update(parent for parent in parents if any(parent == prefix or parent.startswith(prefix + ".")
                                                     for prefix in prefixes))
    return ExternalUse(frozenset(used), frozenset(names), frozenset(dynamic_packages))


# --- the decision (plain data in, reasons out) ------------------------------------------------

def manual_reasons(pull: Dict[str, Any], changed_paths: Iterable[str], config: Dict[str, Any],
                   external: Optional[ExternalUse] = None) -> List[str]:
    """Why this pull request needs a person; empty for the automatic class.

    ``changed_paths`` must hold both names of a renamed file, so a file moved out of a manual
    path counts as a change there. ``external`` is :func:`externally_used` on main.
    """
    reasons: List[str] = []
    base = pull["base"]
    head_repository = (pull["head"].get("repo") or {}).get("full_name")
    if head_repository != base["repo"]["full_name"]:
        reasons.append("it comes from a fork")
    if base["ref"] != base["repo"]["default_branch"]:
        reasons.append(f"it targets '{base['ref']}', not the default branch")
    if pull.get("draft"):
        reasons.append("it is a draft")
    if config["manual_label"] in {label["name"] for label in pull.get("labels", [])}:
        reasons.append(f"it carries the label '{config['manual_label']}'")
    if not body_section_text(pull.get("body"), config["required_body_section"]):
        reasons.append(f"its section '{config['required_body_section']}' is missing or empty")

    paths = sorted(set(changed_paths))
    if not paths:
        reasons.append("it changes no file")
    # Exceptions match without regard to case: a file system that ignores case loads `Conftest.py` too.
    excepted = [path for path in paths if _matches_any(path, config["manual_paths"], ignore_case=True)]
    outside = [path for path in paths if path not in excepted
               and not _matches_any(path, config["automatic_paths"])]
    depended_on = [path for path in paths if external is not None and external.covers(path)
                   and path not in excepted and path not in outside]
    if excepted:
        reasons.append("it changes files a person must see: " + _shortened(excepted))
    if outside:
        reasons.append("it changes files outside the automatic paths: " + _shortened(outside))
    if depended_on:
        reasons.append("it changes files that code outside the post-simulation packages depends on: "
                       + _shortened(depended_on))
    return reasons


def _is_run_of(run: Dict[str, Any], workflow_path: str) -> bool:
    """Whether a workflow run belongs to the workflow file; GitHub may add ``@<ref>`` to the path."""
    return str(run.get("path") or "").split("@")[0] == workflow_path


def waiting_reasons(check_runs: List[Dict[str, Any]], required_checks: List[str],
                    review_runs: List[Dict[str, Any]], threads: List[Dict[str, Any]],
                    review_state: Optional[Dict[str, Any]] = None, review_state_unreadable: bool = False,
                    head_sha: str = "", review_required: bool = False, changes_requested: bool = False,
                    conflicting: bool = False, head_runs: Iterable[Dict[str, Any]] = ()) -> List[str]:
    """Why an automatic pull request must still wait; empty when it is ready.

    ``check_runs`` are the check runs of the head commit. Every required check needs at least one
    run by GitHub Actions there, and all its runs must have passed: the gate does not rely on the
    branch ruleset alone, which a maintainer can switch off. ``head_runs`` are all workflow runs
    for the head commit; while one is unfinished the pull request waits, because a check of a
    newer run (a re-run, a reopened pull request) does not exist until the jobs it needs have
    finished, and the older run's success would be read in its place. Among them, the newest run of
    the handbook workflow must not have failed or been cancelled. Only the one started last counts,
    so a successful re-run settles an older failure; no run or a skipped one is no reason to wait.

    ``review_runs`` are the runs of the review workflow for the head commit. No run at all counts
    as waiting. A run also ends successfully when the review decided not to read the change (a
    draft, the round limit, a skip label), so where ``review_required`` is set the review's own
    record ``review_state`` must show a complete round on ``head_sha``.

    A finding of the record is settled when the record marks it resolved (the review found it
    fixed) or when its thread, one of ``threads`` (``resolved``, ``comment_id`` of the first
    comment), was resolved on GitHub (a person accepted the answer). A finding without a thread
    that the record keeps open stays open. Threads that are no finding of the review must be
    resolved.
    """
    reasons: List[str] = []
    head_runs = list(head_runs)
    for name in required_checks:
        runs = [run for run in check_runs if run.get("name") == name and (run.get("app") or {}).get("slug") == CHECK_APP]
        unfinished = [run for run in runs if run.get("status") != "completed"]
        failed = sorted({str(run.get("conclusion")) for run in runs if run.get("conclusion") != "success"})
        if not runs:
            reasons.append(f"the required check `{name}` has no run on the head commit")
        elif unfinished:
            reasons.append(f"the required check `{name}` has not finished")
        elif failed:
            reasons.append(f"the required check `{name}` ended as {', '.join(failed)}")

    # Not the gate's own runs: one started by an event on the pull request carries its head commit
    # and is unfinished while it evaluates, so the gate would wait for itself and never be woken.
    review_run_ids = {run.get("id") for run in review_runs} - {None}
    still_running = sorted({str(run.get("name")) for run in head_runs
                            if run.get("status") != "completed" and run.get("id") not in review_run_ids
                            and not _is_run_of(run, GATE_WORKFLOW_PATH)})
    if still_running:
        reasons.append(f"workflow run(s) for the head commit have not finished: {', '.join(still_running)}")

    # A re-run keeps the id and the creation date of its run; only the start of the attempt is new.
    handbook_run = max((run for run in head_runs if _is_run_of(run, HANDBOOK_WORKFLOW_PATH)), default=None,
                       key=lambda run: (run.get("run_started_at") or run.get("created_at") or "", run.get("id") or 0))
    if handbook_run and handbook_run.get("status") == "completed" \
            and handbook_run.get("conclusion") not in ("success", "skipped"):
        reasons.append(f"the newest run of `{handbook_run.get('name')}` for the head commit ended as "
                       f"{handbook_run.get('conclusion')}")

    if not review_runs:
        reasons.append("the review has no run for the head commit yet")
    unfinished = [run for run in review_runs if run.get("status") != "completed"]
    failed = [run for run in review_runs if run.get("status") == "completed" and run.get("conclusion") != "success"]
    if unfinished:
        reasons.append(f"{len(unfinished)} review run(s) for the head commit have not finished")
    if failed:
        conclusions = sorted({str(run.get("conclusion")) for run in failed})
        reasons.append(f"{len(failed)} review run(s) for the head commit ended as {', '.join(conclusions)}")

    if review_state_unreadable:
        reasons.append("the review's record cannot be read, so its findings are unknown")
    state = review_state or {}
    findings = state.get("findings", [])
    resolved_threads = {thread["comment_id"] for thread in threads if thread["resolved"]} - {None}
    finding_threads = {finding.get("comment_id") for finding in findings} - {None}
    open_findings = [finding for finding in findings
                     if finding.get("status") != "resolved" and finding.get("comment_id") not in resolved_threads]
    other_threads = [thread for thread in threads
                     if not thread["resolved"] and thread["comment_id"] not in finding_threads]
    if open_findings:
        reasons.append(f"the review holds {len(open_findings)} open finding(s)")
    if other_threads:
        reasons.append(f"{len(other_threads)} review thread(s) that are no finding of the review are unresolved")
    if review_required and not any(round_.get("sha") == head_sha and round_.get("complete")
                                   for round_ in state.get("rounds", [])):
        reasons.append("it changes code, and the review has no complete round on the head commit")
    if changes_requested:
        reasons.append("a person requested changes")
    if conflicting:
        reasons.append("it conflicts with the base branch")
    return reasons


def parse_review_state(comments: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The review's record from its summary comment; None when the review wrote none.

    Raises ValueError for a record that is there but cannot be relied on (more than one, no JSON,
    another schema or shape): its findings are then unknown, which is not the same as none.
    """
    bodies = [comment.get("body") or "" for comment in comments
              if (comment.get("user") or {}).get("login") == REVIEW_COMMENT_AUTHOR
              and _REVIEW_STATE_MARKER in (comment.get("body") or "")]
    if not bodies:
        return None
    if len(bodies) > 1:
        raise ValueError(f"{len(bodies)} comments carry a review record")
    match = _REVIEW_STATE_PATTERN.search(bodies[0])
    try:
        state = json.loads(match.group(1)) if match else None
    except json.JSONDecodeError as error:
        raise ValueError(f"the review record is no JSON: {error}") from error
    if (not isinstance(state, dict) or state.get("schema") != REVIEW_STATE_SCHEMA
            or not all(isinstance(state.get(key), list) and all(isinstance(entry, dict) for entry in state[key])
                       for key in ("rounds", "findings"))):
        raise ValueError(f"the review record is not of schema {REVIEW_STATE_SCHEMA}")
    return state


def _shortened(paths: List[str], limit: int = 5) -> str:
    shown = ", ".join(f"`{path}`" for path in paths[:limit])
    return shown if len(paths) <= limit else f"{shown} and {len(paths) - limit} more"


# --- GitHub access (thin; the decision above takes plain data) -----------------------------------

def _gh(arguments: List[str], token: Optional[str] = None) -> str:
    environment = dict(os.environ)
    if token is not None:
        environment["GH_TOKEN"] = token
    completed = subprocess.run(["gh", *arguments], capture_output=True, text=True, encoding="utf-8",
                               env=environment, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"gh {' '.join(arguments[:4])} ... failed: {completed.stderr.strip()}")
    return completed.stdout


def _gh_pages(endpoint: str) -> List[Any]:
    """The pages of a paginated REST call, one entry per page (a list or an object)."""
    return json.loads(_gh(["api", "--paginate", "--slurp", endpoint]))


def _gh_list(endpoint: str) -> List[Any]:
    """All items of a paginated REST endpoint that returns a list."""
    return [item for page in _gh_pages(endpoint) for item in page]


def fetch_pull(repo: str, number: int) -> Dict[str, Any]:
    return json.loads(_gh(["api", f"repos/{repo}/pulls/{number}"]))


def fetch_changed_files(repo: str, number: int) -> List[Dict[str, Any]]:
    """The changed-file entries GitHub lists (at most 3000; the caller compares the count)."""
    return _gh_list(f"repos/{repo}/pulls/{number}/files?per_page=100")


def changed_paths_of(entries: List[Dict[str, Any]]) -> List[str]:
    """Both names of every entry: a rename out of a path is a change there."""
    return [name for entry in entries for name in (entry["filename"], entry.get("previous_filename")) if name]


def fetch_check_runs(repo: str, head_sha: str) -> List[Dict[str, Any]]:
    """The newest check run of every check on the commit (GitHub's default filter ``latest``)."""
    pages = _gh_pages(f"repos/{repo}/commits/{head_sha}/check-runs?per_page=100")
    return [run for page in pages for run in page.get("check_runs", [])]


def fetch_head_runs(repo: str, head_sha: str) -> List[Dict[str, Any]]:
    """Every workflow run for the commit, of any workflow and event."""
    pages = _gh_pages(f"repos/{repo}/actions/runs?head_sha={head_sha}&per_page=100")
    return [run for page in pages for run in page.get("workflow_runs", [])]


def fetch_author_permission(repo: str, login: str) -> Optional[str]:
    """The permission of ``login`` on the repository: admin, write, read or none."""
    user = urllib.parse.quote(login, safe="")
    return json.loads(_gh(["api", f"repos/{repo}/collaborators/{user}/permission"])).get("permission")


def fetch_review_runs(repo: str, workflow_file: str, head_sha: str) -> List[Dict[str, Any]]:
    pages = _gh_pages(f"repos/{repo}/actions/workflows/{workflow_file}/runs?head_sha={head_sha}&per_page=100")
    return [run for page in pages for run in page.get("workflow_runs", [])]


def fetch_comments(repo: str, number: int) -> List[Dict[str, Any]]:
    return _gh_list(f"repos/{repo}/issues/{number}/comments?per_page=100")


def fetch_review_threads(repo: str, number: int) -> Dict[str, Any]:
    """Every review thread (resolved or not, id of its first comment) and whether a person's review requests changes."""
    owner, name = repo.split("/", 1)
    query = ("query($owner:String!,$name:String!,$number:Int!,$after:String){repository(owner:$owner,name:$name)"
             "{pullRequest(number:$number){reviewDecision reviewThreads(first:100,after:$after)"
             "{pageInfo{hasNextPage endCursor} nodes{isResolved comments(first:1){nodes{databaseId}}}}}}}")
    threads: List[Dict[str, Any]] = []
    after: Optional[str] = None
    while True:
        arguments = ["api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}",
                     "-F", f"number={number}"]
        if after:
            arguments += ["-f", f"after={after}"]
        pull = json.loads(_gh(arguments))["data"]["repository"]["pullRequest"]
        page = pull["reviewThreads"]
        for node in page["nodes"]:
            first = node["comments"]["nodes"]
            threads.append({"resolved": node["isResolved"], "comment_id": first[0]["databaseId"] if first else None})
        if not page["pageInfo"]["hasNextPage"]:
            return {"threads": threads, "changes_requested": pull["reviewDecision"] == "CHANGES_REQUESTED"}
        after = page["pageInfo"]["endCursor"]


def open_pulls_of_branch(repo: str, head_branch: str) -> List[int]:
    """Open pull requests of this repository's branch ``head_branch``, whatever their head commit:
    an event for an older commit must still lead to an evaluation of the current one.

    The open pull requests are filtered here, not with the API's ``head=OWNER:BRANCH`` filter: on
    this repository, a fork, that filter returned no pull request at all (2026-12-14, #801 open on
    ``feature/i316-household-fleet``), so every finished check run evaluated nothing.
    """
    return [pull["number"] for pull in _gh_list(f"repos/{repo}/pulls?state=open&per_page=100")
            if (pull.get("head") or {}).get("ref") == head_branch
            and ((pull.get("head") or {}).get("repo") or {}).get("full_name") == repo]


def _token() -> str:
    return os.environ.get(TOKEN_VARIABLE, "").strip()


# --- evaluation -------------------------------------------------------------------------------

def evaluate(repo: str, number: int, config: Dict[str, Any], apply: bool) -> str:
    """Evaluate one pull request, merge it if asked, allowed and ready, and return the report text.

    Everything is read before anything is written, and the only write that matters, the merge,
    names the head commit that was read: GitHub refuses it when the head has moved. An error
    anywhere therefore leaves the pull request as it was. The pull request itself is read once
    more just before the merge, so a label or a draft state set during the evaluation still holds.
    """
    pull = fetch_pull(repo, number)
    head_sha = pull["head"]["sha"]
    lines = [f"### Merge gate: #{number} at `{head_sha[:12]}`", ""]
    if pull["state"] != "open":
        return "\n".join(lines + [f"Not evaluated: the pull request is {pull['state']}."])

    entries = fetch_changed_files(repo, number)
    changed = changed_paths_of(entries)
    external = externally_used(REPO_ROOT, tracked_python_files(REPO_ROOT), config["import_guarded_packages"],
                               config["import_guard_ignored_roots"])
    reasons = manual_reasons(pull, changed, config, external)
    if len(entries) != pull.get("changed_files"):
        reasons.append(f"GitHub lists {len(entries)} of its {pull.get('changed_files')} changed files: "
                       "the rest cannot be classed")
    if not reasons:
        # Anyone can open a pull request between two branches of a public repository. Only a
        # person who could merge by hand may have a merge done for them.
        author = (pull.get("user") or {}).get("login") or ""
        permission = fetch_author_permission(repo, author)
        if permission not in WRITE_PERMISSIONS:
            reasons.append(f"its author `{author}` has no write access to this repository (permission: {permission})")
    waiting: List[str] = []
    if not reasons:
        try:
            review_state, unreadable = parse_review_state(fetch_comments(repo, number)), False
        except ValueError:
            review_state, unreadable = None, True
        review = fetch_review_threads(repo, number)
        waiting = waiting_reasons(
            fetch_check_runs(repo, head_sha), config["required_checks"],
            fetch_review_runs(repo, config["review_workflow_file"], head_sha), review["threads"],
            review_state=review_state, review_state_unreadable=unreadable, head_sha=head_sha,
            review_required=any(_matches_any(path, config["review_required_paths"]) for path in changed),
            changes_requested=review["changes_requested"], conflicting=pull.get("mergeable") is False,
            head_runs=fetch_head_runs(repo, head_sha))
    decision = Decision(reasons, waiting)

    if decision.automatic:
        lines.append("**Class: automatic** (rule: `.github/merge-gate.yml`).")
        lines += ["", "Ready." if decision.ready else "Waiting, because:"]
        lines += [f"- {reason}" for reason in decision.waiting_reasons]
    else:
        lines.append("**Class: manual**, a person merges, because:")
        lines += [f"- {reason}" for reason in decision.manual_reasons]
    lines += ["", f"Action: **{'merge' if decision.ready else 'none'}**."]

    if not decision.ready:
        return "\n".join(lines)
    if not apply:
        return "\n".join(lines + ["", "Report only (run without `--apply`): nothing was changed."])
    token = _token()
    if not token:
        return "\n".join(lines + ["", f"**Not done: the secret `{TOKEN_VARIABLE}` is not set.** The gate merges only "
                                  "with a token of its own, because a merge caused by the workflow token starts "
                                  "no workflow on main. A person can merge by hand."])

    latest = fetch_pull(repo, number)
    changed_meanwhile = ([f"its head moved to `{latest['head']['sha'][:12]}`"] if latest["head"]["sha"] != head_sha
                         else [f"it is {latest['state']}"] if latest["state"] != "open"
                         else manual_reasons(latest, changed, config, external)
                         # GitHub may not have computed a conflict at the first read (`mergeable` null).
                         + (["it conflicts with the base branch"] if latest.get("mergeable") is False else []))
    if changed_meanwhile:
        return "\n".join(lines + ["", "Not done, because during the evaluation: " + "; ".join(changed_meanwhile) + "."])
    try:
        _gh(["api", "-X", "PUT", f"repos/{repo}/pulls/{number}/merge", "-f", f"sha={head_sha}",
             "-f", f"merge_method={config['merge_method']}"], token)
    except RuntimeError as error:
        after = fetch_pull(repo, number)
        if after.get("merged"):
            return "\n".join(lines + ["", "Not done by this run: the pull request is already merged."])
        if after["head"]["sha"] != head_sha:
            return "\n".join(lines + ["", f"Not done: the head moved to `{after['head']['sha'][:12]}` during the "
                                      "evaluation. That commit is evaluated on its own events."])
        raise RuntimeError(f"#{number}: GitHub refused the merge of {head_sha}: {error}") from error
    checks = ", ".join(f"`{name}`" for name in config["required_checks"])
    _gh(["api", "-X", "POST", f"repos/{repo}/issues/{number}/comments", "-f",
         f"body=**Merge gate:** merged `{head_sha[:12]}` without a person (ADR-0237). Every changed file is in the "
         f"automatic class of `.github/merge-gate.yml`, the required checks ({checks}) passed on this commit, and "
         "the review finished without an open finding."], token)
    return "\n".join(lines + ["", "Done: merged."])


def _pull_numbers(arguments: argparse.Namespace, parser: argparse.ArgumentParser) -> List[int]:
    if arguments.pr is not None:
        return [arguments.pr]
    if arguments.head_branch:
        if arguments.head_repository != arguments.repo:
            return []  # a fork's branch, or one whose repository is gone: such pull requests are manual
        return open_pulls_of_branch(arguments.repo, arguments.head_branch)
    parser.error("give --pr, or --head-branch with --head-repository.")
    return []


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("evaluate", help="class a pull request and merge it when it is automatic and ready")
    command.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"), help="OWNER/NAME")
    command.add_argument("--pr", type=pull_request_number,
                         default=(os.environ.get("MERGE_GATE_PR") or "").strip() or None,
                         help="pull request number, '769' or '#769' (environment: MERGE_GATE_PR)")
    command.add_argument("--head-branch", default=os.environ.get("MERGE_GATE_HEAD_BRANCH") or None,
                         help="evaluate the open pull requests of this branch (environment: MERGE_GATE_HEAD_BRANCH)")
    command.add_argument("--head-repository", default=os.environ.get("MERGE_GATE_HEAD_REPOSITORY") or None,
                         help="repository of that branch (environment: MERGE_GATE_HEAD_REPOSITORY)")
    command.add_argument("--config", type=Path, default=CONFIG_PATH)
    command.add_argument("--apply", action="store_true", help="merge when ready; the default is report only")
    arguments = parser.parse_args(argv)
    if not arguments.repo:
        parser.error("--repo is required (or GITHUB_REPOSITORY).")

    config = load_config(arguments.config)
    reports = [evaluate(arguments.repo, number, config, arguments.apply) for number in _pull_numbers(arguments, parser)]
    reports = reports or [f"### Merge gate\n\nNo open pull request of this repository has the branch "
                          f"`{arguments.head_branch}`: nothing to evaluate."]
    report = "\n\n".join(reports)
    print(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    return 0


def pull_request_number(text: str) -> int:
    """Read a pull request number as a person types it: ``769`` or ``#769``.

    A manual run of the workflow passes its input through unchanged, and ``#769`` is how GitHub
    writes a number. Anything else fails with a message that names the input; argparse also
    applies this to the environment default, so a bad ``MERGE_GATE_PR`` fails the same way.
    """
    cleaned = text.strip().removeprefix("#").strip()
    if not cleaned.isdecimal() or int(cleaned) <= 0:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a pull request number; give it as 769 or #769.")
    return int(cleaned)


if __name__ == "__main__":
    sys.exit(main())
