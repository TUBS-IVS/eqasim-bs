"""Daily shopping trip length by home region type in SrV 2023 (independent of the MiD factors).

``python srv_region_check.py <private SrV raw directory>``. GIS-routed km, self-reported km where the GIS
length is invalid; trips below 58.5 km (45 km straight line x 1.3, the bound of the pools);
weight GEWICHT_W_ZENSUS without the school correction.
"""
import sys

import numpy as np
import pandas as pd

trips = pd.read_csv(sys.argv[1] + "/SrV2023_Wege.csv", sep=None, engine="python", encoding="latin-1", decimal=",")
number = lambda column: pd.to_numeric(trips[column].astype(str).str.replace(",", "."), errors="coerce")
km = number("GIS_LAENGE").where(number("GIS_LAENGE_GUELTIG") > 0, number("V_LAENGE").where(number("V_LAENGE") > 0))
table = pd.DataFrame({"region": number("REGIOSTAR7"), "km": km, "weight": number("GEWICHT_W_ZENSUS")})
table = table[number("V_ZWECK").eq(8) & table.km.between(0, 58.5, inclusive="neither") & table.weight.gt(0)]
for region, legs in table.groupby("region"):
    print(int(region), len(legs), round(np.average(legs.km, weights=legs.weight), 2))
