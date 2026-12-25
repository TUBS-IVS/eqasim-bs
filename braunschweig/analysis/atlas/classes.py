"""Fixed round class breaks and the histogram legend of a choropleth.

A value is classed after rounding to its display decimals, so the number a reader sees and the
class it is drawn in always agree. Classes are half-open ``[b_i, b_i+1)``; the first and last are
open ended (``< b_0`` and ``>= b_n``). The legend is a small histogram of all classed
municipalities. Its bins are whole multiples of the bin width and every break must be such a
multiple (``breaks_aligned``; ``views.validate`` refuses a setting that is not), so no bin straddles a
break and a bin's colour is the class of every value in it. Bins are counted in integer steps
(``bin index = floor(value / width)`` with a small tolerance), never by accumulating float edges, so
the largest value always lands in a bin. ``histogram_bin = null`` makes one bin per class for skewed
indicators.
"""
from __future__ import annotations

import math

#: Tolerance (in bin widths) for float noise when a value or break sits exactly on a bin edge.
_EDGE_TOLERANCE = 1e-9


def classify(values: dict, breaks: list, decimals: int) -> dict:
    """Class index (0 .. len(breaks)) of every value of ``{zone_id: value}``."""
    result = {}
    for zone_id, value in values.items():
        rounded = round(float(value), decimals)
        result[zone_id] = sum(1 for b in breaks if rounded >= b)
    return result


def class_labels(breaks: list, decimals: int) -> list:
    """``[lower, upper]`` per class (None = open end), in display precision."""
    edges = [None, *[round(b, decimals) for b in breaks], None]
    return [[edges[i], edges[i + 1]] for i in range(len(breaks) + 1)]


def _bin_index(value: float, bin_width: float) -> int:
    return math.floor(value / bin_width + _EDGE_TOLERANCE)


def breaks_aligned(breaks: list, bin_width: float) -> bool:
    """True when every break is a whole multiple of the bin width (so bins never straddle a break)."""
    return all(abs(b / bin_width - round(b / bin_width)) < 1e-6 for b in breaks)


def histogram(values: dict, breaks: list, decimals: int, bin_width: float | None) -> list:
    """Bins ``{lo, hi, n, cls}`` covering every classed value (lo inclusive, hi exclusive)."""
    rounded = [round(float(v), decimals) for v in values.values()]
    if not rounded:
        return []
    if bin_width is None:
        labels = class_labels(breaks, decimals)
        bins = []
        for index, (low, high) in enumerate(labels):
            n = sum(1 for v in rounded if (low is None or v >= low) and (high is None or v < high))
            bins.append({"lo": low, "hi": high, "n": n, "cls": index})
        return bins
    if not breaks_aligned(breaks, bin_width):
        raise ValueError(f"breaks {breaks} are not whole multiples of the histogram bin {bin_width}")
    first, last = _bin_index(min(rounded), bin_width), _bin_index(max(rounded), bin_width)
    break_steps = [round(b / bin_width) for b in breaks]
    counts = {}
    for value in rounded:
        index = _bin_index(value, bin_width)
        counts[index] = counts.get(index, 0) + 1
    edge_decimals = max(decimals, 6)
    bins = [{"lo": round(k * bin_width, edge_decimals), "hi": round((k + 1) * bin_width, edge_decimals),
             "n": counts.get(k, 0), "cls": sum(1 for step in break_steps if k >= step)}
            for k in range(first, last + 1)]
    if sum(item["n"] for item in bins) != len(rounded):
        raise AssertionError("histogram bins do not hold every value")
    return bins


def choropleth(values: dict, spec: dict) -> dict:
    """Everything the page needs to draw one choropleth: classes, counts, labels, histogram."""
    breaks, decimals = spec["breaks"], spec["decimals"]
    classes = classify(values, breaks, decimals)
    counts = [sum(1 for c in classes.values() if c == index) for index in range(len(breaks) + 1)]
    return {
        "values": {zone_id: round(float(value), decimals) for zone_id, value in values.items()},
        "classes": classes,
        "counts": counts,
        "labels": class_labels(breaks, decimals),
        "decimals": decimals,
        "histogram": histogram(values, breaks, decimals, spec.get("histogram_bin")),
    }
