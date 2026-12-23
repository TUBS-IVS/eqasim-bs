#!/usr/bin/env python3
"""Compare the four replays of the student in-commuter stage: main, off, home, both (issue #875, Task 4 of the plan).

Arms: ``main`` = code of origin/main; ``off`` = this branch, both switches off; ``home`` = home rule on, departure
rule off; ``both`` = production. Each view directory holds what ``replay_stage.py`` wrote: ``result.p``, ``captured.p``,
``inputs.json``, ``stage_output/student_incommuters_report.json`` and the linked archived input stages (here
``data.spatial.municipalities``).

The criteria were fixed in the plan (docs/superpowers/plans/2026-12-23-student-incommuter-homes-and-departure.md,
Task 4) on 2026-12-23 before the replay ran; this script checks every row, prints the table, writes ``criteria.csv``
(check, criterion, value, met), ``arms.csv`` (the figures "reported without a criterion", per arm) and
``homes_by_kreis.csv`` (moved homes per origin Kreis between off and home, share of the curve weight outside the ring)
and exits with 1 if a criterion is missed. Never move a criterion afterwards. Aggregates only: no person ids, no
coordinates, no paths in the outputs. Straight lines in EPSG:25832, distances in km, times in s.

    python compare_student_arms.py --main VIEW --off VIEW --home VIEW --both VIEW --data-path DATA --overlay RUN.yml \\
        --out-dir DIR            (repository root of the branch, eqasim environment)

The expected mean distance of the homes and the departure are recomputed here from the table, the Gemeinde layer and
the captured values, not by the draw function or ``incommuters.home_departure_s``.
"""
import argparse
import glob
import json
import os
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ARMS = ("main", "off", "home", "both")
CRS_METRIC = "EPSG:25832"
REPORT_FILE = "student_incommuters_report.json"
OK = "ok"                          # network_times.OK: the free-flow time of the direct way was found
HOME_IN_RING = "in_ring"           # student_incommuters.HOME_BRANCH_IN_RING
#: Tolerances of the plan's criteria (fixed 2026-12-23).
LENGTH_TOLERANCE_KM = 1e-6
MEAN_DISTANCE_MAX_Z = 3.0
DIRECT_WAY_MIN_SHARE = 0.95
DEPARTURE_TOLERANCE_S = 1.0


# ------------------------------------------------------------------------------------------------ loading
def stage_name(stage_id):
    return re.sub(r"__[0-9a-f]{32}$", "", stage_id)


def load_view(directory):
    """``{dir, result, captured, report, inputs}`` of one view directory; ``captured`` and ``report`` may be None."""
    view = Path(directory)
    with open(view / "result.p", "rb") as handle:
        result = pickle.load(handle)
    captured = None
    if (view / "captured.p").exists():
        with open(view / "captured.p", "rb") as handle:
            captured = pickle.load(handle)
    report = None
    if (view / "stage_output" / REPORT_FILE).exists():
        with open(view / "stage_output" / REPORT_FILE, encoding="utf-8") as handle:
            report = json.load(handle)
    with open(view / "inputs.json", encoding="utf-8") as handle:
        inputs = json.load(handle)
    return {"dir": view, "result": result, "captured": captured, "report": report, "inputs": inputs}


def check_same_inputs(views):
    """Stop (SystemExit) when two arms read different archived inputs: the comparison would be worthless."""
    seen = {arm: {stage_name(k): v["archived"] for k, v in view["inputs"]["inputs"].items()}
            for arm, view in views.items()}
    reference = seen["main"]
    for arm, archived in seen.items():
        if archived != reference:
            different = sorted(k for k in set(archived) | set(reference) if archived.get(k) != reference.get(k))
            raise SystemExit("arm %s read other archived inputs than arm main (%s): the comparison would be worthless"
                             % (arm, different))


def run_settings(overlay):
    """The resolved config of the run (base config plus overlay), as the replay read it."""
    sys.path.insert(0, os.getcwd())
    from braunschweig.synpp_fork import registry

    return registry.load_settings("configs/base_bs.yml", overlay)["config"]


