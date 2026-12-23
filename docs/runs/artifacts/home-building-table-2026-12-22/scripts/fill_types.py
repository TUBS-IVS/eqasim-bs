"""Fill the building types a census cell does not publish from its published dwellings by building type.

The census publishes two 100 m tables by the same ten building types: buildings with living space, and dwellings.
Small building numbers are suppressed, so a cell can have a building total without (all) types. The dwelling
table often still shows which types stand there. :func:`fill_from_dwellings` counts, per cell and type:

1. the published number of buildings, where there is one;
2. otherwise, where dwellings are published, ``dwellings / dwellings per building``, limited to 1 to 2. Where dwellings
   of a type are, at least one building of it stands. ASSUMPTION: there are at most 2, because the tables never show a
   1 or 2. The noise shifts a number by at most 4, so an unpublished number can also be a true 3 or 4;
3. the rest of the published building total as one- or two-family buildings. ASSUMPTION: a multi-family building has
   at least three dwellings and would show in the dwelling table.

Input: the official files ``Gebaeude_mit_Wohnraum_nach_Gebaeudetyp_Groesse.zip`` and
``Wohnungen_nach_Gebaeudetyp_Groesse.zip`` (census 2022, 100 m grid), read by :func:`read_official`.
"""
from __future__ import annotations

import zipfile

import pandas as pd

TOTAL = "total"
#: Dwellings per building of the ten types: 1 and 2 by definition for the one- and two-family types, the others from the
#: official 1 km tables of the study region. ``dwellings_per_building.py`` computes them and checks all ten. The 100 m
#: cells would give too small a number for the multi-family types, because 1 and 2 buildings appear there as 0 or 3.
DWELLINGS_PER_BUILDING = {
    "FreiEFH": 1.0, "EFH_DHH": 1.0, "EFH_Reihenhaus": 1.0, "Freist_ZFH": 2.0, "ZFH_DHH": 2.0, "ZFH_Reihenhaus": 2.0,
    "MFH_3bis6Wohnungen": 4.30, "MFH_7bis12Wohnungen": 8.40, "MFH_13undmehrWohnungen": 22.3,
    "AndererGebaeudetyp": 2.66}
_TYPES = list(DWELLINGS_PER_BUILDING)
CLASSES = {"geb_efh_zfh": _TYPES[:6], "geb_mfh": _TYPES[6:9], "geb_sonst": _TYPES[9:]}


def read_official(path, cell_ids, grid="100m"):
    """The ten types and the total of the given cells of one grid (100m or 1km). An unpublished number is empty."""
    cell_ids = set(cell_ids)
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if f"{grid}-Gitter" in name and name.lower().endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"{path}: {len(members)} files for the {grid} grid, expected one")
        with archive.open(members[0]) as handle:
            chunks = pd.read_csv(handle, sep=";", dtype=str, encoding="utf-8", chunksize=400_000)
            table = pd.concat([chunk[chunk.iloc[:, 0].isin(cell_ids)] for chunk in chunks])
    table = table.set_index(table.columns[0]).rename_axis(f"ZENSUS{grid}")
    totals = [name for name in table if name.startswith("Insgesamt")]
    if len(totals) != 1 or not set(_TYPES) <= set(table) or table.index.duplicated().any():
        raise ValueError(f"{path}: not the expected columns or a cell twice: {list(table)}")
    table = table[[totals[0], *_TYPES]].rename(columns={totals[0]: TOTAL})
    # Any other mark than the dash of an unpublished number raises here.
    return table.apply(lambda column: pd.to_numeric(column.str.replace(",", ".").mask(column.eq("–"))))


def published_classes(buildings):
    """The published buildings per class, a missing number counts 0."""
    return pd.DataFrame({name: buildings[types].fillna(0).sum(axis=1) for name, types in CLASSES.items()})


def fill_from_dwellings(buildings, dwellings):
    """Buildings per class (``geb_*``, not whole) of every cell in one of the tables. See the module text."""
    cells = buildings.index.union(dwellings.index)
    published = buildings.reindex(cells).fillna(0)
    present = dwellings.reindex(cells).fillna(0)[_TYPES]
    estimate = present.div(pd.Series(DWELLINGS_PER_BUILDING)).clip(1, 2).where(present.gt(0), 0.0)
    numbers = published[_TYPES].where(published[_TYPES].gt(0), estimate)
    out = pd.DataFrame({name: numbers[types].sum(axis=1) for name, types in CLASSES.items()})
    out["geb_efh_zfh"] += (published[TOTAL] - numbers.sum(axis=1)).clip(lower=0)
    return out
