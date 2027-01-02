"""synpp stage: home exposure of the residents to the traffic NOx increment by person group (#760, ADR-0297 P7).

Post-run and read-only on the run archive and the concentration field. Residents, homes and person groups are
those of the indicator stages (``braunschweig.indicators``): income quintile limits come from ALL residents of
the study area, then the residents whose home lies in the evaluation area are selected, so the domain
residents are a named, selected subset of each quintile.

Writes ``home_exposure_by_group.csv`` and ``exposure_report.json`` into its stage directory. Person counts are
persons of the synthetic population in the archive (NOT scaled by the sample size, which the report states).
Raises when the share of evaluated residents without a value exceeds
``immission_maximum_homes_without_value_share``, over all of them or within one group of at least
``immission_minimum_group_persons`` evaluated residents: a gap in one group would distort the comparison of groups.
"""
from __future__ import annotations

import json
import logging
import math
import os

import numpy as np

from braunschweig import synpp_tokens
from braunschweig.analysis import matsim_archive as _matsim_archive
from braunschweig.emissions import inputs as _emissions_inputs
from braunschweig.immission import domain as _domain
from braunschweig.immission import home_exposure as _home_exposure
from braunschweig.indicators import archive_tables as _tables
from braunschweig.indicators import groups as _groups

logger = logging.getLogger(__name__)

_LOG_TAG = "[immission.exposure]"

CONCENTRATION_STAGE = "braunschweig.immission.concentration"
_ORDER_AFTER_STAGES = (_matsim_archive.ARCHIVE_PRODUCER_STAGE,)

TABLE_FILE_NAME = "home_exposure_by_group.csv"
REPORT_FILE_NAME = "exposure_report.json"

KEY_CLEARANCE = "immission_facade_clearance_cells"
KEY_MAXIMUM_DISTANCE = "immission_maximum_facade_distance_meters"
KEY_MAXIMUM_WITHOUT_VALUE = "immission_maximum_homes_without_value_share"
KEY_MINIMUM_GROUP = "immission_minimum_group_persons"
DEFAULTS = {
    KEY_CLEARANCE: 1,  # one grid point between the value and the wall (GRAL Recommendation guide, section 2)
    KEY_MAXIMUM_DISTANCE: 50.0,  # ASSUMPTION
    KEY_MAXIMUM_WITHOUT_VALUE: 0.05,  # ASSUMPTION
    KEY_MINIMUM_GROUP: 100,  # ASSUMPTION
    # The keys and defaults of braunschweig.indicators.compute, so both use the same person groups.
    "indicators_child_age_limit_years": 14,
    "indicators_age_band_limits_years": [18, 30, 65],
}

STATEMENT = ("Outdoor concentration at the home address, static (no activity chain, no infiltration): annual-mean "
             "NOx increment of the road traffic inside the domain under working-day traffic on every day of the "
             "year; no buses, no background, no traffic outside the domain. Not validated.")

_HELPER_MODULES = (_domain, _home_exposure, _groups, _tables, _matsim_archive, _emissions_inputs)
#: Import closure of emissions.inputs (ADR-0136), as in braunschweig.indicators.compute.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.emissions.hbefa_tables",
    "braunschweig.emissions.road_types",
    "braunschweig.emissions.run_speeds",
    "braunschweig.emissions.table_keys",
    "braunschweig.emissions.vehicle_types",
    "braunschweig.emissions.vehicle_km",
    "braunschweig.emissions.view",
)


def validate(context):
    """synpp validation token: helper sources and the identity of the archive."""
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES, stage_label=__name__ + ".validate()")
    token["archive"] = _emissions_inputs.archive_identity(context.config("output_path"))
    return token


def configure(context):
    context.stage(CONCENTRATION_STAGE)
    _domain.configure(context)
    context.config("output_path")
    for key, default in DEFAULTS.items():
        context.config(key, default)


def read_settings(context) -> dict:
    """The validated exposure settings; raises ``ValueError`` naming the config key."""
    values = {key: context.config(key) for key in DEFAULTS}
    for key, minimum in ((KEY_CLEARANCE, 0), (KEY_MINIMUM_GROUP, 1), ("indicators_child_age_limit_years", 1)):
        if isinstance(values[key], bool) or not isinstance(values[key], int) or values[key] < minimum:
            raise ValueError(f"{key}={values[key]!r} must be a whole number >= {minimum}")
    distance = values[KEY_MAXIMUM_DISTANCE]
    if isinstance(distance, bool) or not isinstance(distance, (int, float)) or not math.isfinite(distance) \
            or distance <= 0:
        raise ValueError(f"{KEY_MAXIMUM_DISTANCE}={distance!r} must be a positive number of metres")
    share = values[KEY_MAXIMUM_WITHOUT_VALUE]
    if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0.0 <= share <= 1.0:
        raise ValueError(f"{KEY_MAXIMUM_WITHOUT_VALUE}={share!r} must be a share in [0, 1]")
    return values


