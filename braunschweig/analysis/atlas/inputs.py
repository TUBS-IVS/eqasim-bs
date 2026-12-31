"""Readers and checks of the inputs of the results page builder.

All inputs are explicit paths, never discovered (ADR on the results page): the indicator stage
directory, the run archive (``<output_path>`` holding ``matsim_output/`` and ``analysis/``), the run
record ``run.json``, the VG250 archive, the land-use layer and the run manifests in ``docs/runs``.
Before anything is drawn the builder checks that the archive is the one the indicator stage read
(``archive_info`` of ``indicators_report.json`` against the archive's identity), that ``run.json`` was
written for the run folder the archive lies in, that the MiD rerun read this archive, and that every run
manifest records the digests of the files given beside it (the climate manifest also names the indicator
run it divided by): no silent mixing of runs.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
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


CLIMATE_FILES = ("climate_indicators_long.csv", "climate_indicators_report.json")


def read_long(path: Path) -> pd.DataFrame:
    """A long table of the indicator stages (same columns), numbers parsed and ``low_sample`` as bool."""
    long = pd.read_csv(path, keep_default_na=False, low_memory=False,
                       dtype={"zone_id": str, "qualifier": str, "group_value": str, "zone_system": str})
    for column in ("value", "numerator", "denominator", "n_persons_sample"):
        long[column] = pd.to_numeric(long[column], errors="coerce")
    long["low_sample"] = long["low_sample"].astype(str).str.lower() == "true"
    return long


class LongTable:
    """Row access to one long table (``self.long``); the readers below fill it."""

    long: pd.DataFrame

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


class StageTables(LongTable):
    """The outputs of ``braunschweig.indicators.compute`` the page reads (read-only)."""

    def __init__(self, stage_dir: Path):
        self.stage_dir = Path(stage_dir)
        missing = [name for name in STAGE_FILES if not (self.stage_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"indicator stage directory {self.stage_dir} lacks {missing}; run "
                                    "braunschweig.indicators.compute (a version that writes link_zones.csv.gz)")
        self.long = read_long(self.stage_dir / "indicators_long.csv.gz")
        self.report = json.loads((self.stage_dir / "indicators_report.json").read_text(encoding="utf-8"))
        self.relations = pd.read_csv(self.stage_dir / "indicator_relations_gemeinde.csv", keep_default_na=False)
        self.link_zones = pd.read_csv(self.stage_dir / "link_zones.csv.gz", dtype=str, keep_default_na=False)

    def files(self) -> dict:
        return {f"indicator stage/{name}": sha256(self.stage_dir / name) for name in STAGE_FILES}


class ClimateTables(LongTable):
    """The outputs of ``braunschweig.indicators.climate`` (climate long table and report; read-only)."""

    def __init__(self, stage_dir: Path):
        self.stage_dir = Path(stage_dir)
        missing = [name for name in CLIMATE_FILES if not (self.stage_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"climate stage directory {self.stage_dir} lacks {missing}; run "
                                    "braunschweig.indicators.climate on the emission outputs of this run")
        self.long = read_long(self.stage_dir / "climate_indicators_long.csv")
        self.report = json.loads((self.stage_dir / "climate_indicators_report.json").read_text(encoding="utf-8"))

    def files(self) -> dict:
        return {f"climate stage/{name}": sha256(self.stage_dir / name) for name in CLIMATE_FILES}


def read_mid_rerun(folder: Path, archive_dir: Path) -> dict:
    """The rerun of ``run_mid_validation`` with the simulated trips: its all-trip mode shares and the work-trip
    comparison with MiD P12_1. It must have read THIS archive: its synthesis tables (``output_dir`` of its report)
    and its simulated trips (``eqasim_trips_path``, a file of the archive's ``matsim_output``: ``--sim-cache`` may
    point anywhere); otherwise it is refused."""
    folder = Path(folder)
    report_path = folder / "report.json"
    if not report_path.is_file():
        raise FileNotFoundError(f"{report_path} not found: --mid-rerun-dir must be the --analysis-out of the rerun")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if Path(report.get("output_dir", "")).resolve() != Path(archive_dir).resolve():
        raise ValueError(f"the MiD rerun read {report.get('output_dir')}, not the archive {archive_dir}")
    if not report.get("eqasim_trips_path"):
        raise ValueError(f"{report_path} names no eqasim_trips_path: the rerun ran without --sim-cache")
    matsim = Path(archive_dir) / "matsim_output"
    if Path(report["eqasim_trips_path"]).parent.resolve() != matsim.resolve():
        raise ValueError(f"the MiD rerun read the simulated trips {report['eqasim_trips_path']}, not those of {matsim}: "
                         "its --sim-cache points at another run")
    commute = []
    for row in report.get("mode_share_commute_vs_p12_1") or []:
        commute.append({"mode": str(row["mode"]), "model": round(float(row["synthetic_pct"]), 1),
                        "reference": round(float(row["mid_pct"]), 1), "delta": round(float(row["delta_pp"]), 1)})
    return {"mode_share_pct": report.get("mode_share_pct") or {}, "commute_vs_p12_1": commute,
            "eqasim_trips_path": report["eqasim_trips_path"], "report_sha256": sha256(report_path)}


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


def check_manifest_digests(manifest: dict, files: dict) -> None:
    """Raise unless the run manifest records the sha256 of every file of ``files`` (``{label: digest}``), so a
    manifest given on the command line is the record of the files given beside it, not of another run's."""
    recorded = json.dumps(manifest, default=str)
    missing = sorted(label for label, digest in files.items() if digest not in recorded)
    if missing:
        raise ValueError(f"run manifest {manifest['id']} does not record the sha256 of {missing}: it belongs to other "
                         "files, or the digests still have to be written into it")


