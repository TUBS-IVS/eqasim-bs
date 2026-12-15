"""Reserve feasible Kita memberships before day locations and escort links become fixed."""

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra, maximum_flow
from scipy.spatial.distance import cdist

from braunschweig.synthesis.locations.education_gravity_model import childcare_options
from braunschweig.synthesis.locations.education_routing import ADULT_EDUCATION, resident_education_roles

logger = logging.getLogger(__name__)


def _options(people, sites, slots, radius):
    """Use exactly the day and register age mask, radius and nearest eligible exception."""
    def xy(points):
        return np.column_stack((points.geometry.x, points.geometry.y))

    distance = cdist(xy(people), xy(sites))
    if not np.isfinite(distance).all():
        raise ValueError("Non-finite childcare home or facility coordinates")
    distance[~childcare_options(people.age, sites)] = np.inf
    allowed = distance <= radius
    outside = ~allowed.any(axis=1)
    allowed[outside, distance[outside].argmin(axis=1)] = True
    i, j = np.nonzero(allowed)
    return i, j, slots[(people.age.to_numpy()[i] >= 3).astype(int), j], distance[i, j]


def _membership_graph(need, sites, slots, radius, size):
    """Group identical choices so a source-to-sink path assigns one supplemental membership."""
    i, _, dest, _ = _options(need, sites, slots, radius)
    allowed = np.zeros((len(need), size), dtype=bool)
    allowed[i, dest] = True
    _, first, counts = np.unique(np.packbits(allowed, axis=1), axis=0, return_index=True, return_counts=True)
    i, j = np.nonzero(allowed[first])
    # 0 = source, 1 = sink, then establishment slots and groups of homes.
    group = np.arange(len(counts)) + size + 2
    rows = np.r_[np.zeros(len(group), int), group[i]]
    cols = np.r_[group, j + 2]
    return rows, cols, np.r_[counts, counts[i]], len(group) + size + 2


def _move_chain(residual, retained, current, sites, slots, radius, spare_day):
    """Find one augmenting path through existing memberships and movable day visits.

    Each register slot has a day node. Entering the day layer releases a retained
    place. Leaving it needs a real day vacancy. A path can continue through a full
    day site by moving another child. Visitors without a membership stay fixed.
    """
    size = len(spare_day)
    offset = residual.shape[0]
    i, j, dest, meters = _options(retained, sites, slots, radius)
    original = np.empty(len(retained))
    same = current[i] == j
    original[i[same]] = meters[same]
    if same.sum() != len(retained):
        raise ValueError("Retained childcare destination outside the eligible set")
    source = slots[(retained.age.to_numpy() >= 3).astype(int), current]
    # One simple path leaves each day node at most once. Only its cheapest
    # transfer to each destination matters. Prefer fewer moves, then shorter trips.
    take = source[i] != dest
    moves = pd.DataFrame(dict(src=source[i[take]], dst=dest[take], child=i[take], point=j[take],
                              delta=meters[take] - original[i[take]]))
    moves = moves.sort_values("delta", kind="stable").drop_duplicates(["src", "dst"])
    rows, cols = residual.nonzero()
    occupied = np.unique(source)
    spare = np.flatnonzero(spare_day)
    start = np.r_[rows, occupied + 2, spare + offset, moves.src.to_numpy() + offset]
    end = np.r_[cols, occupied + offset, spare + 2, moves.dst.to_numpy() + offset]
    # A single extra transfer costs more than all possible distance savings.
    cost = np.zeros(len(start))
    cost[len(rows) + len(occupied) + len(spare):] = (2 * size + 1) * radius + moves.delta.to_numpy()
    graph = csr_matrix((cost, (start, end)), shape=(offset + size, offset + size))
    distances, previous = dijkstra(graph, indices=0, return_predecessors=True)
    if not np.isfinite(distances[1]):
        return False
    edges = moves.set_index(["src", "dst"])
    node = 1
    while node != 0:
        parent = previous[node]
        if parent >= offset and node >= offset:
            move = edges.loc[(parent - offset, node - offset)]
            current[int(move.child)] = int(move.point)
        node = parent
    return True


