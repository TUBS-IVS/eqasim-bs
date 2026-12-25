"""Working-day-to-year factors of the residents' own travel from the MiD 2023 microdata (issue #838).

A resident-based value of the model (trips, person-km, ... per resident) describes one average working
day. For a yearly value it is multiplied by 365 and by

    factor = mean per person and day over ALL reporting days / mean over the model's working days

which this script estimates and writes to ``mid2023_annual_person_factors.csv``. Aggregates only; the
microdata are restricted and stay where they are.

**The model's working day** is the diary universe the synthetic plans are drawn from
(``braunschweig.popsim.diary_plan_match.build_realisable_pool`` under the production flags of
``configs/base_bs.yml``): Monday to Friday (``kernwo`` 1 to 3, ``seed.WEEKDAY_KERNWO``) without public
holidays (``exclude_holiday_plan_sources``), school holidays included; legs without the regular
professional trips (``exclude_rbw_legs``) and without a leading leg that arrives home
(``drop_leading_arrive_home_leg``).

**Every day is treated alike.** The rules for legs and diaries apply to all day types; only the day
filter differs. Per day type s (working day, Saturday, Sunday or public holiday):

    mean_s = share_mobile_s x mean of the mobile persons with a usable diary in s

because the plan build does the same: a person who was mobile but has no usable diary (not collected, only
regular professional trips, or emptied by the leading-leg rule) gets the diary of a mobile person, a
person who stayed at home keeps the empty day, and a person whose mobility is unknown is left out.
The mean over all days weights the day types with the persons' weight (``P_GEW``), which spreads the
reporting days over the whole year.

Distances are ``wegkm_imp`` and times ``wegmin_imp1`` (MiD's fully imputed columns, no missing codes);
the mode is ``hvm_imp`` through ``trips.MODE_BY_HVM``, the mapping of the plans. Two sets of legs: all, and
legs up to ``--maximum-leg-km`` (the model ends at its border and holds no long-distance travel).

Uncertainty: 95 % percentile interval of a bootstrap that redraws whole households (their members share
the reporting day and the weight). It does not know the MiD sampling strata, so it is approximate.

    python scripts/extract_mid_annual_person_factors.py --raw <MiD CSV directory> --source-commit <sha>
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.popsim.diary_facts import validate_trip_length_km  # noqa: E402
from braunschweig.popsim.diary_plan_match import MID_HOLIDAY, NO_DIARY_CODES  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.seed import ALL_REPORTING_KERNWO, WEEKDAY_KERNWO  # noqa: E402
from braunschweig.popsim.trips import legs_kept_by_the_trip_build, map_mode  # noqa: E402

logger = logging.getLogger(__name__)

TABLE_NAME = "mid2023_annual_person_factors.csv"
KEY = ["H_ID", "P_ID"]
#: Production values of configs/base_bs.yml, held together by tests/test_extract_mid_annual_person_factors.py.
EXCLUDE_HOLIDAY_PLAN_SOURCES = True
EXCLUDE_RBW_LEGS = True
DROP_LEADING_ARRIVE_HOME_LEG = True
PERSON_COLUMNS = KEY + ["P_GEW", "ST_WOTAG", "kernwo", "feiertag", "mobil", "anzwege1", "BLAND"]
LEG_COLUMNS = KEY + ["W_ID", "W_GEW", "W_RBW", "W_SO1", "W_ZWECK", "wegkm_imp", "wegmin_imp1", "hvm_imp"]
SATURDAY = 6  # ST_WOTAG
DAY_TYPES = ("working_day", "saturday", "sunday_or_public_holiday")
#: Name of the area -> MiD BLAND code (None = Germany).
AREAS = {"germany": None, "lower_saxony": 3}
QUANTITIES = {
    "trips": "trips", "person_km_all_modes": "km", "car_driver_km": "km", "car_passenger_km": "km",
    "public_transport_km": "km", "bicycle_km": "km", "walk_km": "km",
    "car_driver_trips": "trips", "car_passenger_trips": "trips", "public_transport_trips": "trips",
    "bicycle_trips": "trips", "walk_trips": "trips",
    "active_minutes": "minutes", "travel_minutes": "minutes",
}
#: Column prefix of the ``_km`` and ``_trips`` quantities -> mode of the plans.
MODES = {"car_driver": "car", "car_passenger": "car_passenger", "public_transport": "pt", "bicycle": "bicycle",
         "walk": "walk"}
#: A cell below this many persons is not published (the smallest committed cells here hold thousands).
MINIMUM_PERSONS_PER_CELL = 30


def day_type(persons: pd.DataFrame) -> np.ndarray:
    if not persons["kernwo"].isin(ALL_REPORTING_KERNWO).all():
        raise ValueError(f"unexpected kernwo codes: {sorted(set(persons['kernwo']) - set(ALL_REPORTING_KERNWO))}")
    holiday = (persons["feiertag"] == MID_HOLIDAY).to_numpy()
    working = persons["kernwo"].isin(WEEKDAY_KERNWO).to_numpy() & ~holiday
    saturday = (persons["ST_WOTAG"] == SATURDAY).to_numpy() & ~holiday
    return np.select([working, saturday], DAY_TYPES[:2], DAY_TYPES[2])


def leg_quantities(legs: pd.DataFrame, maximum_leg_km: float) -> pd.DataFrame:
    """One row per leg: the ``QUANTITIES`` for all legs, and again (``|capped``) for legs up to the maximum."""
    legs = map_mode(legs)
    km = validate_trip_length_km(legs["wegkm_imp"], log_tag="annual person factors")
    minutes = legs["wegmin_imp1"].astype(float)
    if km.isna().any() or minutes.isna().any() or not minutes.between(0, 24 * 60).all():
        raise ValueError("wegkm_imp / wegmin_imp1 must be complete, minutes within one day (missing code read?)")
    out = pd.DataFrame({"trips": 1.0, "person_km_all_modes": km}, index=legs.index)
    for name, mode in MODES.items():
        out[f"{name}_km"] = km.where(legs["mode"] == mode, 0.0)
        out[f"{name}_trips"] = (legs["mode"] == mode).astype(float)
    out["active_minutes"] = minutes.where(legs["mode"].isin(["walk", "bicycle"]), 0.0)
    out["travel_minutes"] = minutes
    capped = out.where(km <= maximum_leg_km, 0.0).add_suffix("|capped")
    return pd.concat([out, capped], axis=1)


def prepare(persons: pd.DataFrame, legs: pd.DataFrame, maximum_leg_km: float):
    """Persons with day type, diary state and day sums (as recorded, and with MiD's trip weight), and the counts."""
    counts = {"persons_in_file": len(persons)}
    invalid = persons["H_ID"] == 0  # person rows without a household row; the donor loader drops them too
    persons = persons[~invalid].reset_index(drop=True)
    counts["dropped_without_household"] = int(invalid.sum())
    if persons.duplicated(KEY).any() or not (persons["P_GEW"] > 0).all():
        raise ValueError("persons must be unique and carry a positive P_GEW")
    index = pd.MultiIndex.from_frame(persons[KEY])
    legs = legs[pd.MultiIndex.from_frame(legs[KEY]).isin(index)]
    kept = legs_kept_by_the_trip_build(legs, exclude_rbw_legs=EXCLUDE_RBW_LEGS,
                                       drop_leading_arrive_home_leg=DROP_LEADING_ARRIVE_HOME_LEG)
    counts["legs"], counts["legs_kept"] = len(legs), len(kept)
    values = leg_quantities(kept, maximum_leg_km)
    counts["legs_above_maximum_km"] = int((kept["wegkm_imp"] > maximum_leg_km).sum())
    groups = [kept["H_ID"], kept["P_ID"]]
    recorded = values.groupby(groups).sum().reindex(index, fill_value=0.0)
    # W_GEW raises the legs of persons with more trips than the diary holds; its level is constant otherwise.
    trip_weighted = values.mul(kept["W_GEW"], axis=0).groupby(groups).sum().reindex(index, fill_value=0.0)
    trip_weighted = trip_weighted.div(persons["P_GEW"].to_numpy(), axis=0)

    persons["day_type"] = day_type(persons)
    has_legs = recorded["trips"].to_numpy() > 0
    unknown = ~persons["mobil"].isin([0, 1]).to_numpy() | (persons["anzwege1"] == NO_DIARY_CODES[1]).to_numpy()
    immobile = (persons["mobil"] == 0).to_numpy() & ~unknown
    if (immobile & has_legs).any():
        raise ValueError(f"{int((immobile & has_legs).sum())} persons are coded immobile but have legs")
    persons["state"] = np.select([unknown, immobile, has_legs], ["unknown", "immobile", "diary"], "mobile_without_diary")
    counts.update({f"persons_{state}": int(n) for state, n in persons["state"].value_counts().items()})
    return persons, recorded.reset_index(drop=True), trip_weighted.reset_index(drop=True), counts


def components(persons: pd.DataFrame, values: pd.DataFrame) -> pd.DataFrame:
    """Weighted sums per household and day type, the additive parts of every mean (so a household can be redrawn)."""
    weight, state = persons["P_GEW"], persons["state"]
    parts = pd.DataFrame({"all": weight, "known": weight.where(state != "unknown", 0.0),
                          "mobile": weight.where(state.isin(["diary", "mobile_without_diary"]), 0.0),
                          "diary": weight.where(state == "diary", 0.0)})
    parts = pd.concat([parts, values.mul(weight.where(state == "diary", 0.0), axis=0)], axis=1)
    columns = []
    for name in DAY_TYPES:
        columns.append(parts.where(persons["day_type"] == name, 0.0).add_prefix(f"{name}/"))
    return pd.concat(columns, axis=1).groupby(persons["H_ID"]).sum()


def means(sums: np.ndarray, columns: list, names: list) -> tuple:
    """Day-type means (rows, day types, quantities), day shares and all-days means of rows of component sums."""
    position = {column: i for i, column in enumerate(columns)}

    def part(name):
        return np.stack([sums[:, position[f"{day}/{name}"]] for day in DAY_TYPES], axis=1)

    mobile_share = part("mobile") / part("known")
    by_day = np.stack([mobile_share if name == "share_mobile" else mobile_share * part(name) / part("diary")
                       for name in names], axis=2)
    day_share = part("all") / part("all").sum(axis=1, keepdims=True)
    return by_day, day_share, (by_day * day_share[:, :, None]).sum(axis=1)


@np.errstate(divide="ignore", invalid="ignore")  # a quantity absent on working days gets an empty factor, not a warning
def factors(persons, recorded, trip_weighted, area: str, repetitions: int, seed: int) -> tuple:
    names = [*recorded.columns, "share_mobile"]
    household = components(persons, recorded)
    data, columns = household.to_numpy(), list(household.columns)
    by_day, day_share, every = means(data.sum(axis=0, keepdims=True), columns, names)
    factor = (every / by_day[:, 0])[0]
    check_day, _, check = means(components(persons, trip_weighted).to_numpy().sum(axis=0, keepdims=True), columns, names)

    generator, draws = np.random.default_rng(seed), []
    for _ in range(repetitions):
        times_drawn = np.bincount(generator.integers(0, len(data), len(data)), minlength=len(data))
        draws.append(times_drawn @ data)
    drawn_day, _, drawn = means(np.array(draws), columns, names)
    low, high = np.quantile(drawn / drawn_day[:, 0], [0.025, 0.975], axis=0)

    used = persons[persons["state"] != "unknown"]
    n_all, n_working = len(used), int((used["day_type"] == DAY_TYPES[0]).sum())
    if min(used["day_type"].value_counts().reindex(DAY_TYPES, fill_value=0)) < MINIMUM_PERSONS_PER_CELL:
        raise ValueError(f"{area}: a day type holds fewer than {MINIMUM_PERSONS_PER_CELL} persons, not published")
    rows = []
    for i, name in enumerate(names):
        quantity, _, capped = name.partition("|")
        rows.append({
            "area": area, "legs": "up_to_maximum_km" if capped else "all", "quantity": quantity,
            "unit": "share" if quantity == "share_mobile" else f"{QUANTITIES[quantity]} per person and day",
            "persons_all_days": n_all, "persons_working_day": n_working,
            "households": used["H_ID"].nunique(),
            **{f"mean_{day}": by_day[0, d, i] for d, day in enumerate(DAY_TYPES)}, "mean_all_days": every[0, i],
            "factor": factor[i], "factor_ci95_low": low[i], "factor_ci95_high": high[i],
            "factor_with_trip_weight": (check / check_day[:, 0])[0, i],
        })
    return rows, dict(zip(DAY_TYPES, day_share[0].round(4).tolist()))


def header(args, counts: dict, day_shares: dict) -> str:
    lines = [
        "Source: MiD 2023 scientific-use microdata (SUF B1, infas/DLR/IVT/infas 360), restricted, files "
        "MiD2023_Personen.csv and MiD2023_Wege.csv; aggregates only.",
        f"Generated by scripts/extract_mid_annual_person_factors.py on {dt.date.today().isoformat()}, eqasim-bs "
        f"{args.source_commit}; definitions in the module docstring, use and limits in record mid2023_annual_person_factors.",
        "factor = mean_all_days / mean_working_day. Working day = Monday to Friday without public holidays (kernwo 1-3, "
        "feiertag 0), the diary universe of the synthetic plans. A measurement for reporting, not a validation.",
        f"Weight P_GEW. Legs without W_RBW 1 and without a leading leg that arrives home. Up to maximum = {args.maximum_leg_km:g} km.",
        f"Interval: 95 % percentiles of {args.repetitions} household bootstrap draws, seed {args.seed}.",
        "factor_with_trip_weight: point estimate with W_GEW on the legs instead of the legs as recorded (check only).",
        f"Weight shares of the day types: {day_shares}",
        f"Counts (unweighted): {counts}",
    ]
    return "".join(f"# {line}\n" for line in lines)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", type=Path, required=True, help="directory of MiD2023_Personen.csv and MiD2023_Wege.csv")
    parser.add_argument("--out-dir", type=Path, default=REPO / "eqasim-data/data/braunschweig/mid")
    parser.add_argument("--source-commit", required=True, help="eqasim-bs commit of the code, written to the header")
    parser.add_argument("--maximum-leg-km", type=float, default=100.0)
    parser.add_argument("--repetitions", type=int, default=500)
    parser.add_argument("--seed", type=int, default=838)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[mid_annual_person_factors] %(message)s")

    frames = []
    for name, columns in (("MiD2023_Personen.csv", PERSON_COLUMNS), ("MiD2023_Wege.csv", LEG_COLUMNS)):
        path = args.raw / name
        if not path.is_file():
            raise FileNotFoundError(f"MiD file not found: {path}")
        frames.append(pd.read_csv(path, sep=detect_csv_separator(path), usecols=columns, low_memory=False))
    persons, recorded, trip_weighted, counts = prepare(*frames, args.maximum_leg_km)
    logger.info("counts: %s", counts)

    rows, day_shares = [], {}
    for area, land in AREAS.items():
        chosen = np.ones(len(persons), bool) if land is None else (persons["BLAND"] == land).to_numpy()
        part = [frame[chosen].reset_index(drop=True) for frame in (persons, recorded, trip_weighted)]
        area_rows, day_shares[area] = factors(*part, area, args.repetitions, args.seed)
        rows += area_rows
    table = pd.DataFrame(rows)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out = args.out_dir / TABLE_NAME
    with open(out, "w", encoding="utf-8", newline="") as handle:
        handle.write(header(args, counts, day_shares))
        table.to_csv(handle, index=False, float_format="%.4f", lineterminator="\n")
    logger.info("wrote %s (%d rows)", out, len(table))


if __name__ == "__main__":
    main()
