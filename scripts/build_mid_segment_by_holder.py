"""Build the size mix (KBA segment) of private and company cars from MiD 2023 (#910).

Cars are weighted with ``A_GEW``. ``ratio_to_all`` is the holder's weighted share of a segment over its share among
all cars with a known holder (private, company and other); cars without a segment take part in neither. A cell below
``MIN_EFFECTIVE_HH`` effective households keeps ratio 1. MiD 2023 B1 is restricted: the table holds aggregates only,
and a cell of fewer than ``MIN_EFFECTIVE_HH`` households holds no figure at all.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import HOLDER_MARGINS, KBA_SUBDIR, SEGMENT_BY_HOLDER_TABLE
from braunschweig.synthesis.vehicles.holder import MIN_EFFECTIVE_HH
from scripts.build_mid_age_by_segment_status import SEG_KBA_MAP
from scripts.build_mid_holder import DEFAULT_MID, _source, mid_cars

RELEASE = "MiD 2023 B1 v1.1"
DATA = REPO / "eqasim-data/data"
#: The segments MiD codes (``seg_kba`` 1 to 12); 95 ("not assignable") is a car without a segment.
MID_SEGMENTS = tuple(SEG_KBA_MAP[code] for code in range(1, 13))
#: The figures of a cell that are withheld when it has too few households.
CELL_FIGURES = ["n_cars", "n_households", "n_eff_households", "sum_w", "share"]
LOG = logging.getLogger("build_mid_segment_by_holder")


def segment_by_holder(cars: pd.DataFrame) -> pd.DataFrame:
    """Segment shares per holder and their ratio to the share among all cars.

    ``cars`` has one row per car with a known holder: ``hh``, ``weight``, ``holder`` and ``segment`` (missing for a
    car without one), as ``mid_cars`` returns them.
    """
    cars = cars.dropna(subset=["segment"])
    cells = pd.MultiIndex.from_product([MID_SEGMENTS, HOLDER_MARGINS], names=["segment", "holder"])
    grouped = cars.groupby(["segment", "holder"])
    table = grouped["weight"].agg(n_cars="size", sum_w="sum").reindex(cells, fill_value=0)
    table["n_households"] = grouped["hh"].nunique().reindex(cells, fill_value=0)
    # Kish's effective number of households: the cars of one household count as one cluster.
    household_weight = cars.groupby(["segment", "holder", "hh"])["weight"].sum()
    squares = household_weight.pow(2).groupby(level=["segment", "holder"]).sum().reindex(cells)
    table["n_eff_households"] = (table["sum_w"] ** 2 / squares).fillna(0)

    holder_weight = cars.groupby("holder")["weight"].sum()
    all_share = cars.groupby("segment")["weight"].sum() / cars["weight"].sum()
    table["share"] = table["sum_w"] / table.index.get_level_values("holder").map(holder_weight).to_numpy()
    table["supported"] = table["n_eff_households"] >= MIN_EFFECTIVE_HH
    ratio = table["share"] / table.index.get_level_values("segment").map(all_share).to_numpy()
    table["ratio_to_all"] = ratio.where(table["supported"], 1.0)

    withheld = table["n_households"] < MIN_EFFECTIVE_HH
    table = table.astype({"n_cars": "Int64", "n_households": "Int64"})
    table.loc[withheld, CELL_FIGURES] = np.nan
    return table.reset_index()[["segment", "holder", "n_cars", "n_households", "n_eff_households", "sum_w", "share",
                                "ratio_to_all", "supported"]]


def build(mid_path: Path, out_dir: Path) -> Path:
    """Read the MiD car and household files of ``mid_path`` and write the table into ``out_dir``."""
    auto = mid_path / "MiD2023_Autos.csv"
    households = mid_path / "MiD2023_Haushalte.csv"
    sha256 = {path.name: _source(path, RELEASE) for path in (auto, households)}
    cars, _ = mid_cars(
        pd.read_csv(auto, usecols=["H_ID", "A_ID", "A_HALTER", "A_GEW", "A_ANTRIEB", "seg_kba", "oek_status",
                                   "RegioStaR7"]),
        pd.read_csv(households, usecols=["H_ID", "H_ANZAUTO", "H_GEW"]))
    without = int(cars["segment"].isna().sum())
    LOG.info("cars with a known holder: %d, with a segment %d (%.2f%%), without and left out %d (%.2f%%)",
             len(cars), len(cars) - without, 100 * (1 - without / len(cars)), without, 100 * without / len(cars))
    table = segment_by_holder(cars)
    LOG.info("cells with a supported ratio: %d/%d, ratio 1 for %d", table["supported"].sum(), len(table),
             (~table["supported"]).sum())

    header = {"release": RELEASE, "script": "scripts/build_mid_segment_by_holder.py", "sha256": sha256,
              "cars_with_holder": len(cars), "cars_without_segment": without}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / SEGMENT_BY_HOLDER_TABLE
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("# " + json.dumps(header) + "\n")
        table.to_csv(stream, index=False, lineterminator="\n")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID,
                        help="folder of MiD2023_Autos.csv and MiD2023_Haushalte.csv")
    parser.add_argument("--out-dir", type=Path, default=DATA / KBA_SUBDIR)
    args = parser.parse_args()
    LOG.info("wrote %s", build(args.mid_path, args.out_dir))
