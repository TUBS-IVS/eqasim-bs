"""Small SVG toolkit for figures that GitHub shows through ``<img>``.

GitHub serves repository SVGs with a content policy that allows inline styles and nothing else: no
script, no external or embedded font, no raster image. Therefore every text is drawn as glyph outlines
(Barlow, SIL Open Font License), motion is CSS ``@keyframes`` only, and every figure is complete without
motion: ``prefers-reduced-motion`` switches all animations off.

Every figure exists twice: WIDE for a README column of 550 to 900 px, PHONE for a column of about 350 px.
Both use the same type sizes in their own coordinates, so text stays at 11 px or more on either screen.
"""

from __future__ import annotations

import functools
import os
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

FONT_DIRECTORY = os.path.join(os.path.dirname(__file__), "fonts")

BACKGROUND, PANEL, LINE = "#070b16", "#0e1630", "#27335a"
TEXT, MUTED = "#eef1f8", "#98a3bd"
HOME, WORK, EDUCATION, OUT, DRIVING = "#ffab3d", "#3fb2ff", "#7dea7a", "#ff5fa8", "#f4f1e6"
OUTSIDE, CENSUS = "#8b7dff", "#22ebff"
NETWORK = "#8b7dff"  # the neural network and what it estimates, in the violet of cleancensus. No figure shows it beside OUTSIDE
WIDE, PHONE = 1280, 720  # width of the drawing area
SMALL, LABEL = 24, 28  # type sizes: axes and notes, values


def num(value: float, digits: int = 1) -> str:
    """Shortest decimal text: 0.50 -> .5, 12.0 -> 12."""
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        return "0"
    return text.replace("0.", ".", 1) if text.startswith(("0.", "-0.")) else text


@functools.lru_cache(maxsize=None)
def _face(weight: int):
    font = TTFont(os.path.join(FONT_DIRECTORY, f"Barlow-{weight}.ttf"))
    return font, font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm


def text_width(content: str, size: float, weight: int = 400, digit_cell: Optional[float] = None) -> float:
    _, glyphs, cmap, em = _face(weight)
    return sum(
        digit_cell * size if digit_cell and c.isdigit() else glyphs[cmap.get(ord(c), ".notdef")].width * size / em for c in content
    )


def text(
    content: str,
    x: float,
    y: float,
    size: float,
    fill: str = TEXT,
    weight: int = 400,
    anchor: str = "start",
    digit_cell: Optional[float] = None,
    extra: str = "",
) -> str:
    """One text line as a single path; ``digit_cell`` (in em) gives digits a fixed advance, so counters do not jump."""
    _, glyphs, cmap, em = _face(weight)
    x -= {"start": 0.0, "middle": 0.5, "end": 1.0}[anchor] * text_width(content, size, weight, digit_cell)
    pen = SVGPathPen(glyphs, ntos=num)
    for char in content:
        name = cmap.get(ord(char))
        if name is None:
            raise ValueError(f"The figure font has no glyph for {char!r} in {content!r}")
        advance = glyphs[name].width * size / em
        cell = digit_cell * size if digit_cell and char.isdigit() else advance
        glyphs[name].draw(TransformPen(pen, (size / em, 0, 0, -size / em, x + (cell - advance) / 2, y)))
        x += cell
    return f'<path fill="{fill}" {extra}d="{pen.getCommands()}"/>'


class Letters:
    """Text like :func:`text`, but every letter is stored once and reused. It keeps a figure with much text small."""

    def __init__(self):
        self.used = {}

    def text(
        self, content: str, x: float, y: float, size: float, fill: str = TEXT, weight: int = 400, anchor: str = "start"
    ) -> str:
        _, glyphs, cmap, em = _face(weight)
        x -= {"start": 0.0, "middle": 0.5, "end": 1.0}[anchor] * text_width(content, size, weight)
        out = []
        for char in content:
            if ord(char) not in cmap:
                raise ValueError(f"The figure font has no glyph for {char!r} in {content!r}")
            if char != " ":
                key = self.used.setdefault((char, size, weight), f"g{len(self.used)}")
                out.append(f'<use href="#{key}" x="{num(x)}"/>')
            x += glyphs[cmap[ord(char)]].width * size / em
        return f'<g fill="{fill}" transform="translate(0 {num(y)})">{"".join(out)}</g>'

    def definitions(self) -> str:
        out = []
        for (char, size, weight), key in self.used.items():
            _, glyphs, cmap, em = _face(weight)
            pen = SVGPathPen(glyphs, ntos=num)
            glyphs[cmap[ord(char)]].draw(TransformPen(pen, (size / em, 0, 0, -size / em, 0, 0)))
            out.append(f'<path id="{key}" d="{pen.getCommands()}"/>')
        return "".join(out)


def label(content: str, x: float, y: float, size: float, weight: int = 500, anchor: str = "start") -> str:
    """Text on top of lines: an outline in the background colour keeps it readable."""
    outline = f'stroke="{BACKGROUND}" stroke-width="7" stroke-linejoin="round" '
    return text(content, x, y, size, BACKGROUND, weight, anchor, extra=outline) + text(content, x, y, size, TEXT, weight, anchor)


def digits(prefix: str, size: float, weight: int = 400) -> str:
    """Definitions ``<prefix>0`` ... ``<prefix>9`` plus comma, colon, point, k and %, drawn at the origin and reused with <use>."""
    _, glyphs, cmap, em = _face(weight)
    out = []
    for char, key in [(str(i), str(i)) for i in range(10)] + [(",", "c"), (":", "k"), (".", "p"), ("k", "t"), ("%", "q")]:
        pen = SVGPathPen(glyphs, ntos=num)
        glyph = glyphs[cmap[ord(char)]]
        glyph.draw(TransformPen(pen, (size / em, 0, 0, -size / em, -glyph.width * size / em / 2, 0)))
        out.append(f'<path id="{prefix}{key}" d="{pen.getCommands()}"/>')
    return "".join(out)


