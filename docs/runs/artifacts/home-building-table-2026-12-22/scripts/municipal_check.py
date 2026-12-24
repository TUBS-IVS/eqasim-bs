"""Compare the building types of the census cells with the official table per municipality.

Usage:
    python municipal_check.py sums --runs FOLDER [FOLDER ...] --out municipal_sums.csv
    python municipal_check.py compare --sums municipal_sums.csv --workbook TABLE.xlsx --out municipal_check.csv

``sums`` adds up the cells of every municipality (``RegionalSchlüssel_ARS``) in ``cells.parquet`` of each
replay variant, with the in-memory changes of the mixed variants. ``compare`` needs only that file and the
census 2022 regional table "Gebaeude und Wohnungen" (sheet ``CSV-Gebäude``, rows of the level ``Gemeinde``).
This checks the cells BEFORE any rounding, so a ``_sq`` variant has the values of the variant without ``_sq``, and
``dwellings_sq`` those of the filled types. The
buildings after the placement are compared with the same table in ``yardsticks.py``.

Measures
--------
all_buildings   building total of the cells (the adjusted total where the variant has one, otherwise the
                published total) against ``GEBAEUDEART_SYS_1``
other_type      other building types against ``GEBTYPBAUWEISE__4``
multi_family    multi-family buildings against a range. The table counts N buildings with three or more
                dwellings (``ZAHLWOHNGN_HHG__3`` to ``__5``), but does not say how many of them belong to the
                other types. So the number lies between ``max(0, N - GEBTYPBAUWEISE__4)`` and N. The distance
                is 0 inside the range.
typed_buildings sum of the ten building types against ``GEBAEUDEART_SYS_1``, for information only
*_scaled        the same as ``other_type`` and ``multi_family``, for information only: in a cell whose types add up to
                more than its building total, all types are scaled down to that total. The home placement uses the
                shares of the types only, so this changes nothing there

A row ``sum`` closes every measure. Its ``distance_*`` columns are the sums of the municipal distances, not
the distance of the sums. The row ``not_in_table`` holds cells of areas the official table does not list.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

VARIANTS = ("today", "new", "new_keep_height", "new_gaps_only", "today_sq", "new_sq", "new_gaps_only_sq",
            "dwellings_sq")
#: Variants of the production file, which has no adjusted building total.
TODAY_VARIANTS = ("today", "today_sq", "dwellings_sq")
MEASURES = ("all_buildings", "other_type", "multi_family", "typed_buildings", "other_type_scaled",
            "multi_family_scaled")
SHEET, LEVEL = "CSV-Gebäude", "Gemeinde"
#: Municipalities of the eight districts in the official table.
EXPECTED_MUNICIPALITIES = 113
DISTRICTS = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
#: "Exactly zero, or changed to zero" in the official table.
ZERO_MARK = "–"
TOTAL, OTHER = "GEBAEUDEART_SYS_1", "GEBTYPBAUWEISE__4"
THREE_OR_MORE = ("ZAHLWOHNGN_HHG__3", "ZAHLWOHNGN_HHG__4", "ZAHLWOHNGN_HHG__5")


def municipal_sums(folders):
    """Buildings per municipality, measure and variant from the cells of the runs (first folder with the variant)."""
    parts = []
    for variant in VARIANTS:
        path = next(folder / variant / "cells.parquet" for folder in folders if (folder / variant).is_dir())
        cells = pd.read_parquet(path)
        cells = cells[cells.census_commune_id.notna()]
        adjusted = cells.building_total_adjusted.notna().any()
        if adjusted == (variant in TODAY_VARIANTS):
            raise ValueError(f"{variant}: adjusted building total unexpectedly {'present' if adjusted else 'missing'}")
        cells = cells.assign(
            all_buildings=cells.building_total_adjusted if adjusted else cells.building_total_published,
            other_type=cells.geb_sonst, multi_family=cells.geb_mfh, typed_buildings=cells.building_type_sum)
        too_many = cells.all_buildings.gt(0) & cells.building_type_sum.gt(cells.all_buildings)
        factor = (cells.all_buildings / cells.building_type_sum).where(too_many, 1.0)
        cells = cells.assign(other_type_scaled=cells.geb_sonst * factor, multi_family_scaled=cells.geb_mfh * factor)
        sums = cells.fillna({name: 0 for name in MEASURES}).groupby("census_commune_id")[list(MEASURES)].sum()
        parts.append(sums.rename_axis("commune_id").rename_axis("measure", axis=1).stack().rename(variant))
    table = pd.concat(parts, axis=1)
    if table.isna().any().any():
        raise ValueError("the variants do not cover the same municipalities")
    return table.reset_index()


def official_ranges(workbook):
    """Lowest and highest value the official table allows, per municipality and measure."""
    table = pd.read_excel(workbook, sheet_name=SHEET, dtype=str)
    table = table[table.Regionalebene.eq(LEVEL) & table["_RS"].str.startswith(DISTRICTS)].set_index("_RS")
    if len(table) != EXPECTED_MUNICIPALITIES or not table.index.is_unique:
        raise ValueError(f"{len(table)} municipalities, expected {EXPECTED_MUNICIPALITIES}")
    values = table[[TOTAL, OTHER, *THREE_OR_MORE]]
    marked = values.eq(ZERO_MARK)
    print(f"[municipal_check] {int(marked.sum().sum())} of {values.size} official values are marked as zero")
    values = values.mask(marked, "0").astype("int64")  # any other mark raises here
    three_or_more = values[list(THREE_OR_MORE)].sum(axis=1)
    ranges = {
        "all_buildings": (values[TOTAL], values[TOTAL]), "other_type": (values[OTHER], values[OTHER]),
        "multi_family": ((three_or_more - values[OTHER]).clip(lower=0), three_or_more),
        "typed_buildings": (values[TOTAL], values[TOTAL]),
    }
    ranges.update({f"{measure}_scaled": ranges[measure] for measure in ("other_type", "multi_family")})
    return pd.concat([pd.DataFrame({"measure": measure, "name": table.Name, "official_low": low, "official_high": high})
                      for measure, (low, high) in ranges.items()]).rename_axis("commune_id").reset_index()


def compare(sums, ranges):
    merged = sums.merge(ranges, on=["commune_id", "measure"], how="outer", indicator=True)
    if merged._merge.eq("right_only").any():
        raise ValueError("a municipality of the official table has no census cell")
    merged = merged.drop(columns="_merge")
    outside = merged[merged.official_low.isna()]
    listed = merged[merged.official_low.notna()].copy()
    distances = [f"distance_{variant}" for variant in VARIANTS]
    for variant, distance in zip(VARIANTS, distances):
        below, above = listed.official_low - listed[variant], listed[variant] - listed.official_high
        listed[distance] = below.clip(lower=0) + above.clip(lower=0)
    parts = []
    for measure in MEASURES:
        rows = listed[listed.measure.eq(measure)].sort_values("commune_id")
        rest = outside[outside.measure.eq(measure)]
        total = rows[["official_low", "official_high", *VARIANTS, *distances]].sum()
        parts += [rows,
                  pd.DataFrame([{"commune_id": "not_in_table", "name": f"{len(rest)} areas", "measure": measure,
                                 **rest[list(VARIANTS)].sum()}]),
                  pd.DataFrame([{"commune_id": "sum", "name": f"{len(rows)} municipalities", "measure": measure,
                                 **total}])]
    table = pd.concat(parts, ignore_index=True)
    table[["official_low", "official_high"]] = table[["official_low", "official_high"]].astype("Int64")
    table[[*VARIANTS, *distances]] = table[[*VARIANTS, *distances]].astype(float).round(1)
    return table[["measure", "commune_id", "name", "official_low", "official_high", *VARIANTS, *distances]]


def main():
    parser = argparse.ArgumentParser(description="Census cells against the official table per municipality.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("sums")
    command.add_argument("--runs", required=True, nargs="+", type=Path)
    command.add_argument("--out", required=True, type=Path)
    command = commands.add_parser("compare")
    command.add_argument("--sums", required=True, type=Path)
    command.add_argument("--workbook", required=True, type=Path)
    command.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "sums":
        municipal_sums(args.runs).to_csv(args.out, index=False, lineterminator="\n")
        return
    table = compare(pd.read_csv(args.sums, dtype={"commune_id": str}), official_ranges(args.workbook))
    table.to_csv(args.out, index=False, lineterminator="\n")
    print(table[table.commune_id.isin(["sum", "not_in_table"])].drop(columns="name").to_string(index=False))


if __name__ == "__main__":
    main()
