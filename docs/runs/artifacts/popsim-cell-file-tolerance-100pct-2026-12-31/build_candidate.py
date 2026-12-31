"""Regional 100 m cell files for the control run of the tolerance variant (stage 2 of the plan of 2026-12-31).

    python -I build_candidate.py NATIONAL_V10 CANDIDATE_COLUMNS V10_REPLAY OUT_V10_REGION OUT_CANDIDATE

NATIONAL_V10: the national 100 m file of CleanCensus v10 that the control run of 2026-12-30 read.
CANDIDATE_COLUMNS: parquet with GITTER_ID_100m and, as its last 21 columns, the household columns of the candidate for
the 43,660 cells of the region (p2_100m.parquet of the pre-test).
V10_REPLAY: numpy array, 43,660 x 21, the regional replay of v10 in the row order of CANDIDATE_COLUMNS
(v10_nachbau.npy). It only proves that NATIONAL_V10 is the v10 the candidate was computed against.

Writes the regional rows of the national file unchanged (OUT_V10_REGION) and the same rows with the 21 household
columns replaced (OUT_CANDIDATE). Both keep the schema, the row order and the compression of the national file.
Every check below stops the script; nothing is filled in. Aggregated census cells only.
"""
import hashlib
import sys

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

national, columns_path, replay_path, out_region, out_candidate = sys.argv[1:]
CELL, SQUARE, ARS = "GITTER_ID_100m", "GITTER_ID_1km", "RegionalSchlüssel_ARS"
CELLS, LIMIT = 43660, 1e-6
GROUPS = {"size": 6, "living arrangement": 7, "family": 5, "seniors": 3}


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 24), b""):
            h.update(block)
    return h.hexdigest()


def unequal_columns(x, y, names):
    """Names of the columns that differ between two tables. Table.equals counts NaN as different from NaN, so float
    columns are compared by their null masks and by their values with NaN equal to NaN."""
    bad = []
    for name in names:
        p, q = x.column(name).combine_chunks(), y.column(name).combine_chunks()
        if p.type != q.type or len(p) != len(q):
            bad.append(name)
        elif pa.types.is_floating(p.type):
            same_nulls = np.array_equal(p.is_null().to_numpy(zero_copy_only=False), q.is_null().to_numpy(zero_copy_only=False))
            u, v = p.to_numpy(zero_copy_only=False), q.to_numpy(zero_copy_only=False)
            if not (same_nulls and np.array_equal(u, v, equal_nan=True)):
                bad.append(name)
        elif not p.equals(q):
            bad.append(name)
    return bad


new = pq.read_table(columns_path).to_pandas()
HOUSEHOLD = list(new.columns[-21:])
assert new.columns[0] == CELL and len(new) == CELLS and new[CELL].is_unique
assert HOUSEHOLD[0].startswith("1_Person_") and HOUSEHOLD[5].startswith("6_Personen_und_mehr_"), HOUSEHOLD
assert HOUSEHOLD[6].startswith("EinpersHH_SingleHH_Typ_priv_HH_Lebensform") and HOUSEHOLD[-1].startswith("HH_ohneSenioren_"), HOUSEHOLD
replay = np.load(replay_path)
assert replay.shape == (CELLS, 21) and np.isfinite(replay).all()

source = pq.ParquetFile(national)
wanted = pa.array(new[CELL])
parts = []
for group in range(source.metadata.num_row_groups):
    inside = pc.is_in(source.read_row_group(group, columns=[CELL]).column(CELL), value_set=wanted)
    hits = pc.sum(inside).as_py() or 0
    if hits:
        parts.append(source.read_row_group(group).filter(inside))
        print(f"row group {group}: {hits} cells of the region", flush=True)
region = pa.concat_tables(parts).combine_chunks().replace_schema_metadata(source.schema_arrow.metadata)
assert region.schema.equals(source.schema_arrow), "schema changed"
order = pd.Index(region.column(CELL).to_pylist())
assert len(order) == CELLS and order.is_unique and set(order) == set(new[CELL]), "the national file does not hold exactly the cells of the region"
missing = [c for c in HOUSEHOLD if c not in region.column_names]
assert not missing, missing

