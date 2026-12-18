#!/usr/bin/env python3
"""Check the direct departure time of external drivers (ADR-0262) on two replays of the in-commuter stage.

``--baseline`` is the replay before the change (second replay, arm on), ``--off`` the new code with the switch off,
``--on`` with the switch on. The criteria were written down before these replays ran.

The expected travel time is computed here, not read from the stage: an own shortest-path search from the home's node to
the workplace's node on the same pre-cut network, own snapping (nearest link of the spatial index, nearer end node), times
the hourly factor of the arrival, plus the straight-line access gaps. The network, its index and the two access speeds
are the stage's. Minutes; registered persons who travel on the model day.

    python compare_direct_departure.py --overlay RUN.yml --inputs-view VIEW --baseline VIEW --off VIEW --on VIEW --out DIR
"""
import argparse
import json
import logging
import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, os.getcwd())
sys.path.append(str(Path(__file__).resolve().parent))
from compare_incommuters import PLANT, differences, load  # noqa: E402
from direct_time import snapped_nodes  # noqa: E402

STAGE = "braunschweig.synthesis.incommuters"


def find(report, key):
    """First value of ``key`` anywhere in the nested report."""
    if isinstance(report, dict):
        if key in report:
            return report[key]
        for value in report.values():
            hit = find(value, key)
            if hit is not None:
                return hit
    return None


