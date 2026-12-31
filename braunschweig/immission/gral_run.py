"""Run a weather catalogue through GRAL: chunks, checks, stored flow fields, checkpoints (#760, ADR-0297).

GRAL is an external program. Its exit code is 0 after a fatal input error (read: the ``Environment.Exit(0)``
branches of the readers); any other code is a crash or a kill and stops the run. A chunk of situations counts as
computed only when there is no
``Problemreport_GRAL.txt``, every expected concentration file exists, the log reports our segment count and
total emission and our number of building cells, and the automatic particle raise stays within its bound.

With buildings a run has two passes. The FLOW pass computes and stores every missing flow field with one
tiny source; the DISPERSION pass then only reads stored fields. Reason: a ``.gff`` holds the wind in steps of
0.01 m/s, so a dispersion on the field GRAL has just computed differs from one on the same field read back
(measured: 1.2 % mean cell difference), which would mix into every comparison of two emission inputs. The
sources do not influence the flow (``ADVDOM`` depends on the buildings only; the sub-domain radius around
sources is off). One problem report is tolerated, in the flow pass only: "Convergence not fullfilled", which
``PrognosticFlowfield`` writes when the residual after the last iteration is ABOVE the one after iteration
100. Such situations are counted, and their share of the hours is bounded before any dispersion is computed.

The store directory (outside the synpp cache) holds what survives an interrupted or repeated run:

* ``fields/<field fingerprint>/field.gff`` + ``field.json``: one microscale flow field per GRAL binary and
  content of the input files GRAL computes it from (weather line, buildings, grids, settings). GRAL keys a
  ``.gff`` by situation number and checks only the grid, so the number is assigned here when the field is
  copied into a run, never stored.
* ``geometry/<geometry fingerprint>/GRAL_geometries.txt``: GRAL reads it from the project folder before a
  stored field.
* ``runs/<run fingerprint>/chunk_<a>_<b>.npz``: the weighted concentration sum of the situations a..b. The
  fingerprint covers the input files, the weights and the code of this module and ``gral_project`` (without
  comments), so a code fix computes the dispersion again but keeps the expensive flow fields.
"""
from __future__ import annotations

import functools
import hashlib
import inspect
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
from dataclasses import asdict, dataclass, replace

import numpy as np
import pandas as pd

from braunschweig.immission import gral_project as project
from braunschweig.immission.domain import Domain
from braunschweig.synpp_tokens import file_sha256, semantic_module_digest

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
#: Spelling of GRAL V26.01.
_NOT_CONVERGED_LINE = re.compile(r"^GRAL Error: Convergence not fullfilled for flow field: (\d+)$")

_REPLACE_LOCK = threading.Lock()

#: Length of the only source of the flow pass; its emission is never used.
_FLOW_PASS_SOURCE_METERS = 10.0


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
    hour_shares: np.ndarray  # [situation], share of the valid hours, sum 1
    gral_sha256: str


@dataclass
class Options:
    """How to run it: the command before the project folder, the folders, the bounds."""

    command: list
    store: str
    work_directory: str
    situations_per_chunk: int = 10
    situation_timeout_seconds: float = 14400
    keep_situation_fields: bool = False
    maximum_particle_raise_share: float = 0.2
    maximum_unconverged_hour_share: float = 0.05


