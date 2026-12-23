"""The static city and its people: buildings, streets, and the share of windows the people inside switch on."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np

STEP_S, BINS = 600, 180  # occupancy in ten-minute bins, 00:00 to 30:00
ASSUMED_HEIGHT_M, ASSUMED_ANCILLARY_HEIGHT_M = 7.0, 3.0  # buildings without a LoD2 height
TALLEST_BUILDING_M = 95.0
GABLED_ROOFS = (3100, 3200, 3300, 3400, 3500)  # LoD2 roof type codes with two or more slopes
ROAD_WIDTH_M = {
    "motorway": 14,
    "trunk": 11,
    "primary": 9,
    "secondary": 8,
    "tertiary": 6.5,
    "residential": 5,
    "unclassified": 5,
    "living_street": 4,
}
WINDOWS_PER_PERSON = 3.2


@dataclass
class City:
    xy: np.ndarray  # outline points, metres
    start: np.ndarray  # first point of every building
    height_m: np.ndarray
    axis: np.ndarray  # direction of the longest wall, centre x, centre y, 1 if gabled
    windows: np.ndarray  # approximate number of windows
    area_m2: np.ndarray
    people: np.ndarray  # [group, building, time bin]
    assumed_heights: int  # buildings drawn with an assumed height

    @property
    def count(self) -> int:
        return len(self.start) - 1


def load(path: str) -> City:
    """Read the table written by ``extract/city.py``."""
    table = np.load(path)
    xy, start, raw = table["xy"].astype(np.float64), table["start"], table["height"].astype(float)
    count = len(start) - 1
    unknown = ~np.isfinite(raw) | (raw < 2)
    height = np.minimum(
        np.where(unknown, np.where(table["use"] == "ancillary", ASSUMED_ANCILLARY_HEIGHT_M, ASSUMED_HEIGHT_M), raw),
        TALLEST_BUILDING_M,
    )
    people = np.zeros((4, count, BINS), np.float32)
    people[table["o_g"], table["o_b"], table["o_t"]] = table["o_n"]
    axis, perimeter = np.zeros((count, 4)), np.zeros(count)
    for b in range(count):
        points = xy[start[b] : start[b + 1]]
        edge = np.roll(points, -1, 0) - points
        length = np.hypot(edge[:, 0], edge[:, 1])
        perimeter[b] = length.sum()
        longest = length.argmax()
        axis[b] = (
            np.arctan2(edge[longest, 1], edge[longest, 0]),
            *((points.min(0) + points.max(0)) / 2),
            float(table["roof"][b] in GABLED_ROOFS),
        )
    windows = np.maximum(perimeter / 2.5 * np.maximum(1, np.round(height / 3.1)), 4)
    return City(xy, start, height, axis, windows, table["area"].astype(float), people, int(unknown.sum()))


def people_light(city: City, time_s: float) -> Tuple[np.ndarray, np.ndarray]:
    """Lit windows (cumulated over the groups) and roof glow per building.

    The lit share is 1 - exp(-WINDOWS_PER_PERSON * people / windows): it grows with the people inside and never exceeds all
    windows. It is a drawing rule, not a count of windows. The colours split the lit windows by what the people do there.
    """
    at = np.clip(time_s / STEP_S, 0, BINS - 1.01)
    a = int(at)
    present = (city.people[:, :, a] * (1 - (at - a)) + city.people[:, :, a + 1] * (at - a)).T
    total = present.sum(1)
    share = present / np.maximum(total, 1e-6)[:, None]
    lit = 1 - np.exp(-WINDOWS_PER_PERSON * total / city.windows)
    glow = 1 - np.exp(-18 * total / np.maximum(city.area_m2, 40))
    return np.cumsum(share * lit[:, None], 1), np.array([0.15, 0.15, 0.15, 0.115]) * share * glow[:, None]


def streets(region, centre=(604000, 5791500), half_m: float = 3600) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Street segments near the centre with half widths in metres and a brightness that grows with the width."""
    xy = region["l_xy"].astype(float)
    near = (np.abs(xy[:, 0] - centre[0]) < half_m) & (np.abs(xy[:, 1] - centre[1]) < half_m) & ~region["l_rail"]
    half_width = np.array([ROAD_WIDTH_M.get(k.split("_link")[0], 4) for k in region["l_hw"][near]]) / 2 + 1.0
    return xy[near], half_width, np.clip(half_width / 6.5, 0.45, 1.0).astype(np.float64)
