"""Frames of the city film: lit city, vehicle lights and the strip with clock and counters."""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from braunschweig.analysis.readme_showcase import svgkit as kit
from braunschweig.analysis.readme_showcase.film import city as town
from braunschweig.analysis.readme_showcase.film import light, scene, traffic

FRAMES_PER_SECOND, SECONDS = 20, 24
FRAMES = FRAMES_PER_SECOND * SECONDS
DAY_START_S = 3 * 3600
SECONDS_PER_FRAME = 86400 / FRAMES  # simulated time between two frames
STILL_FRAME = round((7.75 * 3600 - DAY_START_S) / SECONDS_PER_FRAME)  # 07:45, shown when motion is switched off
SUPERSAMPLING = 2

# A light is visible for up to LIFE frames and drives DRIVEN_S seconds per frame, while the clock runs SECONDS_PER_FRAME: at the
# speed of the clock a car would cross the picture within one frame. The number of lights follows the clock, their speed does
# not. A light fades in and out over FADE frames each and counts as long as it has at least half of its strength.
LIFE, FADE, DRIVEN_S, TRAIL = 50, 9, 0.75, 6
HALF_FADE = FADE // 2
HEADLIGHT, TAILLIGHT = np.array([1.0, 0.86, 0.62]), np.array([1.0, 0.085, 0.05])
COUNTER_EVERY = 5  # frames between two updates of the counters
LABELS = (
    ("At home", kit.HOME),
    ("At work", kit.WORK),
    ("In education", kit.EDUCATION),
    ("Other activity", kit.OUT),
    ("Vehicles", kit.DRIVING),
)


@dataclass(frozen=True)
class View:
    """Picture size in pixels and camera; ``figure_width`` selects the strip layout, which is scaled to the picture."""

    figure_width: int
    width: int
    height: int
    target: Tuple[float, float, float]
    distance_m: float
    elevation_deg: float
    azimuth_deg: float
    fov_deg: float

    def camera(self, factor: int = 1) -> scene.Camera:
        return scene.Camera(
            self.target,
            self.distance_m,
            self.elevation_deg,
            self.azimuth_deg,
            self.fov_deg,
            self.width * factor,
            self.height * factor,
        )

    @property
    def scale(self) -> float:
        return self.width / self.figure_width

    @property
    def strip_height(self) -> int:
        return round(kit.strip_layout(self.figure_width, len(LABELS))[0] * self.scale)


VIEWS: Dict[str, View] = {
    "wide": View(kit.WIDE, 1600, 750, (604060, 5791190, 0), 2900, 25.5, 0, 33),
    "phone": View(kit.PHONE, 720, 720, (603960, 5791330, 0), 2900, 28.0, 0, 18.5),
}


def time_of(frame: int) -> float:
    """Seconds of the simulated day; the last frame is followed by the first one."""
    return DAY_START_S + (frame % FRAMES) * SECONDS_PER_FRAME


def _light_time(start: np.ndarray, frame: float) -> np.ndarray:
    """Second of the day until which a light has followed its vehicle: it starts at the time of the clock and drives slower."""
    return DAY_START_S + start * SECONDS_PER_FRAME + (frame - start) * DRIVEN_S


def _seen(moves: traffic.Trajectories, record: np.ndarray, time: np.ndarray, camera: scene.Camera):
    """Place and direction of vehicles, screen x, y and depth, and whether they are in the picture, hidden by a building or not."""
    place, _ = traffic.positions(moves, record, time)
    x, y, depth = camera.project(np.c_[place[:, :2], np.ones(len(place))])
    inside = (depth > 0) & (x > 0) & (x < camera.width - 1) & (y > 0) & (y < camera.height - 1)
    return place, x, y, depth, inside