def fingerprint(*parts) -> str:
    """sha256 over the JSON form of the parts."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


#: Code of the two modules that write and read GRAL's files. Taken at import, not when a run starts:
#: ``inspect.getsource`` reads the file on disk, which may have been edited since this process loaded it.
_CODE_DIGESTS = [semantic_module_digest(inspect.getsource(module)) for module in (project, sys.modules[__name__])]

#: Files that change no result: the number of threads (up to the order of summation).
_FILES_WITHOUT_EFFECT = ("Max_Proc.txt",)


@functools.lru_cache(maxsize=256)
def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _files(catalogue: Catalogue) -> dict:
    return project.project_files(
        domain=catalogue.domain, settings=catalogue.settings, sources=catalogue.sources,
        header=catalogue.meteo_header, meteo_lines=catalogue.meteo_lines,
        roughness_meters=catalogue.roughness_meters, buildings=catalogue.buildings,
        receptors=catalogue.receptors, receptor_height_meters=catalogue.receptor_height_meters)


def _file_hashes(catalogue: Catalogue, *without) -> dict:
    return {name: _text_hash(text) for name, text in _files(catalogue).items()
            if name not in _FILES_WITHOUT_EFFECT + without}


def geometry_fingerprint(catalogue: Catalogue) -> str:
    """Everything of the flow computation except the weather: the files of the flow pass and the binary."""
    return fingerprint(catalogue.gral_sha256, _file_hashes(_flow_pass_catalogue(catalogue, [1]), "meteopgt.all"))


def field_fingerprint(catalogue: Catalogue, situation: int) -> str:
    """The same with the weather line of one situation (alone in its file, so its number does not count)."""
    return fingerprint(catalogue.gral_sha256, _file_hashes(_flow_pass_catalogue(catalogue, [situation])))


def run_fingerprint(catalogue: Catalogue) -> str:
    """Everything that changes a concentration or its weighting; names the checkpoint folder."""
    return fingerprint(
        catalogue.gral_sha256, _file_hashes(catalogue), geometry_fingerprint(catalogue),
        _CODE_DIGESTS,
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

    The timeout applies to ONE situation: it restarts with every ``Weather number:`` line. Raises when the process
    ends with another exit code than 0: a crash or a kill can leave files that are cut off and still look complete.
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
    if process.returncode != 0:
        raise RuntimeError(f"{_LOG_TAG} GRAL ended with exit code {process.returncode} (crashed or killed; project kept "
                           f"in {directory}); console:\n" + "\n".join(lines[-15:]))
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


def unconverged_situations(directory: str) -> set:
    """Situations GRAL's problem report names as not converged; raises on every other reported problem."""
    path = os.path.join(directory, project.PROBLEM_REPORT_FILE_NAME)
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = [line.strip() for line in handle if line.strip()]
    matches = [_NOT_CONVERGED_LINE.match(line) for line in lines]
    others = [line for line, match in zip(lines, matches) if match is None]
    if others or not lines:
        raise RuntimeError(f"{_LOG_TAG} GRAL reports a problem (project kept in {directory}):\n"
                           + "\n".join(others)[:2000])
    return {int(match.group(1)) for match in matches}


def require_particle_raise(share: float, maximum: float) -> None:
    """Raise when GRAL adds more particles than allowed: the configured number is too small for the segments."""
    if share > maximum:
        raise RuntimeError(f"{_LOG_TAG} GRAL raises the particles by {share:.1%} (above {maximum:.0%}), because every "
                           f"segment gets a minimum: configure more immission_particles_per_second")


def check_run(catalogue: Catalogue, directory: str, situations: list, console: list, maximum_raise: float) -> dict:
    """Raise unless GRAL demonstrably computed these situations from our inputs; returns the log figures.

    The problem report is judged by the caller (:func:`unconverged_situations`).
    """
    tail = "\n".join(console[-15:])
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
    require_particle_raise(raised, maximum_raise)
    return {"segments": segments, "emission_kg_per_hour": emission, "particles": particles,
            "particle_raise_share": raised}


def _field_directory(options: Options, key: str) -> str:
    return os.path.join(options.store, "fields", key)


def _part_path(target: str) -> str:
    """Where this thread of this process writes ``target`` first: several workers and runs share one store."""
    return f"{target}.{os.getpid()}_{threading.get_ident()}.part"


def _copy_atomically(source: str, target: str) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part = _part_path(target)
    shutil.copyfile(source, part)
    with _REPLACE_LOCK:  # Windows refuses two replacements of one file at the same moment
        os.replace(part, target)


def _start(catalogue: Catalogue, options: Options, name: str, situations: list, prepare=None) -> tuple:
    """Write the project ``name`` and run GRAL on ``situations``: ``(project folder, field folder, console)``.

    ``prepare(directory, fields)`` runs between the two, to put stored files into place.
    """
    directory = os.path.join(options.work_directory, name)
    shutil.rmtree(directory, ignore_errors=True)
    fields = os.path.join(directory, "gff")
    os.makedirs(fields)
    project.write_project(directory, _files(catalogue), fields)
    if prepare is not None:
        prepare(directory, fields)
    command = options.command + [directory, f"SITUATIONS:{situations[0]}:{situations[-1]}"]
    return directory, fields, run_process(command, directory, options.situation_timeout_seconds)


