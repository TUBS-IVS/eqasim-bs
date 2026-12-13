"""Link a local ADAC snapshot to technical catalogue keys, without network I/O."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
import json
import logging
import math
from pathlib import Path
import re

from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.hsn_tsn import _technical_family
from braunschweig.synthesis.vehicles.variant_power import registration_window

logger = logging.getLogger(__name__)
TABLE = "adac_catalogue.json"
# A partial set of trims must not undo previous ambiguity reviews (ADR-0244).
UNRESOLVED = {"0603/CKV", "0603/CWE", "3333/BMT", "1727/AVN", "0005/BSI",
              "8566/CBJ", "8566/BTM", "5013/AOS"}


@dataclass
class References:
    years: dict[tuple[str, str, int], set[int]]
    maxima: dict[tuple[str, str, int, str], list[tuple[int, int, int, str]]]
    blocked: set[tuple[str, str, int, str]]

    def apply_maxima(self, matched, cars):
        """Keep reviewed references unless contradicted, and fill exact, dated gaps."""
        counts = Counter()
        if matched.empty:
            return
        windows = {band: registration_window(band) for band in cars.age_band.unique()}
        kw = matched.peak_power_kw.to_numpy(dtype=float, copy=True)
        urls = matched.source_url.to_numpy(copy=True)
        for i, row in enumerate(cars.itertuples()):
            key = row.hsn, row.tsn, row.engine_power_kw, row.powertrain
            candidates = self.maxima.get(key, [])
            known = math.isfinite(kw[i])
            if key in self.blocked or (candidates and known and kw[i] != candidates[0][2]):
                kw[i], urls[i] = float("nan"), ""
                counts["conflicting"] += 1
            elif known:
                counts["reviewed"] += 1
            else:
                lower, upper = windows[row.age_band]
                for start, end, value, url in candidates:
                    if start <= upper and lower <= end:
                        kw[i], urls[i] = value, url
                        counts["new"] += 1
                        break
                else:
                    counts["no_age_overlap" if candidates else "absent"] += 1
        matched["peak_power_kw"], matched["source_url"] = kw, urls
        logger.info("[fleet_adac] exact electrified=%d peak sources=%s", len(cars), dict(counts))


def match_pages(pages, catalogue, year, periods=None):
    """Match by full code, rating, drive, brand, family and available displacement."""
    fields = ["hsn", "tsn", "power_kw", "brand", "model", "fuel", "displacement_ccm"]
    models = catalogue[fields].drop_duplicates()
    models = models.loc[~models.duplicated(fields[:3], keep=False)]
    indexed = {(r.hsn, r.tsn, r.power_kw): r for r in models.itertuples()}
    years = defaultdict(set)
    maxima = defaultdict(list)
    observed = {}
    blocked = set()
    counts = Counter()
    for page in pages:
        if "links" in page or "skip" in page:
            counts[page.get("skip", "generation")] += 1
            continue
        start = date.fromisoformat(page["start"] + "-01")
        accessed = date.fromisoformat(page["accessed"])
        end = date.fromisoformat(page["end"] + "-01") if page["end"] else accessed
        rating, peak = page["rated"], page["maximum"]
        if (start > end or not page["keys"] or type(rating) is not int or rating < 1
                or (peak is not None and (type(peak) is not int or peak < rating))
                or not re.fullmatch(r"https://www\.adac\.de/rund-ums-fahrzeug/autokatalog/"
                                    r"marken-modelle/[\w-]+/[\w-]+/[\w-]+/\d+/", page["url"])
                or not re.fullmatch(r"[a-f0-9]{64}", page["sha256"])):
            raise ValueError(f"Invalid ADAC record at {page['url']}")
        for code in page["keys"]:
            if not re.fullmatch(r"\d{4}/[A-Z0-9]{3}", code):
                raise ValueError(f"Invalid ADAC key {code}")
            key = (*code.split("/"), rating)
            row = indexed.get(key)
            if row is None:
                counts["key_or_rating"] += 1
                continue
            drive = FUEL_STRING_TO_POWERTRAIN.get(row.fuel)
            full = (*key, drive)
            electrified = drive in ("bev", "phev", "hybrid")
            # A later facelift can reveal a split even if its displacement
            # disqualifies that page as positive evidence for the older car.
            if electrified and peak and drive == page["drive"]:
                if code in UNRESOLVED or observed.setdefault(full, peak) != peak:
                    blocked.add(full)
            # The matcher expects a brand-prefixed string. ADAC gives two separate cells.
            model = f"{page['brand']} {page['model']}"
            if (drive != page["drive"] or row.brand.casefold() != page["brand"].casefold()
                    or _technical_family(row.brand, row.model) != _technical_family(row.brand, model)
                    or (row.displacement_ccm and page["ccm"] and row.displacement_ccm != page["ccm"])):
                counts["technical_mismatch"] += 1
                continue
            # One ADAC listing can name successive type codes. Do not assign
            # its earliest years to a key before that key was allocated.
            period = periods.get(key) if periods else None
            first = max(start.year, period.start) if period and period.source == "assignment" else start.year
            last = min(year, end.year)
            counts["dated" if first <= last else "outside"] += 1
            if first <= last:
                years[key].update(range(first, last + 1))
            if electrified and peak and first <= last:
                maxima[full].append((first, last, peak, page["url"]))
    for key in blocked:
        maxima.pop(key, None)
    supported = {k: sorted(rows) for k, rows in maxima.items()}
    logger.info("[fleet_adac] keys=%d unambiguous_maxima=%d blocked=%d pages and joins=%s",
                len(years), len(supported), len(blocked), dict(counts))
    return References(dict(years), supported, blocked)


def read(path: Path, catalogue, periods):
    from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR

    data = json.loads(path.read_text(encoding="utf-8"))
    if data["schema"] != 1 or data["year"] != REGISTER_YEAR:
        raise ValueError(f"{path}: incompatible ADAC snapshot")
    refs = match_pages(data["pages"], catalogue, REGISTER_YEAR, periods)
    if not refs.years:
        raise ValueError(f"{path}: no matched ADAC dates")
    return refs
