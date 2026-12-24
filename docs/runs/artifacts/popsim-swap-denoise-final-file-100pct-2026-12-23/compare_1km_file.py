"""Compare the columns the model reads from the previous and the new 1 km cell file (ADR-0293).

Usage: python compare_1km_file.py PREVIOUS.parquet NEW.parquet > one_km_file_comparison.csv
Writes one row per column of minor_child_targets.SQUARE_COLUMNS (raw parquet spelling): the number of
squares whose value differs and both sums. The key column is compared as a set of squares.
"""
import sys

import pandas as pd

KEY = "GITTER_ID_1km"
SUFFIX = "_Typ_der_Kernfamilie_nach_Kindern_1km-Gitter"
COLUMNS = ["Insgesamt_Haushalte_Typ_priv_HH_Familie_1km-Gitter"] + [
    name + SUFFIX for name in (
    "Vater_mind_1Kind_unter18", "Mutter_mind_1Kind_unter18", "Ehep_mind_1Kind_unter18",
    "EingetrLP_mind_1Kind_unter18", "NichtehelLG_mind_1Kind_unter18")]

old, new = (pd.read_parquet(path, columns=[KEY] + COLUMNS).set_index(KEY) for path in sys.argv[1:3])
if not (old.index.is_unique and new.index.is_unique):
    raise SystemExit("duplicate squares")
print("column,squares_previous,squares_new,squares_different,sum_previous,sum_new")
print(f"{KEY},{len(old)},{len(new)},{len(old.index.symmetric_difference(new.index))},,")
new = new.reindex(old.index)
for column in COLUMNS:
    a, b = old[column], new[column]
    different = int((~((a == b) | (a.isna() & b.isna()))).sum())
    print(f"{column},{len(a)},{len(b)},{different},{a.sum():.6f},{b.sum():.6f}")
