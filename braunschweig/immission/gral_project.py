"""GRAL V26.01 file formats: write a project folder, read its concentration and receptor files (#760, ADR-0297).

Every format detail here was read in the GRAL V26.01 C# source (``GralDispersionModel/GRAL``, tag ``V26.01``);
the class that parses or writes it is named beside each function. GRAL reads no coordinate system: all
coordinates are plain metres of :mod:`braunschweig.immission.domain` (EPSG:25832). All numbers are written
with invariant decimals (dot), which GRAL converts to the separator of the operating system.

Facts that shape the writers:

* ``InitGralBorders`` truncates the west and south border to integers, and ``WriteConcentrationData`` writes
  cell centres rounded to whole metres. The domain borders must therefore be whole metres and the
  concentration cell at least 2 m.
* Buildings are written as ``buildings.dat`` (cell centres), NOT as ``BuildingsRaster.dat``: GRAL V26.01
  reads the raster and logs its blocked cells, but never sets ``BuildingsExist`` on that path, so it computes
  no microscale flow field and ignores the buildings without any problem report (read in ``ReadBuildings.cs``
  and measured, 2026-12-23; the same code also fills the array from index 0 while GRAL counts from 1).
  GRAL snaps every building height to its vertical grid (``building_heights.txt``).
* ``ReadLineSources`` drops a segment silently when an end point lies on or outside the border, and a segment
  shorter than 1 mm. Both are handled here, so the segment count GRAL logs can be compared exactly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

from braunschweig.immission.domain import Domain

MAXIMUM_SOURCE_GROUP = 99
#: ``ReadGRALGeb`` accepts up to 9 slices; the pilot writes one.
SLICE_NUMBER = 1
#: ``ReadLineSources`` drops shorter segments.
MINIMUM_SEGMENT_LENGTH_METERS = 0.001
#: Below this cell size the whole-metre rounding of ``.con`` coordinates is no longer unambiguous.
MINIMUM_CONCENTRATION_CELL_METERS = 2.0

#: ``ProgramWriters.WriteConcentrationData``: int32 header -1, then records of non-zero cells.
_CON_HEADER = -1
_CON_RECORD = np.dtype([("x", "<i4"), ("y", "<i4"), ("concentration", "<f4")])

#: ``Program.Main`` writes this file into the project folder; ``ReadGRALGeometries`` reads it from there.
GEOMETRY_FILE_NAME = "GRAL_geometries.txt"
RECEPTOR_CONCENTRATION_FILE_NAME = "ReceptorConcentrations.dat"
RECEPTOR_ERROR_FILE_NAME = "Receptor_Timeseries_Transient.txt"
PROBLEM_REPORT_FILE_NAME = "Problemreport_GRAL.txt"


@dataclass(frozen=True)
class Settings:
    """Run settings of one GRAL project; the stage fills them from its ``immission_*`` keys."""

    particles_per_second: int = 100
    dispersion_time_seconds: int = 3600
    threads: int = 8
    #: Of the dispersion: fixed random numbers, so the same flow field gives the same concentrations up to the
    #: order in which the threads add them up (below 1e-5 relative in the real-GRAL test).
    reproducible: bool = True
    #: Of the flow pass: GRAL then solves the wind on ONE thread (PrognosticFlowfield.cs). Off by default: the
    #: parallel solver differs by about the 0.01 m/s step of the stored field (measured), and the stored field is
    #: the fixed input of every dispersion.
    flow_reproducible: bool = False
    slice_height_meters: float = 3.0
    slice_thickness_meters: float = 2.0
    flow_vertical_cell_meters: float = 2.0
    flow_vertical_stretching: float = 1.01
    vertical_layers: int = 40
    flow_minimum_iterations: int = 100
    #: Above GRAL's own default of 500, which left the concentrations 14 % too low with the real buildings; 4,000 change
    #: the area mean by less than 1 % (measured, ADR-0297 P5).
    flow_maximum_iterations: int = 2000
    latitude_degrees: float = 52.3
    sub_domain_factor: int = 15
    #: ASSUMPTION: traffic emits close to the road; with vertical-extent code 0 GRAL spreads it over 3 m from here.
    source_height_meters: float = 0.5

    def __post_init__(self):
        integers = ("particles_per_second", "dispersion_time_seconds", "threads", "vertical_layers",
                    "flow_minimum_iterations", "flow_maximum_iterations", "sub_domain_factor")
        for name, value in self.__dict__.items():
            if name in ("reproducible", "flow_reproducible"):
                if not isinstance(value, bool):
                    raise ValueError(f"GRAL settings: {name}={value!r} must be true or false")
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or value <= 0:
                raise ValueError(f"GRAL settings: {name}={value!r} must be a positive number")
            if name in integers and value != int(value):
                raise ValueError(f"GRAL settings: {name}={value!r} must be a whole number")
        # PrognosticFlowfield prints the residual every 100 iterations and reports no convergence when the last
        # one is above the first: with a maximum of 100 it compares a value with itself, off the hundreds a part sum.
        if (self.flow_minimum_iterations % 100 or self.flow_maximum_iterations % 100
                or not self.flow_minimum_iterations <= self.flow_maximum_iterations
                or self.flow_maximum_iterations < 200):
            raise ValueError("GRAL settings: the flow iterations need multiples of 100 with minimum <= maximum and "
                             f"maximum >= 200, got {self.flow_minimum_iterations} and {self.flow_maximum_iterations}")
        # ReadInDat silently raises a smaller factor to 15.
        if self.sub_domain_factor < 15:
            raise ValueError(f"GRAL settings: sub_domain_factor={self.sub_domain_factor} must be at least 15")


@dataclass(frozen=True)
class Sources:
    """``line.dat`` rows as arrays, plus what GRAL's log must report back for them."""

    text: str
    groups: tuple  # the source groups that emit, ascending
    segment_count: int
    total_emission_kg_per_hour: float
    dropped_zero_emission: int
    dropped_too_short: int
    segment_emissions_kg_per_hour: np.ndarray  # as written, one per segment

    def particle_raise_share(self, settings: Settings) -> float:
        """The share of particles GRAL adds because every segment gets a minimum (``TeilchenAufteilung.cs``)."""
        count = self.segment_count
        minimum = 16 if count < 2000 else 8 if count < 10000 else 5
        configured = settings.particles_per_second * settings.dispersion_time_seconds
        wanted = configured * self.segment_emissions_kg_per_hour / self.segment_emissions_kg_per_hour.sum()
        return float(np.maximum(np.rint(wanted), minimum).sum() / configured - 1.0)