def _geometry_path(catalogue: Catalogue, options: Options) -> str:
    return os.path.join(options.store, "geometry", geometry_fingerprint(catalogue), project.GEOMETRY_FILE_NAME)


def _stored_field(catalogue: Catalogue, options: Options, situation: int) -> dict | None:
    """The record of a stored flow field, or None. ``field.json`` is written last, so the field is complete."""
    directory = _field_directory(options, field_fingerprint(catalogue, situation))
    note = os.path.join(directory, "field.json")
    needed = (note, os.path.join(directory, "field.gff"), _geometry_path(catalogue, options))
    if not all(os.path.exists(path) for path in needed):
        return None
    with open(note, encoding="utf-8") as handle:
        stored = json.load(handle)
    return {"situation": situation, "iterations": stored["iterations"], "residual": stored["residual"],
            "converged": stored["converged"], "sha256": stored["sha256"], "flow_field": "reused"}


def missing_flow_fields(catalogue: Catalogue, options: Options, situations: list) -> list:
    """The situations whose flow field is not in the store, in the given order."""
    return [s for s in situations if _stored_field(catalogue, options, s) is None]


def _flow_pass_catalogue(catalogue: Catalogue, situations: list) -> Catalogue:
    """The same flow problem for some situations (numbered from 1 here), with one source and few particles."""
    west, south, east, north = catalogue.domain.bounds
    x, y = (west + east) / 2, (south + north) / 2
    sources = project.line_sources(pd.DataFrame({
        "source_group": [1], "x1": [x - _FLOW_PASS_SOURCE_METERS / 2], "y1": [y],
        "x2": [x + _FLOW_PASS_SOURCE_METERS / 2], "y2": [y], "width_meters": [1.0],
        "emission_kg_per_hour_km": [1.0]}), catalogue.domain, 0.5)
    # Settings of the dispersion alone are fixed here, so changing them does not cost new flow fields. That holds
    # for the concentration cell too, which GRAL's flow solver does not read; the flow cell always divides the
    # domain, but below GRAL's minimum it cannot stand in for the concentration cell.
    domain = catalogue.domain
    if domain.flow_cell >= project.MINIMUM_CONCENTRATION_CELL_METERS:
        domain = replace(domain, concentration_cell=domain.flow_cell)
    settings = replace(catalogue.settings, particles_per_second=1, dispersion_time_seconds=3600,
                       slice_height_meters=3.0, slice_thickness_meters=2.0, source_height_meters=0.5,
                       reproducible=catalogue.settings.flow_reproducible)
    return replace(catalogue, domain=domain, settings=settings, sources=sources,
                   meteo_lines=[catalogue.meteo_lines[s - 1] for s in situations], receptors=[])


def flow_fields(catalogue: Catalogue, options: Options, situations: list) -> list:
    """The flow pass: compute and store the flow fields that are missing; one record per situation.

    One GRAL process per field, so an interruption costs the running field only (a field can take an hour).
    """
    if not catalogue.buildings:
        return [{"situation": s, "iterations": None, "residual": None, "converged": None, "sha256": None,
                 "flow_field": "none"}
                for s in situations]
    records = {s: _stored_field(catalogue, options, s) for s in situations}
    missing = [s for s in situations if records[s] is None]
    logger.info("%s flow fields: %d of %d stored, %d to compute", _LOG_TAG, len(situations) - len(missing),
                len(situations), len(missing))
    number = 1  # of the only situation in the project of the flow pass
    for position, situation in enumerate(missing, start=1):
        started = time.monotonic()
        flow = _flow_pass_catalogue(catalogue, [situation])
        directory, fields, console = _start(flow, options, f"flow_{situation:05d}", [number])
        unconverged = unconverged_situations(directory)
        # The particle number of the tiny source does not matter, so its automatic raise is not bounded.
        check_run(flow, directory, [number], console, maximum_raise=float("inf"))
        computed = residuals_from_console(console)
        if number not in computed:
            raise RuntimeError(f"{_LOG_TAG} GRAL printed no flow-field iteration for situation {situation} "
                               f"(project kept in {directory})")
        iterations, residual = computed[number]
        records[situation] = _store_field(
            catalogue, options, directory, os.path.join(fields, f"{number:05d}.gff"),
            {"situation": situation, "iterations": iterations, "residual": residual,
             "converged": number not in unconverged, "sha256": None, "flow_field": "computed"})
        shutil.rmtree(directory, ignore_errors=True)
        logger.info("%s flow field %d of %d missing ones computed in %.0f s", _LOG_TAG, position, len(missing),
                    time.monotonic() - started)
    return [records[s] for s in situations]


