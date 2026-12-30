"""Model series of a car, given its segment and its drive type (ADR-0291).

:func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet` first draws the drive type of a car from the
shares of its place and then takes the series from here. The weights are the national cars per series and drive type:
``kba_segment_model.csv`` holds the cars of every series, ``kba_model_fuel.csv`` their drive types.

Diesel, hybrid, plug-in hybrid and battery-electric cars follow these registrations alone. The KBA counts gas, hydrogen and
other cars as petrol cars of their series. ``kba_model_gas_hydrogen.csv`` splits off the gas and hydrogen cars. Nothing is
known about the few other cars, 10,000 in Germany. ASSUMPTION: they are spread over the series like all cars counted as petrol.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Iterator, Optional, Sequence

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft

logger = logging.getLogger(__name__)

#: Drive types the KBA counts per model series, as columns ``<name>_share`` of ``kba_model_fuel.csv``.
COUNTED_POWERTRAINS: tuple[str, ...] = ("petrol", "diesel", "hybrid", "phev", "bev")

#: Model series -> segment that the segment shares of the draw count it in, where the table of model series has another one.
#: The shares are of 1 January 2025 (KBA FZ 27.10), the series of 1 January 2026. In between the KBA moved these three: the
#: Sandero, with 302,000 cars in 2025, to the superminis, the other two with 2,000 cars each to the SUVs.
SEGMENT_OF_THE_SHARES: dict[str, str] = {
    "DACIA SANDERO": "kompaktklasse", "MITSUBISHI GRANDIS": "grossraum_vans", "TOYOTA URBAN CRUISER": "mini_vans"}

#: Drive types of the cars that the KBA assigns to no segment. ASSUMPTION: the hybrid, electric and hydrogen cars it counts
#: there, 15,500 in Germany, belong to the other segments, because it names types for only one in seven of them (ADR-0300).
UNASSIGNED_POWERTRAINS: tuple[str, ...] = ("petrol", "diesel", "gas", "other")

_COUNTED = [ft.POWERTRAIN_LABELS.index(name) for name in COUNTED_POWERTRAINS]
_PETROL, _DIESEL, _BEV, _GAS, _HYDROGEN, _OTHER = (
    ft.POWERTRAIN_LABELS.index(name) for name in ("petrol", "diesel", "bev", "gas", "hydrogen", "other"))


class ModelGivenPowertrain:
    """P(model series | segment, drive type) from the national stock.

    Every probability vector is ordered like :data:`braunschweig.data.kba.fleet_tables.POWERTRAIN_LABELS`. An object
    counts what it draws, so build one per fleet draw.
    """

    def __init__(self, series: pd.DataFrame, cars: np.ndarray):
        """``series`` has one row per series (``segment``, ``model``); ``cars`` holds its cars per drive type."""
        self._models = series["model"].to_numpy()
        self._segments = series["segment"].to_numpy()
        self._cars = cars
        self._marques = series["model"].str.split(" ").str[0].to_numpy()
        self._electric_only = cars[:, _BEV] == cars.sum(axis=1)
        self._factors: dict[str, np.ndarray] = {}
        self._choices: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
        self._choices_of_marques: dict[tuple[str, str, tuple[str, ...]], Optional[tuple[np.ndarray, np.ndarray]]] = {}
        self._cars_drawn: Counter = Counter()
        national = cars.sum(axis=0)
        for segment, rows in series.groupby("segment").indices.items():
            factors = (cars[rows].sum(axis=0) > 0).astype(float)
            for powertrain in (_PETROL, _DIESEL):
                factors[powertrain] *= cars[rows, powertrain].sum() / national[powertrain]
            self._factors[segment] = factors
            for index, powertrain in enumerate(ft.POWERTRAIN_LABELS):
                chosen = rows[cars[rows, index] > 0]
                if len(chosen):
                    self._choices[segment, powertrain] = self._weighted(chosen, index)

    def _weighted(self, rows: np.ndarray, powertrain: int) -> tuple[np.ndarray, np.ndarray]:
        """Series ``rows`` with the cumulative shares of their cars of a drive type."""
        cumulative = np.cumsum(self._cars[rows, powertrain])
        return rows, cumulative / cumulative[-1]

    def _of_marques(self, segment: str, powertrain: str, marques: tuple[str, ...]) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """The series of the marques among those of the segment and drive type, ``None`` without one."""
        key = segment, powertrain, marques
        if key not in self._choices_of_marques:
            rows = self._choices[segment, powertrain][0]
            rows = rows[np.isin(self._marques[rows], marques)]
            self._choices_of_marques[key] = self._weighted(rows, ft.POWERTRAIN_LABELS.index(powertrain)) if len(rows) else None
        return self._choices_of_marques[key]

    @classmethod
    def from_data_path(cls, data_path: str) -> "ModelGivenPowertrain":
        """Read the three committed tables; a missing one raises ``FileNotFoundError``."""
        return cls.from_tables(ft.load_segment_model(data_path), ft.load_model_fuel(data_path),
                               ft.load_model_gas_hydrogen(data_path))

    @classmethod
    def from_tables(cls, segment_model: pd.DataFrame, model_fuel: pd.DataFrame,
                    gas_hydrogen: pd.DataFrame) -> "ModelGivenPowertrain":
        """Build from the three tables, which must all list every model series; unusable numbers raise ``ValueError``."""
        shares, keys = [f"{name}_share" for name in COUNTED_POWERTRAINS], ["segment", "model"]
        series = segment_model[[*keys, "count"]].merge(
            model_fuel[[*keys, *shares]], on=keys, how="outer", validate="one_to_one").merge(
            gas_hydrogen[[*keys, "gas", "hydrogen"]], on=keys, how="outer", validate="one_to_one")
        numbers = series[["count", *shares, "gas", "hydrogen"]].to_numpy(dtype=float)
        cars = np.zeros((len(series), len(ft.POWERTRAIN_LABELS)))
        cars[:, _COUNTED] = numbers[:, [0]] * numbers[:, 1:-2]
        counted_as_petrol, split_off = cars[:, _PETROL].copy(), numbers[:, -2:]
        usable = np.isfinite(numbers).all(axis=1) & (numbers >= 0).all(axis=1)
        usable &= np.isclose(numbers[:, 1:-2].sum(axis=1), 1.0)
        usable &= split_off.sum(axis=1) <= counted_as_petrol + 0.1  # the table has one decimal
        if not usable.all():
            raise ValueError(
                f"{', '.join(ft.MODEL_SERIES_TABLES)} must all list every model series, with a number of cars, drive type "
                "shares that add up to 1 and no more gas and hydrogen cars than cars counted as petrol. Not so for: "
                + ", ".join(sorted((series.segment + " " + series.model)[~usable])))
        cars[:, [_GAS, _HYDROGEN]] = split_off
        cars[:, _PETROL] = np.clip(counted_as_petrol - split_off.sum(axis=1), 0.0, None)
        cars[:, _OTHER] = counted_as_petrol
        logger.info("[model_given_powertrain] %d series, %d cars. Of %d counted as petrol, %d run on gas and %d on hydrogen.",
                    len(series), int(numbers[:, 0].sum()), *(int(n) for n in (counted_as_petrol.sum(), *split_off.sum(axis=0))))
        series["segment"] = series.model.map(SEGMENT_OF_THE_SHARES).fillna(series.segment)
        cars[np.ix_(series.segment.eq(ft.UNASSIGNED_SEGMENT), ~np.isin(ft.POWERTRAIN_LABELS, UNASSIGNED_POWERTRAINS))] = 0.0
        return cls(series, cars)

    def registered(self) -> Iterator[tuple[str, str, str, float]]:
        """``(segment, drive type, model series, cars in Germany)`` of every combination with cars."""
        for row, column in zip(*np.nonzero(self._cars > 0)):
            yield self._segments[row], ft.POWERTRAIN_LABELS[column], self._models[row], self._cars[row, column]

    def condition(self, segment: str, pmf: np.ndarray) -> np.ndarray:
        """Drive type shares ``pmf`` of a place, for a car of ``segment``; one row or many, not normalised.

        The shares of a place split petrol and diesel alike in every segment, because KBA FZ 27.10 publishes only their
        sum per segment. The series know the split: the odds of diesel are multiplied with those of the segment over
        the national ones, and the sum of both stays. A drive type no series of the segment has gets no weight. If
        that leaves nothing, or the segment has no series, ``pmf`` comes back unchanged.
        """
        if segment not in self._factors:
            return pmf
        given, both = pmf * self._factors[segment], [_PETROL, _DIESEL]
        left = given[..., both].sum(axis=-1, keepdims=True)
        given[..., both] *= np.divide(pmf[..., both].sum(axis=-1, keepdims=True), left, out=np.ones_like(left), where=left > 0)
        return np.where(given.sum(axis=-1, keepdims=True) > 0, given, pmf)

    def draw(self, rng: np.random.Generator, segment: str, powertrain: str,
             marques: Optional[Sequence[str]] = None) -> tuple[str, str]:
        """``(brand, model)`` of one car; both are empty if no series of the segment has the drive type.

        With ``marques`` only their series count, with the same national weights. If they have none for the segment and drive
        type, the car gets the series it would have got without them. ``marques`` never changes how many random numbers a car
        takes: one, or none without any series. Otherwise the age and Euro class of all later cars would change.
        """
        if (segment, powertrain) not in self._choices:
            self._cars_drawn["cars_without_a_series"] += 1
            if marques is not None:
                self._cars_drawn["cars_without_a_series_of_the_marques"] += 1
            return "", ""
        rows, cumulative = self._choices[segment, powertrain]
        if marques is not None:
            listed = self._of_marques(segment, powertrain, tuple(marques))
            self._cars_drawn["cars_without_a_series_of_the_marques" if listed is None else "cars_of_listed_marques"] += 1
            rows, cumulative = listed or (rows, cumulative)
        row = rows[np.searchsorted(cumulative, rng.random(), side="right")]
        self._cars_drawn["cars_with_a_series"] += 1
        if powertrain == "bev":
            self._cars_drawn["bev_of_electric_only_series" if self._electric_only[row] else "bev_of_other_series"] += 1
        model = str(self._models[row])
        return model.split(" ", 1)[0], model

    def log_draw(self, tag: str, with_marques: bool = False) -> dict[str, int]:
        """One line per draw: cars without a series, and what the battery-electric cars are. Returns the counts.

        ``with_marques`` adds the cars drawn with ``marques``: those of a listed marque and those that had to do without.
        """
        count = {name: self._cars_drawn[name] for name in (
            "cars_with_a_series", "cars_without_a_series", "bev_of_electric_only_series", "bev_of_other_series")}
        logger.info(
            "%s drive type before model series: cars with a series %d, without %d; battery-electric cars: %d of "
            "electric-only series, %d of others.", tag, *count.values())
        if with_marques:
            listed, without = (self._cars_drawn[name] for name in (
                "cars_of_listed_marques", "cars_without_a_series_of_the_marques"))
            count.update(cars_of_listed_marques=listed, cars_without_a_series_of_the_marques=without)
            asked = max(listed + without, 1)
            emit = logger.warning if without > asked / 2 else logger.info
            emit("%s cars with listed marques: primary %d (%.1f%%) of these marques, fallback %d (%.1f%%) of all marques, because "
                 "the listed ones have no series for segment and drive type.", tag, listed, 100 * listed / asked, without,
                 100 * without / asked)
        return count
