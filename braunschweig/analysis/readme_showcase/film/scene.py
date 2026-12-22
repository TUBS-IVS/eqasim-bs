"""Rasteriser of the city scene: geometry buffers are computed once per camera, light is added per frame.

All coordinates are metres in EPSG:25832; the ground is the plane z = 0. Buildings are footprints extruded to one height,
with flat tops: the roof type only changes how a roof is shaded.
"""

from __future__ import annotations

import math

import numba as nb
import numpy as np

SKY, GROUND, WALL, ROOF = 0, 1, 2, 3
MAXIMUM_CROSSINGS = 256  # of one image row with the outline of one roof


class Camera:
    """Pinhole camera looking at ``target`` from ``distance`` metres; azimuth 0 looks north."""

    def __init__(self, target, distance: float, elevation_deg: float, azimuth_deg: float, fov_deg: float, width: int, height: int):
        elevation, azimuth = math.radians(elevation_deg), math.radians(azimuth_deg)
        self.forward = np.array(
            [math.sin(azimuth) * math.cos(elevation), math.cos(azimuth) * math.cos(elevation), -math.sin(elevation)]
        )
        self.position = np.asarray(target, float) - self.forward * distance
        self.right = np.array([math.cos(azimuth), -math.sin(azimuth), 0.0])
        self.up = np.cross(self.right, self.forward)
        self.focal = width / 2 / math.tan(math.radians(fov_deg) / 2)
        self.width, self.height = width, height

    def pack(self) -> np.ndarray:
        """Flat form for the compiled functions."""
        return np.concatenate(
            [self.position, self.forward, self.right, self.up, [self.focal, self.width / 2, self.height / 2]]
        ).astype(np.float64)

    def project(self, points: np.ndarray):
        """Screen x, y and depth of points [n, 3]."""
        d = points - self.position
        depth = d @ self.forward
        return self.width / 2 + self.focal * (d @ self.right) / depth, self.height / 2 - self.focal * (d @ self.up) / depth, depth


@nb.njit(cache=False, inline="always")
def _project(c, x, y, z):
    dx, dy, dz = x - c[0], y - c[1], z - c[2]
    depth = max(dx * c[3] + dy * c[4] + dz * c[5], 1.0)
    return (
        c[13] + c[12] * (dx * c[6] + dy * c[7] + dz * c[8]) / depth,
        c[14] - c[12] * (dx * c[9] + dy * c[10] + dz * c[11]) / depth,
        depth,
    )


@nb.njit(cache=False, inline="always")
def _ray(c, sx, sy):
    a, b = (sx + 0.5 - c[13]) / c[12], (c[14] - sy - 0.5) / c[12]
    return c[3] + a * c[6] + b * c[9], c[4] + a * c[7] + b * c[10], c[5] + a * c[8] + b * c[11]


@nb.njit(cache=False, parallel=True)
def _ground(c, depth, kind, wx, wy):
    height, width = depth.shape
    for sy in nb.prange(height):
        for sx in range(width):
            dx, dy, dz = _ray(c, sx, sy)
            if dz < -1e-4:
                t = -c[2] / dz
                depth[sy, sx] = t
                kind[sy, sx] = GROUND
                wx[sy, sx] = c[0] + t * dx
                wy[sy, sx] = c[1] + t * dy
            else:
                depth[sy, sx] = 1e9
                kind[sy, sx] = SKY