def _store_field(catalogue: Catalogue, options: Options, directory: str, computed: str, record: dict) -> dict:
    """Copy a freshly computed flow field (and the geometry GRAL reads with it) into the store; its final record.

    Its sha256 goes into the record and beside the field: the parallel solver does not repeat a field bit by bit. For
    the same reason a field that another process has stored in the meantime is kept, and its record returned. Should two
    processes still replace the two files at the same moment, the sha256 no longer fits and :func:`run_chunk` refuses
    the field.
    """
    geometry = os.path.join(directory, project.GEOMETRY_FILE_NAME)
    if not os.path.exists(computed) or not os.path.exists(geometry):
        raise RuntimeError(f"{_LOG_TAG} GRAL computed situation {record['situation']} but wrote no "
                           f"{os.path.basename(computed)} or {project.GEOMETRY_FILE_NAME} (project kept in {directory})")
    _copy_atomically(geometry, _geometry_path(catalogue, options))
    record = {**record, "sha256": file_sha256(computed)}
    target = _field_directory(options, field_fingerprint(catalogue, record["situation"]))
    os.makedirs(target, exist_ok=True)
    field, note = os.path.join(target, "field.gff"), os.path.join(target, "field.json")
    shutil.copyfile(computed, _part_path(field))
    with open(_part_path(note), "w", encoding="utf-8") as handle:
        json.dump({"iterations": record["iterations"], "residual": record["residual"],
                   "converged": record["converged"], "sha256": record["sha256"],
                   "meteo_line": catalogue.meteo_lines[record["situation"] - 1]}, handle)
    with _REPLACE_LOCK:
        stored = _stored_field(catalogue, options, record["situation"])
        if stored is None:
            if os.path.exists(note):  # of a field that is gone: beside the new one it would name the wrong sha256
                os.remove(note)
            os.replace(_part_path(field), field)
            os.replace(_part_path(note), note)
            return record
    logger.warning("%s another process has stored the flow field of situation %d in the meantime; that one is kept",
                   _LOG_TAG, record["situation"])
    for path in (field, note):
        os.remove(_part_path(path))
    return stored


def require_convergence(catalogue: Catalogue, records: list, maximum_hour_share: float) -> float:
    """Raise when the situations GRAL reports as not converged hold more hours than allowed; their hour share."""
    unconverged = [record["situation"] for record in records if record["converged"] is False]
    share = float(catalogue.hour_shares[[s - 1 for s in unconverged]].sum())
    if unconverged:
        logger.warning("%s GRAL reports no convergence for %d of %d flow fields (%.2f%% of the hours): %s", _LOG_TAG,
                       len(unconverged), len(records), 100 * share, unconverged[:20])
    if share > maximum_hour_share:
        raise RuntimeError(f"{_LOG_TAG} flow fields that did not converge hold {share:.1%} of the hours, above "
                           f"{maximum_hour_share:.1%} (immission_maximum_unconverged_hour_share); situations "
                           f"{unconverged[:20]}. The computed fields are kept in the store")
    return share


