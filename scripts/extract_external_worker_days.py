"""Extract weighted external employee day shares from the licensed MiD files."""
import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.popsim.mid.csv_format import detect_csv_separator


def extract(directory):
    def read(name, columns):
        path = directory / ("MiD2023_" + name + ".csv")
        return pd.read_csv(path, sep=detect_csv_separator(path), usecols=columns)
    keys = ["H_ID", "P_ID"]
    persons = read("Personen", keys + ["BLAND", "P_GEW", "arbwo", "M_HOFF", "P_STARB1", "starb2",
                                       "P_ARB_ENTF", "anzwege1", "mobil"])
    trips = read("Wege", keys + ["W_ZWECK"])
    visits = trips.loc[trips.W_ZWECK.eq(1), keys].drop_duplicates().assign(visit=True)
    u = reference._mid_universe(persons)
    u["state"] = reference._person_state(u)
    u = u.loc[u.distance_class.notna() & u.state.ne("missing") & u.P_GEW.gt(0)].merge(
        visits, how="left", on=keys, validate="one_to_one")
    u["visit"] = u.visit.eq(True)
    u["known_diary"] = u.anzwege1.between(0, 799) | (u.anzwege1.eq(803) & u.mobil.eq(0))
    u["land"] = u.BLAND.astype(int).astype(str).str.zfill(2)
    rows = []
    for (land, band), g in pd.concat([u, u.assign(land="DE")]).groupby(["land", "distance_class"]):
        weight = g.P_GEW
        effective = weight.sum() ** 2 / weight.pow(2).sum()
        # Binomial precision screen before survey clustering. At n_eff=25 the worst-case SE is 10 pp.
        if land != "DE" and effective < 25:
            continue
        row = dict(land=land, distance_class=band, n=len(g), n_effective=effective)
        for state, name in (("at_workplace", "onsite"), ("at_home", "home"),
                            ("did_not_work", "free"), ("other_place", "elsewhere")):
            members = g.state.eq(state)
            share = weight[members].sum() / weight.sum()
            if name in ("home", "elsewhere"):
                known = members & g.known_diary
                if members.any() and not known.any():
                    raise ValueError(f"No usable diaries for mixed visits in {land}/{band}/{name}")
                joint = share * weight[known & g.visit].sum() / weight[known].sum() if known.any() else 0
                row[name + "_visit"] = joint
                share -= joint
            row[name] = share
        rows.append(row)
    table = pd.DataFrame(rows)
    # Top up thin regional cells to 100 effective respondents with the national shape for the band.
    # This is a modelling choice. Store the mixing weight so each modelled group is auditable.
    columns = ["onsite", "home", "home_visit", "free", "elsewhere", "elsewhere_visit"]
    table["regional_weight"] = np.where(table.land.eq("DE"), 0, np.minimum(1, table.n_effective / 100))
    national = table[table.land.eq("DE")].set_index("distance_class")
    for idx, row in table[table.regional_weight.between(0, 1, inclusive="neither")].iterrows():
        table.loc[idx, columns] = (row[columns].astype(float) * row.regional_weight
                                   + national.loc[row.distance_class, columns] * (1 - row.regional_weight))
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mid_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    extract(args.mid_dir).to_csv(args.output, index=False, float_format="%.12g")
