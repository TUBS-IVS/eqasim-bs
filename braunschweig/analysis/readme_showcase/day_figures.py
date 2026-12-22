"""Figures of the simulated day: the pulse of the region and the departures by purpose."""

from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import svgkit as kit
from braunschweig.analysis.readme_showcase.network import DAY_START_HOUR

SECONDS_PER_LOOP = 24.0
STILL_TIME = "11:00"  # shown when motion is switched off


def _day(series: np.ndarray, step_s: int) -> np.ndarray:
    """03:00 to 27:00; times after midnight stay in the same simulated day."""
    first = DAY_START_HOUR * 3600 // step_s
    return series[..., first : first + 86400 // step_s + 1]


def _smooth(series: np.ndarray, width: int) -> np.ndarray:
    pad = np.pad(series.astype(float), [(0, 0)] * (series.ndim - 1) + [(width // 2, width // 2)], mode="edge")
    kernel = np.hanning(width + 2)[1:-1]
    return np.apply_along_axis(lambda row: np.convolve(row, kernel / kernel.sum(), "valid"), -1, pad)


def _hours(left: float, right: float, line: float, top: float, bottom: float, every: int) -> str:
    out = []
    for hour in range(6, 27, every):
        px = left + (hour - DAY_START_HOUR) / 24 * (right - left)
        out.append(f'<path stroke="{kit.LINE}" stroke-opacity=".7" d="M{kit.num(px)} {kit.num(top)}V{kit.num(bottom)}"/>')
        out.append(kit.text(f"{hour % 24:02d}:00", px, line, 25, kit.MUTED, anchor="middle"))
    return "".join(out)


def pulse(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Where the residents are, minute by minute; the clock uncovers the day from left to right."""
    names, step = facts["pulse_names"], facts["pulse_step_s"]
    state = {name: _day(region["pulse"][i], step) for i, name in enumerate(names)}
    moving = _day(region["moving"], step)
    on_the_way = sum(moving[i] for i, mode in enumerate(facts["modes"]) if mode != "outside")
    layers = [
        ("at work", kit.WORK, state["work"]),
        ("learning", kit.EDUCATION, state["education"]),
        ("out and about", kit.OUT, state["shop"] + state["leisure"] + state["escort"] + state["other"]),
        ("on the way", kit.DRIVING, on_the_way),
    ]
    top, bottom = 34, 420 if width == kit.WIDE else 390
    x = np.linspace(0, width, len(on_the_way))
    peak = float(sum(values for _, _, values in layers).max())
    y = lambda value: bottom - value / (peak * 1.03) * (bottom - top)
    body, defs, lower, edges = [_hours(0, width, bottom + 36, top, bottom, 3 if width == kit.WIDE else 6)], "", np.zeros(len(x)), []
    for i, (_, colour, values) in enumerate(layers):
        upper = lower + _smooth(values[None], 5)[0]
        edge = kit.simplify(np.c_[x, y(upper)], 0.3)
        area = np.r_[edge, kit.simplify(np.c_[x, y(lower)], 0.3)[::-1]]
        defs += (
            f'<linearGradient id="a{i}" gradientUnits="userSpaceOnUse" x1="0" y1="{top}" x2="0" y2="{bottom}"><stop offset="0"'
            f' stop-color="{colour}"/><stop offset="1" stop-color="{colour}" stop-opacity=".38"/></linearGradient>'
        )
        body.append(f'<path fill="url(#a{i})" d="{kit.polyline(area, True)}"/>')
        edges.append(f'<path fill="none" stroke="{kit.BACKGROUND}" stroke-width="3" d="{kit.polyline(edge)}"/>')
        lower = upper
    body += edges
    # the part of the day that has not happened yet lies in the dark; the cover moves with the clock
    body.append(
        f'<svg width="{width}" height="{bottom + 2}"><g class="sweep motion"><rect width="{width}" height="{bottom + 2}"'
        f' fill="{kit.BACKGROUND}" opacity=".78"/><rect x="-70" width="70" height="{bottom + 2}" fill="url(#beam)"/><path d="M0'
        f' 0V{bottom + 2}" stroke="#fff" stroke-width="3"/></g></svg>'
    )
    defs += (
        '<linearGradient id="beam"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff"'
        ' stop-opacity=".22"/></linearGradient>'
    )
    slots = [DAY_START_HOUR + i / 2 for i in range(48)]
    at = lambda values, hour: f"{float(values[int((hour - DAY_START_HOUR) * 3600 // step)]) / 1000:,.0f} k"
    items = [("at home", kit.HOME, [at(state["home"], h) for h in slots])] + [
        (label, colour, [at(values, h) for h in slots]) for label, colour, values in layers
    ]
    clock = [f"{int(h) % 24:02d}:{int(h % 1 * 60):02d}" for h in slots]
    strip_defs, css, strip, strip_height = kit.hud(
        items, clock, width, bottom + 60, SECONDS_PER_LOOP, still=clock.index(STILL_TIME)
    )
    body.append(strip)
    css += (
        f"@keyframes sweep{{to{{transform:translateX({width}px)}}}}.sweep{{animation:sweep {kit.num(SECONDS_PER_LOOP)}s linear"
        " infinite}"
    )
    away = facts["persons"] - state["home"]
    numbers = {
        "residents": facts["persons"],
        "peak_away_from_home": int(away.max()),
        "peak_away_minute_of_day": int(DAY_START_HOUR * 60 + away.argmax() * step // 60),
    }
    description = (
        "Stacked areas over one simulated weekday: residents at work, learning, out and about, and on the way, with a running clock"
        " and live counts."
    )
    return (
        kit.document(width, bottom + 60 + strip_height, "The pulse of the region", description, css, body, defs + strip_defs),
        numbers,
    )


def departures(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Departures per purpose of the destination as a ridgeline; one dot per curve rides along with the clock.

    Every curve has its own vertical scale: the figure shows when people set off, not how many.
    """
    names, step = facts["pulse_names"], facts["pulse_step_s"]
    rows = [
        ("to work", "work", kit.WORK),
        ("to learn", "education", kit.EDUCATION),
        ("to bring someone", "escort", kit.OUT),
        ("to shop", "shop", kit.OUT),
        ("for leisure", "leisure", kit.OUT),
        ("back home", "home", kit.HOME),
    ]
    wide = width == kit.WIDE
    left, right, first, gap, amplitude, every = (296, 1244, 134, 86, 112, 3) if wide else (36, 684, 150, 132, 84, 6)
    bottom = first + gap * (len(rows) - 1)
    height = bottom + (76 if wide else 72)
    data = _smooth(np.stack([_day(region["departures"][names.index(key)], step)[:-1] for _, key, _ in rows]), 9)
    x = np.linspace(left, right, data.shape[1])
    body, numbers, css, defs = [_hours(left, right, height - 28, 26, bottom + 6, every)], {}, "", ""
    seconds = SECONDS_PER_LOOP / 2
    riders = []
    for i, (label, key, colour) in enumerate(rows):
        base = first + i * gap
        height_px = data[i] / data[i].max() * amplitude
        line = kit.simplify(np.c_[x, base - height_px], 0.25)
        area = kit.polyline(np.r_[line, [[right, base], [left, base]]], True)
        defs += (
            f'<linearGradient id="g{i}" gradientUnits="userSpaceOnUse" x1="0" y1="{base - amplitude}" x2="0" y2="{base}"><stop'
            f' offset="0" stop-color="{colour}" stop-opacity=".85"/><stop offset="1" stop-color="{colour}"'
            ' stop-opacity=".05"/></linearGradient>'
        )
        body.append(
            f'<path fill="{kit.BACKGROUND}" d="{area}"/><path fill="url(#g{i})" d="{area}"/>'
            f'<path fill="none" stroke="{colour}" stroke-width="2.5" stroke-linejoin="round" d="{kit.polyline(line)}"/>'
        )
        body.append(
            kit.text(label, left - 28, base - 6, 31, kit.TEXT, anchor="end")
            if wide
            else kit.text(label, left, base - amplitude - 14, 29, kit.TEXT)
        )
        stops = np.linspace(left, right, 97)
        rise = np.interp(stops, x, height_px)
        css += (
            f"@keyframes r{i}{{"
            + "".join(
                f"{kit.num(j / 96 * 100, 2)}%{{transform:translate({kit.num(px - left)}px,{kit.num(-h)}px)}}"
                for j, (px, h) in enumerate(zip(stops, rise))
            )
            + f"}}.r{i}{{animation:r{i} {kit.num(seconds)}s linear infinite}}"
        )
        riders.append(
            f'<g class="r{i} motion"><circle cx="{left}" cy="{base}" r="11" fill="{colour}" opacity=".35"/><circle cx="{left}"'
            f' cy="{base}" r="5" fill="#fff"/></g>'
        )
        numbers[f"departures_{key}"] = int(region["departures"][names.index(key)].sum())
        numbers[f"peak_{key}_minute_of_day"] = int(DAY_START_HOUR * 60 + data[i].argmax() * step // 60)
    body.append(
        f'<path class="cursor motion" stroke="#fff" stroke-opacity=".35" stroke-width="2" d="M{left} 26V{bottom + 6}"/>'
        + "".join(riders)
    )
    css += (
        f"@keyframes cursor{{to{{transform:translateX({right - left}px)}}}}.cursor{{animation:cursor {kit.num(seconds)}s linear"
        " infinite}"
    )
    description = (
        "One curve per purpose shows when people set off: to work, to learn, to bring someone, to shop, for leisure and back home."
    )
    return kit.document(width, height, "When people set off", description, css, body, defs), numbers
