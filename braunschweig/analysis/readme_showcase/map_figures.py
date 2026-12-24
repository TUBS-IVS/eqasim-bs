"""Map figures: commuters between municipalities and the share of battery-electric cars."""

from __future__ import annotations

import json
from typing import Dict, List, Tuple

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
FLOWS_DRAWN, FLOWS_LISTED = 150, 5
COMMUTERS_PER_DOT = 500
SHARES_IN_LEGEND = (0.02, 0.04, 0.06)
TWINKLES = 6  # groups of dots that become bright one after the other
SOFT, CORE = 2.1, 0.9  # diameter of the glow and of the dot at the highest share, relative to the distance between two dots
HEADLINE, NOTE = 84, 27  # type sizes of the number at the top and the words below it


def _outline(region, box, left: float, top: float, scale: float) -> str:
    """District borders as a quiet background."""
    start, points, parts = region["kreis_start"], region["kreis_xy"], []
    for a, b in zip(start, start[1:]):
        parts.append(kit.polyline(kit.simplify(network.to_screen(points[a:b], box, left, top, scale), 0.7), True))
    return "".join(parts)


def _scale_and_north(right: float, bottom: float, scale: float) -> str:
    """Scale bar of 10 km with an arrow to the north; ``right`` and ``bottom`` are the corner next to the picture's edge."""
    length = 10000 * scale
    x = right - length
    return (
        f'<path fill="none" stroke="{kit.TEXT}" stroke-width="2.5" d="M{kit.num(x)} {kit.num(bottom - 9)}v9h{kit.num(length)}v-9"/>'
        + kit.label("10 km", right - length / 2, bottom - 15, kit.SMALL, 400, "middle")
        + f'<path fill="{kit.TEXT}" d="M{kit.num(x - 40)} {kit.num(bottom - 28)}l10 28l-10 -7l-10 7z"/>'
        + kit.label("N", x - 40, bottom - 36, kit.SMALL, 400, "middle")
    )


def _headline(number: str, notes: List[str], x: float, wide: bool) -> str:
    out = kit.text(number, x - 4, 116 if wide else 108, HEADLINE, kit.TEXT, 500)
    return out + "".join(kit.text(note, x, (164 if wide else 154) + i * 35, NOTE, kit.MUTED) for i, note in enumerate(notes))


def _arrow(x: float, y: float) -> str:
    """The figure font has no arrow glyph."""
    return (
        f'<path fill="none" stroke="{kit.WORK}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"'
        f' d="M{kit.num(x)} {kit.num(y)}h22m-7 -6l7 6l-7 6"/>'
    )


