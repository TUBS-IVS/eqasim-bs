#!/usr/bin/env python
"""Measure the home-to-home trips of the MiD weekday diaries, with and without the leg repairs (issue #375).

Reads the LOCAL raw MiD 2023 delivery and writes only aggregated counts (no survey record leaves the
machine). Arm by arm one more repair of ``mid.leg_repairs`` is switched on, in the order they run, with the
default bounds of ``popsim.stage.config_keys``. The diaries go through the functions the model uses:
``leg_repairs.repair_reported_legs``, ``trips.restrict_to_weekday_diary_legs``,
``trips.legs_kept_by_the_trip_build`` and ``trips.map_purpose``. A trip is home-to-home when it leads home
and starts at home, the first trip of a day starting at home as in the trip build.

A second table holds the checks behind the repairs: whether the way home after a resolved return leg is as
long as the leg that had reached the place it returns to (against the leg directly before the return); whether
a return leg straight after an arrival home is as long as that way home (against ordinary ways out); how
often an exact copy of a home leg occurs per survey mode; whether the timed one of two paper legs home copies
the way out; how many first legs lead home by hour of departure; how often the mode changes between two legs
home by the gap between them; whether the way home that begins a day ending with an evening arrival at work is as
long as that way to work (the night shift rule); and the length and duration of the legs that lack a way out against ordinary
ways out. A third table (``work_school_evidence.csv``) holds the checks behind the three rules for work and school
(issue #901, ADR-0316): between two legs with the same code, by the time between them, how often the mode changes
and, after a way there from home, how often the second leg is as long as the first one.

This counts SURVEY diaries weighted with ``W_GEW``, not the synthetic population, which re-weights
and re-draws them.

Example:
    python scripts/measure_home_to_home_trips.py --raw <mid2023_raw> --out-dir <folder>
"""
import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.calibration.work_time_classes import EVENING_ARRIVAL  # noqa: E402
from braunschweig.popsim import diary_facts, trips  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.mid.leg_repairs import (  # noqa: E402
    BUSINESS_CODE, BUSINESS_KM_COLUMN, BUSINESS_LEGS_COLUMN, EDUCATION_CODES, HOME_CODE, LEGS_REMOVED_COLUMN, OWN_WORKPLACE_CODE, PAPER_MODE, RETURN_CODE, STARTED_ELSEWHERE,
    repair_reported_legs)
from braunschweig.popsim.stage import config_keys  # noqa: E402

STEPS = (       # (arm, repairs added in this arm), in the order the repairs run
    ("delivery_as_is", {}),
    ("day_start_away", {"infer_day_start_away": True,
                        "day_start_away_before_hour": config_keys.DEFAULT_DAY_START_AWAY_BEFORE_HOUR}),
    ("night_shift_start", {"infer_day_start_from_night_shift": True}),
    ("return_legs_resolved", {"return_legs_to_previous_origin": True}),
    ("doubled_home_legs_dropped", {"drop_inserted_home_copies": True}),
    ("home_stages_merged", {"merge_home_stages": True,
                            "home_stage_max_gap_minutes": config_keys.DEFAULT_HOME_STAGE_MAX_GAP_MINUTES}),
    ("work_and_school_stages_merged", {
        "merge_work_and_school_stages": True,
        "work_school_stage_max_gap_minutes": config_keys.DEFAULT_WORK_SCHOOL_STAGE_MAX_GAP_MINUTES}),
    ("ways_home_recoded", {"recode_way_home_reported_as_work_or_school": True,
                           "way_home_min_stay_minutes": config_keys.DEFAULT_WAY_HOME_MIN_STAY_MINUTES}),
    ("business_trips_dropped", {"drop_business_legs_between_work_stays": True}),
    ("missing_ways_out_inserted", {"insert_missing_outbound_legs": True}),
)
#: The columns read (the delivery has about 190; the rest only costs memory).
COLUMNS = ("H_ID", "P_ID", "W_ID", "W_GEW", "MODE", "W_RBW", "kernwo", "W_SO1", "W_SO2", "W_SZS", "W_SZM", "W_AZS",
           "W_AZM", "W_FOLGETAG", "W_ZWECK", "wegkm_imp", "wegmin_imp1", "hvm_imp")


