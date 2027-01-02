"""The first run of the model in six steps: an empty plate becomes a city, while a terminal shows the command of every step.

The columns are synthetic residents, the numbers come from the registries, the environment files and the records of the runs.
Everything else is an illustration.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase import svgkit as kit
from braunschweig.analysis.readme_showcase.cards import _wrap
from braunschweig.analysis.readme_showcase.strips import _Typewriter
from braunschweig.documentation import distribution

# Synthetic residents at the end of 2025 per square of 200 m in the section of ``census_figure``, in steps of 75, 9 = more than 600.
# The first line is the north, the first sign of a line the west.
CITY = (
    "2235300321110011544222011",
    "0011346566553111321111111",
    "0011245488741110112311111",
    "1011133413610000232222210",
    "1001111102112101102420140",
    "1000101285232004122335323",
    "1101434433511022625224221",
    "1111100535203681312211110",
    "7921596513675971001211110",
    "8968945316789932000111100",
    "7654132234799920000000000",
    "6653136122998700000011221",
    "4445759961698820000111120",
    "7254236672898992000010001",
    "9128742420455996000000000",
    "5166422123376889211010000",
    "5744567753568999631010000",
    "3625233413659631100000000",
    "9951001324501600000010000",
    "9720011344100232111000001",
    "2960100358600271023410102",
    "5891000156400010010210001",
    "5201000021000000000000040",
    "1010010021100000000011272",
    "0000011000000000001243243",
)
SIDE, STOREY = len(CITY), 11.0  # squares per side; height of one step of residents
SAMPLE = (
    (3, 9),
    (8, 1),
    (10, 9),
    (5, 16),
    (12, 12),
    (14, 15),
    (2, 19),
    (20, 5),
    (17, 6),
    (7, 20),
    (21, 23),
    (11, 5),
    (1, 13),
    (15, 17),
    (22, 3),
    (8, 13),
)
ROADS = (  # in squares, drawn by eye: the ring, the roads to the other towns and the motorways
    "M5 13C5 9 8 7 11 8S16 11 15 15 11 19 8 18 5 16 5 13z",
    "M10 13L13 7 12 0",
    "M10 13L18 12 25 8",
    "M10 13L15 19 17 25",
    "M10 13L7 20 7 25",
    "M10 13L4 12 0 9",
    "M0 2C7 5 14 4 25 2",
    "M19 0C18 9 19 17 23 25",
)
ROUTES = (  # way to obtain an input, as in the data registry, its name and its colour
    ("download", "Open downloads", kit.WORK),
    ("apply", "Application (travel survey)", kit.OUT),
    ("on_request", "Requests to TUBS-IVS", kit.HOME),
    ("generate", "Own builds by script", kit.NETWORK),
    ("provided", "Part of the repository", kit.EDUCATION),
)
MISSING = 2  # row of ROUTES whose files are missing at first in the check
LAYER = 25.0  # distance between two layers of input data
RESULTS = ("Population", "MATSim scenario", "Dashboards")
COLUMN = ("#ffd596", kit.HOME, "#a8651a")  # top, left and right side
DIM = "#3d4c80"
LEAVE = 1.2  # seconds before the end of the loop at which everything leaves


@dataclass(frozen=True)
class Step:
    label: str  # below the line with all steps
    title: str
    words: str
    command: str
    number: str
    unit: str
    seconds: float


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    cell: Tuple[float, float]  # half width and half height of a square
    middle: Tuple[float, float]  # of the plate
    title: Tuple[str, ...]
    badge: Tuple[float, float]
    panel: Tuple[float, float, float]  # left edge, first line of the words, width
    number: float  # baseline of the number
    rows: float  # baseline of the first row of inputs
    sizes: Tuple[float, float, float, float]  # title, words, number, unit
    terminal: Tuple[float, float]  # top and height
    typed: Tuple[float, int]  # type size and letters per line
    line: Tuple[float, float, float]  # first step, last step, height
    labels: bool
    results: Tuple[Tuple[float, float], ...]  # upper left corner of the cards


LAYOUTS = {
    kit.WIDE: _Layout(
        kit.WIDE,
        838,
        (12.6, 5.4),
        (398.0, 322.0),
        ("First run of the model in six steps",),
        (828.0, 168.0),
        (802.0, 232.0, 430.0),
        424.0,
        372.0,
        (35, 26, 76, 25),
        (628.0, 70.0),
        (23, 90),
        (86.0, 1194.0, 754.0),
        True,
        ((30.0, 84.0), (588.0, 92.0), (604.0, 500.0)),
    ),
    kit.PHONE: _Layout(
        kit.PHONE,
        1390,
        (12.1, 5.2),
        (366.0, 420.0),
        ("First run of the model", "in six steps"),
        (66.0, 786.0),
        (40.0, 856.0, 640.0),
        1050.0,
        952.0,
        (42, 31, 80, 30),
        (1198.0, 102.0),
        (21.5, 46),
        (66.0, 654.0, 1348.0),
        False,
        ((24.0, 148.0), (512.0, 176.0), (512.0, 612.0)),
    ),
}


def facts(root: str, stages: int) -> Dict[str, object]:
    """Numbers of the figure: packages, inputs by the way to obtain them and the records of both runs; ``stages`` of a whole run."""

    def read(*path: str) -> str:
        with open(os.path.join(root, *path), encoding="utf-8") as handle:
            return handle.read()

    lock, pip = read("environments", "server-linux-64.lock"), read("environments", "requirements-server-linux-64.txt")
    small = read("docs", "runs", "fresh-clone-small-run-2026-12-23.yml")
    ended = re.search(r"the first example ended with exit code 0 after (\d+) s", small)
    made = re.search(r"First example: [\d,]+ households, ([\d,]+) persons, ([\d,]+) trips", " ".join(small.split()))
    if not ended or not made:
        raise ValueError("The record of the small example no longer names its run time, persons and trips in the expected words")
    run = json.loads(read("docs", "assets", "readme", "facts.json"))["run"]["figures"]
    inputs = distribution.inputs_by_route("popsim_mid", distribution.load_facts(root))
    if set(inputs) != {route for route, _, _ in ROUTES}:
        raise ValueError(f"The figure has other ways to obtain an input than the data registry: {sorted(inputs)}")
    return {
        "packages": (
            sum(line.startswith("https://") for line in lock.splitlines())
            + sum(bool(line.strip()) and line[0] != "#" for line in pip.splitlines())
        ),
        "small_example_minutes": round(int(ended[1]) / 60),
        "small_example_persons": int(made[1].replace(",", "")),
        "small_example_trips": int(made[2].replace(",", "")),
        "inputs": {route: inputs[route] for route, _, _ in ROUTES},
        "stages": stages,
        "simulation_hours": round(run["terminal"]["seconds_per_stage"]["matsim.simulation.run"] / 3600),
        "iterations": run["terminal"]["iterations"],
        "residents": run["numbers"]["residents"],
        "trips": run["numbers"]["trips on one weekday"],
    }


def steps(numbers: Dict[str, object]) -> List[Step]:
    missing = sum(count for route, count in numbers["inputs"].items() if route != "provided")
    return [
        Step(
            "Installation",
            "Installation",
            "Repository and Python environment with the versions of the run server",
            "conda create --name eqasim --file environments/server-linux-64.lock",
            f"{numbers['packages']}",
            "packages in fixed versions",
            6.0,
        ),
        Step(
            "Small example",
            "Small example",
            "1 % of the residents, generated from public data only",
            "python scripts/run_synpp.py configs/fixtures/config_smoke_simple_ipf.yml",
            f"{numbers['small_example_minutes']} min",
            f"for {numbers['small_example_persons']:,} persons with {numbers['small_example_trips']:,} trips",
            6.5,
        ),
        Step(
            "Input data",
            "Input data",
            f"Foundation of the whole model, {missing} data sets to obtain and {numbers['inputs']['provided']} included",
            "python scripts/fetch_input_data.py --pipeline popsim_mid --dry-run",
            "",
            "",
            8.0,
        ),
        Step(
            "Check",
            "Check of the input data",
            "List of all files, with the way to obtain the missing ones",
            "python scripts/verify_braunschweig_inputs.py --matsim --pipeline popsim_mid",
            "",
            "",
            7.0,
        ),
        Step(
            "Model run",
            "Model run",
            f"{numbers['stages']} stages from the raw data to the simulated weekday",
            "python scripts/run_synpp.py configs/base_bs.yml my_run.yml",
            f"{numbers['simulation_hours']} h",
            f"for the simulation of all residents in {numbers['iterations']} iterations",
            8.5,
        ),
        Step(
            "Results",
            "Results",
            "Population, MATSim scenario and dashboards in one folder",
            "ls eqasim-data/output_my_run",
            f"{numbers['trips'] / 1e6:.1f} million",
            f"trips of {numbers['residents'] / 1e6:.2f} million residents on one weekday",
            10.0,
        ),
    ]


class _Figure:
    """Collects the CSS of one loop; seconds count from its beginning."""

    def __init__(self, place: _Layout, plan: List[Step], numbers: Dict[str, object]):
        self.place, self.plan, self.numbers, self.css, self.defs = place, plan, numbers, "", ""
        self.start = [sum(step.seconds for step in plan[:k]) for k in range(len(plan) + 1)]
        self.whole, self.letters = self.start[-1], kit.Letters()
        self.text = self.letters.text

    # ---- time -------------------------------------------------------------------------------------------------------------------

    def at(self, second: float) -> str:
        return f"{kit.num(100 * min(max(second, 0), self.whole) / self.whole, 2)}%"

    def move(self, name: str, *frames: Tuple[float, str], curve: str = "linear", extra: str = "") -> str:
        """A class that runs through states at given seconds of the loop."""
        states = (
            f"0%{{{frames[0][1]}}}"
            + "".join(f"{self.at(second)}{{{state}}}" for second, state in frames)
            + f"100%{{{frames[-1][1]}}}"
        )
        self.css += (
            f"@keyframes {name}{{{states}}}.{name}{{{extra}animation:{name} {kit.num(self.whole, 1)}s {curve} infinite both}}"
        )
        return name

    def shown(self, name: str, begin: float, end: float, content: str, still: bool = False, fade: float = 0.35) -> str:
        """Content that is visible from ``begin`` to ``end``; ``still`` keeps it in the picture without motion."""
        last = (
            [(end, "opacity:1"), (end + fade, "opacity:0")]
            if end + fade < self.whole
            else [(self.whole - fade, "opacity:1"), (self.whole, "opacity:0")]
        )
        self.move(name, (begin, "opacity:0"), (begin + fade, "opacity:1"), *last)
        return f'<g class="{name}{"" if still else " motion"}">{content}</g>'

    def group(
        self,
        name: str,
        begin: float,
        hidden: str,
        spread: float,
        gone: str = "transform:none;opacity:0",
        duration: float = 0.8,
        until: float = 0,
    ) -> None:
        """A class for many parts that arrive one after the other, each with its own delay of at most ``spread`` (``late``).

        A delay shifts the whole loop of a part. All of them leave so early that none is still there when the loop begins again.
        """
        end = (until or self.whole - LEAVE) - spread
        self.move(
            name,
            (begin, hidden),
            (begin + duration, "transform:none;opacity:1"),
            (end, "transform:none;opacity:1"),
            (end + 0.5, gone),
            curve="cubic-bezier(.3,.7,.3,1)",
        )

    @staticmethod
    def late(seconds: float) -> str:
        return f' style="animation-delay:{kit.num(seconds, 2)}s"'

    # ---- the plate and what stands on it ----------------------------------------------------------------------------------------

    def on(self, u: float, v: float) -> Tuple[float, float]:
        """Place of a point of the plate; ``u`` runs to the east and ``v`` to the south, in squares."""
        (a, b), (x, y) = self.place.cell, self.place.middle
        return x + (u - v) * a, y + (u + v - SIDE) * b

    def flat(self, content: str, lower: float = 0) -> str:
        (a, b), (x, y) = self.place.cell, self.place.middle
        matrix = " ".join(kit.num(value, 2) for value in (a, b, -a, b, x, y + lower - SIDE * b))
        return f'<g transform="matrix({matrix})">{content}</g>'

    def diamond(self, lower: float = 0, rim: float = 0.7) -> str:
        """Outline of the plate."""
        (a, b), (x, y) = self.place.cell, self.place.middle
        wide, deep, y = (SIDE / 2 + rim) * 2 * a, (SIDE / 2 + rim) * 2 * b, y + lower
        return (
            f"M{kit.num(x - wide)} {kit.num(y)}L{kit.num(x)} {kit.num(y - deep)}L{kit.num(x + wide)} {kit.num(y)}L{kit.num(x)}"
            f" {kit.num(y + deep)}z"
        )

    def plate(self) -> str:
        """Tiles that fall into place during the installation."""
        size, pause, out = 5, 0.3, ""
        self.group("fall", 0.5, "transform:translateY(-90px);opacity:0", spread=pause * (2 * size - 2))
        for diagonal in range(2 * size - 1):
            tiles = "".join(
                f'<path d="M{k * 5 + .12} {(diagonal - k) * 5 + .12}h4.76v4.76h-4.76z"/>'
                for k in range(size)
                if 0 <= diagonal - k < size
            )
            out += f'<g class="fall"{self.late(pause * diagonal)}>{self.flat(tiles)}</g>'
        return f'<g fill="#15204a" stroke="{DIM}" stroke-width=".1">{out}</g>'

    def sample(self) -> str:
        """Single persons of the small example."""
        self.group(
            "pop",
            self.start[1] + 0.9,
            "transform:scale(0);opacity:1",
            spread=0.16 * len(SAMPLE),
            duration=0.45,
            until=self.start[4] + 4.6,
        )
        self.css += ".pop{transform-box:fill-box;transform-origin:50% 100%}"
        self.defs += (
            f'<g id="person"><path fill="{kit.HOME}" d="M-4.6 0v-8a4.6 4.6 0 0 1 9.2 0v8z"/><circle cy="-17" r="4.4"'
            f' fill="{COLUMN[0]}"/></g>'
        )
        out = ""
        for k, (u, v) in enumerate(sorted(SAMPLE, key=sum)):
            x, y = self.on(u + 0.5, v + 0.5)
            out += (
                f'<g transform="translate({kit.num(x)} {kit.num(y)})"><g class="pop"{self.late(.16 * (k * 7 % len(SAMPLE)))}><use'
                ' href="#person"/></g></g>'
            )
        return f'<g class="motion">{out}</g>'

    def layers(self) -> Tuple[str, str]:
        """Input data slide below the plate. In the check, a light meets every layer and leaves a mark."""
        back = marks = ""
        begin, check = self.start[2], self.start[3]
        for k, (_, _, colour) in reversed(list(enumerate(ROUTES))):
            lower, side = (k + 1) * LAYER, -1 if k % 2 else 1
            self.move(
                f"slide{k}",
                (begin + 0.5 + k, f"transform:translateX({side * 420}px);opacity:0"),
                (begin + 1.5 + k, "transform:none;opacity:1"),
                (self.whole - LEAVE, "transform:none;opacity:1"),
                (self.whole - LEAVE + 0.5, "transform:none;opacity:0"),
                curve="cubic-bezier(.2,.7,.2,1)",
            )
            self.move(
                f"scan{k}",
                (check + 0.8 + 0.8 * k, "opacity:0"),
                (check + 1 + 0.8 * k, "opacity:1"),
                (check + 1.9 + 0.8 * k, "opacity:0"),
            )
            shape = self.diamond(lower)
            back += (
                f'<g class="slide{k}"><path fill="{colour}" fill-opacity=".55" transform="translate(0 6)" d="{shape}"/><path'
                f' fill="{kit.PANEL}" d="{shape}"/><path fill="{colour}" fill-opacity=".2" stroke="{colour}" stroke-width="2"'
                f' d="{shape}"/></g><path class="scan{k} motion" fill="none" stroke="#fff" stroke-width="5"'
                f' stroke-linejoin="round" d="{shape}"/>'
            )
            x, y = self.on(-0.7, SIDE + 0.7)
            marks += f'<g transform="translate({kit.num(x - 18)} {kit.num(y + lower + 2)})">{self.status(k, 9.5, f"mark{k}")}</g>'
        return back, marks

    def status(self, k: int, r: float, name: str) -> str:
        """The mark of an input in the check: a tick, and for one of them first a sign that files are missing."""
        found = self.start[3] + 1 + 0.8 * k
        tick = (
            f'<circle r="{r}" fill="{kit.EDUCATION}"/><path fill="none" stroke="{kit.BACKGROUND}"'
            f' stroke-width="{kit.num(r * .3)}" stroke-linecap="round" stroke-linejoin="round" d="M{kit.num(-r * .45)}'
            f' {kit.num(r * .05)}l{kit.num(r * .32)} {kit.num(r * .34)}l{kit.num(r * .58)} {kit.num(-r * .7)}"/>'
        )
        out = ""
        if k == MISSING:
            sign = (
                f'<circle r="{r}" fill="{kit.HOME}"/><path stroke="{kit.BACKGROUND}" stroke-width="{kit.num(r * .3)}"'
                f' stroke-linecap="round" d="M0 {kit.num(-r * .5)}v{kit.num(r * .5)}M0 {kit.num(r * .5)}h0"/>'
            )
            out, found = self.shown(f"{name}m", found, found + 2.9, sign, fade=0.1), found + 3
        return out + self.shown(name, found, self.whole - LEAVE, tick, still=True, fade=0.15)

    def city(self) -> str:
        """Roads and columns of the whole population, which grow from the back to the front, and the traffic."""
        begin = self.start[4] + 1.2
        pause = 0.05
        self.group(
            "grow",
            begin,
            "transform:scaleY(0);opacity:1",
            spread=pause * (2 * SIDE - 2),
            gone="transform:scaleY(0);opacity:1",
            duration=0.9,
        )
        self.move(
            "road",
            (begin + 0.6, "stroke-dashoffset:100;opacity:0"),
            (begin + 0.8, "stroke-dashoffset:93;opacity:1"),
            (begin + 3.4, "stroke-dashoffset:0;opacity:1"),
            (self.whole - LEAVE, "stroke-dashoffset:0;opacity:1"),
            (self.whole - LEAVE + 0.5, "stroke-dashoffset:0;opacity:0"),
            extra="stroke-dasharray:100 100;",
        )
        self.css += "@keyframes car{to{stroke-dashoffset:-20}}.car{stroke-dasharray:0 10;animation:car 2.6s linear infinite}"
        roads = "".join(f'<path class="road" pathLength="100" d="{road}"/>' for road in ROADS)
        cars = "".join(f'<path class="car"{self.late(-.4 * k)} pathLength="100" d="{road}"/>' for k, road in enumerate(ROADS))
        out = self.flat(f'<g fill="none" stroke="#4c64b8" stroke-width=".34" stroke-linejoin="round">{roads}</g>')
        out += self.shown(
            "cars",
            begin + 3.6,
            self.whole - LEAVE,
            self.flat(f'<g fill="none" stroke="{kit.DRIVING}" stroke-width=".42" stroke-linecap="round">{cars}</g>'),
            still=True,
        )
        (a, b), high = self.place.cell, np.array([[int(sign) for sign in line] for line in CITY])
        side, front, slope = a * 0.8, b * 0.8, b / a
        for k in range(2 * SIDE - 1):
            right = left = top = ""
            for v in range(max(0, k - SIDE + 1), min(SIDE, k + 1)):
                if tall := high[v, k - v] * STOREY:
                    x = (k - 2 * v) * a
                    right += f"M{kit.num(x + side / 2)} {kit.num(front + x * slope)}v{kit.num(-tall)}"
                    left += f"M{kit.num(x - side / 2)} {kit.num(front - x * slope)}v{kit.num(-tall)}"
                    top += (
                        f"M{kit.num(x - side)} {kit.num(-tall)}l{kit.num(side)} {kit.num(-front)}l{kit.num(side)}"
                        f" {kit.num(front)}l{kit.num(-side)} {kit.num(front)}z"
                    )
            if top:
                x, y = self.place.middle
                out += (
                    f'<g transform="translate({kit.num(x)} {kit.num(y + (k + 1 - SIDE) * b)})"><g'
                    f' class="grow"{self.late(pause * k)}><g fill="none" stroke-width="{kit.num(side, 2)}"><path'
                    f' stroke="{COLUMN[2]}" transform="matrix(1 {kit.num(-slope, 3)} 0 1 0 0)" d="{right}"/><path'
                    f' stroke="{COLUMN[1]}" transform="matrix(1 {kit.num(slope, 3)} 0 1 0 0)" d="{left}"/></g><path'
                    f' fill="{COLUMN[0]}" d="{top}"/></g></g>'
                )
        return out

    def rising(self) -> str:
        """Light from the input data into the city during the model run."""
        self.css += "@keyframes rise{to{stroke-dashoffset:-60}}.rise{stroke-dasharray:10 50;animation:rise 1.1s linear infinite}"
        lines = ""
        for k in range(18):
            u, v = (SIDE + 0.2, 1 + 2.6 * (k // 2)) if k % 2 else (1 + 2.6 * (k // 2), SIDE + 0.2)
            x, y = self.on(u, v)
            lines += f"M{kit.num(x)} {kit.num(y + LAYER * len(ROUTES))}V{kit.num(y)}"
        light = f'<path class="rise" fill="none" stroke="{COLUMN[0]}" stroke-width="3.6" stroke-linecap="round" d="{lines}"/>'
        return self.shown("light", self.start[4] + 0.4, self.start[5] - 0.6, light)

    def results(self) -> str:
        """Three cards with the output of a run."""
        begin, out, size = self.start[5], "", 21.5
        icons = (
            "".join(
                f'<path stroke="{kit.MUTED}" stroke-width="5" stroke-linecap="round" d="M44 {y}h{w}"/><circle cx="24" cy="{y}"'
                f' r="7" fill="{kit.HOME}"/>'
                for y, w in ((22, 84), (43, 62), (64, 92))
            ),
            f'<path fill="none" stroke="{kit.MUTED}" stroke-width="4" d="M20 62L50 24 84 50 132 20M50 24L58 66 84 50 128 66"/>'
            + "".join(
                f'<circle cx="{x}" cy="{y}" r="7" fill="{kit.DRIVING}"/>'
                for x, y in ((20, 62), (50, 24), (84, 50), (132, 20), (58, 66), (128, 66))
            ),
            "".join(
                f'<path fill="{colour}" d="M{18 + 25 * k} 72v{-h}h16v{h}z"/>'
                for k, (h, colour) in enumerate(
                    ((22, kit.HOME), (48, kit.WORK), (34, kit.EDUCATION), (56, kit.OUT), (40, kit.DRIVING))
                )
            ),
        )
        for k, ((x, y), name, icon) in enumerate(zip(self.place.results, RESULTS, icons)):
            self.move(
                f"card{k}",
                (begin + 0.8 + 0.7 * k, "transform:translateY(26px);opacity:0"),
                (begin + 1.3 + 0.7 * k, "transform:none;opacity:1"),
                (self.whole - LEAVE, "transform:none;opacity:1"),
                (self.whole - LEAVE + 0.5, "transform:none;opacity:0"),
                curve="ease-out",
            )
            out += (
                f'<g transform="translate({kit.num(x)} {kit.num(y)})"><g class="card{k}"><rect width="186" height="106" rx="14"'
                f' fill="{kit.PANEL}" stroke="{DIM}" stroke-width="2"/><g transform="translate(12 -6)'
                f' scale(.95)">{icon}</g>{self.text(name, 16, 92, size, kit.TEXT, 500)}</g></g>'
            )
        return out

    # ---- the words --------------------------------------------------------------------------------------------------------------

    def panel(self) -> str:
        """Title, words and number of every step."""
        (x, top, wide), (title, size, big, small), out = self.place.panel, self.place.sizes, ""
        badge_x, badge_y = self.place.badge
        for k, step in enumerate(self.plan):
            body = f'<circle cx="{badge_x}" cy="{badge_y}" r="26" fill="{kit.HOME}"/>' + self.text(
                str(k + 1), badge_x, badge_y + 10, 29, kit.BACKGROUND, 500, "middle"
            )
            body += self.text(step.title, badge_x + 42, badge_y + title * 0.35, title, kit.TEXT, 500)
            body += "".join(
                self.text(line, x, top + size * 1.36 * n, size, kit.MUTED) for n, line in enumerate(_wrap(step.words, size, wide))
            )
            if step.number:
                body += self.text(step.number, x, self.place.number, big, kit.HOME, 500)
                body += "".join(
                    self.text(line, x, self.place.number + small * (1.55 + 1.3 * n), small, kit.MUTED)
                    for n, line in enumerate(_wrap(step.unit, small, wide))
                )
            out += self.shown(
                f"step{k}", self.start[k] + (0.3 if k else 0), self.start[k + 1] - 0.1, body, still=k == len(self.plan) - 1
            )
        rows, pitch = "", size * 1.75
        for k, (route, name, colour) in enumerate(ROUTES):
            y = self.place.rows + k * pitch
            self.move(f"row{k}", (self.start[2] + 1 + k, "opacity:0"), (self.start[2] + 1.4 + k, "opacity:1"))
            rows += (
                f'<g class="row{k}"><rect x="{kit.num(x)}" y="{kit.num(y - size * .8)}" width="9" height="{kit.num(size)}" rx="4"'
                f' fill="{colour}"/>'
                + self.text(str(self.numbers["inputs"][route]), x + 62, y, size * 1.12, colour, 500, "end")
                + self.text(name, x + 78, y, size, kit.TEXT)
                + f'<g transform="translate({kit.num(x + wide - 14)}'
                f' {kit.num(y - size * .33)})">{self.status(k, size * .46, f"state{k}")}</g></g>'
            )
        return out + self.shown("rows", self.start[2] + 0.3, self.start[4] - 0.1, rows)

    def terminal(self) -> str:
        """The command of every step types itself."""
        (top, height), (size, letters) = self.place.terminal, self.place.typed
        pen, width, out = _Typewriter(size), self.place.width, ""
        first = top + height / 2 + size * 0.33 - (0 if width == kit.WIDE else size * 0.75)
        left = 132.0 if width == kit.WIDE else 40.0
        for k, step in enumerate(self.plan):
            lines, begin, body = _break(step.command, letters), self.start[k] + 0.5, ""
            for n, line in enumerate(lines):
                spent, reach = 1.5 * len(line) / len(step.command), len(line) * pen.advance + 6
                y = first + n * size * 1.5
                self.move(
                    f"t{k}{n}",
                    (begin, "transform:none"),
                    (begin + spent, f"transform:translateX({kit.num(reach)}px)"),
                    curve=f"steps({len(line)})",
                )
                body += pen.write(line, left + (30 if n == 0 else 52), y, kit.TEXT)
                body += (
                    f'<rect class="t{k}{n} motion" x="{kit.num(left + (28 if n == 0 else 50))}" y="{kit.num(y - size)}"'
                    f' width="{width}" height="{kit.num(size * 1.4)}" fill="{kit.PANEL}"/>'
                )
                begin += spent
            out += self.shown(
                f"line{k}",
                self.start[k] + (0.2 if k else 0),
                self.start[k + 1] - 0.1,
                body,
                still=k == len(self.plan) - 1,
                fade=0.2,
            )
        frame = f'<rect y="{kit.num(top)}" width="{width}" height="{kit.num(height)}" fill="{kit.PANEL}"/>'
        if width == kit.WIDE:
            frame += "".join(
                f'<circle cx="{38 + 26 * i}" cy="{kit.num(top + height / 2)}" r="7.5" fill="{c}"/>'
                for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840"))
            )
        frame += pen.write("$", left, first, kit.EDUCATION)
        self.defs += pen.definitions()
        return frame + out

    def overview(self) -> str:
        """The line with all steps."""
        first, last, y = self.place.line
        spots = np.linspace(first, last, len(self.plan))
        travel = [(0.0, "stroke-dashoffset:100")]
        for k in range(1, len(self.plan)):
            reached = 100 - 100 * k / (len(self.plan) - 1)
            travel += [(self.start[k] - 0.5, travel[-1][1]), (self.start[k] + 0.2, f"stroke-dashoffset:{kit.num(reached)}")]
        self.move("way", *travel, extra="stroke-dasharray:100 100;")
        rail = f"M{kit.num(first)} {kit.num(y)}H{kit.num(last)}"
        out = (
            f'<path stroke="{kit.LINE}" stroke-width="5" d="{rail}"/><path class="way" pathLength="100" stroke="{kit.HOME}"'
            f' stroke-width="5" d="{rail}"/>'
        )
        for k, (step, x) in enumerate(zip(self.plan, spots)):
            number = lambda colour: self.text(str(k + 1), x, y + 8, 23, colour, 500, "middle")
            out += (
                f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="20" fill="{kit.BACKGROUND}" stroke="{DIM}"'
                f' stroke-width="3"/>{number(kit.MUTED)}'
            )
            done = f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="20" fill="{kit.HOME}"/>{number(kit.BACKGROUND)}'
            out += self.shown(f"dot{k}", self.start[k] + (0.1 if k else -1), self.whole, done, still=True, fade=0.2)
            halo = f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="30" fill="{kit.HOME}" fill-opacity=".2"/>'
            if self.place.labels:
                out += self.text(step.label, x, y + 54, 23, kit.MUTED, anchor="middle")
                halo += self.text(step.label, x, y + 54, 23, kit.TEXT, 500, "middle")
            out += self.shown(
                f"now{k}",
                self.start[k] + (0.1 if k else -1),
                self.start[k + 1] - 0.1,
                halo,
                still=k == len(self.plan) - 1,
                fade=0.2,
            )
        return out


def _break(command: str, letters: int) -> List[str]:
    """A long command in two lines, broken at a blank as a shell allows it."""
    if len(command) <= letters:
        return [command]
    cut = command.rindex(" ", 0, letters - 1)
    return [command[:cut] + " \\", command[cut + 1 :]]


def first_run(numbers: Dict[str, object], width: int = kit.WIDE) -> Tuple[str, Dict[str, object]]:
    """The six steps from the clone to the results."""
    place, plan = LAYOUTS[width], steps(numbers)
    figure = _Figure(place, plan, numbers)
    (x, y), small = place.middle, 25 if width == kit.WIDE else 27
    layers, marks = figure.layers()
    body = [
        f'<ellipse cx="{kit.num(x)}" cy="{kit.num(y + 40)}" rx="470" ry="330" fill="url(#glow)"/>',
        *(
            figure.text(line, 36, (58 if width == kit.WIDE else 66) + 46 * n, 36, kit.TEXT, 500)
            for n, line in enumerate(place.title)
        ),
        figure.text("Illustration", width - 36, 56 if width == kit.WIDE else 64, small, kit.MUTED, anchor="end"),
        layers,
        figure.rising(),
        figure.plate(),
        figure.city(),
        figure.sample(),
        marks,
        figure.results(),
        figure.panel(),
        figure.terminal(),
        figure.overview(),
    ]
    defs = (
        f'<radialGradient id="glow"><stop stop-color="#26336b" stop-opacity=".75"/><stop offset="1" stop-color="{kit.BACKGROUND}"'
        ' stop-opacity="0"/></radialGradient>'
    )
    description = "Six steps from an empty plate to a city. " + " ".join(
        f"{k + 1}: {step.title}. {step.words}{f', {step.number} {step.unit}' if step.number else ''}."
        for k, step in enumerate(plan)
    )
    return kit.document(
        width,
        place.height,
        "First run of the model",
        description,
        figure.css,
        body,
        defs + figure.defs + figure.letters.definitions(),
    ), dict(numbers)
