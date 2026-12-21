"""Rerun braunschweig.emissions.summary with the cordon cold-start correction on the v2 outputs (#688, ADR-0209 B9).

The inputs and events stages of the first real run (real_run_driver.py, v2) are NOT rerun: their results are
rebuilt from the reports they wrote (emissions_inputs_report.json, emissions_events_report.json) and their stage
directories are read as they are. The summary writes into <WORK>/<method>/stages_cordon/ so the uncorrected
summary of the first run stays untouched. Stage code: ~/felix_emissions/first_run_code (this branch).

Usage: cordon_summary_driver.py <method> [OFF]   (OFF: correction off, to prove byte-identity with the old summary)
"""
from __future__ import annotations

import json
import logging
import sys
import time
import traceback
from pathlib import Path

HOME = Path.home()
REPO = HOME / "felix_emissions" / "first_run_code"
sys.path.insert(0, str(REPO))

from braunschweig.emissions import events as events_stage  # noqa: E402
from braunschweig.emissions import inputs as inputs_stage  # noqa: E402
from braunschweig.emissions import summary as summary_stage  # noqa: E402

WORK = HOME / "felix_emissions" / "run_prod100_cold_hbefa51_v2"


class _Recording:
    def __init__(self):
        self.declared = {}

    def config(self, key, *default, **kwargs):
        self.declared.setdefault(key, default)
        return default[0] if default else None

    def stage(self, name, *args, **kwargs):
        return None


class Context:
    def __init__(self, stages_root: Path, out_root: Path, results: dict, overrides: dict):
        recording = _Recording()
        summary_stage.configure(recording)
        self.values = {key: default[0] for key, default in recording.declared.items() if default}
        self.values.update(overrides)
        self.stages_root, self.out_root, self.results = stages_root, out_root, results

    def config(self, key):
        return self.values[key]

    def stage(self, name):
        return self.results[name]

    def path(self, name=None):
        folder = self.out_root / summary_stage.__name__ if name is None else self.stages_root / name
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)


def main() -> None:
    method = sys.argv[1]
    off = len(sys.argv) > 2 and sys.argv[2] == "OFF"
    stages = WORK / method / "stages"
    out_root = WORK / method / ("stages_cordon_off" if off else "stages_cordon")
    out_root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(out_root / "summary.log", encoding="utf-8"),
                                  logging.StreamHandler(sys.stdout)])
    inputs_report = json.loads((stages / inputs_stage.__name__ / inputs_stage.REPORT_FILE_NAME).read_text())
    events_report = json.loads((stages / events_stage.__name__ / events_stage.REPORT_FILE_NAME).read_text())
    results = {
        inputs_stage.__name__: {
            "view_path": inputs_stage.VIEW_DIR_NAME, "report_path": inputs_stage.REPORT_FILE_NAME,
            "archive": inputs_report["archive"], "archive_sample_size": inputs_report["archive_sample_size"],
            "lookups": inputs_report["lookups"], "settings": inputs_report["settings"],
            "tables": inputs_report["tables"]},
        events_stage.__name__: {
            "files": dict(events_stage.REQUIRED_OUTPUTS), "report_path": events_stage.REPORT_FILE_NAME,
            "sample_size": events_report["sample_size"], "grid_size_meters": events_report["grid_size_meters"]},
    }
    overrides = {summary_stage.KEY_CORDON_CORRECTION: not off}
    context = Context(stages, out_root, results, overrides)
    record = {"method": method, "correction": not off, "overrides": overrides, "code": str(REPO)}
    started = time.monotonic()
    try:
        result = summary_stage.execute(context)
        record["files"] = result["files"]
    except Exception:  # noqa: BLE001 - the driver records where it stopped
        record["failed"] = traceback.format_exc()[-4000:]
    record["seconds"] = time.monotonic() - started
    (out_root / "run_result.json").write_text(json.dumps(record, indent=2, sort_keys=True, default=str))
    print("RUN_RESULT_BEGIN")
    print(json.dumps(record, indent=2, sort_keys=True, default=str))
    print("RUN_RESULT_END")


if __name__ == "__main__":
    main()
