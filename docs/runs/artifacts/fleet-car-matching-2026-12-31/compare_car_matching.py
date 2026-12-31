"""The eight checks of the exchange of finished cars (#929), fixed before any run. Writes aggregates only.

Reads the arms of ``replay_household_stage.py`` (checks 1, 2, 4, 7) and of ``replay_incommuter_fleet.py`` (checks 1, 8), the
results of ``project_archive.py`` (checks 3, 5) and of ``check_srv.py`` (check 6). Writes ``check_<n>.csv`` (item, value,
limit, passed) per check, ``summary.json`` and ``report_*.csv`` without a pass mark. Household cars are the vehicles that are
no routing ``default_car``. A report row of fewer than ``MIN_HOUSEHOLDS`` households is left out.

The drive types of the commuters' cars by way to work stand next to those of the cars driven to work in MiD 2023
(``mid_share_pct``), read from the first line of the committed table ``car_matching.WORK_LIFTS_FILE``. Its text ``drive_shares``
says how thin cells are pooled. ``report_commuter_diesel_by_holder.csv`` compares the share of diesel by holder with the cars of
MiD whose holder is known (text ``diesel_by_holder`` of the same line). MiD is national and of 2023, and the lifts come from it,
too: comparisons without a pass mark.

The table of conditions and the comparison of frames are those of the comparison of the residents' cars of 2026-12-30.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

LOG = logging.getLogger("compare_car_matching")

ARMS = ("main", "off", "on", "on_again", "on_80_rounds")
SWITCHED_ARMS = ("on", "on_again", "on_80_rounds")
COMMUTER_ARMS = ("main", "off", "on")
#: Limits of the design (lead's notes of 2026-12-31). No limit moves after a run.
DIESEL_TO_PETROL = (1.35, 1.75)
BEV_TO_PETROL_AT_LEAST, NEW_TO_OLD_AT_LEAST = 1.25, 2.0
BEV_HOUSE_AT_LEAST, VAN_PERSONS_AT_LEAST = 1.4, 1.8
HOUSEHOLD_CAR_KM_AT_LEAST = 0.90
SRV_RATIO, SRV_TOLERANCE = 1.83, 0.25
ROUNDS_TOLERANCE = 0.02
MIN_HOUSEHOLDS = 30
#: Columns of the vehicles that follow the owner and so are neither a column of the car nor one that has to stay.
OF_THE_OWNER = ("owner_id", "vehicle_id", "owner_main_car")
_MISSING = "\0missing"
EARLIER_COMPARISON = (Path(__file__).resolve().parents[1]
                      / "fleet-holder-first-residents-2026-12-30/compare_holder_first.py")


def earlier():
    """The comparison of the residents' cars of 2026-12-30, for its table of conditions and its comparison of frames."""
    spec = importlib.util.spec_from_file_location("compare_holder_first", EARLIER_COMPARISON)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shared = earlier()


# ------------------------------------------------------------------------------------------------ cars per stratum


def strata_codes(places: pd.DataFrame, columns) -> np.ndarray:
    """A number per row for the combination of ``columns``, a missing value being a class of its own (as in the stage)."""
    codes = pd.DataFrame({name: pd.factorize(places[name].to_numpy())[0] for name in columns if name in places})
    return codes.groupby(list(codes.columns)).ngroup().to_numpy()


def same_cars_per_stratum(before: pd.DataFrame, strata_before, after: pd.DataFrame, strata_after, columns) -> dict:
    """Whether every stratum has the same multiset of cars, a car being the values of ``columns``; missing equals missing."""
    columns = list(columns)
    absent = [name for name in columns if name not in before or name not in after]
    if absent:
        raise ValueError(f"Car columns missing in one frame: {absent}")
    both = pd.concat([before[columns], after[columns]], ignore_index=True)
    codes = {}
    for place, name in enumerate(columns):
        values = both[name].astype(object)
        codes[f"c{place}"] = pd.factorize(values.where(values.notna(), _MISSING).to_numpy())[0]
    table = pd.DataFrame(codes)
    table["stratum"] = np.concatenate([np.asarray(strata_before), np.asarray(strata_after)])
    table["net"] = np.repeat([1, -1], [len(before), len(after)])
    net = table.groupby(["stratum", *codes], sort=False)["net"].sum()
    different = net[net != 0].index.get_level_values("stratum").nunique()
    moved = (both.iloc[:len(before)].astype(str).to_numpy() != both.iloc[len(before):].astype(str).to_numpy()).any(axis=1) \
        if len(before) == len(after) else None
    return dict(strata=int(table["stratum"].nunique()), cars_before=len(before), cars_after=len(after),
                columns_compared=len(columns), strata_that_differ=int(different),
                cars_with_another_car_at_their_place=None if moved is None else int(moved.sum()))


