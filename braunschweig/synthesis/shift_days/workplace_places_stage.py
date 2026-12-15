"""synpp stage: the place of every work candidate (issue #709, ADR-0219 decision 9).

Reads ``braunschweig.locations.work`` (EVERY work candidate, so the workplaces of commuters from outside are
covered as well), the building file ``braunschweig.data.building_potentials``, the place-type table and the
pinned-sites table, and returns the frame of ``places.places_of_workplaces``
(``location_id, has_place, place_type, is_shift_place, town, site_id``).

No place weights are computed here: the night shift day, the classes of the commuters from outside and the
analyses need the place, the type and the site, and must run on a release for which no weights table is
approved yet. Only the exchange needs the numbers (``places.place_weights``).

Config keys (declared in :func:`configure`, read with one argument everywhere else; the paths are relative to
``data_path``, like ``building_potentials_path``, and an absolute path is kept):

- ``braunschweig.shift_days.place_types_path``: the place-type table, default the committed one.
- ``braunschweig.shift_days.sites_path``: the pinned-sites table, default the committed one; a missing file raises.
- ``braunschweig.shift_days.excluded_site_buildings``: supplier ids outside the shift operation (ADR-0254).

The report ``workplace_places_stage_report.json`` in the stage's cache directory holds the counts (workplaces per
type, without a place, in a site, sites that cannot be located) and the content digests of the building file, the
type table and the pinned-sites table, so a later check can show that they belong to the release the owner approved.
"""
import json
import logging
import os

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.synthesis.shift_days import place_fit
from braunschweig.synthesis.shift_days import places as _places

logger = logging.getLogger(__name__)

KEY_PLACE_TYPES_PATH = "braunschweig.shift_days.place_types_path"
KEY_SITES_PATH = "braunschweig.shift_days.sites_path"
KEY_EXCLUDED = "braunschweig.shift_days.excluded_site_buildings"
DEFAULT_PLACE_TYPES_PATH = os.path.join("braunschweig", "svb", "shift_place_types.csv")
DEFAULT_SITES_PATH = os.path.join("braunschweig", "svb", "workplace_pinned_sites.csv")
DEFAULT_BUILDING_POTENTIALS_PATH = "braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg"
REPORT_NAME = "workplace_places_stage_report.json"

#: Helper modules whose source shapes the result (hashed by ``validate``).
_HELPER_MODULES = (_places, place_fit)
#: Hashed by dotted name: imported by the helpers, run by this stage without being imported here.
_DEFERRED_HELPER_MODULE_NAMES = ("braunschweig.data.building_potentials_release",)

# Stage modules the imports of the helpers reach although this stage never runs their code (ADR-0136): ``place_fit``
# imports the building stage lazily for its own ``read_candidate_buildings``, which only the pilot fit calls. This
# stage gets the building file as the output of that stage, which carries its own token.
_TOKEN_CLOSURE_BOUNDARIES = {
    "braunschweig.data.building_potentials": (
        "reached only through place_fit.read_candidate_buildings (the pilot fit's reader), which this stage "
        "never calls; its building frame is the output of the stage"
    ),
}


def _paths(context) -> dict:
    """Table paths; the keys are read with one argument (declared, with their defaults, in :func:`configure`)."""
    data_path = str(context.config("data_path"))
    return {"place_type_table": os.path.join(data_path, context.config(KEY_PLACE_TYPES_PATH)),
            "pinned_sites_table": os.path.join(data_path, context.config(KEY_SITES_PATH))}


def _require_building_potentials(switched_on) -> None:
    if not switched_on:
        raise ValueError(
            "[workplace_places_stage] work_building_potentials is false: the work candidates then have no "
            "building, but the shift features need the building potentials (a place is a building); switch it on, "
            "or switch the shift features off: braunschweig.incommuters.shift_days_enabled, "
            "braunschweig.shift_days.exchange_enabled and braunschweig.shift_days.morning_return_enabled")


