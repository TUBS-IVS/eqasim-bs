import os, re, numpy as np, pandas as pd, pyarrow.parquet as pq
R = os.path.expanduser("~/runs/denoise_swap_20261222/")
new, old = R + "cells_final_100m.parquet", R + "cells_denoised_100m.parquet"
a, b = pq.ParquetFile(new), pq.ParquetFile(old)
print("rows", a.metadata.num_rows, b.metadata.num_rows, "columns", len(a.schema.names), len(b.schema.names))
print("only new:", sorted(set(a.schema.names) - set(b.schema.names)), "only old:", sorted(set(b.schema.names) - set(a.schema.names)))
rows = []
for c in b.schema.names:
    if c not in a.schema.names: continue
    x, y = pq.read_table(new, columns=[c]).to_pandas()[c], pq.read_table(old, columns=[c]).to_pandas()[c]
    if x.dtype == bool: x = x.astype(float)
    if y.dtype == bool: y = y.astype(float)
    if not pd.api.types.is_numeric_dtype(x) or not pd.api.types.is_numeric_dtype(y):
        rows.append((c, "text", (x.astype(str) != y.astype(str)).sum(), 0, 0, 0, 0)); continue
    rows.append((c, "num", np.nansum(np.abs(x.fillna(0) - y.fillna(0))), y.sum(), x.sum(), int((x.isna() != y.isna()).sum()), int((x < 0).sum())))
d = pd.DataFrame(rows, columns=["column", "kind", "abs_diff", "sum_old", "sum_new", "missing_differs", "negative"])
d.to_csv(R + "final_file_comparison.csv", index=False)
topic = lambda n: "single age M/F" if re.match(r"[MF]_AGE", n) else "single age" if re.match(r"AGE_", n) else re.sub(r"\d+", "#", re.sub(r"_(100m|1km|10km)-Gitter.*", "", n)).split("_", 1)[-1]
d["topic"] = d.column.map(topic)
n = d[(d.kind == "num") & (d.abs_diff > 1e-6 * d.sum_old.abs().clip(lower=1))]
print(n.groupby("topic").agg(n=("column", "size"), abs_diff=("abs_diff", "sum"), old=("sum_old", "sum"), new=("sum_new", "sum")).round(0).to_string())
print("text differs:", d[(d.kind == "text") & (d.abs_diff > 0)].column.tolist()); print("missing differs:", d[d.missing_differs > 0][["column", "missing_differs"]].to_string()); print("negative values:", d[d.negative > 0].column.tolist())
print(d[d.column.str.contains(r"Tenure|Eigent|^M_TOTAL|^F_TOTAL|^POP_TOTAL|Insgesamt_Haushalte_Groesse")][["column", "abs_diff", "sum_old", "sum_new"]].round(1).to_string())
