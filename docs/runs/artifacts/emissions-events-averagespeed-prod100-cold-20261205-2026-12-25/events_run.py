"""Emission events per vehicle, link and time of a 100 % archive (issue #760, ADR-0297 P0).

usage: events_run.py <method> [precheck]
Runs data.hbefa -> emissions.inputs -> a pre-check of the tool's own road types -> emissions.vehicle_link_events
through a minimal context (synpp would rebuild the pipeline jar); every setting is the stage's default except the
archive, its sampling rate, Java and the tables. The archive is only read.
"""
import gzip, json, logging, os, sys, time, traceback
from collections import Counter
from pathlib import Path

HOME = Path.home()
WORK = HOME / "felix_emissions" / "events_prod100"
sys.path.insert(0, str(WORK / "code"))
from braunschweig.data import hbefa as hbefa_stage
from braunschweig.emissions import inputs as inputs_stage, road_types, table_keys, view, vehicle_link_events as events_stage

RUN_DIR = HOME / "prod100_cold_20261205/eqasim-bs/eqasim-data/output_bs_100pct_allfeat_popsim"
TABLES = WORK / "tables"
STAGES = {"braunschweig.data.hbefa": hbefa_stage, "braunschweig.emissions.inputs": inputs_stage,
          "braunschweig.emissions.vehicle_link_events": events_stage}


class Recording:
    def __init__(self): self.declared = {}
    def config(self, key, *default, **kwargs):
        self.declared.setdefault(key, default)
        return default[0] if default else None
    def stage(self, name, *args, **kwargs): return None


class Context:
    def __init__(self, root, overrides):
        self.root, self.values = root, {}
        for stage in STAGES.values():
            recording = Recording(); stage.configure(recording)
            self.values.update({k: d[0] for k, d in recording.declared.items() if d})
        self.defaults = dict(self.values); self.values.update(overrides)
        self.results = {"matsim.runtime.eqasim": "braunschweig_100pct_allfeat_popsim_run.jar", "matsim.runtime.java": None}
        self.current = None
    def config(self, key): return self.values[key]
    def stage(self, name): return self.results[name]
    def path(self, name=None):
        name = name or self.current
        if name == "matsim.runtime.eqasim": return str(RUN_DIR)
        folder = self.root / name; folder.mkdir(parents=True, exist_ok=True)
        return str(folder)
    def run(self, name):
        self.current = name; started = time.monotonic()
        self.results[name] = STAGES[name].execute(self)
        return time.monotonic() - started


def tool_road_types(network, modes):
    """Metres per road type under the tool's own rule (RunComputeEmissionsEvents pre-rule, SafeOsmHbefaMapping)."""
    lengths, unknown, ramps = Counter(), Counter(), 0.0
    with gzip.open(network, "rt", encoding="utf-8") as reader:
        for inside, block in view._blocks(reader, "<link ", "</link>"):
            if not inside: continue
            link = view._link_record(block)
            if not modes.intersection(link.modes.split(",")): continue
            osm = (link.attributes.get(road_types.OSM_HIGHWAY_ATTRIBUTE) or "").strip() or "unclassified"
            if "_link" in osm:
                osm = "unclassified"; ramps += link.length_meters
            osm = "living" if osm == "living_street" else osm
            allowed = link.attributes.get(road_types.ALLOWED_SPEED_ATTRIBUTE)
            # Freespeed and allowed speed: which one the tool uses decides the type, so both must be covered.
            for speed in {link.freespeed_meters_per_second, float(allowed) if allowed else link.freespeed_meters_per_second}:
                try:
                    road_type, _ = road_types.osm_hbefa_road_type(osm, speed)
                except road_types.UnmappedRoadClass:
                    road_type = "URB/Access/30"; unknown[osm] += 1
                lengths[road_type] += link.length_meters
    return lengths, {"ramp_metres": ramps, "unknown_classes": dict(unknown)}


def main():
    method, precheck_only = sys.argv[1], "precheck" in sys.argv[2:]
    work = WORK / method; (work / "stages").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(work / "stages.log"), logging.StreamHandler(sys.stdout)])
    names = {"cold_average": "EFA_ColdStart_vehcat", "warm_average": "EFA_HOT_vehcat",
             "cold_detailed": "EFA_ColdStart_subsegm", "warm_detailed": "EFA_HOT_subsegm"}
    overrides = {"output_path": str(RUN_DIR), "sampling_rate": 1.0, "java_binary": str(HOME / "tools/jdk-25.0.3+9/bin/java"),
                 "java_memory": "32G", inputs_stage.KEY_COMPUTATION_METHOD: method,
                 **{hbefa_stage.KEY_TABLE_PATHS[k]: str(TABLES / f"{n}_hbefa51_2024_{k.split('_')[1]}.csv") for k, n in names.items()}}
    context = Context(work / "stages", overrides)
    result = {"archive": str(RUN_DIR), "overrides": overrides, "seconds": {},
              "defaults_used": {k: v for k, v in context.defaults.items() if k not in overrides}}
    try:
        for name in list(STAGES)[:2]:
            result["seconds"][name] = context.run(name)
        inputs = context.results["braunschweig.emissions.inputs"]
        view_dir = Path(context.path("braunschweig.emissions.inputs")) / inputs["view_path"]
        settings = inputs["settings"]
        lengths, notes = tool_road_types(view_dir / "output_network.xml.gz", frozenset(settings["emitting_network_modes"]))
        types = view._rewrite_vehicle_types(view_dir / "output_vehicles.xml.gz", work / "types_discard.xml.gz") if False else None
        # The resolutions are rebuilt from the ARCHIVE's types, exactly as the view did.
        archive = Path(inputs["archive"])
        resolutions = []
        for file in ("output_vehicles.xml.gz", "output_transitVehicles.xml.gz"):
            resolutions += view._rewrite_vehicle_types(archive / file, work / "discard.xml.gz")
        (work / "discard.xml.gz").unlink()
        lookups = table_keys.precheck_lookups(resolutions, lengths, context.results["braunschweig.data.hbefa"]["keys"],
                                              settings["lookup_behavior"], settings["computation_method"])
        result["tool_road_types"] = {"kilometres": {k: round(v / 1000, 1) for k, v in sorted(lengths.items())}, **notes}
        (work / "tool_lookups.json").write_text(json.dumps(lookups, indent=1, default=str))
        table_keys.check_precheck(lookups, settings["max_detailed_fallback_type_share"])
        logging.info("tool road types covered: %d types, notes %s", len(lengths), notes)
        if not precheck_only:
            result["seconds"]["events"] = context.run("braunschweig.emissions.vehicle_link_events")
    except Exception:
        result["failed"] = traceback.format_exc()[-6000:]
    (work / "run_result.json").write_text(json.dumps(result, indent=2, sort_keys=True, default=str))
    print("FAILED\n" + result["failed"] if "failed" in result else "OK", flush=True)


main()