@nb.njit(cache=False)
def _buildings(c, xy, start, building_height, depth, kind, building, u, v, normal, wx, wy):
    """Walls as ray-plane intersections, roofs as scan-filled polygons; the depth buffer decides what is visible."""
    height, width = depth.shape
    cross = np.zeros(MAXIMUM_CROSSINGS)
    for b in range(len(start) - 1):
        s, e = start[b], start[b + 1]
        h = building_height[b]
        px, py, near = _project(c, xy[s, 0], xy[s, 1], 0.0)
        if near <= 60 or px < -400 or px > width + 400 or py < -400 or py > height + 600:
            continue
        area = 0.0
        for i in range(s, e):
            j = i + 1 if i + 1 < e else s
            area += xy[i, 0] * xy[j, 1] - xy[j, 0] * xy[i, 1]
        sign = 1.0 if area > 0 else -1.0
        run = 0.0  # metres along the outline: window columns continue round corners
        for i in range(s, e):
            j = i + 1 if i + 1 < e else s
            ax, ay, bx, by = xy[i, 0], xy[i, 1], xy[j, 0], xy[j, 1]
            ex, ey = bx - ax, by - ay
            length = math.sqrt(ex * ex + ey * ey)
            if length < 0.2:
                continue
            nx, ny = sign * ey / length, -sign * ex / length
            if nx * (c[0] - ax) + ny * (c[1] - ay) > 0:  # the wall faces the camera
                x0, y0, _ = _project(c, ax, ay, 0.0)
                x1, y1, _ = _project(c, bx, by, 0.0)
                x2, y2, _ = _project(c, ax, ay, h)
                x3, y3, _ = _project(c, bx, by, h)
                low_x, high_x = max(0, int(min(x0, x1, x2, x3))), min(width - 1, int(max(x0, x1, x2, x3)) + 1)
                low_y, high_y = max(0, int(min(y0, y1, y2, y3))), min(height - 1, int(max(y0, y1, y2, y3)) + 1)
                plane = nx * (ax - c[0]) + ny * (ay - c[1])
                for sy in range(low_y, high_y + 1):
                    for sx in range(low_x, high_x + 1):
                        dx, dy, dz = _ray(c, sx, sy)
                        towards = nx * dx + ny * dy
                        if towards >= -1e-9:
                            continue
                        t = plane / towards
                        if t >= depth[sy, sx]:
                            continue
                        z = c[2] + t * dz
                        along = ((c[0] + t * dx - ax) * ex + (c[1] + t * dy - ay) * ey) / length
                        if z < 0 or z > h or along < 0 or along > length:
                            continue
                        depth[sy, sx] = t
                        kind[sy, sx] = WALL
                        building[sy, sx] = b
                        u[sy, sx] = run + along
                        v[sy, sx] = z
                        normal[sy, sx] = math.atan2(ny, nx)
                        wx[sy, sx] = c[0] + t * dx
                        wy[sy, sx] = c[1] + t * dy
            run += length
        low, high = 1e9, -1e9
        for i in range(s, e):
            _, qy, _ = _project(c, xy[i, 0], xy[i, 1], h)
            low, high = min(low, qy), max(high, qy)
        for sy in range(max(0, int(low)), min(height - 1, int(high) + 1) + 1):
            n = 0
            for i in range(s, e):
                j = i + 1 if i + 1 < e else s
                x0, y0, _ = _project(c, xy[i, 0], xy[i, 1], h)
                x1, y1, _ = _project(c, xy[j, 0], xy[j, 1], h)
                centre = sy + 0.5
                if (y0 <= centre) != (y1 <= centre) and n < MAXIMUM_CROSSINGS:
                    cross[n] = x0 + (centre - y0) * (x1 - x0) / (y1 - y0)
                    n += 1
            edges = np.sort(cross[:n])
            for k in range(0, n - 1, 2):
                for sx in range(max(0, int(math.ceil(edges[k] - 0.5))), min(width - 1, int(math.floor(edges[k + 1] - 0.5))) + 1):
                    dx, dy, dz = _ray(c, sx, sy)
                    if dz >= -1e-6:
                        continue
                    t = (h - c[2]) / dz
                    if t <= 0 or t >= depth[sy, sx]:
                        continue
                    depth[sy, sx] = t
                    kind[sy, sx] = ROOF
                    building[sy, sx] = b
                    wx[sy, sx] = c[0] + t * dx
                    wy[sy, sx] = c[1] + t * dy
                    u[sy, sx] = 0
                    v[sy, sx] = h


@nb.njit(cache=False)
def _roads(c, segments, half_width, weight, kind, wx, wy, road):
    """Brightness of the street surface on ground pixels, highest in the middle of the road."""
    height, width = kind.shape
    for i in range(len(segments)):
        ax, ay = segments[i, 0], segments[i, 1]
        ex, ey = segments[i, 2] - ax, segments[i, 3] - ay
        half = half_width[i]
        length = math.sqrt(ex * ex + ey * ey)
        if length < 0.1:
            continue
        ex /= length
        ey /= length
        low_x, high_x, low_y, high_y = 1e9, -1e9, 1e9, -1e9
        for k in range(4):
            forward = length if k & 1 else 0.0
            side = half if k & 2 else -half
            sx, sy, _ = _project(c, ax + forward * ex - side * ey, ay + forward * ey + side * ex, 0.0)
            low_x, high_x, low_y, high_y = min(low_x, sx), max(high_x, sx), min(low_y, sy), max(high_y, sy)
        if high_x < 0 or low_x > width or high_y < 0 or low_y > height:
            continue
        for sy in range(max(0, int(low_y) - 1), min(height - 1, int(high_y) + 1) + 1):
            for sx in range(max(0, int(low_x) - 1), min(width - 1, int(high_x) + 1) + 1):
                if kind[sy, sx] != GROUND:
                    continue
                rx, ry = wx[sy, sx] - ax, wy[sy, sx] - ay
                along = min(max(rx * ex + ry * ey, 0.0), length)
                q = math.hypot(rx - along * ex, ry - along * ey) / half
                if q < 1:
                    road[sy, sx] = max(road[sy, sx], weight[i] * (1 - 0.5 * q))


def buffers(camera: Camera, city, segments: np.ndarray, half_width: np.ndarray, weight: np.ndarray) -> dict:
    """Depth, surface kind, building index, wall coordinates and street brightness for every pixel of the camera."""
    shape = (camera.height, camera.width)
    out = {
        "depth": np.zeros(shape),
        "kind": np.zeros(shape, np.uint8),
        "building": np.full(shape, -1, np.int32),
        "u": np.zeros(shape, np.float32),
        "v": np.zeros(shape, np.float32),
        "normal": np.zeros(shape, np.float32),
        "wx": np.zeros(shape),
        "wy": np.zeros(shape),
        "road": np.zeros(shape, np.float32),
    }
    c = camera.pack()
    _ground(c, out["depth"], out["kind"], out["wx"], out["wy"])
    _buildings(
        c,
        city.xy,
        city.start,
        city.height_m,
        out["depth"],
        out["kind"],
        out["building"],
        out["u"],
        out["v"],
        out["normal"],
        out["wx"],
        out["wy"],
    )
    _roads(c, segments, half_width, weight, out["kind"], out["wx"], out["wy"], out["road"])
    return out