def load_gemeinden(data_path, settings):
    """The Gemeinde layer of the stage (VG250-EW, land rows with population): ``ars5, gem_ags, ewz, geometry``."""
    sys.path.insert(0, os.getcwd())
    from braunschweig.data import external_workplaces

    resolved = {"data_path": data_path}

    class _Context:
        """The values the stage's own ``configure`` declares: the run's setting, else the declared default."""

        @staticmethod
        def config(key, default=None):
            if key not in resolved:
                resolved[key] = settings.get(key, default)
            return resolved[key]

        @staticmethod
        def stage(name, alias=None):
            return None

    external_workplaces.configure(_Context())
    return external_workplaces._load_gemeinden(_Context()).to_crs(CRS_METRIC)


def load_municipalities(view):
    """The archived ``data.spatial.municipalities`` that the stage built its ring from (linked into the view)."""
    found = glob.glob(str(view["dir"] / "data.spatial.municipalities*.p"))
    if len(found) != 1:
        raise SystemExit("expected one archived data.spatial.municipalities in %s, found %d" % (view["dir"].name, len(found)))
    return pd.read_pickle(found[0]).to_crs(CRS_METRIC)


# ------------------------------------------------------------------------------------------------ equality
def differences(a, b, path="frames"):
    """Names of the entries that are not exactly equal (values, dtypes, order, keys, geometry, CRS)."""
    if type(a) is not type(b):
        return [path + ": type"]
    if isinstance(a, dict):
        if list(a) != list(b):
            return [path + ": keys"]
        return [d for key in a for d in differences(a[key], b[key], "%s.%s" % (path, key))]
    if isinstance(a, (pd.DataFrame, pd.Series)):
        check = pd.testing.assert_frame_equal if isinstance(a, pd.DataFrame) else pd.testing.assert_series_equal
        try:
            check(a, b, check_exact=True)
        except AssertionError:
            return [path]
        if isinstance(a, pd.DataFrame):
            for column in a.columns:
                if str(a[column].dtype) == "geometry" and not (
                        a[column].geom_equals_exact(b[column], 0.0).all() and a[column].crs == b[column].crs):
                    return ["%s.%s: geometry" % (path, column)]
        return []
    return [] if pickle.dumps(a) == pickle.dumps(b) else [path]


# ------------------------------------------------------------------------------------------------ views of the frames
def first_way(frames):
    """Per person (index ``person_id``): mode, departure and arrival of the first trip (home to education)."""
    trips = frames["trips"]
    way = trips[trips["trip_index"] == 0].set_index("person_id")
    return pd.DataFrame({"mode": way["mode"], "departure": way["departure_time"].astype(float),
                         "arrival": way["arrival_time"].astype(float)})


def activity_xy(frames, index):
    locations = frames["locations"]
    rows = locations[locations["activity_index"] == index].set_index("person_id").geometry
    return pd.DataFrame({"x": rows.x.astype(float), "y": rows.y.astype(float)})


def persons_table(frames, sites):
    """One row per person: origin, site, branch, commute length, home point, site point (index ``person_id``)."""
    persons = frames["persons"].set_index("person_id")
    table = persons[["orig_ars5", "destination_id", "home_branch", "commute_length_km"]].copy()
    table[["home_x", "home_y"]] = activity_xy(frames, 0).loc[table.index].to_numpy()
    table["site_x"] = table["destination_id"].map(lambda s: sites[s][0]).astype(float)
    table["site_y"] = table["destination_id"].map(lambda s: sites[s][1]).astype(float)
    table["home_site_km"] = np.hypot(table["home_x"] - table["site_x"], table["home_y"] - table["site_y"]) / 1000.0
    return table


def read_sites(points_path):
    points = pd.read_csv(points_path, comment="#", encoding="utf-8")
    return dict(zip(points["destination_id"], zip(points["x"].astype(float), points["y"].astype(float))))


def students_per_cell(frames):
    return frames["persons"].groupby(["orig_ars5", "destination_id"]).size()


