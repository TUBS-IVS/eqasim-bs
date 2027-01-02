"""The neural network of cleancensus as it floats between two maps.

Every dot is a neuron and every line one of the strongest connections of the trained network (``extract/estimate.py``). The seats of
the neurons within a layer carry no meaning: connected neurons sit near each other, so that the lines stay readable. The light that
runs through the network and the houses that fly into it are illustrations.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import List, Sequence, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from braunschweig.analysis.readme_showcase import svgkit as kit

LOOP_S = 3.2  # from one answer of the network to the next
TRAVEL_S = 0.5  # time of the light from one layer to the next
TWIST = 1.1  # rotation from one layer to the next in radians
GROUPS = 5  # lines of a layer that light up together
STRAIGHT = 5.0  # pixels between a neuron and the cell below it that count as straight up
SPARK = "#e9e3ff"
WALLS, ROOF = ("#c9d3ee", "#8795c6"), "#56659f"  # south and east side of a house, roof
HOUSES, LIFT = 14, 30  # houses on their way, and how high they stop above the first layer
GOLDEN = np.pi * (1 + 5**0.5)


@dataclass(frozen=True)
class Place:
    """Where the network floats, in pixels."""

    centre: float
    heights: Tuple[float, float, float, float]  # middle of the three layers and the answer, from the bottom to the top
    radii: Tuple[float, float, float]  # half the width of the layers
    tilt: float  # height of a layer as a share of its width
    source: Tuple[float, float]  # where the houses come from


def _disc(count: int) -> np.ndarray:
    """Evenly spread seats in a circle of radius 1, as the seeds of a sunflower."""
    k = np.arange(count) + 0.5
    return (np.sqrt(k / count) * np.array([np.cos(GOLDEN * k), np.sin(GOLDEN * k)])).T


def _seats(wanted: np.ndarray) -> np.ndarray:
    """A seat for every neuron, as near as possible to the place it wants."""
    seats = _disc(len(wanted))
    distance = ((wanted[:, None] - seats[None]) ** 2).sum(axis=2)
    return seats[linear_sum_assignment(distance)[1]]


def layers(table, place: Place) -> List[np.ndarray]:
    """Position of every neuron on the screen. A neuron sits above the ones it listens to, turned by ``TWIST``."""
    turn = np.array([[np.cos(TWIST), np.sin(TWIST)], [-np.sin(TWIST), np.cos(TWIST)]])
    sizes = _layers_of(table)
    seats = [_disc(sizes[0])]
    for links, size in zip((table["first"], table["second"]), sizes[1:3]):
        wanted = np.zeros((size, 2))
        np.add.at(wanted, links[:, 1], seats[-1][links[:, 0]])
        seats.append(_seats(wanted / np.bincount(links[:, 1], minlength=size)[:, None] @ turn))
    flat = np.array([1.0, place.tilt])
    return [s * r * flat + (place.centre, y) for s, r, y in zip(seats, place.radii, place.heights)]


def _layers_of(table) -> Sequence[int]:
    """Number of neurons per layer."""
    return json.loads(str(table["facts"]))["network"]["layers"]


def _dots(points: np.ndarray) -> str:
    """Path of dots: lines without length whose round ends are drawn."""
    return "".join(f"M{kit.num(x)} {kit.num(y)}h0" for x, y in points)


def _lines(start: np.ndarray, end: np.ndarray) -> str:
    return "".join(f"M{kit.num(a)} {kit.num(b)}L{kit.num(c)} {kit.num(d)}" for (a, b), (c, d) in zip(start, end))


def _threads(name: str, start: np.ndarray, end: np.ndarray, second: float, colour: str, strength: float) -> Tuple[str, str]:
    """Lines from one layer to the next, and the light that runs along them at ``second`` of the loop."""
    longest = float(np.hypot(*(end - start).T).max()) + 24
    defs = body = ""
    for k in range(GROUPS):
        defs += f'<path id="{name}{k}" d="{_lines(start[k::GROUPS], end[k::GROUPS])}"/>'
        body += (
            f'<use href="#{name}{k}" stroke="{colour}" stroke-opacity="{kit.num(strength, 2)}"/><use href="#{name}{k}" class="q'
            f' motion" style="--l:{kit.num(-longest, 0)}px;animation-delay:{kit.num(second + .07 * k - LOOP_S, 2)}s"/>'
        )
    return defs, body


def house(wide: float, deep: float, high: float, roof: float, size: float) -> str:
    """A house in the perspective of the maps, with its middle at the origin. Without a ``roof`` it is a block of flats."""

    def at(u: float, v: float, z: float) -> str:
        return f"{kit.num((u - v) * size)} {kit.num((u + v) * size * .42 - z * size)}"

    w, d = wide / 2, deep / 2
    south = f"M{at(-w, d, 0)}L{at(w, d, 0)}L{at(w, d, high)}L{at(-w, d, high)}z"
    east = (
        f"M{at(w, d, 0)}L{at(w, -d, 0)}L{at(w, -d, high)}" + (f"L{at(w, 0, high + roof)}" if roof else "") + f"L{at(w, d, high)}z"
    )
    top = (
        f"M{at(-w, d, high)}L{at(w, d, high)}L{at(w, 0, high + roof)}L{at(-w, 0, high + roof)}z"
        if roof
        else f"M{at(-w, d, high)}L{at(w, d, high)}L{at(w, -d, high)}L{at(-w, -d, high)}z"
    )
    return f'<path fill="{WALLS[0]}" d="{south}"/><path fill="{WALLS[1]}" d="{east}"/><path fill="{ROOF}" d="{top}"/>'


def houses(place: Place) -> Tuple[str, str, str]:
    """Houses of the building maps on their way into the first layer."""
    kinds = (
        house(1.5, 1.1, 0.8, 0.55, 9.5),
        house(1, 1, 0.75, 0.6, 9.5),
        house(1.7, 1, 1.9, 0, 9.5),
        house(2.6, 0.95, 0.75, 0.5, 9.5),
    )
    defs = "".join(f'<g id="h{k}">{drawn}</g>' for k, drawn in enumerate(kinds))
    (from_x, from_y), to_y, radius, period = place.source, place.heights[0], place.radii[0], 2.5 * LOOP_S
    css = (
        "@keyframes h{0%{transform:translate(var(--a),var(--b));opacity:0}8%{opacity:1}62%{transform:translate(var(--c),var(--d))}"
        "88%{opacity:1}to{transform:translate(var(--c),var(--e)) scale(.25);opacity:0}}"
        f".h{{animation:h {kit.num(period)}s ease-in-out infinite}}"
    )
    body = ""
    for k in range(HOUSES):
        x, y = _disc(HOUSES)[(k * 7) % HOUSES] * radius * 0.8
        a, b, c, e = from_x + (k * 41) % 60 - 30, from_y + (k * 29) % 56 - 28, place.centre + x, to_y + y * place.tilt
        still = (k + 0.5) / HOUSES
        body += (
            f'<use href="#h{(k * 3) % 4}" class="h" transform="translate({kit.num(a + (c - a) * still, 0)}'
            f' {kit.num(b + (e - LIFT - b) * still, 0)})"'
            f' style="--a:{kit.num(a, 0)}px;--b:{kit.num(b, 0)}px;--c:{kit.num(c, 0)}px;'
            f'--d:{kit.num(e - LIFT, 0)}px;--e:{kit.num(e, 0)}px;'
            f'animation-delay:{kit.num(-period * k / HOUSES, 2)}s"/>'
        )
    return defs, css, body


def network(table, place: Place, cells: np.ndarray, targets: np.ndarray) -> Tuple[str, str, str]:
    """Light from the census ``cells`` through all layers to the ``targets`` on the map above."""
    seats = layers(table, place)
    answer = np.array([[place.centre, place.heights[3]]])
    below = np.abs(seats[0][:, None, 0] - cells[None, :, 0])  # the light rises straight up, from a cell below the neuron
    fed = below.min(axis=1) < STRAIGHT
    ground = cells[below.argmin(axis=1)[fed]]
    gaps = (
        ("a", np.c_[seats[0][fed, 0], ground[:, 1]], seats[0][fed], "url(#learn)", 0.42),
        ("b", seats[0][table["first"][:, 0]], seats[1][table["first"][:, 1]], kit.NETWORK, 0.34),
        ("c", seats[1][table["second"][:, 0]], seats[2][table["second"][:, 1]], kit.NETWORK, 0.34),
        ("d", seats[2], np.repeat(answer, len(seats[2]), axis=0), kit.NETWORK, 0.42),
        ("e", np.repeat(answer, len(targets), axis=0), targets, kit.NETWORK, 0.34),
    )
    arrived = 100 * TRAVEL_S / LOOP_S
    css = (
        f"@keyframes q{{0%{{stroke-dashoffset:22px;opacity:1}}{kit.num(arrived)}%{{stroke-dashoffset:var(--l);opacity:1}}"
        f"{kit.num(arrived + .1)}%,to{{stroke-dashoffset:var(--l);opacity:0}}}}"
        f".q{{stroke:{SPARK};stroke-width:2.8;stroke-linecap:round;stroke-dasharray:20 900;animation:q {kit.num(LOOP_S)}s linear infinite}}"
        "@keyframes w{0%{opacity:0}4%{opacity:1}30%,to{opacity:0}}"
        f".w{{animation:w {kit.num(LOOP_S)}s ease-out infinite both}}"
        "@keyframes v{0%{transform:scale(.3);opacity:.9}30%,to{transform:scale(2.6);opacity:0}}"
        f".v{{animation:v {kit.num(LOOP_S)}s ease-out infinite both}}"
    )
    defs = '<radialGradient id="aura"><stop stop-color="' + kit.NETWORK + '" stop-opacity=".42"/><stop offset=".6" stop-color="'
    defs += (
        kit.NETWORK
        + '" stop-opacity=".13"/><stop offset="1" stop-color="'
        + kit.NETWORK
        + '" stop-opacity="0"/></radialGradient>'
    )
    body = ""
    for n, (name, start, end, colour, strength) in enumerate(gaps):
        drawn, threads = _threads(name, start, end, n * TRAVEL_S, colour, strength)
        defs += drawn
        body += f'<g fill="none" stroke-width="1.1">{threads}</g>'
        if n < 3:
            x, y, r = place.centre, place.heights[n], place.radii[n]
            ring = f'cx="{kit.num(x)}" cy="{kit.num(y)}" rx="{kit.num(r * 1.07)}" ry="{kit.num(r * 1.07 * place.tilt)}"'
            body += (
                f'<ellipse cx="{kit.num(x)}" cy="{kit.num(y)}" rx="{kit.num(r * 1.5)}" ry="{kit.num(r * 1.5 * place.tilt)}"'
                f' fill="url(#aura)"/><ellipse {ring} fill="{kit.NETWORK}" fill-opacity=".07" stroke="{kit.NETWORK}"'
                ' stroke-opacity=".55" stroke-width="1.6"/><g fill="none" stroke-linecap="round"><path'
                f' stroke="{(WALLS[0], kit.NETWORK, kit.NETWORK)[n]}" stroke-width="{(7, 6, 8)[n]}" d="{_dots(seats[n])}"/>'
            )
            for k in range(3):
                lit = seats[n][k::3]
                body += (
                    f'<g class="w motion" style="animation-delay:{kit.num((n + 1) * TRAVEL_S + .08 * k - LOOP_S, 2)}s"><path'
                    f' stroke="{SPARK}" stroke-opacity=".25" stroke-width="{(17, 13, 18)[n]}" d="{_dots(lit)}"/><path'
                    f' stroke="#fff" stroke-width="{(7, 6, 8)[n]}" d="{_dots(lit)}"/></g>'
                )
            body += "</g>"
    x, y, late = place.centre, place.heights[3], kit.num(4 * TRAVEL_S - LOOP_S, 2)
    body += (
        f'<g transform="translate({kit.num(x)} {kit.num(y)})"><ellipse rx="64" ry="40" fill="url(#aura)"/><g class="v motion"'
        f' style="animation-delay:{late}s"><ellipse rx="26" ry="{kit.num(26 * place.tilt)}" fill="none" stroke="{SPARK}"'
        f' stroke-width="2"/></g><circle r="11" fill="{kit.BACKGROUND}" stroke="{kit.NETWORK}" stroke-width="3.4"/><circle'
        f' r="5.4" fill="{SPARK}"/><circle r="11" fill="#fff" class="w motion" style="animation-delay:{late}s"/></g>'
    )
    return defs, css, body
