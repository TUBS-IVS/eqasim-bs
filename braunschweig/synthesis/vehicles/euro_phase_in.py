"""Euro classes by the year of the first registration (ADR-0299).

The KBA tables of the model count the cars per age and the cars per Euro class, never both together. The law links the two: a
class appears with its first types and is complete once no car of the class before may be registered any more. :data:`PHASE_IN`
holds these two years, with the three parts of Euro 6 as classes of their own.

* :func:`start_table` gives the mix of classes per age band from which
  :class:`~braunschweig.synthesis.vehicles.fleet_sampling_de.EuroByRegistrationYear` fits the counts of the KBA.
* :func:`classes_of_years` gives the classes a vehicle type without a published emission code can have
  (:class:`~braunschweig.synthesis.vehicles.emission_evidence.Evidence`).
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd

from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS
from braunschweig.synthesis.vehicles.variant_power import registration_window

#: Euro class -> first registration year with cars of this class, first year without cars of the class before.
#:
#: * Second year, from Euro 4 on: the year after the last ordinary registration of the class before, KBA SV 1
#:   (:data:`braunschweig.data.kba.vehicle_emissions.STAGES`). Before: the date for all new cars in the directives 91/441/EEC
#:   (Euro 1), 94/12/EC (Euro 2) and 98/69/EC (Euro 3).
#: * First year, from Euro 3 on: the first year with an emission code of the class in SV 1
#:   (:data:`braunschweig.synthesis.vehicles.emission_evidence.DOCUMENTED`), for Euro 6 the first year with registered cars of
#:   such a code. Before: the date for new types in the directives.
PHASE_IN: dict[str, tuple[int, int]] = {
    "euro1": (1992, 1993),
    "euro2": (1996, 1997),
    "euro3": (1999, 2001),
    "euro4": (1999, 2006),
    "euro5": (2008, 2011),
    "euro6ab": (2012, 2016),
    "euro6dtemp": (2017, 2020),
    "euro6d": (2018, 2021),
}

#: The classes from old to new. ``other`` are the cars from before Euro 1 and those the KBA puts in no class.
CLASSES: tuple[str, ...] = ("other", *PHASE_IN)

#: ASSUMPTION: with every year outside the years of its class a car is ten times rarer. There are such cars, for example older
#: ones with a retrofitted catalyst or late registrations; without them the two counts of the KBA contradict each other.
RARER_PER_YEAR = 0.1

#: Class -> first and last registration year.
_YEARS: dict[str, tuple[int, int]] = dict(zip(CLASSES, zip(
    (0, *(first for first, _ in PHASE_IN.values())), (*(complete - 1 for _, complete in PHASE_IN.values()), 9999))))


def shares_of_year(year: int) -> np.ndarray:
    """Share of every class of :data:`CLASSES` among the cars registered in ``year``.

    ASSUMPTION: between the two years of :data:`PHASE_IN` the cars of a class or a newer one gain the same share every year.
    """
    at_least = [min(1.0, max(0.0, (year - first + 1) / (complete - first + 1))) for first, complete in PHASE_IN.values()]
    return -np.diff([1.0, *at_least, 0.0])


def classes_of_years(years: Iterable[int]) -> tuple[str, ...]:
    """The classes, sorted by name, that a car registered in one of the ``years`` can have."""
    return tuple(sorted(name for name, (first, last) in _YEARS.items() if any(first <= year <= last for year in years)))


def start_table() -> pd.DataFrame:
    """Mix of the classes (columns) per age band (rows) before the fit to the KBA counts; no cell is empty.

    A band is the mean of its five years. ASSUMPTION: the open band ``30_plus`` has the mix of its five newest years.
    """
    rows = []
    for band in AGE_BAND_LABELS:
        newest = registration_window(band)[1]
        oldest = newest - 4
        share = np.mean([shares_of_year(year) for year in range(oldest, newest + 1)], axis=0)
        years_apart = np.array([max(first - newest, oldest - last, 0) for first, last in _YEARS.values()], dtype=float)
        rows.append(np.where(share > 0, share, np.maximum(RARER_PER_YEAR ** years_apart / 5, 1e-12)))
    return pd.DataFrame(rows, index=list(AGE_BAND_LABELS), columns=list(CLASSES))
