"""Figures of the simulated weekday: what the residents do, and when they set off."""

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


def _clock(minute_of_day: int) -> str:
    return f"{minute_of_day // 60 % 24:02d}:{minute_of_day % 60:02d}"


def _hours(left: float, right: float, top: float, bottom: float, every: int) -> str:
    """Hairlines at full hours with the time below."""
    out = []
    for hour in range(6, 27, every):
        px = left + (hour - DAY_START_HOUR) / 24 * (right - left)
        out.append(f'<path stroke="{kit.LINE}" d="M{kit.num(px)} {kit.num(top)}V{kit.num(bottom + 8)}"/>')
        out.append(kit.text(f"{hour % 24:02d}:00", px, bottom + 38, kit.SMALL, kit.MUTED, anchor="middle"))
    return "".join(out)


def _marked(x: float, y: float, content: str, size: float, side: int = 1) -> str:
    """A point on a curve with its value next to it."""
    return (
        f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="6" fill="{kit.TEXT}" stroke="{kit.BACKGROUND}" stroke-width="3"/>'
    ) + kit.label(content, x + side * 16, y - 2, size, anchor="start" if side > 0 else "end")


def activities(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Residents away from home, stacked by what they do. The clock uncovers the day from left to right."""
    names, step = facts["pulse_names"], facts["pulse_step_s"]
    state = {name: _day(region["pulse"][i], step) for i, name in enumerate(names)}
    layers = [
        ("At work", kit.WORK, state["work"]),
        ("In education", kit.EDUCATION, state["education"]),
        ("Other activity", kit.OUT, state["shop"] + state["leisure"] + state["escort"] + state["other"]),
        ("Out of region", kit.OUTSIDE, state["outside"]),
        ("Traveling", kit.DRIVING, _day(region["moving"], step).sum(0)),
    ]
    away = facts["persons"] - state["home"]
    missing = int(np.abs(away - sum(values for _, _, values in layers)).max())
    if missing > facts["persons"] / 1000:
        raise ValueError(f"Up to {missing} residents away from home are in none of the areas")
    wide = width == kit.WIDE
    top, bottom, full, margin = 40, 440 if wide else 410, 720_000, 44 if wide else 34
    x = np.linspace(0, width, len(away))
    y = lambda value: bottom - np.asarray(value) / full * (bottom - top)
    body, defs, lower, edges = [_hours(0, width, top, bottom, 3 if wide else 6)], "", np.zeros(len(x)), []
    for level in (200_000, 400_000, 600_000):  # the labels stand where nobody is on the way yet
        line = float(y(level))
        body.append(
            f'<path stroke="{kit.LINE}" d="M0 {kit.num(line)}H{width}"/>'
            + kit.text(f"{level:,}", margin, line - 10, kit.SMALL, kit.MUTED)
        )
    body.append(kit.text("Residents", margin, float(y(600_000)) - 40, kit.SMALL, kit.MUTED))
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
    # the hours to come stay pale; the cover moves with the clock
    body.append(
        f'<svg width="{width}" height="{bottom + 2}"><g class="sweep motion"><rect width="{width}" height="{bottom + 2}"'
        f' fill="{kit.BACKGROUND}" opacity=".62"/><rect x="-70" width="70" height="{bottom + 2}" fill="url(#beam)"/>'
        f'<path d="M0 0V{bottom + 2}" stroke="{kit.TEXT}" stroke-width="3"/></g></svg>'
    )
    defs += (
        f'<linearGradient id="beam"><stop offset="0" stop-color="{kit.TEXT}" stop-opacity="0"/><stop offset="1"'
        f' stop-color="{kit.TEXT}" stop-opacity=".22"/></linearGradient>'
    )
    peak = int(away.argmax())
    minute = DAY_START_HOUR * 60 + peak * step // 60
    body.append(_marked(float(x[peak]), float(y(lower[peak])), f"{int(away.max()):,} at {_clock(minute)}", kit.LABEL))
    slots = [DAY_START_HOUR + i / 2 for i in range(48)]
    at = lambda values: [f"{float(values[int((h - DAY_START_HOUR) * 3600 // step)]) / 1000:,.0f} k" for h in slots]
    items = [(label, colour, at(values)) for label, colour, values in layers]
    clock = [_clock(int(h * 60)) for h in slots]
    strip_defs, css, strip, strip_height = kit.hud(
        items, clock, width, bottom + 62, SECONDS_PER_LOOP, still=clock.index(STILL_TIME)
    )
    css += (
        f"@keyframes sweep{{to{{transform:translateX({width}px)}}}}.sweep{{animation:sweep {kit.num(SECONDS_PER_LOOP)}s linear"
        " infinite}"
    )
    numbers = {"residents": facts["persons"], "peak_away_from_home": int(away.max()), "peak_away_minute_of_day": minute}
    description = (
        "Stacked areas over one simulated weekday: residents at work, in education, at other activities, out of the region and"
        " traveling, with a running clock and the number of residents per area."
    )
    return (
        kit.document(
            width,
            bottom + 62 + strip_height,
            "Activities of the residents over the day",
            description,
            css,
            body + [strip],
            defs + strip_defs,
        ),
        numbers,
    )


def departures(region, facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Departures per purpose of the destination as a ridgeline; one dot per curve rides along with the clock.

    Every curve is scaled to its own maximum: the figure shows when people set off. The number of trips stands beside it.
    """
    names, step = facts["pulse_names"], facts["pulse_step_s"]
    rows = [
        ("Work", "work", kit.WORK),
        ("Education", "education", kit.EDUCATION),
        ("Escorting", "escort", kit.OUT),
        ("Shopping", "shop", kit.OUT),
        ("Leisure", "leisure", kit.OUT),
        ("Home", "home", kit.HOME),
    ]
    wide = width == kit.WIDE
    left, right, first, gap, amplitude, every = (280, 1236, 118, 106, 78, 3) if wide else (34, 686, 158, 144, 72, 6)
    bottom = first + gap * (len(rows) - 1)
    data = _smooth(np.stack([_day(region["departures"][names.index(key)], step)[:-1] for _, key, _ in rows]), 9)
    x = np.linspace(left, right, data.shape[1])
    body, numbers, css, defs = [_hours(left, right, 28, bottom, every)], {}, "", ""
    seconds, riders = SECONDS_PER_LOOP / 2, []
    for i, (label, key, colour) in enumerate(rows):
        base = first + i * gap
        height_px = data[i] / data[i].max() * amplitude
        line = kit.simplify(np.c_[x, base - height_px], 0.25)
        area = kit.polyline(np.r_[line, [[right, base], [left, base]]], True)
        defs += (
            f'<linearGradient id="g{i}" gradientUnits="userSpaceOnUse" x1="0" y1="{base - amplitude}" x2="0" y2="{base}"><stop'
            f' offset="0" stop-color="{colour}" stop-opacity=".85"/><stop offset="1" stop-color="{colour}" stop-opacity=".05"/>'
            "</linearGradient>"
        )
        body.append(
            f'<path stroke="{kit.LINE}" d="M{left} {base}H{right}"/><path fill="url(#g{i})" d="{area}"/>'
            f'<path fill="none" stroke="{colour}" stroke-width="2.5" stroke-linejoin="round"'
            f' d="{kit.polyline(line)}"/>'
        )
        trips, peak = int(region["departures"][names.index(key)].sum()), int(data[i].argmax())
        minute = DAY_START_HOUR * 60 + peak * step // 60
        numbers[f"departures_{key}"], numbers[f"peak_{key}_minute_of_day"] = trips, minute
        if wide:
            body.append(
                kit.text(label, 44, base - 32, 30, kit.TEXT, 500) + kit.text(f"{trips:,} trips", 44, base, kit.SMALL, kit.MUTED)
            )
        else:
            body.append(
                kit.label(label, left, base - amplitude - 34, 30)
                + kit.text(f"{trips:,} trips", right, base - amplitude - 34, 26, kit.MUTED, anchor="end")
            )
        body.append(_marked(float(x[peak]), base - amplitude, _clock(minute), kit.SMALL if wide else 26))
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
            f' cy="{base}" r="5.5" fill="{kit.TEXT}"/></g>'
        )
    body.append(
        f'<path class="cursor motion" stroke="{kit.TEXT}" stroke-opacity=".35" stroke-width="2" d="M{left} 28V{bottom}"/>'
        + "".join(riders)
    )
    css += (
        f"@keyframes cursor{{to{{transform:translateX({right - left}px)}}}}.cursor{{animation:cursor {kit.num(seconds)}s linear"
        " infinite}"
    )
    numbers["trips_not_shown"] = int(region["departures"].sum()) - sum(numbers[f"departures_{key}"] for _, key, _ in rows)
    description = "One curve per trip purpose shows the departures over the simulated weekday; the time of the maximum is marked."
    return kit.document(width, bottom + 66, "Departure times by trip purpose", description, css, body, defs), numbers
