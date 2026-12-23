"""Run a weather catalogue through GRAL: chunks, checks, stored flow fields, checkpoints (#760, ADR-0288).

GRAL is an external program. Its exit code is 0 after a fatal input error (read: the ``Environment.Exit(0)``
branches of the readers), so a chunk of situations counts as computed only when there is no
``Problemreport_GRAL.txt``, every expected concentration file exists, the log reports our segment count and
total emission and our number of building cells, and the automatic particle raise stays within its bound.

The store directory (outside the synpp cache) holds what survives an interrupted or repeated run:

* ``fields/<field fingerprint>/field.gff`` + ``field.json``: one microscale flow field per combination of
  meteorology line, building raster, grids, roughness, iteration settings and GRAL binary. GRAL keys a
  ``.gff`` by situation number and checks only the grid, so the number is assigned here when the field is
  copied into a run, never stored.
* ``geometry/<geometry fingerprint>/GRAL_geometries.txt``: GRAL reads it from the project folder before a
  stored field.
* ``runs/<run fingerprint>/chunk_<a>_<b>.npz``: the weighted concentration sum of the situations a..b.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass

import numpy as np

from braunschweig.immission import gral_project as project
from braunschweig.immission.domain import Domain

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.gral]"
#: ``PrognosticFlowfield``: the flow iteration stops early below this residual.
GRAL_STOP_RESIDUAL = 0.012

_WEATHER_LINE = re.compile(r"^Weather number: (\d+)")
_ITERATION_LINE = re.compile(r"ITERATION (\d+): (\S+)")
_SEGMENTS_LINE = re.compile(r"Total number of line source segments: (\d+)")
_EMISSION_LINE = re.compile(r"Total emission \[kg/h\]: ([0-9.,]+)")
_BLOCKED_CELLS_LINE = re.compile(r"Total number of blocked cells in 2D: (\d+)")
_PARTICLES_LINE = re.compile(r"Using a total of (\d+) particles")


@dataclass(frozen=True)
class Catalogue:
    """Everything of one GRAL catalogue run that does not change between chunks."""

    domain: Domain
    settings: project.Settings
    sources: project.Sources
    meteo_header: str
    meteo_lines: list  # situation n is meteo_lines[n - 1]
    roughness_meters: float
    buildings: str | None  # buildings.dat text; None: no buildings, no stored flow fields
    receptors: list  # (x, y) pairs inside the domain
    receptor_height_meters: float
    weights: np.ndarray  # [situation, group of sources.groups]
    gral_sha256: str


@dataclass
class Options:
    """How to run it: the command before the project folder, the folders, the bounds."""

    command: list
    store: str
    work_directory: str
    situations_per_chunk: int = 10
    situation_timeout_seconds: float = 3600
    keep_situation_fields: bool = False
    maximum_particle_raise_share: float = 0.2


def fingerprint(*parts) -> str:
    """sha256 over the JSON form of the parts."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def _text_hash(text) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def geometry_fingerprint(catalogue: Catalogue) -> str:
    """Everything of the flow computation except the meteorology line."""
    settings, domain = catalogue.settings, catalogue.domain
    return fingerprint(
        catalogue.gral_sha256, list(domain.bounds), domain.flow_cell, _text_hash(catalogue.buildings),
        catalogue.roughness_meters, settings.latitude_degrees, settings.flow_vertical_cell_meters,
        settings.flow_vertical_stretching, settings.vertical_layers, settings.flow_minimum_iterations,
        settings.flow_maximum_iterations, settings.sub_domain_factor)


def field_fingerprint(catalogue: Catalogue, situation: int) -> str:
    return fingerprint(geometry_fingerprint(catalogue), catalogue.meteo_header, catalogue.meteo_lines[situation - 1])


