"""synpp stage: annual NOx concentration per source group from a GRAL weather catalogue (#760, ADR-0297).

Inputs: ``braunschweig.immission.meteorology`` (catalogue and hour matching), ``.buildings`` (flow-grid raster)
and ``.sources`` (hourly line sources). GRAL computes one steady concentration field ``C[s, g]`` per weather
situation ``s`` and source group ``g``; the stage accumulates

``A[g] = sum_s w[s, g] * C[s, g]`` with ``w[s, g] = sum_h hour_counts[s, h] * group_hour_factors[g, h] / valid_hours``

so that ``sum_g A[g]`` is the annual mean of the modelled traffic NOx increment.

Outputs in the stage directory: ``accumulated_concentration.npz`` (``concentration`` float32
``[group, row, column]`` ug/m3, row 0 south, and ``groups``) and ``dispersion_report.json``. The result also
holds the receptor table (``relative_error`` is a share, 0.05 = 5 %, and NaN when GRAL gave none) and the
residual of every flow field. All values are MODEL output; nothing is compared with a measurement here.

GRAL is not part of the repository: ``immission_gral_path`` names the folder with ``GRAL.dll`` V26.01, whose
sha256 is checked before anything runs. ``immission_flow_field_store`` is a folder outside the synpp cache for
flow fields and checkpoints (see :mod:`braunschweig.immission.gral_run`).
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import replace

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.immission import domain as _domain
from braunschweig.immission import gral_project as _project
from braunschweig.immission import gral_run as _run

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.dispersion]"

METEOROLOGY_STAGE = "braunschweig.immission.meteorology"
BUILDINGS_STAGE = "braunschweig.immission.buildings"
SOURCES_STAGE = "braunschweig.immission.sources"

ACCUMULATED_FILE_NAME = "accumulated_concentration.npz"
REPORT_FILE_NAME = "dispersion_report.json"

#: sha256 of ``GRAL V2601/GRAL.dll`` of the release zip ``GRAL.V2601.zip`` (GralDispersionModel/GRAL, V26.01).
GRAL_V2601_SHA256 = "2333508cc24c48ee84521c1842c2871de9605e106b8f4605694e80bedca20ffd"

KEY_GRAL_PATH = "immission_gral_path"
KEY_GRAL_SHA256 = "immission_gral_sha256"
KEY_DOTNET = "immission_dotnet_binary"
KEY_STORE = "immission_flow_field_store"
KEY_CHUNK = "immission_situations_per_chunk"
KEY_TIMEOUT = "immission_situation_timeout_seconds"
KEY_KEEP_FIELDS = "immission_keep_situation_fields"
KEY_PARTICLE_RAISE = "immission_maximum_particle_raise_share"
KEY_UNCONVERGED = "immission_maximum_unconverged_hour_share"
KEY_RECEPTOR_ERROR = "immission_target_receptor_error_share"
KEY_RECEPTORS = "immission_receptor_points"
KEY_RECEPTOR_HEIGHT = "immission_receptor_height_meters"

#: Config key of every field of ``gral_project.Settings``; the defaults are the dataclass defaults.
SETTINGS_KEYS = {
    "particles_per_second": "immission_particles_per_second",
    "dispersion_time_seconds": "immission_dispersion_time_seconds",
    "threads": "immission_threads",
    "reproducible": "immission_reproducible",
    "flow_reproducible": "immission_flow_reproducible",
    "slice_height_meters": "immission_slice_height_meters",
    "slice_thickness_meters": "immission_slice_thickness_meters",
    "flow_vertical_cell_meters": "immission_flow_vertical_cell_meters",
    "flow_vertical_stretching": "immission_flow_vertical_stretching",
    "vertical_layers": "immission_vertical_layers",
    "flow_minimum_iterations": "immission_flow_minimum_iterations",
    "flow_maximum_iterations": "immission_flow_maximum_iterations",
    "latitude_degrees": "immission_latitude_degrees",
    "sub_domain_factor": "immission_sub_domain_factor",
    "source_height_meters": "immission_source_height_meters",
}

#: The traffic station DENI075 (Altewiekring), EPSG:25832 (LUEN annual report 2024, table 2.1).
DEFAULT_RECEPTORS = [["DENI075", 605127.0, 5791823.0]]

DEFAULTS = {
    KEY_GRAL_PATH: None,
    KEY_GRAL_SHA256: GRAL_V2601_SHA256,
    KEY_DOTNET: "dotnet",
    KEY_STORE: None,
    KEY_CHUNK: 10,
    #: One flow field of the 9 km2 pilot took 4,803 s at 2,000 iterations on a loaded laptop (ADR-0297).
    KEY_TIMEOUT: 14400,
    KEY_KEEP_FIELDS: False,
    #: The GRAL manual (5.3) advises a new run with more particles above this automatic raise.
    KEY_PARTICLE_RAISE: 0.2,
    #: ASSUMPTION: share of the hours whose flow field may end with a higher residual than after iteration 100.
    KEY_UNCONVERGED: 0.05,
    #: ASSUMPTION (ADR-0297 P3): statistical error of the annual mean at a receptor above which a warning asks for
    #: more particles. A warning and no error, because the computed fields stay usable.
    KEY_RECEPTOR_ERROR: 0.1,
    KEY_RECEPTORS: DEFAULT_RECEPTORS,
    KEY_RECEPTOR_HEIGHT: 3.0,
    **{key: getattr(_project.Settings, field) for field, key in SETTINGS_KEYS.items()},
}

_HELPER_MODULES = (_domain, _project, _run)
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.immission.line_sources",)


def validate(context):
    """synpp validation token over the helper sources."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")


