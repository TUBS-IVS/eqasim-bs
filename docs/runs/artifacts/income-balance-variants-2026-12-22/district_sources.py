"""District income level by source (aggregates only): placement target against its parts.

    python district_sources.py <prepared directory> <output csv>

Columns: households and mean household size of the archived population, the INKAR
disposable income per inhabitant and month, their product (household mean in national
accounts terms), the mean of the expected class incomes before the income step, and the
placement target of ADR-0069 (region-relative, so its household-weighted mean equals the
input mean of the region).
"""
import pickle
import sys
from pathlib import Path

import pandas as pd

prepared, out = Path(sys.argv[1]), Path(sys.argv[2])
with (prepared / "prepared.pkl").open("rb") as stream:
    P = pickle.load(stream)
slots, ars, diag, hh, expected, inkar = (P[k] for k in ("slots", "ars", "diag", "hh", "expected", "inkar"))
frame = pd.DataFrame({
    "district": ars.to_numpy(),
    "size": hh.set_index("H_ID").H_GR.reindex(slots.H_ID).to_numpy(),
    "income": expected.reindex(slots.H_ID).to_numpy(),
})
table = frame.groupby("district").agg(
    households=("income", "size"), mean_household_size=("size", "mean"), input_mean_eur=("income", "mean"))
per_capita = inkar.assign(ars5=inkar.ars5.astype(str)).set_index("ars5").einkommen_eur
table["inkar_income_per_inhabitant_eur"] = per_capita.reindex(table.index)
table["inkar_times_household_size_eur"] = table.inkar_income_per_inhabitant_eur * table.mean_household_size
table["placement_target_mean_eur"] = pd.Series({str(k): v for k, v in diag["kreis_target_mean"].items()})
table["input_mean_over_inkar_times_size"] = table.input_mean_eur / table.inkar_times_household_size_eur
region = pd.DataFrame({
    "households": [table.households.sum()],
    "mean_household_size": [(table.mean_household_size * table.households).sum() / table.households.sum()],
    "input_mean_eur": [(table.input_mean_eur * table.households).sum() / table.households.sum()],
    "inkar_income_per_inhabitant_eur": [float("nan")],
    "inkar_times_household_size_eur": [
        (table.inkar_times_household_size_eur * table.households).sum() / table.households.sum()],
    "placement_target_mean_eur": [
        (table.placement_target_mean_eur * table.households).sum() / table.households.sum()],
}, index=["region"])
region["input_mean_over_inkar_times_size"] = region.input_mean_eur / region.inkar_times_household_size_eur
pd.concat([table, region]).round(4).rename_axis("district").to_csv(out, lineterminator="\n")
print(pd.concat([table, region]).round(3).to_string())