def run_fingerprint(catalogue: Catalogue) -> str:
    """Everything that changes a concentration or its weighting; names the checkpoint folder."""
    settings = asdict(catalogue.settings)
    settings.pop("threads")
    return fingerprint(
        geometry_fingerprint(catalogue), catalogue.meteo_header, catalogue.meteo_lines, settings,
        catalogue.domain.concentration_cell, _text_hash(catalogue.sources.text), list(catalogue.sources.groups),
        catalogue.receptors, catalogue.receptor_height_meters,
        hashlib.sha256(np.ascontiguousarray(catalogue.weights, dtype=np.float64).tobytes()).hexdigest())


def _decimal(text: str) -> float:
    """A number as GRAL prints it: the decimal separator of the operating system."""
    return float(text.replace(",", "."))


def _kill_tree(process: subprocess.Popen) -> None:
    """Stop the GRAL process that THIS module started, with its children."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=60)


def run_process(command: list, directory: str, situation_timeout_seconds: float) -> list:
    """Run the command in ``directory`` and return its console lines.

    The timeout applies to ONE situation: it restarts with every ``Weather number:`` line.
    """
    try:
        process = subprocess.Popen(
            command, cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", start_new_session=sys.platform != "win32")
    except OSError as error:
        raise RuntimeError(f"{_LOG_TAG} cannot start {command[0]!r}: {error} "
                           f"(set immission_dotnet_binary to the .NET executable)") from error
    lines, incoming = [], queue.Queue()

    def pump():
        for line in process.stdout:
            incoming.put(line.rstrip("\r\n"))
        incoming.put(None)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        deadline = time.monotonic() + situation_timeout_seconds
        while True:
            try:
                line = incoming.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                last = next((text for text in reversed(lines) if _WEATHER_LINE.match(text)), "none started")
                raise RuntimeError(f"{_LOG_TAG} a situation exceeded {situation_timeout_seconds} s ({last}); "
                                   f"GRAL was stopped, project kept in {directory}") from None
            if line is None:
                break
            lines.append(line)
            if _WEATHER_LINE.match(line):
                deadline = time.monotonic() + situation_timeout_seconds
        process.wait(timeout=situation_timeout_seconds)
    finally:
        _kill_tree(process)
        reader.join(timeout=10)
    return lines


def residuals_from_console(lines: list) -> dict:
    """``{situation: (last iteration, residual)}`` of the flow fields GRAL computed in this process."""
    found, situation = {}, None
    for line in lines:
        start = _WEATHER_LINE.match(line)
        if start:
            situation = int(start.group(1))
        iteration = _ITERATION_LINE.search(line)
        if iteration and situation is not None:
            found[situation] = (int(iteration.group(1)), _decimal(iteration.group(2)))
    return found


def check_run(catalogue: Catalogue, directory: str, situations: list, console: list, maximum_raise: float) -> dict:
    """Raise unless GRAL demonstrably computed these situations from our inputs; returns the log figures."""
    tail = "\n".join(console[-15:])
    problem = os.path.join(directory, project.PROBLEM_REPORT_FILE_NAME)
    if os.path.exists(problem):
        with open(problem, encoding="utf-8", errors="replace") as handle:
            raise RuntimeError(f"{_LOG_TAG} GRAL reports a problem (project kept in {directory}):\n"
                               f"{handle.read()[:2000]}")
    # LogfileGralCoreWrite: with SITUATIONS: the log carries the span in its name.
    log_path = os.path.join(directory, f"Logfile_GRALCore({situations[0]}_{situations[-1]}).txt")
    if not os.path.exists(log_path):
        raise RuntimeError(f"{_LOG_TAG} GRAL wrote no {os.path.basename(log_path)} in {directory}; "
                           f"console:\n{tail}")
    with open(log_path, encoding="utf-8", errors="replace") as handle:
        log = handle.read()
    missing = [project.con_file_name(s, g) for s in situations for g in catalogue.sources.groups
               if not os.path.exists(os.path.join(directory, project.con_file_name(s, g)))]
    if missing:
        raise RuntimeError(f"{_LOG_TAG} {len(missing)} concentration files are missing, first {missing[:3]} "
                           f"(project kept in {directory}); console:\n{tail}")
    found = {name: pattern.search(log) for name, pattern in
             (("segments", _SEGMENTS_LINE), ("emission", _EMISSION_LINE), ("particles", _PARTICLES_LINE))}
    absent = [name for name, match in found.items() if match is None]
    if absent:
        raise RuntimeError(f"{_LOG_TAG} the GRAL log in {directory} does not report: {', '.join(absent)}")
    segments, expected = int(found["segments"].group(1)), catalogue.sources.segment_count
    if segments != expected:
        raise RuntimeError(f"{_LOG_TAG} GRAL read {segments} line source segments, we wrote {expected}: "
                           f"GRAL dropped some (project kept in {directory})")
    emission = _decimal(found["emission"].group(1))
    total = catalogue.sources.total_emission_kg_per_hour
    if abs(emission - total) > max(0.0006, 1e-5 * total):  # the log has 3 decimals
        raise RuntimeError(f"{_LOG_TAG} GRAL's total emission {emission} kg/h differs from ours {total:.6f} kg/h")
    if catalogue.buildings:
        blocked = _BLOCKED_CELLS_LINE.search(log)
        cells = catalogue.buildings.count("\n")
        if blocked is None or int(blocked.group(1)) != cells:
            raise RuntimeError(f"{_LOG_TAG} GRAL blocked {blocked.group(1) if blocked else 'no'} flow cells, we "
                               f"wrote {cells} building cells (project kept in {directory})")
    particles = int(found["particles"].group(1))
    configured = int(catalogue.settings.particles_per_second * catalogue.settings.dispersion_time_seconds)
    raised = particles / configured - 1.0
    if raised > maximum_raise:
        raise RuntimeError(f"{_LOG_TAG} GRAL raised the particles by {raised:.1%} (above {maximum_raise:.0%}); "
                           f"raise immission_particles_per_second to about {particles / catalogue.settings.dispersion_time_seconds:.0f}")
    return {"segments": segments, "emission_kg_per_hour": emission, "particles": particles,
            "particle_raise_share": raised}


def _field_directory(options: Options, key: str) -> str:
    return os.path.join(options.store, "fields", key)


def _copy_atomically(source: str, target: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target + ".part")
    os.replace(target + ".part", target)


def run_chunk(catalogue: Catalogue, options: Options, situations: list, run_directory: str) -> dict:
    """Compute the situations ``situations`` (consecutive numbers); returns their weighted sums."""
    directory = os.path.join(options.work_directory, f"gral_{situations[0]:05d}_{situations[-1]:05d}")
    shutil.rmtree(directory, ignore_errors=True)
    fields = os.path.join(directory, "gff")
    os.makedirs(fields)
    project.write_project(
        directory, domain=catalogue.domain, settings=catalogue.settings, sources=catalogue.sources,
        header=catalogue.meteo_header, meteo_lines=catalogue.meteo_lines,
        roughness_meters=catalogue.roughness_meters, buildings=catalogue.buildings,
        receptors=catalogue.receptors, receptor_height_meters=catalogue.receptor_height_meters,
        flow_field_directory=fields)

    geometry = os.path.join(options.store, "geometry", geometry_fingerprint(catalogue), project.GEOMETRY_FILE_NAME)
    reused = {}  # situation -> stored residual record
    if catalogue.buildings and os.path.exists(geometry):
        shutil.copyfile(geometry, os.path.join(directory, project.GEOMETRY_FILE_NAME))
        for situation in situations:
            stored = _field_directory(options, field_fingerprint(catalogue, situation))
            record = os.path.join(stored, "field.json")
            if os.path.exists(record):  # written last, so the field beside it is complete
                shutil.copyfile(os.path.join(stored, "field.gff"), os.path.join(fields, f"{situation:05d}.gff"))
                with open(record, encoding="utf-8") as handle:
                    reused[situation] = json.load(handle)

    command = options.command + [directory, f"SITUATIONS:{situations[0]}:{situations[-1]}"]
    console = run_process(command, directory, options.situation_timeout_seconds)
    figures = check_run(catalogue, directory, situations, console, options.maximum_particle_raise_share)

    groups = catalogue.sources.groups
    weights = catalogue.weights[[s - 1 for s in situations]]
    concentration = np.zeros((len(groups),) + catalogue.domain.shape(catalogue.domain.concentration_cell))
    for i, situation in enumerate(situations):
        for j, group in enumerate(groups):
            path = os.path.join(directory, project.con_file_name(situation, group))
            concentration[j] += weights[i, j] * project.read_con(path, catalogue.domain)
            if options.keep_situation_fields:
                _copy_atomically(path, os.path.join(run_directory, "situations", os.path.basename(path)))
            os.remove(path)

    receptor_count = len(catalogue.receptors)
    receptor = np.zeros((len(groups), receptor_count))
    receptor_error = np.full((len(groups), receptor_count), np.nan)
    error_problem = ""
    if receptor_count:
        values = project.read_receptor_concentrations(
            os.path.join(directory, project.RECEPTOR_CONCENTRATION_FILE_NAME), situations, len(groups),
            receptor_count)
        receptor = np.einsum("sg,sgr->gr", weights, values)
        try:
            receptor_error = project.read_receptor_errors(
                os.path.join(directory, project.RECEPTOR_ERROR_FILE_NAME), len(groups), receptor_count)
        except (OSError, ValueError) as error:  # incl. UnicodeError: never silent, never fatal
            error_problem = f"{type(error).__name__}: {error}"
            logger.warning("%s statistical error not available for situations %d..%d: %s",
                           _LOG_TAG, situations[0], situations[-1], error_problem)

    computed = residuals_from_console(console)
    records = []
    for situation in situations:
        record = {"situation": situation, "iterations": None, "residual": None, "flow_field": "none",
                  "refused_stored_field": False}
        if catalogue.buildings:
            if situation in reused and situation not in computed:
                record.update(flow_field="reused", iterations=reused[situation]["iterations"],
                              residual=reused[situation]["residual"])
            else:
                if situation not in computed:
                    raise RuntimeError(f"{_LOG_TAG} GRAL printed no flow-field iteration for situation {situation} "
                                       f"and there was no stored field (project kept in {directory})")
                record.update(flow_field="computed", iterations=computed[situation][0],
                              residual=computed[situation][1], refused_stored_field=situation in reused)
                if situation in reused:
                    logger.warning("%s GRAL did not accept the stored flow field of situation %d and computed it "
                                   "again", _LOG_TAG, situation)
                _store_field(catalogue, options, directory, fields, record)
        records.append(record)
    shutil.rmtree(directory, ignore_errors=True)
    return {"concentration": concentration, "receptor": receptor, "receptor_error": receptor_error,
            "error_problem": error_problem, "records": records, "figures": figures}


def _store_field(catalogue, options, directory, fields, record) -> None:
    """Move a freshly computed flow field (and the geometry GRAL reads with it) into the store."""
    computed = os.path.join(fields, f"{record['situation']:05d}.gff")
    geometry = os.path.join(directory, project.GEOMETRY_FILE_NAME)
    if not os.path.exists(computed) or not os.path.exists(geometry):
        raise RuntimeError(f"{_LOG_TAG} GRAL computed situation {record['situation']} but wrote no "
                           f"{os.path.basename(computed)} or {project.GEOMETRY_FILE_NAME} (project kept in {directory})")
    _copy_atomically(geometry, os.path.join(options.store, "geometry", geometry_fingerprint(catalogue),
                                            project.GEOMETRY_FILE_NAME))
    target = _field_directory(options, field_fingerprint(catalogue, record["situation"]))
    _copy_atomically(computed, os.path.join(target, "field.gff"))
    with open(os.path.join(target, "field.json.part"), "w", encoding="utf-8") as handle:
        json.dump({"iterations": record["iterations"], "residual": record["residual"],
                   "meteo_line": catalogue.meteo_lines[record["situation"] - 1]}, handle)
    os.replace(os.path.join(target, "field.json.part"), os.path.join(target, "field.json"))


def _save_chunk(path: str, result: dict) -> None:
    with open(path + ".part", "wb") as handle:
        np.savez_compressed(
            handle, concentration=result["concentration"], receptor=result["receptor"],
            receptor_error=result["receptor_error"],
            meta=np.array(json.dumps({key: result[key] for key in ("error_problem", "records", "figures")})))
    os.replace(path + ".part", path)


def _load_chunk(path: str) -> dict:
    with np.load(path, allow_pickle=False) as data:
        return {"concentration": data["concentration"], "receptor": data["receptor"],
                "receptor_error": data["receptor_error"], **json.loads(str(data["meta"]))}


def run_catalogue(catalogue: Catalogue, options: Options) -> dict:
    """All situations in chunks, resumed from the checkpoints of an earlier run with the same fingerprint.

    Returns ``concentration`` ``[group, row, column]`` (weighted sum), ``receptor`` and ``receptor_error``
    ``[group, receptor]``, ``records`` (one per situation), ``figures`` (per chunk), the chunk counts and the
    reasons why a statistical error was not available. ``receptor_error`` is the mean of GRAL's per-chunk
    estimates weighted with each chunk's share of the concentration (ASSUMPTION: as if the errors of the
    chunks did not cancel, so it rather overstates the error of the sum).
    """
    situations = list(range(1, len(catalogue.meteo_lines) + 1))
    if catalogue.weights.shape != (len(situations), len(catalogue.sources.groups)):
        raise ValueError(f"{_LOG_TAG} weights {catalogue.weights.shape} do not fit {len(situations)} situations "
                         f"and {len(catalogue.sources.groups)} groups")
    run_directory = os.path.join(options.store, "runs", run_fingerprint(catalogue))
    os.makedirs(run_directory, exist_ok=True)
    total = np.zeros((len(catalogue.sources.groups),)
                     + catalogue.domain.shape(catalogue.domain.concentration_cell))
    receptor = np.zeros((len(catalogue.sources.groups), len(catalogue.receptors)))
    error_weighted = np.zeros_like(receptor)
    error_known = np.ones(receptor.shape, dtype=bool)
    records, figures, problems, resumed, computed = [], [], [], 0, 0
    size = options.situations_per_chunk
    for start in range(0, len(situations), size):
        chunk = situations[start:start + size]
        path = os.path.join(run_directory, f"chunk_{chunk[0]}_{chunk[-1]}.npz")
        if os.path.exists(path):
            result = _load_chunk(path)
            resumed += 1
        else:
            started = time.monotonic()
            result = run_chunk(catalogue, options, chunk, run_directory)
            _save_chunk(path, result)
            computed += 1
            logger.info("%s situations %d..%d of %d computed in %.0f s", _LOG_TAG, chunk[0], chunk[-1],
                        len(situations), time.monotonic() - started)
        total += result["concentration"]
        receptor += result["receptor"]
        contributes = result["receptor"] > 0
        error_known &= ~contributes | np.isfinite(result["receptor_error"])
        error_weighted += np.where(contributes, result["receptor"] * result["receptor_error"], 0.0)
        records += result["records"]
        figures.append(result["figures"])
        if result["error_problem"]:
            problems.append(result["error_problem"])
    with np.errstate(invalid="ignore", divide="ignore"):
        error = np.where(error_known & (receptor > 0), error_weighted / receptor, np.nan)
    return {"concentration": total, "receptor": receptor, "receptor_error": error, "records": records,
            "figures": figures, "chunks_computed": computed, "chunks_resumed": resumed,
            "receptor_error_problems": problems, "run_directory": run_directory}
