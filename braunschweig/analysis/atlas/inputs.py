"""Readers and checks of the inputs of the results page builder.

All inputs are explicit paths, never discovered (ADR on the results page): the indicator stage
directory, the run archive (``<output_path>`` holding ``matsim_output/`` and ``analysis/``), the run
record ``run.json``, the VG250 archive, the land-use layer and the run manifests in ``docs/runs``.
Before anything is drawn the builder checks that the archive is the one the indicator stage read
(``archive_info`` of ``indicators_report.json`` against the archive's identity): no silent mixing
of runs.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pandas as pd
import yaml

from braunschweig.emissions import inputs as _emissions_inputs
from braunschweig.indicators import catalogue as _catalogue

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNS_DIR = REPO_ROOT / "docs" / "runs"
STAGE_FILES = ("indicators_long.csv.gz", "indicators_report.json", "indicator_relations_gemeinde.csv",
               "link_zones.csv.gz")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class StageTables:
    """The outputs of ``braunschweig.indicators.compute`` the page reads (read-only)."""

    def __init__(self, stage_dir: Path):
        self.stage_dir = Path(stage_dir)
        missing = [name for name in STAGE_FILES if not (self.stage_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"indicator stage directory {self.stage_dir} lacks {missing}; run "
                                    "braunschweig.indicators.compute (a version that writes link_zones.csv.gz)")
        self.long = pd.read_csv(self.stage_dir / "indicators_long.csv.gz", keep_default_na=False, low_memory=False,
                                dtype={"zone_id": str, "qualifier": str, "group_value": str, "zone_system": str})
        for column in ("value", "numerator", "denominator", "n_persons_sample"):
            self.long[column] = pd.to_numeric(self.long[column], errors="coerce")
        self.long["low_sample"] = self.long["low_sample"].astype(str).str.lower() == "true"
        self.report = json.loads((self.stage_dir / "indicators_report.json").read_text(encoding="utf-8"))
        self.relations = pd.read_csv(self.stage_dir / "indicator_relations_gemeinde.csv", keep_default_na=False)
        self.link_zones = pd.read_csv(self.stage_dir / "link_zones.csv.gz", dtype=str, keep_default_na=False)

    def files(self) -> dict:
        return {f"indicator stage/{name}": sha256(self.stage_dir / name) for name in STAGE_FILES}

    def rows(self, indicator_id: str, qualifier: str = "", zone_system: str = "study_area") -> pd.DataFrame:
        """Group-``all`` rows of one indicator and qualifier in one zone system, ``unassigned`` left out."""
        long = self.long
        rows = long[(long["indicator_id"] == indicator_id) & (long["qualifier"] == qualifier)
                    & (long["zone_system"] == zone_system) & (long["group_dimension"] == "all")
                    & (long["zone_id"] != "unassigned")]
        if rows.empty:
            raise ValueError(f"the long table holds no row of {indicator_id} {qualifier!r} in {zone_system}; the "
                             "page shows only computed catalogue values")
        return rows

    def value(self, indicator_id: str, qualifier: str = "", zone_system: str = "study_area",
              zone_id: str = "study_area") -> float:
        rows = self.rows(indicator_id, qualifier, zone_system)
        rows = rows[rows["zone_id"] == zone_id]
        if len(rows) != 1 or pd.isna(rows["value"].iloc[0]):
            raise ValueError(f"{indicator_id} {qualifier!r} {zone_system}/{zone_id}: expected one value, got {len(rows)}")
        return float(rows["value"].iloc[0])

    def gemeinde_values(self, indicator_id: str, qualifier: str = "") -> tuple:
        """Reliable municipality values and the ids left out as ``low_sample`` (counted, never dropped silently)."""
        rows = self.rows(indicator_id, qualifier, "gemeinde")
        low = sorted(rows.loc[rows["low_sample"], "zone_id"])
        reliable = rows[~rows["low_sample"] & rows["value"].notna()]
        return dict(zip(reliable["zone_id"], reliable["value"].astype(float))), low


def check_archive_identity(report: dict, output_path: Path) -> dict:
    """Raise unless ``output_path`` is the archive the indicator stage read."""
    actual = _emissions_inputs.archive_identity(output_path)
    expected = report.get("archive_info")
    if actual is None:
        raise ValueError(f"{output_path} holds no complete run archive (matsim_output/output_events.xml.gz)")
    if expected != actual:
        raise ValueError(f"the run archive {output_path} is not the one the indicator stage read: stage "
                         f"archive_info {expected}, archive {actual}")
    return actual


def check_catalogue(report: dict) -> dict:
    """Digest of the catalogue that wrote the stage against the one whose names the page uses."""
    current = _catalogue.CATALOGUE_FILE
    from braunschweig import synpp_tokens
    current_digest = synpp_tokens.text_file_sha256(current)
    return {"run": report.get("catalogue_sha256"), "labels": current_digest,
            "mismatch": report.get("catalogue_sha256") != current_digest}


def read_run_manifest(manifest_id: str, runs_dir: Path = RUNS_DIR) -> dict:
    path = Path(runs_dir) / f"{manifest_id}.yml"
    if not path.is_file():
        raise FileNotFoundError(f"run manifest {manifest_id} not found at {path}; every shown output needs one")
    with open(path, encoding="utf-8") as handle:
        manifest = yaml.safe_load(handle)
    if manifest.get("id") != manifest_id:
        raise ValueError(f"{path}: id {manifest.get('id')!r} differs from the file name")
    return manifest


def read_run_record(path: Path) -> dict:
    """Simulation identity from the run folder's ``run.json`` (written by the run launcher)."""
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    repositories = (record.get("setup") or {}).get("repositories") or {}
    commits = {name: (info or {}).get("commit") for name, info in repositories.items()}
    if not commits.get("eqasim-bs"):
        raise ValueError(f"{path} names no eqasim-bs commit")
    return {"run_name": record.get("run_name"), "commits": commits}


def head_lines(path: Path, count: int = 2) -> list:
    """The first ``count`` lines of a text file (gzip read transparently), for the empty-table scan."""
    opener = gzip.open if str(path).endswith(".gz") else open
    lines = []
    with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.strip():
                lines.append(line)
            if len(lines) >= count:
                break
    return lines
