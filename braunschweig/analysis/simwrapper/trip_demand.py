"""Spatial-demand tab: trip-level extraction from ``eqasim_trips.csv`` (issue #267 split).

This module holds the pure helper functions that turn the full
``eqasim_trips.csv`` DataFrame into the two slim, tab-specific views used
across the SimWrapper spatial dashboard -- origin/destination coordinates for
the hexagon density map (:func:`_trips_xy`) and purpose-to-mode trip counts
for the behaviour sankey (:func:`_purpose_to_mode`) -- plus the tab emitter
that writes the hexagon map itself (:func:`emit_spatial_demand`).

``_purpose_to_mode`` is consumed by ``emit_behaviour``, which lives in the
:mod:`braunschweig.analysis.simwrapper.behaviour` sibling (Task 4 of this
split); that sibling imports it directly from here (sibling -> sibling is
allowed; a sibling must never import the ``spatial_export`` facade back).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd

from braunschweig.analysis.freight_filter import drop_freight_agents
from braunschweig.analysis.matsim_archive import eqasim_trips_missing_reason
from braunschweig.analysis.matsim_archive import find_eqasim_trips_file
from braunschweig.analysis.simwrapper import writers as w

LOGGER = logging.getLogger("braunschweig.analysis.simwrapper.spatial")


# ---------------------------------------------------------------------------
# Pure helper functions (testable without disk I/O)
# ---------------------------------------------------------------------------

def _trips_xy(df: pd.DataFrame) -> pd.DataFrame:
    """Return a slim DataFrame of origin/destination x/y coordinates.

    Filters out:
    - Rows where ``mode == "outside"`` (cordon marker trips with no internal geometry).
    - Rows where ``origin_x`` is null (no valid origin coordinate).

    Retains rows where ``destination_x`` is null (origin still valid; null
    destination is written as NaN in the output CSV).

    Args:
        df: Full eqasim_trips DataFrame (sep=";").  Must contain columns
            ``origin_x``, ``origin_y``, ``destination_x``, ``destination_y``,
            ``mode``.

    Returns:
        DataFrame with exactly four columns:
        ``origin_x``, ``origin_y``, ``destination_x``, ``destination_y``.
    """
    mask = df["mode"].ne("outside") & df["origin_x"].notna()
    subset = df.loc[mask, ["origin_x", "origin_y", "destination_x", "destination_y"]]
    return subset.reset_index(drop=True)


def _purpose_to_mode(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate trip counts by (following_purpose, mode) for the sankey.

    Drops rows where ``mode == "outside"`` so external cordon trips do not
    appear in the flow diagram. Also drops trips whose ``preceding_purpose``
    or ``following_purpose`` is ``"outside"``: portal trips of residents and
    in-commuter trips keep a real mode but are cross-boundary trips, reported
    as a category of their own (eqasim-bs#442), not part of the in-region flow.

    Args:
        df: Full eqasim_trips DataFrame (sep=";").  Must contain columns
            ``following_purpose`` and ``mode``; ``preceding_purpose`` is used
            when present (a warning is logged when it is absent).

    Returns:
        DataFrame with columns ``from``, ``to``, ``value`` (trip count),
        one row per (following_purpose, mode) pair present in the data.
        Sorted descending by ``value`` for stable output.
    """
    touches_outside = df["following_purpose"].eq("outside")
    if "preceding_purpose" in df.columns:
        touches_outside = touches_outside | df["preceding_purpose"].eq("outside")
    else:
        LOGGER.warning(
            "[behaviour] eqasim_trips lacks preceding_purpose -- trips leaving an outside "
            "activity cannot be excluded from the sankey"
        )
    filtered = df[df["mode"].ne("outside") & ~touches_outside].copy()
    LOGGER.info(
        "[behaviour] sankey excludes %d of %d trips touching the cordon (mode or activity 'outside')",
        len(df) - len(filtered), len(df),
    )
    counts = (
        filtered.groupby(["following_purpose", "mode"], sort=True)
        .size()
        .reset_index(name="value")
        .rename(columns={"following_purpose": "from", "mode": "to"})
        .sort_values("value", ascending=False)
        .reset_index(drop=True)
    )
    return counts


# ---------------------------------------------------------------------------
# Tab 1: Spatial demand (hexagons)
# ---------------------------------------------------------------------------

def emit_spatial_demand(
    sim_output_dir: Path | None,
    folder: Path,
) -> "dict[str, Any] | None":
    """Write ``trips_xy.csv`` and return the Spatial demand dashboard tab.

    Reads the eqasim trip table (``matsim_archive.find_eqasim_trips_file``:
    ``eqasim_trips.csv.gz`` or ``.csv``) from ``sim_output_dir`` (the resolved
    ``simulation_output/`` directory, e.g. as returned by
    ``build_dashboard._find_sim_output``).  Keeps origin/destination x/y for
    all trips except cordon ``outside`` trips.  Returns ``None`` with a
    WARNING when the file is absent.

    File written: ``<folder>/trips_xy.csv``
    (columns: origin_x, origin_y, destination_x, destination_y).

    Args:
        sim_output_dir: Resolved path to the MATSim ``simulation_output/``
            directory, or ``None`` when the sim output could not be located.
        folder: SimWrapper dashboard output folder.

    Returns:
        Dashboard dict or ``None``.
    """
    trips_path = find_eqasim_trips_file(sim_output_dir)
    if trips_path is None:
        # No simulation output at all is the supported synthesis-only export (INFO); a simulation output
        # without the trip table is a defect (WARNING).
        LOGGER.log(logging.INFO if sim_output_dir is None else logging.WARNING,
                   "[spatial_demand] %s -- spatial demand tab skipped", eqasim_trips_missing_reason(sim_output_dir))
        return None

    df = pd.read_csv(trips_path, sep=";")
    LOGGER.info("[spatial_demand] read %d trips from %s", len(df), trips_path)
    df = drop_freight_agents(df, label="spatial_demand")
    xy = _trips_xy(df)
    LOGGER.info("[spatial_demand] %d trips after filtering (mode!=outside, origin_x notna)", len(xy))

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    xy.to_csv(folder / "trips_xy.csv", index=False, encoding="utf-8")
    LOGGER.info("[spatial_demand] wrote trips_xy.csv (%d rows)", len(xy))

    return w.dashboard(
        "Spatial demand",
        "Trip origins & destinations (hexagon density)",
        {
            # One big map card per row (full width) so it renders large.
            "hex": [
                w.card_hexagons(
                    "Trip origins and destinations",
                    "trips_xy.csv",
                    from_x="origin_x",
                    from_y="origin_y",
                    to_x="destination_x",
                    to_y="destination_y",
                    aggregation_name="Trips",
                    from_title="Origins",
                    to_title="Destinations",
                    radius=300,
                    height=13,
                    description=(
                        "Each hexagon colour encodes trip count. "
                        "Select 'Origins' or 'Destinations' in the panel."
                    ),
                )
            ]
        },
    )
