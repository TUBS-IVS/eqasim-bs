"""Prepare the optional private-household inputs for a Braunschweig MiD run."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

from braunschweig import config_compose
from braunschweig.population.config import KEY_CELLS_100M, KEY_CELLS_1KM, KEY_METHOD
from braunschweig.popsim import minor_child_targets as children
from braunschweig.popsim.prepared_cells import clean_col_name
from braunschweig.popsim.ownership_grid import RS7_CLASSES
from braunschweig.popsim.stage.config_keys import (
    KEY_FAMILY_CONTROLS, KEY_INCOME_BALANCE, KEY_KREISE, KEY_OWNERSHIP_GRID, KEY_WORK_DIR,
)
from braunschweig.popsim.stage.tilt_columns import tilt_extra_load_columns
from braunschweig.synthesis.locations.cell_building_signals import HOME_READ_COLUMNS, HOME_SIGNAL_COLUMNS

CELL = "GITTER_ID_100m"
PARENT = "GITTER_ID_1km"
ARS = "RegionalSchlüssel_ARS"
FILES = ("cells_100m", "cells_1km", "control_keys", "household_controls", "with_minors_soft")


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def verify(source: Path, year: int) -> dict:
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if (manifest["method"] != "district_calibration" or manifest["year"] != year
            or manifest["reference_date"] != f"{year}-12-31"
            or manifest["conflicts"]["unresolved_cells"] or manifest["conflicts"]["unassigned_ars"]):
        raise ValueError(f"Expected a complete regional CleanCensus export for December {year}")
    for key in FILES:
        name = f"{key}.parquet"
        if digest(source / name) != manifest["outputs_sha256"][name]:
            raise ValueError(f"CleanCensus checksum mismatch for {name}")
    return manifest


def private_grid(frame: pd.DataFrame) -> pd.DataFrame:
    """Derive every age field used by the MiD catalogue from private residents."""
    if frame.columns[0] != CELL or not frame[CELL].is_unique or frame[CELL].isna().any():
        raise ValueError("Expected distinct 100 m cell identifiers in the first column")
    singles = [f"{sex}_AGE_{age}" for sex in ("M", "F") for age in range(101)]
    ages = frame[["private_" + name for name in singles]].to_numpy().reshape(len(frame), 2, 101)
    if (not np.isfinite(ages).all() or ages.min() < -1e-8
            or not np.allclose(ages.sum((1, 2)), frame.private_estimate, atol=1e-6, rtol=0)
            or not np.allclose(frame.private_estimate + frame.outside_estimate,
                               frame.POP_TOTAL_100m_adj, atol=1e-6, rtol=0)):
        raise ValueError("Inconsistent private and non-private populations")
    # Keep identifiers, categories and housing features. Drop census-date and all-resident views.
    features = [c for c in frame if not c.startswith(("reference_2022_", "private_", "M_AGE_",
                "F_AGE_", "AGE_", "M_TOTAL", "F_TOTAL", "POP_TOTAL_", "outside_estimate",
                "Pers_ausserhalb_HH_")) and "_Alter_in_" not in c]
    result = frame[features].copy()
    values = {"POP_TOTAL_100m_adj": frame.private_estimate.to_numpy()}
    for prefix, counts in (("M_", ages[:, 0]), ("F_", ages[:, 1]), ("", ages.sum(1))):
        if prefix:
            values[prefix + "TOTAL"] = counts.sum(1)
        for age in range(101):
            values[f"{prefix}AGE_{age}"] = counts[:, age]
        for lo, hi in ([(i, i + 10) for i in range(0, 80, 10)]
                       + [(80, 101), (10, 15), (15, 18), (18, 20)]):
            label = str(hi - 1) if hi < 101 else "plus"
            values[f"{prefix}AGE_{lo}_{label}_agg"] = counts[:, lo:hi].sum(1)
    return pd.concat([result, pd.DataFrame(values, index=frame.index)], axis=1)


def add_reference(grid, cells, reference):
    """Keep annual columns and restore only missing census-date building and rent signals."""
    wanted = set(HOME_READ_COLUMNS).union(tilt_extra_load_columns(True, []))
    missing = wanted.difference(grid.columns.map(clean_col_name))
    raw = {clean_col_name(c): c for c in pq.ParquetFile(reference).schema.names}
    required = missing.intersection(HOME_SIGNAL_COLUMNS).difference(raw)
    if required:
        raise ValueError(f"Incomplete 100 m reference, missing {sorted(required)}")
    columns = [raw[name] for name in sorted(missing.intersection(raw))]
    source = pd.read_parquet(reference, columns=[CELL, *columns], filters=[(CELL, "in", cells[CELL].tolist())])
    index = source.set_index(CELL, verify_integrity=True)
    observed = cells.has_reference_2022
    if not cells[CELL].isin(index.index).equals(observed):
        raise ValueError("Reference coverage differs from the annual 100 m grid")
    restored = index.reindex(cells[CELL]).set_axis(grid.index)
    # Cells added after the census keep unknown historical signals. No neighbour imputation.
    return pd.concat([grid, restored], axis=1)


def multi_bounds(controls, target):
    """Feasible two-or-more-adult counts given sizes, minors and households with minors."""
    sizes = controls[["hh_2", "hh_3", "hh_4", "hh_5", "hh_6plus"]].to_numpy()
    members = controls.size_6plus_members.to_numpy()
    young = (controls.private_estimate - controls.adults).to_numpy()
    k = target.to_numpy()
    extra = np.broadcast_to(np.arange(5, dtype=float), sizes.shape).copy()
    extra[:, -1] = np.maximum(4., np.divide(members, sizes[:, -1],
                                           out=np.zeros(len(k)), where=sizes[:, -1] > 0) - 2)
    # One-adult households consume n - 2 additional minors, smallest sizes first.
    cost = sizes * extra
    spare = (young - k)[:, None] - (cost.cumsum(1) - cost)
    single = np.minimum(sizes, np.divide(spare.clip(min=0), extra,
                                         out=sizes.copy(), where=extra > 0)).sum(1)
    # The largest k households can accommodate the most minors. A second adult costs one place.
    larger = sizes[:, ::-1].cumsum(1)[:, ::-1] - sizes
    capacity = (np.minimum(sizes, (k[:, None] - larger).clip(min=0)) * (extra + 1)).sum(1)
    lower = np.maximum(k - single, 0)
    upper = np.minimum.reduce([k, sizes[:, 1:].sum(1), capacity - young])
    if (not np.isfinite(upper).all() or (lower > upper + 1e-6).any() or (young + 1e-6 < k).any()):
        raise ValueError("No compatible household split for private minors")
    return lower, np.maximum(lower, upper)


def family_grid(squares, controls, minors):
    """Keep annual child-household totals, with the original split as a soft prior."""
    if not controls.index.is_unique or not minors.index.equals(controls.index):
        raise ValueError("Misaligned child-household controls")
    table = squares.rename(columns=clean_col_name).set_index(PARENT, verify_integrity=True)
    lower, upper = multi_bounds(controls, minors.with_minors_by_size)
    by_square = controls.assign(target=minors.with_minors_by_size, lower=lower, upper=upper).groupby("parent")
    total = by_square[["households", "target", "lower", "upper"]].sum()
    if (set(total.index) != set(table.index) or not np.isfinite(minors.with_minors_by_size).all()
            or (minors.with_minors_by_size < -1e-7).any()
            or (minors.with_minors_by_size > controls.households + 1e-7).any()):
        raise ValueError("Invalid annual child-household totals")
    columns = list(children.LONE_PARENT_SOURCES + children.COUPLE_SOURCES)
    counts = table.loc[total.index, columns]
    if not np.isfinite(counts).all().all() or counts.min().min() < -1e-7:
        raise ValueError("Invalid family counts")
    available = counts.sum(axis=1)
    missing = (available <= 0) & (total.target > 1e-7)
    if missing.any() and available.sum() <= 0:
        raise ValueError("No reference for the family split")
    shares = counts.div(available.where(available > 0), axis=0)
    # When a square has no family reference, use the regional composition explicitly.
    shares = shares.fillna(counts.sum() / max(available.sum(), 1e-12))
    multi = shares[list(children.COUPLE_SOURCES)].sum(axis=1) * total.target
    feasible = multi.clip(lower=total.lower, upper=total.upper)
    result = counts.copy()
    partial = {}
    for label, fields, target in [("one_adult", children.LONE_PARENT_SOURCES, total.target - feasible),
                                  ("multi_adult", children.COUPLE_SOURCES, feasible)]:
        part = counts[list(fields)]
        # Report missing subcategories separately from completely empty family tables.
        use_region = ~missing & part.sum(axis=1).eq(0) & target.gt(1e-7)
        partial[label] = {"squares": int(use_region.sum()),
                          "households": float(target[use_region].sum())}
        if part.sum().sum() <= 0 and target.max() > 1e-7:
            raise ValueError("No regional reference for a required family type")
        within = part.div(part.sum(axis=1).replace(0, np.nan), axis=0)
        ratio = within.fillna(part.sum() / max(part.sum().sum(), 1e-12))
        result[list(fields)] = ratio.mul(target.clip(lower=0.), axis=0)
    result[children.FAMILY_TABLE_HOUSEHOLDS] = total.households
    report = {"regional_split_squares": int(missing.sum()),
              "regional_within_type": partial,
              "regional_split_households": float(total.target[missing].sum()),
              "bounded_squares": int(((feasible - multi).abs() > 1e-7).sum()),
              "with_minors": float(total.target.sum())}
    return result.rename_axis(PARENT).reset_index(), report


def prepare(source: Path, output: Path, year: int, config: dict, reference: Path) -> dict:
    """Materialize an isolated run config without editing the project defaults."""
    if output.exists():
        raise FileExistsError(output)
    options = config["config"]
    if options[KEY_METHOD] != "popsim_mid" or options[KEY_FAMILY_CONTROLS] != "minor_child_1km":
        raise ValueError("Annual estimates require the MiD pipeline with 1 km child targets")
    manifest = verify(source, year)
    data = {name: pd.read_parquet(source / f"{name}.parquet") for name in FILES}
    cells = data["cells_100m"]
    if (str(options.get(KEY_OWNERSHIP_GRID, "on")).strip().lower() == "on"
            or options.get(KEY_INCOME_BALANCE, True)):
        if ("RegioStaR7" not in cells or not pd.to_numeric(
                cells["RegioStaR7"], errors="coerce").isin(RS7_CLASSES).all()):
            raise ValueError("The selected run requires a valid RegioStaR7 for every 100 m cell")
    keys = data["control_keys"].set_index("cell_id", verify_integrity=True)
    units = data["household_controls"]
    if (set(cells[ARS].str[:5]) != set(options[KEY_KREISE]) or not cells.year.eq(year).all()
            or set(keys.index) != set(cells[CELL]) or set(keys.control_id) != set(units.index)
            or not keys.parent.loc[cells[CELL]].reset_index(drop=True).equals(cells[PARENT])
            or not keys.ars.loc[cells[CELL]].reset_index(drop=True).equals(cells[ARS])
            or not keys.control_id.map(units.parent).equals(keys.parent)
            or not keys.control_id.map(units.ars).equals(keys.ars)):
        raise ValueError("Region, year or control geography differs from the requested run")
    households = add_reference(private_grid(cells), cells, reference)
    families, report = family_grid(data["cells_1km"], units, data["with_minors_soft"])
    population = manifest["population"]
    if not np.allclose([households.POP_TOTAL_100m_adj.sum(), cells.outside_estimate.sum(),
                        units.households.sum()], [population["private_estimate"],
                        population["outside_estimate"], population["households"]], atol=1e-6, rtol=0):
        raise ValueError("Inconsistent CleanCensus region totals")
    tilt = tilt_extra_load_columns(True, [])
    missing = sorted(set(tilt) - set(households.columns.map(clean_col_name)))
    report.update(year=year, source_manifest_sha256=digest(source / "manifest.json"),
                  reference_sha256=digest(reference),
                  cells_without_reference=int((~cells.has_reference_2022).sum()),
                  missing_optional_income_columns=missing,
                  population=population, controls=len(units),
                  pooled_cells=int(keys.resolution.ne("100m").sum()),
                  family_warnings=manifest["family_warnings"])
    folder = output.resolve()
    work = str(folder / "cache")
    settings = {KEY_CELLS_100M: str(folder / "private_100m.parquet"),
                KEY_CELLS_1KM: str(folder / "families_1km.parquet"),
                KEY_WORK_DIR: str(folder / "popsim"),
                "cache_share_enabled": False, "cache_share_export": False,
                "analysis_working_directory": work, "output_path": str(folder / "output"),
                "output_prefix": options.get("output_prefix", "braunschweig_") + f"{year}_"}
    run, _ = config_compose.deep_merge(config, {"working_directory": work, "config": settings})
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        dest = Path(temp) / "annual"
        dest.mkdir()
        households.to_parquet(dest / "private_100m.parquet", index=False, compression="zstd")
        families.to_parquet(dest / "families_1km.parquet", index=False)
        (dest / "run.yml").write_text(yaml.safe_dump(run, sort_keys=False), encoding="utf-8")
        (dest / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
        dest.rename(folder)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True, help="Harmonized 100 m census extract")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", type=Path, default=Path("configs/base_bs.yml"))
    parser.add_argument("--overlay", type=Path, required=True)
    args = parser.parse_args()
    run = config_compose.compose(args.base, args.overlay)
    print(json.dumps(prepare(args.source, args.output, args.year, run, args.reference), indent=2))


if __name__ == "__main__":
    main()
