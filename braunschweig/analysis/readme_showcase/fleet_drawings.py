"""Drawings for the figure of the household cars: cars seen from the side with their powertrain, and landmarks of the districts.

Nothing here is data. A car is drawn in centimeters to scale, without a logo, with its front on the right and the road at y = 0;
heights are negative. A landmark is drawn in pixels around x = 0. The classes of the paths are styled by ``fleet_figure``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np

from braunschweig.analysis.readme_showcase.svgkit import num

ARCH = 6  # gap between a tyre and the body
PISTON_STROKE = 9
CELLS = 12  # cells drawn in the battery of an electric car


@dataclass(frozen=True)
class Body:
    """Side view of a car. ``shell`` runs from the rear bumper over the roof to the front bumper."""

    length: int
    rear: int  # axles
    front: int
    wheel: int  # radius
    sill: int  # height of the underbody
    shell: str
    glass: str
    lines: str  # doors, handles, roof rails
    headlight: str
    taillight: str
    beam: Tuple[int, int]  # where the light leaves the headlight
    driver: Tuple[int, int, int]  # middle of the head, and lower edge of the window
    rear_engine: bool = False

    def outline(self) -> str:
        reach = self.wheel + ARCH
        half = float(np.sqrt(reach**2 - (self.wheel - self.sill) ** 2))
        arches = "".join(
            f"L{num(x + half)} {-self.sill}A{reach} {reach} 0 1 0 {num(x - half)} {-self.sill}" for x in (self.front, self.rear)
        )
        return f"{self.shell}{arches}z"


BODIES: Dict[str, Body] = {
    "compact": Body(
        428, 80, 342, 32, 20,
        "M22 -20C8 -20 3 -28 3 -42C3 -60 6 -72 10 -84C13 -95 20 -108 34 -132C37 -138 44 -141 54 -142C100 -148 170 -149 214 -142"
        "C236 -138 262 -122 298 -98C330 -95 372 -90 398 -78C414 -70 424 -60 425 -44C426 -30 422 -21 410 -20",
        "M48 -99C53 -112 60 -124 68 -131C100 -136 135 -137 165 -136L167 -98zM175 -136C190 -135.5 200 -134 208 -132"
        "C230 -127 254 -112 276 -97L177 -98z",
        "M171 -97C174 -70 172 -45 168 -24M270 -94C278 -78 277 -58 268 -38C262 -28 258 -24 254 -22M182 -85h17M92 -85h15"
        "M124 -34H300M404 -40h20",
        "M390 -74C404 -70 412 -63 416 -54L395 -60z",
        "M9 -88L27 -90L25 -76L6 -73z",
        (412, -61),
        (214, -117, -98),
    ),
    "supermini": Body(
        394, 62, 317, 31, 20,
        "M18 -20C6 -20 2 -28 2 -42C2 -62 5 -76 10 -88C14 -102 20 -118 32 -138C36 -144 44 -147 56 -148C96 -153 150 -153 190 -146"
        "C214 -141 242 -122 272 -100C306 -96 344 -88 366 -76C382 -68 391 -58 392 -42C393 -28 388 -20 376 -20",
        "M42 -103C46 -115 52 -128 60 -137C90 -142 120 -143 147 -142L150 -102zM157 -142C168 -141 178 -140 186 -138"
        "C206 -132 230 -117 252 -100L160 -102z",
        "M154 -101C157 -74 155 -48 151 -24M246 -97C254 -82 253 -62 245 -42C240 -30 236 -25 232 -22M166 -88h16M82 -88h14"
        "M106 -34H274M372 -40h18",
        "M358 -74C371 -70 380 -62 384 -52L364 -59z",
        "M8 -94L24 -97L23 -80L5 -77z",
        (380, -60),
        (192, -122, -102),
    ),
    "mini": Body(
        360, 55, 297, 29, 20,
        "M16 -20C5 -20 2 -27 2 -40C2 -64 5 -80 9 -92C14 -112 22 -132 40 -142C64 -152 132 -153 168 -147C194 -141 222 -122 250 -100"
        "C282 -97 314 -91 336 -79C351 -69 358 -56 358 -40C358 -27 353 -20 343 -20",
        "M34 -103C39 -118 47 -131 59 -138C80 -143 98 -144 116 -144L118 -103zM126 -144C142 -144 154 -143 164 -141"
        "C186 -135 210 -118 231 -101L128 -103z",
        "M122 -102C125 -74 123 -48 119 -24M226 -98C234 -84 234 -62 226 -44C220 -31 215 -25 211 -22M134 -88h15"
        "M96 -34H256M340 -40h17",
        "M327 -77C338 -72 346 -64 350 -54L333 -60z",
        "M8 -98L22 -101L21 -80L5 -77z",
        (346, -62),
        (168, -123, -102),
    ),
    "suv": Body(
        458, 90, 367, 36, 26,
        "M20 -26C8 -26 4 -34 4 -50C4 -70 8 -84 12 -98C16 -112 24 -130 38 -150C42 -156 50 -159 62 -160C110 -166 190 -166 232 -158"
        "C256 -152 286 -132 316 -110C352 -106 398 -100 426 -88C444 -80 454 -66 455 -48C456 -34 450 -26 438 -26",
        "M50 -113C56 -127 64 -140 73 -149C110 -154 148 -155 181 -154L184 -112zM192 -154C206 -153 218 -151 227 -149"
        "C250 -142 274 -126 296 -109L194 -112z",
        "M188 -111C191 -82 189 -56 185 -30M290 -106C299 -90 298 -68 288 -46C283 -36 278 -31 274 -28M200 -96h18M104 -96h16"
        "M138 -40H320M84 -163v-7H214v8M430 -46h24",
        "M416 -86C430 -81 441 -73 446 -63L424 -70z",
        "M9 -102L30 -105L28 -90L7 -87z",
        (441, -71),
        (232, -133, -112),
    ),
    "estate": Body(
        477, 108, 387, 33, 20,
        "M20 -20C8 -20 3 -28 3 -42C3 -62 6 -76 12 -88C18 -102 30 -122 48 -138C54 -143 62 -145 74 -146C130 -151 210 -151 252 -144"
        "C276 -139 304 -120 336 -98C372 -95 418 -90 446 -78C464 -70 474 -58 475 -42C476 -28 470 -20 458 -20",
        "M50 -101C58 -114 68 -127 80 -136L122 -139V-100zM130 -100V-139C160 -141 186 -141 208 -140L211 -99zM219 -140"
        "C232 -139 242 -138 250 -136C272 -130 294 -114 314 -98L221 -99z",
        "M215 -98C218 -72 216 -46 212 -24M308 -95C317 -80 316 -60 306 -40C300 -29 296 -24 292 -22M226 -86h18M140 -86h17"
        "M92 -148v-7H232v8M152 -34H344M452 -40h22",
        "M436 -76C451 -72 462 -64 467 -53L444 -60z",
        "M9 -92L32 -95L30 -81L6 -77z",
        (462, -62),
        (252, -119, -99),
    ),
    "utility": Body(
        450, 84, 360, 33, 22,
        "M14 -22C4 -22 2 -28 2 -42L4 -120C5 -150 8 -166 16 -174C22 -179 34 -180 50 -180L220 -180C250 -179 268 -170 284 -154"
        "L330 -108C362 -104 400 -96 424 -84C440 -76 447 -62 448 -44C448 -28 442 -22 430 -22",
        "M22 -114L24 -158C25 -165 28 -167 34 -167H96V-114zM104 -114V-167H190V-114zM200 -112V-167H222C242 -166 258 -158 272 -146"
        "L306 -110z",
        "M196 -110V-26M300 -106C310 -88 308 -66 296 -46C290 -35 284 -28 280 -26M100 -110V-68M206 -94h18M112 -94h17M20 -101H190"
        "M130 -36H314M424 -42h22",
        "M414 -84C427 -79 435 -70 439 -58L418 -66z",
        "M5 -122H16V-82H4z",
        (434, -67),
        (240, -138, -112),
    ),
    "motorhome": Body(
        700, 200, 604, 35, 30,
        "M18 -34C10 -34 8 -38 8 -46L6 -276C6 -286 10 -290 20 -290H556C604 -290 634 -276 640 -246C643 -226 632 -214 612 -210"
        "L572 -204L642 -134C668 -126 686 -112 691 -92C697 -70 699 -52 698 -40C697 -28 692 -24 682 -24",
        "M60 -240H156V-184H60zM336 -240H468V-184H336zM556 -196H566L618 -138C606 -132 590 -130 556 -130zM560 -270H596"
        "C606 -270 612 -264 612 -254V-240H560z",
        "M212 -58V-250H280V-58zM268 -150v14M548 -204V-44M642 -130C652 -110 650 -88 642 -72M560 -112h16M20 -122H200M292 -122H540"
        "M20 -108H200M292 -108H540M676 -44h21",
        "M664 -108C678 -103 685 -92 689 -80L671 -88z",
        "M7 -112H17V-72H7z",
        (684, -91),
        (577, -160, -131),
    ),
    "sports": Body(
        447, 110, 345, 33, 18,
        "M20 -20C8 -22 3 -32 3 -48C3 -66 10 -78 26 -86C62 -98 110 -116 150 -124C186 -131 222 -131 248 -124C274 -116 300 -98 322 -84"
        "C356 -80 396 -74 420 -62C436 -54 445 -46 445 -34C445 -24 438 -18 426 -18",
        "M112 -94C130 -106 152 -114 172 -117C198 -120 222 -120 240 -115C260 -109 280 -97 298 -84L206 -88C170 -90 138 -92 112 -94z",
        "M200 -88C196 -66 196 -44 200 -22M300 -82C310 -68 308 -50 298 -36C294 -28 290 -22 286 -20M210 -75h17M24 -84"
        "C54 -84 80 -86 106 -92M152 -32H302M418 -34h26",
        "M398 -66C413 -61 424 -54 429 -45L406 -52z",
        "M6 -70L34 -76L32 -65L4 -58z",
        (423, -53),
        (222, -103, -87),
        rear_engine=True,
    ),
}


def wheel() -> str:
    """A wheel of radius 32 around the origin."""
    spokes = "".join(f'<path d="M-3 -4L-4.5 -19H4.5L3 -4z" transform="rotate({angle})"/>' for angle in range(0, 360, 72))
    return (
        '<circle r="32" class="ty"/>'
        f'<circle r="20.5" class="rf"/><g class="sp">{spokes}<circle r="5"/></g>'
    )


def _rect(x: float, y: float, width: float, height: float, radius: float, kind: str) -> str:
    return f'<rect x="{num(x)}" y="{num(y)}" width="{num(width)}" height="{num(height)}" rx="{num(radius)}" class="{kind}"/>'


def _engine(body: Body, cylinders: int) -> str:
    """Cylinders with moving pistons above the driven axle; the wheel hides the crankcase."""
    pitch, top = 13, -2 * body.wheel - 22
    left = (body.rear if body.rear_engine else body.front) - 33
    out = _rect(left - 5, top - 4, cylinders * pitch + 7, 46, 5, "xb")
    for i in range(cylinders):
        x = left + i * pitch
        out += f'<path class="xl" d="M{x} {top}v28m10 0v-28"/><g class="pi" style="animation-delay:-{num(.09 * (i * 3 % 4), 2)}s">'
        out += f'<path class="xl" d="M{x + 5} {top + 9}v20"/>{_rect(x + .5, top, 9, 9, 1.5, "xs")}</g>'
    return out


def _exhaust(body: Body) -> str:
    y = -body.sill - 5
    if body.rear_engine:
        path = f"M{body.rear - 38} {y - 26}C{body.rear - 56} {y - 26} {body.rear - 50} {y} {body.rear - 66} {y}H14"
        return _cable(path) + _rect(24, y - 7, 34, 14, 6, "xb")
    start = body.front - 44
    path = f"M{body.front - 26} {-2 * body.wheel + 12}C{start + 8} {y - 8} {start + 6} {y} {start - 10} {y}H14"
    return _cable(path) + _rect(body.rear + 82, y - 7, 48, 14, 6, "xb")


def _tank(body: Body) -> str:
    x = body.front - body.wheel - 68 if body.rear_engine else body.rear + body.wheel + 14
    y = -body.sill - 46
    fuel = f"M{x + 3} {y + 11}q13 -5 24 0t24 0v6a6 6 0 0 1 -6 6h-36a6 6 0 0 1 -6 -6z"
    return _rect(x, y, 54, 26, 7, "xb") + f'<path class="xf" d="{fuel}"/>'


def _battery(x: float, y: float, width: float, height: float, cells: int) -> str:
    pitch, out = (width - 6) / cells, _rect(x, y, width, height, 5, "xb")
    for i in range(cells):
        cell = _rect(x + 4 + i * pitch, y + 4, pitch - 2, height - 8, 2, "xs")
        out += f'<g class="ce" style="animation-delay:{num(i * .11 - 3, 2)}s">{cell}</g>'
    return out


def _motor(x: float, y: float, radius: float) -> str:
    """An electric motor with its coils."""
    inner, outer = radius * 0.45, radius * 0.85
    coils = "".join(
        f"M{num(x + inner * np.cos(a))} {num(y + inner * np.sin(a))}L{num(x + outer * np.cos(a))} {num(y + outer * np.sin(a))}"
        for a in np.arange(8) * np.pi / 4
    )
    return f'<circle cx="{num(x)}" cy="{num(y)}" r="{num(radius)}" class="xb"/><path class="xl" d="{coils}"/>'


def _cable(path: str) -> str:
    """A cable or pipe with something flowing through it."""
    return f'<path class="xl" d="{path}"/><path class="fl" d="{path}"/>'


def powertrain(body: Body, drive: str) -> str:
    """What is seen through the body: engine and tank, battery and motor, or both."""
    top = -2 * body.wheel
    behind = body.rear + body.wheel + 14  # first free space behind the rear wheel
    if drive == "bev":
        width = body.front - body.rear - 2 * body.wheel - 28
        y, motor = -body.sill - 24, body.front - 4
        cable = f"M{behind + width - 10} {y}C{behind + width - 6} {y - 34} {motor - 46} {top - 9} {motor - 17} {top - 9}"
        return _battery(behind, y, width, 24, CELLS) + _cable(cable) + _motor(motor, top - 9, 17)
    if drive in ("hybrid", "phev"):
        y, motor = -body.sill - 46, body.front - 54
        cable = f"M{behind + 60} {y + 13}C{behind + 94} {y + 13} {motor - 50} {top - 4} {motor - 14} {top - 4}"
        return _exhaust(body) + _battery(behind, y, 60, 26, 5) + _cable(cable) + _motor(motor, top - 4, 14) + _engine(body, 3)
    if drive == "gas":
        y = -body.sill - 42
        tanks = "".join(
            _rect(x, y, 48, 24, 12, "xb") + _rect(x + 4, y + 4, 40, 16, 8, "xf") + f'<path class="hi" d="M{x + 13} {y + 8}h18"/>'
            for x in (behind, behind + 52)
        )
        pipe = f"M{behind + 100} {y + 12}C{behind + 134} {y + 12} {body.front - 84} {top + 4} {body.front - 38} {top - 2}"
        return _exhaust(body) + tanks + _cable(pipe) + _engine(body, 4)
    return _exhaust(body) + _tank(body) + _engine(body, 4)


def heart(body: Body, drive: str) -> Tuple[Tuple[float, float, float], ...]:
    """Middle and size of the glow behind the parts that drive the car."""
    engine = (body.rear if body.rear_engine else body.front) - 8, -2 * body.wheel - 6, 62
    floor = (body.rear + body.front) / 2, -body.sill - 14, (body.front - body.rear) / 2
    return {"bev": (floor, (body.front - 4, -2 * body.wheel - 8, 44)), "gas": (engine, (body.rear + 98, -body.sill - 30, 76))}.get(
        drive, (engine,) if drive in ("petrol", "diesel") else (engine, (body.rear + 76, -body.sill - 32, 54))
    )


def driver(body: Body) -> str:
    """Head and shoulders behind the front window."""
    x, y, belt = body.driver
    back = f"M{x - 14} {belt}C{x - 14} {y + 13} {x - 8} {y + 11} {x} {y + 11}"
    chest = f"C{x + 8} {y + 11} {x + 13} {y + 13} {x + 13} {belt}z"
    return f'<path d="{back}{chest}"/><circle cx="{x + 1}" cy="{y}" r="8"/>'


def _windows(rows: Tuple[Tuple[float, float, int, float], ...], width: float, height: float) -> str:
    """Lit windows; a row is (x of the first, y, number, pitch)."""
    return '<path class="wi" d="' + "".join(
        f"M{num(x + i * pitch)} {num(y)}h{num(width)}v{num(height)}h{num(-width)}z" for x, y, n, pitch in rows for i in range(n)
    ) + '"/>'


def _rotor(x: float, y: float, blade: str, count: int, kind: str) -> str:
    blades = "".join(f'<path d="{blade}" transform="rotate({num(360 / count * i)})"/>' for i in range(count))
    return f'<g transform="translate({num(x)} {num(y)})"><g class="{kind}">{blades}</g><circle r="4"/></g>'


def _braunschweig() -> str:
    """Cathedral with its two towers and the spire of St. Andrew's church behind it."""
    return (
        '<path class="fa" d="M152 0V-178H188V0zM148 -178L170 -292L192 -178zM188 0V-72H248V0zM188 -72L202 -106H262L248 -72z"/>'
        '<path class="ne" d="M-10 0V-92H132V0zM-10 -92V-140H118L132 -92zM-122 0V-142H-10V0zM-122 -142V-204H-86V-142z'
        "M-46 -142V-204H-10V-142zM-126 -204L-104 -226L-82 -204zM-50 -204L-28 -226L-6 -204z"
        'M-86 -142V-184L-66 -206L-46 -184V-142z"/>'
        '<path class="wi" d="M-73 -150v-22a7 7 0 0 1 14 0v22zM8 -30v-32a6 6 0 0 1 12 0v32zM34 -30v-32a6 6 0 0 1 12 0v32z'
        "M60 -30v-32a6 6 0 0 1 12 0v32zM86 -30v-32a6 6 0 0 1 12 0v32zM112 -30v-32a6 6 0 0 1 12 0v32zM-109 -188v-9h10v9z"
        'M-33 -188v-9h10v9z"/>'
    )