def run_chunk(catalogue: Catalogue, options: Options, records: list, run_directory: str) -> dict:
    """The dispersion of the situations of ``records`` (consecutive numbers) on their stored flow fields.

    Returns weighted sums. A field must have the sha256 of its record, which goes into the report: another run on
    the same store may have replaced it since.
    """
    situations = [record["situation"] for record in records]

    def use_stored_fields(directory, fields):
        if not catalogue.buildings:
            return
        shutil.copyfile(_geometry_path(catalogue, options), os.path.join(directory, project.GEOMETRY_FILE_NAME))
        for situation, record in zip(situations, records):
            stored = _field_directory(options, field_fingerprint(catalogue, situation))
            target = os.path.join(fields, f"{situation:05d}.gff")
            shutil.copyfile(os.path.join(stored, "field.gff"), target)
            if file_sha256(target) != record["sha256"]:
                raise RuntimeError(f"{_LOG_TAG} the stored flow field of situation {situation} is not the one that "
                                   f"was computed (sha256): delete {stored} to compute it again")

    directory, _, console = _start(catalogue, options, f"gral_{situations[0]:05d}_{situations[-1]:05d}", situations,
                                   use_stored_fields)
    recomputed = sorted(residuals_from_console(console))
    if recomputed:
        raise RuntimeError(f"{_LOG_TAG} GRAL did not accept the stored flow fields of the situations {recomputed} "
                           f"and computed them again (project kept in {directory})")
    if unconverged_situations(directory):
        raise RuntimeError(f"{_LOG_TAG} GRAL reports a flow-field problem although it computed none "
                           f"(project kept in {directory})")
    figures = check_run(catalogue, directory, situations, console, options.maximum_particle_raise_share)

    groups = catalogue.sources.groups
    weights = catalogue.weights[[s - 1 for s in situations]]
    concentration = np.zeros((len(groups),) + catalogue.domain.shape(catalogue.domain.concentration_cell))
    lost = []
    for i, situation in enumerate(situations):
        for j, group in enumerate(groups):
            path = os.path.join(directory, project.con_file_name(situation, group))
            field = project.read_con(path, catalogue.domain)
            if project.replace_corner_cell(field):
                lost.append(os.path.basename(path))
            concentration[j] += weights[i, j] * field
            if options.keep_situation_fields:
                _copy_atomically(path, os.path.join(run_directory, "situations", os.path.basename(path)))
            os.remove(path)
    figures.update(files_with_lost_particles=len(lost), concentration_files=len(situations) * len(groups))
    if lost:
        logger.warning("%s %d of %d concentration files show particles with an invalid position in the south-west "
                       "corner cell, first %s; the cell takes the mean of its neighbours in every file",
                       _LOG_TAG, len(lost), figures["concentration_files"], lost[:3])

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
    shutil.rmtree(directory, ignore_errors=True)
    return {"concentration": concentration, "receptor": receptor, "receptor_error": receptor_error,
            "error_problem": error_problem, "figures": figures}


def _save_chunk(path: str, result: dict) -> None:
    part = _part_path(path)
    with open(part, "wb") as handle:
        np.savez_compressed(
            handle, concentration=result["concentration"], receptor=result["receptor"],
            receptor_error=result["receptor_error"],
            meta=np.array(json.dumps({key: result[key] for key in ("error_problem", "records", "figures")})))
    os.replace(part, path)


def _chunk_records(path: str) -> list:
    """The flow-field records of a checkpoint, without loading its arrays."""
    with np.load(path, allow_pickle=False) as data:
        return json.loads(str(data["meta"]))["records"]


def _checkpoint_fits_store(catalogue: Catalogue, options: Options, path: str) -> bool:
    """False when the store holds another flow field than the one the checkpoint was computed on.

    Two computations of one field differ slightly, and that difference must not enter a comparison of two emission
    inputs. A field that is no longer in the store says nothing against the checkpoint.
    """
    for record in _chunk_records(path) if catalogue.buildings else []:
        stored = _stored_field(catalogue, options, record["situation"])
        if stored is not None and stored["sha256"] != record["sha256"]:
            logger.warning("%s %s was computed on another flow field of situation %d than the stored one: computed again",
                           _LOG_TAG, os.path.basename(path), record["situation"])
            return False
    return True


def _load_chunk(path: str) -> dict:
    with np.load(path, allow_pickle=False) as data:
        return {"concentration": data["concentration"], "receptor": data["receptor"],
                "receptor_error": data["receptor_error"], **json.loads(str(data["meta"]))}