def light_schedule(moves: traffic.Trajectories, camera: scene.Camera, seed: int = 7):
    """First frame, end frame and vehicle record of each light, and the number of vehicles driving in the picture per frame.

    From its first to its end frame a light counts. In every frame as many lights count as vehicles drive, in the picture as
    well as in the rest of the box. A light starts at a vehicle that drives in this frame. It ends with its lifetime, or earlier
    if its vehicle parks or leaves the box, or if there are more lights than vehicles.
    """
    random, ages = np.random.default_rng(seed), np.arange(LIFE - 2 * HALF_FADE)
    first, end, record = (np.zeros(0, np.int64) for _ in range(3))
    driving = np.zeros(FRAMES, int)
    for f in range(FRAMES):
        vehicles, lit = traffic.driving(moves, time_of(f)), np.nonzero(end > f)[0]
        vehicle_inside = _seen(moves, vehicles, np.full(len(vehicles), time_of(f)), camera)[-1]
        light_inside = _seen(moves, record[lit], _light_time(first[lit], f), camera)[-1]
        driving[f] = vehicle_inside.sum()
        for inside in (True, False):
            candidates, old = vehicles[vehicle_inside == inside], lit[light_inside == inside]
            missing = len(candidates) - len(old)
            if missing < 0:
                end[old[np.argsort(end[old], kind="stable")[:-missing]]] = f  # those that would end next
            elif missing > 0:
                new = random.choice(candidates, missing, replace=False)
                _, drives = traffic.positions(moves, np.repeat(new, len(ages)), np.tile(time_of(f) + ages * DRIVEN_S, missing))
                life = drives.reshape(missing, len(ages)).sum(1)
                if f == 0:  # lights of all ages, since they would otherwise all end in the same frame
                    life = np.minimum(life, random.integers(1, len(ages) + 1, missing))
                first, end, record = np.r_[first, np.full(missing, f)], np.r_[end, f + life], np.r_[record, new]
    return first, end, record, driving


def vehicle_lights(moves: traffic.Trajectories, view: View) -> Tuple[List[np.ndarray], np.ndarray]:
    """Lights per frame (x, y, depth, size, red, green, blue) and the number of vehicles driving in the picture."""
    camera, frames = view.camera(), []
    first, end, vehicle, driving = light_schedule(moves, camera)
    for f in range(FRAMES):
        lit = np.nonzero((first - HALF_FADE <= f) & (f < end + HALF_FADE))[0]
        record, rows = vehicle[lit], []
        fade = np.minimum(1.0, np.minimum(f - first[lit] + HALF_FADE + 1, end[lit] + HALF_FADE - f) / FADE)
        for k in range(TRAIL):
            place, x, y, depth, inside = _seen(moves, record, _light_time(first[lit], f - 0.36 * k), camera)
            sight = place[:, :2] - camera.position[:2]
            towards = -(place[:, 2:] * sight).sum(1) / np.hypot(*sight.T)
            strength = np.abs(towards)[:, None]
            colour = np.where(towards[:, None] > 0, HEADLIGHT * (0.30 + 0.75 * strength), TAILLIGHT * (0.34 + 0.55 * strength))
            colour = colour * (fade * 0.62**k * np.where(moves.truck[record], 1.35, 1.0))[:, None]
            size = np.clip(3200 / depth, 0.75, 1.75)
            rows.append(np.c_[x, y, depth, size, colour][inside])
        frames.append(np.concatenate(rows).astype(np.float32))
    return frames, driving


