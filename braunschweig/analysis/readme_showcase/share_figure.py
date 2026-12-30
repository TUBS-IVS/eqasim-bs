"""How the share of battery-electric cars of a municipality arises, as a stack of maps.

The lower three maps show the registered cars that the model uses: per district, per municipality and per cell of a 5 km grid.
The upper map shows the synthetic household cars per municipality. All maps show the same section of 50 km x 50 km.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from braunschweig.analysis.readme_showcase import relief, svgkit as kit
from braunschweig.analysis.readme_showcase.map_figures import DISTRICTS
from braunschweig.data.kba import fleet_tables
from braunschweig.synthesis.vehicles.fleet_sampling_de import normalize_gemeinde_name

WEST, SOUTH, SIDE, CELL = 4335, 3215, 50, 5  # lower left corner of the section, its side and the grid cells [km], EPSG:3035
EXAMPLE = "03158006"  # Cremlingen: in the center of the section, with a share clearly above the one of its district
EMPTY = "-"  # name of the areas without a value
LETTERS = "klmn"  # names of the maps in the file, from the lowest to the highest
SMALLEST_KM2 = 0.2  # a smaller part of a municipality at the border of the section is not drawn
NAMES = {  # places of the names of the districts [km from the north-western corner of the section]
    "03101": (20.6, 20.2), "03103": (38.7, 8.2), "03151": (26.2, 4.6), "03154": (45.2, 21.7),
    "03157": (8.1, 24.9), "03158": (29.2, 38.6),
}
BESIDE = ("03102", (34.5, 67.2), (6.9, 39.6))  # Salzgitter is too narrow for its name: place of the name, end of its line
PIXELS = 1150  # height of a block with a share of 1; the cells have half of it, since their shares are about twice as high
LOOP_S = 14.0
BEGIN, OWN = (1, 15, 35, 55), (1, 23, 43, 55)  # % of the loop: the blocks of a map rise, and they move to their own shares
STREAMS = 4  # groups of rays that move together
SMALLEST_PX = 0.35  # a narrower piece is not drawn
WAVE_S = 0.6  # the blocks in the east start this much later than those in the west
REGISTER = ("#17423d", "#2f8a6d", "#a9efcd")  # colours of a low, a middle and a high share
MODEL = ("#1d7038", kit.EDUCATION, "#e4ffdc")


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    km: Tuple[float, float]  # half width and half depth of a square kilometer on the screen
    centre: float
    maps: Tuple[float, float, float, float]  # middle of the maps, from the lowest to the highest
    margin: float
    names: float  # baseline of the name of a map, relative to its middle
    steps: Tuple[float, float]  # tail and head of an arrow, relative to the middle of the lower and of the upper map
    values: float  # left end of the values of the example
    north: Tuple[float, float]  # tip of the north arrow
    light: Tuple[Tuple[float, float], ...]  # horizontal ranges between the maps that are free of text
    words: float  # baseline of the calculation, relative to the tail of its arrow


LAYOUTS = {
    kit.WIDE: _Layout(
        width=kit.WIDE,
        height=1064,
        km=(6.3, 1.95),
        centre=704.0,
        maps=(920.0, 680.0, 440.0, 200.0),
        margin=48.0,
        names=-4.0,
        steps=(-54.0, 66.0),
        values=1062.0,
        north=(1130.0, 1016.0),
        light=((410.0, 1040.0),),
        words=-50.0,
    ),
    kit.PHONE: _Layout(
        width=kit.PHONE,
        height=1700,
        km=(6.4, 2.0),
        centre=360.0,
        maps=(1500.0, 1110.0, 720.0, 330.0),
        margin=36.0,
        names=-196.0,
        steps=(-236.0, 44.0),
        values=478.0,
        north=(660.0, 1640.0),
        light=((384.0, 440.0), (656.0, 700.0)),
        words=-18.0,
    ),
}


@dataclass
class _Map:
    """One map of the stack. The values are shares; a block rises to the first one and then moves to the second one."""

    areas: Dict[str, Polygon]
    values: Dict[str, Tuple[float, float]]
    pixels: float
    colours: Tuple[str, str, str]
    limits: Tuple[float, float]  # shares with the first and the last colour
    marked: Tuple[str, ...]


def _municipalities(table) -> Tuple[Dict[str, str], Dict[str, Polygon]]:
    """Names and areas of the municipalities inside the section, in km from its north-western corner."""
    xy = table["xy"] / 1000
    xy = np.c_[xy[:, 0] - WEST, SOUTH + SIDE - xy[:, 1]]
    rings = [Polygon(xy[a:b]) for a, b in zip(table["start"], table["start"][1:])]
    places, section = json.loads(str(table["facts"]))["places"], box(0, 0, SIDE, SIDE)
    parts: Dict[str, List[Polygon]] = {}
    for i, ring in enumerate(rings):
        inside = [other for k, other in enumerate(rings) if k != i and ring.contains(other.representative_point())]
        visible = ring.difference(unary_union(inside)).intersection(section)
        large = [part for part in getattr(visible, "geoms", [visible]) if part.area >= SMALLEST_KM2]
        place = places[table["row"][i]]
        if large:
            parts.setdefault(place["ags"] if place["municipality"] else EMPTY, []).extend(large)
    areas = {key: unary_union(shapes) for key, shapes in parts.items()}
    areas[EMPTY] = box(0, 0, SIDE, SIDE).difference(unary_union([area for key, area in areas.items() if key != EMPTY]))
    return {place["ags"]: place["name"] for place in places if place["ags"] in areas}, areas


def _registered(root: str, names: Dict[str, str]):
    """Share of battery-electric cars per district and municipality (private cars) and of electric cars per cell (all cars)."""
    data_path = os.path.join(root, "eqasim-data", "data")
    table = fleet_tables.load_kreis_fuel(data_path, household=True, holder="private")
    district = {key: float(share) for key, share in zip(table.kreis_ags5, table.bev_share) if key in DISTRICTS}
    table = fleet_tables.load_gemeinde_private_bev(data_path)
    listed = dict(zip(table.kreis_ags5 + table.gemeinde.map(normalize_gemeinde_name), table.private_bev_share))
    municipality = {ags: float(listed[ags[:5] + normalize_gemeinde_name(name)]) for ags, name in names.items()}
    unknown = [ags for ags, share in municipality.items() if np.isnan(share)]
    municipality.update({ags: district[ags[:5]] for ags in unknown})  # as in the model
    table, cell = fleet_tables.load_ev_grid(data_path), {}
    corner = table.cell_id.str.extract(r"N(\d+)E(\d+)$").astype(int).to_numpy()
    for (north, east), share in zip(corner, table.ev_share):
        x, y = east - WEST, SOUTH + SIDE - CELL - north
        if 0 <= x < SIDE and 0 <= y < SIDE:
            cell[f"{x}/{y}"] = float(share)
    if len(cell) != (SIDE // CELL) ** 2 or np.isnan(list(cell.values())).any():
        raise ValueError("The grid has cells without a share in the section of the figure")
    return district, municipality, cell, unknown


def _factors(table, cell: Dict[str, float]) -> List[float]:
    """Share of every cell of the example over the mean of its homes, the way the model forms its factor."""
    row = [place["ags"] for place in json.loads(str(table["facts"]))["places"]].index(EXAMPLE)
    homes = table["households"][table["households"][:, 0] == row]
    shares = [cell[f"{east // 1000 - WEST}/{SOUTH + SIDE - CELL - north // 1000}"] for _, east, north, _ in homes]
    return [share / np.average(shares, weights=homes[:, 3]) for share in shares]


def _maps(table, fleet, root: str) -> Tuple[List[_Map], Dict[str, object]]:
    names, areas = _municipalities(table)
    district, municipality, cell, unknown = _registered(root, names)
    cars = {str(place["ags"]): place for place in json.loads(str(fleet["facts"]))["gem"]}
    model = {ags: cars[ags]["bev"] / cars[ags]["cars"] for ags in names}
    whole = {key: unary_union([area for ags, area in areas.items() if ags[:5] == key]) for key in DISTRICTS}
    whole = {**{key: area for key, area in whole.items() if not area.is_empty}, EMPTY: areas[EMPTY]}
    # the model does not use the grid for homes in Braunschweig and Wolfsburg (ADR-0304)
    without_grid = [ags for ags in names if ags[:5] in fleet_tables.COMPANY_FLEET_CITIES]
    others = unary_union([areas[ags] for ags in names if ags not in without_grid and ags != EXAMPLE])
    squares = {key: box(*(int(v) for v in key.split("/")), *(int(v) + CELL for v in key.split("/"))) for key in cell}
    grid = {key: square.intersection(others) for key, square in squares.items()}
    parts = {f"{key}!": square.intersection(areas[EXAMPLE]) for key, square in squares.items()}
    grid.update(parts)
    grid = {key: area for key, area in grid.items() if area.area > 0.05}
    grid[EMPTY] = box(0, 0, SIDE, SIDE).difference(unary_union(list(grid.values())))
    level = float(np.mean([cell[key.rstrip("!")] for key in grid if key != EMPTY]))
    factors = _factors(table, cell)
    limits = (0.015, 0.05)
    maps = [
        _Map(whole, {k: (district[k], district[k]) for k in whole if k != EMPTY}, PIXELS, REGISTER, limits, (EXAMPLE[:5],)),
        _Map(areas, {k: (district[k[:5]], municipality[k]) for k in names}, PIXELS, REGISTER, limits, (EXAMPLE,)),
        _Map(grid, {k: (level, cell[k.rstrip("!")]) for k in grid if k != EMPTY}, PIXELS / 2, REGISTER, (0.03, 0.10),
             tuple(k for k in grid if k.endswith("!"))),
        _Map(areas, {k: (model[k], model[k]) for k in names}, PIXELS, MODEL, (0.015, 0.06), (EXAMPLE,)),
    ]
    facts = {
        "example": names[EXAMPLE],
        "district": DISTRICTS[EXAMPLE[:5]],
        "registered_share_of_the_district": round(district[EXAMPLE[:5]], 4),
        "registered_share_of_the_municipality": round(municipality[EXAMPLE], 4),
        "factors_of_its_cells": [round(min(factors), 3), round(max(factors), 3)],
        "share_of_the_household_cars": round(model[EXAMPLE], 4),
        "municipalities_with_the_share_of_their_district": sorted(names[ags] for ags in unknown),
    }
    return maps, facts


def _content(view: _Layout, maps: List[_Map], n: int) -> Tuple[str, str, str, Tuple[float, float]]:
    """Definitions, style and blocks of a map, and the right end of the marked blocks relative to the middle of the map.

    Maps of the same areas share their shapes. Thus, the walls have to be long enough for the tallest block of all these maps.
    """
    content, name = maps[n], LETTERS[n]
    alike = [i for i, other in enumerate(maps) if other.areas is content.areas]
    pieces = [p for p in relief.pieces(content.areas, *view.km, SIDE) if p.back[-1, 0] - p.back[0, 0] >= SMALLEST_PX]
    tallest = max(maps[i].pixels * max(pair) for i in alike for pair in maps[i].values.values())
    css, number = "", {area: i for i, area in enumerate(content.values)}
    lowest, highest = content.limits
    for area, shares in content.values.items():
        first, last = (kit.num(-share * content.pixels) for share in shares)
        top = relief.colour(content.colours, (shares[1] - lowest) / (highest - lowest))
        spot = content.areas[area].centroid
        delay = WAVE_S * (spot.x - spot.y + SIDE) / (2 * SIDE)
        css += (
            f".{name}{number[area]}{{--a:{first}px;--b:{last}px;--t:{top};--w:{relief.colour((kit.BACKGROUND, top), .62)};"
            f"animation-delay:{kit.num(delay, 2)}s}}"
        )
    defs, body, end = "", "", (-1e9, 0.0)
    thin = ' stroke-width="1.7"' if len(content.marked) > 1 else ""
    for i, piece in enumerate(pieces):
        if piece.area == EMPTY:
            floor = kit.polyline(np.concatenate([piece.back, piece.front[::-1]]), True)
            body += f'<path fill="{kit.PANEL}" d="{floor}"/>'
            continue
        if n == alike[0]:
            defs += f'<g id="{name}{i}">{relief.faces(piece, tallest)}</g>'
        block, style = f'<use href="#{LETTERS[alike[0]]}{i}"', f'class="{name} {name}{number[piece.area]}"'
        if piece.area in content.marked:
            body += f'<g {style}>{block}/><path class="x"{thin} d="{relief.outline(piece)}"/></g>'
            x, y = piece.back[-1]
            end = max(end, (float(x), float(y - content.values[piece.area][1] * content.pixels)))
        else:
            body += f"{block} {style}/>"
    return defs, css, body, end


def _plate(view: _Layout, middle: float, colour: str) -> str:
    """The glass plate below a map."""
    (a, b), rim, thick = view.km, 0.9, 8
    wide, deep, x = (SIDE + 2 * rim) * a, (SIDE + 2 * rim) * b, view.centre
    corners = ((x - wide, middle), (x, middle - deep), (x + wide, middle), (x, middle + deep))
    west, north, east, south = (f"{kit.num(px)} {kit.num(py)}" for px, py in corners)
    return (
        f'<path fill="{colour}" fill-opacity=".35" d="M{west}L{south}L{east}v{thick}L{kit.num(x)}'
        f' {kit.num(middle + deep + thick)}L{kit.num(x - wide)} {kit.num(middle + thick)}z"/>'
        f'<path fill="{kit.PANEL}" stroke="{colour}" stroke-opacity=".6"'
        f' stroke-width="1.6" d="M{west}L{north}L{east}L{south}z"/>'
    )


def _rays(view: _Layout, areas: Dict[str, Polygon], name: str, low: float, high: float, colour: str) -> str:
    """Light that rises from the municipalities of one map to the next one."""
    (a, b), streams = view.km, [""] * STREAMS
    for i, (key, area) in enumerate(sorted(areas.items())):
        if key != EMPTY:
            spot = area.representative_point()
            x, y = view.centre + (spot.x - spot.y) * a, (spot.x + spot.y - SIDE) * b
            if any(first <= x <= last for first, last in view.light):
                streams[i % STREAMS] += f"M{kit.num(x)} {kit.num(low + y - 30)}V{kit.num(high + y)}"
    return f'<g class="y {name}" stroke="{colour}">' + "".join(
        f'<path stroke-opacity=".16" d="{d}"/><path class="z" stroke-dashoffset="{-(k * 47) % 96}"'
        f' style="animation-delay:{kit.num(-k * .31, 2)}s" d="{d}"/>' for k, d in enumerate(streams)
    ) + "</g>"


def _step(x: float, tail: float, head: float, colour: str, words: str, baseline: float) -> str:
    """An arrow from one map to the next one with the calculation between them."""
    return (
        f'<path fill="none" stroke="{colour}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"'
        f' d="M{kit.num(x + 9)} {kit.num(tail)}V{kit.num(head)}m-9 11l9 -11l9 11"/>'
        + kit.text(words, x + 38, baseline, 30, kit.TEXT, 500)
    )


def _motion() -> str:
    """Every map lies flat until it is its turn. Its blocks rise together and then move to their own shares."""
    css = ""
    for name, begin, own in zip(LETTERS, BEGIN, OWN):
        flat = f"0%,{kit.num(begin)}%{{transform:none}}"
        if own > begin:  # first the shares of the map below
            flat += f"{kit.num(begin + 6)}%,{kit.num(own)}%{{transform:translateY(var(--a))}}"
        css += (
            f"@keyframes {name}{{{flat}{kit.num(own + 9)}%,94%{{transform:translateY(var(--b))}}99%,to{{transform:none}}}}"
            f".{name}{{animation:{name} {kit.num(LOOP_S)}s ease-in-out infinite both}}"
            f"@keyframes {name}g{{0%,{kit.num(begin)}%{{opacity:.3}}{kit.num(begin + 4)}%,95%{{opacity:1}}"
            f"99%,to{{opacity:.3}}}}"
            f".{name}g{{animation:{name}g {kit.num(LOOP_S)}s linear infinite both}}"
            f"@keyframes {name}v{{0%,{kit.num(own + 4)}%{{opacity:0}}{kit.num(own + 9)}%,95%{{opacity:1}}98%,to{{opacity:0}}}}"
            f".{name}v{{animation:{name}v {kit.num(LOOP_S)}s linear infinite both}}"
        )
    for name, begin, own in zip(LETTERS, BEGIN[1:], OWN):
        css += (
            f"@keyframes {name}y{{0%,{kit.num(own + 5)}%{{opacity:0}}{kit.num(begin - 1)}%,{kit.num(begin + 5)}%{{opacity:1}}"
            f"{kit.num(begin + 16)}%,94%{{opacity:.45}}98%,to{{opacity:0}}}}"
            f".{name}y{{animation:{name}y {kit.num(LOOP_S)}s linear infinite both}}"
        )
    return css


def _scale_and_north(view: _Layout) -> str:
    """Length of the section along the front edge of the lowest map, and the direction to the north."""
    (a, b), middle = view.km, view.maps[0]
    x0, y0, x1, y1 = view.centre + 6, middle + SIDE * b + 29, view.centre + SIDE * a + 6, middle + 29
    tip_x, tip_y = view.north
    return (
        f'<path fill="none" stroke="{kit.TEXT}" stroke-width="2.5"'
        f' d="M{kit.num(x0)} {kit.num(y0 - 9)}v9L{kit.num(x1)} {kit.num(y1)}v-9"/>'
        + kit.text(f"{SIDE} km", (x0 + x1) / 2 + 14, (y0 + y1) / 2 + 28, kit.SMALL)
        + f'<path fill="none" stroke="{kit.TEXT}" stroke-width="2.5" stroke-linecap="round" d="M{kit.num(tip_x - 6 * a)}'
        f' {kit.num(tip_y + 6 * b)}L{kit.num(tip_x)} {kit.num(tip_y)}m-14 -1l14 1l-7 12"/>'
        + kit.text("N", tip_x + 10, tip_y + 2, kit.SMALL)
    )


def _district_names(view: _Layout, content: _Map) -> str:
    """The names lie on the blocks and move with them."""
    (a, b), out, number = view.km, "", {area: i for i, area in enumerate(content.values)}
    key, place, spot = BESIDE
    (x, y), (_, top) = (((east - south) * a, (east + south - SIDE) * b) for east, south in (place, spot))
    line = f'<path stroke="{kit.TEXT}" stroke-width="1.8" d="M{kit.num(x)} {kit.num(y - 16)}V{kit.num(top)}"/>'
    line += f'<circle cx="{kit.num(x)}" cy="{kit.num(top)}" r="4" fill="{kit.TEXT}"/>'
    for name, (east, south) in {**NAMES, key: place}.items():
        x, y = (east - south) * a, (east + south - SIDE) * b + 8
        words = kit.text(DISTRICTS[name], x, y, 22, kit.TEXT, 500, "middle")
        out += f'<g class="k k{number[name]}">{line if name == key else ""}{words}</g>'
    return out


def _value(view: _Layout, spot: Tuple[float, float], middle: float, value: str, place: str) -> str:
    """The share of the example with a line to its block."""
    x, y, left = *spot, view.values
    if view.width == kit.WIDE:
        text_y, path = y + 12, f"M{kit.num(x)} {kit.num(y)}H{kit.num(left - 14)}"
    else:
        text_y = middle + view.names
        path = f"M{kit.num(x)} {kit.num(y)}V{kit.num(text_y - 13)}H{kit.num(left - 12)}"
    return (
        f'<path fill="none" stroke="{kit.BACKGROUND}" stroke-opacity=".6" stroke-width="5" d="{path}"/>'
        f'<path fill="none" stroke="{kit.TEXT}" stroke-width="1.8" d="{path}"/>'
        f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="5" fill="{kit.TEXT}"/>'
        + kit.text(value, left, text_y, 38, kit.TEXT, 500)
        + kit.text(place, left, text_y + 33, 25, kit.MUTED)
    )


def electric_share(table, fleet, root: str, width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    """From the registered cars of the districts to the share of battery-electric cars per municipality."""
    view = LAYOUTS[width]
    maps, facts = _maps(table, fleet, root)
    a, b = view.km
    css = (
        ".w{fill:var(--w)}.t{fill:var(--t);stroke:var(--t);stroke-width:.9}"
        f".r{{fill:{kit.BACKGROUND};fill-opacity:.34}}.e{{fill:none;stroke:#fff;stroke-opacity:.26;stroke-width:1}}"
        ".x{fill:none;stroke:#fff;stroke-width:3;stroke-linejoin:round}.k,.l,.m,.n{transform:translateY(var(--b))}"
        ".y{fill:none;opacity:.45}@keyframes z{0%{stroke-dashoffset:0}to{stroke-dashoffset:-96}}"
        ".z{stroke-width:2.6;stroke-linecap:round;stroke-dasharray:8 88;animation:z 1.9s linear infinite}" + _motion()
    )
    corner = SIDE * a
    defs = (
        f'<clipPath id="front"><path d="M{kit.num(-corner - 2)} -900V.5L0 {kit.num(SIDE * b + .5)}'
        f'L{kit.num(corner + 2)} .5V-900z"/>'
        '</clipPath><radialGradient id="glow"><stop stop-color="#1d3a52" stop-opacity=".8"/>'
        f'<stop offset="1" stop-color="{kit.BACKGROUND}" stop-opacity="0"/></radialGradient>'
    )
    body = [
        f'<ellipse cx="{kit.num(view.centre)}" cy="{kit.num(sum(view.maps) / 4)}" rx="{kit.num(width * .5)}"'
        f' ry="{kit.num(view.height * .52)}" fill="url(#glow)"/>'
    ]
    low, high = facts["factors_of_its_cells"]
    example = (
        (f"{100 * facts['registered_share_of_the_district']:.1f} %", facts["district"]),
        (f"{100 * facts['registered_share_of_the_municipality']:.1f} %", facts["example"]),
        (f"× {low:.1f} to {high:.1f}", "Its cells"),
        (f"{100 * facts['share_of_the_household_cars']:.1f} %", facts["example"]),
    )
    words = (
        ("Districts", "Registered private cars", "Factor per municipality"),
        ("Municipalities", "Registered private cars", "Factor per cell"),
        ("Cells of 5 km", "All registered cars", "Draw per car"),
        ("Household cars", "Private and company cars", ""),
    )
    texts = [kit.text("Share of electric cars", view.margin, 66, 27, kit.MUTED)]
    for n, (content, middle, (title, note, step)) in enumerate(zip(maps, view.maps, words)):
        name = LETTERS[n]
        layer_defs, layer_css, blocks, spot = _content(view, maps, n)
        defs, css = defs + layer_defs, css + layer_css
        place = f'<g transform="translate({kit.num(view.centre)} {kit.num(middle)})"'
        if n == 0:
            texts.append(f'{place} class="kg">{_district_names(view, content)}</g>')
        body.append(_plate(view, middle, kit.MUTED if n < 3 else kit.EDUCATION))
        body.append(f'{place} clip-path="url(#front)"><g class="{name}g">{blocks}</g></g>')
        texts.append(
            kit.text(title, view.margin, middle + view.names, 36, kit.TEXT, 500)
            + kit.text(note, view.margin, middle + view.names + 36, 27, kit.MUTED)
            + f'<g class="{name}v">{_value(view, (view.centre + spot[0], middle + spot[1]), middle, *example[n])}</g>'
        )
        if n < 3:
            above, colour = view.maps[n + 1], REGISTER[2] if n < 2 else kit.EDUCATION
            body.append(_rays(view, maps[1].areas, f"{name}y", middle, above, colour))
            tail = middle + view.steps[0]
            texts.append(_step(view.margin, tail, above + view.steps[1], colour, step, tail + view.words))
    body.append(_scale_and_north(view))
    description = (
        "Four maps of the surroundings of Braunschweig, one above the other. Every area is a block, whose height increases"
        " with its share of electric cars. From bottom to top, the maps show the registered private cars per district, the"
        " registered private cars per municipality, all registered cars per cell of 5 km and the household cars of the model"
        f" per municipality. {example[0][0]} of the registered private cars in the district of {facts['district']} and"
        f" {example[1][0]} of those in the municipality of {facts['example']} are battery-electric. The factors of the cells of"
        f" {facts['example']} range from {low:.1f} to {high:.1f}. In the model, {example[3][0]} of its household cars are"
        " battery-electric."
    )
    title = "From the registered cars to the share of electric cars per municipality"
    return kit.document(view.width, view.height, title, description, css, [*body, *texts], defs), facts
