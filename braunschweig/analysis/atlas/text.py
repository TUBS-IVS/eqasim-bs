"""The page texts (``text/strings.yml``): load, check completeness, resolve per language.

One file holds every text of the page, keyed, with German and English per key. Keys under ``pro.``
belong to the modeller pages and need German only (owner decision 2026-12-18); every other key needs
both languages. A key the page uses but the file lacks, or a missing language, FAILS the build:
there is no silent fallback to the other language (CLAUDE.md "Fallback transparency").

The keys the page uses are collected from three places: every single-quoted literal of ``atlas.js`` that
has the shape of a key (``word.word``: the script writes every key, or key prefix, as such a literal),
every ``key`` or ``*_key`` field of the data package, and the enumerations the script turns into keys
from a prefix literal ending in ``.`` or ``_`` (``enumerations`` passed by the builder, e.g. ``mode.``
for every shown mode). A prefix literal the builder does not enumerate fails the build too.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

STRINGS_FILE = Path(__file__).parent / "text" / "strings.yml"
LANGUAGES = ("de", "en")
PRO_PREFIX = "pro."
_KEY_LITERAL = re.compile(r"'([a-z][a-z0-9_]*(?:\.[A-Za-z0-9_]+)*(?:\.|_)?)'")


def load(path: Path = STRINGS_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        strings = yaml.safe_load(handle)
    problems = []
    for key, value in strings.items():
        needed = ("de",) if key.startswith(PRO_PREFIX) else LANGUAGES
        if not isinstance(value, dict):
            problems.append(f"{key}: expected a mapping of languages")
            continue
        problems += [f"{key}: no text in {language}" for language in needed if not str(value.get(language) or "").strip()]
    if problems:
        raise ValueError("strings.yml is incomplete:\n  " + "\n  ".join(problems))
    return strings


def keys_in_script(script: str) -> set:
    """Key-shaped literals: ``a.b`` (a key) or ``a.`` / ``a.b_`` (a prefix the script completes)."""
    found = set()
    for literal in _KEY_LITERAL.findall(script):
        if "." in literal:
            found.add(literal)
    return found


def is_prefix(key: str) -> bool:
    return key.endswith(".") or key.endswith("_")


def keys_in_package(node) -> set:
    found = set()
    if isinstance(node, dict):
        for name, value in node.items():
            # data dicts may be keyed by numbers (e.g. hours); only string field names can be text-key fields
            if isinstance(name, str) and (name == "key" or name.endswith("_key")) and isinstance(value, str):
                found.add(value)
            else:
                found |= keys_in_package(value)
    elif isinstance(node, list):
        for item in node:
            found |= keys_in_package(item)
    return found


def check_used(strings: dict, used: set) -> None:
    missing = sorted(key for key in used if key not in strings)
    if missing:
        raise ValueError(f"strings.yml lacks {len(missing)} keys the page uses: {missing[:20]}")


def resolve(strings: dict) -> dict:
    """``{language: {key: text}}``; pro keys exist in German only."""
    return {language: {key: value[language] for key, value in strings.items() if value.get(language)}
            for language in LANGUAGES}
