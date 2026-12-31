"""Run braunschweig.immission.sources on the real emissions of the 100 % archive (#760, ADR-0297 P2 and P3).

usage: sources_run.py <method> <stage folder with braunschweig.emissions.vehicle_link_events> check | run
``check`` does everything up to the reading of the emission events (archive, links in the domain, cordon
departures, tool file against corrected file) and stops there. Inputs are only read; every setting is the
stage's default. Results of the upstream stages are rebuilt from the reports they wrote.
"""
import json
import logging
import os
import pickle
import sys
import time
import traceback
from pathlib import Path

HOME = Path.home()
FE = HOME / "felix_emissions"
sys.path.insert(0, os.environ.get("IMMISSION_CODE", str(FE / "gral" / "code")))
from braunschweig.immission import hourly_link_emissions, sources

METHOD, EVENT_STAGES, MODE = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
FIRST = FE / "run_prod100_cold_hbefa51_v2" / METHOD
OUT = FE / "gral" / "sources" / METHOD
FILTERED = FE / "gral" / "filtered" / f"{METHOD}.xml.gz"
PATHS = {sources.SUMMARY_STAGE: FIRST / "stages_cordon" / sources.SUMMARY_STAGE,
         sources.EVENTS_STAGE: FIRST / "stages" / sources.EVENTS_STAGE,
         sources.INPUTS_STAGE: FIRST / "stages" / sources.INPUTS_STAGE,
         sources.VEHICLE_EVENTS_STAGE: EVENT_STAGES / sources.VEHICLE_EVENTS_STAGE}


class CheckDone(Exception):
    pass


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Context:
    def __init__(self, results):
        self.values, self.results = {}, results

    def config(self, key, *default):
        if default:
            self.values.setdefault(key, default[0])
        return self.values[key]

    def stage(self, name):
        return self.results[name]

    def path(self, name=None):
        return str(OUT if name is None else PATHS[name])


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(OUT / f"{MODE}.log"), logging.StreamHandler(sys.stdout)])
    started = time.monotonic()
    record = {"method": METHOD, "mode": MODE, "paths": {k: str(v) for k, v in PATHS.items()}}
    try:
        inputs = load(PATHS[sources.INPUTS_STAGE] / "emissions_inputs_report.json")
        tool = load(PATHS[sources.EVENTS_STAGE] / "emissions_events_report.json")
        summary = load(FIRST / "stages_cordon" / "run_result.json")
        assert summary["correction"] is True and summary["method"] == METHOD
        view = load(EVENT_STAGES / sources.INPUTS_STAGE / "emissions_inputs_report.json")
        for key in ("archive", "archive_sample_size", "settings"):
            assert view[key] == inputs[key], f"{key}: {view[key]} against {inputs[key]}"
        assert inputs["settings"]["computation_method"] == METHOD
        tables = {k: {n: r["tables"][k].get("sha256") for n, r in (("first", inputs), ("events", view))}
                  for k in inputs["tables"]}
        assert all(v["first"] and v["first"] == v["events"] for v in tables.values()), tables
        record["tables_sha256"] = {k: v["first"] for k, v in tables.items()}
        if MODE == "run":
            assert Path(f"{FILTERED}.OK").is_file(), f"{FILTERED} is not complete"
            record["filtered_events"] = str(FILTERED)
            report = load(PATHS[sources.VEHICLE_EVENTS_STAGE] / "vehicle_link_events_report.json")
            assert report["archive"] == inputs["archive"] and report["settings"] == inputs["settings"]
        from braunschweig.emissions import events as events_stage
        from braunschweig.emissions import vehicle_link_events
        context = Context({
            sources.SUMMARY_STAGE: {"files": summary["files"]},
            sources.EVENTS_STAGE: {"files": dict(events_stage.REQUIRED_OUTPUTS), "sample_size": tool["sample_size"]},
            sources.INPUTS_STAGE: {"archive": inputs["archive"], "settings": inputs["settings"]},
            # The file follow_filter.sh made: every line the stage uses, so equal sums; the counts of all
            # event lines and emission events in the report then refer to the filtered file.
            sources.VEHICLE_EVENTS_STAGE: {"events_path": str(FILTERED) if MODE == "run"
                                           else vehicle_link_events.EVENTS_OUTPUT_FILE_NAME,
                                           "archive_sample_size": inputs["archive_sample_size"]}})
        declare = context.stage
        context.stage = lambda name: None
        sources.configure(context)
        context.stage = declare
        context.values[sources._summary.KEY_CORDON_CORRECTION] = True
        if MODE == "check":
            def stop(path, link_ids, vehicles):
                corrected = hourly_link_emissions.read_per_link(PATHS[sources.SUMMARY_STAGE] / summary["files"]["per_link"])
                values = corrected.reindex(link_ids).fillna(0.0)
                record["check"] = {"domain_links": len(link_ids), "links_with_nox": int((values > 0).sum()),
                                   "links_negative": int((values < 0).sum()), "cordon_vehicles": len(vehicles),
                                   "whole_length_kg_per_day": float(values.sum() / 1000.0)}
                raise CheckDone
            hourly_link_emissions.read_event_hours = stop
        result = sources.execute(context)
        with open(OUT / "sources.pickle", "wb") as handle:
            pickle.dump(result, handle)
    except CheckDone:
        pass
    except Exception:
        record["failed"] = traceback.format_exc()[-6000:]
    record["seconds"] = time.monotonic() - started
    (OUT / f"{MODE}_result.json").write_text(json.dumps(record, indent=2, sort_keys=True, default=str))
    print(json.dumps(record, indent=2, sort_keys=True, default=str))
    print("SOURCES_FAILED" if "failed" in record else "SOURCES_OK", flush=True)


main()
