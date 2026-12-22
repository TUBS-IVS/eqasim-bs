"""Turns single network links with their hourly volumes into long strokes that can carry moving dashes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

import numpy as np

from braunschweig.analysis.readme_showcase import svgkit as kit

DAY_START_HOUR = 3


@dataclass
class Stroke:
    points: np.ndarray  # metres, EPSG:25832, in driving direction
    volume: float  # length-weighted mean of vehicles per simulated day
    profile: np.ndarray  # share of the day's volume per hour, 03:00 to 27:00


def hourly(counts, link_count: int, classes=(0, 1)) -> np.ndarray:
    """Vehicles entering each link per hour of the simulated day (03:00 to 27:00) from 15-minute counts."""
    hour = counts["c_bin"].astype(int) // 4 - DAY_START_HOUR
    use = (hour >= 0) & (hour < 24) & np.isin(counts["c_cls"], classes)
    out = np.zeros((link_count, 24))
    np.add.at(out, (counts["c_link"][use], hour[use]), counts["c_n"][use])
    return out


def strokes(region, by_hour: np.ndarray, box, minimum_volume: float, maximum_turn_deg: float = 50.0) -> List[Stroke]:
    """Greedy chaining: start at the busiest free link and follow the straightest continuation in both directions."""
    xy = region["l_xy"].astype(float)
    volume = by_hour.sum(1)
    x0, y0, x1, y1 = box
    inside = (
        (np.maximum(xy[:, 0], xy[:, 2]) > x0)
        & (np.minimum(xy[:, 0], xy[:, 2]) < x1)
        & (np.maximum(xy[:, 1], xy[:, 3]) > y0)
        & (np.minimum(xy[:, 1], xy[:, 3]) < y1)
    )
    use = np.nonzero(inside & (volume >= minimum_volume) & ~region["l_rail"].astype(bool))[0]
    fr, to = region["l_fr"], region["l_to"]
    outgoing, incoming = {}, {}
    for i in use:
        outgoing.setdefault(fr[i], []).append(i)
        incoming.setdefault(to[i], []).append(i)
    direction = np.arctan2(xy[:, 3] - xy[:, 1], xy[:, 2] - xy[:, 0])
    length = np.hypot(xy[:, 2] - xy[:, 0], xy[:, 3] - xy[:, 1])
    free = np.zeros(len(xy), bool)
    free[use] = True
    limit = np.radians(maximum_turn_deg)

    def best(candidates, reference):
        chosen, value = -1, 0.0
        for j in candidates:
            if not free[j]:
                continue
            turn = abs((direction[j] - direction[reference] + np.pi) % (2 * np.pi) - np.pi)
            ratio = min(volume[j], volume[reference]) / max(volume[j], volume[reference])
            score = (1 - turn / limit) * (0.3 + 0.7 * ratio)
            if turn < limit and score > value:
                chosen, value = j, score
        return chosen

    out = []
    for seed in use[np.argsort(-volume[use], kind="stable")]:
        if not free[seed]:
            continue
        free[seed] = False
        chain = [seed]
        while (j := best(outgoing.get(to[chain[-1]], ()), chain[-1])) >= 0:
            free[j] = False
            chain.append(j)
        while (j := best(incoming.get(fr[chain[0]], ()), chain[0])) >= 0:
            free[j] = False
            chain.insert(0, j)
        chain = np.array(chain)
        weight = np.maximum(length[chain], 1.0)
        hours = (by_hour[chain] * weight[:, None]).sum(0) / weight.sum()
        out.append(Stroke(np.r_[xy[chain, :2], xy[chain[-1:], 2:]], float(hours.sum()), hours / max(hours.sum(), 1e-9)))
    return out


def offset_right(points: np.ndarray, distance: float) -> np.ndarray:
    """Shift a line to its right-hand side, so the two directions of a road lie next to each other (screen: y down)."""
    d = np.diff(points, axis=0)
    norm = np.hypot(d[:, 0], d[:, 1])
    d = d[norm > 0] / norm[norm > 0, None]
    points = points[np.r_[True, norm > 0]]
    if not len(d):
        return points
    t = np.r_[d[:1], d[:-1] + d[1:], d[-1:]]
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 0.5)[:, None]
    return points + distance * np.c_[-t[:, 1], t[:, 0]]


def to_screen(points: np.ndarray, box, left: float, top: float, scale: float) -> np.ndarray:
    return np.c_[left + (points[:, 0] - box[0]) * scale, top + (box[3] - points[:, 1]) * scale]


def clip_to_rectangle(points: np.ndarray, x0, y0, x1, y1) -> List[np.ndarray]:
    """Keep the runs of vertices inside the rectangle, with one vertex beyond each end."""
    inside = (points[:, 0] >= x0) & (points[:, 0] <= x1) & (points[:, 1] >= y0) & (points[:, 1] <= y1)
    grown = inside.copy()
    grown[1:] |= inside[:-1]
    grown[:-1] |= inside[1:]
    runs, start = [], None
    for i, keep in enumerate(np.r_[grown, False]):
        if keep and start is None:
            start = i
        elif not keep and start is not None:
            if i - start > 1:
                runs.append(points[start:i])
            start = None
    return runs


def profile_groups(items: List[Stroke], count: int = 4, rounds: int = 40) -> np.ndarray:
    """k-means on the hourly profiles, weighted by volume; deterministic start (spread along the morning share)."""
    data = np.stack([s.profile for s in items])
    weight = np.array([s.volume for s in items])
    morning = data[:, 3:6].sum(1) - data[:, 12:15].sum(1)
    centre = data[np.argsort(morning, kind="stable")[np.linspace(0, len(data) - 1, count).astype(int)]]
    label = np.zeros(len(data), int)
    for _ in range(rounds):
        label = ((data[:, None] - centre[None]) ** 2).sum(2).argmin(1)
        for k in range(count):
            if (label == k).any():
                centre[k] = np.average(data[label == k], axis=0, weights=weight[label == k])
    return label


def path_of(parts: List[np.ndarray], tolerance: float) -> str:
    return "".join(kit.polyline(kit.simplify(p, tolerance)) for p in parts)