def check_domain(domain: Domain) -> None:
    """Raise when GRAL cannot represent the domain exactly."""
    for name, value in zip(("west", "south", "east", "north"), domain.bounds):
        if value != int(value):
            raise ValueError(f"GRAL: the {name} border {value} must be a whole metre (GRAL truncates it)")
    if domain.concentration_cell < MINIMUM_CONCENTRATION_CELL_METERS:
        raise ValueError(f"GRAL: concentration cell {domain.concentration_cell} m is below "
                         f"{MINIMUM_CONCENTRATION_CELL_METERS} m (result coordinates are whole metres)")


def line_sources(segments, domain: Domain, source_height_meters: float) -> Sources:
    """``line.dat`` of the segments (``ReadLinieSources.cs``: comma separated, emission in column 14, kg/(h km)).

    ``segments`` has ``source_group, x1, y1, x2, y2, width_meters, emission_kg_per_hour_km``. Rows without
    emission are left out, because GRAL gives every written segment a minimum number of particles.
    """
    group = segments["source_group"].to_numpy()
    values = {name: segments[name].to_numpy(dtype=float) for name in
              ("x1", "y1", "x2", "y2", "width_meters", "emission_kg_per_hour_km")}
    if len(segments) == 0:
        raise ValueError("GRAL: there is no line source")
    for name, array in values.items():
        if not np.isfinite(array).all():
            raise ValueError(f"GRAL: line sources hold a non-finite {name}")
    rate = values["emission_kg_per_hour_km"]
    if (rate < 0).any():
        raise ValueError(f"GRAL: {int((rate < 0).sum())} line sources have a negative emission rate")
    if (values["width_meters"] <= 0).any():
        raise ValueError("GRAL: line sources need a positive width")
    if not np.all((group == np.floor(group)) & (group >= 1) & (group <= MAXIMUM_SOURCE_GROUP)):
        raise ValueError(f"GRAL: source groups must be whole numbers 1..{MAXIMUM_SOURCE_GROUP}")
    # Written with 3 decimals; test the written values, GRAL compares strictly.
    x = np.round(np.stack([values["x1"], values["x2"]]), 3)
    y = np.round(np.stack([values["y1"], values["y2"]]), 3)
    outside = ~((x > domain.west) & (x < domain.east) & (y > domain.south) & (y < domain.north)).all(axis=0)
    if outside.any():
        raise ValueError(f"GRAL: {int(outside.sum())} line sources have an end point on or outside the domain "
                         f"border; GRAL would drop them silently")
    length = np.hypot(x[1] - x[0], y[1] - y[0])
    emitting = rate > 0
    long_enough = length > MINIMUM_SEGMENT_LENGTH_METERS
    keep = np.flatnonzero(emitting & long_enough)
    if keep.size == 0:
        raise ValueError("GRAL: no line source with a positive emission and a length above 1 mm")
    rate_text = [f"{value:.9g}" for value in rate[keep]]
    total = float(np.sum(rate[keep] * length[keep]) * 0.001)
    written = float(np.sum(np.asarray(rate_text, dtype=float) * length[keep]) * 0.001)
    if abs(written - total) > 1e-6 * total:
        raise ValueError(f"GRAL: writing line.dat changes the emission by {abs(written - total) / total:.2e}")
    header = ["Line sources written by braunschweig.immission (#760), EPSG:25832"] * 4
    header.append("name,section,sourcegroup,x1,y1,z1,x2,y2,z2,width,vertical_extent,length_km,--,"
                  "emission[kg/(h km)],--,--,--,--,--")
    z = f"{source_height_meters:g}"
    rows = [f"L{i},{n},{int(group[i])},{x[0, i]:.3f},{y[0, i]:.3f},{z},{x[1, i]:.3f},{y[1, i]:.3f},{z},"
            f"{values['width_meters'][i]:.2f},0,{length[i] / 1000:.6f},0,{rate_text[n]},0,0,0,0,0"
            for n, i in enumerate(keep)]
    return Sources(
        text="\n".join(header + rows) + "\n",
        groups=tuple(int(value) for value in np.unique(group[keep])),
        segment_count=int(keep.size),
        total_emission_kg_per_hour=written,
        dropped_zero_emission=int((~emitting).sum()),
        dropped_too_short=int((emitting & ~long_enough).sum()),
        segment_emissions_kg_per_hour=np.asarray(rate_text, dtype=float) * length[keep] * 0.001)


