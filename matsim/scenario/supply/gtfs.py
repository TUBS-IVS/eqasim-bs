import os.path
import re
from pathlib import Path

import matsim.runtime.pt2matsim as pt2matsim

def configure(context):
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.pt2matsim")
    context.stage("data.gtfs.cleaned")
    context.stage("data.spatial.iris")

    context.config("gtfs_date", "dayWithMostServices")

    # synpp scopes config per stage (issue #229): this stage's execute() calls
    # pt2matsim.run(), which reads pt2matsim_version and the java.run options from
    # THIS stage's context. Delegate to the helper's own configure() so the
    # declares cannot drift from what it actually reads -- without this the run
    # raises 'Config option pt2matsim_version is not requested' as soon as this
    # stage's cache is devalidated (2026-08-20 night run, eqasim-java 2.3.0 bump).
    pt2matsim.configure(context)

def execute(context, *, capture_service_date=False):
    gtfs_path = "%s/output" % context.path("data.gtfs.cleaned")
    crs = context.stage("data.spatial.iris").crs

    command = "org.matsim.pt2matsim.run.Gtfs2TransitSchedule"
    arguments = [
        gtfs_path,
        context.config("gtfs_date"), crs,
        "%s/transit_schedule.xml.gz" % context.path(),
        "%s/transit_vehicles.xml.gz" % context.path()
    ]
    result = {}
    if capture_service_date:
        log_path = Path(context.path()) / "gtfs_conversion.log"
        with log_path.open("wb") as stream:
            pt2matsim.run(context, command, arguments, stdout=stream)
        with log_path.open("rb") as stream:
            dates = {match[1].decode("ascii") for line in stream
                     if (match := re.search(rb"Extracting schedule from date\s+(\d{4}-\d{2}-\d{2})\b", line))}
        if len(dates) != 1:
            raise RuntimeError(f"Expected one service date from pt2matsim in {log_path}, found {sorted(dates)}")
        result["selected_service_date"] = dates.pop()
    else:
        pt2matsim.run(context, command, arguments)

    assert(os.path.exists("%s/transit_schedule.xml.gz" % context.path()))
    assert(os.path.exists("%s/transit_vehicles.xml.gz" % context.path()))

    return dict(
        schedule_path = "transit_schedule.xml.gz",
        vehicles_path = "transit_vehicles.xml.gz", **result
    )
