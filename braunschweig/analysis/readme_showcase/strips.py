"""The number strip and the terminal: both show figures of the reference run."""

from __future__ import annotations

import functools
import os
from typing import Dict, List, Tuple

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

from braunschweig.analysis.readme_showcase import svgkit as kit

MONOSPACE_FONT = os.path.join(os.path.dirname(__file__), "..", "poster", "fonts", "SpaceMono-Regular.ttf")

COMMAND = ("$ python scripts/run_synpp.py configs/base_bs.yml \\", "      configs/overlays/test_100pct.yml")
PHONE_COMMAND = ("$ python scripts/run_synpp.py \\", "    configs/base_bs.yml \\", "    configs/overlays/test_100pct.yml")
STEPS = (
    ("braunschweig.popsim.completed_donor", "Preparation of the survey data"),
    ("braunschweig.popsim.stage", "Population synthesis"),
    ("braunschweig.popsim.trips_stage", "Assignment of daily plans"),
    ("braunschweig.freight.extraction", "Extraction of freight traffic"),
    ("braunschweig.synthesis.incommuters", "Synthesis of the in-commuters"),
    ("braunschweig.matsim.simulation.prepare", "Routing of the initial plans"),
    ("matsim.simulation.run", "Simulation, {iterations} iterations"),
    ("braunschweig.analysis.analysis_suite", "Analysis of the results"),
)


