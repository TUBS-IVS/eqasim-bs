"""First run of the post-run emissions chain with the licensed HBEFA 5.1 tables (issue #688).

Runs braunschweig.data.hbefa -> braunschweig.emissions.inputs -> braunschweig.emissions.events ->
braunschweig.emissions.summary on the 100 % archive prod100_cold_20261205, with the stage code of
branch feature/i688-emissions-first-run (tree ~/felix_emissions/first_run_code, v2). Nothing is patched: every setting is the
stage's own default except the archive, its sampling rate, the Java binary and memory and the four
table paths. The stages are called through a minimal context (as in chain_wiring_driver.py)
because synpp would rebuild the pipeline jar for matsim.runtime.eqasim; the archive's own run jar
is passed instead and the events stage checks it against the road-type proof.

Writes only below WORK. The archive is read, never written. The licensed tables lie in
WORK/tables and are deleted after the run.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import traceback
from pathlib import Path

HOME = Path.home()
REPO = HOME / "felix_emissions" / "first_run_code"
sys.path.insert(0, str(REPO))

from braunschweig.data import hbefa as hbefa_stage  # noqa: E402
from braunschweig.emissions import events as events_stage  # noqa: E402
from braunschweig.emissions import inputs as inputs_stage  # noqa: E402
from braunschweig.emissions import summary as summary_stage  # noqa: E402

RUN_DIR = HOME / "prod100_cold_20261205" / "eqasim-bs" / "eqasim-data" / "output_bs_100pct_allfeat_popsim"
RUN_JAR_NAME = "braunschweig_100pct_allfeat_popsim_run.jar"
WORK = HOME / "felix_emissions" / "run_prod100_cold_hbefa51_v2"
TABLES = WORK / (sys.argv[2] if len(sys.argv) > 2 else "tables")
JAVA_BINARY = HOME / "tools" / "jdk-25.0.3+9" / "bin" / "java"

STAGES = {
    "braunschweig.data.hbefa": hbefa_stage,
    "braunschweig.emissions.inputs": inputs_stage,
    "braunschweig.emissions.events": events_stage,
    "braunschweig.emissions.summary": summary_stage,
}


class _Recording:
    def __init__(self):
        self.declared = {}

    def config(self, key, *default, **kwargs):
        self.declared.setdefault(key, default)
        return default[0] if default else None

    def stage(self, name, *args, **kwargs):
        return None


class Context:
    def __init__(self, root: Path, overrides: dict):
        self.root = root
        self.values = {}
        for stage in STAGES.values():
            recording = _Recording()
            stage.configure(recording)
            self.values.update({key: default[0] for key, default in recording.declared.items() if default})
        self.defaults = dict(self.values)
        self.values.update(overrides)
        self.results = {"matsim.runtime.eqasim": RUN_JAR_NAME, "matsim.runtime.java": None}
        self.current = None

    def config(self, key):
        return self.values[key]

    def stage(self, name):
        return self.results[name]

    def path(self, name=None):
        name = name or self.current
        if name == "matsim.runtime.eqasim":
            return str(RUN_DIR)
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    def run(self, name):
        self.current = name
        started = time.monotonic()
        self.results[name] = STAGES[name].execute(self)
        return time.monotonic() - started


def main() -> None:
    # The computation method has no default (ADR-0209 D8, owner decision open): named per run.
    method = sys.argv[1]
    # v2 (2026-12-18): argv[2] = tables folder below WORK; PRECHECK_ONLY=1 runs data.hbefa + inputs only,
    # into <method>_precheck_<tables>.
    precheck_only = os.environ.get("PRECHECK_ONLY") == "1"
    work = WORK / (f"{method}_precheck_{TABLES.name}" if precheck_only else method)
    stages_root = work / "stages"
    stages_root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(work / "stages.log", encoding="utf-8"),
                                  logging.StreamHandler(sys.stdout)])
    overrides = {
        "output_path": str(RUN_DIR),
        "sampling_rate": 1.0,
        "java_binary": str(JAVA_BINARY),
        "java_memory": "40G",
        inputs_stage.KEY_COMPUTATION_METHOD: method,
        hbefa_stage.KEY_TABLE_PATHS["cold_average"]: str(TABLES / "EFA_ColdStart_vehcat_hbefa51_2024_average.csv"),
        hbefa_stage.KEY_TABLE_PATHS["warm_average"]: str(TABLES / "EFA_HOT_vehcat_hbefa51_2024_average.csv"),
        hbefa_stage.KEY_TABLE_PATHS["cold_detailed"]: str(TABLES / "EFA_ColdStart_subsegm_hbefa51_2024_detailed.csv"),
        hbefa_stage.KEY_TABLE_PATHS["warm_detailed"]: str(TABLES / "EFA_HOT_subsegm_hbefa51_2024_detailed.csv"),
    }
    context = Context(stages_root, overrides)
    result = {"archive": str(RUN_DIR), "overrides": overrides,
              "defaults_used": {k: v for k, v in context.defaults.items() if k not in overrides}, "seconds": {}}
    try:
        for name in (list(STAGES)[:2] if precheck_only else STAGES):
            logging.info("=== %s", name)
            result["seconds"][name] = context.run(name)
    except Exception:  # noqa: BLE001 - the driver records where the chain stopped
        result["failed"] = traceback.format_exc()[-4000:]
    (work / "run_result.json").write_text(json.dumps(result, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print("RUN_RESULT_BEGIN")
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    print("RUN_RESULT_END")


if __name__ == "__main__":
    main()
