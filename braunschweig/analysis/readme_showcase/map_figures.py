"""Map figures: commuters between municipalities and electric cars by place of residence."""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import network, svgkit as kit

DISTRICTS = {
    "03101": "Braunschweig",
    "03102": "Salzgitter",
    "03103": "Wolfsburg",
    "03151": "Gifhorn",
    "03153": "Goslar",
    "03154": "Helmstedt",
    "03157": "Peine",
    "03158": "Wolfenbüttel",
}
FLOWS_DRAWN = 150


def _outline(region, box, left: float, top: float, scale: float) -> str:
    """District borders as a quiet background."""
    start, points, parts = region["kreis_start"], region["kreis_xy"], []
    for a, b in zip(start, start[1:]):
        parts.append(kit.polyline(kit.simplify(network.to_screen(points[a:b], box, left, top, scale), 0.7), True))
    return "".join(parts)


def _placed_label(name: str, x: float, y: float, size: float = 24, anchor: str = "start") -> str:
    halo = kit.text(
        name, x, y, size, kit.BACKGROUND, 500, anchor, extra=f'stroke="{kit.BACKGROUND}" stroke-width="7" stroke-linejoin="round" '
    )
    return halo + kit.text(name, x, y, size, kit.TEXT, 500, anchor)


def _from_to(origin: str, destination: str, x: float, y: float, size: float, colour: str) -> str:
    """'origin -> destination' with a drawn arrow, because the figure font has no arrow glyph."""
    at = x + kit.text_width(origin, size) + 12
    return (
        kit.text(origin, x, y, size, colour)
        + f'<path fill="none" stroke="{kit.WORK}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"'
        f' d="M{kit.num(at)} {kit.num(y - 8)}h22m-7 -6l7 6l-7 6"/>'
        + kit.text(destination, at + 34, y, size, colour)
    )