def commuters(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """The largest flows from the municipality of residence to the municipality of work, with one moving dot per 500 people."""
    wide = width == kit.WIDE
    # the map fills the right-hand side of the wide figure and the middle of the phone figure
    left, top, map_height, across_m = (470, 0, 720, 74000.0) if wide else (0, 216, 640, 70000.0)
    height = 720 if wide else 1246
    scale = (width - left) / across_m
    centre = (612000.0, 5795500.0)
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
        if round(people / COMMUTERS_PER_DOT):
            streams.setdefault(round(people / COMMUTERS_PER_DOT), []).append(path)
    seconds, dot, css = 13.5, 5.6 if wide else 6.4, ""
    for dots, paths in sorted(streams.items()):
        gap = kit.num(100 / dots, 2)
        css += (
            f"@keyframes s{dots}{{from{{stroke-dashoffset:{gap}}}to{{stroke-dashoffset:0}}}}"
            f".s{dots}{{stroke-dasharray:0 {gap};animation:s{dots} {kit.num(seconds / dots, 2)}s linear infinite}}"
        )
        body += [
            f'<path class="s{dots}" pathLength="100" fill="none" stroke="{kit.TEXT}" stroke-linecap="round"'
            f' stroke-width="{kit.num(dot)}" d="{p}"/>'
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
    names = [("03101000", 20, 34, "start"), ("03103000", 18, -14, "start"), ("03102000", -16, 32, "end")]
    names += [("03157006", 0, -20, "middle"), ("03151009", 0, -18, "middle"), ("03154502", 0, 38, "middle"), ("03158037", 14, 34, "start")]
    for ags, dx, dy, anchor in names:
        x, y = at(ags)
        body.append(kit.label(place[ags][2], x + dx, y + dy, kit.SMALL if wide else 26, anchor=anchor))
    body.append(_scale_and_north(width - (44 if wide else 34), top + map_height - 26, scale))
    total = facts["commuters_between_municipalities"]
    margin = 48 if wide else 36
    body.append(_headline(f"{total:,}", ["commuters between municipalities"], margin, wide))
    head, pitch, number_at = (266, 50, margin + 84) if wide else (top + map_height + 52, 50, margin + 96)
    size = kit.SMALL if wide else NOTE
    body.append(kit.text("Largest flows", margin, head, size, kit.MUTED))
    for i, (home, work, people) in enumerate(flows[:FLOWS_LISTED]):
        y, x = head + (i + 1) * pitch, number_at + 24
        origin, destination = place[home][2], place[work][2]
        to = x + kit.text_width(origin, size) + 12
        body.append(
            f'<path stroke="{kit.LINE}" d="M{margin} {y - 34}H{512 if wide else width - margin}"/>'
            + kit.text(f"{people:,}", number_at, y, size + 4, kit.TEXT, 500, anchor="end")
            + kit.text(origin, x, y, size)
            + _arrow(to, y - 8)
            + kit.text(destination, to + 34, y, size)
        )
    legend = head + (FLOWS_LISTED + 1) * pitch + (20 if wide else 4)
    defs += (
        f'<linearGradient id="key" x2="1" y2="0"><stop stop-color="{kit.HOME}"/><stop offset="1"'
        f' stop-color="{kit.WORK}"/></linearGradient>'
    )
    bar = margin + kit.text_width("Home", size) + 16
    body.append(
        kit.text("Home", margin, legend, size)
        + f'<rect x="{kit.num(bar)}" y="{legend - 12}" width="96" height="7" rx="3.5" fill="url(#key)"/>'
        + kit.text("Work", bar + 112, legend, size)
    )
    dot_at, line = (margin + 6, legend + 42) if wide else (bar + 112 + kit.text_width("Work", size) + 44, legend)
    body.append(
        f'<circle cx="{kit.num(dot_at)}" cy="{line - 8}" r="{kit.num(dot / 2 + 1)}" fill="{kit.TEXT}"/>'
        + kit.text(f"{COMMUTERS_PER_DOT} commuters", dot_at + 20, line, size)
    )
    fade = 'x2="1" y2="0"' if wide else 'x2="0" y2="1"'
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
        "Map of the Braunschweig region with curved lines from the municipality of residence to the municipality of work. Moving"
        " dots show the direction; the largest flows lead to Wolfsburg and Braunschweig."
    )
    return kit.document(width, height, "Commuting between municipalities", description, css, body, defs), {
        "commuters_between_municipalities": total,
        "flows_drawn": len(flows),
        "share_of_commuters_drawn": round(shown / total, 3),
        "commuters_per_dot": COMMUTERS_PER_DOT,
        "largest_flows": [[place[home][2], place[work][2], people] for home, work, people in flows[:FLOWS_LISTED]],
    }


def electric_cars(fleet, width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    """Share of the battery-electric cars among the household cars: per municipality on the map, per district in the bars."""
    facts, wide = json.loads(str(fleet["facts"])), width == kit.WIDE
    left, top, map_height, height = (560, 26, 668, 720) if wide else (0, 216, 740, 1420)
    west, south = fleet["kreis_xy"].min(0)
    east, north = fleet["kreis_xy"].max(0)
    scale = map_height / (north - south)
    centre_x = (west + east) / 2
    box = (centre_x - (width - left) / scale / 2, south, centre_x + (width - left) / scale / 2, north)
    xy, of_place = network.to_screen(fleet["point_xy"], box, left, top, scale), fleet["point_place"]
    share_of_place = np.array([place["bev"] / place["cars"] for place in facts["gem"]])
    spacing = np.diff(np.unique(fleet["point_xy"][:, 0])).min() * scale
    body = [f'<path fill="{kit.PANEL}" stroke="{kit.LINE}" stroke-width="1.5" d="{_outline(fleet, box, left, top, scale)}"/>']
    css = (
        f"@keyframes tw{{0%,100%{{opacity:.3}}50%{{opacity:1}}}}.soft,.core{{stroke-linecap:round}}.soft{{stroke:{kit.EDUCATION};"
        "stroke-opacity:.34}.core{stroke:#d8ffd6}"
    ) + "".join(f".t{i}{{animation:tw 4.8s ease-in-out {kit.num(-i * .8)}s infinite}}" for i in range(TWINKLES))

    def dots(points, share: float, part: float) -> str:
        """Dots whose diameter follows the share; the largest cores touch each other."""
        line = "".join(f"M{kit.num(px)} {kit.num(py)}h0" for px, py in points)
        return f'<path stroke-width="{kit.num(part * spacing * share / share_of_place.max(), 2)}" d="{line}"/>' if line else ""

    phase = (np.arange(len(xy)) * 7919) % TWINKLES
    rising = np.argsort(share_of_place, kind="stable")
    for i in range(TWINKLES):
        soft = "".join(dots(xy[(of_place == place) & (phase == i)], share_of_place[place], SOFT) for place in rising)
        body.append(f'<g class="soft t{i}">{soft}</g>')
    body.append(f'<g class="core">{"".join(dots(xy[of_place == place], share_of_place[place], CORE) for place in rising)}</g>')
    place = {g["ags"]: (g["x"], g["y"], g["name"]) for g in facts["gem"]}
    names = [("03101000", 24, 8, "start"), ("03103000", 20, -8, "start"), ("03102000", -20, 14, "end"), ("03157006", -14, 6, "end")]
    names += [("03151009", -16, -8, "end"), ("03154028", 12, 8, "start"), ("03158037", 16, 24, "start")]
    names += [("03153017", 18, 20, "start")]
    for ags, dx, dy, anchor in names:
        px, py = network.to_screen(np.array([place[ags][:2]]), box, left, top, scale)[0]
        body.append(kit.label(place[ags][2], px + dx, py + dy, kit.SMALL if wide else 26, anchor=anchor))
    corner = width - (44 if wide else 34)
    body.append(_scale_and_north(corner, top + map_height - 4, scale))
    note = kit.SMALL if wide else 26
    for i, words in enumerate(("Share per", "municipality [%]")):
        body.append(kit.text(words, corner, top + 26 + i * 30, note, kit.MUTED, anchor="end"))
    for i, share in enumerate(SHARES_IN_LEGEND):
        line = top + 98 + i * 36
        example = [(corner - 10, line - 8)]
        body.append(f'<g class="soft">{dots(example, share, SOFT)}</g><g class="core">{dots(example, share, CORE)}</g>')
        body.append(kit.text(f"{100 * share:.0f}", corner - 34, line, note, anchor="end"))
    districts = facts["cars_kreis"]
    cars, electric = sum(k["n"] for k in districts.values()), sum(k["bev"] for k in districts.values())
    margin = 48 if wide else 36
    body.append(_headline(f"{100 * electric / cars:.1f} %", ["battery-electric cars", "among the household cars"], margin, wide))
    ranking = sorted(((k["bev"] / k["n"], DISTRICTS[a]) for a, k in districts.items()), reverse=True)
    best = ranking[0][0]
    head, pitch, bar_from, bar_length = (282, 48, 214, 236) if wide else (top + map_height + 60, 46, 214, 380)
    body.append(kit.text("Share per district [%]", margin, head, note, kit.MUTED))
    for i, (share, name) in enumerate(ranking):
        line = head + 10 + (i + 1) * pitch
        length = bar_length * share / best
        body.append(
            kit.text(name, margin, line, note)
            + f'<path class="bar" style="animation-delay:{kit.num(i * .12, 2)}s;transform-origin:{bar_from}px 0"'
            f' fill="{kit.EDUCATION}" d="M{bar_from} {line - 16}h{kit.num(length - 4)}a4 4 0 0 1 4 4v8a4 4 0 0 1 -4'
            f' 4h{kit.num(-length + 4)}z"/>' + kit.text(f"{share * 100:.1f}", bar_from + length + 14, line, note, kit.TEXT, 500)
        )
    css += (
        "@keyframes bar{0%{transform:scaleX(0)}9%,100%{transform:scaleX(1)}}.bar{animation:bar 14.4s cubic-bezier(.2,.7,.2,1)"
        " infinite both}"
    )
    description = (
        "Map of the Braunschweig region with the share of battery-electric cars among the household cars per municipality and bars"
        f" with this share per district, which is highest in {ranking[0][1]} and lowest in {ranking[-1][1]}."
    )
    return kit.document(width, height, "Battery-electric cars", description, css, body), {
        "household_cars": cars,
        "battery_electric_cars": electric,
        "battery_electric_share": round(electric / cars, 4),
        "battery_electric_share_by_district": {name: round(share, 4) for share, name in ranking},
    }
