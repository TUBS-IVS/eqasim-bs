#!/usr/bin/env python
"""Shares of commutes of 50 to 100 km and of 100 km and more in SrV 2023 and MiD 2023, with their ranges (#357).

Evidence for the rule for far commuters in ADR-0288. Four measurements, one row per band each:

- ``srv_person_home_to_work``: SrV 2023, region, one routed home-work distance per person (the selection of the
  committed commute targets, ``srv_distance_targets.select_person_observations``), with a 95 % household bootstrap.
- ``mid_trips_purpose_work``: MiD 2023 microdata, every trip with main purpose work (``hwzweck2``, a way home takes
  the purpose of highest rank of its chain). This is the construct of the regional table W12.
- ``mid_person_last_leg`` and ``mid_person_whole_way``: MiD 2023, Monday to Friday, per person the first arrival at
  work after leaving home: the last trip alone, and all trips since home added up. Their difference is the effect of
  stops on the way. ASSUMPTION: the added-up trips stand for the home-work distance; a detour for the stop is included.
- ``mid_table_w12_region``: the printed regional share with the range from rounding and sampling. ASSUMPTIONS:
  trips per commuter and design effect (options), normal approximation.

MiD lengths are the reported ones with imputed values (``wegkm_imp``), without regular business trips (``W_RBW``).
Both microdata sets are restricted and local-only; the output holds aggregates. Any share resting on fewer than
``MIN_RECORDS_IN_BAND`` records raises, except zero.

The script belongs to one measurement and is no pipeline code, so it lives beside its output. It reads ``hwzweck2`` from the
MiD delivery itself; the trip build drops that column (ADR-0138, docs/codebase/notes/unused-mid-wege-columns.md).

Usage (eqasim environment, repository root):
    python docs/runs/artifacts/commute-band-yardstick-2026-12-23/measure_commute_band_yardstick.py --srv-raw <srv2023_raw dir> --mid-raw <MiD 2023 B1 CSV dir> \
        --out docs/runs/artifacts/commute-band-yardstick-2026-12-23/commute_band_shares.csv --generated-on 2026-12-23
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import math
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[4]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_distance_targets as T  # noqa: E402
from braunschweig.calibration import srv_weight_options as weights  # noqa: E402

BANDS = {"50_100": (50.0, 100.0), "100_plus": (100.0, math.inf)}
MIN_RECORDS_IN_BAND = 10
Z_95 = 1.96
MID_WORK = 1               # W_ZWECK "Erreichen der Arbeitsstaette" and hwzweck2 "Arbeit"
MID_WAY_HOME = 8           # W_ZWECK "nach Hause"
MID_START_AT_HOME = 1      # W_SO1, recorded for the first trip only
MID_WEEKDAY = 1            # arbwo, Monday to Friday
MID_SCOPES = {"germany": None, "lower_saxony": 3}      # BLAND
MID_TRIP_COLUMNS = ["HP_ID", "W_ID", "W_GEW", "W_RBW", "arbwo", "W_SO1", "W_ZWECK", "hwzweck2", "wegkm_imp", "BLAND"]
MID_MAX_KM = 950.0         # upper end of the valid range in the codebook
SRV_READ = dict(sep=";", decimal=",", encoding="cp1252", low_memory=False)
SRV_TRIP_COLUMNS = ["HHNR", "PNR", "WNR", "V_ZWECK", "E_START_ZWECK", "V_START_LAGE", "V_ZIEL_LAGE", "V_START_AGS",
                    "V_ZIEL_AGS", "GIS_LAENGE", "GIS_LAENGE_GUELTIG", "GEWICHT_W_ZENSUS", "REGIOSTAR7"]
W12 = REPO / "eqasim-data/data/braunschweig/mid/mid2023_W12_triplength_by_purpose.csv"
FACTORS = REPO / "eqasim-data/data/braunschweig/srv/srv2023_school_weight_factors.csv"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("measure_commute_band_yardstick")


def band_rows(source: str, measure: str, scope: str, km, weight) -> list[dict]:
    """Weighted share of every band; raises for a share that rests on 1 to MIN_RECORDS_IN_BAND - 1 records."""
    km, weight = np.asarray(km, dtype=float), np.asarray(weight, dtype=float)
    if len(km) == 0 or not np.isfinite(km).all() or not np.isfinite(weight).all() or weight.sum() <= 0:
        raise ValueError(f"{measure}/{scope}: no records, or a distance or weight is not finite")
    rows = []
    for band, (low, high) in BANDS.items():
        inside = (km >= low) & (km < high)
        if 0 < inside.sum() < MIN_RECORDS_IN_BAND:
            raise ValueError(f"{measure}/{scope}/{band}: only {int(inside.sum())} records, not published")
        rows.append({"source": source, "measure": measure, "scope": scope, "band": band, "n_records": len(km),
                     "n_records_in_band": int(inside.sum()), "share": weight[inside].sum() / weight.sum(),
                     "range_low": np.nan, "range_high": np.nan})
    return rows


def household_bootstrap(observations: pd.DataFrame, n_bootstrap: int, seed: int) -> dict[str, tuple[float, float]]:
    """95 % interval per band; households are drawn, because their members share a sampling unit."""
    codes, households = pd.factorize(observations["hhnr"])
    km, weight = observations["distance_km"].to_numpy(), observations["weight"].to_numpy()
    rng = np.random.default_rng(seed)
    draws = {band: np.empty(n_bootstrap) for band in BANDS}
    for i in range(n_bootstrap):
        count = np.bincount(rng.integers(0, len(households), len(households)), minlength=len(households))
        drawn = count[codes] * weight
        for band, (low, high) in BANDS.items():
            draws[band][i] = drawn[(km >= low) & (km < high)].sum() / drawn.sum()
    return {band: tuple(np.percentile(values, [2.5, 97.5])) for band, values in draws.items()}


def srv_rows(observations: pd.DataFrame, n_bootstrap: int, seed: int) -> list[dict]:
    rows = band_rows("srv2023", "srv_person_home_to_work", "region", observations["distance_km"], observations["weight"])
    interval = household_bootstrap(observations, n_bootstrap, seed)
    for row in rows:
        if row["n_records_in_band"]:         # an interval around an empty band would claim a certain zero
            row["range_low"], row["range_high"] = interval[row["band"]]
    return rows


def first_arrival_at_work(trips: pd.DataFrame) -> pd.DataFrame:
    """Per person the first weekday trip to work after leaving home: ``last_leg_km``, ``whole_way_km``, ``W_GEW``.

    A tour starts with a trip that leaves home: the first trip of the day when it starts at home, or any trip after a
    way home. Persons who reach work without a tour that starts at home that day are left out and counted.
    """
    t = trips[trips["arbwo"] == MID_WEEKDAY].sort_values(["HP_ID", "W_ID"]).copy()
    person = t.groupby("HP_ID", sort=False)
    t["leaves_home"] = ((person.cumcount() == 0) & (t["W_SO1"] == MID_START_AT_HOME)) | (
        person["W_ZWECK"].shift() == MID_WAY_HOME)
    t["tour"] = t.groupby("HP_ID", sort=False)["leaves_home"].cumsum()
    t["whole_way_km"] = t.groupby(["HP_ID", "tour"], sort=False)["wegkm_imp"].cumsum()
    work = t[t["W_ZWECK"] == MID_WORK]
    arrivals = work[work["tour"] > 0].drop_duplicates("HP_ID")
    n_workers = work["HP_ID"].nunique()
    logger.info("[mid] first arrival at work: %d/%d persons with a tour from home (%.1f%%), %d left out", len(arrivals),
                n_workers, 100.0 * len(arrivals) / max(n_workers, 1), n_workers - len(arrivals))
    return arrivals.rename(columns={"wegkm_imp": "last_leg_km"})[
        ["HP_ID", "BLAND", "leaves_home", "last_leg_km", "whole_way_km", "W_GEW"]]


def mid_rows(trips: pd.DataFrame) -> list[dict]:
    """Rows of the three MiD measures per scope. The person rows use the weight of the arriving trip."""
    trips = trips[trips["W_RBW"] == 0]
    valid = trips["wegkm_imp"].between(0, MID_MAX_KM, inclusive="right")
    if not valid.all():
        raise ValueError(f"[mid] {int((~valid).sum())} trips have a length outside (0, {MID_MAX_KM}] km")
    arrivals = first_arrival_at_work(trips)
    rows = []
    for scope, state in MID_SCOPES.items():
        t = trips if state is None else trips[trips["BLAND"] == state]
        a = arrivals if state is None else arrivals[arrivals["BLAND"] == state]
        work = t[t["hwzweck2"] == MID_WORK]
        rows += band_rows("mid2023_b1", "mid_trips_purpose_work", scope, work["wegkm_imp"], work["W_GEW"])
        rows += band_rows("mid2023_b1", "mid_person_last_leg", scope, a["last_leg_km"], a["W_GEW"])
        rows += band_rows("mid2023_b1", "mid_person_whole_way", scope, a["whole_way_km"], a["W_GEW"])
    return rows


def printed_share_range(printed_percent: float, n_trips: int, trips_per_person: float,
                        design_effect: float) -> tuple[float, float]:
    """Range of a share printed in whole percent: half a point of rounding, then a 95 % sampling interval."""
    if min(n_trips, trips_per_person, design_effect) <= 0 or not 0 <= printed_percent <= 100:
        raise ValueError("printed_percent must lie in [0, 100]; the other arguments must be positive")
    n_effective = n_trips / trips_per_person / design_effect
    low, high = max(0.0, printed_percent - 0.5) / 100.0, min(100.0, printed_percent + 0.5) / 100.0
    margin = [Z_95 * math.sqrt(share * (1.0 - share) / n_effective) for share in (low, high)]
    return max(0.0, low - margin[0]), min(1.0, high + margin[1])


def w12_rows(path: Path, n_trips: int, trips_per_person: float, design_effect: float) -> list[dict]:
    table = pd.read_csv(path, comment="#").set_index("hauptwegezweck")
    rows = []
    for band, column in {"50_100": "d_50_100km", "100_plus": "d_100km_plus"}.items():
        printed = float(table.loc["Arbeit", column])
        low, high = printed_share_range(printed, n_trips, trips_per_person, design_effect)
        rows.append({"source": "mid2023_W12", "measure": "mid_table_w12_region", "scope": "region", "band": band,
                     "n_records": n_trips, "n_records_in_band": np.nan, "share": printed / 100.0, "range_low": low,
                     "range_high": high})
    return rows


def read_srv(raw: Path, factors: Path) -> pd.DataFrame:
    trips = pd.read_csv(raw / "SrV2023_Wege.csv", usecols=SRV_TRIP_COLUMNS, **SRV_READ)
    persons = pd.read_csv(raw / "SrV2023_Personen.csv", usecols=["HHNR", "PNR", "V_ALTER"], **SRV_READ)
    households = pd.read_csv(raw / "SrV2023_Haushalte.csv", usecols=["HHNR", "AGS"], **SRV_READ)
    args = Namespace(plain_weight=False, school_weight_factors=factors)
    trips = weights.reweight(trips, raw, args, "GEWICHT_W_ZENSUS")
    observations, _ = T.select_person_observations(trips, persons, households, (T.PURPOSE_WORK,))
    return observations[observations["kreis"].isin(T.ZGB_KREISE)]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--srv-raw", type=Path, required=True, help="Folder with the SrV2023_*.csv files")
    parser.add_argument("--mid-raw", type=Path, required=True, help="Folder with MiD2023_Wege.csv (package B1)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--school-weight-factors", type=Path, default=FACTORS)
    parser.add_argument("--w12", type=Path, default=W12)
    parser.add_argument("--w12-trips", type=int, default=3853, help="Unweighted trips of table W12, row Arbeit")
    parser.add_argument("--trips-per-person", type=float, default=2.0, help="ASSUMPTION for the W12 range")
    parser.add_argument("--design-effect", type=float, default=2.0, help="ASSUMPTION for the W12 range")
    parser.add_argument("--n-bootstrap", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--generated-on", default=dt.date.today().isoformat())
    args = parser.parse_args(argv)
    missing = [p for p in (args.srv_raw / "SrV2023_Wege.csv", args.mid_raw / "MiD2023_Wege.csv",
                           args.school_weight_factors, args.w12) if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Missing input: {[p.name for p in missing]}")

    rows = srv_rows(read_srv(args.srv_raw, args.school_weight_factors), args.n_bootstrap, args.seed)
    rows += w12_rows(args.w12, args.w12_trips, args.trips_per_person, args.design_effect)
    rows += mid_rows(pd.read_csv(args.mid_raw / "MiD2023_Wege.csv", encoding="latin1", usecols=MID_TRIP_COLUMNS))
    header = [
        f"# Generated by measure_commute_band_yardstick.py on {args.generated_on}; definitions in its docstring.",
        "# Aggregates of restricted microdata (SrV 2023 Braunschweig + RGB, MiD 2023 B1) and of mid2023_W12.",
        f"# SrV: GEWICHT_W_ZENSUS times the school factor ({args.school_weight_factors.name}), {args.n_bootstrap} household "
        f"draws, seed {args.seed}. Wolfsburg is not surveyed. MiD: W_GEW.",
        f"# W12 range: {args.w12_trips} trips, ASSUMPTIONS {args.trips_per_person:g} trips per commuter, design effect "
        f"{args.design_effect:g}.",
        "# share, range_low, range_high: fractions; range empty where none is computed.",
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(header) + "\n")
        table = pd.DataFrame(rows).astype({"n_records_in_band": "Int64"})
        table.to_csv(handle, index=False, float_format="%.6f", lineterminator="\n")
    logger.info("[yardstick] wrote %s (%d rows)", args.out.name, len(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