def _manifest_texts(node) -> list:
    """Every text of a parsed manifest, its values only."""
    if isinstance(node, dict):
        return [text for value in node.values() for text in _manifest_texts(value)]
    if isinstance(node, list):
        return [text for item in node for text in _manifest_texts(item)]
    return [str(node)]


def check_manifest_names(manifest: dict, run_id: str, meaning: str) -> None:
    """Raise unless a run manifest names ``run_id`` (a run or the manifest id of one) as a whole id: ``compute-2026``
    is not named by ``compute-2026-rerun``. ``meaning``: what it means that it does not."""
    whole_id = re.compile(rf"(?<![\w-]){re.escape(run_id)}(?![\w-])")
    if not any(whole_id.search(text) for text in _manifest_texts(manifest)):
        raise ValueError(f"run manifest {manifest['id']} does not name {run_id}: {meaning}")


def check_run_folder(record: dict, archive_dir: Path) -> None:
    """Raise unless the archive lies in the run folder ``run.json`` was written for (its ``run_dir``): the run name
    and the simulation commits on the page come from that file. A folder reached through a link counts as inside."""
    if not record.get("run_dir"):
        raise ValueError("run.json names no run_dir: the builder cannot check that it belongs to the archive")
    folder, archive = Path(record["run_dir"]), Path(archive_dir)
    inside = (Path(os.path.abspath(archive)).is_relative_to(os.path.abspath(folder))
              or archive.resolve().is_relative_to(folder.resolve()))
    if not inside:
        raise ValueError(f"run.json was written for the run folder {folder}, the archive is {archive}: the run name and "
                         "the commits would be those of another run")


def read_run_record(path: Path) -> dict:
    """Simulation identity from the run folder's ``run.json`` (written by the run launcher)."""
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    repositories = (record.get("setup") or {}).get("repositories") or {}
    commits = {name: (info or {}).get("commit") for name, info in repositories.items()}
    if not commits.get("eqasim-bs"):
        raise ValueError(f"{path} names no eqasim-bs commit")
    return {"run_name": record.get("run_name"), "run_dir": record.get("run_dir"), "commits": commits}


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
