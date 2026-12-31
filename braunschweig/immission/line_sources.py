"""Link geometry and hourly emissions to GRAL line segments (#760, ADR-0297 P2 and P3). Pure functions.

A link's geometry (``output_links``) is cut into straight segments and clipped to the domain shrunk by
``BORDER_MARGIN_METERS`` (GRAL drops a segment with an end point on or outside the border). The emission rate
is the link's emission over its full geometric length, so a clipped link keeps only its inside share.
Gram per metre and hour equals kilogram per kilometre and hour.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import shapely

from braunschweig.immission.domain import Domain

HOURS = 24
#: Distance the clipping frame lies inside the domain border.
BORDER_MARGIN_METERS = 0.01
#: GRAL drops segments shorter than this (ADR-0297, "No silent failure").
MINIMUM_SEGMENT_METERS = 0.001
#: GRAL's limit of source groups (measured: 120 aborts, ADR-0297).
MAXIMUM_SOURCE_GROUPS = 99

SEGMENT_COLUMNS = ["source_group", "link", "x1", "y1", "x2", "y2", "width_meters", "emission_kg_per_hour_km"]


@dataclass
class ClippedLinks:
    """The links with a piece inside the domain; arrays are in the order of ``link_ids``."""

    link_ids: list
    geometric_length: np.ndarray  # metres, whole link
    attribute_length: np.ndarray  # metres, the link attribute
    width: np.ndarray  # metres
    inside_fraction: np.ndarray  # inside length / geometric length
    pieces: pd.DataFrame  # link_index, x1, y1, x2, y2, length
    counts: dict


def _clip(x1, y1, x2, y2, bounds):
    """Liang-Barsky for many segments: ``(start, end)`` parameters of the part inside; empty where start >= end."""
    west, south, east, north = bounds
    start, end = np.zeros(len(x1)), np.ones(len(x1))
    dx, dy = x2 - x1, y2 - y1
    for p, q in ((-dx, x1 - west), (dx, east - x1), (-dy, y1 - south), (dy, north - y1)):
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = q / p
        start = np.where(p < 0, np.maximum(start, ratio), start)
        end = np.where(p > 0, np.minimum(end, ratio), end)
        end = np.where((p == 0) & (q < 0), -1.0, end)  # parallel to the border and outside
    return start, end


def clip_links(links: pd.DataFrame, domain: Domain, lane_width_meters: float) -> ClippedLinks:
    """Cut the links (columns ``link``, ``geometry`` as WKT, ``lanes``, ``length``) to the domain."""
    if links["link"].duplicated().any():
        raise ValueError("output_links lists a link twice")
    if links["geometry"].isna().any():
        raise ValueError(f"{int(links['geometry'].isna().sum())} links of output_links have no geometry")
    lines = shapely.from_wkt(links["geometry"].to_numpy(dtype=object))
    if not np.all(shapely.get_type_id(lines) == 1):
        raise ValueError("output_links geometry must be LINESTRING throughout")
    west, south, east, north = domain.bounds
    frame = (west + BORDER_MARGIN_METERS, south + BORDER_MARGIN_METERS,
             east - BORDER_MARGIN_METERS, north - BORDER_MARGIN_METERS)
    extent = shapely.bounds(lines)
    near = np.flatnonzero((extent[:, 0] <= frame[2]) & (extent[:, 2] >= frame[0])
                          & (extent[:, 1] <= frame[3]) & (extent[:, 3] >= frame[1]))
    coordinates, owner = shapely.get_coordinates(lines[near], return_index=True)
    same = owner[1:] == owner[:-1]
    first, second, owner = coordinates[:-1][same], coordinates[1:][same], owner[1:][same]
    x1, y1, x2, y2 = first[:, 0], first[:, 1], second[:, 0], second[:, 1]
    lengths = np.hypot(x2 - x1, y2 - y1)
    geometric = np.bincount(owner, weights=lengths, minlength=len(near))
    start, end = _clip(x1, y1, x2, y2, frame)
    inside = np.where(end > start, (end - start) * lengths, 0.0)
    kept = inside >= MINIMUM_SEGMENT_METERS
    dropped_short = int(((inside > 0) & ~kept).sum())
    used = np.unique(owner[kept])
    position = np.full(len(near), -1)
    position[used] = np.arange(len(used))
    pieces = pd.DataFrame({
        "link_index": position[owner[kept]],
        "x1": (x1 + start * (x2 - x1))[kept], "y1": (y1 + start * (y2 - y1))[kept],
        "x2": (x1 + end * (x2 - x1))[kept], "y2": (y1 + end * (y2 - y1))[kept],
        "length": inside[kept],
    })
    selected = links.iloc[near[used]]
    lanes = selected["lanes"].to_numpy(dtype=float)
    attribute = selected["length"].to_numpy(dtype=float)
    if not (np.isfinite(lanes).all() and (lanes > 0).all()):
        raise ValueError("output_links holds a domain link without a positive number of lanes")
    if not (np.isfinite(attribute).all() and (attribute > 0).all()):
        raise ValueError("output_links holds a domain link without a positive length")
    inside_length = np.bincount(pieces["link_index"], weights=pieces["length"], minlength=len(used))
    # A link without extent (identical vertices, or shorter than GRAL's minimum) cannot carry a rate; counted, its
    # emission is checked. A longer link loses at most the millimetre of a dropped piece.
    degenerate = near[geometric < MINIMUM_SEGMENT_METERS]
    degenerate_ids = [links["link"].iloc[i] for i in degenerate
                      if domain.contains(*shapely.get_coordinates(lines[i])[0])]
    return ClippedLinks(
        link_ids=selected["link"].tolist(), geometric_length=geometric[used], attribute_length=attribute,
        width=lanes * lane_width_meters, inside_fraction=inside_length / geometric[used], pieces=pieces,
        counts={"links_read": int(len(links)), "domain_links": int(len(used)),
                "links_cut_by_the_border": int((inside_length < geometric[used] - 1e-6).sum()),
                "pieces": int(len(pieces)), "pieces_dropped_as_too_short": dropped_short,
                "links_without_extent": degenerate_ids})


def _segments(clipped: ClippedLinks, group: int, rate: np.ndarray) -> pd.DataFrame:
    """The pieces of the links with a positive ``rate`` (per link) as segments of one source group."""
    pieces = clipped.pieces
    index = pieces["link_index"].to_numpy()
    keep = rate[index] > 0
    index = index[keep]
    part = pieces.loc[keep, ["x1", "y1", "x2", "y2"]]
    return pd.DataFrame({
        "source_group": group, "link": np.asarray(clipped.link_ids, dtype=object)[index],
        "x1": part["x1"].to_numpy(), "y1": part["y1"].to_numpy(), "x2": part["x2"].to_numpy(),
        "y2": part["y2"].to_numpy(), "width_meters": clipped.width[index],
        "emission_kg_per_hour_km": rate[index],
    }, columns=SEGMENT_COLUMNS)


def hourly_segments(clipped: ClippedLinks, grams: np.ndarray) -> tuple:
    """Exact form: source group = hour + 1. Returns ``(segments, groups, factors [24, 24])``."""
    rates = grams / clipped.geometric_length[:, None]
    segments = pd.concat([_segments(clipped, hour + 1, rates[:, hour]) for hour in range(HOURS)],
                         ignore_index=True)
    return segments, list(range(1, HOURS + 1)), np.eye(HOURS)


def cluster_segments(clipped: ClippedLinks, grams: np.ndarray, clusters: int, seed: int) -> tuple:
    """Approximation (P3): a daily mean rate per link and one shared diurnal profile (mean 1) per cluster.

    k-means on the links' normalised profiles, weighted by their emission inside the domain. Returns
    ``(segments, groups, factors [G, 24], report)``; the report holds the share of misplaced emission
    ``sum |exact - approximated| / (2 sum exact)``. Each link keeps its daily mass.
    """
    from sklearn.cluster import KMeans

    totals = grams.sum(axis=1)
    emitting = np.flatnonzero(totals > 0)
    if not len(emitting):
        raise ValueError("no link with an emission to cluster")
    profiles = grams[emitting] / totals[emitting, None] * HOURS
    weights = (totals * clipped.inside_fraction)[emitting]
    count = min(clusters, len(np.unique(profiles.round(9), axis=0)))
    labels = KMeans(n_clusters=count, random_state=seed, n_init=10).fit(profiles, sample_weight=weights).labels_
    _, labels = np.unique(labels, return_inverse=True)
    factors = np.stack([np.average(profiles[labels == k], axis=0, weights=weights[labels == k])
                        for k in range(labels.max() + 1)])
    misplaced = (weights[:, None] * np.abs(profiles - factors[labels])).sum() / (2.0 * weights.sum() * HOURS)
    rates = totals / HOURS / clipped.geometric_length
    parts = []
    for k in range(len(factors)):
        rate = np.zeros(len(totals))
        rate[emitting[labels == k]] = rates[emitting[labels == k]]
        parts.append(_segments(clipped, k + 1, rate))
    report = {"clusters_requested": clusters, "clusters": int(len(factors)),
              "misplaced_emission_share": float(misplaced)}
    return pd.concat(parts, ignore_index=True), list(range(1, len(factors) + 1)), factors, report


def segment_day_kilograms(segments: pd.DataFrame, factors: np.ndarray) -> np.ndarray:
    """NOx of each segment over the 24 hours in kg."""
    length_km = np.hypot(segments["x2"] - segments["x1"], segments["y2"] - segments["y1"]).to_numpy() / 1000.0
    per_group = np.asarray(factors, dtype=float).sum(axis=1)
    groups = segments["source_group"].to_numpy(dtype=int)
    return segments["emission_kg_per_hour_km"].to_numpy(dtype=float) * length_km * per_group[groups - 1]


def require_conserved_mass(segments: pd.DataFrame, factors: np.ndarray, clipped: ClippedLinks,
                           grams: np.ndarray) -> float:
    """Raise unless segments x length x hours equals the inside share of the links' emission; kg per day."""
    expected = float((grams.sum(axis=1) * clipped.inside_fraction).sum()) / 1000.0
    written = float(segment_day_kilograms(segments, factors).sum())
    if abs(written - expected) > 1e-9 * max(expected, 1e-12):
        raise RuntimeError(f"mass lost between links and segments: {written!r} kg in the segments, {expected!r} kg "
                           "on the domain parts of the links")
    return written