# ------------------------------------------------------------------------------------------------ inputs


def household_cars(vehicles: pd.DataFrame) -> pd.DataFrame:
    """The household cars with ``slot``, their place among the cars of the household in the order of the frame."""
    cars = vehicles[vehicles["type_id"].ne("default_car")].copy()
    cars["household_id"] = cars["household_id"].astype("int64")
    cars["slot"] = cars.groupby("household_id", sort=False).cumcount()
    return cars.reset_index(drop=True)


def load_arm(folder: Path, switched: bool) -> dict:
    arm = dict(vehicles=pd.read_pickle(folder / "vehicles.pkl"), types=pd.read_pickle(folder / "types.pkl"),
               report=json.loads((folder / "household_report.json").read_text(encoding="utf-8")),
               meta=json.loads((folder / "arm_meta.json").read_text(encoding="utf-8")))
    if switched:
        arm["places"] = pd.read_pickle(folder / "places.pkl")
        arm["exchange_check"] = json.loads((folder / "exchange_check.json").read_text(encoding="utf-8"))
    return arm


def load_commuters(folder: Path) -> dict:
    return dict(vehicles=pd.read_pickle(folder / "vehicles.pkl"), types=pd.read_pickle(folder / "types.pkl"),
                report=json.loads((folder / "fleet_report.json").read_text(encoding="utf-8")),
                meta=json.loads((folder / "arm_meta.json").read_text(encoding="utf-8")))


def read_mid(code_dir: Path) -> dict:
    """What MiD 2023 says about the cars driven to work: the first line of the table of the lifts."""
    from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
    from braunschweig.synthesis.vehicles import car_matching

    path = code_dir / "eqasim-data/data" / KBA_SUBDIR / car_matching.WORK_LIFTS_FILE
    with path.open(encoding="utf-8") as stream:
        return json.loads(stream.readline().removeprefix("#"))


def at_places(arm: dict, places: pd.DataFrame) -> pd.DataFrame:
    """The household cars of an arm with what the arm ``on`` knows about their place; NaN where it knows no such car."""
    return household_cars(arm["vehicles"]).merge(places.rename(columns={"car_slot": "slot", "cars": "cars_of_household"}),
                                                 on=["household_id", "slot"], how="left", validate="one_to_one")


# ------------------------------------------------------------------------------------------------ the eight checks


def check_off_equals_main(checks, arms: dict, commuters: dict) -> None:
    for who, pair in (("residents", arms), ("commuters", commuters)):
        main, off = pair["main"], pair["off"]
        for what in ("vehicles", "types"):
            checks.add(1, f"{who}: off equals main: {what}, unequal frames",
                       int(not shared.same_frames(main[what], off[what])["equal"]), 0)
        checks.add(1, f"{who}: off equals main: report, unequal", int(main["report"] != off["report"]), 0)
        stages = [arm["meta"]["requested_stages"] for arm in (main, off)]
        checks.add(1, f"{who}: off equals main: requested stages that differ", len(set(stages[0]) ^ set(stages[1])), 0)
    checks.add(1, "commuters: off: another state of the generator after the draw than main",
               int(commuters["off"]["meta"]["generator_after"] != commuters["main"]["meta"]["generator_after"]), 0)


