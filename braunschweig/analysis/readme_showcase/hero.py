"""The banner: the region seen from the south. Columns are the residents present, dots are the traffic on the main roads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import network, svgkit as kit

SECONDS_PER_LOOP = 24.0
FRAMES_PER_SECOND = 20
SMALLEST_COLUMN_PX = 1.4
STILL_HOUR = 11  # shown when motion is switched off
BRIGHT = ("#fff0d2", "#e2f3ff", "#ecffe9", "#ffe3f0")
GROUPS = [("At home", kit.HOME), ("At work", kit.WORK), ("In education", kit.EDUCATION), ("Other activity", kit.OUT)]
ROAD_LIGHT = "#fff6e4"


class Camera:
    """Pinhole view from the south; world metres (EPSG:25832) to pixels."""

    def __init__(self, target, distance_m: float, elevation_deg: float, focal_px: float, centre_px):
        e = np.radians(elevation_deg)
        self.target, self.distance, self.sin, self.cos = target, distance_m, np.sin(e), np.cos(e)
        self.focal, self.centre = focal_px, centre_px

    def depth(self, y):
        return self.distance + (y - self.target[1]) * self.cos

    def project(self, x, y):
        depth = self.depth(y)
        return (
            self.centre[0] + self.focal * (x - self.target[0]) / depth,
            self.centre[1] - self.focal * (y - self.target[1]) * self.sin / depth,
        )

    def column(self, y, height_m):
        return self.focal * height_m * self.cos / self.depth(y)


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    ground: float  # upper and lower edge of the landscape
    floor: float
    camera: Camera
    tallest_column_m: float  # drawn height of the fullest cell, in map metres
    name_at: Tuple[float, float]
    name_size: float
    claim: Tuple[Tuple[str, float], ...]
    clock_at: Tuple[float, float]
    legend_rows: Tuple[int, ...]  # entries per row


LAYOUTS = {
    kit.WIDE: Layout(
        1280,
        660,
        246,
        594,
        Camera((610000.0, 5790500.0), 120000.0, 24.0, 1820.0, (640.0, 432.0)),
        10600.0,
        (48, 124),
        106,
        (("A MATSim model for the Braunschweig region", 180),),
        (1010, 122),
        (5,),
    ),
    kit.PHONE: Layout(
        720,
        960,
        372,
        812,
        Camera((608700.0, 5790200.0), 120000.0, 31.0, 1980.0, (360.0, 640.0)),
        13000.0,
        (34, 124),
        122,
        (("A MATSim model for the", 182), ("Braunschweig region", 226)),
        (34, 334),
        (3, 2),
    ),
}


def _keyframes(name: str, values: np.ndarray, form: str) -> str:
    """One value per full hour of a 24-hour loop, closed at 27:00 = 03:00."""
    steps = "".join(f"{kit.num(h / 24 * 100, 2)}%{{{form.format(kit.num(v, 3))}}}" for h, v in enumerate(values))
    return f"@keyframes {name}{{{steps}100%{{{form.format(kit.num(values[0], 3))}}}}}"


def _ticks(seconds: float) -> str:
    """Duration and timing function so that every change falls on a common clock: 20 repaints a second instead of 60."""
    steps = max(1, round(seconds * FRAMES_PER_SECOND))
    return f"{kit.num(steps / FRAMES_PER_SECOND, 2)}s steps({steps})"


def _traffic(region, counts, view: Layout) -> Tuple[str, List[str], int]:
    """Main roads as quiet lines and moving dots whose brightness follows the hourly traffic. Returns css, body, strokes."""
    box = (545000.0, 5745000.0, 680000.0, 5842000.0)
    lines = network.strokes(region, network.hourly(counts, len(region["l_id"])), box, minimum_volume=2500)
    label = network.profile_groups(lines)
    # vehicles per day, dot size px, gap px, relative speed; roads below the third class carry no dots
    classes = [(20000, 3.4, 27.0, 1.5), (9000, 2.6, 23.0, 1.15), (5000, 2.1, 31.0, 0.9), (2500, 0.0, 0.0, 0.0)]
    base: Dict[int, list] = {}
    dots: Dict[Tuple[int, int], list] = {}
    for stroke, k in zip(lines, label):
        level = next(i for i, c in enumerate(classes) if stroke.volume >= c[0])
        sx, sy = view.camera.project(stroke.points[:, 0], stroke.points[:, 1])
        screen = network.offset_right(np.c_[sx, sy], 1.6 if level == 0 else 1.0)
        for part in network.clip_to_rectangle(screen, -10, view.ground - 4, view.width + 10, view.floor + 10):
            length = float(np.hypot(*np.diff(part, axis=0).T).sum())
            if length > 5:
                base.setdefault(level, []).append(part)
            if classes[level][1] and length > classes[level][2]:
                dots.setdefault((level, k), []).append(part)
    roads = [("#4053a6", 1.6), ("#2c3b78", 1.2), ("#24315f", 1.0), ("#1c274d", 0.9)]
    body = [
        f'<path fill="none" stroke="{roads[i][0]}" stroke-width="{kit.num(roads[i][1])}" d="{network.path_of(base[i], .4)}"/>'
        for i in sorted(base, reverse=True)
    ]
    css = ""
    curves = {
        k: np.average(
            [s.profile for s, g in zip(lines, label) if g == k], axis=0, weights=[s.volume for s, g in zip(lines, label) if g == k]
        )
        for k in set(label)
    }
    peak = max(c.max() for c in curves.values())
    for k, curve in sorted(curves.items()):
        seen = np.clip((curve / peak) ** 0.55, 0.04, 1)
        css += (
            _keyframes(f"v{k}", seen, "opacity:{}")
            + f".v{k}{{opacity:{kit.num(seen[STILL_HOUR - network.DAY_START_HOUR], 2)};animation:v{k} {kit.num(SECONDS_PER_LOOP)}s"
            f" steps({FRAMES_PER_SECOND}) infinite}}"
        )
    for i, (_, size, gap, speed) in enumerate(classes[:-1]):
        css += (
            f"@keyframes d{i}{{to{{stroke-dashoffset:{kit.num(-gap)}}}}}.d{i}{{stroke-width:{size};stroke-dasharray:{kit.num(size)}"
            f" {kit.num(gap - size)};animation:d{i} {_ticks(gap / (26 * speed))} infinite}}"
        )
    css += (
        ".dot{fill:none;stroke-linecap:round}@keyframes e{to{stroke-dashoffset:-41}}"
        f".e{{stroke-width:2.8;stroke-dasharray:2.8 38.2;animation:e {_ticks(.85)} infinite}}"
    )
    light = [ROAD_LIGHT, "#ffe3b3", "#ffcf87"]
    for (i, k), parts in sorted(dots.items(), reverse=True):
        body.append(
            f'<g class="v{k}"><path class="dot d{i}" stroke="{light[i]}" d="{network.path_of(parts, .4)}"/>'
            + (f'<path class="dot e" stroke="{light[0]}" d="{network.path_of(parts, .4)}"/>' if i == 0 else "")
            + "</g>"
        )
    return css, body, len(lines)


def _people(region, view: Layout) -> Tuple[str, str, List[str], Dict[str, object]]:
    """Four columns per grid cell. A group's column has its exact height at the group's peak hour; in between, all columns
    of the group follow the hourly total of the region. Returns defs, css, body, numbers."""
    cell_m, people = int(region["presence_size_m"]), region["presence_n"].astype(float)
    x, y = (region["presence_cell"] // 100000 + 0.5) * cell_m, (region["presence_cell"] % 100000 + 0.5) * cell_m
    total = people.sum(1)
    peak_hour = [0] + [int(total[g].argmax()) for g in (1, 2, 3)]
    tallest = max(people[g, :, peak_hour[g]].max() for g in range(4))
    metres_per_person = view.tallest_column_m / tallest
    css = defs = ""
    for g in range(4):
        share = total[g] / total[g, peak_hour[g]]
        css += (
            _keyframes(f"g{g}", share, "transform:scaleY({})")
            + f".g{g}{{transform:scaleY({kit.num(share[STILL_HOUR - network.DAY_START_HOUR], 3)});animation:g{g}"
            f" {kit.num(SECONDS_PER_LOOP)}s steps({FRAMES_PER_SECOND}) infinite}}"
        )
        defs += (
            f'<linearGradient id="q{g}" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="-130"><stop offset="0"'
            f' stop-color="{GROUPS[g][1]}" stop-opacity=".45"/><stop offset=".25" stop-color="{GROUPS[g][1]}"/><stop offset="1"'
            f' stop-color="{BRIGHT[g]}"/></linearGradient>'
        )
    rows, columns = [], 0
    for row in np.unique(y)[::-1]:
        # every row of cells is drawn around its own base line (local y = 0), so it can grow and shrink as a whole
        members = np.nonzero(y == row)[0]
        _, base_y = view.camera.project(0.0, row)
        if base_y < view.ground or base_y > view.floor:
            continue
        pitch = view.camera.focal * cell_m / view.camera.depth(row)
        bars = []
        for g in range(4):
            path = ""
            for c in members:
                tall = view.camera.column(row, people[g, c, peak_hour[g]] * metres_per_person)
                sx = view.camera.project(x[c], row)[0] + (g - 1.5) * pitch * 0.24
                if tall >= SMALLEST_COLUMN_PX and -4 < sx < view.width + 4:
                    path += f"M{kit.num(sx)} 0v{kit.num(-tall)}"
                    columns += 1
            if path:
                bars.append(
                    f'<g class="g{g}"><path stroke="{GROUPS[g][1]}" stroke-opacity=".16" stroke-width="{kit.num(pitch * .5)}"'
                    f' d="{path}"/><path stroke="url(#q{g})" stroke-width="{kit.num(pitch * .17)}" d="{path}"/></g>'
                )
        if bars:
            rows.append(f'<g transform="translate(0 {kit.num(base_y)})">{"".join(bars)}</g>')
    return (
        defs,
        css,
        rows,
        {
            "columns": columns,
            "people_in_the_fullest_cell": int(tallest),
            "hour_of_exact_height": {GROUPS[g][0]: peak_hour[g] + network.DAY_START_HOUR for g in range(4)},
        },
    )


def _clock(left: float, line: float) -> Tuple[str, str]:
    cell, colon = 50, 28
    hours = [f"{h % 24:02d}" for h in range(network.DAY_START_HOUR, network.DAY_START_HOUR + 24)]
    css = kit.hour_steps("h", SECONDS_PER_LOOP, 24) + "".join(f".h{i}{{animation-delay:{i - 24}s}}" for i in range(24))
    css += kit.hour_steps("m", 1, 4) + "".join(f".m{i}{{animation-delay:{kit.num((i - 4) / 4, 2)}s}}" for i in range(4))
    body = "".join(
        f'<g class="h h{i} motion">{kit.counter("c", hour, left, line, cell, colon)}</g>' for i, hour in enumerate(hours)
    )
    body += "".join(
        f'<g class="m m{i} motion">{kit.counter("c", f"{i * 15:02d}", left + 2 * cell + colon, line, cell, colon)}</g>'
        for i in range(4)
    )
    body += f'<g class="motion">{kit.counter("c", ":", left + 2 * cell, line, cell, colon)}</g>'
    body += f'<g class="still">{kit.counter("c", f"{STILL_HOUR:02d}:00", left, line, cell, colon)}</g>'
    return css, f'<g fill="{kit.TEXT}">{body}</g>'


def _legend(view: Layout) -> str:
    entries, out, k = (
        GROUPS + [("Traffic on main roads", ROAD_LIGHT)],
        [f'<rect y="{view.floor}" width="{view.width}" height="{view.height - view.floor}" fill="{kit.PANEL}"/>'],
        0,
    )
    for row, count in enumerate(view.legend_rows):
        at, y = float(view.name_at[0] + 4), view.floor + 35 + row * 52 + (4 if len(view.legend_rows) > 1 else 0)
        gap = 62 if view.width == kit.WIDE else 44
        for name, colour in entries[k : k + count]:
            out.append(
                f'<circle cx="{kit.num(at + 4)}" cy="{y}" r="5" fill="{colour}"/>'
                if colour == ROAD_LIGHT
                else f'<rect x="{kit.num(at)}" y="{y - 12}" width="8" height="24" rx="4" fill="{colour}"/>'
            )
            out.append(kit.text(name, at + 20, y + 9, 27, kit.TEXT, 400))
            at += 20 + kit.text_width(name, 27) + gap
        k += count
    return "".join(out)


def hero(region, counts, width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    view = LAYOUTS[width]
    road_css, roads, strokes = _traffic(region, counts, view)
    people_defs, people_css, rows, numbers = _people(region, view)
    clock_css, clock = _clock(*view.clock_at)
    ground, floor = view.ground, view.floor
    body = [
        (
            f'<rect y="{ground - 120}" width="{view.width}" height="{floor - ground + 120}" fill="url(#glow)"/><g'
            f' mask="url(#fade)">{"".join(roads)}</g>'
        ),
        *rows,
        kit.text("eqasim-bs", *view.name_at, view.name_size, kit.TEXT, 500),
    ]
    body += [kit.text(line, view.name_at[0] + 4, y, 35, kit.TEXT, 400) for line, y in view.claim]
    body += [clock, _legend(view)]
    defs = (
        people_defs
        + '<linearGradient id="fy" x2="0" y2="1"><stop offset="0" stop-color="#000"/><stop offset=".16" stop-color="#fff"/><stop'
        f' offset="1" stop-color="#fff"/></linearGradient><mask id="fade" maskUnits="userSpaceOnUse" x="0" y="{ground - 6}"'
        f' width="{view.width}" height="{floor - ground + 6}"><rect y="{ground - 6}" width="{view.width}"'
        f' height="{floor - ground + 6}" fill="url(#fy)"/></mask><radialGradient id="glow" cx=".47" cy=".55" r=".6"><stop'
        f' offset="0" stop-color="#26336b" stop-opacity=".75"/><stop offset="1" stop-color="{kit.BACKGROUND}"'
        ' stop-opacity="0"/></radialGradient>'
    )
    description = (
        "Animated view of the Braunschweig region on one simulated weekday: columns show how many residents are at home, at work,"
        " in education or at another activity in each grid cell, and dots move along the main roads with the hourly traffic."
    )
    return (
        kit.document(
            view.width,
            view.height,
            "eqasim-bs",
            description,
            road_css + people_css + clock_css,
            body,
            defs + kit.digits("c", 92, 300),
        ),
        {"road_strokes": strokes, **numbers},
    )
