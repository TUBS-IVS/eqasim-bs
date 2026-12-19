"""Tiny synthetic HBEFA-shaped tables for the emissions tests (#688).

Column layout of the MATSim sample tables; every factor is the literal ``1`` and every speed
``10``, so no real or sample HBEFA value is involved. Not a test module (no ``test_`` prefix).
"""
from __future__ import annotations

from pathlib import Path

COMPONENTS = ("CO", "NOx")
SITUATIONS = ("Freeflow", "St+Go")
ROAD_TYPES = ("URB/Local/50", "URB/Access/30")
PETROL = ("petrol (4S)", "not specified", "PC P Euro-6")
DIESEL_AVERAGE = ("diesel", "average", "average")

_COLD_PATTERNS = [
    f"T,{parking},{distance}"
    for parking in [f"{hour}-{hour + 1}h" for hour in range(12)] + [">12h"]
    for distance in ("0-1km", "1-2km")
]


def _warm_rows(category, attributes, road_types, components=COMPONENTS, gradient="0%"):
    return [
        (category, component, f"{road_type}/{situation}", gradient, *attributes)
        for road_type in road_types for situation in SITUATIONS for component in components
    ]


def _cold_rows(category, attributes, components=COMPONENTS):
    return [(category, component, pattern, *attributes) for pattern in _COLD_PATTERNS for component in components]


#: Offset of the distinct cold factors per (table, vehicle category).
DISTINCT_COLD_BASE = {("cold_detailed", "pass. car"): 0.0, ("cold_average", "pass. car"): 300.0,
                      ("cold_average", "HGV"): 600.0}


def distinct_cold_factor(kind, category, pattern, component):
    """A cold factor that differs by table, category, parking class, distance and component.

    ``base + 10 x parking class + 3 x distance km (+ 0.5 for NOx)`` with ``>12h`` = class 13, so a
    wrong class, distance, lookup level or component changes the number: class 13 of a petrol car
    gives 133 (0-1km) and 136 (1-2km) for CO, the HGV average 733 and 736.
    """
    _, parking, distance = pattern.split(",")
    hours = 13 if parking == ">12h" else int(parking.split("-")[1].rstrip("h"))
    kilometres = int(distance.split("-")[1].rstrip("km"))
    value = DISTINCT_COLD_BASE[(kind, category)] + 10 * hours + 3 * kilometres + (0.5 if component == "NOx" else 0.0)
    return f"{value:g}"


def write_tables(folder: Path, *, hgv_cold=False, hgv_warm_detailed=False, extra_warm_average=(),
                 petrol_components=COMPONENTS, distinct_cold=False, petrol_cold_components=COMPONENTS) -> dict:
    """Write the four tables into ``folder`` and return ``{table kind: path}``.

    Content: the average tables hold ``pass. car`` and ``HGV`` on both road types (cold: ``HGV``
    only with ``hgv_cold``); the detailed tables hold one petrol sub-segment on both road types
    and a diesel technology average on ``URB/Local/50`` only (warm) and not at all (cold). With
    ``hgv_warm_detailed`` the detailed warm table also holds an ``HGV`` category-average row
    (``average``/``average``/``average``) on both road types. With ``distinct_cold`` every cold
    factor is :func:`distinct_cold_factor` instead of ``1``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    warm_average = _warm_rows("pass. car", (), ROAD_TYPES) + _warm_rows("HGV", (), ROAD_TYPES)
    warm_average += list(extra_warm_average)
    cold_average = _cold_rows("pass. car", ()) + (_cold_rows("HGV", ()) if hgv_cold else [])
    warm_detailed = _warm_rows("pass. car", PETROL, ROAD_TYPES, petrol_components)
    warm_detailed += _warm_rows("pass. car", DIESEL_AVERAGE, ROAD_TYPES[:1])
    if hgv_warm_detailed:
        warm_detailed += _warm_rows("HGV", ("average", "average", "average"), ROAD_TYPES)
    cold_detailed = _cold_rows("pass. car", PETROL, petrol_cold_components)
    tables = {
        "warm_average": ("VehCat;Component;TrafficSit;Gradient;V_weighted;EFA_weighted", warm_average, "10;1"),
        "cold_average": ("VehCat;Component;AmbientCondPattern;EFA_weighted", cold_average, "1"),
        "warm_detailed": (
            "VehCat;Component;TrafficSit;Gradient;Technology;SizeClasse;EmConcept;V;EFA", warm_detailed, "10;1",
        ),
        "cold_detailed": (
            "VehCat;Component;AmbientCondPattern;Technology;SizeClasse;EmConcept;EFA", cold_detailed, "1",
        ),
    }
    paths = {}
    for kind, (header, rows, values) in tables.items():
        if distinct_cold and kind.startswith("cold"):
            lines = ["Case;" + header] + [
                f"Synthetic[{kind}];" + ";".join(row) + ";" + distinct_cold_factor(kind, row[0], row[2], row[1])
                for row in rows]
        else:
            lines = ["Case;" + header] + [f"Synthetic[{kind}];" + ";".join(row) + ";" + values for row in rows]
        path = folder / f"EFA_{kind}.csv"
        # The warm average table carries a byte order mark, as one of the MATSim sample tables does.
        path.write_bytes((b"\xef\xbb\xbf" if kind == "warm_average" else b"") + ("\n".join(lines) + "\n").encode("utf-8"))
        paths[kind] = path
    return paths
