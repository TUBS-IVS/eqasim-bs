"""Count-first placement of whole households in residual 100 m cells (ADR-0278)."""
import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import shapely

from braunschweig.popsim import cells, private_households
from braunschweig.synthesis.locations import building_typing

logger = logging.getLogger(__name__)

# Name and default are owned by braunschweig.popsim.stage.config_keys (#938); a test keeps the copies equal.
KEY_PRIVATE_HOUSEHOLDS_ONLY = "braunschweig.population.popsim.private_households_only"
# ``private_households.OUTSIDE_COLUMN`` under its raw name in the cell file.
OUTSIDE_COLUMN_RAW = "Pers_ausserhalb_HH_100m-Gitter"


def read_grid(path, communes, *, private_households_only=False, report=None):
    """Use the same adjusted counts and grid keys as the full population.

    With ``private_households_only`` (#938) ``pop`` counts the residents of private households only, as the
    PopulationSim stage does. A file that cannot give them raises ``ValueError``. ``report``, a dict, receives
    how many residents were taken out (``residents_outside_private_households``).
    """
    columns = {
        "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter": "dwellings",
        "GITTER_ID_100m": "cell",
        "RegionalSchlüssel_ARS": "ars",
        "POP_TOTAL_100m_adj": "pop",
        "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj": "hh",
    }
    if private_households_only:
        if OUTSIDE_COLUMN_RAW not in pq.read_schema(path).names:
            raise ValueError(_private_households_file_error(path, f"the file has no column {OUTSIDE_COLUMN_RAW}"))
        columns[OUTSIDE_COLUMN_RAW] = OUTSIDE_COLUMN_RAW
    grid = pd.read_parquet(path, columns=list(columns)).rename(columns=columns)
    grid = grid.loc[grid.ars.isin(communes)].set_index("cell", verify_integrity=True)
    if grid.empty or not np.isfinite(grid["pop"]).all() or grid["pop"].lt(0).any():
        raise ValueError("Missing or invalid prepared population for home residuals")
    if private_households_only:
        grid = _keep_private_residents(grid, path, {} if report is None else report)
    if grid.hh.isna().any():
        logger.warning("[home_residuals] No household count for %d/%d cells. "
                       "They cannot receive moves.", grid.hh.isna().sum(), len(grid))
    return grid


def _private_households_file_error(path, reason):
    return (f"[home_residuals] {KEY_PRIVATE_HOUSEHOLDS_ONLY} is on but the 100 m cell file {path} cannot be used "
            f"with it: {reason}. Switch it off for a file that holds private residents only.")


def _keep_private_residents(grid, path, report):
    """``grid`` with ``pop`` as the residents of private households and without the outside column; counts into ``report``."""
    outside = grid[OUTSIDE_COLUMN_RAW]
    try:
        private = private_households.private_residents(grid["pop"], outside)
    except ValueError as error:
        raise ValueError(_private_households_file_error(path, error)) from error
    if not outside.gt(0).any():
        raise ValueError(_private_households_file_error(
            path, f"nobody in the {len(grid)} cells of the region lives outside private households, "
                  "so the file already holds private residents"))
    taken_out = grid["pop"] - private
    report["residents_outside_private_households"] = counts = {
        "residents": float(grid["pop"].sum()), "taken_out": float(taken_out.sum()), "cells": int(taken_out.gt(0).sum())}
    logger.info("[home_residuals] %(taken_out).0f of %(residents).0f residents live outside private households and are not "
                "counted (%(cells)d cells)", counts)
    return grid.drop(columns=OUTSIDE_COLUMN_RAW).assign(pop=private)


