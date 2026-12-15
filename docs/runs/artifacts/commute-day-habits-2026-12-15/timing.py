"""Check planned journey chronology and aggregate own-work movements on the trusted host."""
import json
import sys
from pathlib import Path

import numpy as np
from braunschweig.analysis.synthesis import home_office_archive as arc


def timing(root):
    cache = root / "cache"
    meta = json.loads((cache / "pipeline.json").read_text())
    key = arc.resolve_stage_hash(meta, arc.COMMUTE + "trips_day_stage", None)
    trips = arc._load_stage(cache, key, meta)
    start, end = trips.departure_time, trips.arrival_time
    print("trips", len(trips), "non-finite", int((~np.isfinite(start) | ~np.isfinite(end)).sum()),
          "negative duration", int((end < start).sum()))
    assert not trips.duplicated(["person_id", "trip_index"]).any()
    order = trips[["person_id", "trip_index", "departure_time", "arrival_time"]].sort_values(
        ["person_id", "trip_index"])
    links = order.person_id.eq(order.person_id.shift())
    print("overlaps", int((links & order.departure_time.lt(order.arrival_time.shift())).sum()))
    own = arc.require_own_workplace_marker(trips, where="paired workday timing")
    physical = ~trips.is_synthetic_closure
    to_work = physical & trips.following_purpose.eq("work") & own
    print("physical arrivals", int(to_work.sum()), "morning [06,10)",
          int((to_work & end.ge(6 * 3600) & end.lt(10 * 3600)).sum()))
    returned = physical & trips.preceding_purpose.eq("work")
    print("from work purpose [15,19)", int((returned & start.ge(15 * 3600) & start.lt(19 * 3600)).sum()))
    modes = trips.loc[to_work, "mode"].value_counts()
    print("large mode totals", modes.loc[modes.ge(1000)].to_dict())


if __name__ == "__main__":
    timing(Path(sys.argv[1]).resolve())
