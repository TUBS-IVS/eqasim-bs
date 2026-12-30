"""Areas as blocks on an inclined map: which part of a block hides which other one, and the paths of their faces.

Every area is cut into pieces that a vertical line of the screen crosses only once. Such pieces can be sorted from the back to
the front, and a wall can be drawn longer than its block is high, because the pieces in front of it cover the rest. Thus, the
blocks hide each other correctly at every moment, also while they move up and down.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

from braunschweig.analysis.readme_showcase import svgkit as kit

SAME = 1e-6  # px; two vertical lines closer than this are the same line
BEYOND = 1e-3  # px; a cut ends behind the edge that it has to reach, since it would miss it by a rounding error otherwise


@dataclass
class Piece:
    """A part of an area. Both edges run from the left to the right, in pixels relative to the middle of the map."""

    area: str
    back: np.ndarray
    front: np.ndarray

    def middle(self, x: float) -> float:
        return (np.interp(x, *self.back.T) + np.interp(x, *self.front.T)) / 2


def _cuts(shape: Polygon) -> List[LineString]:
    """Vertical lines from the tip of every bay and island to the edge behind it."""
    rings = [np.asarray(ring.coords)[:-1] for ring in (shape.exterior, *shape.interiors)]
    p = np.concatenate(rings)
    q = np.concatenate([np.roll(ring, -1, axis=0) for ring in rings])
    cuts = []
    for ring in rings:
        before, after = np.roll(ring, 1, axis=0) - ring, np.roll(ring, -1, axis=0) - ring
        turn = -before[:, 0] * after[:, 1] + before[:, 1] * after[:, 0]
        for x, y in ring[(before[:, 0] * after[:, 0] > 0) & (turn < 0)]:
            hit = (np.minimum(p[:, 0], q[:, 0]) <= x) & (np.maximum(p[:, 0], q[:, 0]) >= x) & (np.abs(q[:, 0] - p[:, 0]) > SAME)
            a, b = p[hit], q[hit]
            level = a[:, 1] + (x - a[:, 0]) / (b[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
            cuts.append(LineString([(x, y), (x, level[level < y - SAME].max() - BEYOND)]))
    return cuts


def _edges(face: Polygon) -> Tuple[np.ndarray, np.ndarray]:
    """The back and the front edge of a piece."""
    ring = np.asarray(orient(face).exterior.coords)[:-1]
    x, y = ring.T
    left, right = np.nonzero(x < x.min() + SAME)[0], np.nonzero(x > x.max() - SAME)[0]
    ring = np.roll(ring, -left[y[left].argmin()], axis=0)
    turn = [int(np.nonzero((ring == corner).all(1))[0][0]) for corner in (_corner(x, y, right, min), _corner(x, y, right, max))]
    end = int(np.nonzero((ring == _corner(x, y, left, max)).all(1))[0][0]) or len(ring)
    front = np.concatenate([ring, ring[:1]])[turn[1] : end + 1]
    return ring[: turn[0] + 1], front[::-1]


def _corner(x, y, among, which) -> Tuple[float, float]:
    chosen = which(among, key=lambda i: y[i])
    return x[chosen], y[chosen]


def pieces(areas: Dict[str, Polygon], half_width: float, half_depth: float, side: float) -> List[Piece]:
    """All pieces of the areas from the back to the front.

    The areas are given in units of the map, first axis to the lower right and second axis to the lower left. One unit is
    ``half_width`` wide to either side and ``half_depth`` deep to the back and to the front. ``side`` is the size of the map.
    """
    found = []
    for name, area in areas.items():
        flat = affinity.affine_transform(area, [half_width, -half_width, half_depth, half_depth, 0, -side * half_depth])
        for part in getattr(flat, "geoms", [flat]):
            if not isinstance(part, Polygon) or part.is_empty:
                continue
            part = orient(part)
            for face in polygonize(unary_union([part.boundary, *_cuts(part)])):
                if part.contains(face.representative_point()):
                    found.append(Piece(name, *_edges(face)))
    return _back_to_front(found)


def _back_to_front(found: List[Piece]) -> List[Piece]:
    left, right = (np.array([piece.back[end, 0] for piece in found]) for end in (0, -1))
    behind: List[set] = [set() for _ in found]
    for i, piece in enumerate(found):
        low, high = np.maximum(left[:i], left[i]), np.minimum(right[:i], right[i])
        for j in np.nonzero(high - low > 0.02)[0]:
            x = (low[j] + high[j]) / 2
            if piece.middle(x) > found[j].middle(x):
                behind[i].add(j)
            else:
                behind[j].add(i)
    order, depth = [], [piece.front[:, 1].mean() for piece in found]
    waiting = set(range(len(found)))
    while waiting:
        free = [i for i in waiting if not behind[i] & waiting]
        if not free:
            raise ValueError("The pieces of the map hide each other in a circle")
        free.sort(key=depth.__getitem__)
        order += free
        waiting -= set(free)
    return [found[i] for i in order]


def _down(edge: np.ndarray, length: float) -> str:
    """The face below an edge."""
    return kit.polyline(edge) + f"V{kit.num(edge[:, 1].max() + length, 0)}H{kit.num(edge[0, 0])}z"


def faces(piece: Piece, length: float) -> str:
    """Wall, its part that looks to the right, top and front edge of a piece, with the classes w, r, t and e."""
    front = piece.front
    falls = np.diff(front[:, 1]) < 0
    starts = np.nonzero(falls & ~np.r_[False, falls[:-1]])[0]
    ends = np.nonzero(falls & ~np.r_[falls[1:], False])[0] + 1
    dark = "".join(_down(front[a : b + 1], length) for a, b in zip(starts, ends))
    top = kit.polyline(np.concatenate([piece.back, front[::-1]]), True)
    return (
        f'<path class="w" d="{_down(front, length)}"/>'
        + (f'<path class="r" d="{dark}"/>' if dark else "")
        + f'<path class="t" d="{top}"/><path class="e" d="{kit.polyline(front)}"/>'
    )


def outline(piece: Piece) -> str:
    """The borders of a piece without the lines along which its area was cut."""
    back, parts = piece.back, []
    breaks = np.nonzero(np.abs(np.diff(back[:, 0])) < SAME)[0] + 1
    for run in np.split(back, breaks):
        if len(run) > 1:
            parts.append(kit.polyline(run))
    return "".join(parts) + kit.polyline(piece.front)


def colour(scale: Sequence[str], position: float) -> str:
    """Colour at a position between 0 and 1 of a scale with evenly spaced colours."""
    rgb = np.array([[int(value[i : i + 2], 16) for i in (1, 3, 5)] for value in scale], float)
    place = np.clip(position, 0, 1) * (len(scale) - 1)
    return "#" + "".join(f"{round(np.interp(place, range(len(scale)), channel)):02x}" for channel in rgb.T)
