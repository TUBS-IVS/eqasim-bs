"""Working-day-to-year factors of the residents' own travel from the MiD 2023 microdata (issue #838).

A resident-based value of the model (trips, person-km, ... per resident) describes one average working
day. For a yearly value it is multiplied by 365 and by

    factor = mean per person and day over ALL reporting days / mean over the model's working days

which this script estimates and writes to ``mid2023_annual_person_factors.csv``. Aggregates only; the
microdata are restricted and stay where they are.

**The working day of the denominator** is the diary universe the synthetic plans are drawn from
(``braunschweig.popsim.diary_plan_match.build_realisable_pool`` under the production flags): Monday to Friday
(``kernwo`` 1 to 3, ``seed.WEEKDAY_KERNWO``) without public holidays, school holidays included. The controls of the
population steer participation to Tuesday to Thursday outside school holidays (ADR-0106, "Universe statement"), and
MiD does not mark school holidays. So the factors over Tuesday to Thursday (``kernwo`` 2) stand beside as a sensitivity.

**The legs are those of the plans:** loaded with the production leg repairs (``mid.donor.load_mid_wege``, ADR-0279),
without the regular professional trips (``exclude_rbw_legs``) and without a leading leg that arrives home
(``drop_leading_arrive_home_leg``). All flags are read from ``--config``.

**Every day is treated alike.** These rules apply to all day types; only the day filter differs. Per day type s
(working day, Saturday, Sunday or public holiday):

    mean_s = share_mobile_s x mean of the mobile persons with a usable diary in s

because the plan build does the same: a person who was mobile but has no usable diary (not collected, only
regular professional trips, or emptied by the leading-leg rule) gets the diary of a mobile person, a
person who stayed at home keeps the empty day, and a person whose mobility is unknown is left out.
The mean over all days weights the day types with the persons' weight (``P_GEW``), which spreads the
reporting days over the whole year.

Distances are ``wegkm_imp`` and times ``wegmin_imp1`` (MiD's fully imputed columns, no missing codes);
the mode is ``hvm_imp`` through ``trips.MODE_BY_HVM``, the mapping of the plans: the main mode, so a walk to a
stop is no walk here.

**Long trips.** The model cuts a trip at its border and keeps the inner part. Three readings of the MiD legs:
``all`` (whole length), ``up_to_X_km`` (longer legs left out) and ``first_X_km`` (longer legs counted once, with their
first X km and the same share of their minutes). X is an ASSUMPTION; MiD does not tell where a trip crosses the border.

**Strolls.** The model keeps a stroll or dog walk that is not out-and-back at its start (ADR-0207), so the run archive
holds its trip with about 0 m and no travel time, while MiD records its length. The readings ``<reading>_strolls_at_start``
count such a leg as a trip without km and minutes. They fit indicators that sum the distances and times of the run archive.
The rules are the model's own: a leg with the detail code of a stroll is one (``purpose_subtype.drop_loop_legs``); for a
leisure leg on foot or by bicycle without a detail code the model draws it with the probability of its cell
(``loops.estimate_loop_probabilities``, estimated on weekdays and ASSUMED to hold on every day), so its km and minutes
count with one minus this probability, the expected value of the draw. The way on from a stroll keeps its length. These
readings hold only the quantities the rule can change (``STROLL_QUANTITIES``).

Uncertainty: 95 % percentile interval of a bootstrap that redraws whole households (their members share
the reporting day). It does not know the MiD sampling strata, so it is approximate.

    python scripts/extract_mid_annual_person_factors.py --raw <MiD CSV directory> --source-commit <sha>
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import yaml

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.popsim.diary_facts import validate_trip_length_km  # noqa: E402
from braunschweig.popsim.diary_plan_match import MID_HOLIDAY, NO_DIARY_CODES  # noqa: E402
from braunschweig.popsim.distance_distributions import _build_preceding_purpose  # noqa: E402
from braunschweig.popsim.mid.csv_format import detect_csv_separator  # noqa: E402
from braunschweig.popsim.mid.donor import load_mid_wege  # noqa: E402
from braunschweig.popsim.purpose_subtype import (  # noqa: E402
    LEISURE_ZWECK, LOOP_MODES, drop_loop_legs, mark_diary_returns, tt_band)
from braunschweig.popsim.seed import ALL_REPORTING_KERNWO, WEEKDAY_KERNWO  # noqa: E402
from braunschweig.popsim.stage.config_keys import (  # noqa: E402
    KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS, KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    mid_leg_repair_options)
from braunschweig.popsim.trips import (  # noqa: E402
    legs_kept_by_the_trip_build, map_mode, map_purpose, mid_travel_time_seconds)
from braunschweig.synthesis.locations.secondary_chainsolvers.loops import (  # noqa: E402
    LoopProbabilities, estimate_loop_probabilities)

logger = logging.getLogger(__name__)

TABLE_NAME = "mid2023_annual_person_factors.csv"
KEY = ["H_ID", "P_ID"]
FLAG_PREFIX = "braunschweig.population.popsim."
PERSON_COLUMNS = KEY + ["P_GEW", "ST_WOTAG", "kernwo", "feiertag", "mobil", "anzwege1", "BLAND"]
LEG_COLUMNS = KEY + ["W_ID", "W_GEW", "W_RBW", "W_SO1", "W_ZWECK", "W_ZWD", "wegkm_imp", "wegmin_imp1", "hvm_imp",
                     "W_SZS", "W_SZM", "W_AZS", "W_AZM"]
SATURDAY = 6  # ST_WOTAG
DAY_TYPES = ("working_day", "saturday", "sunday_or_public_holiday")  # together all days
TUESDAY_TO_THURSDAY = "tuesday_to_thursday"  # part of working_day, the second denominator
TUESDAY_TO_THURSDAY_KERNWO = 2
DAY_GROUPS = (*DAY_TYPES, TUESDAY_TO_THURSDAY)
#: Name of the area -> MiD BLAND code (None = Germany).
AREAS = {"germany": None, "lower_saxony": 3}
QUANTITIES = {
    "trips": "trips", "person_km_all_modes": "km", "car_driver_km": "km", "car_passenger_km": "km",
    "public_transport_km": "km", "bicycle_km": "km", "walk_km": "km",
    "car_driver_trips": "trips", "car_passenger_trips": "trips", "public_transport_trips": "trips",
    "bicycle_trips": "trips", "walk_trips": "trips", "individual_motorised_trips": "trips",
    "active_minutes": "minutes", "travel_minutes": "minutes",
}
#: Column prefix of the ``_km`` and ``_trips`` quantities -> mode of the plans.
MODES = {"car_driver": "car", "car_passenger": "car_passenger", "public_transport": "pt", "bicycle": "bicycle",
         "walk": "walk"}
STROLLS_AT_START = "_strolls_at_start"  # suffix of the readings in which a collapsed stroll has no km and minutes
STROLL_QUANTITIES = ("person_km_all_modes", "bicycle_km", "walk_km", "active_minutes", "travel_minutes")
#: A cell below this many persons is not published (the smallest committed cells here hold thousands).
MINIMUM_PERSONS_PER_CELL = 30


def day_type(persons: pd.DataFrame) -> np.ndarray:
    if not persons["kernwo"].isin(ALL_REPORTING_KERNWO).all():
        raise ValueError(f"unexpected kernwo codes: {sorted(set(persons['kernwo']) - set(ALL_REPORTING_KERNWO))}")
    holiday = (persons["feiertag"] == MID_HOLIDAY).to_numpy()
    working = persons["kernwo"].isin(WEEKDAY_KERNWO).to_numpy() & ~holiday
    saturday = (persons["ST_WOTAG"] == SATURDAY).to_numpy() & ~holiday
    return np.select([working, saturday], DAY_TYPES[:2], DAY_TYPES[2])


def share_at_its_start(legs: pd.DataFrame, probabilities: LoopProbabilities) -> pd.Series:
    """Per leg (``mode`` set) the probability that the model leaves it at its start as a stroll: 1 or 0 with a detail code,
    the probability of its cell without one, 0 for an out-and-back stroll and for every other leg."""
    diary = legs.assign(following_purpose=map_purpose(legs)["purpose"])
    diary = mark_diary_returns(diary.assign(preceding_purpose=_build_preceding_purpose(diary)))
    kept, _ = drop_loop_legs(diary, log_tag="[mid_annual_person_factors]")
    share = pd.Series((~legs.index.isin(kept.index)).astype(float), index=legs.index)
    open_legs = diary[diary["W_ZWECK"].isin(LEISURE_ZWECK) & diary["mode"].isin(LOOP_MODES) & diary["W_ZWD"].notna()
                      & ~diary["W_ZWD"].isin(probabilities.labelled_codes)
                      & ~(diary["starts_at_home"] & diary["way_home_follows"])]
    if open_legs.empty:
        return share
    seconds = mid_travel_time_seconds(open_legs, log_tag="[mid_annual_person_factors]")
    bands = seconds.fillna(open_legs["wegmin_imp1"].astype(float) * 60).map(tt_band)
    cells = list(zip(open_legs["mode"], bands.astype(int), open_legs["starts_at_home"].astype(bool),
                     open_legs["way_home_follows"].astype(bool)))
    from_marginal = sum(cell not in probabilities.cells for cell in cells)
    share.loc[open_legs.index] = [probabilities.cells.get(cell, probabilities.marginal[cell[0]]) for cell in cells]
    logger.info("strolls among the leisure legs without a detail code: %d legs, %.0f expected; probability of the own cell "
                "%d (%.1f%%), of the mode %d (%.1f%%)", len(cells), share.loc[open_legs.index].sum(),
                len(cells) - from_marginal, 100 * (1 - from_marginal / len(cells)), from_marginal,
                100 * from_marginal / len(cells))
    return share


def leg_quantities(legs: pd.DataFrame, limit_km: float, truncations_km: list, probabilities) -> pd.DataFrame:
    """One row per leg and one column ``<reading>|<quantity>`` per reading of the long legs (module docstring)."""
    legs = map_mode(legs)
    km = validate_trip_length_km(legs["wegkm_imp"], log_tag="annual person factors")
    minutes = legs["wegmin_imp1"].astype(float)
    if km.isna().any() or minutes.isna().any() or not minutes.between(0, 24 * 60).all():
        raise ValueError("wegkm_imp / wegmin_imp1 must be complete, minutes within one day (missing code read?)")
    ones = pd.Series(1.0, index=legs.index)
    within = (km <= limit_km).astype(float)
    readings = {"all": (ones, ones), f"up_to_{limit_km:g}_km": (within, within)}
    for truncation in truncations_km:
        readings[f"first_{truncation:g}_km"] = (ones, (truncation / km).clip(upper=1.0))
    with_strolls = [reading for reading in readings if not reading.startswith("first_") or reading == f"first_{limit_km:g}_km"]
    moves = 1.0 - share_at_its_start(legs, probabilities)
    readings.update({reading + STROLLS_AT_START: (readings[reading][0], readings[reading][1] * moves)
                     for reading in with_strolls})
    out = {}
    for reading, (count, part) in readings.items():
        def add(quantity, values, chosen=ones):
            if quantity in STROLL_QUANTITIES or not reading.endswith(STROLLS_AT_START):
                out[f"{reading}|{quantity}"] = values * chosen

        add("trips", count)
        add("person_km_all_modes", km * part)
        for name, mode in MODES.items():
            add(f"{name}_km", km * part, legs["mode"] == mode)
            add(f"{name}_trips", count, legs["mode"] == mode)
        add("individual_motorised_trips", count, legs["mode"].isin(["car", "car_passenger"]))
        add("active_minutes", minutes * part, legs["mode"].isin(["walk", "bicycle"]))
        add("travel_minutes", minutes * part)
    return pd.DataFrame(out)


def prepare(persons: pd.DataFrame, legs: pd.DataFrame, leg_rules: dict, limit_km: float, truncations_km: list,
            probabilities: LoopProbabilities):
    """Persons with day type, diary state and day sums (as recorded, and with MiD's trip weight), and the counts."""
    counts = {"persons_in_file": len(persons)}
    invalid = persons["H_ID"] == 0  # person rows without a household row; the donor loader drops them too
    persons = persons[~invalid].reset_index(drop=True)
    counts["dropped_without_household"] = int(invalid.sum())
    if persons.duplicated(KEY).any() or not (persons["P_GEW"] > 0).all():
        raise ValueError("persons must be unique and carry a positive P_GEW")
    index = pd.MultiIndex.from_frame(persons[KEY])
    legs = legs[pd.MultiIndex.from_frame(legs[KEY]).isin(index)]
    kept = legs_kept_by_the_trip_build(legs, **leg_rules)
    counts["legs_loaded"], counts["legs_kept"] = len(legs), len(kept)
    values = leg_quantities(kept, limit_km, truncations_km, probabilities)
    whole, reduced = values["all|person_km_all_modes"], values[f"all{STROLLS_AT_START}|person_km_all_modes"]
    counts["strolls_at_start_by_detail_code"] = int(((whole > 0) & (reduced == 0)).sum())
    counts["legs_with_a_stroll_probability"] = int(((reduced > 0) & (reduced < whole)).sum())
    counts[f"legs_above_{limit_km:g}_km"] = int((kept["wegkm_imp"] > limit_km).sum())
    groups = [kept["H_ID"], kept["P_ID"]]
    recorded = values.groupby(groups).sum().reindex(index, fill_value=0.0)
    # W_GEW raises the legs of persons with more trips than the diary holds; its level is constant otherwise.
    trip_weighted = values.mul(kept["W_GEW"], axis=0).groupby(groups).sum().reindex(index, fill_value=0.0)
    trip_weighted = trip_weighted.div(persons["P_GEW"].to_numpy(), axis=0)

    persons["day_type"] = day_type(persons)
    has_legs = recorded["all|trips"].to_numpy() > 0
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
    for name in DAY_GROUPS:
        inside = persons["day_type"] == (DAY_TYPES[0] if name == TUESDAY_TO_THURSDAY else name)
        if name == TUESDAY_TO_THURSDAY:
            inside &= persons["kernwo"] == TUESDAY_TO_THURSDAY_KERNWO
        columns.append(parts.where(inside, 0.0).add_prefix(f"{name}/"))
    return pd.concat(columns, axis=1).groupby(persons["H_ID"]).sum()


def means(sums: np.ndarray, columns: list, names: list) -> tuple:
    """Means (rows, day groups, quantities), shares of the day types and all-days means of rows of component sums."""
    position = {column: i for i, column in enumerate(columns)}

    def part(name):
        return np.stack([sums[:, position[f"{day}/{name}"]] for day in DAY_GROUPS], axis=1)

    mobile_share = ratio(part("mobile"), part("known"))
    by_day = np.stack([mobile_share if name.endswith("share_mobile") else mobile_share * ratio(part(name), part("diary"))
                       for name in names], axis=2)
    weight = part("all")[:, :len(DAY_TYPES)]
    day_share = weight / weight.sum(axis=1, keepdims=True)
    return by_day, day_share, (by_day[:, :len(DAY_TYPES)] * day_share[:, :, None]).sum(axis=1)


def ratio(above: np.ndarray, below: np.ndarray) -> np.ndarray:
    """``above / below``; NaN (an empty cell in the table) where nothing stands below, never infinite."""
    return np.divide(above, below, out=np.full(np.broadcast(above, below).shape, np.nan), where=below > 0)


def interval(draws: np.ndarray) -> np.ndarray:
    """2.5 and 97.5 % quantile per column over the draws that have a value; NaN where no draw has one."""
    out = np.full((2, draws.shape[1]), np.nan)
    some = ~np.isnan(draws).all(axis=0)
    out[:, some] = np.nanquantile(draws[:, some], [0.025, 0.975], axis=0)
    return out


def factors(persons, recorded, trip_weighted, area: str, repetitions: int, seed: int) -> tuple:
    names = [*recorded.columns, "all|share_mobile"]
    household = components(persons, recorded)
    data, columns = household.to_numpy(), list(household.columns)
    by_day, day_share, every = means(data.sum(axis=0, keepdims=True), columns, names)
    working, core = DAY_GROUPS.index(DAY_TYPES[0]), DAY_GROUPS.index(TUESDAY_TO_THURSDAY)
    factor, core_factor = (ratio(every, by_day[:, day])[0] for day in (working, core))
    check_day, _, check = means(components(persons, trip_weighted).to_numpy().sum(axis=0, keepdims=True), columns, names)

    generator, draws = np.random.default_rng(seed), []
    for _ in range(repetitions):
        times_drawn = np.bincount(generator.integers(0, len(data), len(data)), minlength=len(data))
        draws.append(times_drawn @ data)
    drawn_day, _, drawn = means(np.array(draws), columns, names)
    (low, high), (core_low, core_high) = (interval(ratio(drawn, drawn_day[:, day])) for day in (working, core))

    used = persons[persons["state"] != "unknown"]
    n_all, n_working = len(used), int((used["day_type"] == DAY_TYPES[0]).sum())
    if min(used["day_type"].value_counts().reindex(DAY_TYPES, fill_value=0)) < MINIMUM_PERSONS_PER_CELL:
        raise ValueError(f"{area}: a day type holds fewer than {MINIMUM_PERSONS_PER_CELL} persons, not published")
    rows = []
    for i, name in enumerate(names):
        reading, _, quantity = name.partition("|")
        rows.append({
            "area": area, "legs": reading, "quantity": quantity,
            "unit": "share" if quantity == "share_mobile" else f"{QUANTITIES[quantity]} per person and day",
            "persons_all_days": n_all, "persons_working_day": n_working,
            "households": used["H_ID"].nunique(),
            **{f"mean_{day}": by_day[0, d, i] for d, day in enumerate(DAY_GROUPS)}, "mean_all_days": every[0, i],
            "factor": factor[i], "factor_ci95_low": low[i], "factor_ci95_high": high[i],
            "factor_tuesday_to_thursday": core_factor[i], "factor_tuesday_to_thursday_ci95_low": core_low[i],
            "factor_tuesday_to_thursday_ci95_high": core_high[i],
            "factor_with_trip_weight": ratio(check, check_day[:, working])[0, i],
        })
    return rows, dict(zip(DAY_TYPES, day_share[0].round(4).tolist()))


def header(args, leg_rules: dict, repairs: dict, counts: dict, day_shares: dict) -> str:
    lines = [
        "Source: MiD 2023 scientific-use microdata (SUF B1, infas/DLR/IVT/infas 360), restricted, files "
        "MiD2023_Personen.csv and MiD2023_Wege.csv; aggregates only.",
        f"Generated by scripts/extract_mid_annual_person_factors.py on {dt.date.today().isoformat()}, "
        f"eqasim-bs {args.source_commit}; definitions in the module docstring, use and limits in record mid2023_annual_person_factors.",
        "factor = mean_all_days / mean_working_day. Working day = Monday to Friday without public holidays (kernwo 1-3, "
        "feiertag 0), the diary universe of the synthetic plans. A measurement for reporting, not a validation.",
        "factor_tuesday_to_thursday: the same over Tuesday to Thursday (kernwo 2) without public holidays, a sensitivity.",
        f"Weight P_GEW. Leg rules {leg_rules}; leg repairs (ADR-0279) {repairs or 'none'}.",
        "legs: all = whole length; up_to_X_km = longer legs left out; first_X_km = longer legs counted with their first X km "
        "(ASSUMPTION for the part inside the model border).",
        "*_strolls_at_start: strolls and dog walks the model keeps at their start (ADR-0207) count as a trip without km "
        "and minutes, leisure legs without a detail code with one minus their stroll probability; only the quantities this can change.",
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
    parser.add_argument("--config", type=Path, default=REPO / "configs/base_bs.yml", help="flags of the plan build")
    parser.add_argument("--limit-km", type=float, default=100.0, help="ASSUMPTION: longer legs are left out")
    parser.add_argument("--truncations-km", type=float, nargs="+", default=[100.0, 50.0],
                        help="ASSUMPTION: longer legs count with this length")
    parser.add_argument("--without-leg-repairs", action="store_true", help="check only: the delivery as read")
    parser.add_argument("--repetitions", type=int, default=500)
    parser.add_argument("--seed", type=int, default=838)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[mid_annual_person_factors] %(message)s")

    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))["config"]
    if config[FLAG_PREFIX + "exclude_holiday_plan_sources"] is not True:
        raise ValueError(f"{args.config}: the plans now include public holidays; the working day defined here does not")
    leg_rules = {name: config[FLAG_PREFIX + name] for name in ("exclude_rbw_legs", "drop_leading_arrive_home_leg")}
    context = SimpleNamespace(config=config.__getitem__)
    repairs = {} if args.without_leg_repairs else mid_leg_repair_options(context, write_report=False)

    path = args.raw / "MiD2023_Personen.csv"
    if not path.is_file():
        raise FileNotFoundError(f"MiD file not found: {path}")
    persons = pd.read_csv(path, sep=detect_csv_separator(path), usecols=PERSON_COLUMNS, low_memory=False)
    legs = load_mid_wege(args.raw, **repairs)
    if config[KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT] is not True:
        raise ValueError(f"{args.config}: the model no longer keeps strolls at their start; the readings "
                         f"*{STROLLS_AT_START} would not describe it")
    probabilities = estimate_loop_probabilities(
        legs, min_obs=int(config["secondary_distance_min_obs"]),
        weekday_only=bool(config[KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY]),
        codeplan_sentinels=bool(config[KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS]))
    persons, recorded, trip_weighted, counts = prepare(persons, legs[LEG_COLUMNS], leg_rules, args.limit_km,
                                                       args.truncations_km, probabilities)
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
        handle.write(header(args, leg_rules, repairs, counts, day_shares))
        table.to_csv(handle, index=False, float_format="%.4f", lineterminator="\n")
    logger.info("wrote %s (%d rows)", out, len(table))


if __name__ == "__main__":
    main()
