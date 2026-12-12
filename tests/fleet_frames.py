"""Synthetic household-car frame shared by the fleet sampling tests.

One definition instead of four identical copies: several fleet test modules draw
from the same frame, and the session fixtures in ``tests/conftest.py`` sample it
once for all of them.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft


def make_fleet_cars(n_per_kreis: int = 4000, seed: int = 0, *, kreise=ft.ZGB_KREISE_AGS5) -> pd.DataFrame:
    """``n_per_kreis`` cars per selected Kreis at Kreis level (no Gemeinde tilt), with the
    economic status and RegioStaR type drawn uniformly from ``seed``."""
    rng = np.random.default_rng(seed)
    kreise = np.repeat(kreise, n_per_kreis)
    statuses = np.asarray(ft.STATUS_LABELS)
    # One row per car preserves the original alternating status and RegioStaR draws.
    draws = rng.integers([0, 71], [len(statuses), 78], size=(len(kreise), 2))
    return pd.DataFrame({
        "economic_status": statuses[draws[:, 0]],
        "kreis_ags5": kreise,
        "gemeinde": np.nan,
        "raumtyp": draws[:, 1],
    })