def reconcile_memberships(day, persons, homes, sites, radius_km, *, report=None):
    """Keep the original day unless regular children cannot all reach a remaining place."""
    if report is not None:
        # A skipped check is distinct from a feasible day with no changes.
        report["feasibility_moves"] = None
    if "P_TAET" not in persons:
        logger.warning("Skipped joint childcare feasibility check because P_TAET is missing")
        return day
    residents = persons.set_index("person_id", verify_integrity=True)
    roles, _ = resident_education_roles(pd.to_numeric(residents.P_TAET), residents.age)
    levels = day.set_index("person_id", verify_integrity=True).routed_level
    retained = levels[levels.eq("kindergarten")].index
    guests = retained[roles.loc[retained].eq("none")]
    retained = retained.difference(guests, sort=False)
    supplement = roles.eq("kindergarten") | (roles.eq("pupil") & residents.age.between(0, 5))
    need = residents.index[supplement].difference(levels.index[levels.ne(ADULT_EDUCATION)], sort=False)
    if not len(need):
        if report is not None:
            report["feasibility_moves"] = 0
        return day

    def people(ids):
        selected = residents.loc[ids, ["age", "household_id"]]
        joined = selected.join(homes.set_index("household_id")[["geometry"]], on="household_id",
                               validate="many_to_one")
        return gpd.GeoDataFrame(joined, geometry="geometry", crs=homes.crs)

    # A split is exhaustive (checked at ingestion), so each child consumes
    # one slot, either the pooled total or the relevant age band.
    sites = sites.set_index("location_id", verify_integrity=True).sort_index()
    group, _ = pd.factorize(sites.establishment_id)
    limits = sites.drop_duplicates("establishment_id")
    split = sites.limit_u3.notna().to_numpy()
    slots = np.stack([2 * group, 2 * group + split])
    capacity = np.column_stack([limits.limit_u3.fillna(limits.limit_total).fillna(0),
                                limits.limit_age3_5.fillna(0)]).astype(int).ravel()
    if (sites.capacity.gt(0) & sites.limit_total.isna()).any():
        raise ValueError("Missing ceiling for active childcare establishment")
    chosen = day.set_index("person_id").location_id
    points = sites.index.get_indexer(chosen.loc[retained])
    visitors = sites.index.get_indexer(chosen.loc[guests])
    if (points < 0).any() or (visitors < 0).any():
        raise ValueError("Unknown childcare day destination")
    size = len(capacity)
    guest_count = np.bincount(slots[(residents.loc[guests, "age"].to_numpy() >= 3).astype(int),
                                    visitors], minlength=size)
    regular = people(retained)
    radius = radius_km * 1000
    rows, cols, values, n = _membership_graph(people(need), sites, slots, radius, size)
    initial = points.copy()
    previous = len(need) + 1
    while True:
        used = slots[(regular.age.to_numpy() >= 3).astype(int), points]
        left = capacity - np.bincount(used, minlength=size)
        spare = left - guest_count
        if (spare < 0).any():
            raise ValueError("Childcare day exceeds an establishment or age limit")
        graph = csr_matrix((np.r_[values, left], (np.r_[rows, 2 + np.arange(size)],
                           np.r_[cols, np.ones(size, int)])), shape=(n, n))
        flow = maximum_flow(graph, 0, 1)
        missing = len(need) - flow.flow_value
        if not missing:
            break
        if missing >= previous or not _move_chain(graph - flow.flow, regular, points, sites, slots, radius, spare):
            raise ValueError(f"kindergarten: shortfall {missing} under shared day and regular limits")
        previous = missing
    changed = points != initial
    if report is not None:
        report["feasibility_moves"] = int(changed.sum())
    logger.info("Childcare joint feasibility: %d supplements, %d changed day destinations",
                len(need), changed.sum())
    if not changed.any():
        return day
    result = day.copy()
    selected = result.person_id.isin(retained[changed])
    destinations = sites.iloc[points[changed]]
    result.loc[selected, "location_id"] = destinations.index.to_numpy()
    geometry = result.geometry.array.copy()
    geometry[selected.to_numpy()] = destinations.geometry.array
    result["geometry"] = geometry
    return result