def run_catalogue(catalogue: Catalogue, options: Options) -> dict:
    """All situations in chunks, resumed from the checkpoints of an earlier run with the same fingerprint.

    Returns ``concentration`` ``[group, row, column]`` (weighted sum), ``receptor`` and ``receptor_error``
    ``[group, receptor]``, ``records`` (one per situation), ``figures`` (per chunk), the chunk counts, the hour
    share of flow fields that did not converge and the reasons why a statistical error was not available. ``receptor_error`` is the mean of GRAL's per-chunk
    estimates weighted with each chunk's share of the concentration (ASSUMPTION: as if the errors of the
    chunks did not cancel, so it rather overstates the error of the sum).
    """
    situations = list(range(1, len(catalogue.meteo_lines) + 1))
    if catalogue.weights.shape != (len(situations), len(catalogue.sources.groups)):
        raise ValueError(f"{_LOG_TAG} weights {catalogue.weights.shape} do not fit {len(situations)} situations "
                         f"and {len(catalogue.sources.groups)} groups")
    if catalogue.hour_shares.shape != (len(situations),) or not np.isclose(catalogue.hour_shares.sum(), 1.0):
        raise ValueError(f"{_LOG_TAG} hour_shares must hold one share per situation and add up to 1")
    # Known before anything runs, so a particle number that is too small does not cost the flow pass.
    require_particle_raise(catalogue.sources.particle_raise_share(catalogue.settings),
                           options.maximum_particle_raise_share)
    run_directory = os.path.join(options.store, "runs", run_fingerprint(catalogue))
    os.makedirs(run_directory, exist_ok=True)
    total = np.zeros((len(catalogue.sources.groups),)
                     + catalogue.domain.shape(catalogue.domain.concentration_cell))
    receptor = np.zeros((len(catalogue.sources.groups), len(catalogue.receptors)))
    error_weighted = np.zeros_like(receptor)
    error_known = np.ones(receptor.shape, dtype=bool)
    figures, problems, resumed, computed = [], [], 0, 0
    size = options.situations_per_chunk
    chunks = [(situations[start:start + size], os.path.join(
        run_directory, f"chunk_{start + 1}_{min(start + size, len(situations))}.npz"))
        for start in range(0, len(situations), size)]
    # A finished chunk needs no flow field any more, so fields deleted from the store are not computed for it.
    finished = {path for _, path in chunks if os.path.exists(path) and _checkpoint_fits_store(catalogue, options, path)}
    records = [record for _, path in chunks if path in finished for record in _chunk_records(path)]
    records += flow_fields(catalogue, options, [s for chunk, path in chunks if path not in finished for s in chunk])
    records.sort(key=lambda record: record["situation"])
    if finished and options.keep_situation_fields:
        logger.warning("%s %d chunks come from checkpoints: their situation fields are only there when the run that "
                       "computed them kept them; delete %s to compute them again", _LOG_TAG, len(finished),
                       run_directory)
    unconverged_share = require_convergence(catalogue, records, options.maximum_unconverged_hour_share)
    for chunk, path in chunks:
        if path in finished:
            result = _load_chunk(path)
            require_particle_raise(result["figures"]["particle_raise_share"], options.maximum_particle_raise_share)
            resumed += 1
        else:
            started = time.monotonic()
            chunk_records = [records[s - 1] for s in chunk]
            result = run_chunk(catalogue, options, chunk_records, run_directory)
            result["records"] = chunk_records
            _save_chunk(path, result)
            computed += 1
            logger.info("%s situations %d..%d of %d computed in %.0f s", _LOG_TAG, chunk[0], chunk[-1],
                        len(situations), time.monotonic() - started)
        total += result["concentration"]
        receptor += result["receptor"]
        contributes = result["receptor"] > 0
        error_known &= ~contributes | np.isfinite(result["receptor_error"])
        error_weighted += np.where(contributes, result["receptor"] * result["receptor_error"], 0.0)
        figures.append(result["figures"])
        if result["error_problem"]:
            problems.append(result["error_problem"])
    with np.errstate(invalid="ignore", divide="ignore"):
        error = np.where(error_known & (receptor > 0), error_weighted / receptor, np.nan)
    return {"concentration": total, "receptor": receptor, "receptor_error": error, "records": records,
            "figures": figures, "chunks_computed": computed, "chunks_resumed": resumed,
            "unconverged_hour_share": unconverged_share, "receptor_error_problems": problems,
            "run_directory": run_directory}