def configure(context):
    context.config("data_path")
    context.config("building_potentials_path", DEFAULT_BUILDING_POTENTIALS_PATH)
    context.config(KEY_PLACE_TYPES_PATH, DEFAULT_PLACE_TYPES_PATH)
    context.config(KEY_SITES_PATH, DEFAULT_SITES_PATH)
    context.config(KEY_EXCLUDED, [])
    # The same key and default as braunschweig.locations.work; refused at DAG time, before the population is built.
    _require_building_potentials(context.config("work_building_potentials", True))
    context.stage("braunschweig.locations.work")
    context.stage("braunschweig.data.building_potentials")


def validate(context):
    """Token: semantic digests of the helper modules and the content of the two tables (CRLF-neutral)."""
    token = synpp_tokens.source_token(_HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
                                      stage_label=__name__ + ".validate()")
    token["files"] = {name: synpp_tokens.text_file_sha256(_require(path, name))
                      for name, path in _paths(context).items()}
    return token


def _require(path: str, name: str) -> str:
    if not os.path.isfile(path):
        raise FileNotFoundError("[workplace_places_stage] the %s is missing: %s" % (name.replace("_", " "), path))
    return path


def execute(context):
    _require_building_potentials(context.config("work_building_potentials"))
    paths = {name: _require(path, name) for name, path in _paths(context).items()}
    place_types = place_fit.read_place_types(paths["place_type_table"])
    sites = pd.read_csv(paths["pinned_sites_table"], dtype=str, keep_default_na=False)
    excluded = context.config(KEY_EXCLUDED)
    sites = _places.shift_sites(sites, excluded)
    workplaces = context.stage("braunschweig.locations.work")
    buildings = context.stage("braunschweig.data.building_potentials")
    if "building_id" not in workplaces.columns:
        raise ValueError("[workplace_places_stage] braunschweig.locations.work has no building_id column")

    places = _places.places_of_workplaces(
        pd.DataFrame(workplaces[["location_id", "building_id", "fake", "commune_id"]]),
        pd.DataFrame(buildings[["building_id", "source_building_id", "bosserhof_class_clean"]]),
        place_types, sites)
    coverage = _places.site_coverage(places, pd.DataFrame(buildings[["source_building_id"]]), sites)

    fake = workplaces["fake"].astype(bool).to_numpy()
    external = (~fake) & places["has_place"].eq(False).to_numpy()
    building_file = os.path.join(str(context.config("data_path")),
                                 context.config("building_potentials_path"))
    report = {
        "workplaces": int(len(places)),
        "without_place": {"total": int((~places["has_place"]).sum()), "synthetic_centroid": int(fake.sum()),
                          "external": int(external.sum())},
        "by_place_type": {name: int((places["place_type"] == name).sum()) for name in place_fit.PLACE_TYPES},
        "at_shift_places": int(places["is_shift_place"].sum()),
        "in_a_site": int((places["site_id"] != _places.NO_SITE).sum()),
        "sites": coverage,
        "digests": {"building_file": synpp_tokens.input_file_sha256(building_file, "building potentials file"),
                    "place_type_table": synpp_tokens.text_file_sha256(paths["place_type_table"]),
                    "pinned_sites_table": synpp_tokens.text_file_sha256(paths["pinned_sites_table"])},
    }
    if excluded:
        report["excluded_site_buildings"] = excluded
    with open(os.path.join(context.path(), REPORT_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("[workplace_places_stage] %d workplaces, %d without a place (%d synthetic centroids, %d external), "
                "%d at shift places, %d in a site; sites located %d of %d, not locatable %s, without workers %s",
                report["workplaces"], report["without_place"]["total"], report["without_place"]["synthetic_centroid"],
                report["without_place"]["external"], report["at_shift_places"], report["in_a_site"],
                coverage["sites_located"], coverage["sites_total"], coverage["sites_not_locatable"],
                coverage["sites_without_workers"])
    if coverage["sites_with_unknown_building_ids"]:
        logger.warning("[workplace_places_stage] site building ids not in the building file: %s",
                       coverage["sites_with_unknown_building_ids"])
    return places