def configure(context):
    context.stage(METEOROLOGY_STAGE)
    context.stage(BUILDINGS_STAGE)
    context.stage(SOURCES_STAGE)
    _domain.configure(context)
    for key, default in DEFAULTS.items():
        context.config(key, default)


def _positive(context, key, whole=False):
    value = context.config(key)
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or value <= 0
            or (whole and value != int(value))):
        raise ValueError(f"{key}={value!r} must be a positive {'whole ' if whole else ''}number")
    return int(value) if whole else float(value)


def binary(context):
    """The checked command of the configured GRAL: ``(command, sha256)``."""
    directory = context.config(KEY_GRAL_PATH)
    if not directory:
        raise ValueError(f"{KEY_GRAL_PATH} is not set: name the folder that holds GRAL.dll of GRAL V26.01 "
                         f"(https://github.com/GralDispersionModel/GRAL/releases)")
    binary = os.path.join(str(directory), "GRAL.dll")
    if not os.path.isfile(binary):
        raise ValueError(f"{KEY_GRAL_PATH}: there is no {binary}")
    digest = synpp_tokens.file_sha256(binary)
    expected = str(context.config(KEY_GRAL_SHA256)).lower()
    if digest != expected:
        raise ValueError(f"{binary} has sha256 {digest}, expected {expected} ({KEY_GRAL_SHA256}): "
                         f"another GRAL version or a changed file")
    return [str(context.config(KEY_DOTNET)), os.path.abspath(binary)], digest


def _receptor_table(context, domain, heights) -> pd.DataFrame:
    """The configured receptors with their status: ``ok``, ``outside_domain`` or ``inside_building``."""
    rows = []
    for entry in context.config(KEY_RECEPTORS):
        if (not isinstance(entry, (list, tuple)) or len(entry) != 3
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v)
                       for v in entry[1:])):
            raise ValueError(f"{KEY_RECEPTORS}: {entry!r} must be [id, x, y] in EPSG:25832 metres")
        identifier, x, y = str(entry[0]), float(entry[1]), float(entry[2])
        status = "ok"
        row, column, inside = domain.cell_indices(x, y, domain.flow_cell)
        if not (inside and x > domain.west and y > domain.south):
            status = "outside_domain"
        elif heights is not None and heights[int(row), int(column)] > 0:
            status = "inside_building"
        if status != "ok":
            logger.warning("%s receptor %s (%.1f, %.1f) is %s: no value", _LOG_TAG, identifier, x, y, status)
        rows.append({"receptor_id": identifier, "x": x, "y": y, "status": status})
    table = pd.DataFrame(rows, columns=["receptor_id", "x", "y", "status"])
    if table["receptor_id"].duplicated().any():
        raise ValueError(f"{KEY_RECEPTORS}: the ids must be unique")
    return table


