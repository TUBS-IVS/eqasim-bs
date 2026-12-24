"""Sums of finished replays, one column per run. No row of a household is written.

usage: python collect.py OUT.csv --dwellings ZIP FOLDER...

Each FOLDER is the output of one full replay (``replay.py`` of run home-building-table-2026-12-22, or
``replay_households.py``) and gives the name of its column. ZIP is the official 100 m table of the dwellings by
building type. Run it with the scripts folder of home-building-table-2026-12-22 on PYTHONPATH.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import fill_types
from replay import CELL, CITY_PREFIX

TYPES = ("efh_zfh", "mfh", "sonst")


def published_dwellings(path, cells):
    """Published dwellings per cell and class, 0 where the official table shows none."""
    table = fill_types.published_classes(fill_types.read_official(path, cells))
    return table.reindex(cells).fillna(0).set_axis(TYPES, axis=1)


def household_groups(households, dwellings):
    """Masks over the households: all, city and surroundings, wanted type, what the census shows in the cell."""
    city = households.commune_id.astype(str).str.startswith(CITY_PREFIX).to_numpy()
    in_cell = dwellings.loc[households[CELL]].to_numpy()
    wanted = pd.Categorical(households.wanted_btype, categories=TYPES).codes
    of_wanted_type, any_type = in_cell[np.arange(len(households)), wanted] > 0, in_cell.sum(axis=1) > 0
    return {
        "all": np.ones(len(households), dtype=bool),
        "city": city,
        "surroundings": ~city,
        **{f"wanted_{kind}": households.wanted_btype.eq(kind).to_numpy() for kind in TYPES},
        "type_published": of_wanted_type,
        "type_zero": any_type & ~of_wanted_type,
        "no_types": ~any_type,
    }


def sums(folder, dwellings_zip):
    """The figures of one replay as {(metric, group): value}."""
    households = pd.read_parquet(folder / "households.parquet")
    report = json.loads((folder / "home_cell_report.json").read_text(encoding="utf-8"))
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest["test_municipalities"] or not np.isclose(households.type_matched.mean(), report["type_match_rate"]):
        raise ValueError(f"{folder}: no full run, or the households do not fit the report")
    dwellings = published_dwellings(dwellings_zip, pd.Index(households[CELL].unique()))
    rows = {}
    for name, chosen in household_groups(households, dwellings).items():
        matched = households.type_matched.to_numpy()[chosen]
        rows["households", name] = len(matched)
        rows["households_matched", name] = int(matched.sum())
        rows["households_matched_share", name] = round(float(matched.mean()), 6)
    moves = report["residuals"]
    rows["n_overcapacity", "all"] = report["n_overcapacity"]
    rows["n_recovered_mfh", "all"] = report["n_recovered_mfh"]
    rows["households_moved", "all"] = moves["households"]
    for size in ("100m", "1km"):
        rows["person_error_after_moves", size] = round(moves[f"error_{size}_after"], 1)
    for kind, count in manifest["summary"]["buildings_by_btype"].items():
        rows["buildings_typed", kind] = count
    rows["cells_sha256", "all"] = manifest["inputs"]["cells"]["sha256"]
    rows["households_sha256", "all"] = manifest["inputs"]["synthesis.population.sampled"]["sha256"]
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("--dwellings", type=Path, required=True)
    parser.add_argument("folders", type=Path, nargs="+")
    args = parser.parse_args()
    table = pd.DataFrame({folder.name: sums(folder, args.dwellings) for folder in args.folders}, dtype=object)
    table.rename_axis(["metric", "group"]).to_csv(args.out, lineterminator="\n")


if __name__ == "__main__":
    main()
