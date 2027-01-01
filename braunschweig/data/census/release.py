"""Identity of a released package of annual targets: digests of its files and the tag that its paths carry."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def bundle_id(release):
    """Bind the stage paths and batch work directory to all input digests."""
    encoded = json.dumps(release, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:12]


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()