def check_multisets(checks, arms: dict) -> None:
    for name in SWITCHED_ARMS:
        found = arms[name]["exchange_check"]
        checks.add(2, f"{name}: strata whose cars differ before and after the exchange", found["strata_that_differ"], 0)
        checks.add(2, f"{name}: cars lost or added by the exchange", abs(found["cars_before"] - found["cars_after"]), 0)
    on, places = arms["on"], arms["on"]["places"]
    found = on["exchange_check"]
    off_cars, on_cars = at_places(arms["off"], places), at_places(on, places)
    unknown = int(off_cars["stratum"].isna().sum() + on_cars["stratum"].isna().sum())
    checks.add(2, "off and on: household cars without a counterpart", unknown + abs(len(off_cars) - len(on_cars)), 0)
    columns_off, columns_on = set(arms["off"]["vehicles"].columns), set(on["vehicles"].columns)
    checks.add(2, "off and on: columns of the vehicles in one arm only", len(columns_off ^ columns_on), 0)
    skipped = set(found["place_columns"]) | set(found["parking_columns"]) | set(OF_THE_OWNER) | {"household_id"}
    car_columns = [name for name in arms["off"]["vehicles"].columns if name not in skipped and name in columns_on]
    compared = same_cars_per_stratum(off_cars, off_cars["stratum"].fillna(-1), on_cars, on_cars["stratum"].fillna(-1),
                                     car_columns)
    checks.add(2, f"off and on: strata whose cars differ, {len(car_columns)} car columns without parking and charging",
               compared["strata_that_differ"], 0)
    keys = ["household_id", "slot"]
    stay = [name for name in found["place_columns"]
            if name in columns_off and name in columns_on and name not in OF_THE_OWNER and name not in keys]
    both = off_cars[keys + stay].merge(on_cars[keys + stay], on=keys, suffixes=("", "_on"))
    changed = np.zeros(len(both), dtype=bool)
    for name in stay:
        before, after = both[name].astype(object), both[f"{name}_on"].astype(object)
        changed |= (before.where(before.notna(), _MISSING) != after.where(after.notna(), _MISSING)).to_numpy()
    checks.add(2, "off and on: household cars whose holder or another column of the place differs", int(changed.sum()), 0)


def check_archive(checks, archive: dict) -> None:
    low, high = DIESEL_TO_PETROL
    checks.add(3, "km per car and day, diesel to petrol", archive["diesel_to_petrol"], f"{low} to {high}",
               low <= archive["diesel_to_petrol"] <= high)
    checks.add(3, "km per car and day, battery-electric to petrol", archive["bev_to_petrol"],
               f"at least {BEV_TO_PETROL_AT_LEAST}", archive["bev_to_petrol"] >= BEV_TO_PETROL_AT_LEAST)
    checks.add(3, "km per car and day, up to 4 years to 20 years and more", archive["new_to_old"],
               f"at least {NEW_TO_OLD_AT_LEAST}", archive["new_to_old"] >= NEW_TO_OLD_AT_LEAST)
    checks.add(5, "share of the residents' car km in a car of the household", archive["household_car_km_share"],
               f"at least {HOUSEHOLD_CAR_KM_AT_LEAST}", archive["household_car_km_share"] >= HOUSEHOLD_CAR_KM_AT_LEAST)


def household_ratios(arm: dict) -> dict:
    """The two ratios of check 4 of an arm with the exchange: share and households of each of the four groups."""
    from braunschweig.synthesis.vehicles import car_matching

    cars = at_places(arm, arm["places"])
    if cars["house"].isna().any():
        raise ValueError(f"{int(cars['house'].isna().sum())} household cars of the arm are not in its places")
    codes = car_matching.car_codes(cars)
    ratios = {}
    for name, column, top, bottom, hit in (
            ("battery-electric, one- and two-family against multi-family houses", "house", "one_two_family", "multi_family",
             codes["drive"].eq("bev")),
            ("vans and utilities, four persons and more against one person", "persons", "4_plus", "1", codes["size"].eq("van"))):
        cells = []
        for group in (top, bottom):
            of_group = cars[column].eq(group)
            cells.append(dict(group=group, households=int(cars.loc[of_group, "household_id"].nunique()),
                              share=float(hit[of_group].mean()) if of_group.any() else math.nan))
        ratio = cells[0]["share"] / cells[1]["share"] if cells[1]["share"] > 0 else math.nan
        ratios[name] = dict(ratio=ratio, cells=cells)
    return ratios


def check_households(checks, arms: dict) -> None:
    on, longer = household_ratios(arms["on"]), household_ratios(arms["on_80_rounds"])
    limits = (BEV_HOUSE_AT_LEAST, VAN_PERSONS_AT_LEAST)
    rows = []
    for (name, found), limit in zip(on.items(), limits):
        households = min(cell["households"] for cell in found["cells"])
        checks.add(4, name, found["ratio"], f"at least {limit}",
                   found["ratio"] >= limit and households >= MIN_HOUSEHOLDS)
        change = abs(longer[name]["ratio"] / found["ratio"] - 1) if found["ratio"] else math.nan
        checks.add(7, f"80 rounds: relative change of the ratio: {name}", change, ROUNDS_TOLERANCE)
        rows += [dict(arm=arm, ratio_of=name, **cell) for arm, ratios in (("on", on), ("on_80_rounds", longer))
                 for cell in ratios[name]["cells"] if cell["households"] >= MIN_HOUSEHOLDS]
    checks.table("report_shares_of_check_4.csv", rows)