def meteo_header(anemometer_height_meters: float, sector_width_degrees: float) -> str:
    """First line of ``meteopgt.all`` (``Input_pgt.cs``): height, flag, sector width.

    Flag 1: the direction is taken as given. Flag 0 would draw a random direction within the sector.
    """
    return f"{float(anemometer_height_meters):g},1,{float(sector_width_degrees):g}"


def meteo_line(wind_direction_degrees: float, wind_speed: float, stability_class: int) -> str:
    """One situation without its frequency: direction FROM in units of 10 degrees, m/s, class 1..7."""
    if not (np.isfinite(wind_direction_degrees) and 0 <= wind_direction_degrees <= 360):
        raise ValueError(f"GRAL: wind direction {wind_direction_degrees} is not within 0..360 degrees")
    if not (np.isfinite(wind_speed) and wind_speed > 0):
        raise ValueError(f"GRAL: wind speed {wind_speed} must be positive")
    if stability_class != int(stability_class) or not 1 <= stability_class <= 7:
        raise ValueError(f"GRAL: stability class {stability_class} is not 1..7")
    return f"{float(wind_direction_degrees) / 10:g},{float(wind_speed):.4f},{int(stability_class)}"


def buildings_text(heights: np.ndarray, domain: Domain) -> tuple:
    """``buildings.dat`` (``ReadBuildingsFlat``): one row ``x,y,z0,height`` per built flow cell, at its centre.

    ``heights`` is ``[row, column]`` on the flow grid, row 0 south, metres above ground, 0 = no building.
    Returns ``(text, built cells)``.
    """
    heights = np.asarray(heights, dtype=float)
    if heights.shape != domain.shape(domain.flow_cell):
        raise ValueError(f"GRAL: building raster shape {heights.shape} is not the flow grid "
                         f"{domain.shape(domain.flow_cell)}")
    if not np.isfinite(heights).all() or (heights < 0).any():
        raise ValueError("GRAL: building heights must be finite and not negative")
    x, y = domain.cell_centres(domain.flow_cell)
    rows, columns = np.nonzero(heights > 0)
    text = "".join(f"{x[c]:.3f},{y[r]:.3f},0,{heights[r, c]:.2f}\n" for r, c in zip(rows, columns))
    return text, int(rows.size)