def _point_cells(frame, preferred=None):
    """Classify actual points in the INSPIRE grid. Distances use the original UTM points."""
    geometry = frame.geometry.to_crs(3035)
    north = (geometry.y // 100).astype("int64") * 100
    east = (geometry.x // 100).astype("int64") * 100
    actual = "CRS3035RES100mN" + north.astype(str) + "E" + east.astype(str)
    # A footprint clamped to a grid line may round into the neighbour after
    # projection. Prefer the assigned box only within 1 cm of its closed boundary.
    if preferred is not None:
        different = preferred[actual.ne(preferred)]
        if len(different):
            boxes = np.array([cells.parse_inspire_id(k) for k in different])
            points = geometry.loc[different.index]
            dx = np.maximum(0., np.abs(points.x.to_numpy() - boxes[:, 2] - 50) - 50)
            dy = np.maximum(0., np.abs(points.y.to_numpy() - boxes[:, 1] - 50) - 50)
            near = different[np.hypot(dx, dy) <= 0.01]
            actual.loc[near.index] = near
    return actual


def _target_areas(targets, municipalities):
    """Clip the 100 m boxes before locating even a cell-only household."""
    boxes = []
    for key in targets.index:
        _, north, east = cells.parse_inspire_id(key)
        boxes.append(shapely.box(east, north, east + 100, north + 100))
    areas = gpd.GeoSeries(boxes, crs=3035, index=targets.index).to_crs(25832)
    areas = areas.intersection(municipalities.loc[targets.ars], align=False)
    if not areas.area.gt(0).all():
        raise ValueError("A residual cell does not intersect its municipality")
    return areas


def _plan_moves(homes, size, origin, grid, parent, placed, balance, square,
                targets, points, municipalities, allow_1km_overshoot):
    """Spend whole-person budgets, preserving at least one resident per origin."""
    free = np.minimum(balance.round(), placed.reindex(balance.index, fill_value=0) - 1)
    need = (-balance.loc[targets.index]).round().clip(lower=0).to_dict()
    net = dict.fromkeys(square.index, 0)
    # First move only towards the nearest whole-person target in each square.
    lower = upper = (-square.round()).to_dict()
    eligible = origin.map(grid.ars).eq(homes.commune_id) & origin.map(free).ge(size)
    donors = homes.loc[eligible].sort_values("household_id")
    groups = {}
    for town, rows in donors.groupby("commune_id", sort=False):
        polygon = municipalities.at[town]
        shapely.prepare(polygon)
        groups[town] = rows.index[shapely.covers(polygon, rows.geometry.array)].to_numpy()

    donor_km = origin.loc[donors.index].map(parent)
    free = free.to_dict()
    members = size.loc[donors.index].to_dict()
    source = origin.loc[donors.index].to_dict()
    x, y = homes.geometry.x, homes.geometry.y
    moves = {}
    passes = ["local", "surplus"]
    if allow_1km_overshoot:
        passes.append("bounded")
    for phase in passes:
        local = phase == "local"
        if phase == "bounded":
            # Net changes include the surplus pass. For initial signed error e,
            # keep |e + net| <= |e| in BOTH squares, using unrounded targets.
            lower = (-square - square.abs() - 1e-8).to_dict()
            upper = (-square + square.abs() + 1e-8).to_dict()
            previous = len(moves)
        for dest, town in targets.ars.items():
            km = parent[dest]
            if not need[dest] or town not in groups or (not local and net[km] + 1 > upper[km]):
                continue
            ids = groups[town]
            ids = ids[donor_km.loc[ids].eq(km).to_numpy() == local]
            point = points.at[dest]
            distance = (x.loc[ids] - point.x) ** 2 + (y.loc[ids] - point.y) ** 2
            for i in distance.sort_values(kind="stable").index:
                if not need[dest] or (not local and net[km] + 1 > upper[km]):
                    break
                n, src = members[i], source[i]
                if i in moves or n > need[dest] or n > free[src]:
                    continue
                other = parent[src]
                if not local and (net[other] - n < lower[other] or net[km] + n > upper[km]):
                    continue
                moves[i] = dest
                need[dest] -= n
                free[src] -= n
                net[other] -= n
                net[km] += n
        if phase == "bounded":
            added = list(moves)[previous:]
            logger.info("[home_residuals] Additional moves within original 1 km errors: "
                        "%d households, %d persons", len(added), sum(members[i] for i in added))
    return pd.Series(moves, dtype=object)


def _housing(buildings, alkis, classified, grid, used):
    """Identify actual residential stock and additional classified footprints.

    The activity inventory uses separate numeric IDs. Match only source OIs.
    Its care class is evidence about the site, never a claim about a person's age.
    """
    care = classified.bosserhof_class_clean.eq("nursing homes")
    housing = classified.label_en.str.contains(r"\bresidential\b|\bwith housing\b",
                                                case=False, na=False)
    special = classified.loc[care | housing].copy()
    special["care"] = care.loc[special.index]
    special = special.set_index("source_building_id", verify_integrity=True)
    b = buildings.loc[buildings.footprint.area.gt(0)].copy()
    residential = alkis.activity.eq("residential")
    if "OI" in b and "OI" in alkis:
        normal = b.OI.isin(alkis.loc[residential, "OI"].dropna())
    else:
        logger.warning("[home_residuals] Missing OI, matching ALKIS residential polygons exactly")
        normal = b.footprint.to_wkb().isin(alkis.geometry[residential].to_wkb())
        b["OI"] = None
    b = b.loc[normal | b.OI.isin(special.index)].copy()
    b["care"] = b.OI.isin(special.index[special.care])
    b["floor"] = [building_typing.building_volume(a, h) for a, h in zip(b.area_m2, b.height_m)]
    missing = ~b.height_m.gt(0)
    reported = b.OI.map(special.floor_area_m2)
    b.loc[missing & reported.gt(0), "floor"] = reported
    b["low_rise"] = missing & ~reported.gt(0)
    b["used"] = b.building_id.map(used).fillna(0)
    # Estimate persons per square metre from ordinary populated cells only.
    regular = grid.loc[grid.hh.gt(0)]
    centers = _point_cells(b)
    ordinary = ~b.care & centers.map(regular.ars).eq(b.commune_id)
    area = b[ordinary].groupby("commune_id").floor.sum()
    density = regular.groupby("ars")["pop"].sum() / area

    extra = special.loc[~special.index.isin(b.OI)].copy()
    extra["footprint"] = extra.geometry
    extra["building_id"] = pd.NA
    extra["floor"] = extra.floor_area_m2
    extra["used"] = 0
    extra["low_rise"] = False
    cols = ["commune_id", "building_id", "care", "footprint", "floor", "used", "low_rise"]
    stock = pd.concat([b[cols], extra[cols]], ignore_index=True)
    stock["capacity"] = (stock.floor * stock.commune_id.map(density) - stock.used).clip(lower=0)
    return gpd.GeoDataFrame(stock, geometry="footprint", crs=25832)


def _cell_points(area, covered, alkis, count, rng):
    """Avoid stacking imputed households or suggesting a known building address."""
    ids = alkis.sindex.query(area, predicate="intersects")
    occupied = shapely.union_all(alkis.geometry.iloc[ids].array)
    space = area.difference(occupied).difference(covered)
    if space.area <= 0 or space.geom_type not in ("Polygon", "MultiPolygon"):
        logger.warning("[home_residuals] No clear area for %d unlinked homes, using entire cell part",
                       count)
        space = area
    sampled = gpd.GeoSeries([space], crs=25832).sample_points(count, rng=rng)
    return shapely.get_parts(sampled.iloc[0])


def _addresses(result, moves, size, stock, areas, alkis, grid, rng):
    """Allocate whole households by remaining floor capacity inside each cell."""
    stats = {"housing": 0, "care": 0, "cell": 0, "unlinked": 0}
    result["home_location_id"] = result.home_location_id.astype(object)
    index = stock.sindex
    missing_height = missing_rate = 0
    for cell, group in moves.groupby(moves, sort=False):
        area = areas.at[cell]
        candidates = []
        covered = shapely.GeometryCollection()
        # Real home IDs precede supplemental polygons. Subtract overlaps even
        # for full buildings, so a second source cannot refill the same site.
        for j in sorted(index.query(area, predicate="intersects")):
            row = stock.iloc[j]
            if row.commune_id != grid.at[cell, "ars"]:
                continue
            part = row.footprint.intersection(area).difference(covered)
            if part.area <= 0:
                continue
            covered = covered.union(part)
            missing_height += int(row.low_rise)
            if not np.isfinite(row.capacity):
                missing_rate += 1
                continue
            # Floor the share so boundary-spanning buildings cannot spend twice.
            limit = int(row.capacity * min(1., part.area / row.footprint.area) + 1e-8)
            if limit:
                candidates.append((limit, row.care, row.building_id, part.representative_point()))
        unlinked = []
        assigned = [0] * len(candidates)
        dwellings = grid.at[cell, "dwellings"]
        slots = int(dwellings) if dwellings > 0 else np.inf
        for i in group.index:
            n = size.at[i]
            options = [((assigned[k] + n) / limit, k)
                       for k, (limit, care, _, _) in enumerate(candidates)
                       if (care or slots > 0) and assigned[k] + n <= limit]
            if options:
                _, k = min(options)
                _, care, bid, point = candidates[k]
                assigned[k] += n
                slots -= int(not care)
                stats["care" if care else "housing"] += n
                if pd.isna(bid):
                    stats["unlinked"] += n
                result.at[i, "geometry"] = point
                result.at[i, "home_location_id"] = bid
            else:
                unlinked.append(i)
                stats["cell"] += n
        if unlinked:
            sample = _cell_points(area, covered, alkis, len(unlinked), rng)
            result.loc[unlinked, "geometry"] = sample
            result.loc[unlinked, "home_location_id"] = pd.NA
    # A supplementary classified polygon has no residential inventory ID by design (ADR-0278), so the
    # persons on it are reported without a warning. A site without a local density is a fallback:
    # it takes nobody.
    log = logger.warning if missing_rate else logger.info
    log("[home_residuals] persons by site: housing %d, care %d, cell only %d. "
        "%d on classified footprints without home ID. Building-cell intersections: "
        "%d one-storey fallbacks, %d without local density. %d/%d cells without positive dwelling counts.",
        stats["housing"], stats["care"], stats["cell"], stats["unlinked"], missing_height,
        missing_rate, (~grid.loc[areas.index].dwellings.gt(0)).sum(), len(areas))
    return {key: int(count) for key, count in stats.items()}


def relocate(homes, persons, buildings, grid, *, threshold, alkis, classified, zones, random_seed,
             allow_1km_overshoot=True, planning_points=None, report=None,
             long_move_m=10000., cell_only_warn_share=0.7, few_targets_expected=False):
    """Improve actual person counts first, then refine the addresses (ADR-0278).

    ``report`` receives the figures of the moves. ``long_move_m`` only counts moves above it,
    ``cell_only_warn_share`` only sets the log level. Neither limits a move. ``few_targets_expected``
    (a grid of private residents only, #938) logs a run without targets or moves as INFO, not WARNING.
    """
    if any(frame.crs.to_epsg() != 25832 for frame in (homes, buildings, alkis, classified, zones)):
        raise ValueError("Home relocation requires EPSG:25832")
    if not homes.index.is_unique or not homes.household_id.is_unique or not buildings.building_id.is_unique:
        raise ValueError("Home relocation requires unique household and building IDs")
    roster = persons.household_id.value_counts()
    size = homes.household_id.map(roster)
    if len(size) != len(roster) or size.isna().any() or size.sum() != len(persons):
        raise ValueError("Home placement and household rosters disagree")
    if not np.isfinite(long_move_m) or long_move_m <= 0 or not 0 <= cell_only_warn_share <= 1:
        raise ValueError("Invalid home residual distance or cell-only share threshold")
    if report is None:
        report = {}
    report.update(households=0, persons=0, long_moves=0, long_move_m=long_move_m,
                  cell_only_warn_share=cell_only_warn_share, cell_only_share=None,
                  median_move_m=None, max_move_m=None)
    census = persons[["household_id", "ZENSUS100m"]].drop_duplicates().set_index(
        "household_id", verify_integrity=True).ZENSUS100m
    preferred = homes.household_id.map(census).astype(object)
    origin = _point_cells(homes, preferred)
    original = persons.ZENSUS100m.unique()
    if not pd.Index(original).isin(grid.index).all():
        raise ValueError("PopulationSim cells missing from prepared home grid")
    parent = pd.Series(grid.index.map(cells.derive_1km_parent_id), index=grid.index)
    targets = grid.loc[
        grid.hh.eq(0) & grid["pop"].gt(0) & ~grid.index.isin(original)
        & (grid["pop"].ge(threshold) | ~parent.isin(parent.loc[original]))]
    targets = targets.sort_index().sort_values("pop", ascending=False, kind="stable")
    report["targets"] = len(targets)
    nothing_log, nothing_note = logger.warning, ""
    if few_targets_expected:
        nothing_log, nothing_note = logger.info, " (expected: the grid counts private residents only)"
    if targets.empty:
        nothing_log("[home_residuals] No residual targets found at full sampling%s", nothing_note)
        return homes
    placed = size.groupby(origin).sum()
    balance = placed.sub(grid["pop"], fill_value=0)
    squares = balance.index.map(cells.derive_1km_parent_id)
    square = balance.groupby(squares).sum()
    municipalities = zones.set_index("commune_id", verify_integrity=True).geometry
    areas = _target_areas(targets, municipalities)
    points = areas.representative_point()
    # Keep donor distances independent of within-cell MFH recovery. Capacity
    # and final addresses still use the buildings that actually received people.
    donors = homes
    if planning_points:
        selected = homes.household_id.isin(planning_points)
        original = homes.geometry.copy()
        original.loc[selected] = homes.loc[selected, "household_id"].map(planning_points).to_numpy()
        donors = homes.set_geometry(original)
    moves = _plan_moves(donors, size, origin, grid, parent, placed, balance, square,
                        targets, points, municipalities, allow_1km_overshoot)
    if moves.empty:
        nothing_log("[home_residuals] No eligible moves for %d residual cells%s", len(targets), nothing_note)
        return homes
    used = size.groupby(homes.home_location_id).sum()
    stock = _housing(buildings, alkis, classified, grid, used)
    result = homes.copy()
    stats = _addresses(result, moves, size, stock, areas, alkis, grid, np.random.default_rng(random_seed))

    # Recount the actual output points independently of the planning budgets.
    preferred.loc[moves.index] = moves
    end = _point_cells(result, preferred)
    if not end.loc[moves.index].equals(moves):
        raise RuntimeError("Home address outside planned residual cell")
    actual = size.groupby(end).sum()
    final = actual.sub(grid["pop"], fill_value=0).reindex(balance.index)
    after = final.groupby(squares).sum()
    if (not placed.index.isin(actual.index).all() or final.abs().gt(balance.abs() + 1e-8).any()
            or after.abs().gt(square.abs() + 1e-8).any() or final.abs().sum() >= balance.abs().sum()):
        raise RuntimeError("Home residual correction failed the spatial improvement check")
    distance = homes.geometry.loc[moves.index].distance(result.geometry.loc[moves.index])
    persons_moved = int(size.loc[moves.index].sum())
    report.update(households=len(moves), persons=persons_moved, sites=stats,
                  median_move_m=float(distance.median()), max_move_m=float(distance.max()),
                  long_moves=int(distance.gt(long_move_m).sum()),
                  cell_only_share=stats["cell"] / persons_moved,
                  error_100m_before=float(balance.abs().sum()), error_100m_after=float(final.abs().sum()),
                  error_1km_before=float(square.abs().sum()), error_1km_after=float(after.abs().sum()))
    # Long moves are accepted (ADR-0278), so they are reported without raising the level.
    (logger.warning if report["cell_only_share"] > cell_only_warn_share else logger.info)(
        "[home_residuals] household distance median %.1f m, maximum %.1f m, %d above %.1f m. "
        "Cell-only persons %.1f%% (warning above %.1f%%)", report["median_move_m"],
        report["max_move_m"], report["long_moves"], long_move_m,
        100 * report["cell_only_share"], 100 * cell_only_warn_share)
    logger.info("[home_residuals] %d households relocated (%d persons), %d residual cells, "
                "%d still empty. Absolute population error 100 m %.2f -> %.2f, 1 km %.2f -> %.2f",
                len(moves), size.loc[moves.index].sum(), len(targets),
                (~targets.index.isin(actual.index)).sum(), balance.abs().sum(), final.abs().sum(),
                square.abs().sum(), after.abs().sum())
    return result