# ------------------------------------------------------------------------------------------------ the curve and homes
def curve_values(km, weights):
    """T's weight curve ``curve_basis(km) @ (short, middle, long)`` (the original of ``student_geometry``)."""
    sys.path.insert(0, os.getcwd())
    from braunschweig.data.education.student_geometry import curve_basis

    return curve_basis(np.asarray(km, dtype=float), float(weights["max_commute_km"])) @ np.array(
        [float(weights["short"]), float(weights["middle"]), float(weights["long"])])


def gemeinden_with_ring(gemeinden, municipalities, buffer_m):
    """``kreis, ewz, x, y, in_ring`` per Gemeinde: representative point, ring = region polygon buffered by ``buffer_m``."""
    points = gemeinden.geometry.representative_point()
    ring = municipalities.geometry.union_all().buffer(float(buffer_m))
    return pd.DataFrame({"kreis": gemeinden["ars5"].astype(str).str.zfill(5).to_numpy(),
                         "ewz": gemeinden["ewz"].to_numpy(dtype=float), "x": points.x.to_numpy(dtype=float),
                         "y": points.y.to_numpy(dtype=float), "in_ring": points.within(ring).to_numpy(dtype=bool)})


def expected_home_distance(table, gem, weights):
    """Expected mean straight-line home-to-site km of the in-ring students and its standard error.

    Per (origin Kreis, site) group the home is one of the Gemeinden of the Kreis inside the ring with probability
    population x curve(distance to the site) (ASSUMPTION of the plan, decision D1; where every curve value is 0 the
    population alone). The groups' means and variances are summed over the drawn Kreis and site counts.
    """
    inside = table[table["home_branch"] == HOME_IN_RING]
    if inside.empty:
        return float("nan"), float("nan"), 0
    total_mean, total_var = 0.0, 0.0
    for (kreis, site), group in inside.groupby(["orig_ars5", "destination_id"]):
        candidates = gem[(gem["kreis"] == str(kreis).zfill(5)) & gem["in_ring"]]
        if candidates.empty:
            raise SystemExit("students of Kreis %s have a home in the ring but no Gemeinde of it lies there" % kreis)
        sx, sy = group["site_x"].iloc[0], group["site_y"].iloc[0]
        km = np.hypot(candidates["x"].to_numpy() - sx, candidates["y"].to_numpy() - sy) / 1000.0
        weight = candidates["ewz"].to_numpy() * curve_values(km, weights)
        if not weight.sum() > 0:
            weight = candidates["ewz"].to_numpy()
        p = weight / weight.sum()
        mean = float((p * km).sum())
        total_mean += len(group) * mean
        total_var += len(group) * float((p * km ** 2).sum() - mean ** 2)
    n = len(inside)
    return total_mean / n, float(np.sqrt(max(total_var, 0.0))) / n, n


def weight_share_outside_ring(table, gem, weights):
    """Per origin Kreis: mean over its students (by site) of the share of ``population x curve`` outside the ring."""
    shares = {}
    for kreis, kreis_rows in table.groupby("orig_ars5"):
        gems = gem[gem["kreis"] == str(kreis).zfill(5)]
        numerator = 0.0
        counted = 0
        for _site, group in kreis_rows.groupby("destination_id"):
            km = np.hypot(gems["x"].to_numpy() - group["site_x"].iloc[0], gems["y"].to_numpy() - group["site_y"].iloc[0]) / 1000.0
            weight = gems["ewz"].to_numpy() * curve_values(km, weights) if len(gems) else np.array([])
            if len(gems) and weight.sum() > 0:
                numerator += len(group) * float(weight[~gems["in_ring"].to_numpy()].sum() / weight.sum())
                counted += len(group)
        shares[kreis] = numerator / counted if counted else float("nan")
    return shares