def emission_share_inside_buildings(segments: pd.DataFrame, factors: np.ndarray, heights: np.ndarray,
                                    domain: Domain) -> float:
    """Share of the daily emission on built flow cells (GRAL starts particles inside a building on its roof).

    ``heights``: building raster of stage B on the flow grid, 0 = no building. GRAL starts the particles anywhere on
    the length and the WIDTH of a source (``Anfangko.cs``), so each segment is sampled on both at the midpoints of
    parts of at most half a cell. Points beyond the domain border count as not built.
    """
    heights = np.asarray(heights)
    if heights.shape != domain.shape(domain.flow_cell):
        raise ValueError(f"building raster of shape {heights.shape} does not fit the flow grid "
                         f"{domain.shape(domain.flow_cell)}")
    mass = segment_day_kilograms(segments, factors)
    if not mass.sum() > 0:
        raise ValueError("segments without emission")
    x1, y1, x2, y2 = (segments[name].to_numpy(dtype=float) for name in ("x1", "y1", "x2", "y2"))
    width = segments["width_meters"].to_numpy(dtype=float)
    length = np.hypot(x2 - x1, y2 - y1)
    step = domain.flow_cell / 2.0
    along, across = (np.maximum(np.ceil(extent / step), 1).astype(int) for extent in (length, width))
    points = along * across
    owner = np.repeat(np.arange(len(segments)), points)
    number = np.arange(len(owner)) - np.repeat(np.cumsum(points) - points, points)
    fraction = (number // across[owner] + 0.5) / along[owner]
    offset = ((number % across[owner] + 0.5) / across[owner] - 0.5) * width[owner]
    with np.errstate(invalid="ignore"):
        normal_x, normal_y = (np.nan_to_num(part / length) for part in (y1 - y2, x2 - x1))
    x = x1[owner] + fraction * (x2 - x1)[owner] + offset * normal_x[owner]
    y = y1[owner] + fraction * (y2 - y1)[owner] + offset * normal_y[owner]
    row, column, inside = domain.cell_indices(x, y, domain.flow_cell)
    built = inside & (heights[row, column] > 0)
    return float((mass[owner] / points[owner] * built).sum() / mass.sum())