def _checked_weather(meteorology) -> tuple:
    """``(situations in number order, hour_counts [situation, hour of day])`` of the meteorology stage."""
    situations = meteorology["situations"].sort_values("situation").reset_index(drop=True)
    count = len(situations)
    if not np.array_equal(situations["situation"].to_numpy(), np.arange(1, count + 1)):
        raise ValueError(f"{_LOG_TAG} situations must be numbered 1..{count}: GRAL numbers them by position")
    hour_counts = np.asarray(meteorology["hour_counts"], dtype=float)
    valid_hours = meteorology["valid_hours"]
    if hour_counts.shape != (count, 24) or valid_hours <= 0 or not np.isclose(hour_counts.sum(), valid_hours):
        raise ValueError(f"{_LOG_TAG} hour_counts {hour_counts.shape} must be [{count}, 24] and add up to "
                         f"valid_hours={valid_hours}")
    return situations, hour_counts


def flow_catalogue(context, digest, meteorology, buildings) -> tuple:
    """``(catalogue, building heights, built flow cells)`` with everything a flow field depends on.

    The catalogue has no sources, receptors or weights yet: ``execute`` adds them, and
    ``scripts/compute_immission_flow_fields.py`` computes the flow fields without them. Both take the catalogue
    from here, so a field computed ahead carries the fingerprint the stage looks for.
    """
    domain = _domain.read(context)
    _project.check_domain(domain)
    settings = _project.Settings(**{field: context.config(key) for field, key in SETTINGS_KEYS.items()})
    with np.load(os.path.join(context.path(BUILDINGS_STAGE), buildings["height_path"])) as data:
        heights = np.asarray(data["height_meters"], dtype=float)
    if heights.shape != domain.shape(domain.flow_cell):
        raise ValueError(f"{_LOG_TAG} building raster {heights.shape} is not the flow grid "
                         f"{domain.shape(domain.flow_cell)}")
    building_text, built_cells = None, 0
    if buildings["enabled"]:
        building_text, built_cells = _project.buildings_text(heights, domain)
        building_text = building_text or None
    if building_text is None:
        logger.info("%s no buildings (enabled=%s): GRAL computes no microscale flow field", _LOG_TAG,
                    buildings["enabled"])
    situations, hour_counts = _checked_weather(meteorology)
    catalogue = _run.Catalogue(
        domain=domain, settings=settings, sources=None,
        meteo_header=_project.meteo_header(meteorology["anemometer_height_meters"],
                                           meteorology["sector_width_degrees"]),
        meteo_lines=[_project.meteo_line(row.wind_direction_degrees, row.wind_speed_meters_per_second,
                                         row.stability_class) for row in situations.itertuples()],
        roughness_meters=float(meteorology["surface_roughness_meters"]), buildings=building_text, receptors=[],
        receptor_height_meters=_positive(context, KEY_RECEPTOR_HEIGHT), weights=None,
        hour_shares=hour_counts.sum(axis=1) / meteorology["valid_hours"], gral_sha256=digest)
    return catalogue, heights, built_cells


def _weights(meteorology, factors, groups, active_groups):
    """``w[s, g]`` for the emitting groups."""
    _, hour_counts = _checked_weather(meteorology)
    factors = np.asarray(factors, dtype=float)
    if factors.shape != (len(groups), 24) or not np.isfinite(factors).all() or (factors < 0).any():
        raise ValueError(f"{_LOG_TAG} group_hour_factors must be [{len(groups)}, 24], finite and not negative")
    rows = [groups.index(group) for group in active_groups]
    return hour_counts @ factors[rows].T / meteorology["valid_hours"]


def _annual_mean_errors(table: pd.DataFrame) -> dict:
    """GRAL's statistical error of the sum over the source groups per receptor, as shares of that sum.

    ``independent``: the errors of the groups add in quadrature (their particles are different ones);
    ``not_cancelling``: they add up, the upper bound. ``without_error_share`` is the part of the concentration
    from groups without an estimate, which both leave out.
    """
    result = {}
    for receptor, part in table.groupby("receptor_id"):
        total = part["concentration"].sum()
        if not total > 0:
            result[receptor] = None
            continue
        known = part[part["relative_error"].notna()]
        absolute = known["concentration"] * known["relative_error"]
        result[receptor] = {
            "independent": float(np.sqrt((absolute ** 2).sum()) / total),
            "not_cancelling": float(absolute.sum() / total),
            "without_error_share": float(1.0 - known["concentration"].sum() / total)}
    return result