# ------------------------------------------------------------------------------------------------ the departure
def expected_departures(view):
    """Expected departure (s) of the drivers with a direct time, from the captured values; returns a DataFrame.

    ``arrival`` minus the travel time: ``inside_time_s`` (already times the factor) x the hourly factor of the arrival
    hour BEFORE the late-day shift, plus both access gaps (km x detour factor / speed). The shift moves a day as a whole,
    so the departure before it is ``max(0, pre-shift arrival - travel)``. A driver of a day the timetable check turned
    into a car day was timed after the shift (second call of ``_depart_by_direct_way``): no shift for those.
    Index: ``person_id``; columns ``observed, expected, at_zero``.
    """
    sys.path.insert(0, os.getcwd())
    from braunschweig.constants import ROUTED_DETOUR_FACTOR

    frames, captured = view["result"], view["captured"]
    if not captured or not captured["direct_times"]:
        raise SystemExit("arm both has no captured direct times: the stage did not run the departure rule")
    reason, travel, _source = captured["direct_times"][0]
    ids = frames["persons"]["person_id"].to_numpy()
    n = len(ids)
    shifts = [call for call in captured["late_day_shift"] if len(call[0]) == n]
    if not shifts:
        raise SystemExit("no captured late-day shift over the %d students" % n)
    move_s = shifts[0][0].astype(float)
    to_car = np.zeros(n, dtype=bool)
    if len(captured["depart_by_direct_way_drivers"]) > 1:
        to_car = captured["depart_by_direct_way_drivers"][1].astype(bool)
    way = first_way(frames).loc[ids]
    branch = frames["persons"].set_index("person_id").loc[ids, "home_branch"].to_numpy()
    eligible = (way["mode"].to_numpy() == "car") & (branch == HOME_IN_RING) & (np.asarray(reason, dtype=object) == OK)

    shift_applied = np.where(to_car, 0.0, move_s)
    arrival_before_shift = way["arrival"].to_numpy() + shift_applied
    factors = np.asarray(travel["hourly_factors"], dtype=float)
    hour_factor = factors[np.mod(np.floor(arrival_before_shift / 3600.0), 24).astype(int)]

    def gap_s(gap_km, speed_kmh):
        return np.nan_to_num(np.asarray(gap_km, dtype=float), nan=0.0) * ROUTED_DETOUR_FACTOR / float(speed_kmh) * 3600.0

    network_s = np.nan_to_num(np.asarray(travel["inside_time_s"], dtype=float), nan=0.0) * hour_factor
    travel_s = (network_s + gap_s(travel["inside_gap_km"], travel["inside_gap_speed_kmh"])
                + gap_s(travel["outside_gap_km"], travel["outside_gap_speed_kmh"]))   # outside time is 0 s: direct way
    expected = np.maximum(0.0, arrival_before_shift - travel_s) - shift_applied
    result = pd.DataFrame({"observed": way["departure"].to_numpy(), "expected": expected,
                           "at_zero": way["departure"].to_numpy() <= 0.0}, index=ids)
    return result[eligible]


