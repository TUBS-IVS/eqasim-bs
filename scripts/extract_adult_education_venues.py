"""Reduce the local adult learning venue review to the committed venue table and its source list (#746).

Input: the local review tables ``venues.csv`` and ``sources.csv`` (gitignored, kept under ``logs/``). They carry
school-register ids, register learner counts, footprints, floor areas and reviewer notes that must not reach this
public repository. Output: ``adult_education_venues.csv`` (``VENUE_COLUMNS``, sorted by ``site_id``) and
``adult_education_venue_sources.csv`` (``source_key, url, scope``; only the sources a kept row uses), each with a
``#`` provenance header (input SHA-256, code commit, as-of date, ODbL attribution).

Rows whose ``audience`` is not in ``AUDIENCES`` (interest courses, event-only sites, second-chance schools) are
dropped and logged per audience. All cells are copied as text, unchanged.

Usage:
    python scripts/extract_adult_education_venues.py --inventory <venues.csv> --sources <sources.csv> \
        --out-dir <dir> --source-commit <sha>
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import re
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.data.schools import adult_learning_venues as V  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("extract_adult_education_venues")

VENUES_FILE = "adult_education_venues.csv"
SOURCES_FILE = "adult_education_venue_sources.csv"
AS_OF = "31 December 2025 (building baseline)"
ATTRIBUTION = "Map data (c) OpenStreetMap contributors, ODbL 1.0 (applies to OSM-based points)"
CODE_COMMIT_KEY = "code_commit="
# A sentence naming a school-register id ("School register abs_00000.") must not reach the public repository.
REGISTER_SENTENCE = re.compile(r"\s*[^.]*\babs_\d+\b[^.]*\.?")


def sha256_of(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reduce_inventory(inventory: pd.DataFrame, sources: pd.DataFrame):
    """The kept venue rows (``VENUE_COLUMNS``, sorted by ``site_id``) and the sources they use."""
    for column in V.VENUE_COLUMNS:
        if column not in inventory.columns and column != "location_id":
            raise ValueError("inventory lacks column %r" % column)
    dropped = inventory.loc[~inventory["audience"].isin(V.AUDIENCES), "audience"].value_counts()
    kept = inventory[inventory["audience"].isin(V.AUDIENCES)].copy()
    logger.info("[adult venues] kept %d of %d rows; dropped per audience: %s", len(kept), len(inventory),
                dict(dropped) if len(dropped) else "none")
    kept["location_id"] = kept["site_id"].map(V.venue_location_id)
    kept = kept[list(V.VENUE_COLUMNS)].sort_values("site_id", kind="stable").reset_index(drop=True)

    known = set(sources["source_key"])
    used = sorted({key for value in kept["source_keys"] for key in V.split_source_keys(value)})
    unresolved = [key for key in used if key not in known]
    if unresolved:
        raise ValueError("source keys without an entry in the source list: %s" % unresolved)
    kept_sources = sources[sources["source_key"].isin(used)][list(V.SOURCE_COLUMNS)].copy()
    has_id = kept_sources["scope"].str.contains(REGISTER_SENTENCE)
    kept_sources["scope"] = kept_sources["scope"].str.replace(REGISTER_SENTENCE, "", regex=True).str.strip()
    logger.info("[adult venues] dropped the school-register sentence from %d source descriptions", int(has_id.sum()))
    kept_sources = kept_sources.sort_values("source_key", kind="stable").reset_index(drop=True)
    logger.info("[adult venues] %d of %d sources used by kept rows", len(kept_sources), len(sources))
    return kept, kept_sources


def _header(title: str, inputs: dict, code_commit: str) -> list[str]:
    lines = ["# " + title]
    for label, (name, digest) in inputs.items():
        lines.append("# %s_input=%s sha256=%s (local review file, not committed)" % (label, name, digest))
    lines += ["# %s%s" % (CODE_COMMIT_KEY, code_commit), "# as_of=%s" % AS_OF, "# attribution: %s" % ATTRIBUTION]
    return lines


def _write(path: Path, header: list[str], frame: pd.DataFrame) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(header) + "\n")
        frame.to_csv(handle, index=False, lineterminator="\n")


def extract(inventory_path, sources_path, out_dir, code_commit: str):
    inventory = pd.read_csv(inventory_path, dtype=str, keep_default_na=False)
    sources = pd.read_csv(sources_path, dtype=str, keep_default_na=False)
    venues, kept_sources = reduce_inventory(inventory, sources)
    V.validate_venue_table(venues)
    inputs = {"inventory": (Path(inventory_path).name, sha256_of(inventory_path)),
              "sources": (Path(sources_path).name, sha256_of(sources_path))}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _write(out_dir / VENUES_FILE,
           _header("Adult learning venues (institutional audiences only), issue #746", inputs, code_commit), venues)
    _write(out_dir / SOURCES_FILE,
           _header("Sources used by adult_education_venues.csv, issue #746", inputs, code_commit), kept_sources)
    logger.info("[adult venues] wrote %d venues and %d sources to %s", len(venues), len(kept_sources), out_dir)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--sources", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--source-commit", required=True, help="git commit of the code that ran this script")
    args = parser.parse_args(argv)
    extract(args.inventory, args.sources, args.out_dir, args.source_commit)


if __name__ == "__main__":
    main()
