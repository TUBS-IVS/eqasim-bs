"""Compare the variants of replay.py. Writes sums, shares and medians only.

Usage (next to the run folders, with the replayed commit on PYTHONPATH):
    python compare.py --runs FOLDER --earlier-runs FOLDER --official-dwellings TABLE.zip --out FOLDER

Both folders hold one folder per variant, named like the variant: ``--runs`` ``today`` and the ``_sq`` variants,
``--earlier-runs`` ``today`` and the other variants, replayed before the rounding by square was written. The script
stops unless all runs of a folder used the same code, replay script, settings and inputs and differ in the census
cells only, and unless ``today`` gave the same tables in both folders. A ``_sq`` variant must differ from the
variant without ``_sq`` in the rounding only: same households, buildings, census counts and cells without a type
(:func:`check_rounding`). ``dwellings_sq`` has no such partner, its types must contain the published ones.

Files
-----
comparison.csv      ``metric, group`` and one column per variant
type_changes.csv    buildings by building type today and in the variant, with height, footprint and storeys. The cell
                    class ``published_type`` is ``partial`` and ``complete`` together
limits.csv          ``check, group, n, value``: numbers behind the limits of the yardsticks (:func:`limits`)
replay_inputs.json  code commit and SHA256 of all inputs, runtime and peak memory of every run

Definitions
-----------
Share of matching households: households whose assigned building has the type they want, before the residual
moves, divided by ALL households of the group, also those without a building in their cell.
Matches by published dwellings: the wanted type of a household comes from a dwellings table that was adjusted like
the buildings, so a house can match a type the census does not show in the cell. ``matched_type_published``: the
official 100 m table has dwellings of the wanted type in the cell. ``matched_type_zero``: it has dwellings by type
there, but none of the wanted one (a small number can be suppressed). ``matched_no_types``: it has no dwellings by
type in the cell. The ``households_*`` rows of the same names are the households they come from.
``cell_class``: how complete the PUBLISHED building types of the cell are (``cell_classes`` in replay.py). It
always comes from the production cell file, so the groups are the same in every variant.
Buildings of a type: the home stage gives a cell with k registry buildings ``round(k * share)`` buildings of a
type, where the share comes from the census types of the cell. ``buildings_from_census_types`` counts them
(before the recovery of missing blocks), ``buildings_before_rounding`` is the sum of ``k * share`` over the same
cells. The gap between both is lost or gained by rounding within single cells. In a ``_sq`` variant all cells of a
1 km square are rounded together, and the buildings before rounding are those of the variant without ``_sq``.
``buildings_from_height_only`` are the buildings in cells where the variant has no census type.
Dwellings that change building: half of the summed absolute differences per building against ``today``,
divided by all dwellings of ``today``.
Storeys: ``max(1, round(height / 3))``, as in ``building_typing``. Buildings without a height have own rows
(``height_known`` = no) and no storeys. Medians and storey shares of fewer than ``MIN_BUILDINGS`` buildings
are left empty, because they would describe single buildings.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import fill_types
from replay import (CELL, CITY_PREFIX, MIXED_VARIANTS, ROUNDED_VARIANTS, TODAY_VARIANTS, VARIANTS, bt, cell_classes,
                    derive_1km_parent_id, require, sha256)

TYPES = ("efh_zfh", "mfh", "sonst")
CLASSES = ("no_buildings", "no_type", "partial", "complete")
MIN_BUILDINGS = 5
FLOOR_HEIGHT_M = 3.0


def load_runs(folder, earlier_folder):
    """All variants, ``today`` from ``folder``. Checks that the runs can be compared."""
    current = load_folder(folder, ["today", *ROUNDED_VARIANTS])
    earlier = load_folder(earlier_folder, [variant for variant in VARIANTS if variant not in ROUNDED_VARIANTS])
    new_cells = earlier["new"]["manifest"]["inputs"]["cells"]["sha256"]
    for runs in (current, earlier):
        check_same_basis(runs, new_cells)
    one, other = earlier.pop("today"), current["today"]
    for name in ("households", "buildings", "cells"):
        require(one[name].equals(other[name][one[name].columns]), f"today: same {name} in both folders")
    for name in ("home_cell_report", "dwelling_slots_report"):
        # The later code reports more numbers.
        require(one[name] == {key: other[name].get(key) for key in one[name]}, f"today: same {name} in both folders")
    require(one["manifest"]["settings"] == other["manifest"]["settings"], "today: same settings in both folders")
    for name, entry in one["manifest"]["inputs"].items():
        require(other["manifest"]["inputs"][name]["sha256"] == entry["sha256"], f"today: same {name} in both folders")
    runs = {**current, **earlier}
    return {variant: runs[variant] for variant in VARIANTS}


def load_folder(folder, variants):
    runs = {}
    for variant in variants:
        path = folder / variant
        run = {name: pd.read_parquet(path / f"{name}.parquet") for name in ("households", "buildings", "cells")}
        for name in ("manifest", "home_cell_report", "dwelling_slots_report"):
            run[name] = json.loads((path / f"{name}.json").read_text(encoding="utf-8"))
        require(run["manifest"]["variant"] == variant and not run["manifest"]["test_municipalities"],
                f"{variant} is a full run")
        runs[variant] = run
    return runs


def check_same_basis(runs, new_cells):
    """All runs share code, script, settings, inputs, households and buildings. Only the cells differ."""
    today = runs["today"]["manifest"]
    require(new_cells != today["inputs"]["cells"]["sha256"], "the new cell file is another file")
    for variant, run in runs.items():
        manifest = run["manifest"]
        for key in ("code_commit", "source_blobs", "script_sha256", "fill_script_sha256", "environment"):
            require(manifest.get(key) == today.get(key), f"{variant}: same {key}")
        different = {key for key in today["settings"] if manifest["settings"].get(key) != today["settings"][key]}
        require(different <= {"braunschweig.population.popsim.cells_100m_path"}
                and set(manifest["settings"]) == set(today["settings"]), f"{variant}: same settings")
        for name, entry in today["inputs"].items():
            if name != "cells":
                require(manifest["inputs"][name]["sha256"] == entry["sha256"], f"{variant}: same {name}")
        cells_used = today["inputs"]["cells"]["sha256"] if variant in TODAY_VARIANTS else new_cells
        require(manifest["inputs"]["cells"]["sha256"] == cells_used, f"{variant}: same cell file")
        if variant in MIXED_VARIANTS:
            require(manifest["inputs"]["cells_today"]["sha256"] == today["inputs"]["cells"]["sha256"],
                    f"{variant}: same production cell file")
        roster = ["household_id", "commune_id", CELL, "wanted_btype", "persons"]
        require(run["households"][roster].equals(runs["today"]["households"][roster]), f"{variant}: same households")
        registry = ["building_id", "area_m2", "height_m", "centroid_cell"]
        require(run["buildings"][registry].equals(runs["today"]["buildings"][registry]), f"{variant}: same buildings")
        census = [CELL, "whg_efh_zfh", "whg_mfh", "whg_sonst", "occupied", "building_total_published",
                  "census_persons_adjusted", "households"]
        require(set(run["cells"][CELL]) >= set(run["households"][CELL]), f"{variant}: household cells present")
        both = run["cells"][census].merge(runs["today"]["cells"][census], on=CELL, suffixes=("", "_today"))
        for column in census[1:]:
            require(both[column].equals(both[f"{column}_today"].rename(column)), f"{variant}: same {column} per cell")


def check_types(runs, classes):
    """The two mixed variants carry the building types they promise."""
    def types(variant, wanted):
        cells = runs[variant]["cells"].set_index(CELL)
        cells = cells[cells.index.isin(classes.index[classes.isin(wanted)])]
        return cells[[f"geb_{kind}" for kind in TYPES]].fillna(0).sort_index()

    def same(one, other, wanted):
        left, right = types(one, wanted), types(other, wanted)
        common = left.index.intersection(right.index)
        return np.array_equal(left.loc[common], right.loc[common])

    require(same("new_gaps_only", "today", ["complete"]), "new_gaps_only keeps complete published types")
    require(same("new_gaps_only", "new", ["no_buildings", "no_type", "partial"]), "new_gaps_only fills the gaps")
    require(types("new_keep_height", ["no_type"]).to_numpy().max() == 0, "new_keep_height keeps cells without type")
    require(same("new_keep_height", "new", ["no_buildings", "partial", "complete"]), "new_keep_height elsewhere new")


def check_rounding(runs):
    """A ``_sq`` variant differs from its partner in the rounding only, and the rounding keeps what it promises."""
    counts, whole = [f"geb_{kind}" for kind in TYPES], [f"rounded_{kind}" for kind in TYPES]
    for variant, partner in ROUNDED_VARIANTS.items():
        filled = partner not in runs
        partner = "today" if filled else partner
        cells, other = (runs[name]["cells"].set_index(CELL) for name in (variant, partner))
        common = cells.index.intersection(other.index)
        require(set(cells.index[cells.households.gt(0)]) <= set(common)
                and set(cells.index[cells.n_registry_buildings.gt(0)]) <= set(common), f"{variant}: same cells")
        if filled:
            more = cells.loc[common, counts].fillna(0) - other.loc[common, counts].fillna(0)
            require(more.ge(-1e-6).all(axis=None), f"{variant}: published types are kept")
        else:
            # Same census counts, hence the same cells without a type.
            require(cells.loc[common, counts].equals(other.loc[common, counts]), f"{variant}: same census counts")
        require(other.reindex(columns=whole).isna().all(axis=None), f"{partner}: no rounding by square")
        rounded = cells[cells[whole].notna().all(axis=1)]
        expected = cells.index[cells.n_registry_buildings.gt(0) & cells[counts].clip(lower=0).sum(axis=1).gt(0)]
        require(set(rounded.index) == set(expected) and cells[whole].notna().any(axis=1).sum() == len(rounded),
                f"{variant}: all cells with a building and a type are rounded, no other")
        require(rounded[whole].sum(axis=1).eq(rounded.n_registry_buildings).all(), f"{variant}: buildings per cell")
        weights = rounded[counts].astype("float64")
        real = weights.mul(rounded.n_registry_buildings / weights.sum(axis=1), axis=0).set_axis(whole, axis=1)
        square = rounded.index.map(derive_1km_parent_id)
        for level, gap in (("cell", rounded[whole] - real),
                           ("square", (rounded[whole] - real).groupby(square).sum())):
            require(gap.abs().lt(1).all(axis=None), f"{variant}: every {level} rounded up or down")
        # Buildings outside the rounded cells have the type of the partner.
        table, before = runs[variant]["buildings"], runs[partner]["buildings"]
        outside = ~table.centroid_cell.isin(rounded.index)
        require(table.btype[outside].equals(before.btype[outside]), f"{variant}: same types in the other cells")


def comparison(runs, classes):
    """One row per metric and group, one column per variant."""
    rows = {}

    def put(metric, group, variant, value):
        rows.setdefault((metric, group), {})[variant] = value

    today = runs["today"]["households"]
    city = today.commune_id.astype(str).str.startswith(CITY_PREFIX)
    cell_class = today[CELL].map(classes)
    require(cell_class.notna().all(), "every household cell has a class")
    groups = {"all": pd.Series(True, index=today.index)}
    groups.update({f"wanted_{kind}": today.wanted_btype.eq(kind) for kind in TYPES})
    groups.update({"city": city, "surroundings": ~city})
    groups.update({f"cells_{name}": cell_class.eq(name) for name in CLASSES})
    for whole in (TYPES, ("city", "surroundings"), CLASSES):
        parts = [groups.get(name, groups.get(f"wanted_{name}", groups.get(f"cells_{name}"))) for name in whole]
        require(sum(int(part.sum()) for part in parts) == len(today), "groups split all households")

    cells_today = runs["today"]["cells"].set_index(CELL).households_matched
    slots_today = runs["today"]["buildings"].dwelling_slots
    for variant, run in runs.items():
        households, report = run["households"], run["home_cell_report"]
        moves, dwellings = report["residuals"], run["dwelling_slots_report"]
        matched = households.type_matched
        for name, rows_in_group in groups.items():
            n = int(rows_in_group.sum())
            put("households", name, variant, n)
            put("households_matched", name, variant, int(matched[rows_in_group].sum()))
            put("households_matched_share", name, variant, matched[rows_in_group].sum() / n)
            put("households_gained_vs_today", name, variant, int((matched & ~today.type_matched)[rows_in_group].sum()))
            put("households_lost_vs_today", name, variant, int((~matched & today.type_matched)[rows_in_group].sum()))
        require(rows[("households_matched_share", "all")][variant] == report["type_match_rate"], "share as reported")
        change = run["cells"].set_index(CELL).households_matched.sub(cells_today, fill_value=0)
        for name in ("all", *CLASSES):
            part = change if name == "all" else change[change.index.map(classes) == name]
            group = name if name == "all" else f"cells_{name}"
            put("cells_better_than_today", group, variant, int(part.gt(0).sum()))
            put("cells_worse_than_today", group, variant, int(part.lt(0).sum()))
        put("dwellings_without_building_of_their_type_share", "all", variant,
            report["reapportioned_weight"] / report["dwelling_weight"])
        for key in ("n_overcapacity", "n_recovered_mfh", "n_mfh_other_municipality", "n_geb_counts_zero_hh"):
            put(key, "all", variant, report[key])
        put("households_moved", "all", variant, moves["households"])
        put("persons_moved", "all", variant, moves["persons"])
        for size in ("100m", "1km"):
            for when in ("before", "after"):
                put(f"person_error_{when}_moves", size, variant, moves[f"error_{size}_{when}"])
        slots = run["buildings"].dwelling_slots
        put("dwellings_in_buildings", "all", variant, float(slots.sum()))
        put("dwellings_changing_building_share", "all", variant,
            float((slots - slots_today).abs().sum() / 2 / slots_today.sum()))
        put("dwellings_area_fallback_share", "all", variant, dwellings["area_fallback_share"])
        put("buildings_without_dwelling", "all", variant, dwellings["n_without_dwellings"])
        for metric, counts in building_type_counts(run).items():
            for kind, count in counts.items():
                put(metric, kind, variant, count)
    require(all(set(row) == set(VARIANTS) for row in rows.values()), "no empty value in the comparison")
    return pd.DataFrame([{"metric": metric, "group": group, **{v: plain(row[v]) for v in VARIANTS}}
                         for (metric, group), row in rows.items()], dtype=object)


def plain(value):
    """Counts as whole numbers, everything else with six decimals."""
    return str(int(value)) if isinstance(value, (int, np.integer)) else f"{float(value):.6f}"


def published_dwellings(runs, path):
    """Published dwellings per cell and type, 0 where the official table shows none."""
    cells = runs["today"]["cells"][CELL]
    official = fill_types.read_official(path, cells)
    require(sha256(path) == runs["dwellings_sq"]["manifest"]["inputs"]["official_dwellings"]["sha256"],
            "the dwellings table of the replay")
    # The class names of the building table hold for the dwellings as well, both have the same ten types.
    table = fill_types.published_classes(official).reindex(cells).fillna(0)
    return table.set_axis(TYPES, axis=1)


def backed_matches(runs, dwellings):
    """Matching households by what the census publishes about dwellings of the wanted type in their cell."""
    roster = runs["today"]["households"][[CELL, "wanted_btype"]]
    shown = dwellings.gt(0).stack().reindex(pd.MultiIndex.from_frame(roster)).to_numpy(dtype=bool)
    any_type = roster[CELL].map(dwellings.sum(axis=1).gt(0)).to_numpy(dtype=bool)
    kinds = {"type_published": shown, "type_zero": any_type & ~shown, "no_types": ~any_type}
    rows = []
    for name, chosen in kinds.items():
        for group in ("all", *TYPES):
            part = chosen if group == "all" else chosen & roster.wanted_btype.eq(group).to_numpy()
            matched = {v: int((run["households"].type_matched.to_numpy() & part).sum()) for v, run in runs.items()}
            label = group if group == "all" else f"wanted_{group}"
            rows.append((f"households_{name}", label, {v: int(part.sum()) for v in runs}))
            rows.append((f"matched_{name}", label, matched))
            rows.append((f"matched_{name}_share", label, {v: n / part.sum() for v, n in matched.items()}))
    for variant, run in runs.items():
        require(sum(row[variant] for metric, group, row in rows if group == "all" and metric in
                    [f"matched_{name}" for name in kinds]) == run["households"].type_matched.sum(), "every match once")
    return pd.DataFrame([{"metric": metric, "group": group, **{v: plain(row[v]) for v in VARIANTS}}
                         for metric, group, row in rows], dtype=object)


def building_type_counts(run):
    """Buildings per type, split by where the type comes from (see the module text)."""
    buildings = run["buildings"][run["buildings"].btype.notna()]
    cells = run["cells"].set_index(CELL)
    first_type = buildings.btype.mask(buildings.recovered_mfh, "efh_zfh")  # recovery only turns efh_zfh into mfh
    with_types = buildings.centroid_cell.map(cells.building_type_sum).gt(0)
    k = buildings.centroid_cell[with_types].value_counts()
    counts = {"buildings_typed": {}, "buildings_from_census_types": {}, "buildings_before_rounding": {},
              "buildings_from_height_only": {}}
    for kind in TYPES:
        share = cells[f"geb_{kind}"].reindex(k.index) / cells.building_type_sum.reindex(k.index)
        counts["buildings_typed"][kind] = int(buildings.btype.eq(kind).sum())
        counts["buildings_from_census_types"][kind] = int((first_type.eq(kind) & with_types).sum())
        counts["buildings_before_rounding"][kind] = float((k * share).sum())
        counts["buildings_from_height_only"][kind] = int((first_type.eq(kind) & ~with_types).sum())
    require(np.isclose(sum(counts["buildings_before_rounding"].values()), k.sum()), "shares add up to 1")
    return counts


def describe(buildings):
    """Count, medians and storey shares of one group of buildings with the same ``height_known``."""
    n, height = len(buildings), buildings.height_m
    known = bool(n) and height.gt(0).all()
    storeys = np.maximum(1, np.round(height / FLOOR_HEIGHT_M))
    enough = n >= MIN_BUILDINGS
    return {
        "n_buildings": n,
        "median_height_m": round(float(height.median()), 2) if known and enough else None,
        "median_footprint_m2": round(float(buildings.area_m2.median()), 1) if enough else None,
        "share_min_3_storeys": round(float(storeys.ge(3).mean()), 4) if known and enough else None,
        "share_min_4_storeys": round(float(storeys.ge(4).mean()), 4) if known and enough else None,
    }


def type_changes(runs, classes):
    """Buildings in cells with households, by type today and in the variant."""
    today = runs["today"]["buildings"]
    typed = today.btype.notna()
    cell_class = today.centroid_cell.map(classes)
    rows = []
    for variant in VARIANTS[1:]:
        buildings = runs[variant]["buildings"]
        require(buildings.btype.notna().equals(typed), f"{variant}: same typed buildings")
        frame = buildings.assign(type_today=today.btype, cell_class=cell_class)[typed]
        frame["height_known"] = np.where(frame.height_m.gt(0), "yes", "no")
        require(frame.cell_class.notna().all(), "every typed building has a cell class")
        for name in ("all", *CLASSES, "published_type"):
            part = (frame if name == "all" else frame[frame.cell_class.isin(["partial", "complete"])]
                    if name == "published_type" else frame[frame.cell_class.eq(name)])
            for before in TYPES:
                for after in TYPES:
                    pair = part[part.type_today.eq(before) & part.btype.eq(after)]
                    for known in ("yes", "no"):
                        rows.append({"variant": variant, "cell_class": name, "type_today": before,
                                     "type_variant": after, "height_known": known,
                                     **describe(pair[pair.height_known.eq(known)])})
            # Groups of point 5 of the decision rule.
            extra = {
                ("not_mfh", "mfh"): part.type_today.ne("mfh") & part.btype.eq("mfh"),
                ("mfh", "any"): part.type_today.eq("mfh"),
            }
            for (before, after), chosen in extra.items():
                for known in ("yes", "no"):
                    rows.append({"variant": variant, "cell_class": name, "type_today": before,
                                 "type_variant": after, "height_known": known,
                                 **describe(part[chosen & part.height_known.eq(known)])})
    table = pd.DataFrame(rows)
    pairs = table[table.type_today.isin(TYPES) & table.type_variant.isin(TYPES)]
    for variant in VARIANTS[1:]:
        counts = pairs[pairs.variant.eq(variant)].groupby("cell_class").n_buildings.sum()
        require(counts["all"] == counts[[*CLASSES]].sum() == int(typed.sum()), "all typed buildings counted once")
    return table


def limits(runs, classes, dwellings):
    """Numbers that show what the yardsticks can and cannot tell. Classes come from the published types.

    ``building_total_only``: cells with a published building total, but neither buildings nor dwellings by type.
    ``dwellings_sq`` counts all buildings there as one- or two-family buildings. ``n`` are the cells, ``value`` the
    buildings. ``placement_cells`` have a household and a registry building, only there a type matters.
    """
    rows = []
    cells = runs["today"]["cells"].set_index(CELL)
    total = cells.building_total_published.fillna(0)
    above = cells.households.gt(0) & total.gt(0) & (cells.building_type_sum - total).ge(0.5)
    for name, column in (("published_types", cells.building_type_sum), ("published_total", total)):
        rows.append(("types_add_up_to_more_than_the_buildings", name, int(above.sum()), column[above].sum()))

    buildings = runs["today"]["buildings"]
    buildings = buildings[buildings.btype.notna()].reset_index(drop=True)
    no_type = cells.building_type_sum.fillna(0).le(0) & dwellings.sum(axis=1).reindex(cells.index).le(0)
    total_only = total.gt(0) & no_type
    placed = total_only & cells.households.gt(0) & cells.n_registry_buildings.gt(0)
    there = buildings[buildings.centroid_cell.map(placed)]
    require(len(there) == cells.n_registry_buildings[placed].sum(), "every building of these cells is typed")
    # Without a type in the cell, the height rule gives the type in ``today``.
    by_height = there.btype.eq("mfh") & ~there.recovered_mfh
    rows += [("building_total_only_all_cells", "published_buildings", int(total_only.sum()), total[total_only].sum()),
             ("building_total_only_placement_cells", "published_buildings", int(placed.sum()), total[placed].sum()),
             ("building_total_only_placement_cells", "registry_buildings", int(placed.sum()), len(there)),
             ("building_total_only_placement_cells", "multi_family_by_the_height_rule", int(placed.sum()),
              by_height.sum())]

    # Published numbers only, no new type: how high is the smallest multi-family building of a cell?
    buildings["volume"] = [bt.building_volume(a, h) for a, h in zip(buildings.area_m2, buildings.height_m)]
    fits = buildings.centroid_cell.map(classes.eq("complete") & (cells.building_type_sum - total).abs().lt(0.01))
    is_mfh = buildings.btype.eq("mfh") & ~buildings.recovered_mfh
    n_mfh = is_mfh.groupby(buildings.centroid_cell).transform("sum")
    k = buildings.groupby("centroid_cell").building_id.transform("size")
    candidates = buildings[fits & is_mfh & n_mfh.ge(2) & n_mfh.lt(k)]
    height = candidates.loc[candidates.groupby("centroid_cell").volume.idxmin(), "height_m"]
    height = height[height.gt(0)]
    rows.append(("smallest_published_multi_family_building", "median_height_m", len(height), height.median()))

    # Do the shares of multi-family buildings follow the height of the buildings within a square?
    known = buildings[buildings.height_m.gt(0)].groupby("centroid_cell").height_m.agg(["mean", "size"])
    known = known[known["size"].ge(3)]
    square = known.index.map(derive_1km_parent_id)
    for variant, columns in (("today", "geb"), ("new", "geb"), ("dwellings_sq", "geb"), ("today_sq", "rounded"),
                             ("new_sq", "rounded"), ("dwellings_sq", "rounded")):
        table = runs[variant]["cells"].set_index(CELL)[[f"{columns}_{kind}" for kind in TYPES]].reindex(known.index)
        share = table[f"{columns}_mfh"] / table.sum(axis=1).where(lambda x: x.gt(0))
        for name in ("no_type", "partial", "complete"):
            chosen = known.index.map(classes).to_series(index=known.index).eq(name) & share.notna()
            if not chosen.any():
                continue
            pair = pd.DataFrame({"share": share, "height": known["mean"]})[chosen]
            within = pair - pair.groupby(square[chosen]).transform("mean")
            rows.append((f"correlation_with_height_{variant}_{columns}", name, int(chosen.sum()),
                         pair.share.corr(pair.height)))
            rows.append((f"correlation_with_height_within_square_{variant}_{columns}", name, int(chosen.sum()),
                         within.share.corr(within.height)))
    table = pd.DataFrame(rows, columns=["check", "group", "n", "value"])
    return table.assign(value=table.value.astype(float).round(4))


def replay_inputs(runs):
    """Provenance without server paths."""
    today = runs["today"]["manifest"]
    files = {name: {"file": Path(entry["path"]).name, "bytes": entry["bytes"], "sha256": entry["sha256"]}
             for name, entry in today["inputs"].items() if name != "cells"}
    for name, variant, key in (("cells_today", "today", "cells"), ("cells_new", "new", "cells"),
                               ("official_buildings", "dwellings_sq", "official_buildings"),
                               ("official_dwellings", "dwellings_sq", "official_dwellings")):
        entry = runs[variant]["manifest"]["inputs"][key]
        files[name] = {"file": Path(entry["path"]).name, "bytes": entry["bytes"], "sha256": entry["sha256"]}
    environment = {key: value for key, value in today["environment"].items() if key != "host"}
    return {
        "environment": environment, "inputs": files,
        "settings": {k: v for k, v in today["settings"].items() if not k.endswith("cells_100m_path")},
        "runs": {variant: {key: run["manifest"].get(key) for key in
                           ("code_commit", "script_sha256", "fill_script_sha256", "started", "runtime_s",
                            "peak_memory_gib", "cells_changed_in_memory", "typing_of_both_stages")}
                 for variant, run in runs.items()},
    }


def main():
    parser = argparse.ArgumentParser(description="Compare the variants of the home placement replay.")
    parser.add_argument("--runs", required=True, type=Path)
    parser.add_argument("--earlier-runs", required=True, type=Path)
    parser.add_argument("--official-dwellings", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    runs = load_runs(args.runs, args.earlier_runs)
    cells = runs["today"]["cells"].set_index(CELL)
    classes = cell_classes(cells.building_total_published, cells.building_type_sum)
    check_types(runs, classes)
    check_rounding(runs)
    dwellings = published_dwellings(runs, args.official_dwellings)
    table = pd.concat([comparison(runs, classes), backed_matches(runs, dwellings)])
    table.to_csv(args.out / "comparison.csv", index=False, lineterminator="\n")
    type_changes(runs, classes).to_csv(args.out / "type_changes.csv", index=False, lineterminator="\n")
    limits(runs, classes, dwellings).to_csv(args.out / "limits.csv", index=False, lineterminator="\n")
    (args.out / "replay_inputs.json").write_text(json.dumps(replay_inputs(runs), indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")


if __name__ == "__main__":
    main()
