"""Rendered frames to the files the README shows: an endless AVIF animation and a WebP still."""

from __future__ import annotations

import glob
import os
from typing import Dict

from PIL import Image

from braunschweig.analysis.readme_showcase.film.compose import FRAMES, FRAMES_PER_SECOND, STILL_FRAME

QUALITY, SPEED = 60, 4  # 60 is the lowest quality that keeps single windows sharp
STILL_QUALITY = 82


def encode(directory: str, output: str, name: str) -> Dict[str, int]:
    """Write ``<name>.avif`` and ``<name>.webp`` (07:45) and return their sizes in bytes."""
    paths = sorted(glob.glob(os.path.join(directory, "*.png")))
    if len(paths) != FRAMES:
        raise ValueError(f"Expected {FRAMES} frames in {directory}, found {len(paths)}")
    frames = []
    for path in paths:  # the encoder needs them all: about 2 GB for the wide film
        with Image.open(path) as image:
            frames.append(image.convert("RGB"))
    film, still = (os.path.join(output, name + ending) for ending in (".avif", ".webp"))
    frames[0].save(
        film,
        save_all=True,
        append_images=frames[1:],
        duration=1000 // FRAMES_PER_SECOND,
        quality=QUALITY,
        speed=SPEED,
        subsampling="4:2:0",
    )
    frames[STILL_FRAME].save(still, quality=STILL_QUALITY, method=6)
    return {os.path.basename(path): os.path.getsize(path) for path in (film, still)}
