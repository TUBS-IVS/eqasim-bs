"""The records of the tables that the handbook commits: ``docs/handbook/data/<name>.csv`` with ``<name>.yml`` beside it.

A record says what the table is, where it comes from and, for a table from a run, which run, sample and inputs. This
package reads and validates the records only and imports the standard library and PyYAML. The modules that make a
table (task 3.1 on) live beside it and need the model environment; nothing here imports them.

Kinds: ``base_map`` (the base map), ``computed`` (computed from data sets or the model, without a run) and ``result``
(read from a run; it has the run, the sample, the date and the checksums of the inputs, and its scripts).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from braunschweig.documentation.handbook import HANDBOOK
from braunschweig.documentation.handbook.chapters import Problem, load_yaml

logger = logging.getLogger("braunschweig")

TABLES = f"{HANDBOOK}/data"
TABLE_SUFFIX = ".csv"
RECORD_SUFFIX = ".yml"
KINDS = ("base_map", "computed", "result")
_COMMON = ("kind", "description", "columns", "datasets", "command")
_RESULT = ("scripts", "run", "sample", "collected", "inputs")
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class TableRecord:
    """The record of one table. ``file`` is the record file; ``table`` is the table beside it."""

    file: str
    kind: str
    description: str
    columns: Mapping[str, str]
    datasets: tuple[str, ...]
    command: str
    scripts: tuple[str, ...] = ()
    run: str | None = None
    sample: float | None = None
    collected: str | None = None
    inputs: tuple[Mapping[str, str], ...] = ()

    @property
    def table(self) -> str:
        return self.file[:-len(RECORD_SUFFIX)] + TABLE_SUFFIX

    @property
    def name(self) -> str:
        return Path(self.file).stem


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _errors(head: Mapping[str, Any]) -> list[str]:
    kind = head.get("kind")
    if kind not in KINDS:
        return [f"'kind' must be one of {list(KINDS)}, got {kind!r}"]
    wanted = _COMMON + (_RESULT if kind == "result" else ())
    errors = []
    unknown, missing = sorted(set(head) - set(wanted)), [key for key in wanted if key not in head]
    if unknown:
        errors.append(f"unknown key(s) {unknown} for a table of the kind '{kind}'; allowed: {list(wanted)}"
                      + ("" if kind == "result" else " (scripts, run, sample, collected and inputs belong to 'result' only)"))
    if missing:
        errors.append(f"missing required key(s) {missing}")
    for key in ("description", "command", "run"):
        if key in head and key in wanted and not _is_text(head[key]):
            errors.append(f"'{key}' must be a text that is not empty, got {head[key]!r}")
    columns = head.get("columns")
    if "columns" in head and not (isinstance(columns, dict) and columns
                                  and all(_is_text(name) and _is_text(words) for name, words in columns.items())):
        errors.append(f"'columns' must map each column name to its meaning, got {columns!r}")
    for key in ("datasets", "scripts"):
        value = head.get(key)
        if key in head and key in wanted and not (isinstance(value, list) and all(_is_text(item) for item in value)):
            errors.append(f"'{key}' must be a list of texts, got {value!r}")
    if kind == "result":
        if head.get("scripts") == []:
            errors.append("'scripts' names no script: list the files that make the table")
        sample = head.get("sample")
        if "sample" in head and not (isinstance(sample, (int, float)) and not isinstance(sample, bool) and 0 < sample <= 1):
            errors.append(f"'sample' must be a number above 0 and up to 1, got {sample!r}")
        collected = head.get("collected")
        try:
            if "collected" in head:
                date.fromisoformat(str(collected))
        except ValueError:
            errors.append(f"'collected' must be a date such as 2026-12-28, got {collected!r}")
        inputs = head.get("inputs")
        if "inputs" in head and not (isinstance(inputs, list) and inputs and all(
                isinstance(item, dict) and set(item) == {"file", "sha256"} and _is_text(item["file"])
                and isinstance(item["sha256"], str) and _SHA256.fullmatch(item["sha256"]) for item in inputs)):
            errors.append("'inputs' must be a list of mappings with 'file' and 'sha256' (64 hexadecimal digits), "
                          f"got {inputs!r}")
    return errors


def load_table_records(repo_root: str | Path) -> tuple[list[TableRecord], list[Problem]]:
    """Every record beside a table of ``docs/handbook/data/``; a wrong record becomes a ``Problem``, never an exception.

    A table without a record and a record without a table are not found here: check H5 compares the two lists.
    """
    folder = Path(repo_root) / TABLES
    records: list[TableRecord] = []
    problems: list[Problem] = []
    if folder.is_dir():
        for path in sorted(folder.glob(f"*{RECORD_SUFFIX}")):
            relative = f"{TABLES}/{path.name}"
            try:
                head = load_yaml(path.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError) as error:
                problems.append(Problem(relative, "", f"the record is not valid YAML text: {error}. Correct the file"))
                continue
            if not isinstance(head, dict):
                problems.append(Problem(relative, "", "the record must be a mapping with the keys kind, description, "
                                                      "columns, datasets and command (docs/codebase/notes/model-handbook.md, "
                                                      '"A table from a run")'))
                continue
            errors = _errors(head)
            if errors:
                problems.append(Problem(relative, "", "; ".join(errors) + ". Correct the record"))
                continue
            records.append(TableRecord(
                file=relative, kind=head["kind"], description=head["description"], columns=head["columns"],
                datasets=tuple(head["datasets"]), command=head["command"], scripts=tuple(head.get("scripts", ())),
                run=head.get("run"), sample=head.get("sample"),
                collected=str(head["collected"]) if "collected" in head else None,
                inputs=tuple(head.get("inputs", ()))))
    logger.info("[handbook] %d table records, %d problems", len(records), len(problems))
    return records, problems