def receptor_text(receptors: list, height_meters: float) -> str:
    """``Receptor.dat`` (``Input_rez.cs``): the number, then ``id,x,y,z,name``; names are positions R1.."""
    lines = [str(len(receptors))]
    lines += [f"{i},{float(x):.3f},{float(y):.3f},{float(height_meters):g},R{i}"
              for i, (x, y) in enumerate(receptors, start=1)]
    return "\n".join(lines) + "\n"


def project_files(*, domain: Domain, settings: Settings, sources: Sources, header: str,
                  meteo_lines: list, roughness_meters: float, buildings: str | None,
                  receptors: list, receptor_height_meters: float) -> dict:
    """``{file name: text}`` of every input file of one GRAL project, except the path of the flow fields.

    ``meteo_lines`` are all situations of the catalogue (GRAL numbers results by their position);
    ``buildings`` is the ``buildings.dat`` text or None for a run without buildings (then GRAL computes
    no microscale flow field and stores none); ``receptors`` are ``(x, y)`` pairs inside the domain.
    """
    check_domain(domain)
    rows, columns = domain.shape(domain.concentration_cell)
    files = {}
    write = files.__setitem__

    # ReadGeometryAndDomains.ReadGRALGeb
    write("GRAL.geb", "".join(f"{value} !{comment}\n" for value, comment in (
        (f"{domain.flow_cell:g}", "flow cell size x [m]"),
        (f"{domain.flow_cell:g}", "flow cell size y [m]"),
        (f"{settings.flow_vertical_cell_meters:g},{settings.flow_vertical_stretching:g}", "flow dz [m], stretching"),
        (columns, "concentration cells x"),
        (rows, "concentration cells y"),
        (SLICE_NUMBER, "number of horizontal slices"),
        (",".join(str(group) for group in sources.groups) + ",", "source groups"),
        (int(domain.west), "west [m]"), (int(domain.east), "east [m]"),
        (int(domain.south), "south [m]"), (int(domain.north), "north [m]"))))
    # ReadInDat.cs: line positions matter.
    write("in.dat", "".join(f"{value} \t ! {comment}\n" for value, comment in (
        (int(settings.particles_per_second), "particles per second"),
        (int(settings.dispersion_time_seconds), "dispersion time [s]"),
        (1, "steady state"),
        (4, "meteorology from meteopgt.all"),
        (1 if receptors else 0, "receptor points"),
        (f"{roughness_meters:g}", "surface roughness [m]"),
        (f"{settings.latitude_degrees:g}", "latitude"),
        ("N", "meandering on"),
        ("NOx", "pollutant (unused, see Pollutant.txt)"),
        (f"{settings.slice_height_meters:g},", "slice heights [m]"),
        (f"{settings.slice_thickness_meters:g}", "slice thickness [m]"),
        (1, "first weather situation"),
        (f"{2 if buildings else 0},{int(settings.sub_domain_factor)}", "buildings: 2 prognostic, sub-domain factor"),
        (-2, "write building_heights.txt"),
        ("not compressed", "result files"),
        ("nokeystroke", "never wait for a key"),
        ("ASCiiResults 0", "no ASCII results"),
        (0, "adaptive roughness off"),
        (0, "sub-domain radius around sources off"),
        (0, "online functions off"),
        (0, "AVX512 off"),
        (1 if settings.reproducible else 0, "reproducible mode"))))
    write("Pollutant.txt", "NOx\n0\t ! wet deposition cW\n0\t ! wet deposition alphaW\n0\t ! decay rate\n")
    write("Max_Proc.txt", f"{int(settings.threads)}\n")
    write("micro_vert_layers.txt", f"{int(settings.vertical_layers)}\n")
    write("Integrationtime.txt", f"{int(settings.flow_minimum_iterations)}\n{int(settings.flow_maximum_iterations)}\n")
    share = 1000.0 / len(meteo_lines)  # the frequency column is not used in steady state
    write("meteopgt.all", "\n".join([header, "direction,speed,class,frequency"]
                                    + [f"{line},{share:.4f}" for line in meteo_lines]) + "\n")
    write("line.dat", sources.text)
    if receptors:
        write("Receptor.dat", receptor_text(receptors, receptor_height_meters))
    if buildings:
        write("buildings.dat", buildings)
        # GFFWrite.cs: written only with GRAL_FlowFields.txt; first line = compression mode 0.
        write("GRAL_FlowFields.txt", "0\n")
    return files