def numbers(facts: dict, width: int = kit.WIDE) -> Tuple[str, Dict[str, int]]:
    """Counters that roll to their value, rest, and roll again. One row on the wide figure, two columns on a phone."""
    items = [
        (facts["persons"], "residents"),
        (facts["households"], "households"),
        (sum(district["n"] for district in facts["cars_kreis"].values()), "household cars"),
        (facts["trips_residents"], "trips on one weekday"),
    ]
    columns = len(items) if width == kit.WIDE else 2
    rows, row_height = -(-len(items) // columns), 196 if width == kit.WIDE else 176
    height, size, cell, comma, digit_height, seconds = rows * row_height, 60, 34.0, 16.0, 70, 16
    step = width / columns
    css = (
        "@keyframes roll{0%{transform:translateY(0)}14%,94%{transform:var(--to)}100%{transform:translateY(0)}}"
        f".roll{{animation:roll {seconds}s cubic-bezier(.16,.84,.24,1) infinite both}}"
    )
    body: List[str] = []
    for k, (value, label) in enumerate(items):
        content = f"{value:,}"
        column, row = k % columns, k // columns
        line = row * row_height + row_height / 2 - 4
        x = column * step + (step - sum(comma if c == "," else cell for c in content)) / 2
        if column:
            body.append(
                f'<path stroke="{kit.LINE}" stroke-width="2" d="M{kit.num(column * step)}'
                f' {row * row_height + 40}v{row_height - 80}"/>'
            )
        elif row:
            body.append(f'<path stroke="{kit.LINE}" stroke-width="2" d="M40 {row * row_height}H{width - 40}"/>')
        for i, char in enumerate(content):
            if char == ",":
                body.append(f'<use href="#nc" x="{kit.num(x + comma / 2)}" y="{kit.num(line)}" fill="{kit.TEXT}"/>')
                x += comma
                continue
            # every second digit makes one extra turn, so the wheels do not move in step
            turns = int(char) + (10 if i % 2 else 0)
            wheel = "".join(f'<use href="#n{j % 10}" y="{-j * digit_height}"/>' for j in range(turns + 1))
            to = f"translateY({turns * digit_height}px)"
            body.append(
                f'<svg x="{kit.num(x)}" y="{kit.num(line - 56)}" width="{kit.num(cell)}" height="{digit_height}"><g'
                f' transform="translate({kit.num(cell / 2)} 56)" fill="{kit.TEXT}"><g class="roll"'
                f' style="--to:{to};transform:{to};animation-delay:{kit.num(i * .07 + k * .12, 2)}s">{wheel}</g></g></svg>'
            )
            x += cell
        body.append(kit.text(label, column * step + step / 2, line + 52, 28, kit.MUTED, anchor="middle"))
    description = ", ".join(f"{value:,} {label}" for value, label in items)
    return (
        kit.document(width, height, "Size of the synthetic population", description, css, body, kit.digits("n", size, 500)),
        {label: value for value, label in items},
    )


@functools.lru_cache(maxsize=None)
def _monospace():
    font = TTFont(MONOSPACE_FONT)
    return font.getGlyphSet(), font.getBestCmap(), font["head"].unitsPerEm


class _Typewriter:
    """Monospaced text from shared glyph definitions; every glyph is stored once."""

    def __init__(self, size: float):
        self.size, self.used = size, {}
        glyphs, cmap, em = _monospace()
        self.advance = glyphs[cmap[ord("m")]].width * size / em

    def write(self, content: str, x: float, y: float, fill: str) -> str:
        out = []
        for i, char in enumerate(content):
            if char != " ":
                key = self.used.setdefault(char, f"m{len(self.used)}")
                out.append(f'<use href="#{key}" x="{kit.num(x + i * self.advance)}" y="{kit.num(y)}"/>')
        return f'<g fill="{fill}">{"".join(out)}</g>'

    def definitions(self) -> str:
        glyphs, cmap, em = _monospace()
        out = []
        for char, key in self.used.items():
            pen = SVGPathPen(glyphs, ntos=kit.num)
            glyphs[cmap[ord(char)]].draw(TransformPen(pen, (self.size / em, 0, 0, -self.size / em, 0, 0)))
            out.append(f'<path id="{key}" d="{pen.getCommands()}"/>')
        return "".join(out)


def duration_text(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def terminal(stage_seconds: Dict[str, float], iterations: int, width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    """A command that types itself, and the longest steps of the run in the order of execution.

    The phone figure leaves out the stage names, because plain words and times already fill its width.
    """
    wide = width == kit.WIDE
    command = COMMAND if wide else PHONE_COMMAND
    steps = [(stage, words.format(iterations=iterations), stage_seconds[stage]) for stage, words in STEPS]
    skipped = max(seconds for stage, seconds in stage_seconds.items() if stage not in dict(STEPS))
    if skipped > min(seconds for *_, seconds in steps):
        raise ValueError(f"The terminal shows the longest steps, but a stage of {skipped:.0f} s is not among them")
    size, lead, left, loop = 25, 46, 46 if wide else 32, 26.0
    pen = _Typewriter(size)
    css = ""
    body = [f'<rect width="{width}" height="54" fill="{kit.PANEL}"/>']
    body += [f'<circle cx="{40 + i * 28}" cy="27" r="8" fill="{c}"/>' for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840"))]
    y, typed_from, typing_seconds = 104.0, 0.3, 2.4
    letters = sum(len(line) for line in command)
    for i, content in enumerate(command):
        start = typed_from / loop * 100
        typed_from += typing_seconds * len(content) / letters
        end = typed_from / loop * 100
        reach = kit.num(len(content) * pen.advance + 4)
        css += (
            f"@keyframes type{i}{{0%,{kit.num(start, 2)}%{{transform:translateX(0)}}"
            f"{kit.num(end, 2)}%,100%{{transform:translateX({reach}px)}}}}"
            f".type{i}{{animation:type{i} {kit.num(loop)}s steps({len(content)}) infinite both}}"
        )
        body.append(
            pen.write(content, left, y, kit.TEXT)
            + f'<rect class="type{i} motion" x="{left - 2}" y="{kit.num(y - 25)}" width="{width}" height="36"'
            f' fill="{kit.BACKGROUND}"/>'
        )
        y += 38
    y += 22
    longest = max(seconds for *_, seconds in steps)
    for i, (stage, words, seconds) in enumerate(steps):
        appears = (typed_from + 0.4 + i) / loop * 100  # one line per second; all lines leave together before the next loop
        css += (
            f"@keyframes line{i}{{0%,{kit.num(appears, 2)}%{{opacity:0}}{kit.num(appears + .6, 2)}%,97%{{opacity:1}}"
            f"98.5%,100%{{opacity:0}}}}.line{i}{{animation:line{i} {kit.num(loop)}s linear infinite both}}"
        )
        spent = duration_text(seconds)
        colour = kit.OUT if seconds == longest else kit.HOME
        body.append(
            f'<g class="line{i}"><path fill="none" stroke="{kit.EDUCATION}" stroke-width="4" stroke-linecap="round"'
            f' stroke-linejoin="round" d="M{left + 2} {kit.num(y - 8)}l6 7l12 -15"/>'
            + (
                pen.write(stage.replace("braunschweig.", "", 1), left + 38, y, kit.TEXT)
                + kit.text(words, 560, y - 1, 27, kit.MUTED)
                if wide
                else kit.text(words, left + 38, y - 1, 27, kit.TEXT)
            )
            + pen.write(spent, width - left - len(spent) * pen.advance + 2, y, colour)
            + "</g>"
        )
        y += lead
    height = round(y - lead + 44)
    description = (
        "Command of a complete model run and the longest stages of the reference run with their run times: "
        + "; ".join(f"{words}, {duration_text(seconds)}" for _, words, seconds in steps)
    )
    return kit.document(width, height, "Run times of the model", description, css, body, pen.definitions()), {
        "stages": len(stage_seconds),
        "seconds_per_stage": {stage: round(seconds) for stage, _, seconds in steps},
        "iterations": iterations,
    }
