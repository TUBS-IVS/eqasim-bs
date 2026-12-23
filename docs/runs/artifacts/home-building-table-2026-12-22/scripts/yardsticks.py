"""Building types after the home placement against two outside yardsticks, over ten seeds of the rounding.

Usage (the replayed commit on PYTHONPATH):
    python yardsticks.py types --cells-today CELLS.parquet --cells-new CELLS.parquet --archive RUN_ARCHIVE \\
        --official-buildings TABLE.zip --official-dwellings TABLE.zip [--check-runs FOLDER_WITH_THE_RUNS] --out FOLDER
    python yardsticks.py compare --types FOLDER --workbook TABLE.xlsx --out rounding.csv

``types`` types every building the home stage types (centroid in a cell with a household of the archived roster)
with the production functions: ``assign_building_types``, then ``recover_mfh`` under the conditions of
``home_cell``. No household is placed. The ``_sq`` variants (see ``replay.py``) are typed once per seed, the
others have one result. ``--check-runs`` compares the types with ``buildings.parquet`` of finished replays,
building by building. Only sums and shares are written.

Yardsticks, columns of ``rounding.csv``
---------------------------------------
distance_multi_family, distance_other_type
    Per municipality of the buildings: share of the type among the typed buildings times the official number of
    buildings. Distance to the official range (multi-family) or number (other types) as in
    ``municipal_check.py``, summed over the municipalities. ``buildings_not_in_table`` stand in areas without a
    municipality, which the official table does not list. They count in ``buildings_*`` only.
municipalities_outside_range
    Municipalities whose multi-family buildings lie outside the official range.
height_separation
    Probability that a random multi-family building is higher than a random one- or two-family building, a tie
    counts half. Only buildings with a known height in cells with at least one PUBLISHED building type. 0.5 means
    that the types say nothing about the height.
height_separation_cells_without_type
    The same in the other cells. In ``today`` the height itself gives the type there, so it is no yardstick.
height_separation_filled_cells
    The same in those of the other cells where both the new file and the filled types have a type. No variant that
    fills the gaps uses the height rule there, so ``new_sq`` and ``dwellings_sq`` can be compared.
height_separation_without_recovered_blocks
    ``height_separation`` without the ``recovered_blocks_left_out`` buildings. A recovered block is a building that
    ``recover_mfh`` turns into a multi-family building, for which it uses the height. Every building that is one in
    ANY variant and seed is left out of both groups, so all variants are measured on the same buildings.
height_separation_types_shuffled
    ``height_separation`` without any use of the height in the typing: the types before the recovery of missing
    blocks, shuffled among the buildings of each cell. Mean of ``SHUFFLES`` fixed draws, the same for all variants.
    ``assign_building_types`` gives the multi-family type to the largest area x storeys first, so a part of
    ``height_separation`` comes from the typing itself. The shuffle leaves only the buildings per type and cell.
recovered_blocks
    Recovered blocks of this variant and seed in all cells.

One row per variant and seed (``seed`` is empty without a rounding by square), then the rows ``mean``, ``min`` and
``max`` over the seeds. A distance is computed per seed and then averaged.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from municipal_check import official_ranges

VARIANTS = ("today", "new", "new_gaps_only", "today_sq", "new_sq", "new_gaps_only_sq", "dwellings_sq")
TYPES = ("efh_zfh", "mfh", "sonst")
SHUFFLES = 10

logger = logging.getLogger("yardsticks")


# ---------------------------------------------------------------------------
# types: next to the archived run
# ---------------------------------------------------------------------------

class Placement:
    """The buildings of every household cell and what ``home_cell`` needs to type them."""

    def __init__(self, stages):
        from braunschweig.synthesis.locations import building_typing as bt
        from braunschweig.synthesis.locations import dwelling_slots as ds
        self.bt = bt
        buildings = stages["braunschweig.data.buildings"]
        self.candidates = bt.residential_candidates(
            buildings, stages["braunschweig.data.alkis"], stages["braunschweig.data.building_potentials"])
        # The same frame and cell rule as in home_cell. All buildings of the registry, for the number per cell.
        self.registry = ds._prepare_buildings(buildings)
        self.n_buildings = self.registry._cell_id.value_counts()
        roster = stages["synthesis.population.sampled"].drop_duplicates("household_id")
        communes = roster.groupby("ZENSUS100m").commune_id.unique()
        self.typed = self.registry[self.registry._cell_id.isin(communes.index)].reset_index(drop=True)
        # home_cell recovers a block only where all buildings and households of the cell share one municipality.
        self.cells = {}
        for cell, group in self.typed.groupby("_cell_id", sort=False):
            one = group.commune_id.nunique() == 1 and set(communes[cell]) == {group.commune_id.iat[0]}
            self.cells[cell] = (group.index.to_numpy(), group[["building_id", "area_m2", "height_m"]], one)

    def types(self, signals, geb, known):
        """Type of every building of :attr:`typed`, before and after the recovery of missing blocks.

        ``known`` keeps the result per cell and numbers of buildings, valid for one set of ``signals``.
        """
        before, after = np.empty(len(self.typed), object), np.empty(len(self.typed), object)
        for cell, (rows, footprints, one_municipality) in self.cells.items():
            counts = geb.get(cell, (0.0, 0.0, 0.0))
            if (cell, counts) not in known:
                typed = self.bt.assign_building_types(footprints, dict(zip(TYPES, counts)), None)
                final = typed
                signal = signals.get(cell)
                if signal is not None and one_municipality and signal["whg"]["mfh"] >= self.bt.MFH_MIN_DWELLINGS:
                    revised = self.bt.recover_mfh(typed, signal["whg"], signal["size_hist"], self.candidates,
                                                  signal["occupied"])
                    final = typed if revised is None else revised[0]
                known[(cell, counts)] = typed.btype.to_numpy(), final.btype.to_numpy()
            before[rows], after[rows] = known[(cell, counts)]
        return before, after


def separation(high, low):
    """Probability that a value of ``high`` exceeds one of ``low``, a tie counts half (Mann-Whitney)."""
    ranks = pd.concat([high, low]).rank()
    return (ranks.iloc[:len(high)].sum() - len(high) * (len(high) + 1) / 2) / (len(high) * len(low))


def shuffles_within_cells(cells):
    """Per shuffle, the position of the building whose type each building gets. Both stand in the same cell."""
    codes = pd.factorize(cells)[0]
    by_cell, shuffles = np.argsort(codes, kind="stable"), []
    for seed in range(SHUFFLES):
        source = np.empty(len(codes), dtype=int)
        source[by_cell] = np.lexsort((np.random.default_rng(seed).random(len(codes)), codes))
        if not np.array_equal(codes[source], codes):
            raise RuntimeError("a type was moved to another cell")
        shuffles.append(source)
    return shuffles


def height_columns(before, btype, all_recovered, height, groups, shuffles):
    """The columns of one variant and seed that need the single buildings. ``height`` 0 is an unknown height.

    ``before`` and ``btype`` are the types before and after the recovery of missing blocks.
    """
    def measure_types(types, chosen):
        return separation(*(height[chosen & (types == kind)] for kind in ("mfh", "efh_zfh")))

    chosen = {name: rows & height.gt(0) for name, rows in groups.items()}
    published = chosen["published_type"]
    return {
        "height_separation": measure_types(btype, published),
        "height_separation_cells_without_type": measure_types(btype, chosen["no_published_type"]),
        "height_separation_filled_cells": measure_types(btype, chosen["filled"]),
        "height_separation_without_recovered_blocks": measure_types(btype, published & ~all_recovered),
        "height_separation_types_shuffled": np.mean([measure_types(before[source], published) for source in shuffles]),
        "recovered_blocks": int((before != btype).sum()),
        "recovered_blocks_left_out": int((published & all_recovered).sum()),
    }


def count_types(args):
    import replay
    from replay import CELL, GEB_COLUMNS, PRODUCTION_LOADER, ROUNDED_VARIANTS, CellFile, cbs, require

    replay.verify_source(Path(replay.hc.__file__).resolve().parents[3])
    stages = replay.load_stages(replay.input_paths(args.archive), [])
    place = Placement(stages)
    typed = place.typed
    logger.info("[yardsticks] %d buildings in %d household cells", len(typed), len(place.cells))
    cell_files = {name: CellFile(name, args.cells_today, args.cells_new) for name in VARIANTS[:3]}
    cell_files["dwellings"] = CellFile("dwellings_sq", args.cells_today, args.cells_new, replay.read_filled_types(
        args.official_buildings, args.official_dwellings, args.cells_today, stages))
    has_type = {name: typed._cell_id.map(cell_file.census_types(place.n_buildings.index).set_index(CELL).sum(axis=1))
                .gt(0) for name, cell_file in cell_files.items()}
    groups = {"published_type": has_type["today"], "no_published_type": ~has_type["today"],
              "filled": ~has_type["today"] & has_type["new"] & has_type["dwellings"]}

    counts, results = [], []
    for variant, cell_file in cell_files.items():
        cells = cell_file.mix(PRODUCTION_LOADER(cell_file.path, list(place.cells)))
        frame = cbs.cell_signals(cells)
        signals = {row[CELL]: {"whg": {kind: float(row[f"whg_{kind}"]) for kind in TYPES},
                               "occupied": float(row["occupied"]), "size_hist": row["size_hist"]}
                   for row in frame.to_dict("records")}
        known = {}
        rounded_variant = next(name for name, partner in ROUNDED_VARIANTS.items() if partner == variant)
        census = {cell: tuple(map(float, row)) for cell, *row in frame[[CELL, *GEB_COLUMNS]].itertuples(index=False)}
        runs = [(variant, "", census)] if variant in VARIANTS else []
        for seed in range(args.first_seed, args.first_seed + args.seeds):
            cell_file.round_types(place.n_buildings, seed)
            runs.append((rounded_variant, seed, {
                **census, **{cell: tuple(map(float, row)) for cell, *row in cell_file.rounded.itertuples()}}))
        for name, seed, geb in runs:
            before, after = place.types(signals, geb, known)
            result = typed[["building_id", "commune_id"]].assign(btype=after)
            results.append((name, seed, before, after))
            finished = args.check_runs and (args.check_runs / name / "manifest.json").exists()
            if finished and seed in ("", args.first_seed):
                stored = pd.read_parquet(args.check_runs / name / "buildings.parquet").set_index("building_id").btype
                require(stored.notna().sum() == len(result) and
                        (result.building_id.map(stored) == result.btype).all(), f"{name}: types of the replay")
                logger.info("[yardsticks] %s: all %d types equal to the replay", name, len(result))
            table = result.groupby(["commune_id", "btype"]).size().rename("buildings").reset_index()
            counts.append(table.assign(variant=name, seed=seed))
            logger.info("[yardsticks] %s %s: %s", name, seed, result.btype.value_counts().to_dict())
    all_recovered = np.logical_or.reduce([before != after for *_, before, after in results])
    logger.info("[yardsticks] %d buildings are a recovered block in any run", all_recovered.sum())
    shuffles = shuffles_within_cells(typed._cell_id)
    heights = [{"variant": name, "seed": seed,
                **height_columns(before, after, all_recovered, typed.height_m, groups, shuffles)}
               for name, seed, before, after in results]
    pd.concat(counts).to_csv(args.out / "yardstick_types.csv", index=False, lineterminator="\n")
    pd.DataFrame(heights).to_csv(args.out / "yardstick_heights.csv", index=False, lineterminator="\n")


# ---------------------------------------------------------------------------
# compare: next to the official table
# ---------------------------------------------------------------------------

def measure(types, heights, ranges):
    """All columns of ``rounding.csv`` for one variant and seed."""
    table = types.pivot_table(index="commune_id", columns="btype", values="buildings", aggfunc="sum", fill_value=0)
    table = table.reindex(columns=TYPES, fill_value=0)
    out = {f"buildings_{kind}": int(table[kind].sum()) for kind in TYPES}
    municipalities = ranges["all_buildings"].index
    if not set(municipalities) <= set(table.index):
        raise ValueError("a municipality of the official table has no typed building")
    out["buildings_not_in_table"] = int(table.drop(index=municipalities).to_numpy().sum())
    table = table.loc[municipalities]
    scale = ranges["all_buildings"].official_low / table.sum(axis=1)
    for name, measure_name, kind in (("distance_multi_family", "multi_family", "mfh"),
                                     ("distance_other_type", "other_type", "sonst")):
        value, official = table[kind] * scale, ranges[measure_name]
        distance = (official.official_low - value).clip(lower=0) + (value - official.official_high).clip(lower=0)
        out[name] = distance.sum()
        if kind == "mfh":
            out["municipalities_outside_range"] = int(distance.gt(0).sum())
    return {**out, **heights}


def compare(folder, workbook):
    types = pd.read_csv(folder / "yardstick_types.csv", dtype={"commune_id": str, "seed": str}, keep_default_na=False)
    heights = pd.read_csv(folder / "yardstick_heights.csv", dtype={"seed": str}, keep_default_na=False)
    ranges = {name: part.set_index("commune_id") for name, part in official_ranges(workbook).groupby("measure")}
    rows, keys = [], ["variant", "seed"]
    heights = heights.set_index(keys).to_dict("index")
    measured = {key: measure(part, heights[key], ranges) for key, part in types.groupby(keys)}
    for variant in VARIANTS:
        seeds = sorted(seed for name, seed in measured if name == variant)
        runs = [measured[(variant, seed)] for seed in seeds]
        rows += [{"variant": variant, "seed": seed, **run} for seed, run in zip(seeds, runs)]
        if len(seeds) > 1:
            rows += [{"variant": variant, "seed": name, **getattr(pd.DataFrame(runs), name)()}
                     for name in ("mean", "min", "max")]
    table = pd.DataFrame(rows)
    for column in table.columns[2:]:
        table[column] = table[column].round(6 if column.startswith("height") else 1)
    return table


def main():
    parser = argparse.ArgumentParser(description="Building types after the placement against two outside yardsticks.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("types")
    command.add_argument("--cells-today", required=True, type=Path)
    command.add_argument("--cells-new", required=True, type=Path)
    command.add_argument("--official-buildings", required=True, type=Path)
    command.add_argument("--official-dwellings", required=True, type=Path)
    command.add_argument("--archive", required=True, type=Path)
    command.add_argument("--check-runs", type=Path, help="folder with finished replays to compare the types with")
    command.add_argument("--first-seed", type=int, default=1234, help="random_seed of the model (default: 1234)")
    command.add_argument("--seeds", type=int, default=10)
    command.add_argument("--out", required=True, type=Path)
    command = commands.add_parser("compare")
    command.add_argument("--types", required=True, type=Path)
    command.add_argument("--workbook", required=True, type=Path)
    command.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "types":
        logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
        args.out.mkdir(parents=True, exist_ok=True)
        count_types(args)
        return
    table = compare(args.types, args.workbook)
    table.to_csv(args.out, index=False, lineterminator="\n")
    print(table[~table.seed.str.isdigit()].T.to_string())


if __name__ == "__main__":
    main()
