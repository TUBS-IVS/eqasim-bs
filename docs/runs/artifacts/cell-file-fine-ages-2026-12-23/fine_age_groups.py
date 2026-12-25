"""Compare the single years of age of a census cell file with the published fine age groups.

The census publishes eleven "infrastructure" age groups per 1 km square (0-2, 3-5, 6-9, 10-15,
16-18, 19-24, ...). A cell file whose ages were fitted to this table is close to it; one that was
not follows the national age profile inside the ten-year groups.

Usage:
    python fine_age_groups.py CELLS_100M.parquet Zensus2022_Alter_INFR_1km-Gitter.csv OUT.csv

CELLS_100M.parquet: cell file with GITTER_ID_1km and M_AGE_0..100 / F_AGE_0..100 (only read).
The CSV is in the archive Alter_in_infrastrukturellen_Altersgruppen.zip of the official census grid
data (Destatis, licence dl-de/by-2-0). The result holds sums over squares only.
"""
import sys

import pandas as pd
import pyarrow.parquet as pq

GROUPS = {"Unter3": (0, 2), "a3bis5": (3, 5), "a6bis9": (6, 9), "a10bis15": (10, 15), "a16bis18": (16, 18),
          "a19bis24": (19, 24), "a25bis39": (25, 39), "a40bis59": (40, 59), "a60bis66": (60, 66),
          "a67bis74": (67, 74), "a75undaelter": (75, 100)}
MIN_RESIDENTS = 500  # in smaller squares the census noise of the published groups dominates


def published(csv_path):
    table = pd.read_csv(csv_path, sep=";", encoding="utf-8", na_values=["–"], low_memory=False)
    table = table.set_index(table["GITTER_ID_1km"].astype(str).str.strip())
    return table[[*GROUPS, "Insgesamt_Bevoelkerung"]].apply(pd.to_numeric).fillna(0)


def from_cells(parquet_path):
    parts = []
    columns = ["GITTER_ID_1km", *(f"{sex}_AGE_{age}" for sex in "MF" for age in range(101))]
    for batch in pq.ParquetFile(parquet_path).iter_batches(batch_size=200_000, columns=columns):
        cells = batch.to_pandas()
        groups = pd.DataFrame({name: cells[[f"{sex}_AGE_{age}" for sex in "MF" for age in range(first, last + 1)]].sum(axis=1)
                               for name, (first, last) in GROUPS.items()})
        parts.append(groups.groupby(cells["GITTER_ID_1km"].astype(str).str.strip()).sum())
    return pd.concat(parts).groupby(level=0).sum()


def main(cells_path, csv_path, out_path):
    census = published(csv_path)
    census = census[census["Insgesamt_Bevoelkerung"] >= MIN_RESIDENTS]
    cells = from_cells(cells_path).reindex(census.index).fillna(0)
    off = (cells - census[list(GROUPS)]).abs()
    result = pd.DataFrame({
        "ages": [f"{first}-{last}" for first, last in GROUPS.values()],
        "squares": len(census),
        "published_persons": census[list(GROUPS)].sum().round().astype(int).to_numpy(),
        "mean_absolute_difference_persons": off.mean().round(3).to_numpy(),
        "difference_percent_of_group": (100 * off.sum() / census[list(GROUPS)].sum()).round(2).to_numpy(),
    }, index=pd.Index(GROUPS, name="group"))
    result.to_csv(out_path, lineterminator="\n")
    print(result.to_string())


if __name__ == "__main__":
    main(*sys.argv[1:4])
