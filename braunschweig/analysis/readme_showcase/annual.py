"""The 2025 population: what the import hands over, and the synthetic residents of both years."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np

from . import svgkit as kit

SECTION = (43565, 32374, 40)  # lower left cell of the map (EPSG:3035, divided by 100 m) and cells per side: the south of Braunschweig
NEW = 15  # residents from which a growing cell is coloured
HEIGHT = 0.36  # px of a column per resident
STILL, FRESH = ("#5b6ca6", "#3d4a7c", "#2b3660"), ("#ffd596", kit.HOME, "#a8651a")  # top, left and right side of a column
TILE = 0.8  # side of a column as a share of its cell
LOOP_S = 12.0
SHOWN = ("residents", "private_estimate", "outside_estimate", "households")


def balance(report, width):
    """Show both population universes. Ribbon width is proportional to residents."""
    wide = width == kit.WIDE
    x, stop, top = (317, 812, 148) if wide else (56, 277, 246)
    height = 516 if wide else 630
    data = report["population"]
    total, private, outside = (round(data[key]) for key in ("residents", "private_estimate", "outside_estimate"))
    if private + outside != total or total <= 0:
        raise ValueError("The rounded population balance does not close")
    body = [kit.text("Greater Braunschweig", 34, 55, 33, weight=500),
            kit.text(f"31 Dec {report['year']}", width - 34, 54, 27, kit.MUTED, anchor="end"),
            kit.text("All residents", 34, top + (41 if wide else -115), 29),
            kit.text(f"{total:,}", 34, top + (101 if wide else -58), 48, kit.CENSUS, 500),
            f'<rect x="{x-9}" y="{top}" width="10" height="164" rx="4" fill="{kit.CENSUS}"/>']
    rules = ("@keyframes travel{to{stroke-dashoffset:-120}}"
             ".travel{stroke-dasharray:1.6 18.4;animation:travel 8s linear infinite}")
    start = top
    for i, (number, color, label) in enumerate([(private, kit.EDUCATION, "In private households"),
                                               (outside, kit.HOME, "Outside households")]):
        thickness = number * 164 / total
        y = top + (-36 if i == 0 else 208)
        a, b = x + (stop-x)*.47, x + (stop-x)*.53
        curve = f"M{x} {start:.2f}C{a} {start:.2f} {b} {y} {stop} {y}"
        body += [f'<path fill="{color}" opacity=".21" d="{curve}v{thickness:.2f}'
                 f'C{b} {y+thickness:.2f} {a} {start+thickness:.2f} {x} {start+thickness:.2f}Z"/>',
                 f'<path d="{curve}" transform="translate(0 {thickness/2:.2f})" pathLength="100" '
                 f'fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" class="travel motion"/>',
                 f'<rect x="{stop}" y="{y}" width="10" height="{thickness:.2f}" fill="{color}"/>',
                 kit.text(label, stop+34, y+(51 if i == 0 else -9), 28),
                 kit.text(f"{number:,}", stop+34, y+(111 if i == 0 else 44), 47, color, 500)]
        start += thickness
    body += [f'<rect y="{height-76}" width="{width}" height="76" fill="{kit.PANEL}"/>',
             kit.text("Household targets for MiD", 34, height-28, 27),
             kit.text(f"{data['households']:,.0f}", width-34, height-25, 38, kit.EDUCATION, 500, "end")]
    return kit.document(width, height, "The household input", "Only the private population enters the household targets.",
                        rules, body)


def _columns(x, tall, cell, colours):
    """Two sides and the top of columns whose feet stand on one line. ``x`` and ``tall`` are in pixels."""
    a, b = cell
    num, slope, side, front = kit.num, b / a, a * TILE, b * TILE
    right = "".join(f"M{num(q + side / 2)} {num(front + q * slope)}v{num(-t)}" for q, t in zip(x, tall))
    left = "".join(f"M{num(q - side / 2)} {num(front - q * slope)}v{num(-t)}" for q, t in zip(x, tall))
    top = "".join(f"M{num((q / a - t / b - TILE) / 2, 2)} {num((-t / b - q / a) / 2, 2)}h{num(TILE)}" for q, t in zip(x, tall))
    return (
        f'<g stroke-width="{num(side, 2)}"><path stroke="{colours[2]}" transform="matrix(1 -{num(slope, 3)} 0 1 0 0)" d="{right}"/>'
        f'<path stroke="{colours[1]}" transform="matrix(1 {num(slope, 3)} 0 1 0 0)" d="{left}"/></g>'
        f'<path stroke="{colours[0]}" stroke-width="{num(TILE)}" transform="matrix({_flat(cell)} 0 0)" d="{top}"/>'
    )


def _flat(cell):
    """Coordinates in cells, laid flat on the map."""
    a, b = cell
    return " ".join(kit.num(value, 2) for value in (a, b, -a, b))


def _ground(centre, middle, cell, cells):
    """A plate with the borders of the square kilometers."""
    x = [kit.num(centre + k * cells * cell[0]) for k in (-1, 0, 1)]
    y = [kit.num(middle + k * cells * cell[1]) for k in (-1, 0, 1)]
    lines = "".join(f"M{k} 0V{cells}M0 {k}H{cells}" for k in range(0, cells + 1, 10))
    return [
        f'<path fill="{kit.CENSUS}" fill-opacity=".3" transform="translate(0 9)" d="M{x[0]} {y[1]}L{x[1]} {y[0]}L{x[2]} {y[1]}L{x[1]} {y[2]}z"/>',
        f'<path fill="{kit.PANEL}" stroke="{kit.CENSUS}" stroke-opacity=".5" stroke-width="1.6"'
        f' d="M{x[0]} {y[1]}L{x[1]} {y[0]}L{x[2]} {y[1]}L{x[1]} {y[2]}z"/>',
        f'<path fill="none" stroke="{kit.CENSUS}" stroke-opacity=".16" stroke-width=".14"'
        f' transform="matrix({_flat(cell)} {x[1]} {y[0]})" d="{lines}"/>',
    ]


def growth(table, width):
    """The synthetic residents of both years as columns. Cells that gain many grow from the one year to the other."""
    wide, facts, num = width == kit.WIDE, json.loads(str(table["facts"])), kit.num
    west, south, cells = SECTION
    cell, centre, middle, height = ((10.6, 4.5), 806.0, 384.0, 612) if wide else ((8.4, 3.7), 360.0, 640.0, 1000)
    u, v = table["cell"] // 100000 - west, cells - 1 - (table["cell"] % 100000 - south)
    inside = (u >= 0) & (u < cells) & (v >= 0) & (v < cells)
    u, v, before, after = u[inside], v[inside], table["before"][inside].astype(float), table["after"][inside].astype(float)
    fresh = after - before >= NEW
    x, y = (u - v) * cell[0], (u + v + 1 - cells) * cell[1]

    body = _ground(centre, middle, cell, cells)
    for base in np.unique(y):  # from the back to the front
        still = (y == base) & ~fresh & (after > 0)
        body.append(f'<g fill="none" transform="translate({num(centre)} {num(middle + base, 2)})">')
        body.append(_columns(x[still], after[still] * HEIGHT, cell, STILL))
        for i in np.nonzero((y == base) & fresh)[0]:
            start, late = max(before[i] / after[i], 0.004), (x[i] / (cells * cell[0]) + 1) * 0.9
            body.append(
                f'<g transform="translate({num(x[i], 2)} 0)"><path class="halo" stroke="{kit.HOME}" stroke-width="1.7" stroke-opacity=".3"'
                f' transform="matrix({_flat(cell)} 0 0)" d="M-.85 0h1.7"/><g class="up" style="--s:{num(start, 3)};animation-delay:{num(late, 2)}s">'
                f"{_columns([0.0], [after[i] * HEIGHT], cell, FRESH)}</g></g>"
            )
        body.append("</g>")

    left, top = (48.0, 74.0) if wide else (36.0, 66.0)
    body.append(kit.text("Synthetic residents", left, top, 36, kit.TEXT, 500))
    body.append(kit.text("Greater Braunschweig", left, top + 36, 27, kit.MUTED))
    days = (("15 May 2022", "residents_2022", "was", kit.CENSUS), ("31 December 2025", "residents_2025", "now", kit.HOME))
    for k, (day, key, name, colour) in enumerate(days):
        at = (left, top + 104 + 96 * k) if wide else (left + 330 * k, top + 104)
        number = kit.text(f"{facts[key]:,}", at[0], at[1] + 46, 44, colour, 500)
        body.append(f'<g class="{name}">{kit.text(day, *at, 27, kit.MUTED)}{number}</g>')
    gained, count, foot = round((after - before)[fresh].sum()), int(fresh.sum()), height - 75
    body.append(f'<rect x="{num(left)}" y="{foot - 20}" width="22" height="22" rx="3" fill="{kit.HOME}"/>')
    body.append(kit.text(f"{count} cells gain {NEW} or more, together {gained:,}", left + 36, foot, 27))
    body.append(kit.text("Map: 4 km x 4 km in the south of Braunschweig", left, foot + 40, 27, kit.MUTED))

    loop = num(LOOP_S)
    css = (
        "@keyframes up{0%,14%{transform:scaleY(var(--s))}36%,90%{transform:none}to{transform:scaleY(var(--s))}}"
        f".up{{animation:up {loop}s cubic-bezier(.3,.7,.3,1) infinite both}}"
        "@keyframes halo{0%,14%{opacity:0}30%{opacity:1}60%,to{opacity:0}}"
        f".halo{{animation:halo {loop}s ease-out infinite both}}"
        "@keyframes was{0%,14%{opacity:1}34%,90%{opacity:.45}to{opacity:1}}"
        "@keyframes now{0%,14%{opacity:.25}34%,90%{opacity:1}to{opacity:.25}}"
        f".was{{animation:was {loop}s infinite both}}.now{{animation:now {loop}s infinite both}}"
    )
    description = (
        "Residents of the synthetic population per cell of 100 m in the south of Braunschweig as columns. The coloured cells gain at"
        f" least {NEW} residents from the census date to the end of 2025, mostly in new homes. The others show the end of 2025."
    )
    svg = kit.document(width, height, "The population of 2022 and 2025", description, css, body)
    return svg, dict(facts, cells_that_gain=count, residents_gained=gained)


def main(report, table, output="docs/assets/readme"):
    """Both figures for a wide column and for a phone, and the numbers they show."""
    from . import build

    report, table = json.loads(Path(report).read_text(encoding="utf-8")), np.load(table)
    numbers = build.write_figures({"annual": lambda width: (balance(report, width), {k: round(report["population"][k]) for k in SHOWN}),
                                   "annual-growth": lambda width: growth(table, width)}, output)
    content = {"figures": numbers, "sources": [{"file": name, "bytes": size} for name, size in json.loads(str(table["sources"]))]}
    build.update_facts(output, "annual", content)


if __name__ == "__main__":
    main(*sys.argv[1:4])