def _wolfsburg() -> str:
    """Power station with its four chimneys and the two glass towers full of cars."""
    chimneys = "".join(f"M{x} -104L{x + 3} -276H{x + 19}L{x + 22} -104z" for x in (-150, -82, -14, 54))
    towers = "".join(f"M{x} 0V-150C{x} -160 {x + 40} -160 {x + 40} -150V0z" for x in (170, 224))
    cars = tuple((x, -140 + 17 * i, 2, 17) for x in (176, 230) for i in range(8))
    return (
        f'<path class="fa" d="{towers}"/>{_windows(cars, 11, 6)}'
        f'<path class="ne" d="M-206 0V-84H-172V-104H98V-84H146V0z{chimneys}"/>'
        + _windows(((-196, -66, 17, 20),), 8, 40)
    )


def _goslar() -> str:
    """The Harz mountains above a church with two different towers."""
    forest = (-250, -70), (-232, -74), (-206, -76), (84, -62), (106, -64), (128, -66), (176, -66)
    firs = "".join(f"M{x} {y}l9 -26l9 26z" for x, y in forest)
    return (
        '<path class="fa" d="M-440 0C-340 -60 -290 -130 -205 -156C-140 -176 -100 -160 -40 -206C5 -240 62 -252 112 -210'
        'C170 -164 236 -152 306 -96C360 -54 400 -22 440 0z"/>'
        '<path class="ne" d="M-440 0C-340 -30 -260 -78 -160 -82C-60 -86 0 -48 80 -66'
        f'C180 -92 260 -70 330 -42C380 -22 410 -8 440 0z{firs}"/>'
        '<path class="fr" d="M-84 0V-104H-62V0zM-88 -104L-73 -152L-58 -104zM-46 0V-104H-24V0z'
        'M-49 -104C-52 -126 -36 -122 -36 -138H-34C-34 -122 -18 -126 -21 -104zM-24 0V-58H46V0zM-24 -58L-12 -84H34L46 -58z"/>'
        + _windows(((-77, -92, 1, 0), (-39, -92, 1, 0), (-14, -40, 5, 12)), 6, 16)
    )