def counter(prefix: str, value: str, x: float, y: float, cell: float, narrow: float) -> str:
    out = []
    for char in value:
        width = narrow if char in ",:. " else cell
        if char != " ":
            key = {",": "c", ":": "k", ".": "p", "k": "t", "%": "q"}.get(char, char)
            out.append(f'<use href="#{prefix}{key}" x="{num(x + width / 2)}" y="{num(y)}"/>')
        x += width
    return "".join(out)


def polyline(points: Sequence[Tuple[float, float]], closed: bool = False, digits_: int = 1) -> str:
    """Relative path data; rounding errors do not add up because deltas are taken between rounded points."""
    p = np.round(np.asarray(points, float), digits_)
    keep = np.r_[True, np.any(np.diff(p, axis=0) != 0, axis=1)]
    p = p[keep]
    if len(p) < 2:
        return ""
    out = [f"M{num(p[0][0], digits_)} {num(p[0][1], digits_)}l"]
    for dx, dy in np.diff(p, axis=0):
        a, b = num(dx, digits_), num(dy, digits_)
        out.append((a if out[-1].endswith("l") or a.startswith("-") else " " + a) + (b if b.startswith("-") else " " + b))
    return "".join(out) + ("z" if closed else "")


def simplify(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Douglas-Peucker without recursion."""
    points = np.asarray(points, float)
    keep = np.zeros(len(points), bool)
    keep[[0, -1]] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        d = points[b] - points[a]
        norm = float(np.hypot(*d))
        rest = points[a + 1 : b] - points[a]
        dist = np.abs(d[0] * rest[:, 1] - d[1] * rest[:, 0]) / norm if norm > 0 else np.hypot(rest[:, 0], rest[:, 1])
        i = int(dist.argmax())
        if dist[i] > tolerance:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return points[keep]


def hour_steps(name: str, seconds: float, count: int = 24) -> str:
    """CSS for ``count`` elements shown one after another; element i needs ``animation-delay: hour_delay(i)``."""
    share = np.floor(100000.0 / count) / 1000  # rounded down: neighbours never show at the same time
    return (
        f"@keyframes {name}{{0%{{opacity:1}}{num(share, 3)}%{{opacity:0}}100%{{opacity:0}}}}"
        f".{name}{{opacity:0;animation:{name} {num(seconds)}s steps(1,end) infinite}}"
    )


def document(width: int, height: float, title: str, description: str, style: str, body: Iterable[str], defs: str = "") -> str:
    """A rounded dark panel; ``still`` marks what is only shown when motion is switched off."""
    rules = (
        style
        + ".still{display:none}@media (prefers-reduced-motion:reduce){*{animation:none!important}"
        ".still{display:inline}.motion{display:none}}"
    )
    radius, size = 20 if width == WIDE else 26, f'width="{width}" height="{num(height)}"'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" {size} viewBox="0 0 {width} {num(height)}" role="img" aria-labelledby="t d">'
        f'<title id="t">{title}</title><desc id="d">{description}</desc><style>{rules}</style>'
        f'<defs><clipPath id="card"><rect {size} rx="{radius}"/></clipPath>{defs}</defs>'
        f'<g clip-path="url(#card)"><rect {size} fill="{BACKGROUND}"/>'
        + "".join(body)
        + "</g></svg>\n"
    )


def strip_layout(width: int, items: int) -> Tuple[float, Tuple[float, float], List[Tuple[float, float]]]:
    """Height of the strip under a figure, baseline of its clock and upper left corner of every counter.

    One row on a wide figure, a grid of two columns with the clock in the first cell on a phone.
    """
    if width == WIDE:
        step = (width - 332) / items
        return 120.0, (44.0, 92.0), [(326 + k * step, 27.0) for k in range(items)]
    step, row = (width - 36) / 2, 104.0
    return 124.0 + items // 2 * row, (34.0, 92.0), [(36 + (k + 1) % 2 * step, 27.0 + (k + 1) // 2 * row) for k in range(items)]


def hud(
    items: List[Tuple[str, str, Sequence[str]]], clock: Sequence[str], width: int, top: float, seconds: float, still: int
) -> Tuple[str, str, str, float]:
    """The strip under a figure: clock and live counters. ``items`` are (label, colour, one value per clock step).

    Returns (defs, css, body, height of the strip); ``still`` is the clock step shown when motion is switched off.
    """
    n = len(clock)
    css = hour_steps("h", seconds, n) + "".join(f".h{i}{{animation-delay:{num(-(n - i) * seconds / n, 3)}s}}" for i in range(n))
    height, (clock_x, clock_y), corners = strip_layout(width, len(items))
    body = [f'<rect y="{num(top)}" width="{width}" height="{num(height + 1)}" fill="{PANEL}"/>']
    for (label, colour, _), (x, y) in zip(items, corners):
        body.append(
            f'<rect x="{num(x)}" y="{num(top + y)}" width="8" height="68" rx="4" fill="{colour}"/>'
            + text(label, x + 23, top + y + 65, 25, MUTED)
        )
    for i in range(n):
        row = f'<g fill="{TEXT}">' + counter("c", clock[i], clock_x, top + clock_y, 48, 27)
        row += (
            "".join(counter("n", values[i], x + 22, top + y + 31, 22, 11) for (_, _, values), (x, y) in zip(items, corners))
            + "</g>"
        )
        body.append(f'<g class="h h{i} motion">{row}</g>')
        if i == still:
            body.append(f'<g class="still">{row}</g>')
    return digits("c", 92, 300) + digits("n", 40, 400), css, "".join(body), height
