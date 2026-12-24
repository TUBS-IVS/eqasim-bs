"""The basis of the synthetic population as a stack of maps: published census, harmonized census, synthetic residents."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import svgkit as kit

WEST, SOUTH, CELLS = 43540, 32370, 50  # lower left cell of the section (EPSG:3035, divided by 100 m) and cells per side
CELLS_PER_KM = 10
TILE = 0.8  # side of a drawn cell as a share of the cell
SHADES = (30, 75, 130, 190)  # residents per cell: limits of the five shades of the harmonized cells
OPACITY = (0.34, 0.5, 0.66, 0.82, 1.0)
SHIMMERS = 6  # groups of published cells that shimmer together
COLUMN = ("#ffd596", kit.HOME, "#a8651a")  # top, left and right side of a column
STREAMS = 5  # groups of lines between two maps that move together
RAY_RESIDENTS = 60  # a line starts in a cell with at least this many residents
HOUSEHOLDS = 34  # moving households of the travel survey
RESIDENT = 0.24  # height of one resident in a column
GROW_S, SCAN_S, FLOW_S = 16.0, 8.0, 7.0  # loops of the columns, of the line over the harmonized cells and of the households
SCAN_SHARE = 0.6  # share of its loop in which the line crosses the map


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    cell: Tuple[float, float]  # half width and half height of a cell on the screen
    centre: float
    maps: Tuple[float, float, float]  # middle of the published, the harmonized and the synthetic map
    margin: float
    names: Tuple[float, float, float]  # baselines of the names of the three maps
    steps: Tuple[Tuple[float, float], Tuple[float, float]]  # tail and head of the arrows between them
    survey: Tuple[float, float]  # where the households of the travel survey come from
    light: Tuple[float, float]  # horizontal range between the maps that is free of text
    rays: int  # lines between two maps
    north: Tuple[float, float]  # tip of the north arrow
    scope: Tuple[float, float]  # start of the note that the numbers do not refer to the section


LAYOUTS = {
    kit.WIDE: _Layout(
        width=kit.WIDE,
        height=878,
        cell=(6.7, 2.35),
        centre=776.0,
        maps=(718.0, 468.0, 218.0),
        margin=48.0,
        names=(714.0, 464.0, 214.0),
        steps=((664.0, 530.0), (414.0, 280.0)),
        survey=(1196.0, 370.0),
        light=(0.0, 1050.0),
        rays=110,
        north=(1176.0, 699.0),
        scope=(48.0, 842.0),
    ),
    kit.PHONE: _Layout(
        width=kit.PHONE,
        height=1384,
        cell=(6.5, 2.5),
        centre=360.0,
        maps=(1196.0, 746.0, 296.0),
        margin=36.0,
        names=(1022.0, 572.0, 66.0),
        steps=((966.0, 790.0), (516.0, 340.0)),
        survey=(634.0, 500.0),
        light=(376.0, 510.0),
        rays=45,
        north=(660.0, 1330.0),
        scope=(36.0, 1350.0),
    ),
}


class _Section:
    """The cells of the section, ordered from the back to the front, and their place on the screen."""

    def __init__(self, table, view: _Layout):
        east, north = table["cell"] // 100000 - WEST, table["cell"] % 100000 - SOUTH
        inside = (east >= 0) & (east < CELLS) & (north >= 0) & (north < CELLS)
        inside &= (table["census_residents"] > 0) | (table["synthetic_residents"] > 0)
        south = CELLS - 1 - north
        order = np.nonzero(inside)[0]
        order = order[np.lexsort((east[order], (east + south)[order]))]
        self.view = view
        self.u, self.v = east[order], south[order]  # columns to the east, rows to the south
        self.census = table["census_residents"][order]
        self.people = table["synthetic_residents"][order]
        self.adds_up = table["published_adds_up"][order]
        self.x, self.y = self.at(self.u + 0.5, self.v + 0.5)

    def at(self, u, v) -> Tuple[np.ndarray, np.ndarray]:
        """Position relative to the middle of a map; ``u`` runs to the east and ``v`` to the south, in cells."""
        a, b = self.view.cell
        return (np.asarray(u) - v) * a, (np.asarray(u) + v - CELLS) * b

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
    phase = (np.arange(len(section.u)) * 7919) % SHIMMERS
    body = "".join(
        f'<path class="z z{i}" d="{section.tiles((section.adds_up == 0) & (phase == i))}"/>' for i in range(SHIMMERS)
    )
    body += f'<path stroke="{kit.LINE}" d="{section.tiles(section.adds_up < 0)}"/>'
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


def _columns(section: _Section, middle: float) -> Tuple[str, str]:
    """One column per cell, as high as the number of synthetic residents. Every diagonal grows from its own base line.

    The sides are vertical strokes in a sheared group and the tops are strokes in cell coordinates, which keeps the file small.
    """
    view = section.view
    (a, b), slope = view.cell, view.cell[1] / view.cell[0]
    side, front = a * TILE, b * TILE
    css = (
        "@keyframes g{0%{transform:scaleY(.02);opacity:.25}9%{transform:scaleY(1.06)}11%{transform:none}10%,94%{opacity:1}"
        "94%{transform:none}to{transform:scaleY(.02);opacity:.25}}.g{animation:g "
        + kit.num(GROW_S) + "s cubic-bezier(.3,.7,.3,1) infinite both}"
        f".a{{stroke:{COLUMN[2]}}}.b{{stroke:{COLUMN[1]}}}.a,.b{{stroke-width:{kit.num(side, 2)}}}"
        f".d{{stroke:{COLUMN[0]};stroke-width:{kit.num(TILE)}}}"
    )
    shear = kit.num(slope, 3)
    flat = " ".join(kit.num(value, 2) for value in (a, b, -a, b))
    body = []
    for k, base in enumerate(np.unique(section.y)):
        chosen = (section.y == base) & (section.people > 0)
        if not chosen.any():
            continue
        x, tall = section.x[chosen], section.people[chosen] * RESIDENT
        right = "".join(f"M{kit.num(p + side / 2)} {kit.num(front + p * slope)}v{kit.num(-h)}" for p, h in zip(x, tall))
        left = "".join(f"M{kit.num(p - side / 2)} {kit.num(front - p * slope)}v{kit.num(-h)}" for p, h in zip(x, tall))
        top = "".join(
            f"M{kit.num((p / a - h / b - TILE) / 2, 2)} {kit.num((-h / b - p / a) / 2, 2)}h{kit.num(TILE)}" for p, h in zip(x, tall)
        )
        body.append(
            f'<g transform="translate({kit.num(view.centre)} {kit.num(middle + base, 2)})"><g class="g"'
            f' style="animation-delay:{kit.num(k * .028, 2)}s"><path class="a" transform="matrix(1 -{shear} 0 1 0 0)" d="{right}"/>'
            f'<path class="b" transform="matrix(1 {shear} 0 1 0 0)" d="{left}"/>'
            f'<path class="d" transform="matrix({flat} 0 0)" d="{top}"/></g></g>'
        )
    return css, f'<g fill="none">{"".join(body)}</g>'


def _rays(section: _Section, low: float, high: float, name: str, colour: str) -> Tuple[str, str]:
    """Light that rises from the cells of one map to the same cells of the map above."""
    x = section.view.centre + section.x
    (first, last), rays = section.view.light, section.view.rays
    chosen = np.nonzero((section.census >= RAY_RESIDENTS) & (x >= first) & (x <= last))[0]
    chosen = chosen[np.linspace(0, len(chosen) - 1, min(rays, len(chosen))).astype(int)]
    defs = body = ""
    for k in range(STREAMS):
        path = "".join(f"M{kit.num(x[i])} {kit.num(low + section.y[i])}V{kit.num(high + section.y[i])}" for i in chosen[k::STREAMS])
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
        f'<g id="p{n}">' + "".join(f'<circle cx="{x}" cy="{y}" r="3.4"/>' for x, y in points) + "</g>" for n, points in dots.items()
    )
    css = (
        "@keyframes f{0%{transform:translate(var(--a),var(--b));opacity:0}8%{opacity:1}58%{transform:translate(var(--c),var(--d))}"
        "92%{opacity:1}to{transform:translate(var(--c),var(--e));opacity:0}}.f{animation:f "
        + kit.num(FLOW_S) + "s ease-in-out infinite}"
    )
    x = view.centre + section.x
    chosen = np.nonzero((section.people >= RAY_RESIDENTS) & (x >= view.light[0]) & (x <= view.light[1]))[0]
    chosen = chosen[(np.arange(HOUSEHOLDS) * 7919) % len(chosen)]
    gap, body = view.maps[1] - middle, ""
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
        + kit.text(tool, x + 38, (tail + head) / 2 + 11, 34, kit.TEXT, 500)
    )


def population_basis(table, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """From the census to the synthetic population, for a section of 5 km x 5 km in the center of Braunschweig."""
    view, facts = LAYOUTS[width], json.loads(str(table["facts"]))
    section = _Section(table, view)
    low, mid, high = view.maps
    published_css, published = _published(section, low)
    harmonized_defs, harmonized_css, harmonized = _harmonized(section, mid)
    column_css, columns = _columns(section, high)
    lower_defs, lower_rays = _rays(section, low, mid, "l", kit.CENSUS)
    upper_defs, upper_rays = _rays(section, mid, high, "u", "url(#up)")
    household_defs, household_css, households = _households(section, high)
    pitch = (low - mid) / 2
    css = (
        published_css + harmonized_css + column_css + household_css
        + f"@keyframes r{{0%{{stroke-dashoffset:0}}to{{stroke-dashoffset:{kit.num(-pitch)}}}}}"
        f".r{{stroke-width:3;stroke-linecap:round;stroke-dasharray:9 {kit.num(pitch - 9)};animation:r 3.35s linear infinite}}"
    )
    defs = (
        f'<linearGradient id="up" gradientUnits="userSpaceOnUse" x1="0" y1="{kit.num(mid)}" x2="0" y2="{kit.num(high)}"><stop'
        f' stop-color="{kit.CENSUS}"/><stop offset="1" stop-color="{kit.HOME}"/></linearGradient>'
        '<radialGradient id="glow"><stop stop-color="#26336b" stop-opacity=".8"/>'
        f'<stop offset="1" stop-color="{kit.BACKGROUND}" stop-opacity="0"/></radialGradient>'
        + harmonized_defs + lower_defs + upper_defs + household_defs
    )
    body = [
        f'<ellipse cx="{kit.num(view.centre)}" cy="{kit.num(mid)}" rx="{kit.num(view.width * .5)}"'
        f' ry="{kit.num(view.height * .52)}" fill="url(#glow)"/>',
        _plate(section, low, kit.MUTED), published, lower_rays,
        _plate(section, mid, kit.CENSUS), harmonized, upper_rays, households,
        _plate(section, high, kit.HOME), columns,
        _scale_and_north(section, low),
    ]
    counted, residents, x = facts["cells_with_published_households"], facts["synthetic_residents"], view.margin
    published_share, harmonized_share = (facts[f"cells_whose_{kind}_sizes_add_up"] / counted for kind in ("published", "prepared"))
    texts = (
        ("Census 2022", f"{100 * published_share:.0f} % of cells consistent"),
        ("Harmonized census", f"{100 * harmonized_share:.0f} % of cells consistent"),
        ("Synthetic population", f"{residents:,} residents"),
    )
    for y, (name, note) in zip(view.names, texts):
        body.append(kit.text(name, x, y, 36, kit.TEXT, 500) + kit.text(note, x, y + 36, 27, kit.MUTED))
    for (tail, head), colour, tool in zip(view.steps, (kit.CENSUS, kit.HOME), ("cleancensus", "PopulationSim")):
        body.append(_step(x, tail, head, colour, tool))
    body.append(kit.text("Travel survey", view.width - x, view.survey[1] - 62, 27, kit.MUTED, anchor="end"))
    body.append(kit.text("Numbers: whole region", *view.scope, 27, kit.MUTED))
    description = (
        "Three maps of the center of Braunschweig above each other. At the bottom, the published census cells of 100 m, most of"
        " which are inconsistent; in the middle, the cells harmonized with cleancensus; at the top, the residents of the synthetic"
        " population as columns, which PopulationSim generates from the cells and the households of a travel survey. The numbers"
        " refer to the whole region."
    )
    return kit.document(view.width, view.height, "Census and population synthesis", description, css, body, defs), {
        "synthetic_residents": residents,
        "cells_with_published_households": counted,
        "share_of_published_cells_with_consistent_household_sizes": round(published_share, 4),
        "share_of_harmonized_cells_with_consistent_household_sizes": round(harmonized_share, 4),
        "cells_drawn": len(section.u),
        "synthetic_residents_drawn": int(section.people.sum()),
    }