def _salzgitter() -> str:
    """Steelworks: blast furnace with its hoist, hot stoves, chimneys and a gas holder."""
    stoves = "".join(f"M{x} 0V-112a13 13 0 0 1 26 0V0z" for x in (-34, -4, 26))
    return (
        '<path class="fa" d="M96 0L100 -262H114L120 0zM134 0L137 -214H149L154 0zM172 0V-104Q212 -122 252 -104V0z"/>'
        '<path class="ne" d="M-112 0V-58L-122 -96L-108 -156H-76L-62 -96L-72 -58V0zM-102 -156V-196H-82V-156z'
        f'M-110 -196H-74V-204H-110zM-216 0L-100 -186L-92 -180L-200 0z{stoves}M-62 -118H-34V-110H-62z"/>'
        '<path class="gl" d="M-108 0V-40H-76V0z"/>' + _windows(((180, -84, 6, 11), (180, -56, 6, 11)), 5, 8)
    )


def _peine() -> str:
    """Wind turbines above the fields."""
    blade = "M0 -3L-5 -16L-1 -78H1L4 -16z"
    out = '<path class="fa" d="M-240 0V-14C-150 -30 -40 -10 60 -24C130 -34 200 -20 260 -12V0z"/>'
    for x, height, scale in ((-150, 214, 1.0), (-14, 172, 0.8), (142, 250, 1.12)):
        out += f'<path class="ne" d="M{x - 5} 0L{x - 2} {-height}h4L{x + 5} 0z"/>'
        out += f'<g transform="translate({x} {-height}) scale({num(scale, 2)})" class="ne">{_rotor(0, 0, blade, 3, "tu")}</g>'
    return out


