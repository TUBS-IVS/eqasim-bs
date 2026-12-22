#!/usr/bin/env python
"""Measure the home-to-home trips of the MiD weekday diaries, with and without the leg repairs (issue #375).

Reads the LOCAL raw MiD 2023 delivery and writes only aggregated counts (no survey record leaves the
machine). For each arm (delivery as is, return legs resolved, both repairs) the diaries go through
the functions the model uses: ``load_mid_wege``, ``trips.restrict_to_weekday_diary_legs``,
``trips.legs_kept_by_the_trip_build`` and ``trips.map_purpose``. A trip is home-to-home when it leads
home and starts at home, the first trip of a day starting at home as in the trip build.

A second table holds the two checks behind the repairs: whether the way home after a resolved return
leg is as long as the leg that had reached the place it returns to (against the leg directly before
the return), and how often an exact copy of a home leg occurs per survey mode.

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

from braunschweig.popsim import diary_facts, trips  # noqa: E402
from braunschweig.popsim.mid.donor import load_mid_wege  # noqa: E402
from braunschweig.popsim.mid.leg_repairs import HOME_CODE, RETURN_CODE  # noqa: E402

ARMS = {
    "delivery_as_is": {},
    "return_legs_resolved": {"return_legs_to_previous_origin": True},
    "both_repairs": {"return_legs_to_previous_origin": True, "drop_inserted_home_copies": True},
}


def measure(wege: pd.DataFrame) -> dict:
    """Aggregated trip counts of one arm over the weekday diaries the trip build keeps."""
    kept = trips.legs_kept_by_the_trip_build(
        trips.restrict_to_weekday_diary_legs(wege, log_tag="[home_to_home]"),
        exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    kept = trips.map_purpose(kept.sort_values(["H_ID", "P_ID", "W_ID"]))
    day = kept.groupby(["H_ID", "P_ID"], sort=False)
    home_to_home = kept["purpose"].eq("home") & day["purpose"].shift(1, fill_value="home").eq("home")
    weight, km = kept["W_GEW"].astype(float), diary_facts.validate_trip_length_km(
        kept["wegkm_imp"], log_tag="[home_to_home]")
    # Closed trip count of the day: a diary that does not end at home gets a return trip.
    closed = day.size() + (~day["purpose"].last().eq("home")).astype(int)
    return {
        "n_diaries": int(day.ngroups), "n_trips": len(kept), "n_home_to_home": int(home_to_home.sum()),
        "share_home_to_home_weighted": weight[home_to_home].sum() / weight.sum(),
        "share_km_home_to_home_weighted": (weight * km)[home_to_home].sum() / (weight * km).sum(),
        "n_trips_to_work": int(kept["purpose"].eq("work").sum()),
        "share_diaries_with_odd_trip_count": float((closed % 2 == 1).mean()),
        "mean_trips_per_mobile_diary": float(closed.mean()),
    }


#: Two leg lengths count as "as long as" each other within this ratio range.
SAME_LENGTH = (0.8, 1.25)


def _movement_legs(wege: pd.DataFrame) -> pd.DataFrame:
    kept = trips.legs_kept_by_the_trip_build(wege, exclude_rbw_legs=True, drop_leading_arrive_home_leg=True)
    return kept.sort_values(["H_ID", "P_ID", "W_ID"]).reset_index(drop=True)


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
                       code_next=day["W_ZWECK"].shift(-1))
    returns = legs[legs["W_ZWECK"].eq(RETURN_CODE)]
    then_home = returns[returns["km_reached"].notna() & returns["code_next"].eq(HOME_CODE)]
    differ = then_home[~(then_home["km_reached"] / then_home["km_before"]).between(*SAME_LENGTH)]
    rows = [("return_leg_is_last_of_day", "all", len(returns), float(returns["code_next"].isna().mean()))]
    for group, legs_of_group in (("all", then_home), ("the_two_lengths_differ", differ)):
        for name, column in (("place_returned_to", "km_reached"), ("place_before_the_return", "km_before")):
            share = (legs_of_group["km_next"] / legs_of_group[column]).between(*SAME_LENGTH).mean()
            rows.append((f"way_home_as_long_as_leg_to_{name}", group, len(legs_of_group), float(share)))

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
    parser.add_argument("--out-dir", required=True, type=Path, help="folder for the two CSVs (aggregates only)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    loaded = {arm: load_mid_wege(args.raw, **options) for arm, options in ARMS.items()}
    args.out_dir.mkdir(parents=True, exist_ok=True)
    _write(pd.DataFrame([{"arm": arm, **measure(wege)} for arm, wege in loaded.items()]),
           args.out_dir / "home_to_home_trips.csv", "Weekday diaries; unweighted except *_weighted (W_GEW).")
    _write(evidence(loaded["delivery_as_is"], loaded["return_legs_resolved"]),
           args.out_dir / "leg_repair_evidence.csv", "All reporting days without rbW records, unweighted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
