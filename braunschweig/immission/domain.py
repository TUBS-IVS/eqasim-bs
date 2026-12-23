"""Model domain and grids shared by the immission stages (#760, ADR-0293 P1).

One rectangular domain in EPSG:25832 (metres), one concentration grid and one flow-field grid. GRAL's
input files carry no coordinate system, so every coordinate handed to it must come from this frame.

Array convention of the whole package: a field is ``[row, column]`` with row 0 at the SOUTH border and
column 0 at the WEST border; cell centres lie half a cell inside the domain.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

CRS = "EPSG:25832"

KEY_DOMAIN = "immission_domain_bounds_meters"
KEY_FLOW_CELL = "immission_flow_cell_size_meters"
KEY_CONCENTRATION_CELL = "immission_concentration_cell_size_meters"
KEY_EVALUATION_BUFFER = "immission_evaluation_buffer_meters"

#: West, south, east, north. PROPOSED, the owner confirms it (ADR-0293 P1): 3 km x 3 km that hold the inner
#: ring of Braunschweig and the traffic station DENI075 (605127, 5791823; LUEN annual report 2024, table 2.1).
DEFAULT_DOMAIN = (602600.0, 5789900.0, 605600.0, 5792900.0)
DEFAULT_FLOW_CELL = 4.0
DEFAULT_CONCENTRATION_CELL = 4.0
#: ASSUMPTION: results are evaluated only this far inside the domain, because traffic beyond the border is missing.
DEFAULT_EVALUATION_BUFFER = 200.0

DEFAULTS = {
    KEY_DOMAIN: list(DEFAULT_DOMAIN),
    KEY_FLOW_CELL: DEFAULT_FLOW_CELL,
    KEY_CONCENTRATION_CELL: DEFAULT_CONCENTRATION_CELL,
    KEY_EVALUATION_BUFFER: DEFAULT_EVALUATION_BUFFER,
}


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and np.isfinite(value)


@dataclass(frozen=True)
class Domain:
    """The rectangle and its two grids; all lengths in metres."""

    west: float
    south: float
    east: float
    north: float
    flow_cell: float = DEFAULT_FLOW_CELL
    concentration_cell: float = DEFAULT_CONCENTRATION_CELL
    evaluation_buffer: float = DEFAULT_EVALUATION_BUFFER

    def __post_init__(self):
        for name, value in asdict(self).items():
            if not _is_number(value):
                raise ValueError(f"immission domain: {name}={value!r} must be a finite number")
        if self.east <= self.west or self.north <= self.south:
            raise ValueError(f"immission domain: bounds {self.bounds} must be west, south, east, north")
        for name in ("flow_cell", "concentration_cell"):
            cell = getattr(self, name)
            if cell <= 0:
                raise ValueError(f"immission domain: {name}={cell} must be positive")
            for extent in (self.east - self.west, self.north - self.south):
                if abs(extent / cell - round(extent / cell)) > 1e-9:
                    # GRAL counts whole cells from the border; a remainder would shift every result cell.
                    raise ValueError(f"immission domain: extent {extent} m is no multiple of {name}={cell} m")
        if self.evaluation_buffer < 0 or 2 * self.evaluation_buffer >= min(self.east - self.west, self.north - self.south):
            raise ValueError(f"immission domain: evaluation_buffer={self.evaluation_buffer} leaves no area to evaluate")

    @property
    def bounds(self) -> tuple:
        return self.west, self.south, self.east, self.north

    def shape(self, cell: float) -> tuple:
        """``(rows, columns)`` of a grid with this cell size."""
        return int(round((self.north - self.south) / cell)), int(round((self.east - self.west) / cell))

    def cell_centres(self, cell: float) -> tuple:
        """``(x, y)``: the cell-centre coordinates of the columns and of the rows."""
        rows, columns = self.shape(cell)
        return self.west + (np.arange(columns) + 0.5) * cell, self.south + (np.arange(rows) + 0.5) * cell

    def cell_indices(self, x, y, cell: float) -> tuple:
        """``(row, column, inside)`` of points; row and column are valid only where ``inside`` is true.

        A point on the west or south border is inside, one on the east or north border is not.
        """
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        inside = self.contains(x, y)
        column = np.where(inside, np.floor((np.where(inside, x, self.west) - self.west) / cell), -1).astype(int)
        row = np.where(inside, np.floor((np.where(inside, y, self.south) - self.south) / cell), -1).astype(int)
        return row, column, inside

    def contains(self, x, y):
        """True for points of the half-open rectangle; NaN coordinates are outside."""
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        return (x >= self.west) & (x < self.east) & (y >= self.south) & (y < self.north)

    def in_evaluation_area(self, x, y):
        """True for points at least ``evaluation_buffer`` inside the domain."""
        x, y, buffer = np.asarray(x, dtype=float), np.asarray(y, dtype=float), self.evaluation_buffer
        return ((x >= self.west + buffer) & (x < self.east - buffer)
                & (y >= self.south + buffer) & (y < self.north - buffer))

    def as_dict(self) -> dict:
        """For reports: every field plus the coordinate system."""
        return {**asdict(self), "crs": CRS}


def configure(context) -> None:
    """Declare the domain keys on a stage."""
    for key, default in DEFAULTS.items():
        context.config(key, default)


def read(context) -> Domain:
    """The validated domain of a stage that called ``configure``."""
    bounds = context.config(KEY_DOMAIN)
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
        raise ValueError(f"{KEY_DOMAIN}={bounds!r} must list west, south, east, north in {CRS} metres")
    return Domain(*bounds, flow_cell=context.config(KEY_FLOW_CELL),
                  concentration_cell=context.config(KEY_CONCENTRATION_CELL),
                  evaluation_buffer=context.config(KEY_EVALUATION_BUFFER))