def execute(context):
    started = time.monotonic()
    command, digest = binary(context)
    store = context.config(KEY_STORE)
    if not store:
        raise ValueError(f"{KEY_STORE} is not set: name a folder outside the synpp cache for flow fields and "
                         f"checkpoints")
    meteorology = context.stage(METEOROLOGY_STAGE)
    buildings = context.stage(BUILDINGS_STAGE)
    emissions = context.stage(SOURCES_STAGE)
    flow, heights, built_cells = flow_catalogue(context, digest, meteorology, buildings)
    domain, settings = flow.domain, flow.settings

    groups = [int(group) for group in emissions["groups"]]
    unknown = sorted(set(emissions["segments"]["source_group"]) - set(groups))
    if unknown:
        raise ValueError(f"{_LOG_TAG} segments name the source groups {unknown} that are not in 'groups'")
    sources = _project.line_sources(emissions["segments"], domain, settings.source_height_meters)
    silent = [group for group in groups if group not in sources.groups]
    if silent:
        logger.warning("%s %d of %d source groups emit nothing (concentration 0): %s", _LOG_TAG, len(silent),
                       len(groups), silent)
    weights = _weights(meteorology, emissions["group_hour_factors"], groups, sources.groups)
    receptors = _receptor_table(context, domain, heights if flow.buildings else None)
    usable = receptors[receptors["status"] != "outside_domain"]

    from braunschweig.immission.line_sources import emission_share_inside_buildings
    share_in_buildings = float(emission_share_inside_buildings(
        emissions["segments"], emissions["group_hour_factors"], heights, domain))

    catalogue = replace(flow, sources=sources, weights=weights,
                        receptors=[(float(row.x), float(row.y)) for row in usable.itertuples()])
    keep = context.config(KEY_KEEP_FIELDS)
    if not isinstance(keep, bool):
        raise ValueError(f"{KEY_KEEP_FIELDS}={keep!r} must be true or false")
    unconverged = context.config(KEY_UNCONVERGED)
    if isinstance(unconverged, bool) or not isinstance(unconverged, (int, float)) or not 0 <= unconverged <= 1:
        raise ValueError(f"{KEY_UNCONVERGED}={unconverged!r} must be a share in [0, 1]")
    target = _positive(context, KEY_RECEPTOR_ERROR)
    options = _run.Options(
        command=command, store=os.path.abspath(str(store)), work_directory=os.path.abspath(context.path()),
        situations_per_chunk=_positive(context, KEY_CHUNK, whole=True),
        situation_timeout_seconds=_positive(context, KEY_TIMEOUT), keep_situation_fields=keep,
        maximum_particle_raise_share=_positive(context, KEY_PARTICLE_RAISE),
        maximum_unconverged_hour_share=float(unconverged))
    result = _run.run_catalogue(catalogue, options)

    concentration = np.zeros((len(groups),) + domain.shape(domain.concentration_cell), dtype=np.float32)
    for position, group in enumerate(sources.groups):
        concentration[groups.index(group)] = result["concentration"][position]
    np.savez_compressed(os.path.join(context.path(), ACCUMULATED_FILE_NAME), concentration=concentration,
                        groups=np.array(groups))

    # Receptors without a value (outside the domain or in a building) are listed with their status in the report
    # and are not part of the result table, which holds finite concentrations only.
    height = float(context.config(KEY_RECEPTOR_HEIGHT))
    rows = []
    for position, receptor in enumerate(usable.itertuples()):
        if receptor.status != "ok":
            continue
        for group in groups:
            value, error = 0.0, np.nan  # a group without emission
            if group in sources.groups:
                j = sources.groups.index(group)
                value, error = result["receptor"][j, position], result["receptor_error"][j, position]
            rows.append({"receptor_id": receptor.receptor_id, "x": receptor.x, "y": receptor.y,
                         "height_meters": height, "source_group": group, "concentration": float(value),
                         "relative_error": float(error)})
    receptor_result = pd.DataFrame(rows, columns=["receptor_id", "x", "y", "height_meters", "source_group",
                                                  "concentration", "relative_error"])

    residuals = pd.DataFrame(result["records"], columns=["situation", "iterations", "residual", "converged",
                                                         "sha256", "flow_field"])
    residual = pd.to_numeric(residuals["residual"])
    fields = {name: int((residuals["flow_field"] == name).sum()) for name in ("computed", "reused", "none")}
    above_stop = (residual >= _run.GRAL_STOP_RESIDUAL).to_numpy()
    total = len(residuals)
    logger.info("%s flow fields: %d reused, %d computed, %d none (of %d situations); %d above GRAL's stop "
                "residual %.3f (%.1f%% of the hours)", _LOG_TAG, fields["reused"], fields["computed"],
                fields["none"], total, int(above_stop.sum()), _run.GRAL_STOP_RESIDUAL,
                100 * catalogue.hour_shares[above_stop].sum())
    errors = receptor_result["relative_error"]
    annual_errors = _annual_mean_errors(receptor_result)
    too_uncertain = sorted(name for name, error in annual_errors.items()
                           if error is not None and error["independent"] > target)
    if too_uncertain:
        logger.warning("%s statistical error of the annual mean above %.0f%% at %s: raise %s", _LOG_TAG, 100 * target,
                       too_uncertain, SETTINGS_KEYS["particles_per_second"])
    # Groups without an estimate count as error 0 above, so a receptor that holds some is not shown to be within
    # the target.
    unknown_error = sorted(name for name, error in annual_errors.items()
                           if error is not None and error["without_error_share"] > 1e-9 and name not in too_uncertain)
    if unknown_error:
        logger.warning("%s GRAL gave no statistical error for a part of the concentration at %s: whether the annual "
                       "mean is within %.0f%% is unknown", _LOG_TAG, unknown_error, 100 * target)
    report = {
        "gral_sha256": digest, "domain": domain.as_dict(), "settings": settings.__dict__,
        "situations": total, "source_groups": groups, "source_groups_without_emission": silent,
        "segments_written": sources.segment_count,
        "segments_dropped_zero_emission": sources.dropped_zero_emission,
        "segments_dropped_below_1_mm": sources.dropped_too_short,
        "emission_of_all_groups_as_written_kg_per_hour": sources.total_emission_kg_per_hour,
        "emission_share_on_segments_in_building_cells": share_in_buildings,
        "built_flow_cells": built_cells,
        "gral_log_per_chunk": result["figures"],
        "maximum_particle_raise_share": max(f["particle_raise_share"] for f in result["figures"]),
        # Files whose south-west corner cell shows particles with a NaN position (gral_project.replace_corner_cell).
        "concentration_files": sum(f["concentration_files"] for f in result["figures"]),
        "concentration_files_with_lost_particles": sum(f["files_with_lost_particles"] for f in result["figures"]),
        "chunks_computed": result["chunks_computed"], "chunks_resumed": result["chunks_resumed"],
        "flow_fields": fields,
        # One value over the sha256 of all flow fields in the order of the situations.
        "flow_fields_sha256": (_run.fingerprint(residuals["sha256"].tolist())
                               if residuals["sha256"].notna().all() else None),
        "flow_fields_above_stop_residual": int(above_stop.sum()),
        "flow_fields_above_stop_residual_hour_share": float(catalogue.hour_shares[above_stop].sum()),
        # GRAL's own report: the residual after the last iteration is above the one after iteration 100.
        "flow_fields_reported_not_converged": residuals.loc[residuals["converged"].eq(False), "situation"].tolist(),
        "flow_fields_reported_not_converged_hour_share": result["unconverged_hour_share"],
        "flow_field_residual_maximum": None if residual.isna().all() else float(residual.max()),
        "receptors": receptors.to_dict("records"),
        "receptor_statistical_error": (
            "not available" if errors.notna().sum() == 0 else
            {"maximum_share_of_one_group": float(errors.max()), "values_without": int(errors.isna().sum())}),
        "receptor_statistical_error_of_the_annual_mean": annual_errors,
        "receptors_above_the_target_error": too_uncertain,
        "receptors_with_an_unknown_error": unknown_error,
        "receptor_target_error_share": target,
        "flow_field_records": residuals.astype(object).where(residuals.notna(), None).to_dict("records"),
        "receptor_statistical_error_problems": result["receptor_error_problems"],
        "run_directory": result["run_directory"],
        "runtime_seconds": round(time.monotonic() - started, 1),
    }
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    return {"accumulated_path": ACCUMULATED_FILE_NAME, "receptors": receptor_result, "groups": groups,
            "residuals": residuals}
