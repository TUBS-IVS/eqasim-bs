"""Measures of the control run that are reported and not judged (aggregates only).

    python -B reported_only.py ROOT EVAL_DIR CELLS_100M OLD NEW [NO_TRIPS]     (from the eqasim-bs checkout of the new arm)
reported_trips.csv      trips per person and per purpose of the destination, from the output of synthesis.population.trips; all persons of
                        the population count, also those without a trip. The trips are those of the donors after the model's repairs,
                        before mode choice and before the final portal trips.
reported_buildings.csv  households by their own building against the type of the building they were placed in. The own building is
                        own_building_type where the arm drew it (new); in the other arm it is building_type_3class, the MiD code haustyp,
                        which describes the surroundings. So the two arms do not measure quite the same. Counts below 30 are not shown.
The building types come from home_match_validation.derive_buildings_btype, once for both arms (same cells, buildings and seed). They
can differ from those of the run in single cells; the match share the placement itself reported stands beside it.
NO_TRIPS (rehearsal only): a run without a trips output; the trip table is then made from EVAL_DIR/trips_ARM.parquet.
"""
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis import home_match_validation as hm
from braunschweig.synthesis.locations.building_typing import residential_candidates
from braunschweig.synthesis.locations.home_cell import household_type_column, load_home_signal_cells

ROOT, OUT, CELLS, OLD, NEW = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
STAND_IN = sys.argv[6:] == ["NO_TRIPS"]
SEED, SMALL = 1234, 30


def cached(arm, stage, pattern="*.p"):
    paths = list((ROOT / f"{arm}_on" / "cache").glob(f"{stage}__{pattern}"))
    assert len(paths) == 1, (arm, stage, paths)
    return paths[0]


def load(arm, stage):
    with cached(arm, stage).open("rb") as handle:
        return pickle.load(handle)


people = {arm: load(arm, "synthesis.population.sampled") for arm in (OLD, NEW)}

rows = {}
for arm in (OLD, NEW):
    trips = pd.read_parquet(OUT / f"trips_{arm}.parquet") if STAND_IN else load(arm, "braunschweig.popsim.trips_stage")
    persons = people[arm].person_id
    assert persons.is_unique and trips.person_id.isin(persons).all() and trips.following_purpose.notna().all()
    column = {"persons": len(persons), "trips": len(trips), "trips per person": len(trips) / len(persons),
              "persons with a trip, share": trips.person_id.nunique() / len(persons),
              "trips per person with a trip": len(trips) / trips.person_id.nunique()}
    column.update({f"trips per person to {p}": n / len(persons) for p, n in trips.following_purpose.astype(str).value_counts().sort_index().items()})
    rows[arm] = pd.Series(column)
table = pd.DataFrame(rows)
only_one = table.index[table.isna().any(axis=1)].tolist()
table = table.fillna(0).assign(change=lambda t: t[NEW] - t[OLD], change_percent=lambda t: 100 * (t[NEW] / t[OLD].replace(0, np.nan) - 1))
table.rename_axis("measure").to_csv(OUT / "reported_trips.csv")
print("1. Trips, reported, not judged" + (" (STAND-IN trips)" if STAND_IN else ""))
print(table.round(4).to_string())
print("purposes only one arm has:", only_one or "none")

# Building types once, on the cells of both arms.
buildings = load(NEW, "braunschweig.data.buildings")
cell_ids = pd.concat([people[arm].ZENSUS100m for arm in (OLD, NEW)]).drop_duplicates()
candidates = residential_candidates(buildings, load(NEW, "braunschweig.data.alkis"), load(NEW, "braunschweig.data.building_potentials"))
types = hm.derive_buildings_btype(buildings, load_home_signal_cells(CELLS, cell_ids), SEED, mfh_candidates=candidates)
parts, match = [], []
for arm in (OLD, NEW):
    column = household_type_column(people[arm])
    households = people[arm][["household_id", column, "household_size"]].drop_duplicates("household_id")
    homes = load(arm, "braunschweig.synthesis.locations.home_cell")[["household_id", "home_location_id"]]
    placed = households.merge(homes, on="household_id", validate="one_to_one")
    assert len(placed) == len(households) == len(homes), (arm, len(placed), len(households), len(homes))
    result = hm.home_match_metrics(placed, types)
    joined = placed.merge(types, left_on="home_location_id", right_on="building_id", how="left")
    own = joined[column].map(hm._BTYPE_MAP)
    assert own.notna().all(), (arm, joined[column][own.isna()].unique())
    cross = pd.crosstab(own.to_numpy(), joined.btype.fillna("no building found").to_numpy()).stack().rename("households").rename_axis(["own_building", "placed_in"]).reset_index()
    cross["share_of_own_building_percent"] = 100 * cross.households / cross.groupby("own_building").households.transform("sum")
    small = (cross.households > 0) & (cross.households < SMALL)
    cross.loc[small, ["households", "share_of_own_building_percent"]] = np.nan
    parts.append(cross.assign(arm=arm, column=column, below_30=small))
    report = json.loads(cached(arm, "braunschweig.synthesis.locations.home_cell", "*.cache/home_cell_report.json").read_text())
    match.append(dict(arm=arm, column=column, households=len(placed), households_in_a_known_building=int(joined.btype.notna().sum()),
                      match_share=result["type_match_share"], match_share_reported_by_the_placement=report["type_match_rate"],
                      size_assortativity=result["size_assortativity"], households_without_building_in_cell=report["n_zero_building_cells"]))
pd.concat(parts)[["arm", "column", "own_building", "placed_in", "households", "share_of_own_building_percent", "below_30"]].to_csv(OUT / "reported_buildings.csv", index=False)
pd.DataFrame(match).to_csv(OUT / "reported_building_match.csv", index=False)
print("\n2. Households by own building against the building they were placed in, reported, not judged")
print(pd.concat(parts).drop(columns="column").to_string(index=False, float_format=lambda v: f"{v:.2f}"))
print(pd.DataFrame(match).to_string(index=False))