position = pd.Index(new[CELL]).get_indexer(order)
assert (position >= 0).all() and len(set(position)) == CELLS
values = new[HOUSEHOLD].to_numpy(float)[position]
v10 = region.select(HOUSEHOLD).to_pandas().to_numpy(float)
assert np.isfinite(values).all() and np.isfinite(v10).all(), "missing household values"
assert all(region.column(c).null_count == 0 for c in HOUSEHOLD)
gap = float(np.abs(v10 - replay[position]).max())
print(f"national v10 against the regional replay of v10: largest difference {gap:.3e} households")
assert gap < LIMIT, "the national file is not the v10 of the pre-test"

candidate = region
for number, name in enumerate(HOUSEHOLD):
    index = region.schema.get_field_index(name)
    field = region.schema.field(index)
    assert pa.types.is_float64(field.type), (name, field.type)
    candidate = candidate.set_column(index, field, pa.array(values[:, number], type=field.type))
assert candidate.schema.equals(region.schema)

keys = region.select([ARS, SQUARE]).to_pandas()
assert keys.notna().all().all()
part = [keys[ARS].to_numpy(), keys[SQUARE].to_numpy()]
sums = [pd.DataFrame(x, columns=HOUSEHOLD).groupby(part).sum() for x in (v10, values)]
print(f"municipality parts of 1 km squares: {len(sums[0])}; largest difference of a sum against v10: "
      f"{float((sums[1] - sums[0]).abs().to_numpy().max()):.3e}")
assert float((sums[1] - sums[0]).abs().to_numpy().max()) < LIMIT
start = 0
for label, width in GROUPS.items():
    change = np.abs(values[:, start:start + width].sum(1) - v10[:, start:start + width].sum(1)).max()
    print(f"households per cell, summed over the {width} classes of {label}: largest change against v10 {change:.3e}")
    assert change < LIMIT
    start += width
assert values.min() > -LIMIT, "negative households"
moved = np.abs(values[:, :6] - v10[:, :6]).sum(1) / 2
print(f"cells whose sizes differ from v10 by more than 1e-9: {int((np.abs(values[:, :6] - v10[:, :6]).max(1) > 1e-9).sum())}; "
      f"households that differ in size class against v10: {moved.sum():.1f}")

compression = source.metadata.row_group(0).column(0).compression.lower()
pq.write_table(region, out_region, compression=compression)
pq.write_table(candidate, out_candidate, compression=compression)

# What was written, read back.
a, b = pq.read_table(out_region), pq.read_table(out_candidate)
assert a.schema.equals(source.schema_arrow) and b.schema.equals(source.schema_arrow)
changed = unequal_columns(a, region, a.column_names)
assert not changed, ("the regional cut changed on disk", changed[:5])
other = [c for c in a.column_names if c not in HOUSEHOLD]
differ = unequal_columns(a, b, other)
assert not differ, differ[:5]
replaced = unequal_columns(a, b, HOUSEHOLD)
print(f"household columns that differ from v10: {len(replaced)} of 21")
assert set(HOUSEHOLD[:6]) <= set(replaced), "a size column was not replaced"
floats_with_nan = sum(1 for c in other if pa.types.is_floating(a.schema.field(c).type) and np.isnan(a.column(c).to_numpy()).any())
print(f"float columns outside the household block that hold empty values: {floats_with_nan}")
back = b.select(HOUSEHOLD).to_pandas().to_numpy(float)
assert b.column(CELL).to_pylist() == list(order)
print(f"candidate file: {b.num_rows} cells, {b.num_columns} columns; {len(other)} columns identical to v10, "
      f"21 household columns replaced; largest difference to the pre-test values {float(np.abs(back - values).max()):.1e}")
assert float(np.abs(back - values).max()) == 0.0
print(f"compression {compression}; row order of the national file kept")
for label, path in (("national v10", national), ("candidate columns", columns_path), ("v10 replay", replay_path),
                    ("regional v10", out_region), ("candidate", out_candidate)):
    print(f"sha256 {label}: {digest(path)}")