def execute(context):
    settings = read_settings(context)
    domain = _domain.read(context)
    concentration = context.stage(CONCENTRATION_STAGE)
    with np.load(os.path.join(context.path(CONCENTRATION_STAGE), concentration["field_path"])) as data:
        field = data["annual_mean"]

    output_path = context.config("output_path")
    archive = _matsim_archive.resolve_matsim_archive(output_path)
    if archive is None:
        raise ValueError(_matsim_archive.archive_missing_reason(output_path))
    sample_size = _emissions_inputs.archive_sample_size(archive)
    if sample_size is None or not 0.0 < sample_size <= 1.0:
        raise ValueError(f"{archive}/output_config.xml names no usable eqasim sampleSize ({sample_size!r})")

    # Same order of steps as braunschweig.indicators.compute, so the quintiles are the same.
    persons = _tables.read_persons(archive)
    residents = persons[_groups.resident_mask(persons)].reset_index(drop=True)
    counts = {"persons_in_archive": int(len(persons)), "residents": int(len(residents))}
    home, home_counts = _groups.home_locations(_tables.read_activities(archive), residents)
    counts.update(home_counts)
    counts["residents_without_home"] = int(len(residents) - len(home))
    logger.info("%s homes of %d residents: %d from activities, %d from the plan's first activity, %d without "
                "(%.2f%%)", _LOG_TAG, len(residents), home_counts["homes_from_activities"],
                home_counts["homes_from_plan_first_activity"], counts["residents_without_home"],
                100.0 * counts["residents_without_home"] / max(len(residents), 1))
    residents = residents[residents["person"].isin(set(home["person"]))].reset_index(drop=True)
    home = home.set_index("person").loc[residents["person"]].reset_index()
    groups = _groups.person_groups(residents, child_age_limit_years=settings["indicators_child_age_limit_years"],
                                   age_band_limits_years=settings["indicators_age_band_limits_years"])
    counts["residents_with_unknown_income"] = int((groups["income_quintile"] == "unknown").sum())
    if counts["residents_with_unknown_income"]:
        logger.warning("%s %d residents have no household income and form the income group 'unknown'",
                       _LOG_TAG, counts["residents_with_unknown_income"])

    values = _home_exposure.home_values(
        home["home_x"], home["home_y"], field, domain, clearance_cells=settings[KEY_CLEARANCE],
        maximum_distance_meters=settings[KEY_MAXIMUM_DISTANCE])
    table = _home_exposure.group_table(groups, values, minimum_group_persons=settings[KEY_MINIMUM_GROUP])

    evaluated = int(values["in_evaluation_area"].sum())
    with_value = int(values["value_ug_m3"].notna().sum())
    without_share = (evaluated - with_value) / evaluated if evaluated else None
    counts.update({
        "residents_outside_evaluation_area": int(len(values) - evaluated),
        "residents_in_evaluation_area": evaluated,
        "residents_with_value": with_value,
        "residents_without_value": evaluated - with_value,
        "residents_with_value_own_cell": int((values["value_ug_m3"].notna() & ~values["shifted"]).sum()),
        "residents_with_value_shifted": int((values["value_ug_m3"].notna() & values["shifted"]).sum()),
        "groups_below_minimum_size": int(table["below_minimum_group_size"].sum()),
        "groups": int(len(table)),
    })
    compared = table[table["persons_evaluation_area"] >= settings[KEY_MINIMUM_GROUP]]
    group_share = compared["persons_without_value"] / compared["persons_evaluation_area"]
    incomplete = {f"{row.dimension}={row.group}": float(group_share[row.Index])
                  for row in compared[group_share > settings[KEY_MAXIMUM_WITHOUT_VALUE]].itertuples()}
    report = {
        "statement": STATEMENT,
        "domain": domain.as_dict(),
        "settings": settings,
        "sample_size": sample_size,
        "person_counts_unit": "persons of the synthetic population in the archive, not scaled",
        "counts": counts,
        "homes_without_value_share": without_share,
        "groups_above_the_share_without_value": incomplete,
    }
    stage_dir = context.path()
    table.to_csv(os.path.join(stage_dir, TABLE_FILE_NAME), index=False)
    with open(os.path.join(stage_dir, REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)

    if not evaluated:
        raise ValueError(f"{_LOG_TAG} no resident home lies in the evaluation area of {domain.bounds}: check the "
                         f"domain ({_domain.KEY_DOMAIN}) and the coordinate system of the archive")
    logger.info("%s values for %d of %d residents in the evaluation area: own cell %d, facade rule %d, none %d "
                "(%.2f%%)", _LOG_TAG, with_value, evaluated, counts["residents_with_value_own_cell"],
                counts["residents_with_value_shifted"], evaluated - with_value, 100.0 * without_share)
    if without_share > settings[KEY_MAXIMUM_WITHOUT_VALUE]:
        raise ValueError(f"{_LOG_TAG} {100.0 * without_share:.2f}% of the residents in the evaluation area have no "
                         f"outdoor cell within {settings[KEY_MAXIMUM_DISTANCE]} m "
                         f"({KEY_MAXIMUM_WITHOUT_VALUE}={settings[KEY_MAXIMUM_WITHOUT_VALUE]})")
    if incomplete:
        raise ValueError(f"{_LOG_TAG} the share of residents without a value is above {KEY_MAXIMUM_WITHOUT_VALUE}="
                         f"{settings[KEY_MAXIMUM_WITHOUT_VALUE]} in the groups {incomplete}")
    return {"table_path": TABLE_FILE_NAME, "report_path": REPORT_FILE_NAME}
