"""Fixed round class breaks and the histogram legend of a choropleth.

A value is classed after rounding to its display decimals, so the number a reader sees and the
class it is drawn in always agree. Classes are half-open ``[b_i, b_i+1)``; the first and last are
open ended (``< b_0`` and ``>= b_n``). The legend is a small histogram of all classed
municipalities, each bin coloured by the class its lower edge falls into (bins are aligned to the
breaks when the bin width divides them, so no bin straddles a break; ``histogram_bin = null``
makes one bin per class for skewed indicators).
"""
from __future__ import annotations

import math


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
    start = math.floor(min(rounded) / bin_width) * bin_width
    stop = math.floor(max(rounded) / bin_width) * bin_width + bin_width
    count = int(round((stop - start) / bin_width))
    bins = []
    for index in range(count):
        low = round(start + index * bin_width, 6)
        high = round(low + bin_width, 6)
        n = sum(1 for v in rounded if low <= v < high)
        bins.append({"lo": low, "hi": high, "n": n, "cls": sum(1 for b in breaks if low >= b)})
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