def outbound(frames):
    trips = frames["trips"]
    trips = trips[trips.following_purpose.eq("work")].drop_duplicates("person_id")
    return trips.set_index("person_id")[["departure_time", "arrival_time"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("overlay", "inputs-view", "baseline", "off", "on", "out"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--set", action="append", default=[], help="KEY=VALUE as given to the replays")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    from braunschweig.constants import ROUTED_DETOUR_FACTOR
    from braunschweig.data.cordon.network_times import times_from
    from braunschweig.data.spatial.cordon import build_cordon_polygon, buffer_m_from_fraction
    from braunschweig.synpp_fork import registry
    from braunschweig.synthesis import incommuters
    from synpp.pipeline import ExecuteContext

    settings = registry.load_settings("configs/base_bs.yml", args.overlay)
    settings["config"].update(item.split("=", 1) for item in args.set)
    stage, = [s for s in registry.build_registry_from_settings(settings).values() if str(s["descriptor"]) == STAGE]
    context = ExecuteContext(stage["config"], stage["required_stages"], stage["aliases"], args.inputs_view,
                             stage["dependencies"], args.out, {}, logging.getLogger("compare"), {}, {})
    lookup = incommuters._gate_time_lookup(context, context.stage("braunschweig.synthesis.cordon_gates")["gates"])[0]
    region = context.stage("data.spatial.municipalities")
    cordon = build_cordon_polygon(region, buffer_m_from_fraction(
        region, float(context.config("cordon_network_buffer_fraction"))))
    hourly = np.asarray(context.config("braunschweig.incommuters.gate_time_hourly_factors"), dtype=float)
    factor = float(context.config("braunschweig.incommuters.gate_time_factor"))

    arms = {name: load(getattr(args, name)) for name in ("baseline", "off", "on")}
    with open(Path(args.on) / "stage_output" / "incommuters_report.json", encoding="utf-8") as handle:
        report = json.load(handle)
    ring_kmh, region_kmh = float(find(report, "home_gap_speed_kmh")), float(find(report, "work_gap_speed_kmh"))
    places = pickle.load(open(next(Path(args.inputs_view).glob(
        "braunschweig.synthesis.shift_days.workplace_places_stage__*.p")), "rb"))
    plant_ids = set(places.loc[places.site_id.eq(PLANT), "location_id"])

    rows, drivers = [], {}
    for arm in ("off", "on"):
        frames = arms[arm]
        p = frames["gate_times"].reset_index(drop=True)
        times = outbound(frames).reindex(p.person_id)
        hx, hy, wx, wy = (p[c].to_numpy(dtype=float) for c in ("home_x", "home_y", "work_x", "work_y"))
        real = np.isfinite(hx)
        car = p.final_entry_mode.eq("car").to_numpy()
        start, end = np.full(len(p), -1), np.full(len(p), -1)
        start[real] = snapped_nodes(lookup, hx[real], hy[real], lookup.max_home_snap_distance_m)
        end[real] = snapped_nodes(lookup, wx[real], wy[real], lookup.max_snap_distance_m)
        home_gap, work_gap = np.full(len(p), np.nan), np.full(len(p), np.nan)
        home_gap[real] = lookup._nearest_links(hx[real], hy[real], lookup.max_home_snap_distance_m, snap=True)[1]
        work_gap[real] = lookup._nearest_links(wx[real], wy[real], lookup.max_snap_distance_m, snap=True)[1]
        direct = np.full(len(p), np.nan)
        for node in np.unique(start[start >= 0]):
            at = (start == node) & (end >= 0)
            direct[at] = times_from(lookup.graph, [node])[end[at]]
        depart, arrive = times.departure_time.to_numpy(dtype=float), times.arrival_time.to_numpy(dtype=float)
        surcharge = p.hourly_factor.to_numpy(dtype=float)
        own = hourly[(np.nan_to_num(arrive) // 3600 % 24).astype(int)]
        gaps = (home_gap / 1000 / ring_kmh + work_gap / 1000 / region_kmh) * ROUTED_DETOUR_FACTOR * 3600
        expected = factor * direct * surcharge + gaps
        early = (arrive - depart - expected) / 60.0
        drivers[arm] = pd.DataFrame({
            "person_id": p.person_id, "driver": car & real, "valid": car & real & np.isfinite(expected),
            "early": early, "clipped": depart <= 0, "own_factor": own == surcharge, "depart": depart, "arrive": arrive,
            "inside": shapely.contains_xy(cordon, np.nan_to_num(hx), np.nan_to_num(hy)) & real,
            "plant": p.person_id.isin(frames["employment_days"].loc[
                frames["employment_days"].work_location_id.isin(plant_ids), "person_id"])})
        d = drivers[arm]
        for name, part in (("all drivers with a real home", d.driver), ("home inside the cordon", d.driver & d.inside),
                           ("home outside the cordon", d.driver & ~d.inside), ("Wolfsburg main plant", d.driver & d.plant)):
            q = d[part & d.valid]
            rows.append({"arm": arm, "drivers": name, "n_drivers": int(part.sum()), "n_checked": len(q),
                         "mean_minutes_too_early": q.early.mean(), "p90_minutes_too_early": q.early.quantile(0.9),
                         "share_within_1_s": (q.early.abs() <= 1 / 60).mean(),
                         "n_departure_clipped_at_0": int(q.clipped.sum()),
                         "n_other_factor_than_the_arrival_hour": int((~q.own_factor).sum()),
                         "mean_travel_minutes": ((q.arrive - q.depart) / 60).mean(),
                         "mean_departure_hour": (q.depart / 3600).mean(), "mean_arrival_hour": (q.arrive / 3600).mean()})
    table = pd.DataFrame(rows)

    on, off = arms["on"], arms["off"]
    direct_report = find(report, "direct")
    used = on["gate_times"]
    is_driver = used.final_entry_mode.eq("car") & used.home_x.notna()
    primary = used.loc[is_driver, "direct_reason"].eq("ok").mean()
    days = "employment_days"
    keys = [c for c in ("person_id", "work_location_id", "workplace_visit", "day_state", "ars5") if c in on[days]]
    same_days = on[days][keys].reset_index(drop=True).equals(off[days][keys].reset_index(drop=True))
    place = ["person_id", "gate_id", "home_x", "home_y", "work_x", "work_y"]
    same_places = on["gate_times"][place].reset_index(drop=True).equals(off["gate_times"][place].reset_index(drop=True))
    by = table.set_index(["arm", "drivers"])
    changed = differences(arms["baseline"], off)
    means = by.loc["on"].loc[["home inside the cordon", "home outside the cordon"], "mean_minutes_too_early"]
    exact = by.loc[("on", "all drivers with a real home"), "share_within_1_s"]
    protected = int((on[days].protected_shift & on[days].day_state.isin(["home", "home_visit"])).sum())
    criteria = {
        "switch off equals the replay before the change exactly": not changed,
        "homes, workplaces, gates and attendance identical": same_days and same_places,
        "at least 95 % of the drivers with a real home on the direct way": primary >= 0.95,
        "own travel time met within 1 s for at least 99 %": exact >= 0.99,
        "mean minutes too early 0.0 +- 0.1 inside and outside the cordon": bool((means.abs() <= 0.1).all()),
        "no home office on a protected shift": protected == 0}
    out = Path(args.out)
    table.round(4).to_csv(out / "direct_departure.csv", index=False)
    pd.Series({k: "pass" if v else "FAIL" for k, v in criteria.items()}, name="result").rename_axis("criterion").to_csv(
        out / "direct_departure_criteria.csv")

    def profile(frames):
        times = outbound(frames)
        mode = frames["gate_times"].set_index("person_id").final_entry_mode
        row = {"visitors": len(mode), "car_share": mode.eq("car").mean(),
               "trips_total": len(frames["trips"])}
        for column in ("departure_time", "arrival_time"):
            hour = times[column] / 3600
            for low, high in ((0, 4), (4, 5), (5, 6), (6, 7), (7, 8), (8, 9), (9, 12), (12, 15), (15, 24), (24, 48)):
                row["%s_%02d_%02d_share" % (column.split("_")[0], low, high)] = hour.between(low, high, inclusive="left").mean()
        return row

    pd.DataFrame({name: profile(arms[name]) for name in ("off", "on")}).round(5).rename_axis("measure").to_csv(
        out / "direct_departure_profile.csv")
    pd.set_option("display.width", 230, "display.max_colwidth", 90)
    print(table.round(3).T.to_string())
    print(pd.read_csv(out / "direct_departure_profile.csv").to_string())
    print("direct report:", json.dumps(direct_report), "| primary share", round(primary, 5), "| protected", protected)
    print("differing entries, before the change against switch off:", changed)
    print("differing entries, switch off against on:", differences(off, on)[:20])
    both = drivers["on"].merge(drivers["off"], on="person_id", suffixes=("", "_off"))
    moved = (both.arrive != both.arrive_off).sum()
    print("persons in both arms", len(both), "with another arrival at work", int(moved))
    print(pd.Series(criteria).to_string())


if __name__ == "__main__":
    main()
