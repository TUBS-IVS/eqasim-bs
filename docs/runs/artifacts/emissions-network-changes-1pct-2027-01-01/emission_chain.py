"""Run the four emission stages on a run with speed changes, turn lanes and shared cars. A wiring test, no result.

Usage: python emission_chain.py CODE OUTPUT_FOLDER RUN_JAR SAMPLE_TABLES WORK_FOLDER JAVA [METHOD]

The licensed HBEFA tables are not used: these are the MATSim SAMPLE tables, whose values are altered on purpose, so
no emission figure is printed or may be quoted. Context, settings and the two changes the sample tables need (the
refusal of the tables switched off, every link on the fallback road type) are those of ``chain_wiring_driver.py`` of
the manifest emissions-wiring-1pct-2026-11-26, which is imported. The view is used exactly as the stage writes it.
"""
import json
import logging
import sys
from pathlib import Path

code, output, jar, tables, work, java = (Path(a) for a in sys.argv[1:7])
sys.path[:0] = [str(code), str(code / "docs/runs/artifacts/emissions-wiring-1pct-2026-11-26")]
# Loaded before the driver, which puts an older copy of the code first on the path.
from braunschweig.data import hbefa  # noqa: E402
from braunschweig.emissions import events, hbefa_tables, inputs, road_types, summary as summary_stage  # noqa: E402,F401
from matsim.runtime import java as java_runtime  # noqa: E402,F401
import chain_wiring_driver as driver  # noqa: E402

if not Path(driver.inputs_stage.__file__).resolve().is_relative_to(code.resolve()):
    raise RuntimeError(f"the stages come from {driver.inputs_stage.__file__}, not from {code}")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
driver.OUTPUT_PATH, driver.RUN_JAR_NAME, driver.SAMPLE_TABLES, driver.JAVA_BINARY = output, jar.name, tables, java
driver.hbefa_tables.SAMPLE_NAME_PREFIX = "\x00never-a-file-name-prefix"
driver.hbefa_tables.SAMPLE_TABLE_SHA256 = frozenset()
driver.road_types._load_classes = lambda: {}
config = driver.base_config()
config[driver.inputs_stage.KEY_MAX_ROAD_TYPE_FALLBACK] = 1.0
if len(sys.argv) > 7:
    config[driver.inputs_stage.KEY_COMPUTATION_METHOD] = sys.argv[7]
context = driver.Context(work, config)
seconds = {name: round(context.run(name), 1) for name in driver.STAGES}
summary = context.results["braunschweig.emissions.summary"]["summary"]
report = json.loads((work / "braunschweig.emissions.inputs" / driver.inputs_stage.REPORT_FILE_NAME).read_text("utf-8"))
events_report = json.loads((work / "braunschweig.emissions.events" / events.REPORT_FILE_NAME).read_text("utf-8"))
print(json.dumps({
    "computation_method": report["settings"]["computation_method"],
    "seconds": seconds, "lookups": driver.lookup_counts(report), "run_speeds": report["run_speeds"],
    "events_in_the_view": report["view"]["events"], "twin_links_folded": events_report["twin_links_folded"],
    "vehicle_km_sample": {name: group["vehicle_km_sample"] for name, group in summary["groups"].items()},
    "unknown_vehicle_link_entries": summary["unknown_vehicle_link_entries"],
    "types_driving_without_emissions": len(summary["types_driving_without_emissions"]),
}, indent=1, sort_keys=True))
