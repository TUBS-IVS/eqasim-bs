"""Ask the router the stored questions of a full run at two walking speeds and compare the connection rule (ADR-0318).

    python compare_speeds.py FOLDER JAVA JAR OUT_JSON    (with the repository on PYTHONPATH)

FOLDER holds the last router batch of each stage (<name>.csv), network.xml.gz, schedule.xml.gz, cut_schedule.xml.gz and
transit_vehicles.xml.gz. The batch of the outside tours is a random sample of SAMPLE tasks. Simplified against the stages: every
stop of the schedule counts as inside, and a day is judged at its asked departure only, not at the shifted ones.
"""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

from braunschweig.data.transit import connections, schedule
from braunschweig.matsim.scenario import day_end_margin
from braunschweig.matsim.simulation import plan_check
from braunschweig.popsim.plan_validation import MAX_PLAN_TIME_SECONDS

SAMPLE, SEED, SPEEDS = 15000, 1234, (1.2, 1.25)
LATEST_S = MAX_PLAN_TIME_SECONDS - day_end_margin.DEFAULT_LAST_ARRIVAL_MARGIN_S
folder, java, jar, out = Path(sys.argv[1]), *sys.argv[2:5]
result = {"speeds_m_s": SPEEDS, "sample_outside": SAMPLE, "seed": SEED, "batches": {}}
for name, timetable in (("portal", "cut_schedule"), ("workers", "schedule"), ("students", "schedule"), ("outside", "schedule")):
    tasks = pd.read_csv(folder / f"{name}.csv", dtype={"identifier": str})
    if len(tasks) > SAMPLE:
        tasks = tasks.sample(SAMPLE, random_state=SEED)
    tasks.to_csv(folder / f"{name}_asked.csv", index=False)
    stops = set(schedule.read_schedule(str(folder / f"{timetable}.xml.gz")).stops)
    masks, minutes = {}, {}
    for speed in SPEEDS:
        stem = folder / f"{name}_{speed}"
        config = connections.write_router_config(f"{stem}.xml", network_path=str(folder / "network.xml.gz"),
                                                 schedule_path=str(folder / f"{timetable}.xml.gz"),
                                                 vehicles_path=str(folder / "transit_vehicles.xml.gz"), walk=(speed, 1.3))
        with open(f"{stem}.log", "w") as log:
            subprocess.run([java, "-Xmx7G", "-Dmatsim.useLocalDtds=true", "-cp", jar, connections.ROUTER_CLASS, "--config-path", config,
                            "--input-path", str(folder / f"{name}_asked.csv"), "--output-trips-path", f"{stem}_trips.csv",
                            "--output-legs-path", f"{stem}_legs.csv", "--threads", "6"], check=True, stdout=log, stderr=log)
        trips = pd.read_csv(f"{stem}_trips.csv", dtype={"identifier": str})
        legs = pd.read_csv(f"{stem}_legs.csv", dtype={"identifier": str, "access_stop_id": str, "egress_stop_id": str},
                           keep_default_na=False, na_values=[])
        masks[speed] = connections.connection_mask(trips, legs, inside_stop_ids=stops, task_ids=tasks["identifier"],
                                                   walk_max_m=float(plan_check.DEFAULT_WALK_MAX_DISTANCE_M),
                                                   latest_arrival_s=LATEST_S, label=name)
    slow, fast = (masks[speed] for speed in SPEEDS)
    result["batches"][name] = {"tasks": len(tasks), "connected_at_1.2": int(slow.sum()), "connected_at_1.25": int(fast.sum()),
                               "only_at_1.25": int((fast & ~slow).sum()), "only_at_1.2": int((slow & ~fast).sum())}
    print(name, result["batches"][name], flush=True)
with open(out, "w", newline="\n") as handle:
    json.dump(result, handle, indent=1)
    handle.write("\n")
