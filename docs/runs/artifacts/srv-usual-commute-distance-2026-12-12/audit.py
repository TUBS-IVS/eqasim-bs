"""Reproduce the regional SrV workday split and audit observable distance coverage.

Run with the original Braunschweig und RGB SciUse v4 CSV delivery directory. The
script writes a person-level aggregate and prints sample and input diagnostics.
It uses diary trip lengths only to count observed long trips for the coverage audit.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from braunschweig.calibration import srv_work_participation as T
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE, kreis_from_ags
from scripts.extract_srv_work_participation import (
    CSV_READ_KWARGS,
    HOUSEHOLD_COLUMNS,
    PERSON_COLUMNS,
    TRIP_COLUMNS,
)

KEYS = ["HHNR", "PNR"]
WEIGHT = "GEWICHT_P_ZENSUS"
SHARES = ["share_work_trip", "share_home_office_day", "share_neither"]
PREFIX = "SrV2023_Einzeldaten_Braunschweig und RGB_SciUse_v4"


def summarize(scope, persons):
    weights = persons[WEIGHT]
    weight_sum = weights.sum()
    if weight_sum <= 0:
        raise ValueError(f"{scope} has no positive person weight")
    row = {
        "scope": scope,
        "n_persons": len(persons),
        "n_households": persons["HHNR"].nunique(),
        "weight_sum": weight_sum,
        "n_effective_kish": weight_sum**2 / weights.pow(2).sum(),
    }
    for state, share in zip((T.STATE_WORK_TRIP, T.STATE_HOME_OFFICE, T.STATE_NEITHER), SHARES):
        in_state = persons["state"].eq(state)
        row[share.replace("share_", "n_")] = int(in_state.sum())
        row[share] = weights[in_state].sum() / weight_sum
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("delivery_csv_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    paths = {level: args.delivery_csv_dir / f"{PREFIX}_{level}.csv"
             for level in ("H", "P", "P2_BRAU", "P2_RGB", "W")}
    for level, path in paths.items():
        columns = pd.read_csv(path, nrows=0, **CSV_READ_KWARGS).columns
        n_named = sum(not column.startswith("Unnamed:") for column in columns)
        print(f"{level}: {n_named} named columns, sha256={sha256(path.read_bytes()).hexdigest()}")
    codebook = args.delivery_csv_dir / "SrV2023_Datenkodierung_SciUse.xlsx"
    print(f"Codebook sha256={sha256(codebook.read_bytes()).hexdigest()}")

    persons = pd.read_csv(paths["P"], usecols=PERSON_COLUMNS + [
        "STICHTAG_WTAG", "E_ERW_2", "V_ERW", "V_WOHNORT", "V_WOHNORT_GRUND",
    ], **CSV_READ_KWARGS)
    trips = pd.read_csv(paths["W"], usecols=TRIP_COLUMNS + [
        "V_START_LAGE", "GIS_LAENGE", "GIS_LAENGE_GUELTIG", "V_LAENGE",
    ], **CSV_READ_KWARGS)
    households = pd.read_csv(paths["H"], usecols=HOUSEHOLD_COLUMNS, **CSV_READ_KWARGS)
    if persons[KEYS].isna().any().any() or persons.duplicated(KEYS).any():
        raise ValueError("Invalid person keys")

    canonical, diagnostics = T.build_srv_work_participation(persons, trips, households)
    committed = T.load_srv_work_participation(ROOT / "eqasim-data/data/braunschweig/srv")
    pd.testing.assert_frame_equal(canonical, committed, check_exact=False, rtol=1e-9, atol=0)
    print("Canonical replay matches all committed rows.", diagnostics)

    household_kreis = households.assign(kreis=kreis_from_ags(households["AGS"]))
    eligible = persons.merge(household_kreis[["HHNR", "kreis"]], on="HHNR", validate="m:1")
    eligible = eligible.loc[
        eligible["MITTL_WERKTAG"].eq(T.AVERAGE_WEEKDAY) & eligible["kreis"].isin(ZGB_KREISE)
    ]
    universe = eligible.loc[
        eligible["V_WOHNUNG_HO"].isin(T.V_WOHNUNG_HO_ASKED)
        & np.isfinite(eligible[WEIGHT]) & eligible[WEIGHT].ge(0)
    ]
    if len(universe) != diagnostics["n_universe"]:
        raise ValueError("Aggregate universe differs from canonical replay")

    trip_keys = pd.MultiIndex.from_frame(trips[KEYS])
    person_keys = pd.MultiIndex.from_frame(universe[KEYS])
    work_trip = trips["V_ZWECK"].eq(T.WORK_TRIP_PURPOSE)
    has_work_trip = person_keys.isin(trip_keys[work_trip])
    universe = universe.assign(state=np.select(
        [universe["V_WOHNUNG_HO"].eq(T.HOME_OFFICE_DAY), has_work_trip],
        [T.STATE_HOME_OFFICE, T.STATE_WORK_TRIP], default=T.STATE_NEITHER,
    ))
    rows = [summarize("average_weekday_all", universe)]
    for day, scope in [(2, "tuesday"), (3, "wednesday"), (4, "thursday")]:
        rows.append(summarize(scope, universe.loc[universe["STICHTAG_WTAG"].eq(day)]))
    if sum(row["n_persons"] for row in rows[1:]) != len(universe):
        raise ValueError("The regional diary includes days outside Tuesday–Thursday")
    rows.append(summarize("in_home_municipality", universe.loc[universe["V_WOHNORT"].eq(1)]))
    rows.append(summarize("full_time_only", universe.loc[universe["V_ERW"].eq(9)]))
    table = pd.DataFrame(rows)
    np.testing.assert_allclose(table.loc[0, SHARES].astype(float),
                               canonical.loc[canonical["level"].eq("zgb"), SHARES].iloc[0],
                               rtol=1e-12, atol=0)
    np.testing.assert_allclose(table[SHARES].sum(axis=1), 1.0, rtol=0, atol=1e-12)

    print("Raw person counts by weekday code:", persons["STICHTAG_WTAG"].value_counts().sort_index().to_dict())
    for group in (eligible, eligible.loc[eligible["V_ERW"].isin([9, 10, 11])]):
        print(f"HO codes for official employed (n={group['E_ERW_2'].eq(1).sum()}):",
              group.loc[group["E_ERW_2"].eq(1), "V_WOHNUNG_HO"].value_counts().sort_index().to_dict())
    print("Employment codes in the complete-case universe:", universe["V_ERW"].value_counts().sort_index().to_dict())
    away = universe.loc[universe["V_WOHNORT"].eq(2)]
    print("Away from home municipality by day state:", away["state"].value_counts().to_dict(),
          "including weekly commuters:", int(away["V_WOHNORT_GRUND"].eq(4).sum()))
    print("No diary trip row by day state:",
          universe.loc[~person_keys.isin(trip_keys), "state"].value_counts().to_dict())

    direct = trips.loc[trip_keys.isin(person_keys) & work_trip & trips["V_START_LAGE"].eq(1)]
    print(f"Stichtag legs directly from home to own workplace: {len(direct)} legs, "
          f"{len(direct[KEYS].drop_duplicates())} persons")
    for column in ("GIS_LAENGE", "GIS_LAENGE_GUELTIG", "V_LAENGE"):
        print(f"{column} observed legs from 50 to <100 km: "
              f"{direct[column].between(50, 100, inclusive='left').sum()}, "
              f"100+ km: {direct[column].ge(100).sum()}")

    table.to_csv(args.output, index=False, lineterminator="\n", float_format="%.12g")


if __name__ == "__main__":
    main()