# ------------------------------------------------------------------------------------------------ the criteria
def check_rows(views, data_path, settings, gemeinden):
    """The criteria rows ``[check, criterion, value, met]`` and the details printed with them."""
    rows = []

    def add(check, criterion, value, met):
        rows.append({"check": check, "criterion": criterion, "value": value, "met": bool(met)})

    # 1. off against main: all frames identical.
    diff = differences(views["off"]["result"], views["main"]["result"])
    add("off_vs_main", "all frames and report entries identical (value: number of different entries)", len(diff),
        not diff)
    for name in diff:
        print("  different entry:", name)

    # 2. students per origin Kreis and site identical in all arms.
    cells = {arm: students_per_cell(view["result"]) for arm, view in views.items()}
    n_cells = 0
    for arm in ARMS[1:]:
        both = pd.concat([cells["main"].rename("main"), cells[arm].rename("arm")], axis=1).fillna(0)
        n_cells += int((both["main"] != both["arm"]).sum())
    add("students_per_kreis_and_site", "identical in all arms (value: cells that differ from arm main)", n_cells,
        n_cells == 0)

    od_path = os.path.join(data_path, settings["braunschweig.students.od_table_path"])
    points_path = os.path.join(data_path, settings["braunschweig.students.destination_points_path"])
    sys.path.insert(0, os.getcwd())
    from braunschweig.data.education import student_flows_inputs as flows_inputs
    from braunschweig.constants import ROUTED_DETOUR_FACTOR

    weights = flows_inputs.od_weights(od_path)
    sites = read_sites(points_path)
    tables = {arm: persons_table(views[arm]["result"], sites) for arm in ARMS}

    # 3. commute length against home, arms home and both.
    for arm in ("home", "both"):
        inside = tables[arm][tables[arm]["home_branch"] == HOME_IN_RING]
        deviation = (inside["commute_length_km"] - ROUTED_DETOUR_FACTOR * inside["home_site_km"]).abs()
        add("commute_length_" + arm, "1.3 x distance of the home to the site point for every student in the ring, "
            "1e-6 km (value: largest deviation in km)", float(deviation.max()) if len(inside) else float("nan"),
            len(inside) > 0 and deviation.max() <= LENGTH_TOLERANCE_KM)

    # 4. mean distance home to site, arm home, against the value from table, population and curve.
    gem = gemeinden_with_ring(gemeinden, load_municipalities(views["home"]),
                              settings["cordon_network_source_buffer_m"])
    expected, standard_error, n_inside = expected_home_distance(tables["home"], gem, weights)
    inside = tables["home"][tables["home"]["home_branch"] == HOME_IN_RING]
    observed = float(inside["home_site_km"].mean()) if n_inside else float("nan")
    z = (0.0 if abs(observed - expected) < 1e-9 else float("inf")) if standard_error == 0 else (observed - expected) / standard_error
    print("  mean distance home to site, arm home: observed %.3f km, expected %.3f km, standard error %.3f km, "
          "%d students" % (observed, expected, standard_error, n_inside))
    add("mean_home_site_distance_home", "within three standard errors of the value from table, population and curve "
        "(value: difference in standard errors)", z, n_inside > 0 and abs(z) <= MEAN_DISTANCE_MAX_Z)

    # 5. drivers with a home in the ring on the direct way, arm both: the report of the stage.
    direct = views["both"]["report"] and views["both"]["report"].get("direct_time")
    both_block = views["both"]["result"].get("direct_time")
    if direct is not None and json.loads(json.dumps(both_block, sort_keys=True)) != json.loads(
            json.dumps(direct, sort_keys=True)):
        raise SystemExit("the report file of arm both differs from the direct_time block of its result")
    n_driving = direct["n_driving"] if direct else 0
    share = direct["n_direct_way"] / n_driving if n_driving else float("nan")
    add("drivers_direct_way_both", "at least 95 % of the drivers with a home in the ring (value: share)", share,
        n_driving > 0 and share >= DIRECT_WAY_MIN_SHARE)

    # 6. departure of these drivers: arrival minus own travel time within 1 s, except departures at 0:00.
    departures = expected_departures(views["both"])
    timed = departures[~departures["at_zero"]]
    deviation = (timed["observed"] - timed["expected"]).abs()
    print("  departure check, arm both: %d drivers with a direct time, %d depart at 0:00 and are left out"
          % (len(departures), int(departures["at_zero"].sum())))
    add("departure_direct_way_both", "arrival minus own travel time within 1 s, except departures at 0:00 "
        "(value: largest deviation in s)", float(deviation.max()) if len(timed) else float("nan"),
        len(timed) > 0 and deviation.max() <= DEPARTURE_TOLERANCE_S)

    # 7. days still ending too late: not more in both than in off.
    late = {arm: int(views[arm]["result"]["day_bound"]["n_still_late"]) for arm in ("off", "both")}
    add("days_still_late", "not more in both than in off (value: both minus off)", late["both"] - late["off"],
        late["both"] <= late["off"])
    return rows, tables, gem, weights