def measure(wege: pd.DataFrame) -> dict:
    """Aggregated trip counts of one arm over the weekday diaries the trip build keeps."""
    kept = trips.legs_kept_by_the_trip_build(
        trips.restrict_to_weekday_diary_legs(wege, log_tag="[home_to_home]"),
        exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    kept = trips.map_purpose(kept.sort_values(["H_ID", "P_ID", "W_ID"]))
    day = kept.groupby(["H_ID", "P_ID"], sort=False)
    home_to_home = kept["purpose"].eq("home") & day["purpose"].shift(1, fill_value="home").eq("home")
    # Work and education are one fixed place per person in the model, so such a trip has no length there either.
    same_place = {purpose: kept["purpose"].eq(purpose) & day["purpose"].shift(1).eq(purpose)
                  for purpose in ("work", "education")}
    weight, km = kept["W_GEW"].astype(float), diary_facts.validate_trip_length_km(
        kept["wegkm_imp"], log_tag="[home_to_home]")
    # Closed trip count of the day: a diary that does not end at home gets a return trip.
    closed = day.size() + (~day["purpose"].last().eq("home")).astype(int)
    return {
        "n_diaries": int(day.ngroups), "n_trips": len(kept), "n_home_to_home": int(home_to_home.sum()),
        "share_home_to_home_weighted": weight[home_to_home].sum() / weight.sum(),
        "share_km_home_to_home_weighted": (weight * km)[home_to_home].sum() / (weight * km).sum(),
        "n_work_to_work": int(same_place["work"].sum()), "n_education_to_education": int(same_place["education"].sum()),
        "share_km_work_to_work_weighted": (weight * km)[same_place["work"]].sum() / (weight * km).sum(),
        "n_trips_to_work": int(kept["purpose"].eq("work").sum()),
        "share_diaries_with_odd_trip_count": float((closed % 2 == 1).mean()),
        "mean_trips_per_mobile_diary": float(closed.mean()),
    }


#: Two leg lengths count as "as long as" each other within this ratio range.
SAME_LENGTH = (0.8, 1.25)


def _movement_legs(wege: pd.DataFrame) -> pd.DataFrame:
    kept = trips.legs_kept_by_the_trip_build(wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    return kept.sort_values(["H_ID", "P_ID", "W_ID"]).reset_index(drop=True)


def later_evidence(legs: pd.DataFrame, doubled_dropped: pd.DataFrame, merged: pd.DataFrame) -> pd.DataFrame:
    """The checks behind the rules on day start, untimed doubles, stages and missing ways out, as in ``evidence``."""
    person, home = ["H_ID", "P_ID"], [HOME_CODE, RETURN_CODE]
    rows = []

    def prepared(table):
        table = _movement_legs(table)
        for name, hour, minute in (("departure", "W_SZS", "W_SZM"), ("arrival", "W_AZS", "W_AZM")):
            table[name] = trips.mid_time_seconds(table, hour, minute).astype(float) / 60
        table["home"], table["first"] = table["W_ZWECK"].isin(home), ~table.duplicated(person)
        day = table.groupby(person, sort=False)
        for column in ("home", "wegkm_imp", "hvm_imp", "arrival"):
            table[f"{column}_1"], table[f"{column}_2"] = day[column].shift(1), day[column].shift(2)
        return table

    first = prepared(legs)
    first = first[first["first"] & first["W_SO1"].eq(1)]
    for low, high in ((0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 24)):
        hour = first[first["departure"].between(60 * low, 60 * high, inclusive="left")]
        rows.append(("first_leg_of_a_day_started_at_home_leads_home", f"hour_{low}_to_{high}", len(hour), hour["home"].mean()))

    paper = prepared(legs)
    paper = paper[paper["MODE"].eq(PAPER_MODE) & paper["home"] & paper["home_1"].eq(True) & paper["home_2"].eq(False)]
    timed, timed_1 = paper["arrival"].notna(), paper["arrival_1"].notna()
    for group, chosen, suffix in (("second_untimed", timed_1 & ~timed, "_1"), ("first_untimed", timed & ~timed_1, "")):
        pair = paper[chosen]
        for name, other in (("timed_leg", suffix), ("untimed_leg", "" if suffix else "_1")):
            same = pair["wegkm_imp" + other].eq(pair["wegkm_imp_2"]) & pair["hvm_imp" + other].eq(pair["hvm_imp_2"])
            rows.append((f"{name}_of_two_paper_home_legs_copies_the_way_out", group, len(pair), same.mean()))

    stage = prepared(doubled_dropped)
    stage = stage[stage["home"] & stage["home_1"].eq(True)]
    gap = stage["departure"] - stage["arrival_1"]
    for low, high in ((0, 1), (1, 6), (6, 11), (11, 21), (21, 31), (31, 61), (61, 1440)):
        near = stage[gap.between(low, high, inclusive="left")]
        rows.append(("mode_changes_between_two_home_legs", f"gap_{low}_to_{high - 1}_min", len(near),
                     near["hvm_imp"].ne(near["hvm_imp_1"]).mean()))

    left = prepared(merged)
    lacking = left["home"] & (left["first"] | left["home_1"].eq(True))
    ordinary = ~left["home"] & left["first"]
    for mode in sorted(left["hvm_imp"].unique()):
        for name, chosen in (("lacks_way_out", lacking), ("ordinary_first_way_out", ordinary)):
            group = left[chosen & left["hvm_imp"].eq(mode)]
            for column in ("wegkm_imp", "wegmin_imp1"):
                rows.append((f"median_{column}_of_{name}", f"hvm_{mode}", len(group), group[column].median()))
    return pd.DataFrame(rows, columns=["check", "group", "n", "value"])


def night_shift_evidence(raw: pd.DataFrame, day_start_inferred: pd.DataFrame) -> pd.DataFrame:
    """The checks behind the night shift rule, as in ``evidence``: diaries whose last leg reaches the own workplace in
    the evening. ``day_start_inferred`` is the table before the rule, ``raw`` separates the reported day starts."""
    person, rows = ["H_ID", "P_ID"], []
    kept = trips.legs_kept_by_the_trip_build(day_start_inferred, exclude_rbw_legs=True, drop_leading_arrive_home_leg=False)
    kept = kept.sort_values([*person, "W_ID"])
    for name, hour, minute in (("departure", "W_SZS", "W_SZM"), ("arrival", "W_AZS", "W_AZM")):
        kept[name] = trips.mid_time_seconds(kept, hour, minute).astype(float) / 60
    first, last = kept[~kept.duplicated(person)], kept[~kept.duplicated(person, keep="last")]
    days = first[[*person, "W_ID", "W_ZWECK", "W_SO1", "wegkm_imp", "departure"]].merge(
        last[[*person, "W_ID", "W_ZWECK", "wegkm_imp", "arrival"]], on=person, suffixes=("", "_last"), validate="1:1")
    days = days.merge(raw[[*person, "W_ID", "W_SO1"]].rename(columns={"W_SO1": "reported_start"}),
                      on=[*person, "W_ID"], how="left", validate="1:1")
    evening = days["W_ZWECK_last"].eq(OWN_WORKPLACE_CODE) & days["arrival"].between(*EVENING_ARRIVAL)
    home, elsewhere = days["W_ZWECK"].isin([HOME_CODE, RETURN_CODE]), days["W_SO1"].eq(STARTED_ELSEWHERE)
    same = (days["wegkm_imp"] / days["wegkm_imp_last"]).between(*SAME_LENGTH)
    several = days["W_ID"].ne(days["W_ID_last"])
    for group, chosen in (("way_home_not_reported_as_started_elsewhere", home & ~elsewhere),
                          ("way_home_reported_as_started_elsewhere", home & days["reported_start"].eq(STARTED_ELSEWHERE)),
                          ("other_first_leg", ~home & ~elsewhere & several)):
        rows.append(("first_leg_as_long_as_the_evening_way_to_work", group, int((evening & chosen).sum()),
                     same[evening & chosen].mean()))
    for name, chosen in (("evening_arrival_at_work_last", evening), ("other", ~evening)):
        for low, high in ((4, 6), (6, 7), (7, 8), (8, 10), (10, 24)):
            hour = days[chosen & ~elsewhere & several & days["departure"].between(60 * low, 60 * high, inclusive="left")]
            rows.append((f"first_leg_leads_home_day_ends_with_{name}", f"hour_{low}_to_{high}", len(hour),
                         hour["W_ZWECK"].isin([HOME_CODE, RETURN_CODE]).mean()))
    return pd.DataFrame(rows, columns=["check", "group", "n", "value"])


def work_school_evidence(merged: pd.DataFrame) -> pd.DataFrame:
    """The checks behind the rules for work and school, weekday diaries before these rules (one row per code and gap)."""
    legs = _movement_legs(trips.restrict_to_weekday_diary_legs(merged, log_tag="[home_to_home]"))
    day = legs.groupby(["H_ID", "P_ID"], sort=False)
    gap = (trips.mid_time_seconds(legs, "W_SZS", "W_SZM").astype(float)
           - trips.mid_time_seconds(legs, "W_AZS", "W_AZM").astype(float).groupby(
               [legs["H_ID"], legs["P_ID"]], sort=False).shift(1)) / 60 % 1440
    code, before, following = legs["W_ZWECK"], day["W_ZWECK"].shift(1), day["W_ZWECK"].shift(-1)
    home = [HOME_CODE, RETURN_CODE]
    from_home = (day.cumcount().eq(1) & day["W_SO1"].shift(1).ne(STARTED_ELSEWHERE)) | day["W_ZWECK"].shift(2).isin(home)
    same_mode = legs["hvm_imp"].eq(day["hvm_imp"].shift(1))
    same_way = (legs["wegkm_imp"] / day["wegkm_imp"].shift(1)).between(*SAME_LENGTH) & same_mode
    rows = []
    for name, codes in (("own_workplace", [OWN_WORKPLACE_CODE]), ("business", [BUSINESS_CODE]), ("school", list(EDUCATION_CODES))):
        again = code.isin(codes) & code.eq(before)
        for low, high in ((0, 6), (6, 11), (11, 21), (21, 31), (31, 61), (61, 121), (121, 181), (181, 240), (240, 300),
                          (300, 360), (360, 1440)):
            near = again & gap.between(low, high, inclusive="left")
            candidate = near & from_home & ~following.isin(home)
            rows.append({"second_leg_to": name, "minutes_from": low, "minutes_below": high, "n": int(near.sum()),
                         "share_with_another_mode": (~same_mode)[near].mean(),
                         "n_from_home_and_no_way_home_after": int(candidate.sum()),
                         "share_of_those_as_long_as_the_way_there_same_mode": same_way[candidate].mean(),
                         "share_of_those_last_of_the_day": following.isna()[candidate].mean()})
    return pd.DataFrame(rows)


def evidence(raw: pd.DataFrame, resolved: pd.DataFrame) -> pd.DataFrame:
    """The two checks of the module docstring as (check, group, n, value) rows, all reporting days."""
    legs = _movement_legs(raw)
    first = ~legs.duplicated(["H_ID", "P_ID"])
    km_reached, places = [], []         # per leg: length of the leg that had reached the place returned to
    for code, km, is_first in zip(legs["W_ZWECK"], legs["wegkm_imp"], first):
        places = [] if is_first or code == HOME_CODE else places
        if code == RETURN_CODE:
            places = places[:-1]
        elif code != HOME_CODE:
            places = places + [km]
        km_reached.append(places[-1] if code == RETURN_CODE and places else float("nan"))
    day = legs.groupby(["H_ID", "P_ID"], sort=False)
    legs = legs.assign(km_reached=km_reached, km_before=day["wegkm_imp"].shift(1), km_next=day["wegkm_imp"].shift(-1),
                       code_next=day["W_ZWECK"].shift(-1), code_before=day["W_ZWECK"].shift(1),
                       left_before=day["W_ZWECK"].shift(2))
    returns = legs[legs["W_ZWECK"].eq(RETURN_CODE)]
    then_home = returns[returns["km_reached"].notna() & returns["code_next"].eq(HOME_CODE)]
    differ = then_home[~(then_home["km_reached"] / then_home["km_before"]).between(*SAME_LENGTH)]
    rows = [("return_leg_is_last_of_day", "all", len(returns), float(returns["code_next"].isna().mean()))]
    for group, legs_of_group in (("all", then_home), ("the_two_lengths_differ", differ)):
        for name, column in (("place_returned_to", "km_reached"), ("place_before_the_return", "km_before")):
            share = (legs_of_group["km_next"] / legs_of_group[column]).between(*SAME_LENGTH).mean()
            rows.append((f"way_home_as_long_as_leg_to_{name}", group, len(legs_of_group), float(share)))

    # A return leg straight after an arrival at home, against ordinary ways out from home.
    after_home = legs[legs["code_before"].eq(HOME_CODE) & legs["left_before"].notna()
                      & ~legs["left_before"].isin([HOME_CODE, RETURN_CODE])]
    for group, chosen in (("return_leg", after_home["W_ZWECK"].eq(RETURN_CODE)),
                          ("ordinary_way_out", ~after_home["W_ZWECK"].isin([HOME_CODE, RETURN_CODE]))):
        share = (after_home["wegkm_imp"] / after_home["km_before"])[chosen].between(*SAME_LENGTH).mean()
        rows.append(("leg_after_an_arrival_home_as_long_as_that_way_home", group, int(chosen.sum()), float(share)))

    legs = _movement_legs(resolved)
    before = legs.groupby(["H_ID", "P_ID"], sort=False)[["W_ZWECK", "wegkm_imp", "hvm_imp"]].shift(1)
    copy = (legs["W_ZWECK"].eq(HOME_CODE) & before["W_ZWECK"].isin([HOME_CODE, RETURN_CODE])
            & legs["wegkm_imp"].eq(before["wegkm_imp"]) & legs["hvm_imp"].eq(before["hvm_imp"]))
    for mode, copies in copy.groupby(legs["MODE"]):
        rows.append(("exact_home_leg_copies_share_of_legs", f"MODE_{mode}", len(copies), float(copies.mean())))
    return pd.DataFrame(rows, columns=["check", "group", "n", "value"])


def _write(table: pd.DataFrame, path: Path, note: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# Source: MiD 2023 B1 Wege (local raw delivery); aggregates only. Generated by "
                     "scripts/measure_home_to_home_trips.py.\n")
        handle.write(f"# {note}\n")
        table.to_csv(handle, index=False, lineterminator="\n")
    print(table.to_string())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", required=True, type=Path, help="directory with MiD2023_Wege.csv (local only)")
    parser.add_argument("--out-dir", required=True, type=Path, help="folder for the three CSVs (aggregates only)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    path = args.raw / "MiD2023_Wege.csv"
    wege = pd.read_csv(path, sep=detect_csv_separator(path), usecols=list(COLUMNS))
    results, tables = [], {}
    for arm, added in STEPS:
        # One step after the other gives the table all steps give together: this IS their order.
        wege = repair_reported_legs(wege, **added).drop(
            columns=[LEGS_REMOVED_COLUMN, BUSINESS_LEGS_COLUMN, BUSINESS_KM_COLUMN], errors="ignore")
        results.append({"arm": arm, **measure(wege)})
        tables[arm] = wege
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _write(pd.DataFrame(results), args.out_dir / "home_to_home_trips.csv",
           "Weekday diaries; each arm adds one repair to the arm above; unweighted except *_weighted (W_GEW).")
    checks = [evidence(tables["delivery_as_is"], tables["return_legs_resolved"]),
              later_evidence(tables["delivery_as_is"], tables["doubled_home_legs_dropped"], tables["home_stages_merged"]),
              night_shift_evidence(tables["delivery_as_is"], tables["day_start_away"])]
    _write(pd.concat(checks, ignore_index=True),
           args.out_dir / "leg_repair_evidence.csv", "All reporting days without rbW records, unweighted.")
    _write(work_school_evidence(tables["home_stages_merged"]), args.out_dir / "work_school_evidence.csv",
           "Weekday diaries after the repairs of ADR-0279 that run before these rules, unweighted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
