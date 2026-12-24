"""Model series of a car, given its segment and its drive type (ADR-0291).

:func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet` first draws the drive type of a car from the
shares of its place and then takes the series from here. The weights are the national cars per series and drive type:
``kba_segment_model.csv`` holds the cars of every series, ``kba_model_fuel.csv`` their drive types.

Diesel, hybrid, plug-in hybrid and battery-electric cars follow these registrations alone. Gas, hydrogen and other cars are
not counted per series. They sit in the petrol column, which is the rest after the counted drive types. ASSUMPTION: they are
spread over the series like this rest. The type catalogue (:class:`~braunschweig.data.kba.feasible_fuels.FeasibleFuels`)
only splits this column: gas and hydrogen go to the series it lists with them, and a series it lists with gas or hydrogen but
without petrol has no petrol cars. It never rules out a counted drive type, because it files many types under another name
(:mod:`braunschweig.data.kba.catalogue_additions`). The split does not know these names: a series the catalogue lists only
under another one gets gas and hydrogen if any type of its marque has them. If the marque is missing as well, the series
keeps all drive types of the column. The log line ``[model_given_powertrain]`` says how many cars that concerns.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Optional

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FeasibleFuels
from braunschweig.data.kba.hsn_tsn import canonical_brand, model_family

logger = logging.getLogger(__name__)

#: Drive types the KBA counts per model series, as columns ``<name>_share`` of ``kba_model_fuel.csv``.
COUNTED_POWERTRAINS: tuple[str, ...] = ("petrol", "diesel", "hybrid", "phev", "bev")

_COUNTED = [ft.POWERTRAIN_LABELS.index(name) for name in COUNTED_POWERTRAINS]
_PETROL, _DIESEL, _BEV = (ft.POWERTRAIN_LABELS.index(name) for name in ("petrol", "diesel", "bev"))
_PETROL_COLUMN = [i for i in range(len(ft.POWERTRAIN_LABELS)) if i == _PETROL or i not in _COUNTED]


class ModelGivenPowertrain:
    """P(model series | segment, drive type) from the national stock.

    Every probability vector is ordered like :data:`braunschweig.data.kba.fleet_tables.POWERTRAIN_LABELS`. An object
    counts what it draws, so build one per fleet draw.
    """

    def __init__(self, series: pd.DataFrame, cars: np.ndarray):
        """``series`` has one row per series (``segment``, ``model``); ``cars`` holds its cars per drive type."""
        self._models = series["model"].to_numpy()
        self._electric_only = cars[:, _BEV] == cars[:, _COUNTED].sum(axis=1)
        self._factors: dict[str, np.ndarray] = {}
        self._choices: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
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
                    cumulative = np.cumsum(cars[chosen, index])
                    self._choices[segment, powertrain] = chosen, cumulative / cumulative[-1]

    @classmethod
    def from_data_path(cls, data_path: str, feasible_fuels: Optional[FeasibleFuels]) -> "ModelGivenPowertrain":
        """Read the two committed tables; a missing one raises ``FileNotFoundError``."""
        return cls.from_tables(ft.load_segment_model(data_path), ft.load_model_fuel(data_path), feasible_fuels)

    @classmethod
    def from_tables(cls, segment_model: pd.DataFrame, model_fuel: pd.DataFrame,
                    feasible_fuels: Optional[FeasibleFuels]) -> "ModelGivenPowertrain":
        """Build from the two tables. ``feasible_fuels`` is ``None`` where the local-only type catalogue is absent."""
        shares = [f"{name}_share" for name in COUNTED_POWERTRAINS]
        series = segment_model[["segment", "model", "count"]].merge(
            model_fuel[["segment", "model", *shares]], on=["segment", "model"], how="outer", validate="one_to_one")
        numbers = series[["count", *shares]].to_numpy(dtype=float)
        usable = np.isfinite(numbers).all(axis=1) & (numbers >= 0).all(axis=1)
        usable &= np.isclose(numbers[:, 1:].sum(axis=1), 1.0)
        if not usable.all():
            raise ValueError(
                "kba_segment_model.csv and kba_model_fuel.csv must both list every model series, with a number of cars "
                "and drive type shares that add up to 1. Not so for: "
                + ", ".join(sorted((series.segment + " " + series.model)[~usable])))
        cars = np.zeros((len(series), len(ft.POWERTRAIN_LABELS)))
        cars[:, _COUNTED] = numbers[:, [0]] * numbers[:, 1:]
        column = cars[:, _PETROL].copy()
        possible, entries = _petrol_column(series["model"], feasible_fuels)
        cars[:, _PETROL_COLUMN] = column[:, None] * possible
        known = pd.Series(column).groupby(entries).sum() / column.sum()
        logger.info(
            "[model_given_powertrain] %d series, %d cars. Petrol column (%d cars) split by the type catalogue%s: %s.",
            len(series), int(numbers[:, 0].sum()), int(column.sum()),
            "" if feasible_fuels is not None else " ABSENT, nothing ruled out",
            ", ".join(f"series known by {entry} {100.0 * share:.2f}%" for entry, share in known.items()))
        return cls(series, cars)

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

    def draw(self, rng: np.random.Generator, segment: str, powertrain: str) -> tuple[str, str]:
        """``(brand, model)`` of one car; both are empty if no series of the segment has the drive type."""
        if (segment, powertrain) not in self._choices:
            self._cars_drawn["without a series"] += 1
            return "", ""
        rows, cumulative = self._choices[segment, powertrain]
        row = rows[np.searchsorted(cumulative, rng.random(), side="right")]
        self._cars_drawn["with a series"] += 1
        if powertrain == "bev":
            self._cars_drawn["electric-only series" if self._electric_only[row] else "series with other drive types"] += 1
        model = str(self._models[row])
        return model.split(" ", 1)[0], model

    def log_draw(self, tag: str) -> None:
        """One line per draw: cars without a series, and what the battery-electric cars are."""
        count = self._cars_drawn
        logger.info(
            "%s drive type before model series: cars with a series %d, without %d; battery-electric cars: %d of "
            "electric-only series, %d of others.", tag, count["with a series"], count["without a series"],
            count["electric-only series"], count["series with other drive types"])


def _petrol_column(models: pd.Series, feasible_fuels: Optional[FeasibleFuels]) -> tuple[np.ndarray, np.ndarray]:
    """Which drive types of the petrol column each series can have, and how the type catalogue knows the series:
    ``family``, ``brand`` (all types of the brand) or ``none``."""
    names = [ft.POWERTRAIN_LABELS[i] for i in _PETROL_COLUMN]
    possible, entries = np.ones((len(models), len(names)), dtype=bool), []
    for row, model in enumerate(models):
        listed = entry = None
        if feasible_fuels is not None:
            brand = model.split(" ", 1)[0]
            listed, entry = feasible_fuels.model_feasible_powertrains_with_tier(
                brand, model_family(canonical_brand(brand) or "", model))
        if listed is not None:
            # The catalogue has no fuel for "other", so it says nothing about it. Petrol cars it lacks have another name
            # there, unless gas or hydrogen explains the column.
            instead = {"gas", "hydrogen"}.intersection(listed)
            possible[row] = [name == "other" or name in instead or (name == "petrol" and (name in listed or not instead))
                             for name in names]
        entries.append(entry or "none")
    return possible, np.array(entries)
