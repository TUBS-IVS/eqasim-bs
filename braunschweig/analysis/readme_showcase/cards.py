"""Overview cards of the README: one animated picture, a title and one sentence per part of the model and per repository.

A card is a file of its own, so the README can link each one to its method page and the cards flow into as many columns as fit.
The cards ``repo-...`` also stand in the README of cleancensus, which shows the files of this repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import svgkit as kit

ICON = 144
QUIET, HOUSE = "#5a6896", "#1f2947"


def _loop(name: str, steps: str, timing: str, extra: str = "") -> str:
    return f"@keyframes {name}{{{steps}}}.{name}{{{extra}animation:{name} {timing} infinite}}"


def people() -> Tuple[str, str]:
    """A census grid fills up with residents."""
    css = _loop(
        "p",
        "0%,8%{opacity:.16;transform:scale(.55)}20%,78%{opacity:1;transform:none}92%,100%{opacity:.16;transform:scale(.55)}",
        "6s ease-in-out both",
        "transform-box:fill-box;transform-origin:center;",
    )
    order = [12, 7, 13, 17, 11, 6, 8, 18, 16, 2, 14, 22, 10, 1, 3, 19, 23, 21, 15, 5, 9, 0, 4, 24, 20]
    size = [5.3, 5.7, 7.4, 5.7, 4.9, 5.7, 8.2, 9, 7.4, 5.7, 6.6, 9, 9.8, 9, 6.6, 5.3, 7.4, 9, 7.4, 5.7, 4.9, 5.7, 6.6, 5.7, 4.9]
    return css, "".join(
        f'<circle class="p" style="animation-delay:{kit.num(order.index(i) * .09, 2)}s" cx="{28 + i % 5 * 22}"'
        f' cy="{28 + i // 5 * 22}" r="{size[i]}" fill="{kit.HOME}"/>'
        for i in range(25)
    )


def homes() -> Tuple[str, str]:
    """Lights go on in a house."""
    css = _loop("w", "0%,100%{fill:#2a3355}12%,70%{fill:#ffab3d}82%{fill:#2a3355}", "7s steps(1,end) both", "fill:#ffab3d;")
    body = (
        f'<path fill="{HOUSE}" d="M34 122V54L72 26l38 28v68z"/><path fill="none" stroke="{QUIET}" stroke-width="5"'
        ' stroke-linecap="round" stroke-linejoin="round" d="M24 60L72 24l48 36M22 122h100"/>'
    )
    delay = [0, 1.4, 0.6, 2.1, 0.3, 1.7]
    return css, body + "".join(
        f'<rect class="w" style="animation-delay:{delay[i]}s" x="{47 + i % 3 * 19}" y="{64 + i // 3 * 24}" width="12" height="15"'
        ' rx="2"/>'
        for i in range(6)
    )


def work() -> Tuple[str, str]:
    """Streams of people from their homes to a place of work."""
    css = _loop("s", "to{stroke-dashoffset:-25}", "1.6s linear", "stroke-dasharray:0 25;")
    body = (
        f'<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="28" y1="104" x2="112" y2="40"><stop stop-color="{kit.HOME}"/>'
        f'<stop offset="1" stop-color="{kit.WORK}"/></linearGradient>'
    )
    for path, width in (("M30 108C36 58 66 38 112 40", 5), ("M30 70C48 44 74 34 112 40", 3.4), ("M66 116C64 84 80 56 112 40", 3.4)):
        body += (
            f'<path fill="none" stroke="url(#g)" stroke-opacity=".55" stroke-width="{width}" stroke-linecap="round"'
            f' d="{path}"/><path class="s" pathLength="100" fill="none" stroke="#fff" stroke-width="{width + 2.4}"'
            f' stroke-linecap="round" d="{path}"/>'
        )
    body += "".join(f'<circle cx="{x}" cy="{y}" r="8" fill="{kit.HOME}"/>' for x, y in ((30, 108), (30, 70), (66, 116)))
    return css, body + f'<rect x="97" y="25" width="30" height="30" rx="7" fill="{kit.WORK}"/>'


def learning() -> Tuple[str, str]:
    """A graduation cap with a swinging tassel."""
    css = _loop(
        "t", "0%,100%{transform:rotate(-13deg)}50%{transform:rotate(13deg)}", "2.8s ease-in-out", "transform-origin:112px 63px;"
    ) + _loop("b", "0%,100%{transform:none}50%{transform:translateY(-4px)}", "2.8s ease-in-out")
    return (
        css,
        (
            f'<g class="b"><path fill="#4fae55" d="M42 74v24c0 9 13 16 30 16s30-7 30-16V74L72 88z"/><path fill="{kit.EDUCATION}"'
            ' d="M72 34l56 27-56 27-56-27z"/><g class="t"><path fill="none" stroke="#fff" stroke-width="3.5"'
            ' stroke-linecap="round" d="M112 63v32"/><circle cx="112" cy="99" r="5.5" fill="#fff"/></g></g>'
        ),
    )


def errands() -> Tuple[str, str]:
    """A trip chain grows from place to place and ends at home."""
    css = _loop(
        "l",
        "0%{stroke-dashoffset:100}60%,88%{stroke-dashoffset:0;opacity:1}96%,100%{stroke-dashoffset:0;opacity:0}",
        "6s linear both",
        "stroke-dasharray:100 100;",
    ) + _loop(
        "k",
        "0%{transform:scale(0)}6%{transform:scale(1.25)}10%,84%{transform:scale(1)}94%,100%{transform:scale(0)}",
        "6s ease-out both",
        "transform-box:fill-box;transform-origin:center;",
    )
    places = [(30, 112), (44, 52), (92, 34), (112, 82), (72, 100)]
    chain = "M" + "L".join(f"{x} {y}" for x, y in places) + "z"
    legs = np.hypot(*np.diff(np.array(places + places[:1], float), axis=0).T)
    reached = np.r_[0, np.cumsum(legs)[:-1]] / legs.sum() * 3.6
    line = f'fill="none" stroke="{kit.OUT}" stroke-width="5" stroke-linejoin="round" d="{chain}"'
    body = f'<path stroke-opacity=".22" {line}/><path class="l" pathLength="100" stroke-linecap="round" {line}/>'
    return css, body + "".join(
        f'<circle class="k" style="animation-delay:{kit.num(t, 2)}s" cx="{x}" cy="{y}" r="{9.5 if i else 11}"'
        f' fill="{"#fff" if i else kit.HOME}"/>'
        for i, ((x, y), t) in enumerate(zip(places, reached))
    )


def day() -> Tuple[str, str]:
    """A day as a ring: home, work, out, home; the hand goes round once."""
    css = _loop("h", "to{transform:rotate(360deg)}", "8s linear", "transform-origin:72px 72px;")
    turn, body, begin = 2 * np.pi * 46, "", 0.0
    for share, colour in ((0.30, kit.HOME), (0.36, kit.WORK), (0.16, kit.OUT), (0.18, kit.HOME)):
        body += (
            f'<circle cx="72" cy="72" r="46" fill="none" stroke="{colour}" stroke-width="13"'
            f' stroke-dasharray="{kit.num(share * turn - 5)} {kit.num(turn)}" stroke-dashoffset="{kit.num(-begin * turn - 2.5)}"'
            ' transform="rotate(-90 72 72)"/>'
        )
        begin += share
    return (
        css,
        body
        + '<path class="h" stroke="#fff" stroke-width="5" stroke-linecap="round" d="M72 72V38"/><circle cx="72" cy="72" r="6"'
        ' fill="#fff"/>',
    )


def cars() -> Tuple[str, str]:
    """A car on the move."""
    css = (
        _loop("r", "to{transform:rotate(360deg)}", "1.1s linear", "transform-box:fill-box;transform-origin:center;")
        + _loop("u", "0%,100%{transform:none}50%{transform:translateY(-1.8px)}", ".55s ease-in-out")
        + _loop("d", "to{stroke-dashoffset:-36}", ".5s linear", "stroke-dasharray:20 16;")
    )
    wheels = "".join(
        f'<g class="r"><circle cx="{x}" cy="96" r="13" fill="{kit.BACKGROUND}" stroke="#dfe6f7" stroke-width="5"/>'
        f'<path stroke="#dfe6f7" stroke-width="3" d="M{x - 9} 96h18M{x} 87v18"/></g>'
        for x in (46, 102)
    )
    return (
        css,
        (
            f'<path class="d" stroke="{QUIET}" stroke-width="4" stroke-linecap="round" d="M150 116H-10"/><g class="u"><path'
            f' fill="{kit.EDUCATION}" d="M20 92V78c0-6 4-10 10-11l12-2 15-17c3-3 6-5 11-5h22c5 0 9 2 12 6l12 17 6 2c5 2 8 5 8'
            f' 11v13z"/><path fill="{kit.BACKGROUND}" d="M54 65l10-12c2-2 4-3 6-3h4v15zM81 50h9c3 0 5 1 7 3l8 12H81z"/></g>{wheels}'
        ),
    )


def border() -> Tuple[str, str]:
    """Traffic enters and leaves the region."""
    css = _loop("i", "to{stroke-dashoffset:-50}", "2.4s linear", "stroke-dasharray:0 50;")
    body = f'<circle cx="72" cy="72" r="33" fill="{kit.OUTSIDE}" fill-opacity=".22" stroke="{kit.OUTSIDE}" stroke-width="5"/>'
    for i, angle in enumerate(np.radians([20, 95, 160, 232, 305])):
        ends = [(72 + r * np.cos(angle), 72 + r * np.sin(angle)) for r in (78, 10)]
        (x0, y0), (x1, y1) = ends if i % 2 == 0 else ends[::-1]
        path = f"M{kit.num(x0)} {kit.num(y0)}L{kit.num(x1)} {kit.num(y1)}"
        body += (
            f'<path stroke="{kit.OUTSIDE}" stroke-opacity=".45" stroke-width="3.5" d="{path}"/><path class="i"'
            f' style="animation-delay:{kit.num(-i * .5)}s" pathLength="100" stroke="#fff" stroke-width="9" stroke-linecap="round"'
            f' d="{path}"/>'
        )
    return css, body


def harmonized_cells() -> Tuple[str, str]:
    """Flickering census cells become steady from the left to the right."""
    css = _loop("m", "0%,10%{opacity:0}20%,84%{opacity:1}94%,100%{opacity:0}", "6s linear both") + _loop(
        "n", "0%,100%{opacity:.75}50%{opacity:.25}", "1.3s ease-in-out"
    )
    body = ""
    for i in range(25):
        x, y, full = 23 + i % 5 * 20.5, 23 + i // 5 * 20.5, (0.35, 0.6, 1.0, 0.8, 0.5)[(i * i + 3 * (i // 5)) % 5]
        cell = f'x="{kit.num(x)}" y="{kit.num(y)}" width="16" height="16" rx="3"'
        body += (
            f'<rect class="n" style="animation-delay:{kit.num(-.37 * (i * 7 % 11), 2)}s" {cell} fill="{QUIET}"/><g class="m"'
            f' style="animation-delay:{kit.num(i % 5 * .28, 2)}s"><rect {cell} fill="{kit.BACKGROUND}"/><rect {cell}'
            f' fill="{kit.CENSUS}" fill-opacity="{full}"/></g>'
        )
    return css, body


def chosen_households() -> Tuple[str, str]:
    """Households of the survey move into a census cell."""
    css = _loop(
        "e",
        "0%{transform:translate(var(--x),var(--y));opacity:0}12%{opacity:1}34%,86%{transform:none;opacity:1}"
        "96%,100%{transform:none;opacity:0}",
        "6s cubic-bezier(.3,.7,.3,1) both",
    )
    body = (
        f'<rect x="34" y="34" width="76" height="76" rx="9" fill="{kit.CENSUS}" fill-opacity=".1" stroke="{kit.CENSUS}"'
        ' stroke-width="5"/>'
    )
    members = {1: [(0, 0)], 2: [(-7, 2), (7, -2)], 3: [(-7, 5), (7, 5), (0, -7)], 4: [(-7, -7), (7, -7), (-7, 7), (7, 7)]}
    for k, (x, y, size, far) in enumerate(
        ((54, 56, 4, (70, -40)), (90, 53, 2, (60, 20)), (90, 86, 3, (70, 50)), (62, 92, 1, (-60, 50)), (51, 78, 1, (-60, -30)))
    ):
        dots = "".join(f'<circle cx="{x + a}" cy="{y + b}" r="5.6"/>' for a, b in members[size])
        body += (
            f'<g class="e" fill="{kit.HOME}"'
            f' style="--x:{far[0]}px;--y:{far[1]}px;animation-delay:{kit.num(.4 * k, 1)}s">{dots}</g>'
        )
    return css, body


def stacked_maps() -> Tuple[str, str]:
    """Light rises through the maps of the census, of 2025 and of the synthetic population."""
    css = _loop("o", "to{stroke-dashoffset:-32}", "1.5s linear", "stroke-dasharray:7 25;")
    body = ""
    for k, (y, colour) in enumerate(((106, kit.CENSUS), (76, kit.NETWORK), (46, kit.HOME))):
        body += (
            f'<path fill="{kit.BACKGROUND}" fill-opacity=".8" stroke="{colour}" stroke-width="3.5" stroke-linejoin="round" d="M24'
            f' {y}L72 {y - 18}L120 {y}L72 {y + 18}z"/><path fill="{colour}" fill-opacity=".3" d="M40 {y}L72 {y - 12}L104 {y}L72'
            f' {y + 12}z"/>'
        )
        if k < 2:
            light = "".join(f"M{x} {y + d}V{y - 30 + d}" for x, d in ((44, 0), (58, 6), (72, -4), (86, 5), (100, 0)))
            body += (
                f'<path class="o" style="animation-delay:{kit.num(-.6 * k, 1)}s" fill="none" stroke="#fff" stroke-width="3.5"'
                f' stroke-linecap="round" d="{light}"/>'
            )
    towers = "".join(
        f'<path fill="{kit.HOME}" d="M{x} {y}v{-h}h9v{h}z"/><path fill="#a8651a" d="M{x + 9} {y}v{-h}h4v{h}z"/>'
        for x, y, h in ((54, 45, 12), (70, 41, 21), (64, 55, 9), (84, 49, 14))
    )
    return css, body + towers


def simulated_roads() -> Tuple[str, str]:
    """Cars on crossing roads."""
    css = _loop("j", "to{stroke-dashoffset:-50}", "2.2s linear", "stroke-dasharray:0 25;")
    roads = (
        "M-6 98C34 96 52 78 72 60S112 30 152 34",
        "M30 -6C34 34 52 52 72 60S104 96 112 152",
        "M-6 40C22 44 50 52 72 60S124 78 152 104",
    )
    body = "".join(f'<path fill="none" stroke="#1d2a57" stroke-width="13" d="{road}"/>' for road in roads)
    body += "".join(
        f'<path class="j" style="animation-delay:{kit.num(-.5 * k, 1)}s" pathLength="100" fill="none" stroke="{colour}"'
        f' stroke-width="7.5" stroke-linecap="round" d="{road}"/>'
        for k, (road, colour) in enumerate(zip(roads, (kit.DRIVING, kit.HOME, kit.WORK)))
    )
    return css, body + f'<circle cx="72" cy="60" r="9" fill="{kit.BACKGROUND}" stroke="{kit.DRIVING}" stroke-width="4"/>'


CARDS: Dict[str, Tuple[Callable[[], Tuple[str, str]], str, str]] = {
    "people": (people, "Population", "Survey households fitted to census cells of 100 m"),
    "homes": (homes, "Home locations", "Addresses in mapped residential buildings"),
    "work": (work, "Workplaces", "Gravity model fitted to commuter flows"),
    "learning": (learning, "Education", "Day care centers, schools and universities"),
    "errands": (errands, "Other activities", "Shopping and leisure based on surveyed trip distances"),
    "day": (day, "Daily plans", "Activity chains from the travel survey"),
    "cars": (cars, "Household cars", "Brand, fuel, age and power from registration data"),
    "border": (border, "External traffic", "Commuters, students and trucks from outside"),
    "repo-cleancensus": (harmonized_cells, "cleancensus", "Census cells that agree, and where people live in 2025"),
    "repo-populationsim": (chosen_households, "PopulationSim", "Survey households that fit the residents of a cell"),
    "repo-eqasim-bs": (stacked_maps, "eqasim-bs", "Homes, workplaces, cars and plans of all residents"),
    "repo-eqasim-java-bs": (simulated_roads, "eqasim-java-bs", "Weekday of the region, simulated with MATSim"),
}


@dataclass(frozen=True)
class _Layout:
    """Measures in drawing units; the card is shown at half its size."""

    width: int
    height: int
    margin: int
    icon: int
    title_size: float
    text_size: float
    lines: int


LAYOUTS = {kit.WIDE: _Layout(400, 334, 28, 144, 34, 26, 2), kit.PHONE: _Layout(316, 318, 22, 116, 30, 24.5, 3)}


def _wrap(content: str, size: float, width: float) -> List[str]:
    lines = [""]
    for word in content.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and kit.text_width(longer, size) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def card(name: str, width: int = kit.WIDE) -> str:
    draw, title, sentence = CARDS[name]
    layout = LAYOUTS[width]
    css, icon = draw()
    room = layout.width - 2 * layout.margin
    lines = _wrap(sentence, layout.text_size, room)
    if len(lines) > layout.lines or kit.text_width(title, layout.title_size, 500) > room:
        raise ValueError(f"The text of card {name!r} does not fit: {title!r}, {lines}")
    line = layout.margin + layout.icon + layout.title_size + 22
    words = kit.text(title, layout.margin, line, layout.title_size, kit.TEXT, 500)
    words += "".join(
        kit.text(part, layout.margin, line + (i + 1) * layout.text_size * 1.3 + 6, layout.text_size, kit.MUTED)
        for i, part in enumerate(lines)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{layout.width // 2}" height="{layout.height // 2}" viewBox="0 0'
        f' {layout.width} {layout.height}" role="img" aria-labelledby="t d"><title id="t">{title}</title><desc'
        f' id="d">{sentence}</desc><style>{css}@media'
        f' (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}</style><defs><clipPath id="c"><rect width="{ICON}"'
        f' height="{ICON}" rx="30"/></clipPath></defs><rect width="{layout.width}" height="{layout.height}" rx="26"'
        f' fill="{kit.PANEL}"/><g transform="translate({layout.margin} {layout.margin}) scale({kit.num(layout.icon / ICON, 3)})"'
        f' clip-path="url(#c)"><rect width="{ICON}" height="{ICON}" fill="{kit.BACKGROUND}"/>{icon}</g>{words}</svg>\n'
    )
