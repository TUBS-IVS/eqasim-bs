"""Extract who lives in one/two-family houses and who in apartment buildings from the Zensus 2022 grid.

The own-building draw of the home placement (issue #927, ``braunschweig.popsim.own_building_type``)
needs to know how much more often an owner, or a household of a given size, lives in a one/two-family
house than in an apartment building. The census grid publishes building type, tenure and household
size per 100 m cell but not crossed, so the profile is read from the cells of Germany whose dwellings
are (almost) all of one kind: there the households of the cell live in that kind of building.

Input: the national 100 m cell file (``--cells``, local-only), with its ten dwelling counts by
building type, the owner and renter households and the households by size. A cell counts when it has at
least ``--min-households`` households and at least ``--min-dwelling-share`` of its dwellings in one
group. The counts of the denoised file are smoothed, so no cell reaches a share of exactly 1.

ASSUMPTION: households in cells of one kind of building stand for the households of that kind of
building everywhere, also in mixed cells.

Output (``--out``, committed): ``building_type, attribute, category, share, households, cells``.
``building_type`` is ``one_two_family`` or ``apartment``; ``attribute`` is ``tenure`` (``owner``,
``renter``) or ``household_size`` (``1`` to ``6``, the last one is six and more). ``share`` is the
share of the category among the households of the building type with that attribute; ``households``
and ``cells`` describe the whole building type (the base of its shares), not the category.

Usage::

    python scripts/extract_zensus2022_household_profile_by_building_type.py \\
        --cells <national 100 m cell parquet> \\
        --out eqasim-data/data/braunschweig/calibration/zensus2022_household_profile_by_building_type.csv
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from braunschweig.popsim import control_spec, prepared_cells  # noqa: E402
from braunschweig.synthesis.locations.cell_building_signals import DWELLING_COUNT_COLS  # noqa: E402

logger = logging.getLogger("extract_zensus2022_household_profile_by_building_type")

DEFAULT_MIN_HOUSEHOLDS = 5.0
DEFAULT_MIN_DWELLING_SHARE = 0.999

#: Building type of the table -> building class of the ten dwelling columns.
CLASS_BY_BUILDING_TYPE = {"one_two_family": "efh_zfh", "apartment": "mfh"}

#: Attribute -> {category of the table: household column of the cell file}.
ATTRIBUTE_COLUMNS = {
    "tenure": {category: column for category, (column, _) in zip(
        ("owner", "renter"), control_spec._TIER2_TENURE_ENTRIES, strict=True)},
    "household_size": {str(size): column for column, size, _ in control_spec._TIER1_HH_SIZE_ENTRIES},
}


def read_cells(path) -> pd.DataFrame:
    """The household total, dwelling, tenure and size columns of the cell file, under their clean names."""
    wanted = [control_spec.HH_TOTAL_CENSUS_COLUMN,
              *(column for columns in DWELLING_COUNT_COLS.values() for column in columns),
              *(column for columns in ATTRIBUTE_COLUMNS.values() for column in columns.values())]
    raw_by_clean = {}
    for raw in pq.ParquetFile(path).schema.names:
        raw_by_clean.setdefault(prepared_cells.clean_col_name(raw), raw)
    missing = [column for column in wanted if column not in raw_by_clean]
    if missing:
        raise ValueError(f"{path} lacks the column(s) {missing}")
    cells = pd.read_parquet(path, columns=[raw_by_clean[column] for column in wanted])
    # A census column is empty where the value is withheld or 0; both add no household here.
    return cells.set_axis(wanted, axis=1).fillna(0.0).astype("float64")


def household_profile(cells: pd.DataFrame, min_households: float = DEFAULT_MIN_HOUSEHOLDS,
                      min_dwelling_share: float = DEFAULT_MIN_DWELLING_SHARE) -> pd.DataFrame:
    """The table of the module docstring from the columns of :func:`read_cells`."""
    if not 0.5 < min_dwelling_share <= 1.0:
        raise ValueError(f"min_dwelling_share must lie in (0.5, 1], got {min_dwelling_share}")
    dwellings = {name: cells[list(columns)].sum(axis=1) for name, columns in DWELLING_COUNT_COLS.items()}
    all_dwellings = sum(dwellings.values())
    households = cells[control_spec.HH_TOTAL_CENSUS_COLUMN]
    rows = []
    for building_type, building_class in CLASS_BY_BUILDING_TYPE.items():
        with np.errstate(divide="ignore", invalid="ignore"):
            dwelling_share = dwellings[building_class] / all_dwellings
        chosen = (households >= min_households) & (all_dwellings > 0) & (dwelling_share >= min_dwelling_share)
        logger.info("%s: %d of %d cells, %.0f of %.0f households", building_type, int(chosen.sum()), len(cells),
                    households[chosen].sum(), households.sum())
        for attribute, columns in ATTRIBUTE_COLUMNS.items():
            counts = cells.loc[chosen, list(columns.values())].sum()
            if not counts.sum() > 0:
                raise ValueError(f"no household with {attribute} in the {building_type} cells")
            for category, column in columns.items():
                rows.append({"building_type": building_type, "attribute": attribute, "category": category,
                             "share": counts[column] / counts.sum(),
                             "households": int(round(households[chosen].sum())), "cells": int(chosen.sum())})
    return pd.DataFrame(rows)


def _header(cells_path: Path, min_households: float, min_dwelling_share: float) -> str:
    return (
        "# Source: Zensus 2022 100 m grid of Germany (Statistische Aemter des Bundes und der Laender),\n"
        f"#   cell file {cells_path.name} (local-only), read by\n"
        "#   scripts/extract_zensus2022_household_profile_by_building_type.py (definitions live there).\n"
        f"# Cells: min_households={min_households:g}, min_dwelling_share={min_dwelling_share:g} (share of the dwellings"
        " of the cell in one group).\n"
        "# Share: of the category among the households of the building type; household_size 6 is six and more.\n"
        "# The columns households and cells describe the whole building type, not the category.\n"
        "# Modelled indicator, not an observed cross table: the grid does not cross building type with tenure or size.\n")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cells", type=Path, required=True, help="National 100 m cell parquet.")
    parser.add_argument("--out", type=Path, required=True, help="Output CSV.")
    parser.add_argument("--min-households", type=float, default=DEFAULT_MIN_HOUSEHOLDS,
                        help="Smallest number of households of a cell (default: %(default)s).")
    parser.add_argument("--min-dwelling-share", type=float, default=DEFAULT_MIN_DWELLING_SHARE,
                        help="Smallest share of one group in the dwellings of a cell (default: %(default)s).")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    table = household_profile(read_cells(args.cells), args.min_households, args.min_dwelling_share)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(_header(args.cells, args.min_households, args.min_dwelling_share))
        table.to_csv(handle, index=False, float_format="%.6f", lineterminator="\n")
    logger.info("wrote %s (%d rows)", args.out, len(table))


if __name__ == "__main__":
    main()
