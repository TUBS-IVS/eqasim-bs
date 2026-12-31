"""Annual-mean NOx increment field and its station table (#760, ADR-0297 P6, P8). Pure functions.

Input is the accumulated concentration ``A[g, row, column]`` of the dispersion stage in ug/m3, already
weighted with the hours of the year, so the annual mean is the sum over the source groups. The quantity is
the NOx increment of the road traffic inside the domain under working-day traffic on every day of the year,
not a total concentration. Arrays follow ``braunschweig.immission.domain``: row 0 is the SOUTH border.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from pyproj import CRS as ProjCrs

from braunschweig.immission import domain as _domain

NODATA_VALUE = -9999.0
STATION_NOTE = "order-of-magnitude check, not a validation"
#: Largest distance between a station and the receptor with its code (ASSUMPTION). A receptor may be moved a few metres
#: off a wall; farther away it stands for another place.
MAXIMUM_STATION_OFFSET_METERS = 10.0
NO_OBSERVED_FILE_NOTE = "no observed file"

OBSERVED_COLUMNS = ["station_code", "station_name", "station_type", "x", "y", "year", "pollutant",
                    "annual_mean_ug_m3", "source"]
RECEPTOR_COLUMNS = ["receptor_id", "x", "y", "height_meters", "source_group", "concentration", "relative_error"]
STATION_COLUMNS = ["station_code", "station_name", "station_type", "x", "y", "year", "pollutant",
                   "observed_annual_mean_ug_m3", "observed_source", "modelled_nox_increment_ug_m3",
                   "in_domain", "note"]


def annual_mean_field(accumulated: np.ndarray, domain: _domain.Domain, group_count: int) -> np.ndarray:
    """``sum_g A[g]`` in ug/m3 as float32, after checking shape and values of ``A``."""
    accumulated = np.asarray(accumulated, dtype=float)
    expected = (group_count, *domain.shape(domain.concentration_cell))
    if accumulated.shape != expected:
        raise ValueError(f"accumulated concentration has shape {accumulated.shape}, expected {expected} "
                         "([source group, row, column] on the concentration grid)")
    invalid = ~np.isfinite(accumulated) | (accumulated < 0)
    if invalid.any():
        raise ValueError(f"accumulated concentration holds {int(invalid.sum())} negative or non-finite values")
    return accumulated.sum(axis=0).astype(np.float32)


def building_cells(heights: np.ndarray, domain: _domain.Domain) -> np.ndarray:
    """True for the concentration cells whose CENTRE lies in a built cell of the flow grid."""
    heights = np.asarray(heights)
    if heights.shape != domain.shape(domain.flow_cell):
        raise ValueError(f"building raster has shape {heights.shape}, expected the flow grid "
                         f"{domain.shape(domain.flow_cell)}")
    x, y = domain.cell_centres(domain.concentration_cell)
    grid_x, grid_y = np.meshgrid(x, y)
    row, column, inside = domain.cell_indices(grid_x, grid_y, domain.flow_cell)
    if not inside.all():
        raise ValueError("concentration cell centres outside the flow grid")
    return heights[row, column] > 0


def area_statistics(field: np.ndarray, domain: _domain.Domain) -> dict:
    """Mean, quantiles and maximum (ug/m3) of the outdoor cells whose centre lies in the evaluation area."""
    x, y = domain.cell_centres(domain.concentration_cell)
    inside = domain.in_evaluation_area(*np.meshgrid(x, y))
    values = field[inside]
    outdoor = values[np.isfinite(values)].astype(float)
    if outdoor.size == 0:
        raise ValueError("no outdoor concentration cell in the evaluation area")
    p10, p50, p90 = np.quantile(outdoor, [0.1, 0.5, 0.9])
    return {"cells": int(values.size), "outdoor_cells": int(outdoor.size),
            "building_cells": int(values.size - outdoor.size), "mean_ug_m3": float(outdoor.mean()),
            "p10_ug_m3": float(p10), "p50_ug_m3": float(p50), "p90_ug_m3": float(p90),
            "maximum_ug_m3": float(outdoor.max())}


def write_esri_ascii(path, field: np.ndarray, domain: _domain.Domain) -> None:
    """ESRI ASCII grid for GIS (with a ``.prj`` beside it). The file starts with the NORTH row."""
    rows, columns = field.shape
    values = np.where(np.isfinite(field), field, NODATA_VALUE)[::-1]
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(f"ncols {columns}\nnrows {rows}\nxllcorner {domain.west}\nyllcorner {domain.south}\n"
                     f"cellsize {domain.concentration_cell}\nNODATA_value {NODATA_VALUE:g}\n")
        np.savetxt(handle, values, fmt="%.7g")
    with open(str(path).rsplit(".", 1)[0] + ".prj", "w", encoding="ascii") as handle:
        handle.write(ProjCrs(_domain.CRS).to_wkt("WKT1_ESRI"))


def read_observed(path) -> pd.DataFrame:
    """The observed annual means; raises on missing columns or unusable numbers."""
    frame = pd.read_csv(path, dtype={"station_code": str})
    missing = [column for column in OBSERVED_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"{path} lacks the columns {missing}")
    for column in ("x", "y", "year", "annual_mean_ug_m3"):
        numbers = pd.to_numeric(frame[column], errors="coerce")
        if not np.isfinite(numbers).all():
            raise ValueError(f"{path}: column {column} holds missing or non-numeric values")
        frame[column] = numbers
    if (frame["annual_mean_ug_m3"] < 0).any():
        raise ValueError(f"{path}: negative annual means")
    return frame


def receptor_annual_means(receptors: pd.DataFrame) -> pd.DataFrame:
    """Modelled increment per receptor: the sum of its source-group contributions (ug/m3)."""
    missing = [column for column in RECEPTOR_COLUMNS if column not in receptors.columns]
    if missing:
        raise ValueError(f"dispersion receptors lack the columns {missing}")
    if not np.isfinite(receptors["concentration"].to_numpy(dtype=float)).all():
        raise ValueError("dispersion receptors hold non-finite concentrations")
    return receptors.groupby("receptor_id", as_index=False).agg(x=("x", "first"), y=("y", "first"),
                                                               concentration=("concentration", "sum"))


def station_table(receptors: pd.DataFrame, observed: pd.DataFrame | None, domain: _domain.Domain) -> tuple:
    """Modelled value beside the observed one per station, and the counts for the report.

    ``observed`` is None without an observed file. Only NOx rows are comparable with the model. A receptor
    matches the station with ``station_code == receptor_id``; raises when the two lie more than
    ``MAXIMUM_STATION_OFFSET_METERS`` apart. No ratio of the two values is formed.
    """
    modelled = receptor_annual_means(receptors).set_index("receptor_id")
    modelled.index = modelled.index.astype(str)
    counts = {"receptors": int(len(modelled)), "observed_rows": 0, "observed_rows_other_pollutant": 0,
              "observed_rows_without_receptor": 0, "receptors_without_observation": 0}
    rows, matched = [], set()
    if observed is not None:
        counts["observed_rows"] = int(len(observed))
        nox = observed[observed["pollutant"].astype(str).str.strip() == "NOx"]
        counts["observed_rows_other_pollutant"] = int(len(observed) - len(nox))
        for entry in nox.itertuples(index=False):
            code = str(entry.station_code)
            value = modelled["concentration"].get(code, np.nan)
            if code in modelled.index:
                receptor = modelled.loc[code]
                offset = float(np.hypot(entry.x - receptor["x"], entry.y - receptor["y"]))
                if offset > MAXIMUM_STATION_OFFSET_METERS:
                    raise ValueError(f"receptor {code} lies {offset:.0f} m from the station of that code (at most "
                                     f"{MAXIMUM_STATION_OFFSET_METERS:.0f} m): check immission_receptor_points")
                matched.add(code)
            else:
                counts["observed_rows_without_receptor"] += 1
            rows.append([code, entry.station_name, entry.station_type, entry.x, entry.y, int(entry.year), "NOx",
                         entry.annual_mean_ug_m3, entry.source, value, bool(domain.contains(entry.x, entry.y)),
                         STATION_NOTE if code in modelled.index else "no modelled receptor"])
    for code, entry in modelled.iterrows():
        if code in matched:
            continue
        counts["receptors_without_observation"] += 1
        note = NO_OBSERVED_FILE_NOTE if observed is None else "no observed NOx value"
        rows.append([code, "", "", entry["x"], entry["y"], np.nan, "NOx", np.nan, "", entry["concentration"],
                     bool(domain.contains(entry["x"], entry["y"])), note])
    return pd.DataFrame(rows, columns=STATION_COLUMNS), counts


def traffic_background_differences(table: pd.DataFrame) -> list:
    """Traffic minus background per year, observed and modelled, only for stations inside the domain.

    Needs exactly one station of type ``traffic`` and one of type ``background`` of that year, both inside
    the domain and both modelled. Empty when that is not the case (ADR-0297 P8).
    """
    usable = table[table["in_domain"] & table["observed_annual_mean_ug_m3"].notna()
                   & table["modelled_nox_increment_ug_m3"].notna()]
    differences = []
    for year, group in usable.groupby("year"):
        kind = group["station_type"].astype(str).str.lower()
        traffic, background = group[kind.str.contains("traffic")], group[kind.str.contains("background")]
        if len(traffic) != 1 or len(background) != 1:
            continue
        differences.append({
            "year": int(year), "traffic_station": traffic["station_code"].iloc[0],
            "background_station": background["station_code"].iloc[0],
            "observed_difference_ug_m3": float(traffic["observed_annual_mean_ug_m3"].iloc[0]
                                               - background["observed_annual_mean_ug_m3"].iloc[0]),
            "modelled_difference_ug_m3": float(traffic["modelled_nox_increment_ug_m3"].iloc[0]
                                               - background["modelled_nox_increment_ug_m3"].iloc[0]),
            "note": STATION_NOTE})
    return differences
