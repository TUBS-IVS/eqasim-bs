"""The basis of the synthetic population as a stack of maps: published and harmonized census, end of 2025, synthetic residents."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import neural_net, svgkit as kit

WEST, SOUTH, CELLS = 43555, 32375, 50  # lower left cell of the section (EPSG:3035, divided by 100 m) and cells per side
CELLS_PER_KM = 10
TILE = 0.8  # side of a drawn cell as a share of the cell
SHADES = (30, 75, 130, 190)  # residents per cell: limits of the five shades of the harmonized cells
OPACITY = (0.34, 0.5, 0.66, 0.82, 1.0)
SHIMMERS = 6  # groups of published cells that shimmer together
COLUMN = ("#ffd596", kit.HOME, "#a8651a")  # top, left and right side of a column
ADDED = ("#ffffff", "#cfc4ff", "#8b7dff")  # the same for the residents added since the census
STREAMS = 5  # groups of lines between two maps that move together
RAY_RESIDENTS = 60  # a line starts in a cell with at least this many residents
HOUSEHOLDS = 34  # moving households of the travel survey
RESIDENT = 0.24  # height of one resident in a column
NEW = 15  # residents from which a growing cell is marked
QUARTER = ("New quarter", "in Rautheim")  # the cells with the largest growth of the section lie there
TOTALS = 6  # moving bar charts of the official totals
SAME_POPULATION = (
    0.001  # largest share by which the synthetic residents of 2025 may differ from the private residents of the estimate
)
RINGS = 16  # steps in which the answer of the network spreads over the map
GROW_S, SCAN_S, FLOW_S = 16.0, 8.0, 7.0  # loops of the columns, of the line over the harmonized cells and of the households
SCAN_SHARE = 0.6  # share of its loop in which the line crosses the map


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    cell: Tuple[float, float]  # half width and half height of a cell on the screen
    centre: float
    maps: Tuple[float, float, float, float]  # middle of the published, the harmonized, the later and the synthetic map
    margin: float
    names: Tuple[float, float, float, float]  # baselines of the names of the maps
    steps: Tuple[Tuple[float, float], ...]  # tail and head of the arrows between them
    survey: Tuple[float, float]  # where the households of the travel survey come from
    network: neural_net.Place
    about: Tuple[float, float]  # name of the network
    trained: Tuple[str, ...]  # lines below it
    answer: Optional[Tuple[float, float]]  # end of the first line about the answer of the network
    light: Tuple[float, float]  # horizontal range between the maps that is free of text
    rays: int  # lines between two maps
    north: Tuple[float, float]  # tip of the north arrow
    scope: Tuple[float, float]  # start of the note that the numbers do not refer to the section
    quarter: Tuple[float, float]  # start of the name of the largest new quarter
    totals: Tuple[float, float]  # where the official totals come from
    sources: Tuple[float, float, float]  # baselines of the names of the travel survey, the building maps and the official totals


LAYOUTS = {
    kit.WIDE: _Layout(
        width=kit.WIDE,
        height=1368,
        cell=(6.7, 2.35),
        centre=776.0,
        maps=(1210.0, 978.0, 446.0, 214.0),
        margin=48.0,
        names=(1206.0, 974.0, 442.0, 210.0),
        steps=((1158.0, 1034.0), (926.0, 502.0), (394.0, 270.0)),
        survey=(1196.0, 352.0),
        network=neural_net.Place(776.0, (858.0, 768.0, 681.0, 618.0), (128.0, 200.0, 124.0), 0.29, (1188.0, 806.0)),
        about=(86.0, 696.0),
        trained=("Part of cleancensus, trained", "on {buildings} buildings"),
        answer=(726.0, 602.0),
        light=(0.0, 1050.0),
        rays=110,
        north=(1176.0, 1191.0),
        scope=(48.0, 1334.0),
        quarter=(834.0, 590.0),
        totals=(1190.0, 560.0),
        sources=(290.0, 714.0, 612.0),
    ),
    kit.PHONE: _Layout(
        width=kit.PHONE,
        height=2112,
        cell=(6.5, 2.5),
        centre=360.0,
        maps=(1924.0, 1490.0, 740.0, 296.0),
        margin=36.0,
        names=(1750.0, 1316.0, 566.0, 66.0),
        steps=((1694.0, 1534.0), (1260.0, 784.0), (510.0, 340.0)),
        survey=(634.0, 496.0),
        network=neural_net.Place(360.0, (1244.0, 1148.0, 1056.0, 988.0), (126.0, 200.0, 122.0), 0.29, (640.0, 1232.0)),
        about=(74.0, 968.0),
        trained=("Trained on", "{buildings}", "buildings"),
        answer=None,
        light=(376.0, 510.0),
        rays=45,
        north=(660.0, 2058.0),
        scope=(36.0, 2078.0),
        quarter=(424.0, 984.0),
        totals=(646.0, 858.0),
        sources=(434.0, 1300.0, 918.0),
    ),
}


def joined(census, annual, estimate) -> Dict[str, object]:
    """One row per cell with the residents of all four maps, from the tables of ``extract/``."""
    cells = np.unique(np.concatenate([census["cell"], annual["cell"], estimate["cell"]]))

    def column(table, name: str, missing: float = 0) -> np.ndarray:
        values = np.full(len(cells), missing, dtype=float)
        values[np.searchsorted(cells, table["cell"])] = table[name]
        return values

    published, runs, later = (json.loads(str(table["facts"])) for table in (census, annual, estimate))
    synthetic, private = runs["residents_2025"], later["private_residents"]
    if abs(synthetic / private - 1) > SAME_POPULATION:
        raise ValueError(
            f"annual.npz has {synthetic:,} residents in 2025 and estimate.npz {private:,}; both must come from the same estimate"
        )
    return {
        "cell": cells,
        "census_residents": column(census, "residents"),
        "published_adds_up": column(census, "published_adds_up", missing=-1),
        "later_residents": column(estimate, "residents"),
        "synthetic_before": column(annual, "before"),
        "synthetic_residents": column(annual, "after"),
        "first": estimate["first"],
        "second": estimate["second"],
        "facts": json.dumps(
            {
                **published,
                "synthetic_residents": synthetic,
                "later_residents": later["residents"],
                "private_residents": private,
                "network": later["network"],
            }
        ),
    }


class _Section:
    """The cells of the section, ordered from the back to the front, and their place on the screen."""

    def __init__(self, table, view: _Layout):
        east, north = table["cell"] // 100000 - WEST, table["cell"] % 100000 - SOUTH
        inside = (east >= 0) & (east < CELLS) & (north >= 0) & (north < CELLS)
        inside &= (table["census_residents"] > 0) | (table["later_residents"] > 0) | (table["synthetic_residents"] > 0)
        south = CELLS - 1 - north
        order = np.nonzero(inside)[0]
        order = order[np.lexsort((east[order], (east + south)[order]))]
        self.view = view
        self.u, self.v = east[order], south[order]  # columns to the east, rows to the south
        self.census, self.later = table["census_residents"][order], table["later_residents"][order]
        self.people, self.before = table["synthetic_residents"][order], table["synthetic_before"][order]
        self.adds_up = table["published_adds_up"][order]
        self.added = self.later - self.census
        self.new = self.added >= NEW
        self.x, self.y = self.at(self.u + 0.5, self.v + 0.5)

    def at(self, u, v) -> Tuple[np.ndarray, np.ndarray]:
        """Position relative to the middle of a map; ``u`` runs to the east and ``v`` to the south, in cells."""
        a, b = self.view.cell
        return (np.asarray(u) - v) * a, (np.asarray(u) + v - CELLS) * b

    def on(self, middle: float, chosen: np.ndarray) -> np.ndarray:
        """Position of the chosen cells on a map."""
        return np.c_[self.view.centre + self.x[chosen], middle + self.y[chosen]]

    def flat(self, middle: float, content: str) -> str:
        """Content in cell coordinates, laid flat on a map."""
        a, b = self.view.cell
        matrix = " ".join(kit.num(value, 2) for value in (a, b, -a, b, self.view.centre, middle - CELLS * b))
        return f'<g transform="matrix({matrix})" fill="none">{content}</g>'

    def tiles(self, chosen: np.ndarray) -> str:
        """Path of the chosen cells in cell coordinates; the stroke width TILE makes squares of the lines."""
        rim = (1 - TILE) / 2
        return "".join(f"M{kit.num(u + rim)} {v}.5h{kit.num(TILE)}" for u, v in zip(self.u[chosen], self.v[chosen]))


def _plate(section: _Section, middle: float, colour: str) -> str:
    """A glass plate with the borders of the square kilometers."""
    (a, b), centre, rim, thick = section.view.cell, section.view.centre, 1.2, 9
    wide, deep = (CELLS / 2 + rim) * 2 * a, (CELLS / 2 + rim) * 2 * b

    def corner(x: float, y: float) -> str:
        return f"{kit.num(centre + x)} {kit.num(middle + y)}"

    west, north, east, south = corner(-wide, 0), corner(0, -deep), corner(wide, 0), corner(0, deep)
    lines = "".join(f"M{k} 0V{CELLS}M0 {k}H{CELLS}" for k in range(0, CELLS + 1, CELLS_PER_KM))
    return (
        f'<path fill="{colour}" fill-opacity=".35" d="M{west}L{south}L{east}v{thick}L{corner(0, deep + thick)}'
        f'L{corner(-wide, thick)}z"/><path fill="{kit.PANEL}" fill-opacity=".86" stroke="{colour}" stroke-opacity=".6"'
        f' stroke-width="1.6" d="M{west}L{north}L{east}L{south}z"/>'
        + section.flat(middle, f'<path stroke="{colour}" stroke-opacity=".16" stroke-width=".16" d="{lines}"/>')
    )


def _published(section: _Section, middle: float) -> Tuple[str, str]:
    """Cells whose published household sizes add up are lit, the others shimmer."""
    css = f"@keyframes z{{from{{opacity:1}}to{{opacity:.4}}}}.z{{stroke:{kit.MUTED};stroke-opacity:.62}}" + "".join(
        f".z{i}{{animation:z {kit.num(1.1 + .17 * i, 2)}s ease-in-out {kit.num(-.7 * i, 1)}s infinite alternate}}"
        for i in range(SHIMMERS)
    )
    phase, known = (np.arange(len(section.u)) * 7919) % SHIMMERS, section.census > 0
    body = "".join(f'<path class="z z{i}" d="{section.tiles((section.adds_up == 0) & (phase == i))}"/>' for i in range(SHIMMERS))
    body += f'<path stroke="{kit.LINE}" d="{section.tiles((section.adds_up < 0) & known)}"/>'
    body += f'<path stroke="{kit.CENSUS}" d="{section.tiles(section.adds_up == 1)}"/>'
    return css, section.flat(middle, f'<g stroke-width="{kit.num(TILE)}">{body}</g>')


def _harmonized(section: _Section, middle: float) -> Tuple[str, str, str]:
    """All harmonized cells are lit; a line runs over the map and brightens them."""
    seconds = SCAN_S * SCAN_SHARE
    css = (
        f"@keyframes c{{0%{{opacity:1}}75%,to{{opacity:.72}}}}.c{{animation:c {kit.num(SCAN_S)}s ease-out infinite}}"
        f"@keyframes s{{0%{{transform:translateX(0);opacity:1}}{kit.num(100 * SCAN_SHARE)}%{{transform:translateX({CELLS}px);"
        f"opacity:1}}{kit.num(100 * SCAN_SHARE + 2)}%,to{{transform:translateX({CELLS}px);opacity:0}}}}"
        f".s{{animation:s {kit.num(SCAN_S)}s linear infinite}}"
        + "".join(f".o{i}{{stroke-opacity:{kit.num(value, 2)}}}" for i, value in enumerate(OPACITY))
    )
    shade, body = np.digitize(section.census, SHADES), ""
    for u in range(CELLS):
        row = "".join(
            f'<path class="o{i}" d="{section.tiles(chosen)}"/>'
            for i in range(len(OPACITY))
            if (chosen := (section.u == u) & (section.census > 0) & (shade == i)).any()
        )
        if row:
            body += f'<g class="c" style="animation-delay:{kit.num(seconds * (u + .5) / CELLS - SCAN_S, 2)}s">{row}</g>'
    defs = (
        f'<linearGradient id="trail" x2="1" y2="0"><stop stop-color="{kit.CENSUS}" stop-opacity="0"/><stop offset="1"'
        f' stop-color="{kit.CENSUS}" stop-opacity=".34"/></linearGradient><clipPath id="map"><path d="M0 0H{CELLS}V{CELLS}H0z"/>'
        "</clipPath>"
    )
    line = (
        f'<g clip-path="url(#map)"><g class="s motion"><path fill="url(#trail)" d="M-9 0H0V{CELLS}H-9z"/>'
        f'<path stroke="{kit.TEXT}" stroke-width=".32" d="M0 0V{CELLS}"/></g></g>'
    )
    return defs, css, section.flat(middle, f'<g stroke="{kit.CENSUS}" stroke-width="{kit.num(TILE)}">{body}</g>{line}')


def _year(section: _Section, middle: float) -> Tuple[str, str, str]:
    """The cells at the end of 2025. Each answer of the network runs over them, and cells that gained many residents stand out."""
    begin, loop = 5 * neural_net.TRAVEL_S, neural_net.LOOP_S
    css = (
        f"@keyframes y{{0%{{opacity:1}}55%,to{{opacity:.78}}}}.y{{animation:y {kit.num(loop)}s ease-out infinite both}}"
        "@keyframes n{0%,to{opacity:.55}20%{opacity:1}}"
        + f".n{{animation:n {kit.num(loop)}s ease-out infinite both}}"
    )
    shade = np.digitize(section.later, SHADES)
    ring = np.hypot(section.u - CELLS / 2 + 0.5, section.v - CELLS / 2 + 0.5)
    ring = np.minimum(RINGS * ring / (CELLS / 2 * 1.2), RINGS - 1).astype(int)
    body = ""
    for k in range(RINGS):
        tiles = "".join(
            f'<path class="o{i}" d="{section.tiles(chosen)}"/>'
            for i in range(len(OPACITY))
            if (chosen := (ring == k) & (section.later > 0) & ~section.new & (shade == i)).any()
        )
        if tiles:
            body += f'<g class="y" style="animation-delay:{kit.num(begin + .055 * k - loop, 2)}s">{tiles}</g>'
    flat = f'<g stroke="{kit.NETWORK}" stroke-width="{kit.num(TILE)}">{body}</g>'
    defs = (
        f'<linearGradient id="shaft" x1="0" y1="1" x2="0" y2="0"><stop stop-color="{neural_net.SPARK}" stop-opacity=".62"/>'
        f'<stop offset="1" stop-color="{kit.NETWORK}" stop-opacity="0"/></linearGradient>'
    )
    (a, b), pillars = section.view.cell, ""
    for (x, y), added in zip(section.on(middle, section.new), section.added[section.new]):
        tall, side, front = added * RESIDENT, a * TILE, b * TILE
        pillars += (
            f'<path class="n" fill="url(#shaft)" d="M{kit.num(x - side)} {kit.num(y)}l{kit.num(side)}'
            f' {kit.num(front)}l{kit.num(side)} {kit.num(-front)}V{kit.num(y - 74 - tall)}H{kit.num(x - side)}z"/><path'
            f' fill="{ADDED[1]}" d="M{kit.num(x - side)} {kit.num(y)}l{kit.num(side)}'
            f' {kit.num(front)}v{kit.num(-tall)}l{kit.num(-side)} {kit.num(-front)}z"/><path fill="{ADDED[2]}"'
            f' d="M{kit.num(x + side)} {kit.num(y)}l{kit.num(-side)} {kit.num(front)}v{kit.num(-tall)}l{kit.num(side)}'
            f' {kit.num(-front)}z"/><path fill="{ADDED[0]}" d="M{kit.num(x - side)} {kit.num(y - tall)}l{kit.num(side)}'
            f' {kit.num(front)}l{kit.num(side)} {kit.num(-front)}l{kit.num(-side)} {kit.num(-front)}z"/>'
        )
    return defs, css, section.flat(middle, flat) + pillars


def _columns(section: _Section, middle: float) -> Tuple[str, str]:
    """One column per cell, as high as the number of synthetic residents. Every diagonal grows from its own base line.

    The sides are vertical strokes in a sheared group and the tops are strokes in cell coordinates, which keeps the file small. In
    the cells that gained many residents, the part added since the census has the colour of the network.
    """
    view = section.view
    (a, b), slope = view.cell, view.cell[1] / view.cell[0]
    side, front = a * TILE, b * TILE
    css = (
        "@keyframes g{0%{transform:scaleY(.02);opacity:.25}9%{transform:scaleY(1.06)}11%{transform:none}10%,94%{opacity:1}"
        "94%{transform:none}to{transform:scaleY(.02);opacity:.25}}.g{animation:g "
        + kit.num(GROW_S)
        + "s cubic-bezier(.3,.7,.3,1) infinite both}"
        f".a,.b,.A,.B{{stroke-width:{kit.num(side, 2)}}}.d,.D{{stroke-width:{kit.num(TILE)}}}"
        + "".join(f".{name}{{stroke:{colour}}}" for name, colour in zip("dbaDBA", (*COLUMN, *ADDED)))
    )
    shear, flat = kit.num(slope, 3), " ".join(kit.num(value, 2) for value in (a, b, -a, b))

    def drawn(x, low, high, names: str) -> str:
        """Columns from the height ``low`` to the height ``high``."""
        right = "".join(
            f"M{kit.num(p + side / 2)} {kit.num(front + p * slope - q)}v{kit.num(q - h)}" for p, q, h in zip(x, low, high)
        )
        left = "".join(
            f"M{kit.num(p - side / 2)} {kit.num(front - p * slope - q)}v{kit.num(q - h)}" for p, q, h in zip(x, low, high)
        )
        top = "".join(
            f"M{kit.num((p / a - h / b - TILE) / 2, 2)} {kit.num((-h / b - p / a) / 2, 2)}h{kit.num(TILE)}"
            for p, h in zip(x, high)
        )
        return (
            f'<path class="{names[0]}" transform="matrix(1 -{shear} 0 1 0 0)" d="{right}"/>'
            f'<path class="{names[1]}" transform="matrix(1 {shear} 0 1 0 0)" d="{left}"/>'
            f'<path class="{names[2]}" transform="matrix({flat} 0 0)" d="{top}"/>'
        )

    marked = section.new & (section.people > section.before)
    body = []
    for k, base in enumerate(np.unique(section.y)):
        chosen = (section.y == base) & (section.people > 0)
        if not chosen.any():
            continue
        content = ""
        for late in (False, True):  # neighbours on a diagonal do not cover each other, so the order within it does not matter
            part = chosen & (marked == late)
            x, tall, old = section.x[part], section.people[part] * RESIDENT, section.before[part] * RESIDENT
            if part.any():
                content += drawn(x, 0 * tall, old if late else tall, "abd") + (drawn(x, old, tall, "ABD") if late else "")
        body.append(
            f'<g transform="translate({kit.num(view.centre)} {kit.num(middle + base, 2)})"><g class="g"'
            f' style="animation-delay:{kit.num(k * .028, 2)}s">{content}</g></g>'
        )
    return css, f'<g fill="none">{"".join(body)}</g>'


def _rays(
    section: _Section, low: float, high: float, name: str, colour: str, beside: float = 0, share: float = 1
) -> Tuple[str, str]:
    """Light that rises from the cells of one map to the same cells above, at least ``beside`` pixels away from the middle."""
    x = section.view.centre + section.x
    (first, last), rays = section.view.light, section.view.rays
    chosen = np.nonzero((section.census >= RAY_RESIDENTS) & (x >= first) & (x <= last) & (np.abs(section.x) >= beside))[0]
    chosen = chosen[np.linspace(0, len(chosen) - 1, min(int(rays * share), len(chosen))).astype(int)]
    defs = body = ""
    for k in range(STREAMS):
        path = "".join(
            f"M{kit.num(x[i])} {kit.num(low + section.y[i])}V{kit.num(high + section.y[i])}" for i in chosen[k::STREAMS]
        )
        defs += f'<path id="{name}{k}" d="{path}"/>'
        body += (
            f'<use href="#{name}{k}" stroke-opacity=".2" stroke-width="1.4"/>'
            f'<use href="#{name}{k}" class="r" stroke-dashoffset="{kit.num(-(k * 47) % 120)}"'
            f' style="animation-delay:{kit.num(-k * .67, 2)}s"/>'
        )
    return defs, f'<g fill="none" stroke="{colour}">{body}</g>'


def _households(section: _Section, middle: float) -> Tuple[str, str, str]:
    """Households of the travel survey on their way to a cell; size, cell and path are drawn, not data."""
    view, (from_x, from_y) = section.view, section.view.survey
    dots = {1: [(0, 0)], 2: [(-4, 1), (4, -1)], 3: [(-4, 3), (4, 3), (0, -4)], 4: [(-4, -4), (4, -4), (-4, 4), (4, 4)]}
    defs = "".join(
        f'<g id="p{n}">' + "".join(f'<circle cx="{x}" cy="{y}" r="3.4"/>' for x, y in points) + "</g>"
        for n, points in dots.items()
    )
    css = (
        "@keyframes"
        " f{0%{transform:translate(var(--a),var(--b));opacity:0}8%{opacity:1}58%{transform:translate(var(--c),var(--d))}"
        "92%{opacity:1}to{transform:translate(var(--c),var(--e));opacity:0}}.f{animation:f "
        + kit.num(FLOW_S)
        + "s ease-in-out infinite}"
    )
    x = view.centre + section.x
    chosen = np.nonzero((section.people >= RAY_RESIDENTS) & (x >= view.light[0]) & (x <= view.light[1]))[0]
    chosen = chosen[(np.arange(HOUSEHOLDS) * 7919) % len(chosen)]
    gap, body = view.maps[2] - middle, ""
    for k, i in enumerate(chosen):
        end, turn = middle + section.y[i], middle + section.y[i] + 0.52 * gap
        start_x, start_y = from_x + (k * 37) % 50 - 25, from_y + (k * 53) % 70 - 35
        still = (k + 0.5) / HOUSEHOLDS
        body += (
            f'<use href="#p{(k * 5) % 4 + 1}" class="f" transform="translate({kit.num(start_x + (x[i] - start_x) * still, 0)}'
            f' {kit.num(start_y + (turn - start_y) * still, 0)})" style="--a:{kit.num(start_x, 0)}px;--b:{kit.num(start_y, 0)}px;'
            f"--c:{kit.num(x[i], 0)}px;--d:{kit.num(turn, 0)}px;--e:{kit.num(end, 0)}px;"
            f'animation-delay:{kit.num(-FLOW_S * k / HOUSEHOLDS, 2)}s"/>'
        )
    return defs, css, f'<g fill="{COLUMN[0]}">{body}</g>'


def _totals(section: _Section, middle: float) -> Tuple[str, str, str]:
    """Official totals of the municipalities, as small bar charts on their way to the edge of the map."""
    (from_x, from_y), a = section.view.totals, section.view.cell[0]
    to_x, to_y = section.view.centre + (CELLS / 2 + 1.2) * 2 * a, middle + 5
    css = (
        "@keyframes t{0%{transform:translate(var(--a),var(--b));opacity:0}15%{opacity:1}"
        f"75%{{opacity:1}}to{{transform:translate({kit.num(to_x, 0)}px,{kit.num(to_y, 0)}px) scale(.3);opacity:0}}}}"
        f".t{{animation:t {kit.num(2 * neural_net.LOOP_S)}s ease-in infinite}}"
    )
    body = ""
    for k in range(TOTALS):
        x, y, still = from_x + (k * 23) % 60 - 30, from_y + (k * 17) % 34 - 17, (k + 0.5) / TOTALS
        body += (
            f'<use href="#bars" class="t" transform="translate({kit.num(x + (to_x - x) * still, 0)}'
            f' {kit.num(y + (to_y - y) * still, 0)})"'
            f' style="--a:{kit.num(x, 0)}px;--b:{kit.num(y, 0)}px;'
            f'animation-delay:{kit.num(-2 * neural_net.LOOP_S * k / TOTALS, 2)}s"/>'
        )
    return '<path id="bars" d="M-9 7v-7h5v7zM-2 7v-15h5v15zM5 7v-11h5v11z"/>', css, f'<g fill="{kit.TEXT}">{body}</g>'


def _quarter(section: _Section, middle: float) -> str:
    """Name of the largest new quarter with a line to its columns."""
    (x, y), spot = section.view.quarter, section.on(middle, section.new)[np.argmax(section.added[section.new])]
    line = f"M{kit.num(x - 8)} {kit.num(y - 9)}H{kit.num(x - 18)}L{kit.num(spot[0] + 9)} {kit.num(spot[1] - 3)}"
    return f'<path fill="none" stroke="{neural_net.SPARK}" stroke-width="2" d="{line}"/>' + "".join(
        kit.text(words, x, y + 32 * n, 27, neural_net.SPARK) for n, words in enumerate(QUARTER)
    )


def _scale_and_north(section: _Section, middle: float) -> str:
    """Length of the section along the front edge of the lowest map, and the direction to the north."""
    (a, b), centre, km = section.view.cell, section.view.centre, CELLS // CELLS_PER_KM
    x0, y0, x1, y1 = centre + 6, middle + CELLS * b + 27, centre + CELLS * a + 6, middle + 27
    name_x, name_y = (x0 + x1) / 2 + 16, (y0 + y1) / 2 + 28
    tip_x, tip_y = section.view.north
    return (
        f'<path fill="none" stroke="{kit.TEXT}" stroke-width="2.5" d="M{kit.num(x0)} {kit.num(y0 - 9)}v9'
        f'L{kit.num(x1)} {kit.num(y1)}v-9"/>'
        + kit.text(f"{km} km", name_x, name_y, kit.SMALL)
        + f'<path fill="none" stroke="{kit.TEXT}" stroke-width="2.5" stroke-linecap="round" d="M{kit.num(tip_x - 6 * a)}'
        f' {kit.num(tip_y + 6 * b)}L{kit.num(tip_x)} {kit.num(tip_y)}m-14 -1l14 1l-7 12"/>'
        + kit.text("N", tip_x + 10, tip_y + 2, kit.SMALL)
    )


def _step(x: float, tail: float, head: float, colour: str, tool: str) -> str:
    """An arrow from one map to the next with the name of the program."""
    return (
        f'<path fill="none" stroke="{colour}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"'
        f' d="M{kit.num(x + 9)} {kit.num(tail)}V{kit.num(head)}m-9 11l9 -11l9 11"/>'
        + (kit.text(tool, x + 38, (tail + head) / 2 + 11, 34, kit.TEXT, 500) if tool else "")
    )


def population_basis(table, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """From the census to the synthetic population at the end of 2025, for a section of 5 km x 5 km in Braunschweig."""
    view, facts = LAYOUTS[width], json.loads(str(table["facts"]))
    section, net = _Section(table, view), facts["network"]
    low, mid, later, high = view.maps
    published_css, published = _published(section, low)
    harmonized_defs, harmonized_css, harmonized = _harmonized(section, mid)
    year_defs, year_css, year = _year(section, later)
    column_css, columns = _columns(section, high)
    wide = 1.08 * max(view.network.radii)
    lower_defs, lower_rays = _rays(section, low, mid, "l", kit.CENSUS)
    side_defs, side_rays = _rays(section, mid, later, "m", "url(#learn)", beside=wide, share=0.26)
    upper_defs, upper_rays = _rays(section, later, high, "u", "url(#up)")
    household_defs, household_css, households = _households(section, high)
    below = (section.census >= RAY_RESIDENTS) & (section.y < 0) & (view.centre + section.x >= view.light[0])
    above = np.r_[np.nonzero(section.new)[0], np.nonzero(section.later >= 2 * RAY_RESIDENTS)[0][::9]]
    net_defs, net_css, network = neural_net.network(table, view.network, section.on(mid, below), section.on(later, above))
    house_defs, house_css, houses = neural_net.houses(view.network)
    total_defs, total_css, totals = _totals(section, later)
    pitch = (low - mid) / 2
    css = (
        published_css
        + harmonized_css
        + year_css
        + column_css
        + household_css
        + net_css
        + house_css
        + total_css
        + f"@keyframes r{{0%{{stroke-dashoffset:0}}to{{stroke-dashoffset:{kit.num(-pitch)}}}}}"
        f".r{{stroke-width:3;stroke-linecap:round;stroke-dasharray:9 {kit.num(pitch - 9)};animation:r 3.35s linear infinite}}"
    )

    def fade(name: str, start: float, end: float, first: str, last: str) -> str:
        return (
            f'<linearGradient id="{name}" gradientUnits="userSpaceOnUse" x1="0" y1="{kit.num(start)}" x2="0"'
            f' y2="{kit.num(end)}"><stop stop-color="{first}"/><stop offset="1" stop-color="{last}"/></linearGradient>'
        )

    defs = (
        fade("up", later, high, kit.NETWORK, kit.HOME)
        + fade("learn", mid, view.network.heights[0], kit.CENSUS, kit.NETWORK)
        + '<radialGradient id="glow"><stop stop-color="#26336b" stop-opacity=".8"/>'
        f'<stop offset="1" stop-color="{kit.BACKGROUND}" stop-opacity="0"/></radialGradient>'
        + harmonized_defs
        + year_defs
        + lower_defs
        + side_defs
        + upper_defs
        + household_defs
        + net_defs
        + house_defs
        + total_defs
    )
    body = [
        (
            f'<ellipse cx="{kit.num(view.centre)}" cy="{kit.num((low + high) / 2)}" rx="{kit.num(view.width * .5)}"'
            f' ry="{kit.num(view.height * .52)}" fill="url(#glow)"/>'
        ),
        _plate(section, low, kit.MUTED),
        published,
        lower_rays,
        _plate(section, mid, kit.CENSUS),
        harmonized,
        side_rays,
        network,
        houses,
        _plate(section, later, kit.NETWORK),
        year,
        _quarter(section, later),
        totals,
        upper_rays,
        households,
        _plate(section, high, kit.HOME),
        columns,
        _scale_and_north(section, low),
    ]
    counted, residents, x = facts["cells_with_published_households"], facts["synthetic_residents"], view.margin
    published_share, harmonized_share = (
        facts[f"cells_whose_{kind}_sizes_add_up"] / counted for kind in ("published", "harmonized")
    )
    texts = (
        ("Census 2022", f"{100 * published_share:.0f} % of cells consistent"),
        ("Harmonized census", f"{100 * harmonized_share:.0f} % of cells consistent"),
        ("Estimate for 2025", f"{facts['later_residents']:,} residents"),
        ("Synthetic population", f"{residents:,} in private households"),
    )
    for y, (name, note) in zip(view.names, texts):
        body.append(kit.text(name, x, y, 36, kit.TEXT, 500) + kit.text(note, x, y + 36, 27, kit.MUTED))
    for (tail, head), colour, tool in zip(view.steps, (kit.CENSUS, kit.NETWORK, kit.HOME), ("cleancensus", "", "PopulationSim")):
        body.append(_step(x, tail, head, colour, tool))
    (about_x, about_y), buildings = view.about, f"{net['trained_on_buildings'] / 1e6:.1f} million"
    body.append(kit.text("Neural network", about_x, about_y, 34, kit.TEXT, 500))
    notes = [(line.format(buildings=buildings), about_x, about_y + 38 + 34 * n, "start") for n, line in enumerate(view.trained)]
    if view.answer:
        notes += [(line, view.answer[0], view.answer[1] + 32 * n, "end") for n, line in enumerate(("Residents", "per building"))]
    for source, y in zip(("Travel survey", "Building maps/2023 and 2026", "Official totals"), view.sources):
        notes += [(line, view.width - x, y + 34 * n, "end") for n, line in enumerate(source.split("/"))]
    body += [kit.text(line, at, y, 27, kit.MUTED, anchor=anchor) for line, at, y, anchor in notes]
    body.append(kit.text("Numbers: whole region", *view.scope, 27, kit.MUTED))
    description = (
        "Four maps of Braunschweig above each other. At the bottom, the published census cells of 100 m, most of which are"
        " inconsistent; above them the cells harmonized with cleancensus; then the residents at the end of 2025, for which a"
        " neural network reads the buildings on two maps, with new quarters as bright columns; at the top, the residents of the"
        " synthetic population as columns, which PopulationSim generates from the cells and the households of a travel survey."
        " The numbers refer to the whole region."
    )
    return kit.document(view.width, view.height, "From the census to the synthetic population", description, css, body, defs), {
        "synthetic_residents": residents,
        "residents_at_the_end_of_2025": facts["later_residents"],
        "of_them_in_private_households": facts["private_residents"],
        "cells_with_published_households": counted,
        "share_of_published_cells_with_consistent_household_sizes": round(published_share, 4),
        "share_of_harmonized_cells_with_consistent_household_sizes": round(harmonized_share, 4),
        "neurons": net["layers"],
        "buildings_the_network_was_trained_on": net["trained_on_buildings"],
        "cells_drawn": len(section.u),
        "cells_that_gain": int(section.new.sum()),
        "residents_gained": round(float(section.added[section.new].sum())),
        "synthetic_residents_drawn": int(section.people.sum()),
    }
