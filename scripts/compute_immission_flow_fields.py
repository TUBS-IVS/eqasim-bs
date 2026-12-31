"""Compute the GRAL flow fields of the immission chain ahead of any emission, several at a time (#760, ADR-0297 P5).

A flow field depends on weather, buildings, grids and flow settings, never on emissions, and one field of the pilot
area takes about an hour. This script fills ``immission_flow_field_store`` with one GRAL process per field; the stage
``braunschweig.immission.dispersion`` finds the fields there under the same fingerprint and computes only what is
missing. It computes and reports no concentration.

``--config`` names the YAML file of the later run (its ``config:`` section, or a flat mapping). Needed keys:
``data_path``, ``immission_gral_path``, ``immission_flow_field_store``; every other key has the default of its stage.

``--work`` is a scratch folder for GRAL projects, input stages, ``flow_fields.jsonl`` (one line per finished or failed
field) and the control files, which are read before every new field:

* ``control/workers``: one number per worker, its CPU threads (written from ``--workers`` at the start). An empty file
  or ``control/stop`` ends the script after the running fields; an unreadable content is reported and ignored;
* ``control/stop``: when it exists, the running fields finish and the script ends.

Below the minimum of free disk or memory no new field starts, and the script waits until there is room or it is stopped.

``--command-prefix`` starts GRAL through other programs. On a shared Linux server, to give way in CPU and memory:
``--command-prefix "choom -n 1000 -- nice -n 19"``.

The exit code is 0 only when every requested field is in the store, also with ``--dry-run``. A field that fails stops nothing but itself,
until three have failed.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
import shlex
import shutil
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import numpy as np
import psutil
import yaml

from braunschweig.immission import buildings, dispersion, gral_run, meteorology

logger = logging.getLogger("compute_immission_flow_fields")

MAXIMUM_FAILURES = 3
#: Polls between the starts of two fields, so that the memory check sees what the previous GRAL has allocated.
POLLS_BETWEEN_STARTS = 4


class InputContext:
    """The part of a synpp context that the two input stages and the catalogue need, without a synpp cache."""

    def __init__(self, values: dict, directory: Path):
        self._values, self._directory, self._stage = dict(values), directory, None

    def config(self, key, *default):
        if default:
            self._values.setdefault(key, default[0])
        return self._values[key]

    def path(self, name=None):
        folder = self._directory / (name or self._stage)
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    def run(self, module):
        self._stage = module.__name__
        module.configure(self)
        return module.execute(self)


def build_catalogue(values: dict, directory: Path) -> tuple:
    """``(catalogue, GRAL command, seconds allowed per field)`` as the dispersion stage builds them, without sources."""
    context = InputContext(values, directory)
    weather, raster = context.run(meteorology), context.run(buildings)
    for key, default in dispersion.DEFAULTS.items():
        context.config(key, default)
    command, digest = dispersion.binary(context)
    catalogue, _, built_cells = dispersion.flow_catalogue(context, digest, weather, raster)
    if not catalogue.buildings:
        raise ValueError("the domain holds no buildings: GRAL then computes no flow field that could be stored")
    logger.info("%d situations, %d built flow cells, %s", len(catalogue.meteo_lines), built_cells, catalogue.settings)
    return catalogue, command, float(context.config(dispersion.KEY_TIMEOUT))


class FlowFieldRun:
    """Workers that take the waiting situations one after the other."""

    def __init__(self, catalogue, options, work: Path, waiting: list, workers: list, minimum_disk_gb: float,
                 minimum_memory_gb: float, poll_seconds: float):
        self.catalogue, self.options, self.work = catalogue, options, work
        self.waiting, self.failed = list(waiting), []
        self.minimum_disk_gb, self.minimum_memory_gb = minimum_disk_gb, minimum_memory_gb
        self.poll_seconds = poll_seconds
        self._lock = threading.Lock()
        self._ended = threading.Event()
        self._last_wanted, self._last_start = list(workers), -float("inf")

    def wanted_threads(self) -> list:
        """CPU threads per wanted worker; empty: end after the running fields."""
        if self._ended.is_set() or (self.work / "control" / "stop").exists() or len(self.failed) >= MAXIMUM_FAILURES:
            return []
        try:
            wanted = [positive_integer(value) for value in (self.work / "control" / "workers").read_text().split()]
        except (OSError, ValueError, argparse.ArgumentTypeError) as error:
            # A typing error must not end a run of days, nor cost a field.
            logger.warning("control/workers is not usable (%s): keeping %s", error, self._last_wanted)
            return self._last_wanted
        self._last_wanted = wanted or self._last_wanted
        return wanted

    def _has_room(self) -> bool:
        try:  # the store and the work folder can lie on two volumes, and GRAL needs room on both
            disk = min(shutil.disk_usage(path).free for path in (self.options.store, self.work)) / 1e9
        except OSError as error:
            logger.warning("no new field starts: the store or the work folder is not readable (%s)", error)
            return False
        memory = psutil.virtual_memory().available / 1e9
        if disk >= self.minimum_disk_gb and memory >= self.minimum_memory_gb:
            return True
        logger.warning("no new field starts: %.0f GB disk (needs %.0f), %.1f GB memory (needs %.1f)", disk,
                       self.minimum_disk_gb, memory, self.minimum_memory_gb)
        return False

    def _compute(self, index: int, threads: int, situation: int) -> None:
        started = time.monotonic()
        try:
            settings = dataclasses.replace(self.catalogue.settings, threads=threads)  # not part of the fingerprint
            options = dataclasses.replace(self.options, work_directory=str(self.work / f"worker_{index}"))
            record = gral_run.flow_fields(dataclasses.replace(self.catalogue, settings=settings), options, [situation])[0]
        except Exception as error:  # noqa: BLE001 - listed and counted; the other fields are independent of this one
            logger.exception("situation %d failed", situation)
            record = {"situation": situation, "flow_field": "failed", "error": str(error)[:500]}
        record = {**record, "threads": threads, "seconds": round(time.monotonic() - started),
                  "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "hour_share": float(self.catalogue.hour_shares[situation - 1])}
        with self._lock:
            if record["flow_field"] == "failed":
                self.failed.append(situation)
            with open(self.work / "flow_fields.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        logger.info("finished %s, %d waiting", record, len(self.waiting))

    def _take(self) -> int | None:
        """The next situation, or None while there is no room, the last start is too recent or nothing waits."""
        with self._lock:
            recent = time.monotonic() - self._last_start < POLLS_BETWEEN_STARTS * self.poll_seconds
            if not self.waiting or recent or not self._has_room():
                return None
            self._last_start = time.monotonic()
            return self.waiting.pop(0)

    def _work(self, index: int) -> None:
        while True:
            wanted = self.wanted_threads()
            if index >= len(wanted) or not self.waiting:
                return
            situation = self._take()
            if situation is None:
                time.sleep(self.poll_seconds)
                continue
            self._compute(index, wanted[index], situation)

    def run(self) -> None:
        """Start and replace workers until nothing waits, or the control file or the failures end the run."""
        workers = {}
        try:
            while True:
                wanted = len(self.wanted_threads())
                for index in range(wanted):
                    if self.waiting and not (index in workers and workers[index].is_alive()):
                        workers[index] = threading.Thread(target=self._work, args=(index,), name=f"worker_{index}")
                        workers[index].start()
                if not any(worker.is_alive() for worker in workers.values()) and not (wanted and self.waiting):
                    return
                time.sleep(self.poll_seconds)
        finally:  # also after Ctrl+C: the running fields finish, no worker takes another one
            self._ended.set()


def positive_integer(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"{text} must be positive")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True, help="YAML configuration of the later run")
    parser.add_argument("--work", type=Path, required=True, help="scratch and control folder")
    parser.add_argument("--workers", type=positive_integer, nargs="+", default=[8], metavar="THREADS",
                        help="CPU threads of each GRAL process; one number per process (default: one with 8)")
    parser.add_argument("--situations", type=positive_integer, nargs="+",
                        help="only these situation numbers (default: all, the most frequent weather first)")
    parser.add_argument("--command-prefix", default="", help="programs that start GRAL, for example 'nice -n 19'")
    parser.add_argument("--minimum-disk-gb", type=float, default=60.0, help="free disk in the store and the work folder below which no field starts")
    parser.add_argument("--minimum-memory-gb", type=float, default=9.0, help="free memory below which no field starts")
    parser.add_argument("--poll-seconds", type=float, default=15.0, help="how often the control files are read")
    parser.add_argument("--dry-run", action="store_true", help="only count the stored and the missing fields")
    arguments = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(threadName)s %(message)s")

    values = yaml.safe_load(arguments.config.read_text(encoding="utf-8"))
    values = values.get("config", values)
    store = values.get(dispersion.KEY_STORE)
    if not store:
        parser.error(f"{arguments.config} does not set {dispersion.KEY_STORE}")
    work = arguments.work.resolve()
    (work / "control").mkdir(parents=True, exist_ok=True)
    os.makedirs(store, exist_ok=True)

    catalogue, command, timeout = build_catalogue(values, work / "stages")
    options = gral_run.Options(command=shlex.split(arguments.command_prefix) + command, store=os.path.abspath(store),
                               work_directory=str(work), situation_timeout_seconds=timeout)
    order = [int(s) + 1 for s in np.argsort(-catalogue.hour_shares, kind="stable")]
    if arguments.situations:
        unknown = sorted(set(arguments.situations) - set(order))
        if unknown:
            parser.error(f"--situations {unknown}: the catalogue holds 1 to {len(order)}")
        order = [s for s in order if s in set(arguments.situations)]
    missing = gral_run.missing_flow_fields(catalogue, options, order)
    logger.info("%d fields requested, %d stored, %d to compute", len(order), len(order) - len(missing), len(missing))
    if arguments.dry_run:
        return 1 if missing else 0

    (work / "control" / "workers").write_text(" ".join(map(str, arguments.workers)) + "\n")
    run = FlowFieldRun(catalogue, options, work, missing, arguments.workers, arguments.minimum_disk_gb,
                       arguments.minimum_memory_gb, arguments.poll_seconds)
    run.run()
    missing = gral_run.missing_flow_fields(catalogue, options, order)
    logger.log(logging.WARNING if missing else logging.INFO, "end: %d of %d requested fields stored, failed: %s",
               len(order) - len(missing), len(order), run.failed)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
