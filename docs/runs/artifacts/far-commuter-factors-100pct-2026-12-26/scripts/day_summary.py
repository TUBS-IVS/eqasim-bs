"""Day of the far commuters in finished population runs (run far-commuter-factors-100pct-2026-12-26, ADR-0292).

Reads three cached stages per run and prints aggregates as JSON, no person records:

    python day_summary.py --run "absent_share_0.30=<cache folder>" [--run "<label>=<cache folder>" ...]

A cache folder may hold several variants of a stage (a run started from a copy); the newest one counts.
Distances are routed kilometres. Absences: ``absent_for_distance`` (far commuters), ``absent_general`` (the general
absence draw, which may hold the same person again) and ``absent_total`` (persons in either).
"""
import argparse
import json
from pathlib import Path

import pandas as pd

FAR_KM = 200.0
FAR_ABSENT_REASONS = ("absent_far", "far_absent", "far_absent_no_donor")


def newest(cache: Path, stage: str):
    return pd.read_pickle(max(cache.glob(f"{stage}__*.p"), key=lambda path: path.stat().st_mtime))


def summarize(cache: Path) -> dict:
    states = newest(cache, "braunschweig.synthesis.commute_day.state_stage")["states"]
    persons = newest(cache, "braunschweig.popsim.enriched_adapter")
    persons = persons[0] if isinstance(persons, tuple) else persons
    absence = newest(cache, "braunschweig.synthesis.day_absence.absence_stage")["absence"]
    general = set(absence.loc[absence["day_absence_state"] != "present", "person_id"])
    distance_absent = set(states.loc[states["reason"].isin(FAR_ABSENT_REASONS), "person_id"])
    employed = int(persons["employed"].astype(bool).sum())
    far = states["distance_km"] > FAR_KM
    band = (states["distance_km"] >= 100) & ~far
    travelling = states[(states["commute_day_state"] == "at_workplace") & ~states["person_id"].isin(general)]
    km = travelling["distance_km"]
    return {
        "employed": employed,
        "workers_with_state": len(states),
        "beyond_200_km": int(far.sum()),
        "beyond_200_km_by_reason": states.loc[far, "reason"].value_counts().to_dict(),
        "band_100_200_km_by_state": states.loc[band, "commute_day_state"].value_counts().to_dict(),
        "absent_for_distance": len(distance_absent),
        "absent_for_distance_share_of_employed": round(len(distance_absent) / employed, 6),
        "absent_general": len(general),
        "absent_total": len(general | distance_absent),
        "travelling": len(travelling),
        "travelling_beyond_200_km": int((km > FAR_KM).sum()),
        "travelling_share_from_100_km": round(float((km >= 100).mean()), 5),
        "travelling_share_from_50_km": round(float((km >= 50).mean()), 5),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", action="append", required=True, metavar="LABEL=CACHE")
    runs = dict(value.split("=", 1) for value in parser.parse_args().run)
    print(json.dumps({label: summarize(Path(cache)) for label, cache in runs.items()}, indent=1))
