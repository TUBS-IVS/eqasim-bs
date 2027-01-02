"""When does the added way home start on days that end with a dropped business trip (ADR-0316)?

Two arms on the MiD weekday diaries with a trip to work: rule 8 off and on, all other rules on. The dwell model and
the trip build are the ones of the production configuration (empirical dwell). Each diary stands for one person.
Days kept open for an overnight trip (ADR-0214) get no way home, as in production. Aggregates only.

    python closing_way_home.py --raw <mid2023_raw> --out-dir <folder>
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.getcwd())

from braunschweig.popsim import trips, trips_stage  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.mid.leg_repairs import repair_reported_legs  # noqa: E402
from braunschweig.popsim.overnight_open_end import load_overnight_answers  # noqa: E402
from braunschweig.popsim.stage.config_keys import DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE  # noqa: E402

COLUMNS = ["H_ID", "P_ID", "W_ID", "MODE", "W_RBW", "kernwo", "W_SO1", "W_SO2", "W_SZS", "W_SZM", "W_AZS", "W_AZM",
           "W_FOLGETAG", "W_ZWECK", "wegkm_imp", "wegmin_imp1", "hvm_imp", "HP_ALTER"]
BEFORE = dict(infer_day_start_away=True, day_start_away_before_hour=4, infer_day_start_from_night_shift=True,
              return_legs_to_previous_origin=True, drop_inserted_home_copies=True, merge_home_stages=True,
              home_stage_max_gap_minutes=10, merge_work_and_school_stages=True, work_school_stage_max_gap_minutes=10,
              recode_way_home_reported_as_work_or_school=True, way_home_min_stay_minutes=240,
              insert_missing_outbound_legs=True)
PERSON = ["H_ID", "P_ID"]
SEED = 1234


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()
    path = args.raw / "MiD2023_Wege.csv"
    wege = pd.read_csv(path, sep=detect_csv_separator(path), usecols=COLUMNS)
    wege = wege[wege["kernwo"].isin(trips.WEEKDAY_DIARY_KERNWO)]
    wege = wege[wege["W_ZWECK"].isin([1, 2]).groupby([wege["H_ID"], wege["P_ID"]]).transform("any")].reset_index(drop=True)
    tables = {arm: repair_reported_legs(wege, **BEFORE, drop_business_legs_between_work_stays=arm == "on") for arm in ("off", "on")}
    ends = tables["on"].loc[tables["on"]["reported_stay_minutes"].gt(0), PERSON + ["reported_stay_minutes"]]
    rules = dict(exclude_rbw_legs=True, drop_leading_arrive_home_leg=True, mid_day_placement="next_day_flag")
    persons = {name: frame.drop_duplicates().assign(source_H_ID=lambda f: f["H_ID"], source_P_ID=lambda f: f["P_ID"]).reset_index(
        drop=True).rename_axis("person_id").reset_index() for name, frame in (("all", wege[PERSON]), ("affected", ends[PERSON]))}
    answers = load_overnight_answers(args.raw, max_no_answer_share=DEFAULT_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE)
    home, rows = {}, []
    for arm, table in tables.items():
        model = trips_stage.build_closure_dwell_model(
            persons["all"], table, closure_dwell_model="empirical", random_seed=SEED, **rules)
        built, _report = trips.build_validated_trip_table(
            persons["affected"], table, random_seed=SEED, resample=False, dwell_model=model,
            open_end_donors=trips_stage.build_open_end_donors(table, answers), **rules)
        home[arm] = built[built["is_synthetic_closure"]].set_index("person_id")["departure_time"] / 3600
        counts = dict(model.report)
        if arm == "on":
            work = built[~built["is_synthetic_closure"]].groupby("person_id").last()
            reported_end = work["arrival_time"] / 3600 + work["reported_stay_minutes"] / 60
        for name in ("n_draws", "n_fallback_purpose_marginal", "n_fallback_global", "n_reported_stay", "n_fallback_reported_stay", "n_capped"):
            rows.append({"group": "draws", "measure": name, "arm": arm, "value": counts[name]})
    both = pd.concat(home, axis=1).dropna().join(reported_end.rename("end"))
    for group, chosen in (("all", both["end"].notna()), ("end_before_18", both["end"] < 18),
                          ("end_18_to_22", both["end"].between(18, 22, inclusive="left")), ("end_from_22", both["end"] >= 22)):
        for arm in ("off", "on"):
            hours = both.loc[chosen, arm]
            for measure, value in (("days", len(hours)), ("median_hour", round(hours.median(), 2)),
                                   ("after_midnight", int((hours >= 24).sum())), ("after_3_o_clock", int((hours >= 27).sum())),
                                   ("before_the_reported_end", int((hours < both.loc[chosen, "end"]).sum()))):
                rows.append({"group": group, "measure": measure, "arm": arm, "value": value})
    result = pd.DataFrame(rows).pivot_table(index=["group", "measure"], columns="arm", values="value", sort=False).reset_index()
    with (args.out_dir / "closing_way_home.csv").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("# MiD 2023 B1 weekday diaries that end with a business trip between two stays at work; start of the added way home\n")
        handle.write("# in hours, without (off) and with (on) rule 8 of ADR-0316; end_* = last reported arrival at work. Unweighted.\n")
        result.to_csv(handle, index=False, lineterminator="\n")
    print(result.to_string())


if __name__ == "__main__":
    main()