def arm_figures(views, tables):
    """``arm, measure, value``: the report without a criterion, for every arm."""
    out = []
    for arm in ARMS:
        frames = views[arm]["result"]
        way = first_way(frames)
        table = tables[arm]
        inside = table["home_branch"] == HOME_IN_RING
        mode = way["mode"].loc[table.index]
        drivers = way[(way["mode"] == "car") & inside.reindex(way.index).fillna(False)]
        timed = drivers[drivers["departure"] > 0.0]
        values = {
            "students": len(table), "students_home_in_ring": int(inside.sum()),
            "share_car": float((mode == "car").mean()), "share_pt": float((mode == "pt").mean()),
            "drivers_home_in_ring": len(drivers), "drivers_departing_at_0": int((drivers["departure"] <= 0.0).sum()),
            "mean_travel_minutes_drivers_home_in_ring": float((timed["arrival"] - timed["departure"]).mean() / 60.0)
            if len(timed) else float("nan"),
            "mean_departure_hour_drivers_home_in_ring": float(timed["departure"].mean() / 3600.0) if len(timed) else float("nan"),
            "mean_home_site_km_home_in_ring": float(table.loc[inside, "home_site_km"].mean()) if inside.any() else float("nan"),
            "days_still_late": int(frames["day_bound"]["n_still_late"]),
        }
        out += [{"arm": arm, "measure": key, "value": value} for key, value in values.items()]
    return pd.DataFrame(out)


def homes_by_kreis(tables, gem, weights):
    """Per origin Kreis: students, homes that differ between off and home, share of the curve weight outside the ring."""
    off, home = tables["off"], tables["home"]
    if set(off.index) != set(home.index):
        raise SystemExit("arms off and home do not have the same students")
    home = home.loc[off.index]
    moved = (off["home_x"] != home["home_x"]) | (off["home_y"] != home["home_y"])
    frame = pd.DataFrame({"orig_ars5": off["orig_ars5"], "moved": moved})
    per_kreis = frame.groupby("orig_ars5")["moved"].agg(n_students="size", n_moved="sum").reset_index()
    per_kreis["n_moved"] = per_kreis["n_moved"].astype("int64")
    per_kreis["share_moved"] = per_kreis["n_moved"] / per_kreis["n_students"]
    outside = weight_share_outside_ring(home, gem, weights)
    per_kreis["share_weight_outside_ring"] = per_kreis["orig_ars5"].map(outside)
    by_kreis = gem.groupby("kreis")["in_ring"].agg(n_gemeinden_in_ring="sum", n_gemeinden="size")
    keys = per_kreis["orig_ars5"].astype(str).str.zfill(5)
    per_kreis["n_gemeinden_in_ring"] = keys.map(by_kreis["n_gemeinden_in_ring"]).fillna(0).astype("int64")
    per_kreis["n_gemeinden"] = keys.map(by_kreis["n_gemeinden"]).fillna(0).astype("int64")
    return per_kreis


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for arm in ARMS:
        parser.add_argument("--" + arm, required=True, help="view directory of arm " + arm)
    parser.add_argument("--data-path", required=True, help="data root (VG250 archive, student tables)")
    parser.add_argument("--overlay", required=True, help="the overlay of the replay (config of the run)")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)

    views = {arm: load_view(getattr(args, arm)) for arm in ARMS}
    check_same_inputs(views)
    settings = run_settings(args.overlay)
    gemeinden = load_gemeinden(args.data_path, settings)

    print("criteria (fixed in the plan of 2026-12-23):")
    rows, tables, gem, weights = check_rows(views, args.data_path, settings, gemeinden)
    criteria = pd.DataFrame(rows, columns=["check", "criterion", "value", "met"])
    print(criteria.to_string(index=False))

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    criteria.to_csv(out / "criteria.csv", index=False)
    arm_figures(views, tables).to_csv(out / "arms.csv", index=False)
    homes_by_kreis(tables, gem, weights).to_csv(out / "homes_by_kreis.csv", index=False)
    missed = criteria[~criteria["met"]]
    print("ALL CRITERIA MET" if missed.empty else "CRITERIA MISSED: %s" % ", ".join(missed["check"]))
    return 0 if missed.empty else 1


if __name__ == "__main__":
    sys.exit(main())
