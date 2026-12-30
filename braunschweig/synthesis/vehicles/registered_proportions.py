"""Keep the household fleet near the proportions of the cars registered in Germany (ADR-0300).

The survey tells which households have the older cars, and how strong the engines are. It knows neither the segments of the
KBA nor the vehicle types, so its effect alone can ask for cars that hardly exist. :func:`limit_shares` bounds the effect:
nothing gets more than a given multiple of its share of the registered cars. The ages follow here in :class:`RegisteredAges`,
the engines in :mod:`braunschweig.synthesis.vehicles.variant_power`.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from typing import Mapping, Optional

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles.age_income import AgeIncomeModel
from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain

logger = logging.getLogger(__name__)

#: Default of the config key ``fleet_registered_proportions_max_ratio``. ASSUMPTION: see ADR-0300.
DEFAULT_MAX_RATIO = 5.0
#: The fit of the ages ends once a segment has its registered ages within this share of its cars, or after this many rounds.
TOLERANCE, ROUNDS = 1e-5, 1000


def limit_or_none(enabled: bool, max_ratio: float) -> Optional[float]:
    """The config keys ``fleet_registered_proportions_enabled`` and ``fleet_registered_proportions_max_ratio`` as one limit."""
    if not enabled:
        return None
    if not 1 <= float(max_ratio) < math.inf:
        raise ValueError(f"fleet_registered_proportions_max_ratio is {max_ratio}. Below 1 the shares cannot add up; "
                         "for no limit set fleet_registered_proportions_enabled to false.")
    return float(max_ratio)


def limit_shares(shares: np.ndarray, registered: np.ndarray, max_ratio: float | np.ndarray) -> np.ndarray:
    """Cut each share to ``max_ratio`` times the registered one and give the rest to the other columns of its row.

    ``registered`` holds one row for each row of ``shares``, or a single one for all. So can ``max_ratio``.
    The rest follows the shares of these columns, or their registered shares if they hold nothing. Every row keeps its
    sum, which must not exceed ``max_ratio`` times the registered sum of the row.
    """
    top, total = max_ratio * registered, shares.sum(axis=1, keepdims=True)
    result, cut = shares, np.zeros(shares.shape, dtype=bool)
    for _ in range(shares.shape[1]):
        over = (result > top * (1 + 1e-12)) & ~cut
        if not over.any():
            break
        cut |= over
        free = np.where(cut, 0.0, result)
        free = np.where(free.sum(axis=1, keepdims=True) > 0, free, np.where(cut, 0.0, registered))
        held = free.sum(axis=1, keepdims=True)
        rest = total - np.where(cut, top, 0.0).sum(axis=1, keepdims=True)
        result = np.where(cut, top, free * np.divide(rest, held, out=np.zeros_like(held), where=held > 0))
    return result


def registered_cars(data_path: str, kba_ages: Mapping[str, np.ndarray], unassigned: bool = True,
                    ) -> dict[tuple[str, str], np.ndarray]:
    """Cars of Germany per ``(segment, drive type)`` and age band.

    The years of the vehicle types give the proportions (:func:`fleet_tables.load_segment_age`). They are scaled to the KBA
    counts per segment and drive type and to the KBA ages of the drive type, because not every type has known years.
    Without ``unassigned``, the cars that the KBA assigns to no segment are left out, and their old cars go to the others.
    """
    from braunschweig.synthesis.vehicles.fleet_sampling_de import scale_joint  # it imports this module

    counted: Counter = Counter()
    for segment, powertrain, _, cars in ModelGivenPowertrain.from_data_path(data_path).registered():
        counted[segment, powertrain] += cars
    table = ft.load_segment_age(data_path).pivot(index=["powertrain", "segment"], columns="age_band", values="cars")
    table = table.reindex(columns=ft.AGE_BAND_LABELS).fillna(0.0)
    result = {}
    for powertrain, rows in table.groupby(level="powertrain"):
        segments = [s for s in rows.index.get_level_values("segment")
                    if counted[s, powertrain] > 0 and (unassigned or s != ft.UNASSIGNED_SEGMENT)]
        cars = np.array([counted[s, powertrain] for s in segments])
        scaled = scale_joint(rows.loc[powertrain].loc[segments].to_numpy(), cars, kba_ages[powertrain] * cars.sum(), 5000, 1e-6)
        result.update(((segment, powertrain), row) for segment, row in zip(segments, scaled) if row.sum() > 0)
    return result


class RegisteredAges:
    """P(age band | segment, economic status, drive type) near the registered cars.

    The register gives the ages of a segment and drive type, the survey only how they differ between the economic statuses.
    Where it has too few cars of a segment and status, which concerns motorhomes, that is the difference over all segments.
    Two conditions hold together: the statuses of a segment add up to its registered ages, and no status has more than
    ``max_ratio`` times the registered share of an age band. The region keeps its own mix of segments and statuses, so its
    ages can differ from those of Germany.

    A segment or drive type without registered ages (drive type ``other``) keeps the survey effect alone.
    """

    def __init__(self, cars: Mapping[tuple[str, str], np.ndarray], kba_ages: Mapping[str, np.ndarray],
                 survey: Optional[AgeIncomeModel], statuses: pd.DataFrame, max_ratio: float):
        """``statuses`` holds the share of each economic status (columns) in the cars of a segment (rows)."""
        self._survey = survey
        self._tilts: dict[tuple[str, str, str], np.ndarray] = {}
        self._drawn: Counter = Counter()
        germany: dict[str, np.ndarray] = {}
        for (segment, powertrain), counted in cars.items():
            registered = counted / counted.sum()
            weights = statuses.loc[segment, list(ft.STATUS_LABELS)].to_numpy(float)
            shares = np.array([registered * (survey.age_tilt(segment, status) if survey is not None else 1.0)
                               for status in ft.STATUS_LABELS])
            # A status whose surveyed cars all lie in bands without registered ones says nothing about this drive type.
            shares = np.where(shares.sum(axis=1, keepdims=True) > 0, shares, registered)
            factors = np.ones(len(registered))
            for _ in range(ROUNDS):
                shares = shares * factors
                shares = limit_shares(shares / shares.sum(axis=1, keepdims=True), registered, max_ratio)
                together = weights @ shares
                if np.abs(together - registered).max() < TOLERANCE:
                    break
                factors = np.divide(registered, together, out=np.ones(len(registered)), where=together > 0)
            germany[powertrain] = germany.get(powertrain, 0.0) + counted.sum() * together
            ages = kba_ages[powertrain]
            tilts = np.divide(shares, ages, out=np.zeros_like(shares), where=ages > 0)
            self._tilts.update(((segment, status, powertrain), tilt) for status, tilt in zip(ft.STATUS_LABELS, tilts))
        self.gap_to_kba_ages = {powertrain: float(np.abs(ages / ages.sum() - kba_ages[powertrain]).max())
                                for powertrain, ages in germany.items()}

    @classmethod
    def from_data_path(cls, data_path: str, kba_ages: Mapping[str, np.ndarray], survey: Optional[AgeIncomeModel],
                       max_ratio: float, unassigned: bool = True) -> "RegisteredAges":
        """Read the committed tables; a missing one raises ``FileNotFoundError``. ``unassigned``: :func:`registered_cars`."""
        cars = registered_cars(data_path, kba_ages, unassigned)
        surveyed = ft.load_mid_age_by_segment_status(data_path).groupby(["segment", "status"]).base_weighted.first()
        surveyed = surveyed.unstack(fill_value=0.0).reindex(columns=ft.STATUS_LABELS, fill_value=0.0)
        # ASSUMPTION: a segment the survey lacks has the statuses of all cars.
        statuses = pd.DataFrame({segment: surveyed.loc[segment] if segment in surveyed.index else surveyed.sum()
                                 for segment, _ in cars}).T
        return cls(cars, kba_ages, survey, statuses.div(statuses.sum(axis=1), axis=0), max_ratio)

    def tilt(self, segment: str, status: str, powertrain: str) -> Optional[np.ndarray]:
        """Factors on the KBA ages of the drive type for one car; ``None`` leaves them as they are."""
        tilt = self._tilts.get((segment, status, powertrain))
        if tilt is None:
            self._drawn["without_registered_ages"] += 1
            return self._survey.age_tilt(segment, status) if self._survey is not None else None
        own_cell = self._survey is not None and self._survey.has_cell(segment, status)
        self._drawn["own_survey_cell" if own_cell else "effect_over_all_segments"] += 1
        return tilt

    def log_draw(self, tag: str) -> dict:
        """One line per draw: where the ages come from, and how closely Germany has the KBA ages. Returns both."""
        count = {name: self._drawn[name] for name in (
            "own_survey_cell", "effect_over_all_segments", "without_registered_ages")}
        emit = logger.warning if count["without_registered_ages"] > 0.05 * sum(count.values()) else logger.info
        emit("%s registered ages of segment and drive type: cars with a survey cell of their segment and status %d, with the "
             "effect of their status over all segments %d, without registered ages %d. Gap of Germany to the KBA ages: %s", tag,
             *count.values(), {name: f"{gap:.1e}" for name, gap in self.gap_to_kba_ages.items()})
        return dict(count, gap_to_kba_ages=dict(self.gap_to_kba_ages))