def _helmstedt() -> str:
    """The Juleum: a long building with a stair tower."""
    gables = "".join(f"M{x} -92V-116L{x + 17} -140L{x + 34} -116V-92z" for x in (-150, -98, 40, 92))
    return (
        f'<path class="ne" d="M-172 0V-92H142V0zM-178 -92L-152 -154H122L148 -92z"/><path class="fr" d="{gables}M-36 0V-190H4V0z'
        'M-41 -190C-39 -216 -26 -220 -22 -242H-10C-6 -220 7 -216 9 -190zM-18 -242H-14V-272H-18z"/>'
        + _windows(((-160, -72, 6, 20), (-160, -36, 6, 20), (18, -72, 6, 20), (18, -36, 6, 20)), 9, 18)
        + _windows(((-20, -168, 1, 0), (-20, -128, 1, 0), (-20, -88, 1, 0), (-137, -110, 1, 0), (-85, -110, 1, 0), (53, -110, 1, 0),
                    (105, -110, 1, 0)), 8, 14)
    )


def _gifhorn() -> str:
    """A windmill, a second one behind it and a wooden church with domes."""
    sail = "M-2 0V-104H2V0zM2 -24H17V-102H2zM2 -40H17M2 -56H17M2 -72H17M2 -88H17"
    domes = "".join(
        f"M{num(x - .7 * r)} {y}C{num(x - 1.5 * r)} {num(y - r)} {num(x - .5 * r)} {num(y - 1.6 * r)} {x} {num(y - 2.7 * r)}"
        f"C{num(x + .5 * r)} {num(y - 1.6 * r)} {num(x + 1.5 * r)} {num(y - r)} {num(x + .7 * r)} {y}z"
        f"M{x - 1} {num(y - 2.6 * r)}h2v-12h-2z"
        for x, y, r in ((-210, -92, 11), (-172, -132, 16), (-134, -92, 11))
    )
    return (
        '<path class="fa" d="M130 0L146 -92H176L192 0zM144 -92C144 -110 178 -110 178 -92z"/>'
        f'<g class="fa" transform="translate(161 -98) scale(.62)">{_rotor(0, 0, sail, 4, "mi")}</g>'
        '<path class="ne" d="M-228 0V-62H-116V0zM-218 -62V-92H-202V-62zM-142 -62V-92H-126V-62zM-186 -62V-132H-158V-62z"/>'
        f'<path class="go" d="{domes}"/>{_windows(((-212, -46, 5, 20), (-176, -112, 1, 0)), 8, 18)}'
        '<path class="ne" d="M-54 0L-28 -132H24L50 0zM-32 -132C-32 -162 28 -162 28 -132zM-68 -50H64V-43H-68z"/>'
        + _windows(((-7, -112, 1, 0), (-7, -80, 1, 0)), 10, 14)
        + f'<g class="fr">{_rotor(-2, -142, sail, 4, "mi")}</g>'
    )


