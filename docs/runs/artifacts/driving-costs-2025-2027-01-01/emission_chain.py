"""Try the four emission stages once on a run with shared cars and costs per car (issue #930). A wiring test, no result.

Outcome of 1 January 2027: the tool stops, see the run manifest driving-costs-2025-2027-01-01. Its cause is the network of today's
default configuration, not the cars.

Usage: python emission_chain.py CODE OUTPUT_FOLDER RUN_JAR SAMPLE_TABLES WORK_FOLDER JAVA

The licensed HBEFA tables are not kept on the server, so this uses the MATSim SAMPLE tables, whose values are altered on
purpose: no emission figure is printed or may be quoted. Context, settings and the two changes the sample tables need (the
refusal of the tables switched off, every link on the fallback road type) are those of ``chain_wiring_driver.py`` of the
manifest emissions-wiring-1pct-2026-11-26, which is imported.
"""
import json
import re
import sys
from pathlib import Path

code, output, jar, tables, work, java = (Path(a) for a in sys.argv[1:])
sys.path[:0] = [str(code), str(code / "docs/runs/artifacts/emissions-wiring-1pct-2026-11-26")]
# Loaded before the driver, which puts an older copy of the code first on the path.
from braunschweig.data import hbefa  # noqa: E402
from braunschweig.emissions import events, hbefa_tables, inputs, road_types, summary as summary_stage  # noqa: E402,F401
from matsim.runtime import java as java_runtime  # noqa: E402,F401
import chain_wiring_driver as driver  # noqa: E402

if not Path(driver.inputs_stage.__file__).resolve().is_relative_to(code.resolve()):
    raise RuntimeError(f"the stages come from {driver.inputs_stage.__file__}, not from {code}")
driver.OUTPUT_PATH, driver.RUN_JAR_NAME, driver.SAMPLE_TABLES, driver.JAVA_BINARY = output, jar.name, tables, java
driver.hbefa_tables.SAMPLE_NAME_PREFIX = "\x00never-a-file-name-prefix"
driver.hbefa_tables.SAMPLE_TABLE_SHA256 = frozenset()
driver.road_types._load_classes = lambda: {}
config = driver.base_config()
config[driver.inputs_stage.KEY_MAX_ROAD_TYPE_FALLBACK] = 1.0
context = driver.Context(work, config)
seconds = {}
for name in driver.STAGES:
    if name == "braunschweig.emissions.events":
        # The config of a run with OSM lanes and time-dependent network changes names two files that the view of the inputs stage
        # does not hold, and the tool stops. With both switched off in the config of the view it stops later, at a speed above the
        # free speed of the unchanged network.
        config_file = work / "braunschweig.emissions.inputs" / "view" / "output_config.xml"
        text = config_file.read_text("utf-8")
        for setting in ("timeVariantNetwork", "useLanes"):
            text, count = re.subn(rf'(name="{setting}" value=)"true"', r'\1"false"', text)
            if count != 1:
                raise RuntimeError(f"the config of the view switches on {setting} {count} times, expected once")
        text, count = re.subn(r'(name="laneDefinitionsFile" value=)"[^"]+"', r'\1"null"', text)
        if count != 1:
            raise RuntimeError("the config of the view names no file with lanes")
        config_file.write_text(text, "utf-8")
    seconds[name] = round(context.run(name), 1)
summary = context.results["braunschweig.emissions.summary"]["summary"]
report = json.loads((work / "braunschweig.emissions.inputs" / driver.inputs_stage.REPORT_FILE_NAME).read_text())
print(json.dumps({
    "seconds": seconds, "lookups": driver.lookup_counts(report),
    "vehicle_km_sample": {name: group["vehicle_km_sample"] for name, group in summary["groups"].items()},
    "unknown_vehicle_link_entries": summary["unknown_vehicle_link_entries"],
    "types_driving_without_emissions": len(summary["types_driving_without_emissions"]),
}, indent=1, sort_keys=True))
