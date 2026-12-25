"""Wall-clock time of every stage that a run computed, from the logs of its launches.

usage: python -I - <log of the first launch> [<log of the next launch> ...]   (npz on standard output)

Pipeline lines carry only the time of day, MATSim lines carry the date as well. A pipeline line therefore belongs to the day
that puts it closest to the line before it; the dates of the MATSim lines keep this right during a simulation that is silent
for the pipeline for more than a day. The first date comes from the file name (``..._20261205T193845.log``).
"""

import datetime
import io
import json
import os
import re
import sys

import numpy as np

EVENT = re.compile(r"(Executing stage|Finished running) ([\w.]+?)(?:__[0-9a-f]+)?\.?(?: \.\.\.)?\s*$")
CLOCK = re.compile(r"^(\d\d):(\d\d):(\d\d) ")
DATED = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)")
LAUNCH = re.compile(r"_(\d{8}T\d{6})\.log$")
DAY = datetime.timedelta(days=1)


def durations(lines, launched):
    """Seconds per finished stage; a stage that was started again counts with its last complete execution."""
    now, started, finished = launched, {}, {}
    for line in lines:
        dated, clock = DATED.match(line), CLOCK.match(line)
        if dated:
            now = datetime.datetime.fromisoformat(dated[1])
        elif clock:
            same_day = now.replace(hour=int(clock[1]), minute=int(clock[2]), second=int(clock[3]))
            now = min((same_day - DAY, same_day, same_day + DAY), key=lambda t: abs(t - now))
            event = EVENT.search(line)
            if event and event[1] == "Executing stage":
                started[event[2]] = now
            elif event and event[2] in started:
                finished[event[2]] = (now - started.pop(event[2])).total_seconds()
    return finished


def main(*paths):
    stages = {}
    for path in paths:
        launch = LAUNCH.search(path)
        if not launch:
            raise ValueError(f"The name of {path} does not end with the launch time (_YYYYMMDDTHHMMSS.log)")
        with open(path, encoding="utf-8", errors="replace") as handle:
            finished = durations(handle, datetime.datetime.strptime(launch[1], "%Y%m%dT%H%M%S"))
        if not finished:
            raise ValueError(f"No finished stage in {path}")
        print(os.path.basename(path), len(finished), "stages", file=sys.stderr)
        stages.update(finished)
    out = io.BytesIO()
    np.savez_compressed(
        out, facts=json.dumps(stages), sources=json.dumps([[os.path.basename(p), os.path.getsize(p)] for p in paths])
    )
    sys.stdout.buffer.write(out.getvalue())


if __name__ == "__main__":
    main(*sys.argv[1:])