def check_repeatable(checks, on: dict, again: dict) -> None:
    for what in ("vehicles", "types"):
        checks.add(7, f"same seed: {what}, unequal frames", int(not shared.same_frames(on[what], again[what])["equal"]), 0)


def check_holders(checks, commuters: dict) -> None:
    on = commuters["on"]["vehicles"].set_index("owner_id")["holder_type"]
    for name in ("main", "off"):
        before = commuters[name]["vehicles"].set_index("owner_id")["holder_type"]
        differing = len(before.index.symmetric_difference(on.index))
        common = before.index.intersection(on.index)
        differing += int((before.loc[common].astype(str) != on.loc[common].astype(str)).sum())
        checks.add(8, f"commuters' cars with another holder or owner than in {name}", differing, 0)


def check_srv(checks, srv: dict) -> None:
    checks.add(6, "SrV: km per car and day, diesel to petrol", srv["exchange"], f"{SRV_RATIO} +- {SRV_TOLERANCE}",
               abs(srv["exchange"] - SRV_RATIO) <= SRV_TOLERANCE)


# ------------------------------------------------------------------------------------------------ reports without a pass mark


def report_day(checks, arms: dict) -> None:
    """Diesel share of the household cars by the day of the car's person, with the owners of the exchange."""
    places = arms["on"]["places"]
    off, on = at_places(arms["off"], places), at_places(arms["on"], places)
    rows = []
    for day, part in on.groupby("day"):
        households = part["household_id"].nunique()
        if households < MIN_HOUSEHOLDS:
            continue
        rows.append(dict(day=day, cars=len(part), households=households, mean_day_km_of_the_person=part["day_km"].mean(),
                         diesel_pct_off=100 * off.loc[off["day"].eq(day), "powertrain"].eq("diesel").mean(),
                         diesel_pct_on=100 * part["powertrain"].eq("diesel").mean()))
    checks.table("report_diesel_by_day.csv", rows)


def report_counts(checks, arms: dict) -> None:
    report = arms["on"]["report"]["car_matching"]
    checks.table("report_counts.csv", [
        dict(count="owners changed (cars)", value=report["owners"]["changed_owners"]),
        dict(count="share of cars moved to another place", value=report["exchange"]["moved_share"]),
        dict(count="share of offers accepted in the last round", value=report["exchange"]["accepted_last_round"]),
        dict(count="cars alone in their stratum", value=report["exchange"]["alone_in_stratum"]),
        dict(count="strata", value=report["strata"]),
        dict(count="motorhomes left out", value=report["motorhomes_left_out"]),
        dict(count="main cars whose person has no distance", value=report["day_of_the_main_car"]["without_a_distance"]),
        dict(count="persons without a distance", value=report["person_days"]["persons_without_distance"]),
        dict(count="cars at a home of unknown kind of house", value=report["cars_by_house"]["unknown"])])


def ways_to_work(agents: pd.DataFrame) -> pd.Series:
    """Class of twice the way to work of each commuter, by ``person_id``."""
    from braunschweig.synthesis.vehicles import car_matching

    return pd.Series(car_matching.work_day_codes(2 * agents["commute_km"].to_numpy(dtype=float)), index=agents["person_id"])


def report_commuters(checks, commuters: dict, agents: pd.DataFrame, mid: dict) -> None:
    from braunschweig.synthesis.vehicles import car_matching

    way, mid_shares = ways_to_work(agents), mid["drive_shares_by_day_km_class"]
    rows = []
    for name in ("off", "on"):
        cars = commuters[name]["vehicles"]
        classes = cars["powertrain"].map(car_matching.DRIVE_OF_POWERTRAIN)
        for key, part in classes.groupby(cars["owner_id"].map(way)):
            for drive, number in part.value_counts().sort_index().items():
                if number >= MIN_HOUSEHOLDS:
                    rows.append(dict(arm=name, day_km_class=key, drive=drive, cars=int(number), share_pct=100 * number / len(part),
                                     mid_share_pct=100 * mid_shares[key][drive]))
    checks.table("report_commuter_drive_types_by_way.csv", rows)


