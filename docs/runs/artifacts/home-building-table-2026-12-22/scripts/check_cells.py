"""Prove that the new cell file differs from the current one in the buildings by type only.

Usage:
    check_cells.py OLD_100M NEW_100M OLD_1KM NEW_1KM PILOT OUT.json [--run-dir DIR]

Nine checks, each with its measured numbers, go to OUT.json. The exit status is 1 if any
condition is violated. The result holds counts, sums and largest deviations over many cells,
never a value or an id of a single cell. ``--run-dir`` (the folder of build_cells.sh) adds the
record of the build and compares size and modification time of the current files with the
state before the build, and looks up the 1 km squares of check 7 in the official table.

Check 7 uses the adjusted building total, with a separate condition for cells whose published
buildings disappear; this reading was fixed after the first result of the check.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

TYPES = [
    "FreiEFH", "EFH_DHH", "EFH_Reihenhaus", "Freist_ZFH", "ZFH_DHH", "ZFH_Reihenhaus",
    "MFH_3bis6Wohnungen", "MFH_7bis12Wohnungen", "MFH_13undmehrWohnungen", "AndererGebaeudetyp",
]
TABLE = "Geb_Gebaeudetyp_Groesse"
HEATING_ADJ = "Insgesamt_Heizungsart_Gebaeude_nach_ueberwiegender_Heizungsart_100m-Gitter_adj"
CELL, PARENT = "GITTER_ID_100m", "GITTER_ID_1km"
ARS = "RegionalSchlüssel_ARS"
KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")

ROWS_100M = 3_148_482
COLUMNS_100M = 576
CELLS_WITHOUT_TYPE_BEFORE = 379_443
SUM_KREISE = (305_885, 1)          # expected value, tolerance
SUM_GERMANY = (19_953_858, 20)
PILOT_CELLS = 7_206
TOL_TYPE_SUM = 0.01
TOL_PARENT = 0.1
TOL_HEATING = 1.0
TOL_PILOT = 0.05

INTERPRETATION_CHECK_7 = (
    "The adjusted building total decides, and cells whose published buildings disappear must lie in a "
    "1 km square with total 0; this reading was fixed after the first result of the check.")

THREADS = 8


def type_columns(level: str) -> list[str]:
    return [f"{t}_{TABLE}_{level}-Gitter" for t in TYPES]


def total_column(level: str) -> str:
    return f"Insgesamt_Gebaeude_{TABLE}_{level}-Gitter"


class Table:
    """Column-wise access to one parquet file."""

    def __init__(self, path: Path):
        self.path = path
        self.metadata = pq.read_metadata(path)
        self.schema = pq.read_schema(path)
        self.names = self.schema.names
        self.rows = self.metadata.num_rows

    def column(self, name: str) -> pa.Array:
        table = pq.ParquetFile(self.path, metadata=self.metadata).read([name], use_threads=False)
        if table.column_names != [name]:
            raise ValueError(f"{self.path.name}: cannot read exactly the column {name}")
        chunks = table.column(0).chunks
        return pa.concat_arrays(chunks) if len(chunks) != 1 else chunks[0]

    def numbers(self, names: list[str]) -> np.ndarray:
        """Columns as float64, empty values stay NaN."""
        return np.column_stack([
            self.column(n).cast(pa.float64()).to_numpy(zero_copy_only=False) for n in names])


def missing(array: pa.Array) -> np.ndarray:
    """True where the value is empty: null, or NaN in a float column."""
    return array.is_null(nan_is_null=pa.types.is_floating(array.type)).to_numpy(zero_copy_only=False)


def differs_bitwise(a: pa.Array, b: pa.Array) -> np.ndarray:
    """Rows whose null flag or stored value differs. NaN equals NaN only with the same bits."""
    if a.type != b.type or len(a) != len(b):
        raise ValueError("type or length differs")
    null_a = a.is_null().to_numpy(zero_copy_only=False)
    null_b = b.is_null().to_numpy(zero_copy_only=False)
    if pa.types.is_floating(a.type):
        bits = {32: np.uint32, 64: np.uint64}[a.type.bit_width]
        x, y = (c.fill_null(0).to_numpy(zero_copy_only=False).view(bits) for c in (a, b))
        unequal = x != y
    else:
        unequal = pc.fill_null(pc.not_equal(a, b), False).to_numpy(zero_copy_only=False)
    return (null_a != null_b) | (unequal & ~null_a & ~null_b)


def compare_values(old: pa.Array, new: pa.Array) -> tuple[int, int]:
    """(empty values that became 0, every other difference), whatever the number type."""
    if pa.types.is_string(old.type) or pa.types.is_boolean(old.type):
        return 0, (int(differs_bitwise(old, new).sum()) if old.type == new.type else len(old))
    if not (pa.types.is_integer(old.type) or pa.types.is_floating(old.type)):
        raise ValueError(f"unexpected type {old.type}")
    empty_old, empty_new = missing(old), missing(new)
    x, y = (c.cast(pa.float64()).to_numpy(zero_copy_only=False) for c in (old, new))
    filled = empty_old & ~empty_new & (y == 0)
    same = (empty_old & empty_new) | (~empty_old & ~empty_new & (x == y))
    return int(filled.sum()), int((~filled & ~same).sum())


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def largest(values: np.ndarray) -> float:
    """Largest absolute value; NaN stays NaN, so that no comparison passes on it."""
    return float(np.max(np.abs(values))) if values.size else 0.0


class Report:
    def __init__(self):
        self.checks: dict[str, dict] = {}

    def add(self, name: str, conditions: dict[str, bool], **numbers) -> None:
        conditions = {k: bool(v) for k, v in conditions.items()}
        self.checks[name] = {"passed": all(conditions.values()), "conditions": conditions, **numbers}
        print(f"[{'OK' if self.checks[name]['passed'] else 'FAIL'}] {name}")
        for key, ok in conditions.items():
            if not ok:
                print(f"       violated: {key}")

    @property
    def passed(self) -> bool:
        return all(c["passed"] for c in self.checks.values())


def check_100m(report: Report, old: Table, new: Table, old_1km: Table, new_1km: Table,
               pilot: Table, official_squares: pa.Array | None) -> None:
    types, total = type_columns("100m"), total_column("100m")
    adj = total + "_adj"

    ids = new.column(CELL)
    same_ids = old.rows == new.rows and not differs_bitwise(old.column(CELL), ids).any()
    report.add("1_rows", {
        "row count as expected": old.rows == new.rows == ROWS_100M,
        "same ids in the same order": same_ids,
        "ids are unique": pc.count_distinct(ids).as_py() == new.rows,
    }, rows_old=old.rows, rows_new=new.rows)
    if not same_ids:
        raise SystemExit("different cells or order, the other checks would be meaningless")

    n = len(old.names)
    if adj not in new.names:
        raise SystemExit(f"the new file has no column {adj}")
    retyped = [c for c in old.names if c in new.names and old.schema.field(c).type != new.schema.field(c).type]
    report.add("2_columns", {
        "column count of the current file": n == COLUMNS_100M == len(set(old.names)),
        "current columns first, in the same order": new.names[:n] == old.names,
        "exactly one new column": new.names[n:] == [adj],
        "same data types": not retyped,
    }, columns_old=n, columns_new=len(new.names), new_columns=new.names[n:],
        type_of_new_column=str(new.schema.field(adj).type), columns_with_other_type=retyped)

    unchanged = [c for c in old.names if c not in types]

    def compare(name: str) -> tuple[int, int]:
        a = old.column(name)
        return int(differs_bitwise(a, new.column(name)).sum()), int(missing(a).sum())

    with ThreadPoolExecutor(THREADS) as pool:
        counts, empty = zip(*pool.map(compare, unchanged))
    report.add("3_unchanged_columns", {
        "all other columns are bitwise equal": sum(counts) == 0,
        "all columns but the ten types compared": len(unchanged) == n - len(types),
    }, columns_compared=len(unchanged), values_compared=len(unchanged) * old.rows,
        empty_values_in_current_file=sum(empty), differing_values=sum(counts),
        columns_with_differences={c: k for c, k in zip(unchanged, counts) if k})

    x = new.numbers(types)
    published = np.nan_to_num(old.numbers([total])[:, 0])
    adjusted = new.numbers([adj])[:, 0]
    parent = new.column(PARENT)
    parents_1km = new_1km.column(PARENT)
    has_parent = pc.is_in(parent, value_set=parents_1km).to_numpy(zero_copy_only=False)
    flagged = new.column("is_orphan").to_numpy(zero_copy_only=False)
    orphan = flagged | ~has_parent
    deviation = x.sum(axis=1) - adjusted
    report.add("4_types_and_total", {
        "types are finite": np.isfinite(x).all(),
        "types are not negative": (x >= 0).all(),
        "adjusted total is finite and not negative": (np.isfinite(adjusted) & (adjusted >= 0)).all(),
        "types add up to the adjusted total": largest(deviation) <= TOL_TYPE_SUM,
        "cells without a 1 km square keep their published total":
            np.array_equal(adjusted[orphan], published[orphan]),
    }, largest_deviation=largest(deviation), limit=TOL_TYPE_SUM,
        cells_without_1km_square=int(orphan.sum()),
        of_these_with_buildings=int((orphan & (published > 0)).sum()),
        buildings_in_these_cells=float(adjusted[orphan].sum()),
        largest_deviation_in_these_cells=largest(deviation[orphan]))

    y = new_1km.numbers(type_columns("1km"))
    total_1km = new_1km.numbers([total_column("1km") + "_adj"])[:, 0]
    position = pc.index_in(parent, value_set=parents_1km).to_numpy(zero_copy_only=False)
    rows = position[has_parent].astype(np.int64)
    sums = np.column_stack([
        np.bincount(rows, weights=x[has_parent, k], minlength=new_1km.rows) for k in range(len(types))])
    covered = np.bincount(rows, minlength=new_1km.rows) > 0
    gap = (sums - y)[covered]
    report.add("5_types_per_1km", {
        "100 m cells add up to the 1 km types": largest(gap) <= TOL_PARENT,
        "1 km squares are unique": pc.count_distinct(parents_1km).as_py() == new_1km.rows,
        "no cell flagged as without a square has one": not (flagged & has_parent).any(),
    }, largest_deviation=largest(gap), limit=TOL_PARENT, squares_compared=int(covered.sum()),
        deviations_above_0_01=int((np.abs(gap) > 0.01).sum()),
        squares_without_100m_cells=int((~covered).sum()),
        buildings_in_these_squares=float(total_1km[~covered].sum()),
        largest_deviation_of_1km_types_from_1km_total=largest(y.sum(axis=1) - total_1km))

    heating = old.column(HEATING_ADJ)
    difference = adjusted - heating.cast(pa.float64()).to_numpy(zero_copy_only=False)
    prefix = pc.utf8_slice_codeunits(old.column(ARS), 0, 5)
    keys = old.column(ARS)
    # Cells outside every municipality carry the text "<NA>".
    without_key = pc.fill_null(pc.equal(keys, "<NA>"), True).to_numpy(zero_copy_only=False)
    twelve_digits = pc.fill_null(pc.match_substring_regex(keys, "^[0-9]{12}$"), False).to_numpy(zero_copy_only=False)
    in_kreise = pc.fill_null(pc.is_in(prefix, value_set=pa.array(KREISE)), False).to_numpy(zero_copy_only=False)
    sum_kreise, sum_germany = float(adjusted[in_kreise].sum()), float(adjusted.sum())
    report.add("6_total_against_heating_table", {
        "adjusted total equals the one of the heating table": largest(difference) <= TOL_HEATING,
        "regional keys have 12 digits or are marked as missing": (twelve_digits | without_key).all(),
        "sum of the eight districts": abs(sum_kreise - SUM_KREISE[0]) <= SUM_KREISE[1],
        "sum of Germany": abs(sum_germany - SUM_GERMANY[0]) <= SUM_GERMANY[1],
    }, largest_deviation=largest(difference), limit=TOL_HEATING,
        sum_eight_districts=sum_kreise, expected_eight_districts=list(SUM_KREISE),
        cells_eight_districts=int(in_kreise.sum()), cells_without_regional_key=int(without_key.sum()),
        sum_germany=sum_germany, expected_germany=list(SUM_GERMANY))

    before = np.nan_to_num(old.numbers(types)).sum(axis=1)
    after = x.sum(axis=1)
    without_before = int(((published > 0) & (before <= 0)).sum())
    # Exception: buildings published on 100 m, but the 1 km square has none. The square decides,
    # as everywhere in the adjustment from coarse to fine, so the cell gets no buildings.
    exception = (published > 0) & (after <= 0)
    square = pc.index_in(parent, value_set=old_1km.column(PARENT)).to_numpy(zero_copy_only=False)
    total_of_square = old_1km.numbers([total_column("1km")])[:, 0]
    square_is_zero = np.zeros(new.rows, dtype=bool)
    square_is_zero[has_parent] = total_of_square[square[has_parent].astype(np.int64)] == 0
    heating_total = heating.cast(pa.float64()).to_numpy(zero_copy_only=False)
    conditions = {
        "count in the current file as expected": without_before == CELLS_WITHOUT_TYPE_BEFORE,
        "no cell with adjusted buildings and no type": not ((adjusted > 0) & (after <= 0)).any(),
        "every cell with published buildings and no type is in a 1 km square with total 0":
            (square_is_zero | ~exception).all(),
    }
    if official_squares is not None:
        listed = pc.is_in(parent, value_set=official_squares).to_numpy(zero_copy_only=False)
        conditions["the official 1 km table lists none of these squares"] = not (exception & listed).any()

    def describe(cells: np.ndarray) -> dict:
        return {
            "cells": int(cells.sum()),
            "published_buildings": float(published[cells].sum()),
            "cells_with_types_before": int((cells & (before > 0)).sum()),
            "sum_types_before": float(before[cells].sum()),
            "cells_in_squares_with_total_0": int((cells & square_is_zero).sum()),
            "cells_with_total_0_in_the_heating_table": int((cells & (heating_total == 0)).sum())}

    report.add("7_no_building_without_type", conditions, interpretation=INTERPRETATION_CHECK_7,
        cells_without_type_before=without_before,
        cells_without_type_after=int(((adjusted > 0) & (after <= 0)).sum()),
        published_buildings_but_no_type={
            "germany": describe(exception), "eight_districts": describe(exception & in_kreise)},
        cells_with_adjusted_but_no_published_buildings=int(((published <= 0) & (adjusted > 0)).sum()),
        sum_published=float(published.sum()), sum_types_before=float(before.sum()),
        sum_types_after=float(after.sum()),
        eight_districts={
            "sum_published": float(published[in_kreise].sum()),
            "sum_types_before": float(before[in_kreise].sum()),
            "sum_types_after": float(after[in_kreise].sum())},
        sums_by_type={t: {"before": float(np.nansum(b)), "after": float(a)}
                      for t, b, a in zip(TYPES, old.numbers(types).T, x.sum(axis=0))})

    where = pc.index_in(pilot.column(CELL), value_set=ids)
    found = where.null_count == 0
    conditions = {"pilot has the expected cells": pilot.rows == PILOT_CELLS,
                  "every pilot cell is in the new file": found}
    numbers = {}
    if found:
        at = where.to_numpy(zero_copy_only=False).astype(np.int64)
        by_type = x[at] - pilot.numbers(types)
        by_total = adjusted[at] - pilot.numbers([adj])[:, 0]
        conditions["types equal the pilot"] = largest(by_type) <= TOL_PILOT
        conditions["adjusted total equals the pilot"] = largest(by_total) <= TOL_PILOT
        numbers = dict(largest_deviation_types=largest(by_type),
                       largest_deviation_total=largest(by_total),
                       deviations_above_0_01=int((np.abs(by_type) > 0.01).sum()),
                       pilot_cells_without_1km_square=int(orphan[at].sum()))
    report.add("8_pilot", conditions, cells=pilot.rows, limit=TOL_PILOT, **numbers)


def check_1km(report: Report, old: Table, new: Table) -> None:
    types, adj = type_columns("1km"), total_column("1km") + "_adj"
    n = len(old.names)
    same_ids = old.rows == new.rows and not differs_bitwise(old.column(PARENT), new.column(PARENT)).any()
    same_columns = new.names[:n] == old.names
    filled, other, retyped = {}, {}, {}
    if same_ids and same_columns:
        for name in old.names:
            if name in types:
                continue
            a, b = old.column(name), new.column(name)
            to_zero, differing = compare_values(a, b)
            if to_zero:
                filled[name] = to_zero
            if differing:
                other[name] = differing
            if a.type != b.type:
                retyped[name] = f"{a.type} -> {b.type}"
    before = np.nan_to_num(old.numbers(types)).sum(axis=0)
    after = new.numbers(types)
    report.add("9_1km_file", {
        "same ids in the same order": same_ids,
        "current columns first, in the same order": same_columns,
        "exactly one new column": new.names[n:] == [adj],
        "no difference but empty values that became 0": not other,
        "types are finite and not negative": (np.isfinite(after) & (after >= 0)).all(),
    }, rows=new.rows, columns_old=n, columns_new=len(new.names), columns_compared=n - len(types),
        empty_values_that_became_0=sum(filled.values()),
        columns_with_such_values=len(filled),
        other_differences=other, columns_with_other_type=retyped,
        sums_by_type={t: {"before": float(b), "after": float(a)}
                      for t, b, a in zip(TYPES, before, after.sum(axis=0))},
        empty_values_that_became_0_by_column=filled)


def check_production(report: Report, run_dir: Path, tables: list[Table]) -> None:
    before = {}
    for line in (run_dir / "logs" / "production_before.txt").read_text(encoding="utf-8").splitlines():
        name, size, mtime = line.split()     # stat writes the decimal sign of the locale
        before[name] = {"bytes": int(size), "mtime_ns": int(re.sub("[.,]", "", mtime))}
    now = {}
    for table in tables:
        stat = table.path.stat()
        now[table.path.name] = {"bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    report.add("production_files_untouched", {"same size and modification time": before == now},
               before=before, after=now)


def read_official_squares(run_dir: Path) -> pa.Array:
    """Ids of the 1 km squares that the official table of buildings by type lists."""
    archive = run_dir / "cleancensus/data/raw/destatis/Gebaeude_mit_Wohnraum_nach_Gebaeudetyp_Groesse.zip"
    with zipfile.ZipFile(archive) as z, z.open(f"Zensus2022_{TABLE}_1km-Gitter.csv") as f:
        return pa.array(pd.read_csv(f, sep=";", dtype=str, usecols=[PARENT])[PARENT], type=pa.string())


def build_record(run_dir: Path) -> dict:
    logs = run_dir / "logs"
    record = {"cleancensus_commit": (logs / "cleancensus_commit.txt").read_text().strip()}
    for step in ("make_10km", "build"):
        lines = (line.strip().rpartition(": ") for line in (logs / f"{step}.time").read_text().splitlines())
        values = {key: value for key, _, value in lines}
        record[step] = {
            "exit_status": int(values["Exit status"]),
            "elapsed": values["Elapsed (wall clock) time (h:mm:ss or m:ss)"],
            "peak_memory_all_processes_kib": int((logs / f"{step}.peak_kib").read_text()),
            "peak_memory_largest_process_kib": int(values["Maximum resident set size (kbytes)"]),
        }
    manifest, = (run_dir / "cleancensus" / "data" / "outputs").glob("run_manifest_*.json")
    record["cleancensus_manifest"] = json.loads(manifest.read_text(encoding="utf-8"))
    config = record["cleancensus_manifest"]["config_file"]
    record["cleancensus_manifest"]["config_file"] = Path(config).name
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("old_100m", "new_100m", "old_1km", "new_1km", "pilot", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--run-dir", type=Path, help="folder of build_cells.sh")
    args = parser.parse_args()

    tables = {name: Table(getattr(args, name))
              for name in ("old_100m", "new_100m", "old_1km", "new_1km", "pilot")}
    report = Report()
    official_squares = read_official_squares(args.run_dir) if args.run_dir else None
    check_100m(report, *(tables[name] for name in ("old_100m", "new_100m", "old_1km", "new_1km", "pilot")),
               official_squares)
    check_1km(report, tables["old_1km"], tables["new_1km"])
    files = {name: {"file": t.path.name, "bytes": t.path.stat().st_size, "rows": t.rows,
                    "columns": len(t.names), "sha256": sha256(t.path)} for name, t in tables.items()}
    build = None
    if args.run_dir:
        build = build_record(args.run_dir)
        check_production(report, args.run_dir, [tables["old_100m"], tables["old_1km"]])

    result = {"passed": report.passed, "checks": report.checks, "files": files, "build": build,
              "versions": {"pandas": pd.__version__, "pyarrow": pa.__version__, "numpy": np.__version__}}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("all checks passed" if report.passed else "AT LEAST ONE CHECK FAILED")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
