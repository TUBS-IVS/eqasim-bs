"""Whole buildings per type and cell, rounded together for every 1 km square.

Moved here from ``braunschweig.synthesis.locations.building_typing`` unchanged: no production stage calls it,
only the replay scripts of this folder do. Run the tests with ``python -m pytest test_round_types.py`` in this
folder, with the repository root on PYTHONPATH.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.popsim.cells import derive_1km_parent_id, parse_inspire_id
from braunschweig.synthesis.locations.cell_building_signals import THREE_CLASSES
from braunschweig.synthesis.locations.university_assignment import controlled_round

logger = logging.getLogger(__name__)


def round_types_by_square(cells: pd.DataFrame, n_buildings: pd.Series, seed: int) -> pd.DataFrame:
    """Whole buildings per type for every cell, keeping the buildings per type of every 1 km square.

    :func:`assign_building_types` rounds ``k * share`` in every cell on its own, which loses the fractions of
    a census table with harmonized (fractional) counts. This function rounds the cells of one 1 km square
    together with :func:`university_assignment.controlled_round` (Cox 1987): one row per cell, one column per
    type, value ``k * share``. Afterwards

    - every value is its floor or ceiling, without a systematic shift (the mean over seeds is the value),
    - the types of a cell add up to exactly ``k``, so ``assign_building_types`` gives exactly these numbers,
    - the buildings of a type in a square are the floor or the ceiling of their real sum.

    Pass ALL cells of a square, also those without a household. Otherwise the type of a building depends on
    which cells the calling stage has loaded.

    No production stage calls this function yet.

    Args:
        cells: one row per 100 m cell with ``ZENSUS100m``, ``geb_efh_zfh``, ``geb_mfh`` and ``geb_sonst``
            (census buildings per type, as ``cell_building_signals.cell_signals`` returns them). Only the
            shares count. Negative counts are read as 0, as in ``assign_building_types``.
        n_buildings: whole number ``k`` of buildings whose centroid lies in the cell, by cell id. A cell that
            is missing here has none.
        seed: general random seed (>= 0). Every square draws from its own stream, made of the seed and the
            position of the square, so other squares and the order of the rows have no influence.

    Returns:
        A copy of ``cells`` with whole numbers (float64) in the three type columns. Cells without a building
        centroid or without any type keep their counts.

    Raises:
        ValueError: on a duplicate cell, a missing or infinite count, or a ``k`` that is not a whole number >= 0.
        RuntimeError: if the types of a cell do not add up to ``k`` (an implementation error, never expected).
    """
    columns = [f"geb_{kind}" for kind in THREE_CLASSES]
    ids = cells["ZENSUS100m"]
    if ids.duplicated().any() or n_buildings.index.duplicated().any():
        raise ValueError("[building_typing] a cell is given more than once")
    known = n_buildings.to_numpy(dtype=float)
    if not (np.isfinite(known) & (known >= 0) & (known == np.rint(known))).all():
        raise ValueError("[building_typing] the number of buildings of a cell must be a whole number >= 0")
    # float64 before any sum: the census columns are float32, and a float32 sum would miss k by more than the
    # tolerance of controlled_round, which could then give a cell one building too many or too few.
    counts = np.array(cells[columns], dtype=np.float64)
    if not np.isfinite(counts).all():
        raise ValueError("[building_typing] the building counts per type must be finite")
    weights = np.maximum(counts, 0.0)
    totals = weights.sum(axis=1)
    k = ids.map(n_buildings).fillna(0).to_numpy(dtype=np.float64)

    chosen = np.flatnonzero((k > 0) & (totals > 0))
    table = pd.DataFrame(weights[chosen] * k[chosen, None] / totals[chosen, None],
                         index=ids.to_numpy()[chosen], columns=columns).sort_index()
    # An array: pandas 2 gives a tuple as group name when the list has one entry.
    squares = np.array([derive_1km_parent_id(cell) for cell in table.index])
    parts = []
    for square, part in table.groupby(squares, sort=False):
        _, north_m, east_m = parse_inspire_id(square)
        parts.append(controlled_round(part, np.random.default_rng([seed, north_m, east_m])))

    out = cells.copy()
    if parts:
        counts[chosen] = pd.concat(parts).loc[ids.to_numpy()[chosen]].to_numpy()
        if not np.array_equal(counts[chosen].sum(axis=1), k[chosen]):
            raise RuntimeError("[building_typing] the rounded types of a cell do not add up to its buildings")
    out[columns] = counts
    with_buildings = k > 0
    logger.info(
        "[building_typing] types rounded by 1 km square: %d of %d cells with buildings (%d of %d buildings) in %d "
        "squares; %d cells without a census type keep the height rule, %d cells hold no building",
        len(chosen), with_buildings.sum(), k[chosen].sum(), k.sum(), len(parts),
        (with_buildings & (totals <= 0)).sum(), (~with_buildings).sum())
    return out