def commuters(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Home (amber) to work (blue): the largest flows between municipalities, with one stream of dots per flow."""
    wide = width == kit.WIDE
    # the map fills the right-hand side of the wide figure and the middle of the phone figure
    left, top, map_height, across_m = (470, 0, 720, 74000.0) if wide else (0, 222, 600, 66000.0)
    height = 720 if wide else 1120
    scale = (width - left) / across_m
    centre = (610500.0, 5794500.0)
    box = (centre[0] - across_m / 2, 0, centre[0] + across_m / 2, centre[1] + map_height / scale / 2)
    place = {g["ags"]: (g["x"], g["y"], g["name"]) for g in facts["gem"]}
    flows = facts["flows"][:FLOWS_DRAWN]
    at = lambda ags: (left + (place[ags][0] - box[0]) * scale, top + (box[3] - place[ags][1]) * scale)
    body = [
        f'<g mask="url(#side)"><path fill="{kit.PANEL}" stroke="{kit.LINE}" stroke-width="1.5"'
        f' d="{_outline(region, box, left, top, scale)}"/>'
    ]
    defs, streams = "", {}
    largest = flows[0][2]
    for i, (home, work, people) in reversed(list(enumerate(flows))):
        (x0, y0), (x1, y1) = at(home), at(work)
        dx, dy = x1 - x0, y1 - y0
        length = float(np.hypot(dx, dy))
        bend = min(0.24 * length, 70) / length
        mx, my = (x0 + x1) / 2 - dy * bend * 1.6, (y0 + y1) / 2 + dx * bend * 1.6
        path = f"M{kit.num(x0)} {kit.num(y0)}Q{kit.num(mx)} {kit.num(my)} {kit.num(x1)} {kit.num(y1)}"
        thick = 0.9 + 9.5 * np.sqrt(people / largest) ** 1.6
        defs += (
            f'<linearGradient id="f{i}" gradientUnits="userSpaceOnUse" x1="{kit.num(x0)}" y1="{kit.num(y0)}" x2="{kit.num(x1)}"'
            f' y2="{kit.num(y1)}"><stop offset=".1" stop-color="{kit.HOME}"/><stop offset=".9"'
            f' stop-color="{kit.WORK}"/></linearGradient>'
        )
        body.append(
            f'<path fill="none" stroke="url(#f{i})" stroke-opacity="{kit.num(.28 + .5 * (people / largest) ** .5, 2)}"'
            f' stroke-width="{kit.num(thick)}" stroke-linecap="round" d="{path}"/>'
        )
        dots = 9 if people > 2500 else 6 if people > 900 else 3 if people > 350 else 0
        if dots:
            streams.setdefault((dots, round(float(np.clip(thick * 0.42, 1.5, 3.6)) * 2) / 2), []).append(path)
    css = ""
    for (dots, radius), paths in sorted(streams.items()):
        gap = 100 / dots
        name = f"s{dots}"
        if f".{name}{{" not in css:
            css += (
                f"@keyframes {name}{{from{{stroke-dashoffset:{kit.num(gap, 2)}}}to{{stroke-dashoffset:0}}}}"
                f".{name}{{stroke-dasharray:0 {kit.num(gap, 2)};animation:{name} {kit.num(9 / dots * 1.5, 2)}s linear infinite}}"
            )
        body += [
            f'<path class="{name}" pathLength="100" fill="none" stroke="#fff" stroke-linecap="round"'
            f' stroke-width="{kit.num(radius * 2)}" d="{p}"/>'
            for p in paths
        ]
    arriving: Dict[str, int] = {}
    for _, work, people in facts["flows"]:
        arriving[work] = arriving.get(work, 0) + people
    for ags, people in sorted(arriving.items(), key=lambda kv: -kv[1])[:40]:
        x, y = at(ags)
        r = 2.2 + 8.5 * np.sqrt(people / max(arriving.values()))
        body.append(
            f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="{kit.num(r)}" fill="{kit.TEXT}" stroke="{kit.BACKGROUND}"'
            ' stroke-width="2"/>'
        )
    body.append("</g>")
    for ags, dx, dy, anchor in (("03101000", 20, 34, "start"), ("03103000", 18, -14, "start"), ("03102000", -16, 34, "end")):
        x, y = at(ags)
        body.append(_placed_label(place[ags][2], x + dx, y + dy, 27, anchor))
    total = facts["commuters_between_municipalities"]
    margin = 48 if wide else 36
    body.append(kit.text(f"{total:,}", margin, 126 if wide else 112, 84, kit.TEXT, 500))
    first_line = 176 if wide else 160
    body.append(kit.text("people live in one municipality", margin + 3, first_line, 27, kit.MUTED))
    body.append(kit.text("and work in another", margin + 3, first_line + 35, 27, kit.MUTED))
    for i, (home, work, people) in enumerate(flows[:5]):
        if wide:
            y = 306 + i * 80
            body.append(
                kit.text(f"{people:,}", margin + 3, y, 36, kit.TEXT, 500)
                + _from_to(place[home][2], place[work][2], margin + 3, y + 31, 24, kit.MUTED)
            )
        else:
            y = top + map_height + 48 + i * 52
            body.append(
                kit.text(f"{people:,}", margin + 104, y, 36, kit.TEXT, 500, anchor="end")
                + _from_to(place[home][2], place[work][2], margin + 128, y - 1, 27, kit.MUTED)
            )
    fade = ("x2='1' y2='0'" if wide else "x2='0' y2='1'").replace("'", '"')
    stops = '<stop offset="0" stop-color="#000"/><stop offset=".1" stop-color="#fff"/>' + (
        "" if wide else '<stop offset=".93" stop-color="#fff"/><stop offset="1" stop-color="#000"/>'
    )
    defs += (
        f'<linearGradient id="sg" {fade}>{stops}</linearGradient><mask id="side" maskUnits="userSpaceOnUse" x="{left}" y="{top}"'
        f' width="{width - left}" height="{map_height}"><rect x="{left}" y="{top}" width="{width - left}" height="{map_height}"'
        ' fill="url(#sg)"/></mask>'
    )
    shown = sum(n for *_, n in flows)
    description = (
        "Map of Greater Braunschweig with curved lines from home to work between municipalities; dots stream towards the"
        " workplaces, most of all to Wolfsburg and Braunschweig."
    )
    return kit.document(width, height, "Commuters", description, css, body, defs), {
        "commuters_between_municipalities": total,
        "flows_drawn": len(flows),
        "share_of_commuters_drawn": round(shown / total, 3),
        "largest_flows": [[place[home][2], place[work][2], people] for home, work, people in flows[:5]],
    }


def electric_cars(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Battery-electric cars at their owners' homes; the ranking shows the share per district."""
    wide = width == kit.WIDE
    left, top, map_height, height = (560, 26, 668, 720) if wide else (0, 192, 740, 1350)
    west, south = region["kreis_xy"].min(0)
    east, north = region["kreis_xy"].max(0)
    scale = map_height / (north - south)
    centre_x = (west + east) / 2
    box = (centre_x - (width - left) / scale / 2, south, centre_x + (width - left) / scale / 2, north)
    cell, count = region["ev_cell"], region["ev_n"]
    x, y = cell // 100000 // 2, cell % 100000 // 2  # 500 m cells to 1 km cells
    key, index = np.unique(x * 100000 + y, return_inverse=True)
    cars_in_cell = np.zeros(len(key))
    np.add.at(cars_in_cell, index, count)
    xy = network.to_screen(np.c_[key // 100000 * 1000 + 500, key % 100000 * 1000 + 500], box, left, top, scale)
    body = [f'<path fill="{kit.PANEL}" stroke="{kit.LINE}" stroke-width="1.5" d="{_outline(region, box, left, top, scale)}"/>']
    order = np.argsort(-cars_in_cell, kind="stable")
    phase = (np.arange(len(order)) * 7919) % 6
    css = "@keyframes tw{0%,100%{opacity:.35}50%{opacity:1}}" + "".join(
        f".t{i}{{animation:tw 4.8s ease-in-out {kit.num(-i * .8)}s infinite}}" for i in range(6)
    )
    radius = 0.55 + 8.2 * np.sqrt(cars_in_cell / cars_in_cell.max())
    for i in range(6):
        halo, core = "", ""
        for j in order[phase == i]:
            px, py, r = xy[j][0], xy[j][1], radius[j]
            dot = lambda q: (
                f"M{kit.num(px - q)} {kit.num(py)}a{kit.num(q)} {kit.num(q)} 0 1 0 {kit.num(2 * q)} 0a{kit.num(q)} {kit.num(q)}"
                f" 0 1 0 {kit.num(-2 * q)} 0"
            )
            core += dot(max(r * 0.5, 0.9))
            if r > 1.6:
                halo += dot(r * 1.5)
        body.append(f'<path class="t{i}" fill="{kit.EDUCATION}" fill-opacity=".22" d="{halo}"/><path fill="#d8ffd6" d="{core}"/>')
    districts = facts["cars_kreis"]
    cars, electric = sum(k["n"] for k in districts.values()), sum(k["bev"] for k in districts.values())
    margin = 48 if wide else 36
    body.append(kit.text(f"{electric:,}", margin, 126 if wide else 112, 84, kit.TEXT, 500))
    body.append(kit.text(f"of {cars:,} cars are battery-electric", margin + 3, 176 if wide else 160, 27, kit.MUTED))
    ranking = sorted(((k["bev"] / k["n"], DISTRICTS[a]) for a, k in districts.items()), reverse=True)
    best = ranking[0][0]
    bar_from, bar_length = (236, 210) if wide else (224, 340)
    for i, (share, name) in enumerate(ranking):
        line = 262 + i * 54 if wide else top + map_height + 58 + i * 46
        body.append(kit.text(name, margin + 3, line, 26, kit.TEXT))
        length = bar_length * share / best
        body.append(
            f'<path class="bar" style="animation-delay:{kit.num(i * .12, 2)}s;transform-origin:{bar_from}px 0"'
            f' fill="{kit.EDUCATION}" d="M{bar_from} {line - 17}h{kit.num(length - 4)}a4 4 0 0 1 4 4v8a4 4 0 0 1 -4'
            f' 4h{kit.num(-length + 4)}z"/>'
        )
        body.append(kit.text(f"{share * 100:.1f}%", bar_from + length + 14, line, 26, kit.TEXT, 500))
    css += (
        "@keyframes bar{0%{transform:scaleX(0)}9%,100%{transform:scaleX(1)}}.bar{animation:bar 14.4s cubic-bezier(.2,.7,.2,1)"
        " infinite both}"
    )
    description = (
        "Map of Greater Braunschweig with a glowing dot where battery-electric cars are registered, and a ranking of their share"
        " per district led by Wolfsburg."
    )
    return kit.document(width, height, "Battery-electric cars", description, css, body), {
        "household_cars": cars,
        "battery_electric_cars": electric,
        "battery_electric_share": round(electric / cars, 4),
        "battery_electric_share_by_district": {name: round(share, 4) for share, name in ranking},
    }