def _wolfenbuettel() -> str:
    """The castle with its tower, next to half-timbered houses."""
    dormers = "".join(f"M{x} -84V-108L{x + 14} -128L{x + 28} -108V-84z" for x in (48, 104, 160))
    houses = "".join(f"M{x} 0V-{h}L{x + 30} -{h + 36}L{x + 60} -{h}V0z" for x, h in ((-226, 50), (-162, 62), (-98, 50)))
    timber = "".join(
        f"M{x} -{h}H{x + 60}M{x} -{h / 2:.0f}H{x + 60}M{x + 20} 0V-{h}M{x + 40} 0V-{h}"
        f"M{x} -{h}l20 {h / 2:.0f}M{x + 60} -{h}l-20 {h / 2:.0f}"
        for x, h in ((-226, 50), (-162, 62), (-98, 50))
    )
    return (
        f'<path class="fa" d="M24 0V-84H214V0zM22 -84L38 -118H200L216 -84z{dormers}"/><path class="ne" d="M-26 0V-178H26V0z'
        'M-32 -178H32V-188H-32zM-20 -188V-214H20V-188zM-25 -214L0 -264L25 -214zM-1.5 -264h3v-20h-3z"/>'
        f'<path class="ne" d="{houses}"/><path class="ti" d="{timber}"/>'
        + _windows(((38, -66, 9, 19), (38, -34, 9, 19)), 8, 16)
        + _windows(((-5, -160, 1, 0), (-5, -120, 1, 0), (-5, -80, 1, 0), (-5, -208, 1, 0)), 10, 16)
        + _windows(((-202, -42, 1, 0), (-138, -52, 1, 0), (-74, -42, 1, 0)), 10, 11)
    )


LANDMARKS = {
    "03101": _braunschweig,
    "03102": _salzgitter,
    "03103": _wolfsburg,
    "03151": _gifhorn,
    "03153": _goslar,
    "03154": _helmstedt,
    "03157": _peine,
    "03158": _wolfenbuettel,
}
