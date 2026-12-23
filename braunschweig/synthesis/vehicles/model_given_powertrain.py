"""Model series of a car, given its segment and its drive type (ADR-0291).

:func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet` first draws the drive type of a car from the
shares of its place and then takes the series from here. The weights are the national cars per series and drive type:
``kba_segment_model.csv`` holds the cars of every series, ``kba_model_fuel.csv`` their drive types.

Two rules fill what these tables leave open:

* **Gas, hydrogen and other cars** are not counted per series. They sit in the petrol column, which is the rest after
  the counted drive types. ASSUMPTION: they are spread over the series like this rest.
* **The type catalogue** (:class:`~braunschweig.data.kba.feasible_fuels.FeasibleFuels`) lists the drive types for which
  the engine step finds a vehicle of the series. A registered drive type missing there cannot be drawn; its cars move
  to the other drive types of the SAME series, so every series keeps its number of cars. A series of a brand the
  catalogue does not know, or with no registered drive type listed at all, keeps its registered drive types.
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
_IN_PETROL_COLUMN = [i for i in range(len(ft.POWERTRAIN_LABELS)) if i not in _COUNTED]
_PETROL, _DIESEL, _BEV = (ft.POWERTRAIN_LABELS.index(name) for name in ("petrol", "diesel", "bev"))


class ModelGivenPowertrain:
    """P(model series | segment, drive type) from the national stock.

    Every probability vector is ordered like :data:`braunschweig.data.kba.fleet_tables.POWERTRAIN_LABELS`. An object
    counts what it draws, so build one per fleet draw.
    """

    def __init__(self, series: pd.DataFrame, registered: np.ndarray, drawable: np.ndarray):
        """``series`` has one row per series (``segment``, ``model``, ``catalogue``); ``registered`` and ``drawable``
        hold its cars per drive type, before and after the type catalogue."""
        self._models = series["model"].to_numpy()
        self._catalogue = series["catalogue"].to_numpy()
        self._electric_only = registered[:, _BEV] == registered[:, _COUNTED].sum(axis=1)
        self._factors: dict[str, np.ndarray] = {}
        self._choices: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
        self._cars_drawn: Counter = Counter()
        national = registered.sum(axis=0)
        for segment, rows in series.groupby("segment").indices.items():
            factors = (drawable[rows].sum(axis=0) > 0).astype(float)
            for powertrain in (_PETROL, _DIESEL):
                factors[powertrain] *= registered[rows, powertrain].sum() / national[powertrain]
            self._factors[segment] = factors
            for index, powertrain in enumerate(ft.POWERTRAIN_LABELS):
                chosen = rows[drawable[rows, index] > 0]
                if len(chosen):
                    cumulative = np.cumsum(drawable[chosen, index])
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
        cars = numbers[:, [0]]
        stock = np.zeros((len(series), len(ft.POWERTRAIN_LABELS)))
        stock[:, _COUNTED] = numbers[:, 1:]
        stock[:, _IN_PETROL_COLUMN] = stock[:, [_PETROL]]

        listed, series["catalogue"] = _listed_powertrains(series["model"], feasible_fuels)
        drawable = stock * listed
        kept = drawable[:, _COUNTED].sum(axis=1)
        contradicted = kept == 0
        drawable[np.ix_(contradicted, _COUNTED)] = stock[np.ix_(contradicted, _COUNTED)]
        drawable[:, _COUNTED] /= np.where(contradicted, 1.0, kept)[:, None]
        series.loc[contradicted, "catalogue"] = "contradicted"

        def percent(rows):
            return 100.0 * float(numbers[rows, 0].sum()) / float(cars.sum())

        logger.info(
            "[model_given_powertrain] %d series, %d cars. Type catalogue%s: %s of the cars. Registered drive types it "
            "does not list: %.2f%% of the cars, moved to the other drive types of their series.",
            len(series), int(cars.sum()), "" if feasible_fuels is not None else " ABSENT, nothing ruled out",
            ", ".join(f"{level} {percent((series.catalogue == level).to_numpy()):.2f}%"
                      for level in series.catalogue.unique()),
            100.0 * float((cars[:, 0] * np.where(contradicted, 0.0, 1.0 - kept)).sum()) / float(cars.sum()))
        return cls(series, cars * stock, cars * drawable)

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

    def draw(self, rng: np.random.Generator, segment: str, powertrain: str) -> tuple[str, str, str]:
        """``(brand, model, catalogue entry)`` of one car; brand and model are empty if no series of the segment has
        the drive type. The entry is ``family``, ``brand``, ``none`` or ``contradicted``."""
        if (segment, powertrain) not in self._choices:
            self._cars_drawn["without a series"] += 1
            return "", "", "none"
        rows, cumulative = self._choices[segment, powertrain]
        row = rows[np.searchsorted(cumulative, rng.random(), side="right")]
        self._cars_drawn[self._catalogue[row]] += 1
        if powertrain == "bev":
            self._cars_drawn["electric-only series" if self._electric_only[row] else "series with other drive types"] += 1
        model = str(self._models[row])
        return model.split(" ", 1)[0], model, self._catalogue[row]

    def log_draw(self, tag: str) -> None:
        """One line per draw: how the type catalogue knew the series, and what the battery-electric cars are."""
        count = self._cars_drawn
        logger.info(
            "%s drive type before model series: catalogue entry of the series by family %d, by brand %d, none %d, "
            "contradicted %d; cars without a series %d; battery-electric cars: %d of electric-only series, %d of others.",
            tag, count["family"], count["brand"], count["none"], count["contradicted"], count["without a series"],
            count["electric-only series"], count["series with other drive types"])


def _listed_powertrains(models: pd.Series, feasible_fuels: Optional[FeasibleFuels]) -> tuple[np.ndarray, list[str]]:
    """Which drive types the type catalogue leaves to each series, and its entry: ``family``, ``brand`` or ``none``."""
    listed, entries = np.ones((len(models), len(ft.POWERTRAIN_LABELS)), dtype=bool), []
    for row, model in enumerate(models):
        powertrains = entry = None
        if feasible_fuels is not None:
            brand = model.split(" ", 1)[0]
            powertrains, entry = feasible_fuels.model_feasible_powertrains_with_tier(
                brand, model_family(canonical_brand(brand) or "", model))
        if powertrains is not None:
            # The catalogue has no fuel for "other", so it says nothing about it.
            listed[row] = [name in powertrains or name == "other" for name in ft.POWERTRAIN_LABELS]
        entries.append(entry or "none")
    return listed, entries
