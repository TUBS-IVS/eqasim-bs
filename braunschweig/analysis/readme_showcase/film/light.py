"""Light pass: windows lit by the people inside, streets, vehicles, bloom and tone mapping. All light values are linear RGB."""

from __future__ import annotations

import math

import numba as nb
import numpy as np
from scipy.ndimage import gaussian_filter

from braunschweig.analysis.readme_showcase import svgkit as kit

WINDOW_PITCH_M, STOREY_M = 2.5, 3.1
HAZE_FROM_M, HAZE_LENGTH_M = 2200.0, 2600.0


def linear(colour: str) -> np.ndarray:
    return np.array([(int(colour[i : i + 2], 16) / 255) ** 2.2 for i in (1, 3, 5)], np.float32)


PALETTE = np.stack([linear(c) for c in (kit.HOME, kit.WORK, kit.EDUCATION, kit.OUT)])


@nb.njit(cache=False, inline="always")
def _random(a, b, c):
    """Reproducible pseudo-random number in [0, 1) from three integers."""
    h = (a * 73856093) ^ (b * 19349663) ^ (c * 83492791)
    h = (h ^ (h >> 13)) * 1274126177 & 0x7FFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFFF) / 1048576.0


@nb.njit(cache=False, parallel=True)
def _unlit(kind, building, u, v, normal, depth, wx, wy, road, axis, height_m, base, window, rank):
    height, width = kind.shape
    for y in nb.prange(height):
        for x in range(width):
            k, b = kind[y, x], building[y, x]
            clear = math.exp(-max(0.0, depth[y, x] - HAZE_FROM_M) / HAZE_LENGTH_M)
            red = green = blue = 0.0
            if k == 1:
                q = road[y, x]
                red, green, blue = 0.0042 + 0.013 * q, 0.0062 + 0.019 * q, 0.0130 + 0.036 * q
            elif k == 3:
                ca, sa = math.cos(axis[b, 0]), math.sin(axis[b, 0])
                side = 1.0 if (wx[y, x] - axis[b, 1]) * -sa + (wy[y, x] - axis[b, 2]) * ca > 0 else -1.0
                shade = (0.72 + 0.34 * axis[b, 3] * side * (ca * 0.35 + sa * -0.9)) * (0.85 + 0.3 * _random(b, 7, 3))
                red, green, blue = 0.0105 * shade, 0.0150 * shade, 0.0290 * shade
            elif k == 2:
                shade = 0.35 + 0.35 * max(0.0, math.cos(normal[y, x] - 3.9))
                red, green, blue = 0.0100 * shade, 0.0142 * shade, 0.0270 * shade
                cu, cv = u[y, x] / WINDOW_PITCH_M, (v[y, x] - 0.4) / STOREY_M
                iu, iv = int(math.floor(cu)), int(math.floor(cv))
                if 0.16 < cu - iu < 0.84 and 0.22 < cv - iv < 0.80 and v[y, x] < height_m[b] - 0.6 and iv >= 0:
                    window[y, x] = clear
                    rank[y, x] = _random(b, iu, iv)
            haze = 1.0 - clear
            base[y, x, 0] = red * clear + 0.0062 * haze
            base[y, x, 1] = green * clear + 0.0095 * haze
            base[y, x, 2] = blue * clear + 0.0215 * haze


def unlit(geometry: dict, city) -> dict:
    """The dark city, the window pixels and a fixed random rank per window that decides in which order windows light up."""
    shape = geometry["kind"].shape
    out = {"base": np.zeros((*shape, 3), np.float32), "window": np.zeros(shape, np.float32), "rank": np.zeros(shape, np.float32)}
    g = geometry
    _unlit(
        g["kind"],
        g["building"],
        g["u"],
        g["v"],
        g["normal"],
        g["depth"],
        g["wx"],
        g["wy"],
        g["road"],
        city.axis,
        city.height_m,
        out["base"],
        out["window"],
        out["rank"],
    )
    return out


@nb.njit(cache=False, parallel=True)
def shade(kind, building, depth, window, rank, base, windows_lit, roof_glow, palette, out):
    """Colour of every pixel.

    ``windows_lit[b, k]`` is the share of lit windows of building b up to and including group k, ``roof_glow[b, k]`` the light
    of group k on its roof.
    """
    height, width = kind.shape
    for y in nb.prange(height):
        for x in range(width):
            red, green, blue = base[y, x, 0], base[y, x, 1], base[y, x, 2]
            b = building[y, x]
            if b >= 0:
                if window[y, x] > 0:
                    q, low = rank[y, x], 0.0
                    for k in range(4):
                        high = windows_lit[b, k]
                        # windows switch over a small range of ranks, so they fade instead of flicker
                        share = min(1.0, max(0.0, (high - q) / 0.02)) - min(1.0, max(0.0, (low - q) / 0.02))
                        if share > 0:
                            light = 1.25 * share * window[y, x]
                            red += light * palette[k, 0]
                            green += light * palette[k, 1]
                            blue += light * palette[k, 2]
                        low = high
                if kind[y, x] == 3:
                    clear = math.exp(-max(0.0, depth[y, x] - HAZE_FROM_M) / HAZE_LENGTH_M)
                    for k in range(4):
                        light = clear * roof_glow[b, k]
                        red += light * palette[k, 0]
                        green += light * palette[k, 1]
                        blue += light * palette[k, 2]
            out[y, x, 0] = red
            out[y, x, 1] = green
            out[y, x, 2] = blue


def downsample(image: np.ndarray, factor: int) -> np.ndarray:
    height, width = image.shape[0] // factor, image.shape[1] // factor
    return image[: height * factor, : width * factor].reshape(height, factor, width, factor, -1).mean((1, 3), dtype=np.float32)


@nb.njit(cache=False)
def add_lights(image, sx, sy, colour, size):
    """Add one soft round spot per vehicle light."""
    height, width = image.shape[0], image.shape[1]
    for i in range(len(sx)):
        s = size[i]
        reach = int(s * 2.2) + 1
        cx, cy = sx[i], sy[i]
        for y in range(max(0, int(cy) - reach), min(height - 1, int(cy) + reach) + 1):
            for x in range(max(0, int(cx) - reach), min(width - 1, int(cx) + reach) + 1):
                d = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) / (s * s)
                if d < 6:
                    w = math.exp(-d)
                    image[y, x, 0] += w * colour[i, 0]
                    image[y, x, 1] += w * colour[i, 1]
                    image[y, x, 2] += w * colour[i, 2]


def develop(image: np.ndarray, exposure: float = 1.9) -> np.ndarray:
    """Bloom around bright pixels, a filmic curve and sRGB; returns 8-bit RGB."""
    glow, source = np.zeros_like(image), np.maximum(image - 0.03, 0)
    for sigma, weight in ((1.6, 0.42), (5.0, 0.34), (17.0, 0.42)):
        for channel in range(3):
            glow[..., channel] += weight * gaussian_filter(source[..., channel], sigma, mode="nearest", truncate=3.0)
    x = (image + glow) * exposure
    x = x * (2.51 * x + 0.03) / (x * (2.43 * x + 0.59) + 0.14)
    return (255 * np.clip(x, 0, 1) ** (1 / 2.2) + 0.5).astype(np.uint8)