def report_commuters_by_holder(checks, commuters: dict, agents: pd.DataFrame, mid: dict) -> None:
    """Share of diesel by holder and twice the way to work, in the arms and among the cars of MiD whose holder is known."""
    way, rows = ways_to_work(agents), []

    def by_cell(vehicles):
        diesel = vehicles["powertrain"].eq("diesel")
        return diesel.groupby([vehicles["holder_type"].astype(str), vehicles["owner_id"].map(way)]).agg(["size", "mean"])

    off, on = (by_cell(commuters[name]["vehicles"]) for name in ("off", "on"))
    for holder, cells in mid["diesel_by_holder_and_day_km_class"].items():
        for key, cell in cells.items():
            place = (holder, key)
            if place in off.index and place in on.index and min(off.loc[place, "size"], on.loc[place, "size"]) >= MIN_HOUSEHOLDS:
                rows.append(dict(holder_type=holder, day_km_class=key, model_cars=int(on.loc[place, "size"]),
                                 diesel_pct_off=round(100 * off.loc[place, "mean"], 1),
                                 diesel_pct_on=round(100 * on.loc[place, "mean"], 1),
                                 mid_diesel_pct=round(100 * cell["diesel_share"], 1), mid_households=cell["households"]))
    shown = sum(row["model_cars"] for row in rows)
    LOG.info("diesel by holder: %d of %d commuters' cars in the table, the others in a cell under %d cars or with a holder MiD "
             "is not compared for", shown, int(on["size"].sum()), MIN_HOUSEHOLDS)
    checks.table("report_commuter_diesel_by_holder.csv", rows)


def report_arms(checks, arms: dict, commuters: dict) -> None:
    keys = ("code_commit", "seed", "execute_seconds", "check_seconds", "draw_seconds", "process_seconds", "peak_memory_gb")
    checks.table("report_arms.csv", [
        dict(who=who, arm=name, **{key: arm["meta"].get(key) for key in keys})
        for who, group in (("residents", arms), ("commuters", commuters)) for name, arm in group.items()])


# ------------------------------------------------------------------------------------------------ main


def compare(arms: dict, commuters: dict, agents: pd.DataFrame, archive: dict, srv: dict, mid: dict, out: Path):
    """The eight checks and the reports on loaded arms; returns the table of conditions."""
    checks = shared.Checks(out)
    check_off_equals_main(checks, arms, commuters)
    check_multisets(checks, arms)
    check_archive(checks, archive)
    check_households(checks, arms)
    check_srv(checks, srv)
    check_repeatable(checks, arms["on"], arms["on_again"])
    check_holders(checks, commuters)
    for number in range(1, 9):
        checks.table(f"check_{number}.csv", [row for row in checks.rows if row["check"] == number])
    report_day(checks, arms)
    report_counts(checks, arms)
    report_commuters(checks, commuters, agents, mid)
    report_commuters_by_holder(checks, commuters, agents, mid)
    report_arms(checks, arms, commuters)
    failed = [f"{row['check']}: {row['item']}" for row in checks.rows if not row["passed"]]
    summary = dict(checks=checks.rows, failed=failed, archive=archive, srv=srv,
                   input_sha256=arms["on"]["meta"].get("input_sha256"),
                   stored_results=arms["on"]["meta"].get("stored_results"),
                   commuter_mid_shares="first line of mid2023_cars_driven_to_work.csv")
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    LOG.info("%d conditions, failed: %s", len(checks.rows), failed or "none")
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--arms-dir", type=Path, required=True, help="folder with the arms of the household stage")
    parser.add_argument("--commuters-dir", type=Path, required=True, help="folder with the arms of the commuters")
    parser.add_argument("--agents", type=Path, required=True, help="agents.pkl of the replay of the commuters")
    parser.add_argument("--archive", type=Path, required=True, help="archive.json of project_archive.py")
    parser.add_argument("--srv", type=Path, required=True, help="check_6_srv.json of check_srv.py")
    parser.add_argument("--code-dir", type=Path, required=True, help="worktree of the branch")
    parser.add_argument("--output", type=Path, required=True, help="folder of the tables")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stdout)
    sys.path.insert(0, str(args.code_dir.resolve()))
    args.output.mkdir(parents=True, exist_ok=True)
    arms = {name: load_arm(args.arms_dir / name, name in SWITCHED_ARMS) for name in ARMS}
    commuters = {name: load_commuters(args.commuters_dir / name) for name in COMMUTER_ARMS}
    compare(arms, commuters, pd.read_pickle(args.agents), json.loads(args.archive.read_text(encoding="utf-8")),
            json.loads(args.srv.read_text(encoding="utf-8")), read_mid(args.code_dir), args.output)


if __name__ == "__main__":
    main()
