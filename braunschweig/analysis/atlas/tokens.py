"""Design tokens of the results page: load, validate by computation, render as CSS custom properties.

``design/tokens.json`` is the only home of colours, fonts and durations (format of the PT-analysis
``design/tokens.json``: ``$comment``, ``$rationale`` per group, then the groups). The colour gates are
computed, not judged by eye, with the method of the dataviz validator (OKLab distances x 100, colour
vision deficiency simulated with Machado, Oliveira & Fernandes 2009 at severity 1.0):

* text roles on paper reach WCAG 4.5:1, white on the field 4.5:1;
* the field ramp is monotone in OKLCH lightness with every adjacent step >= ``ORDINAL_MIN_STEP``;
* the mode colours (in their fixed order) lie in the light lightness band, reach the chroma floor,
  and every ADJACENT pair reaches ``CVD_TARGET`` under protan and deutan simulation and
  ``NORMAL_FLOOR`` under normal vision; contrast against paper >= ``MARK_CONTRAST_MIN``;
* the two diverging poles are told apart under CVD and the midpoint is achromatic.

A token file that fails a gate stops the build (``validate``); the test suite runs the same checks.
"""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

TOKENS_FILE = Path(__file__).parent / "design" / "tokens.json"

LIGHT_BAND = (0.43, 0.78)
CHROMA_FLOOR = 0.10
CVD_TARGET = 8.0
NORMAL_FLOOR = 15.0
TEXT_CONTRAST_MIN = 4.5
MARK_CONTRAST_MIN = 3.0
ORDINAL_MIN_STEP = 0.06
ACHROMATIC_MAX_CHROMA = 0.02

_MACHADO = {
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
}


def _linear(hex_colour: str) -> tuple:
    value = hex_colour.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"not a #RRGGBB colour: {hex_colour!r}")
    channels = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)


def _oklab(rgb: tuple) -> tuple:
    l = (0.4122214708 * rgb[0] + 0.5363325363 * rgb[1] + 0.0514459929 * rgb[2]) ** (1 / 3)
    m = (0.2119034982 * rgb[0] + 0.6806995451 * rgb[1] + 0.1073969566 * rgb[2]) ** (1 / 3)
    s = (0.0883024619 * rgb[0] + 0.2817188376 * rgb[1] + 0.6299787005 * rgb[2]) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _simulate(rgb: tuple, kind: str) -> tuple:
    matrix = _MACHADO[kind]
    return tuple(min(1.0, max(0.0, sum(row[j] * rgb[j] for j in range(3)))) for row in matrix)


def lightness_chroma(hex_colour: str) -> tuple:
    lab = _oklab(_linear(hex_colour))
    return lab[0], math.hypot(lab[1], lab[2])


def delta_e(first: str, second: str, kind: str | None = None) -> float:
    """OKLab distance x 100, optionally under a simulated colour vision deficiency."""
    a, b = _linear(first), _linear(second)
    if kind:
        a, b = _simulate(a, kind), _simulate(b, kind)
    return 100.0 * math.dist(_oklab(a), _oklab(b))