def write_project(directory, files: dict, flow_field_directory) -> None:
    """Write ``project_files`` into the existing, empty ``directory``; flow fields go to ``flow_field_directory``."""
    for name, text in files.items():
        with open(os.path.join(directory, name), "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
    if "buildings.dat" in files:
        # ReadMax_Proc.ReadGFFFilePath: a directory that does not exist falls back to the project folder.
        with open(os.path.join(directory, "GFF_FilePath.txt"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(str(flow_field_directory) + "\n")


def con_file_name(situation: int, group: int) -> str:
    """``SSSSS-LGG.con`` with slice L = 1 (``Write2DConcentrations``)."""
    return f"{situation:05d}-{SLICE_NUMBER}{group:02d}.con"


def read_con(path, domain: Domain) -> np.ndarray:
    """One concentration file as ``[row, column]`` (row 0 south) on the concentration grid, ug/m3.

    ``x, y`` in the file are the CENTRES of the cells in absolute metres, rounded to whole metres
    (``WriteConcentrationData``: ``i * dx - dx / 2 + west``); only non-zero cells are listed.

    The south-west corner cell ``[0, 0]`` may be NaN and is returned as GRAL wrote it: see
    :func:`replace_corner_cell`.
    """
    with open(path, "rb") as handle:
        content = handle.read()
    if len(content) < 4 or int.from_bytes(content[:4], "little", signed=True) != _CON_HEADER \
            or (len(content) - 4) % _CON_RECORD.itemsize:
        raise ValueError(f"GRAL: {path} is not an uncompressed concentration file")
    records = np.frombuffer(content, dtype=_CON_RECORD, offset=4)
    cell = domain.concentration_cell
    field = np.zeros(domain.shape(cell), dtype=np.float32)
    column = np.floor((records["x"] - domain.west) / cell).astype(int)
    row = np.floor((records["y"] - domain.south) / cell).astype(int)
    if records.size:
        if row.min() < 0 or column.min() < 0 or row.max() >= field.shape[0] or column.max() >= field.shape[1]:
            raise ValueError(f"GRAL: {path} holds cells outside the domain")
        if np.unique(row * field.shape[1] + column).size != records.size:
            raise ValueError(f"GRAL: {path} names a cell twice")
        lost = np.isnan(records["concentration"]) & (row == 0) & (column == 0)
        if not np.isfinite(records["concentration"][~lost]).all() or (records["concentration"] < 0).any():
            raise ValueError(f"GRAL: {path} holds a negative or non-finite concentration")
    field[row, column] = records["concentration"]
    return field


def replace_corner_cell(field: np.ndarray) -> bool:
    """Replace the south-west corner cell ``[0, 0]`` by the mean of its three neighbours, in place.

    GRAL collects lost particles there: ``Zeitschleife.cs`` never tests a position for NaN, and the integer cast
    turns such a position into cell 0. Until GRAL removes the particle it adds to that cell, mostly a finite amount
    that cannot be told from a real one, so the value is never used. Returns whether it looks spoilt: NaN, or above
    both the mean of the field and twice the highest value of the surrounding 10 x 10 cells (ASSUMPTION, a
    diagnosis only; a lost particle that adds little is not noticed).
    """
    corner = float(field[0, 0])
    field[0, 0] = (float(field[0, 1]) + float(field[1, 0]) + float(field[1, 1])) / 3.0
    surrounding = field[:10, :10].copy()
    surrounding[0, 0] = 0.0
    return bool(np.isnan(corner) or corner > max(2.0 * float(surrounding.max()), float(field.mean())))


def read_receptor_concentrations(path, situations, groups: int, receptors: int) -> np.ndarray:
    """``[situation, group, receptor]`` of the listed situation numbers, ug/m3.

    ``WriteReceptorConcentrations``: 6 header lines, then line ``n`` holds situation ``n``, tab separated,
    with the source group as the OUTER index (the order of ``GRAL.geb``).
    """
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = handle.read().splitlines()[6:]
    values = np.empty((len(situations), groups, receptors))
    for position, situation in enumerate(situations):
        cells = lines[situation - 1].split() if situation <= len(lines) else []
        if len(cells) != groups * receptors:
            raise ValueError(f"GRAL: {path} holds {len(cells)} instead of {groups * receptors} values "
                             f"for situation {situation}")
        values[position] = np.array([float(cell.replace(",", ".")) for cell in cells]).reshape(groups, receptors)
        if not np.isfinite(values[position]).all() or (values[position] < 0).any():
            raise ValueError(f"GRAL: {path} holds a negative or non-finite concentration for situation {situation}")
    return values


def read_receptor_errors(path, groups: int, receptors: int) -> np.ndarray:
    """``[group, receptor]`` estimated statistical error as a share (0.05 = 5 %), NaN for ``NA``.

    ``WriteReceptorTimeseries(1)``: UTF-16, decimal separator of the operating system, one line
    ``Est. statistical error [%] ...`` over all situations of the process, with the RECEPTOR as the outer
    index. Raises ``ValueError`` when the line is missing or has another shape.
    """
    with open(path, encoding="utf-16") as handle:
        lines = [line for line in handle.read().splitlines() if line.startswith("Est. statistical error")]
    if len(lines) != 1:
        raise ValueError(f"{len(lines)} statistical-error lines")
    cells = [cell for cell in lines[0].split("\t")[1:] if cell.strip()]
    if len(cells) != groups * receptors:
        raise ValueError(f"{len(cells)} error values instead of {groups * receptors}")
    values = [np.nan if cell.strip() == "NA" else float(cell.strip().rstrip("%").replace(",", ".")) / 100
              for cell in cells]
    return np.array(values).reshape(receptors, groups).T
