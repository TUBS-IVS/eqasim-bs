"""Direct daily shopping trips in SrV 2023 using the published target weights."""
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.cwd()))
from scripts import extract_srv_secondary_destinations as obs


def measured(raw):
    srv, dest, school = obs.SRV, obs.D, obs.SCHOOL
    trips = obs._read(raw / obs.TRIPS_FILE, list(dict.fromkeys(srv.TRIP_COLUMNS + dest.SRV_TRIP_COLUMNS)))
    persons = obs._read(raw / obs.PERSONS_FILE, list(srv.PERSON_COLUMNS) + [school.SCHOOL_DEGREE_COLUMN])
    homes = obs._read(raw / obs.HOUSEHOLDS_FILE, list(dict.fromkeys(srv.HOUSEHOLD_COLUMNS + dest.SRV_HOUSEHOLD_COLUMNS)))
    factors = school.read_school_weight_factors(obs.FACTORS_DEFAULT)
    _, weighted = school.harmonise_srv_school_corrected(
        persons, trips[srv.TRIP_COLUMNS], homes[srv.HOUSEHOLD_COLUMNS], factors)
    trips = trips.sort_values(["HHNR", "PNR", "WNR"]).reset_index(drop=True)
    by_person = trips.groupby(["HHNR", "PNR"])
    following = by_person.V_ZWECK.shift(-1)
    adjacent = by_person.WNR.shift(-1).eq(trips.WNR + 1)
    from_home = trips.E_START_ZWECK.eq(19)
    to_home = following.eq(19) & adjacent
    direct = from_home & to_home
    keep = dest.activity_group_of(trips.V_ZWECK).notna()
    rows = dest.harmonise_srv_trips(trips, homes, weighted)
    rows["direct"] = direct[keep].to_numpy()
    rows["from_home"] = from_home[keep].to_numpy()
    rows["to_home"] = to_home[keep].to_numpy()
    rows = rows.loc[rows[dest.GROUP_COLUMN].eq("shop_daily") & rows.weight.gt(0)
                    & rows[dest.DESTINATION_MUNICIPALITY_COLUMN].notna()].copy()
    rows["outside"] = rows[dest.HOME_MUNICIPALITY_COLUMN] != rows[dest.DESTINATION_MUNICIPALITY_COLUMN]
    assert len(rows) == 4524
    reference = pd.read_csv(obs.OUT_DEFAULT, comment="#")
    own = reference.loc[reference.activity_group.eq("shop_daily") & reference.home_area.eq("all"),
                        "share_own_municipality"].item()
    assert abs(np.average(rows.outside, weights=rows.weight) - (1 - own)) < 1e-9
    groups = [("all", rows), ("direct", rows[rows.direct]), ("remaining", rows[~rows.direct])]
    for name, part in groups + list(rows.groupby(["from_home", "to_home"])):
        print(name, len(part), part.weight.sum() / rows.weight.sum(), np.average(part.outside, weights=part.weight))


if __name__ == "__main__":
    measured(Path(sys.argv[1]))