def contrast(first: str, second: str) -> float:
    """WCAG 2 contrast ratio."""
    def luminance(colour):
        r, g, b = _linear(colour)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def check(tokens: dict) -> list:
    """Every gate the tokens fail, as readable messages (empty = all pass)."""
    problems = []
    palette = tokens["palette"]
    for role in ("ink", "inkSecondary", "field"):
        ratio = contrast(palette[role], palette["paper"])
        if ratio < TEXT_CONTRAST_MIN:
            problems.append(f"text role {role} on paper: contrast {ratio:.2f} < {TEXT_CONTRAST_MIN}")
    ratio = contrast(palette["onField"], palette["field"])
    if ratio < TEXT_CONTRAST_MIN:
        problems.append(f"onField on field: contrast {ratio:.2f} < {TEXT_CONTRAST_MIN}")
    ramp = [lightness_chroma(colour)[0] for colour in tokens["fieldRamp"]]
    for (low, high), (c1, c2) in zip(itertools.pairwise(ramp), itertools.pairwise(tokens["fieldRamp"])):
        if high - low < ORDINAL_MIN_STEP:
            problems.append(f"field ramp {c1} -> {c2}: lightness step {high - low:.3f} < {ORDINAL_MIN_STEP}")
    modes = tokens["modes"]
    if set(modes["order"]) != set(modes["colors"]):
        problems.append(f"mode order {modes['order']} and colours {sorted(modes['colors'])} differ")
    colours = [modes["colors"][mode] for mode in modes["order"] if mode in modes["colors"]]
    for mode, colour in zip(modes["order"], colours):
        lightness, chroma = lightness_chroma(colour)
        if not LIGHT_BAND[0] <= lightness <= LIGHT_BAND[1]:
            problems.append(f"mode {mode} {colour}: lightness {lightness:.3f} outside {LIGHT_BAND}")
        if chroma < CHROMA_FLOOR:
            problems.append(f"mode {mode} {colour}: chroma {chroma:.3f} < {CHROMA_FLOOR}")
        if contrast(colour, palette["paper"]) < MARK_CONTRAST_MIN:
            problems.append(f"mode {mode} {colour}: contrast on paper {contrast(colour, palette['paper']):.2f} "
                            f"< {MARK_CONTRAST_MIN}")
    for first, second in itertools.pairwise(colours):
        worst = min(delta_e(first, second, kind) for kind in _MACHADO)
        if worst < CVD_TARGET:
            problems.append(f"adjacent modes {first}/{second}: CVD dE {worst:.1f} < {CVD_TARGET}")
        if delta_e(first, second) < NORMAL_FLOOR:
            problems.append(f"adjacent modes {first}/{second}: normal dE {delta_e(first, second):.1f} < {NORMAL_FLOOR}")
    diverging = tokens["diverging"]
    if min(delta_e(diverging["below"], diverging["above"], kind) for kind in _MACHADO) < CVD_TARGET:
        problems.append("diverging poles are not told apart under CVD simulation")
    if lightness_chroma(diverging["mid"])[1] > ACHROMATIC_MAX_CHROMA:
        problems.append("diverging midpoint is not achromatic")
    for pole in ("below", "above"):
        if contrast(diverging[pole], palette["paper"]) < MARK_CONTRAST_MIN:
            problems.append(f"diverging pole {pole} below {MARK_CONTRAST_MIN}:1 on paper")
    return problems


def load(path: Path = TOKENS_FILE) -> dict:
    """The tokens without the ``$`` documentation keys; raises when a gate fails."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    tokens = {key: value for key, value in raw.items() if not key.startswith("$")}
    problems = check(tokens)
    if problems:
        raise ValueError("design tokens fail their gates:\n  " + "\n  ".join(problems))
    return tokens


def css_variables(tokens: dict) -> str:
    """The ``:root`` block of the page: every colour, ramp step and duration as a custom property."""
    lines = [f"  --{name}: {value};" for name, value in tokens["palette"].items()]
    lines += [f"  --ramp-{index}: {value};" for index, value in enumerate(tokens["fieldRamp"])]
    lines += [f"  --mode-{name.replace('_', '-')}: {value};" for name, value in tokens["modes"]["colors"].items()]
    lines += [f"  --mode-{name}: {value};" for name, value in tokens["modes"]["context"].items()]
    lines += [f"  --div-{name}: {value};" for name, value in tokens["diverging"].items()]
    marks = tokens["fieldMarks"]
    lines += [f"  --mark-{_kebab(name)}: {value};" for name, value in marks.items()]
    lines.append(f"  --font-display: '{tokens['font']['display']}', sans-serif;")
    lines.append(f"  --font-text: '{tokens['font']['text']}', serif;")
    lines.append(f"  --font-min: {tokens['font']['minBodyPx']}px;")
    motion = tokens["motion"]
    lines.append(f"  --change: {motion['changeMs']}ms;")
    lines.append(f"  --reveal-step: {motion['revealStepMs']}ms;")
    lines.append(f"  --ease: {motion['easing']};")
    return ":root {\n" + "\n".join(lines) + "\n}\n"


def _kebab(name: str) -> str:
    return "".join("-" + char.lower() if char.isupper() else char for char in name)
