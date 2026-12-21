"""Conservative placement of whole households in residual 100 m cells (ADR-0273)."""
import logging

import numpy as np
import pandas as pd

from braunschweig.popsim import cells
from braunschweig.synthesis.locations import building_typing

logger = logging.getLogger(__name__)


def read_grid(path, communes):
    """Use the same adjusted counts and grid keys as the full population."""
    columns = {
        "GITTER_ID_100m": "cell",
        "RegionalSchlüssel_ARS": "ars",
        "POP_TOTAL_100m_adj": "pop",
        "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj": "hh",
    }
    grid = pd.read_parquet(path, columns=list(columns)).rename(columns=columns)
    grid = grid.loc[grid.ars.isin(communes)].set_index("cell", verify_integrity=True)
    if grid.empty or not np.isfinite(grid["pop"]).all() or grid["pop"].lt(0).any():
        raise ValueError("Missing or invalid prepared population for home residuals")
    if grid.hh.isna().any():
        logger.warning("[home_residuals] No household count for %d/%d cells. "
                       "They cannot receive moves.", grid.hh.isna().sum(), len(grid))
    return grid


def _point_cells(frame):
    """Classify actual points in the INSPIRE grid. Distances use the original UTM points."""
    geometry = frame.geometry.to_crs(3035)
    north = (geometry.y // 100).astype("int64") * 100
    east = (geometry.x // 100).astype("int64") * 100
    return "CRS3035RES100mN" + north.astype(str) + "E" + east.astype(str)


def relocate(homes, persons, buildings, grid, *, threshold, type_map):
    """Change only the final address. Never overshoot a target on either grid.

    The population in the budget is counted at actual home points, including
    placements snapped to a neighbouring cell. The original PopulationSim
    keys identify cells already handled by the small-cell redistribution.
    ASSUMPTION: allow at most one matching household per unused residential
    footprint, even where the person target suggests a much larger facility.
    """
    if any(frame.crs.to_epsg() != 25832 for frame in (homes, buildings)):
        raise ValueError("Home relocation requires EPSG:25832 points")
    if not homes.index.is_unique or not homes.household_id.is_unique or not buildings.building_id.is_unique:
        raise ValueError("Home relocation requires unique household and building IDs")
    roster = persons.groupby("household_id", sort=False)
    sizes = roster.size().reindex(homes.household_id)
    if len(sizes) != roster.ngroups or sizes.isna().any():
        raise ValueError("Home placement and household rosters disagree")
    origin = _point_cells(homes)
    parent = pd.Series(grid.index.map(cells.derive_1km_parent_id), index=grid.index)
    original = persons.ZENSUS100m.unique()
    if not pd.Index(original).isin(grid.index).all():
        raise ValueError("PopulationSim cells missing from prepared home grid")
    # Positive balance means more residents than the unrounded census target.
    placed = pd.Series(sizes.to_numpy(), index=origin).groupby(level=0).sum()
    balance = placed.sub(grid["pop"], fill_value=0)
    square = balance.groupby(balance.index.map(cells.derive_1km_parent_id)).sum()
    targets = grid.index[
        grid.hh.eq(0) & grid["pop"].gt(0) & ~grid.index.isin(original)
        & (grid["pop"].ge(threshold) | ~parent.isin(parent.loc[original]))]
    unused = buildings.loc[~buildings.building_id.isin(homes.home_location_id)].copy()
    unused["cell"] = _point_cells(unused)
    unused = unused.loc[unused.cell.isin(targets)
                        & unused.commune_id.eq(unused.cell.map(grid.ars))]
    # Exclude placeholders and centroids outside a concave footprint.
    unused = unused.loc[[poly.area > 0 and poly.covers(pt)
                         for poly, pt in zip(unused.footprint, unused.geometry)]]
    available = building_typing.assign_building_types(unused, {}, rng=None)
    donors = homes[["household_id", "commune_id", "geometry"]].copy()
    donors["cell"] = origin
    donors["size_n"] = sizes.to_numpy()
    donors["kind"] = roster.building_type_3class.first().reindex(sizes.index).map(type_map).to_numpy()
    donors = donors.loc[donors.cell.map(balance).ge(donors.size_n)
                        & donors.cell.map(grid.ars).eq(donors.commune_id)]
    donors = donors.sort_values("household_id")
    groups = donors.groupby(["commune_id", "kind"], sort=False).indices
    xy = np.column_stack((donors.geometry.x, donors.geometry.y))
    moved = np.zeros(len(donors), dtype=bool)
    result = homes.copy()
    n_people = 0
    before_cell, before_square = balance.abs(), square.abs()
    for dest in available.sort_values(["cell", "building_id"]).itertuples():
        ids = groups.get((dest.commune_id, dest.btype))
        if ids is None or balance[dest.cell] > -1:
            continue
        dest_km = parent[dest.cell]
        distance_sq = ((xy[ids] - [dest.geometry.x, dest.geometry.y]) ** 2).sum(axis=1)
        for i in ids[distance_sq.argsort(kind="stable")]:
            if moved[i]:
                continue
            row = donors.iloc[i]
            n, src = row.size_n, row.cell
            if n > balance[src] or n > -balance[dest.cell]:
                continue
            src_km = parent[src]
            if src_km != dest_km and (n > square[src_km] or n > -square[dest_km]):
                continue
            result.at[row.name, "home_location_id"] = dest.building_id
            result.at[row.name, "geometry"] = dest.geometry
            moved[i] = True
            n_people += n
            balance[src] -= n
            balance[dest.cell] += n
            if src_km != dest_km:
                square[src_km] -= n
                square[dest_km] += n
            break
    if (balance.abs().gt(before_cell).any() or square.abs().gt(before_square).any()
            or (n_people and not balance.abs().lt(before_cell).any())):
        raise RuntimeError("Home residual correction failed the spatial improvement check")
    missing_heights = available["height_m"].isna().sum() if "height_m" in available else len(available)
    log = logger.warning if len(targets) and not n_people else logger.info
    log("[home_residuals] %d/%d households unchanged, %d relocated (%d persons), "
        "%d residual cells, %d with unused buildings, %d still empty. "
        "%d/%d candidates without height use the low-rise fallback. "
        "Absolute population error 100 m %.2f -> %.2f, 1 km %.2f -> %.2f",
        len(homes) - moved.sum(), len(homes), moved.sum(), n_people, len(targets),
        available.cell.nunique(), (balance.loc[targets] == -grid.loc[targets, "pop"]).sum(),
        missing_heights, len(available), before_cell.sum(), balance.abs().sum(),
        before_square.sum(), square.abs().sum())
    return result