class Strip:
    """Clock and counters with the same measures as the strip of the SVG figures."""

    def __init__(self, view: View):
        s = view.scale
        font = lambda weight, size: ImageFont.truetype(os.path.join(kit.FONT_DIRECTORY, f"Barlow-{weight}.ttf"), round(size * s))
        self.view, self.scale = view, s
        self.clock, self.number, self.label = font(300, 92), font(400, 40), font(400, 25)

    def _fixed(self, draw, x: float, y: float, content: str, font, cell: float, narrow: float) -> None:
        for char in content:
            width = narrow if char in ":," else cell
            draw.text((round((x + width / 2) * self.scale), round(y * self.scale)), char, font=font, fill=kit.TEXT, anchor="ms")
            x += width

    def draw(self, frame: int, counts: List[int]) -> np.ndarray:
        view, s = self.view, self.scale
        image = Image.new("RGB", (view.width, view.strip_height), kit.PANEL)
        draw = ImageDraw.Draw(image)
        _, clock, corners = kit.strip_layout(view.figure_width, len(LABELS))
        draw.rectangle([0, 0, view.width, 3], fill=kit.LINE)
        draw.rectangle([0, 0, round(view.width * (frame + 1) / FRAMES), 3], fill=kit.TEXT)
        minutes = int(time_of(frame) // 900) * 15 % 1440
        self._fixed(draw, *clock, f"{minutes // 60:02d}:{minutes % 60:02d}", self.clock, 48, 27)
        for (name, colour), (x, y), count in zip(LABELS, corners, counts):
            draw.rounded_rectangle([round(x * s), round(y * s), round((x + 8) * s), round((y + 68) * s)], round(4 * s), fill=colour)
            self._fixed(draw, x + 22, y + 31, f"{count:,}", self.number, 22, 11)
            draw.text((round((x + 23) * s), round((y + 65) * s)), name, font=self.label, fill=kit.MUTED, anchor="ls")
        return np.asarray(image)


class Renderer:
    """Renders single frames; geometry and unlit city are computed once."""

    def __init__(self, city_path: str, region_path: str, view: View, lights: List[np.ndarray], driving: np.ndarray):
        self.city, self.view, self.lights, self.driving = town.load(city_path), view, lights, driving
        with np.load(region_path) as region:
            segments, half_width, weight = town.streets(region)
        s = SUPERSAMPLING
        self.geometry = scene.buffers(view.camera(s), self.city, segments, half_width, weight)
        self.geometry.update(light.unlit(self.geometry, self.city))
        self.depth, self.kind = (self.geometry[k][s // 2 :: s, s // 2 :: s] for k in ("depth", "kind"))
        building = self.geometry["building"]
        self.buildings_in_view = np.unique(building[building >= 0])
        self.strip = Strip(view)
        self.canvas = np.zeros((*building.shape, 3), np.float32)

    def counts(self, frame: int) -> List[int]:
        """People in the visible buildings per group and vehicles driving in the picture, rounded to ten."""
        frame -= frame % COUNTER_EVERY
        time_bin = min(int(time_of(frame) / town.STEP_S), town.BINS - 1)
        people = self.city.people[:, self.buildings_in_view, time_bin].sum(1)
        return [int(round(float(n), -1)) for n in (*people, self.driving[frame])]

    def frame(self, frame: int) -> np.ndarray:
        windows, roofs = town.people_light(self.city, time_of(frame))
        g = self.geometry
        light.shade(
            g["kind"], g["building"], g["depth"], g["window"], g["rank"], g["base"], windows, roofs, light.PALETTE, self.canvas
        )
        picture = light.downsample(self.canvas, SUPERSAMPLING)
        spots = self.lights[frame]
        column, row = spots[:, 0].astype(int), spots[:, 1].astype(int)
        spots = spots[
            (self.kind[row, column] == scene.GROUND) | (spots[:, 2] < self.depth[row, column] + 3)
        ]  # not behind a building
        light.add_lights(picture, spots[:, 0], spots[:, 1], spots[:, 4:7] * 1.15, spots[:, 3])
        return np.concatenate([light.develop(picture), self.strip.draw(frame, self.counts(frame))])


_worker: Dict[str, Renderer] = {}  # one renderer per worker process


def _start_worker(threads: int, *arguments) -> None:
    import numba

    numba.set_num_threads(threads)
    _worker["renderer"] = Renderer(*arguments)


def _render_to(job: Tuple[int, str]) -> List[int]:
    frame, path = job
    Image.fromarray(_worker["renderer"].frame(frame)).save(path, compress_level=1)
    return _worker["renderer"].counts(frame)


def render(
    city_path: str,
    region_path: str,
    moves: traffic.Trajectories,
    view: View,
    directory: str,
    frames=None,
    workers: int = 6,
    threads_per_worker: int = 3,
) -> List[List[int]]:
    """Write ``directory/<frame>.png`` for the given frames (default: all) and return the counters of these frames."""
    frames = list(range(FRAMES)) if frames is None else list(frames)
    lights, driving = vehicle_lights(moves, view)
    os.makedirs(directory, exist_ok=True)
    jobs = [(f, os.path.join(directory, f"{f:04d}.png")) for f in frames]
    with ProcessPoolExecutor(
        min(workers, len(frames)),
        initializer=_start_worker,
        initargs=(threads_per_worker, city_path, region_path, view, lights, driving),
    ) as pool:
        return list(pool.map(_render_to, jobs, chunksize=4))
