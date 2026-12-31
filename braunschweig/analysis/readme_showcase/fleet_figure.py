"""The synthesis of the household cars: a car comes about in one draw after the other, from the segment to the rated power.

Every bar shows the shares among the cars that agree with all draws before it. The light stops at the value of the example, and
this part of the bar opens into the next one. The shares are data; the light, the car and the scene are drawn for the eye.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import fleet_drawings as drawings, svgkit as kit
from braunschweig.analysis.readme_showcase.map_figures import DISTRICTS

NEUTRAL, INK, UNLIT = kit.DRIVING, "#0a0f20", "#18234c"  # light before the drive type is known, text on light, other parts of a bar
SEGMENTS = {  # key in the car table -> name, in the order of the bar
    "kompaktklasse": "Compact",
    "kleinwagen": "Supermini",
    "suv": "SUV",
    "mittelklasse": "Mid-size",
    "minis": "Mini",
    "gelaendewagen": "Off-road",
    "utilities": "Utility",
    "mini_vans": "Mini van",
    "grossraum_vans": "Large van",
    "obere_mittelklasse": "Upper mid-size",
    "wohnmobile": "Motorhome",
    "sportwagen": "Sports car",
    "oberklasse": "Luxury",
    "sonstige": "No segment",
}
DRIVE_TYPES = {  # key -> name and colour, in the order of the bar
    "petrol": ("Petrol", kit.HOME),
    "diesel": ("Diesel", kit.WORK),
    "hybrid": ("Hybrid", kit.OUT),
    "phev": ("Plug-in hybrid", kit.OUT),
    "bev": ("Battery-electric", kit.EDUCATION),
    "gas": ("Gas", kit.OUTSIDE),
    "other": ("Other", kit.MUTED),
}
AGES = {  # key -> name in the bar and as a value
    "under_5": ("under 5", "Under 5 years"),
    "5_to_9": ("5–9", "5 to 9 years"),
    "10_to_14": ("10–14", "10 to 14 years"),
    "15_to_19": ("15–19", "15 to 19 years"),
    "20_to_24": ("20–24", "20 to 24 years"),
    "25_to_29": ("25–29", "25 to 29 years"),
    "30_plus": ("30+", "From 30 years"),
}
ACRONYMS = {"SLK", "CLK", "SL", "TT"}  # model series that are no words
TITLES = ("Household in", "Segment", "Drive type", "Model series", "Age", "Rated power")
SERIES_NAMED = 5  # model series with a part of their own in the bar, the others share one
LIGHTS = 100  # cars on the horizon; one light stands for one percent of the household cars

SLOT_S, STEP_S, OPEN_S, SCAN_S = 9.0, 0.93, 0.3, 0.55  # time per car, from one draw to the next, and for the two parts of a draw
LEAVE_S, GONE_S, FADE_S = 7.0, 8.4, 8.9  # the car starts, has left the picture, and the next household follows


@dataclass(frozen=True)
class _Example:
    """A combination that exists in the synthetic fleet, and the drawing of the car."""

    district: str
    segment: str
    drive: str
    series: str
    name: str
    age: str
    power: int
    body: str
    house: int  # house of the street that is lit


EXAMPLES = (
    _Example("03101", "kompaktklasse", "petrol", "VW GOLF", "VW Golf", "5_to_9", 2, "compact", 5),
    _Example("03103", "suv", "bev", "VW ID.4, ID.5", "VW ID.4, ID.5", "under_5", 2, "suv", 9),
    _Example("03153", "wohnmobile", "diesel", "FIAT DUCATO", "Fiat Ducato", "5_to_9", 3, "motorhome", 2),
    _Example("03102", "kleinwagen", "hybrid", "TOYOTA YARIS", "Toyota Yaris", "under_5", 1, "supermini", 7),
    _Example("03157", "utilities", "gas", "VW CADDY", "VW Caddy", "15_to_19", 2, "utility", 10),
    _Example("03154", "sportwagen", "petrol", "PORSCHE 911", "Porsche 911", "15_to_19", 6, "sports", 4),
    _Example("03151", "minis", "bev", "VW UP", "VW Up", "under_5", 1, "mini", 8),
    _Example("03158", "mittelklasse", "diesel", "VW PASSAT", "VW Passat", "10_to_14", 3, "estate", 3),
)
LOOP_S = SLOT_S * len(EXAMPLES)


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    bar: Tuple[float, float]  # left and right end of the bars
    top: float  # upper edge of the street of houses
    pitch: float  # from one bar to the next
    thick: float  # height of a bar
    title: Tuple[float, float]  # position of the words next to a bar, relative to its upper edge
    value: Tuple[float, float]
    share: Tuple[float, float]
    panel: Tuple[float, float]  # how far the panel around a bar and its words reaches to the sides and to the top
    houses: int
    road: float
    car: float  # middle of the car
    scale: float  # pixels per centimeter of the car
    landmark: Tuple[float, float]  # position and scale


LAYOUTS = {
    kit.WIDE: _Layout(
        width=kit.WIDE, height=946, bar=(344.0, 1236.0), top=36.0, pitch=88.0, thick=42.0, title=(44.0, 8.0), value=(44.0, 41.0),
        share=(318.0, 41.0), panel=(0.0, 0.0), houses=15, road=860.0, car=664.0, scale=0.98, landmark=(256.0, 1.0),
    ),
    kit.PHONE: _Layout(
        width=kit.PHONE, height=1300, bar=(36.0, 684.0), top=66.0, pitch=126.0, thick=44.0, title=(36.0, -16.0),
        value=(190.0, -16.0), share=(684.0, -16.0), panel=(12.0, 46.0),
        houses=11, road=1196.0, car=356.0, scale=0.92, landmark=(352.0, 1.24),
    ),
}


@dataclass(frozen=True)
class _Draw:
    """One bar with its parts (name, share, colour) and the part of the example."""

    value: str
    parts: Tuple[Tuple[str, float, Optional[str]], ...]
    chosen: int

    @property
    def share(self) -> float:
        return self.parts[self.chosen][1]


class _Fleet:
    """Shares among the household cars, from the counts of ``extract/fleet.py``."""

    def __init__(self, table):
        self.facts = json.loads(str(table["facts"]))
        self.counts = {name: (table[f"{name}_key"], table[f"{name}_n"]) for name in ("place", "car")}

    def shares(self, name: str, *known: str) -> Dict[str, float]:
        """Shares of the values in the next column among the cars whose first columns hold the values ``known``."""
        keys, counts = self.counts[name]
        same = (keys[:, : len(known)] == np.array(known, keys.dtype)).all(axis=1)
        total: Dict[str, int] = {}
        for value, cars in zip(keys[same, len(known)], counts[same]):
            total[str(value)] = total.get(str(value), 0) + int(cars)
        if not total:
            raise ValueError(f"The fleet has no car with {known}")
        return {value: cars / sum(total.values()) for value, cars in total.items()}

    def drive_types(self) -> Dict[str, float]:
        """Shares of the drive types among all household cars."""
        keys, counts = self.counts["place"]
        return {drive: float(counts[keys[:, 2] == drive].sum() / counts.sum()) for drive in DRIVE_TYPES}

    def draws(self, car: _Example) -> List[_Draw]:
        """The five bars of an example: segment and drive type of the district, the other attributes of the whole region."""
        segments = self.shares("place", car.district)
        drives = self.shares("place", car.district, car.segment)
        series = self.shares("car", car.segment, car.drive)
        ages = self.shares("car", car.segment, car.drive, car.series)
        powers = self.shares("car", car.segment, car.drive, car.series, car.age)
        largest = sorted(series, key=lambda key: -series[key])[:SERIES_NAMED]
        named = largest if car.series in largest else largest[:-1] + [car.series]
        classes = _power_classes(self.facts["power_limits_kw"])
        bars = (
            (SEGMENTS[car.segment], [(k, SEGMENTS[k], segments[k], None) for k in SEGMENTS if k in segments], car.segment),
            (
                DRIVE_TYPES[car.drive][0],
                [(k, name, drives[k], tone) for k, (name, tone) in DRIVE_TYPES.items() if k in drives],
                car.drive,
            ),
            (
                car.name,
                [(k, _short(k), series[k], None) for k in named] + [("", "Other", 1 - sum(series[k] for k in named), None)],
                car.series,
            ),
            (AGES[car.age][1], [(k, short, ages[k], None) for k, (short, _) in AGES.items() if k in ages], car.age),
            (
                classes[car.power][1],
                [(str(i), short, powers[str(i)], None) for i, (short, _) in enumerate(classes) if str(i) in powers],
                str(car.power),
            ),
        )
        draws = []
        for value, parts, chosen in bars:
            shown = [part for part in parts if part[2] > 1e-9]  # "Other" is empty if every model series has a part
            draws.append(_Draw(value, tuple(part[1:] for part in shown), [part[0] for part in shown].index(chosen)))
        return draws


def _power_classes(limits: Sequence[int]) -> List[Tuple[str, str]]:
    """Name in the bar and as a value for every class of the rated power."""
    middle = [(f"{low}–{high - 1}", f"{low} to {high - 1} kW") for low, high in zip(limits, limits[1:])]
    return [(f"under {limits[0]}", f"Under {limits[0]} kW"), *middle, (f"{limits[-1]}+", f"From {limits[-1]} kW")]


def _short(series: str) -> str:
    """Model series without its marque, in the usual spelling.

    OPEL ASTRA -> Astra, BMW 3ER -> 3er, FORD TRANSIT, TOURNEO -> Transit
    """

    def spelled(word: str) -> str:
        if word in ACRONYMS or any(c.isdigit() for c in word):
            return word.replace("ER", "er")
        return "-".join(part.capitalize() for part in word.split("-"))

    return " ".join(spelled(word) for word in series.split(",")[0].split()[1:])


class _Words:
    """Text as references to letters that are defined once; with one outline per text, the file would be four times as large."""

    def __init__(self):
        self.names: Dict[Tuple[str, float, int], str] = {}

    def at(self, content: str, x: float, y: float, size: float, fill: str, weight: int = 400, anchor: str = "start") -> str:
        name = self.names.setdefault((content, size, weight), f"w{len(self.names)}")
        x -= {"start": 0.0, "middle": 0.5, "end": 1.0}[anchor] * kit.text_width(content, size, weight)
        return f'<use href="#{name}" x="{kit.num(x)}" y="{kit.num(y)}" fill="{fill}"/>'

    def defs(self) -> str:
        letters: Dict[Tuple[str, float, int], str] = {}
        texts = ""
        for (content, size, weight), name in self.names.items():
            x, line = 0.0, ""
            for char in content:
                if char != " ":
                    line += f'<use href="#{letters.setdefault((char, size, weight), f"a{len(letters)}")}" x="{kit.num(x)}"/>'
                x += kit.text_width(char, size, weight)
            texts += f'<g id="{name}">{line}</g>'
        outlines = (kit.text(c, 0, 0, size, "inherit", weight, extra=f'id="{k}" ') for (c, size, weight), k in letters.items())
        return "".join(outlines) + texts


def _drawn_at(row: int) -> float:
    """Second at which the light of a bar stops; row 0 is the street of houses."""
    return 0.05 + SCAN_S + row * STEP_S


def _start(seconds: float) -> str:
    return f"--t:{kit.num(seconds, 2)}"


def _motion() -> str:
    """Every keyframe rule covers the whole loop. ``--k`` is the number of the example, ``--t`` the second in its time slot."""
    at = lambda seconds: kit.num(100 * seconds / LOOP_S, 3) + "%"
    hidden = at(SLOT_S + 0.05)
    play = lambda name, extra="linear": (
        f"animation:{name} {kit.num(LOOP_S)}s {extra} infinite;"
        f"animation-delay:calc((var(--k) - {len(EXAMPLES)})*{kit.num(SLOT_S)}s + var(--t)*1s)"
    )
    leave = "cubic-bezier(.55,0,.85,.5)"
    return (
        f"@keyframes e{{0%{{opacity:0}}{at(.12)},{at(GONE_S)}{{opacity:1}}{at(FADE_S)},to{{opacity:0}}}}"
        f".e{{--t:0;opacity:0;{play('e')}}}.e0{{opacity:1}}"
        f"@keyframes o{{0%{{opacity:0}}{at(.25)},{at(SLOT_S)}{{opacity:1}}{hidden},to{{opacity:0}}}}.o{{{play('o')}}}"
        f"@keyframes c{{0%{{transform:scaleY(.03);opacity:0}}{at(OPEN_S)},{at(SLOT_S)}{{transform:none;opacity:1}}"
        f"{hidden},to{{transform:scaleY(.03);opacity:0}}}}"
        f".c{{transform-box:fill-box;{play('c')}}}"
        f"@keyframes b{{0%{{transform:scaleX(.03);opacity:0}}{at(OPEN_S)},{at(SLOT_S)}{{transform:none;opacity:1}}"
        f"{hidden},to{{transform:scaleX(.03);opacity:0}}}}.b{{{play('b', 'ease-out')}}}"
        "@keyframes s{0%{transform:translateX(0);opacity:0;animation-timing-function:ease-in-out}"
        f"{at(.03)}{{transform:translateX(0);opacity:1;animation-timing-function:ease-in-out}}"
        f"{at(SCAN_S * .5)}{{transform:translateX(var(--e));opacity:1;animation-timing-function:cubic-bezier(.2,.6,.3,1)}}"
        f"{at(SCAN_S)}{{transform:translateX(var(--x));opacity:1}}"
        f"{at(SCAN_S + .2)},to{{transform:translateX(var(--x));opacity:0}}}}"
        f".s{{opacity:0;{play('s')}}}"
        f"@keyframes z{{0%{{opacity:.95}}{at(.4)},to{{opacity:0}}}}.z{{opacity:0;{play('z')}}}"
        f"@keyframes d{{0%{{stroke-dashoffset:1}}{at(STEP_S * .95)},{at(SLOT_S)}{{stroke-dashoffset:0}}"
        f"{hidden},to{{stroke-dashoffset:1}}}}"
        f".d{{fill:none;stroke-dasharray:1;{play('d')}}}"
        f"@keyframes h{{0%{{stroke:{NEUTRAL}}}{at(.3)},{at(SLOT_S)}{{stroke:var(--h)}}{hidden},to{{stroke:{NEUTRAL}}}}}"
        f".h{{--t:{kit.num(_drawn_at(2), 2)};stroke:var(--h);{play('h')}}}"
        f"@keyframes l{{0%{{opacity:0}}{at(.05)}{{opacity:1}}{at(.12)}{{opacity:.1}}{at(.22)}{{opacity:.9}}{at(.28)}{{opacity:.3}}"
        f"{at(.36)},{at(SLOT_S)}{{opacity:1}}{hidden},to{{opacity:0}}}}.l{{{play('l')}}}"
        f"@keyframes m{{0%,{at(LEAVE_S)}{{transform:none;animation-timing-function:{leave}}}"
        f"{at(GONE_S)},{at(SLOT_S)}{{transform:translateX(var(--d))}}{hidden},to{{transform:none}}}}.m{{--t:0;{play('m')}}}"
        f"@keyframes u{{0%,{at(LEAVE_S)}{{transform:none;animation-timing-function:{leave}}}"
        f"{at(GONE_S)},{at(SLOT_S)}{{transform:rotate(var(--w))}}{hidden},to{{transform:none}}}}.u{{--t:0;{play('u')}}}"
        f"@keyframes y{{0%,{at(LEAVE_S)}{{transform:scaleX(.001);opacity:1;animation-timing-function:{leave}}}"
        f"{at(GONE_S)}{{transform:none;opacity:.9}}{at(FADE_S)},to{{transform:none;opacity:0}}}}.y{{--t:0;opacity:0;{play('y')}}}"
    )


def _style(view: _Layout) -> str:
    """Colours of the drawings and the movements that never stop."""
    return (
        ".fa{fill:#0f1735;stroke:#23315f}.ne{fill:#16214a;stroke:#33457f}.fr{fill:#1d2958;stroke:#40539a}"
        ".fa,.ne,.fr{stroke-width:1.5;stroke-linejoin:round}.ti{fill:none;stroke:#5567a6;stroke-width:1.8}"
        ".wi{fill:#ffd596;opacity:.78}.gl{fill:#ff9a4a;opacity:.85}.go{fill:#d9a441;opacity:.8}"
        ".ty{fill:#04060d;stroke:#2c3a6e;stroke-width:2.5}.ri{fill:none;stroke-width:2.4}.rf{fill:#0b1230}"
        ".sp{fill:#9aa8d2}.gs{fill:#1a2960;fill-opacity:.7;stroke:var(--h);stroke-width:1.8}"
        ".li{fill:none;stroke:var(--h);stroke-opacity:.6;stroke-width:1.8;stroke-linecap:round}"
        ".xb{fill:var(--h);fill-opacity:.16;stroke:var(--h);stroke-width:2.2}.xs{fill:var(--h)}.xf{fill:var(--h);fill-opacity:.5}"
        ".xl{fill:none;stroke:var(--h);stroke-width:2.2;stroke-linecap:round}"
        ".hi{stroke:#fff;stroke-opacity:.7;stroke-width:2.6;stroke-linecap:round}"
        "@keyframes fl{to{stroke-dashoffset:-28}}"
        ".fl{fill:none;stroke:#fff;stroke-width:3.2;stroke-dasharray:0 14;stroke-linecap:round;animation:fl .9s linear infinite}"
        f"@keyframes pi{{to{{transform:translateY({drawings.PISTON_STROKE}px)}}}}"
        ".pi{animation:pi .17s ease-in-out infinite alternate}"
        "@keyframes ce{50%{opacity:.35}}.ce{animation:ce 1.3s ease-in-out infinite}"
        "@keyframes tu{to{transform:rotate(360deg)}}.tu{animation:tu 7s linear infinite}.mi{animation:tu 16s linear infinite}"
        f"@keyframes q{{to{{transform:translateX({view.width}px)}}}}.q{{animation:q 34s linear infinite}}"
        ".r{animation:q 41s linear infinite reverse}"
        "@keyframes tw{50%{opacity:.25}}.t0{animation:tw 3.1s ease-in-out infinite}.t1{animation:tw 4.3s ease-in-out infinite}"
    )


def _gradients(view: _Layout) -> str:
    """Light cones, paint and glow, one of each per colour."""
    stop = lambda offset, colour, opacity: (
        f'<stop offset="{kit.num(offset, 2)}" stop-color="{colour}" stop-opacity="{kit.num(opacity, 2)}"/>'
    )
    out = ""
    for i, colour in enumerate(_colours()):
        out += f'<linearGradient id="c{i}" x2="0" y2="1">{stop(0, colour, .62)}{stop(1, colour, .1)}</linearGradient>'
        out += f'<linearGradient id="p{i}" x2="0" y2="1">{stop(0, colour, .5)}{stop(.5, colour, .16)}{stop(1, colour, .04)}'
        out += "</linearGradient>"
        out += f'<radialGradient id="g{i}">{stop(0, colour, .55)}{stop(1, colour, 0)}</radialGradient>'
    road = kit.num(view.road)
    return out + (
        f'<linearGradient id="beam" x2="1" y2="0">{stop(0, "#fff6d8", .75)}{stop(.35, "#fff3cf", .26)}{stop(1, "#fff3cf", 0)}'
        '</linearGradient><linearGradient id="trail" x2="1" y2="0">'
        f'{stop(0, "#ff4a5e", 0)}{stop(1, "#ff4a5e", .95)}</linearGradient>'
        f'<linearGradient id="wet" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="{road}" y2="{kit.num(view.height)}">'
        f'{stop(0, kit.BACKGROUND, .12)}{stop(1, kit.BACKGROUND, 1)}</linearGradient>'
        f'<linearGradient id="sky" x2="0" y2="1">{stop(0, "#16224f", 0)}{stop(1, "#1b2a63", .75)}</linearGradient>'
    )


def _colours() -> List[str]:
    return [NEUTRAL, *dict.fromkeys(colour for _, colour in DRIVE_TYPES.values())]


def _house(kind: int) -> str:
    """A small house of the street, 36 pixels wide."""
    return (
        "M-15 0V-20L0 -34L15 -20V0z",
        "M-18 0V-16L-6 -28H6L18 -16V0z",
        "M-13 0V-36H13V0z",
    )[kind % 3]


def _house_windows(kind: int) -> str:
    return (
        "M-8 -8v-8h6v8zM3 0v-14h7v14z",
        "M-11 -5v-7h6v7zM5 -5v-7h6v7zM-3 0v-12h6v12z",
        "M-8 -24v-7h5v7zM3 -24v-7h5v7zM-8 -11v-7h5v7zM3 -11v-7h5v7z",
    )[kind % 3]


def _houses(view: _Layout) -> List[float]:
    left, right = view.bar
    step = (right - left) / view.houses
    return [left + (i + 0.5) * step for i in range(view.houses)]


def _frame(view: _Layout, words: _Words) -> str:
    """What all examples share: names of the draws and the street of houses."""
    (left, right), (side, above), ground = view.bar, view.panel, view.top + view.thick
    out = ""
    for row, title in enumerate(TITLES):
        top = view.top + row * view.pitch
        if above:
            out += (
                f'<rect x="{kit.num(left - side)}" y="{kit.num(top - above)}" width="{kit.num(right - left + 2 * side)}"'
                f' height="{kit.num(above + view.thick + 8)}" rx="12" fill="{kit.PANEL}" fill-opacity=".8"/>'
            )
        out += words.at(title, view.title[0], top + view.title[1], kit.SMALL, kit.MUTED)
    street = "".join(
        f'<path transform="translate({kit.num(x)} {kit.num(ground)})" d="{_house(i)}"/>' for i, x in enumerate(_houses(view))
    )
    return (
        out + f'<g fill="#131d42" stroke="#33457f" stroke-width="1.6" stroke-linejoin="round">{street}</g>'
        f'<path stroke="#33457f" stroke-width="2" d="M{kit.num(left)} {kit.num(ground)}H{kit.num(right)}"/>'
    )


def _light(view: _Layout, row: int, target: float) -> str:
    """The light that runs along a bar and stops at ``target``."""
    (left, right), top = view.bar, view.top + row * view.pitch
    return (
        f'<g class="s" style="{_start(_drawn_at(row) - SCAN_S)};--x:{kit.num(target - left)}px;--e:{kit.num(right - left)}px">'
        f'<rect x="{kit.num(left - 13)}" y="{kit.num(top - 5)}" width="26" height="{kit.num(view.thick + 10)}" rx="13" fill="#fff"'
        f' fill-opacity=".3"/><rect x="{kit.num(left - 2.5)}" y="{kit.num(top - 7)}" width="5" height="{kit.num(view.thick + 14)}"'
        ' rx="2.5" fill="#fff"/></g>'
    )


def _cone(view: _Layout, row: int, start: Tuple[float, float], colour: int) -> str:
    """Light from the chosen part of the bar above to the whole bar of ``row``."""
    (left, right), (side, above) = view.bar, view.panel
    top, bottom = view.top + (row - 1) * view.pitch + view.thick, view.top + row * view.pitch - above
    a, b, c, d = kit.num(start[0]), kit.num(start[1]), kit.num(right + side), kit.num(left - side)
    return (
        f'<path class="c" style="{_start(_drawn_at(row - 1) + .06)}" fill="url(#c{colour})"'
        f' d="M{a} {kit.num(top)}H{b}L{c} {kit.num(bottom)}H{d}z"/>'
    )


def _bar(view: _Layout, row: int, draw: _Draw, tone: str, origin: float, words: _Words) -> Tuple[str, Tuple[float, float]]:
    """One bar; ``tone`` is the light of the chosen part and ``origin`` the point from which the bar unfolds."""
    (left, right), top, gap = view.bar, view.top + row * view.pitch, 3.0
    middle, x = top + view.thick / 2 + 8.5, left
    parts, chosen, span, dim = "", "", (left, right), ' fill-opacity=".3"'
    for i, (name, share, colour) in enumerate(draw.parts):
        wide = share * (right - left)
        shown = max(wide - gap, 1.0)
        fits = kit.text_width(name, kit.SMALL) + 10 <= shown
        parts += (
            f'<rect x="{kit.num(x)}" y="{kit.num(top)}" width="{kit.num(shown)}" height="{kit.num(view.thick)}"'
            f' rx="{kit.num(min(5, shown / 2))}" fill="{colour or UNLIT}"{dim if colour else ""}/>'
        )
        if fits:
            parts += words.at(name, x + shown / 2, middle, kit.SMALL, kit.TEXT if colour else kit.MUTED, anchor="middle")
        if i == draw.chosen:
            span = (x, x + shown)
            lit = max(shown, 5.0)
            chosen = (
                f'<rect x="{kit.num(x - 5)}" y="{kit.num(top - 5)}" width="{kit.num(lit + 10)}" height="{kit.num(view.thick + 10)}"'
                f' rx="9" fill="{tone}" fill-opacity=".28"/><rect x="{kit.num(x)}" y="{kit.num(top)}" width="{kit.num(lit)}"'
                f' height="{kit.num(view.thick)}" rx="{kit.num(min(5, lit / 2))}" fill="{tone}"/>'
            )
            if fits:
                chosen += words.at(name, x + shown / 2, middle, kit.SMALL, INK, 500, "middle")
        x += wide
    seconds, target = _drawn_at(row), sum(span) / 2
    flash = (
        f'<rect class="z" style="{_start(seconds)}" x="{kit.num(span[0] - 5)}" y="{kit.num(top - 5)}"'
        f' width="{kit.num(span[1] - span[0] + 10)}" height="{kit.num(view.thick + 10)}" rx="9" fill="#fff"/>'
    )
    value = words.at(draw.value, view.value[0], top + view.value[1], 29, kit.TEXT, 500)
    value += words.at(f"{100 * draw.share:.0f} %", view.share[0], top + view.share[1], 29, kit.MUTED, anchor="end")
    return (
        f'<g class="b" style="{_start(_drawn_at(row - 1) + .1)};transform-origin:{kit.num(origin)}px 0">{parts}</g>'
        f'<g class="o" style="{_start(seconds)}">{chosen}{value}</g>{flash}{_light(view, row, target)}'
    ), span


def _cascade(view: _Layout, car: _Example, draws: List[_Draw], words: _Words) -> Tuple[str, Tuple[float, float]]:
    """The household and the five bars; returns also the lit part of the last bar."""
    house = _houses(view)[car.house]
    ground, seconds = view.top + view.thick, _drawn_at(0)
    lit = (
        f'<ellipse cx="{kit.num(house)}" cy="{kit.num(ground - 16)}" rx="42" ry="34" fill="url(#g0)"/>'
        f'<g transform="translate({kit.num(house)} {kit.num(ground)})">'
        f'<path fill="#3a3f52" stroke="{NEUTRAL}" stroke-width="2.4" stroke-linejoin="round" d="{_house(car.house)}"/>'
        f'<path fill="{kit.HOME}" d="{_house_windows(car.house)}"/></g>'
    )
    place = words.at(DISTRICTS[car.district], view.value[0], view.top + view.value[1], 29, kit.TEXT, 500)
    out = f'<g class="o" style="{_start(seconds)}">{lit}{place}</g>{_light(view, 0, house)}'
    span, tone = (house - 14, house + 14), NEUTRAL
    for row, draw in enumerate(draws, start=1):
        cone = _cone(view, row, span, _colours().index(tone))
        origin = sum(span) / 2
        if row >= 2:
            tone = DRIVE_TYPES[car.drive][1]
        bar, span = _bar(view, row, draw, tone, origin, words)
        out += cone + bar
    return out, span


def _horizon(view: _Layout, fleet: _Fleet) -> Tuple[str, Dict[str, int]]:
    """Night sky, a quiet skyline, and the lights of 100 cars with the drive types of the whole fleet."""
    width, road = view.width, view.road
    spread = np.random.default_rng(3)
    top = view.top + 5 * view.pitch + view.thick
    stars = ["", ""]
    for i in range(64):
        x, y = spread.uniform(0, width), top + 14 + spread.uniform(0, 1) ** 1.4 * (road - top - 120)
        stars[i % 2] += f"M{kit.num(x)} {kit.num(y)}h0"
    out = f'<rect y="{kit.num(top)}" width="{width}" height="{kit.num(road - top)}" fill="url(#sky)"/>' + "".join(
        f'<path class="t{i}" stroke="#dfe6ff" stroke-opacity=".75" stroke-width="{2.4 - .8 * i}" stroke-linecap="round" d="{d}"/>'
        for i, d in enumerate(stars)
    )
    x, skyline = 0.0, f"M0 {kit.num(road)}"
    while x < width:
        wide, high = spread.uniform(16, 46), spread.uniform(10, 30)
        roof = high + 9 if spread.random() < 0.5 else high
        skyline += f"V{kit.num(road - high)}L{kit.num(x + wide / 2)} {kit.num(road - roof)}"
        skyline += f"L{kit.num(x + wide)} {kit.num(road - high)}"
        x += wide
    out += f'<path fill="#0c1430" d="{skyline}V{kit.num(road)}z"/>'
    shares = fleet.drive_types()
    exact = {drive: LIGHTS * share for drive, share in shares.items()}
    lights = {drive: int(value) for drive, value in exact.items()}
    for drive in sorted(exact, key=lambda key: lights[key] - exact[key])[: LIGHTS - sum(lights.values())]:
        lights[drive] += 1
    row = [drive for drive, number in lights.items() for _ in range(number)]
    lanes: List[Dict[str, str]] = [{}, {}]
    for i in range(LIGHTS):
        colour = DRIVE_TYPES[row[i * 37 % LIGHTS]][1]
        x = (i // 2 + 0.5 + spread.uniform(-0.3, 0.3)) * width / (LIGHTS / 2)
        lanes[i % 2][colour] = lanes[i % 2].get(colour, "") + f"M{kit.num(x)} {kit.num(road - 24 + 9 * (i % 2))}h0"
    for i, lane in enumerate(lanes):
        dots = "".join(f'<path stroke="{colour}" d="{d}"/>' for colour, d in lane.items())
        out += (
            f'<g class="{"qr"[i]}" stroke-width="{5 + i}" stroke-linecap="round"><g id="n{i}">{dots}</g>'
            f'<use href="#n{i}" x="-{width}"/></g>'
        )
    return out, {drive: number for drive, number in lights.items() if number}


def _car(view: _Layout, number: int, car: _Example) -> Tuple[str, str, str]:
    """Definition of the outline, the car and its reflection on the road."""
    body, scale, tone = drawings.BODIES[car.body], view.scale, _colours().index(DRIVE_TYPES[car.drive][1])
    left, right = view.car - body.length * scale / 2, view.car + body.length * scale / 2
    away = view.width - left + 60
    turn = away / (body.wheel * scale) * 180 / np.pi
    place = f"translate({kit.num(left)} {kit.num(view.road)}) scale({kit.num(scale, 2)}"
    outline = f'<path id="b{number}" pathLength="1" d="{body.outline()}"/>'
    axles = [f'transform="translate({x} {-body.wheel}) scale({kit.num(body.wheel / 32, 3)})"' for x in (body.rear, body.front)]
    wheels = "".join(f'<g {axle}><g class="u" style="--w:{kit.num(turn, 0)}deg"><use href="#wh"/></g></g>' for axle in axles)
    rims = "".join(['<g class="h">', *(f'<circle class="ri" r="26.5" {axle}/>' for axle in axles), "</g>"])
    use = f'<use href="#b{number}"'
    beam_x, beam_y = body.beam
    segment, drive, series, age, power = (_drawn_at(row) for row in range(1, 6))
    lamps_on = _start(power + 0.25)
    glow = "".join(
        f'<ellipse cx="{kit.num(x)}" cy="{kit.num(y)}" rx="{kit.num(size)}" ry="{kit.num(min(size, 46))}" fill="url(#g{tone})"/>'
        for x, y, size in drawings.heart(body, car.drive)
    )
    drawn = (
        f'<g class="m" style="--d:{kit.num(away, 0)}px"><g transform="{place})">'
        f'<path class="l" style="{lamps_on}" fill="url(#beam)"'
        f' d="M{beam_x - 4} {beam_y - 6}L{beam_x + 560} -118V4L{beam_x - 4} {beam_y + 8}z"/>'
        f'<g class="o" style="{_start(segment + .3)}">{use} fill="#0a1127"/></g>'
        f'<g class="o" style="{_start(age)}">{use} fill="url(#p{tone})"/></g>'
        f'<g class="o" style="{_start(series)}"><path class="gs" d="{body.glass}"/>'
        f'<g class="o" style="{_start(power + .05)}" fill="{NEUTRAL}" fill-opacity=".85">{drawings.driver(body)}</g>'
        f'<path class="li" d="{body.lines}"/>'
        f'<path fill="#33457f" d="{body.headlight}"/><path fill="#5a2233" d="{body.taillight}"/></g>'
        f'<g class="o" style="{_start(drive)}">{glow}{drawings.powertrain(body, car.drive)}</g>'
        + '<g class="h">'
        + "".join(
            f'{use} class="d" style="{_start(segment)}" stroke-width="{width}" stroke-opacity="{opacity}"/>'
            for width, opacity in ((15, ".09"), (8, ".2"), (3, "1"))
        )
        + f'</g><g class="o" style="{_start(segment + .5)}">{wheels}{rims}</g>'
        f'<g class="l" style="{lamps_on}"><path fill="#fff8e0" stroke="#fff8e0" stroke-width="3" d="{body.headlight}"/>'
        f'<path fill="#ff4a5e" stroke="#ff4a5e" stroke-width="3" d="{body.taillight}"/></g></g></g>'
        f'<rect class="y" style="transform-origin:{kit.num(left)}px 0" x="{kit.num(left)}"'
        f' y="{kit.num(view.road + scale * (beam_y - 14))}" width="{kit.num(view.width - left)}" height="5" rx="2.5"'
        ' fill="url(#trail)"/>'
    )
    reflection = (
        f'<g class="m" style="--d:{kit.num(away, 0)}px">'
        f'<g class="o" style="{_start(segment + .5)}" transform="{place} {kit.num(-.5 * scale, 2)})">'
        f'<g class="h">{use} fill="#0a1127" stroke-width="3" stroke-opacity=".8"/></g>'
        + "".join(f'<use href="#wh" {axle}/>' for axle in axles)
        + f"{rims}</g></g>"
    )
    pool = (
        f'<ellipse class="o" style="{_start(power)}" cx="{kit.num(view.car)}" cy="{kit.num(view.road + 3)}"'
        f' rx="{kit.num((right - left) / 2 + 70)}" ry="17" fill="url(#g{tone})"/>'
    )
    return outline, pool + drawn, reflection


def _spotlight(view: _Layout, car: _Example, start: Tuple[float, float]) -> str:
    """The last light falls on the finished car."""
    half = drawings.BODIES[car.body].length * view.scale / 2 + 36
    top, tone = view.top + 5 * view.pitch + view.thick, _colours().index(DRIVE_TYPES[car.drive][1])
    return (
        f'<path class="c" style="{_start(_drawn_at(5) + .06)}" fill="url(#c{tone})" fill-opacity=".7"'
        f' d="M{kit.num(start[0])} {kit.num(top)}H{kit.num(start[1])}'
        f'L{kit.num(view.car + half)} {kit.num(view.road + 2)}H{kit.num(view.car - half)}z"/>'
    )


def household_cars(table, width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    """Eight cars, one per district, from their household to the road."""
    view, fleet, words = LAYOUTS[width], _Fleet(table), _Words()
    horizon, lights = _horizon(view, fleet)
    road, scenes, reflections, cascades, outlines, shown = view.road, "", "", "", "", []
    for number, car in enumerate(EXAMPLES):
        draws, colour = fleet.draws(car), DRIVE_TYPES[car.drive][1]
        cascade, last = _cascade(view, car, draws, words)
        outline, drawn, reflection = _car(view, number, car)
        group = f'<g class="e e{number}" style="--k:{number};--h:{colour}">'
        x, scale = view.landmark
        landmark = f'<g transform="translate({kit.num(x)} {kit.num(road - 6)}) scale({kit.num(scale, 2)})">'
        landmark += f"{drawings.LANDMARKS[car.district]()}</g>"
        scenes += f"{group}{landmark}{_spotlight(view, car, last)}{drawn}</g>"
        reflections += f"{group}{reflection}</g>"
        cascades += f"{group}{cascade}</g>"
        outlines += outline
        attributes = ("segment", "drive_type", "model_series", "age", "rated_power")
        values = {key: [draw.value, round(draw.share, 4)] for key, draw in zip(attributes, draws)}
        shown.append({"district": DISTRICTS[car.district], **values})
    ground = (
        f'<rect y="{kit.num(road)}" width="{width}" height="{kit.num(view.height - road)}" fill="#080d1e"/>{reflections}'
        f'<rect y="{kit.num(road)}" width="{width}" height="{kit.num(view.height - road)}" fill="url(#wet)"/>'
        f'<path stroke="#3a4a85" stroke-width="2.5" d="M0 {kit.num(road)}H{width}"/>'
    )
    frame = _frame(view, words)
    defs = _gradients(view) + f'<g id="wh">{drawings.wheel()}</g>{outlines}{words.defs()}'
    description = (
        "Eight cars come about one after the other, one per district. For each car, five bars show from which shares its segment,"
        " drive type, model series, age and rated power are drawn. Subsequently, the car with its powertrain appears on a road in"
        " front of a landmark of the district and drives off. The shares of segment and drive type refer to the district, the"
        " others to the whole region. The 100 lights on the horizon have the drive types of all household cars."
    )
    body = [horizon, ground, scenes, frame, cascades]
    return kit.document(width, view.height, "Synthesis of the household cars", description, _style(view) + _motion(), body, defs), {
        "household_cars": fleet.facts["cars"],
        "lights_on_the_horizon": lights,
        "examples": shown,
    }
