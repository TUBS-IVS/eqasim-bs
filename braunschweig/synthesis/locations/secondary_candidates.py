"""Assembled secondary-candidate set (single source of truth).

Materialises the EXACT candidate frame the secondary chainsolvers solve on
when building potentials are ON:

- ``sec_b_<building_id>``   gpkg shop/leisure/other buildings (REPLACE, PR #77; 'other' =
  buildings with ``potential_errands > 0`` since ADR-0190, which replaced the legacy
  ``sec_<n>`` 'other' catalog rows),
- ``<commune_id>``          external Gemeinde centroids (``secondary_external_candidates``),
- ``sec_res_<building_id>`` residential leisure_visit / escort_residential candidates
  (``leisure_visit_building_potential`` and/or ``escort_purpose``, issues #127/#201), weighted
  by the building's dwellings (``secondary_visit_weight``, issue #748),
- ``sec_edu_<facility id>`` education escort candidates (``escort_purpose``, issue #201): the
  facilities of the primary education placement weighted by what they hold
  (``secondary_escort_education_source``, issue #748), or ``sec_<location_id>`` OSM features
  weighted by area x floors with ``osm_area``.

Both consumers depend on THIS stage so they can never diverge again:
``braunschweig.synthesis.locations.secondary_chainsolvers`` (placement) and
``braunschweig.matsim.scenario.facilities`` (facility writing). Background
(2026-07-11, kreis5 100% run): the chainsolvers replaced the candidate set
internally while the facilities writer kept writing only the legacy frame, so
every realised ``sec_b_*`` id was missing from facilities.xml and MATSim's
RunPreparation crashed in LinkAssignment ("Facility sec_b_... does not
exist"). The gap was invisible before because no MATSim-bearing run had the
building-potential candidates active in the scenario path.

When ``secondary_building_potentials`` is OFF the legacy frame is returned
unchanged (byte-identical OFF path).
"""
from __future__ import annotations

import json
import logging
import os

from braunschweig import synpp_tokens

logger = logging.getLogger(__name__)

#: Unit of the residential visit / escort weight ``pot_visit`` (issue #748); meaning of the two
#: values: the comment at the key in configs/base_bs.yml. Only ``dwellings`` requests the stage
#: ``braunschweig.synthesis.locations.dwelling_slots``.
KEY_VISIT_WEIGHT = "secondary_visit_weight"
VISIT_WEIGHT_DWELLINGS = "dwellings"
VISIT_WEIGHT_FOOTPRINT_AREA = "footprint_area"
DEFAULT_VISIT_WEIGHT = VISIT_WEIGHT_DWELLINGS
_VISIT_WEIGHTS = (VISIT_WEIGHT_DWELLINGS, VISIT_WEIGHT_FOOTPRINT_AREA)

#: The stage that counts the dwellings per building.
_DWELLING_SLOTS_STAGE = "braunschweig.synthesis.locations.dwelling_slots"

#: Counts of the records this stage drops or replaces, written to ``context.path()`` on the
#: building-potential path: ``external_supply_ring`` (external centroids kept / dropped by the
#: supply ring, null when not applied), ``visit_weight`` (``candidates.VISIT_WEIGHT_REPORT_KEYS``,
#: null without residential candidates), ``escort_facilities`` (per education type,
#: ``candidates.ESCORT_FACILITY_REPORT_KEYS``; empty for the OSM source or without escorts),
#: ``escort_osm_area`` (the OSM source's appended rows per type and its fake and unknown-type rows
#: left out; null otherwise) and ``landuse_points`` (the SrV landuse grid points kept and dropped
#: outside every municipality; null without the SrV location types).
STAGE_REPORT_FILENAME = "secondary_candidates_report.json"

#: Source of the education escort candidates (issue #748); meaning of the two values: the comment
#: at the key in configs/base_bs.yml. Only ``facilities`` requests the facility stages below, the
#: municipalities (for the candidates' commune), the escort draw keys and the SrV school split; only
#: ``osm_area`` requests synthesis.locations.education.
KEY_ESCORT_EDUCATION_SOURCE = "secondary_escort_education_source"
ESCORT_EDUCATION_SOURCE_FACILITIES = "facilities"
ESCORT_EDUCATION_SOURCE_OSM_AREA = "osm_area"
DEFAULT_ESCORT_EDUCATION_SOURCE = ESCORT_EDUCATION_SOURCE_FACILITIES
_ESCORT_EDUCATION_SOURCES = (ESCORT_EDUCATION_SOURCE_FACILITIES, ESCORT_EDUCATION_SOURCE_OSM_AREA)

#: The committed SrV split of the school escort legs between primary and other schools
#: (scripts/derive_escort_location_weights.py), read while a school escort can be drawn.
KEY_ESCORT_SCHOOL_LEVEL_SHARES_PATH = "secondary_escort_school_level_shares_path"
DEFAULT_ESCORT_SCHOOL_LEVEL_SHARES_PATH = "eqasim-data/data/braunschweig/srv/srv2023_escort_school_level_shares.csv"

#: Escort draw category (escort_locations_activities) -> (education type, facility stage of the
#: primary education placement that supplies its candidates).
_ESCORT_FACILITY_STAGES = {
    "edu_kindergarten": ("kindergarten", "braunschweig.data.schools.kita_facilities"),
    "edu_school": ("school", "braunschweig.data.schools.facilities"),
    "edu_university": ("university", "braunschweig.data.schools.university_facilities"),
}


def _drawn_escort_facility_stages(activities, weights):
    """``{education type: facility stage}`` of the education categories the SrV escort draw can
    ask for: those listed in ``escort_locations_activities`` with a positive weight."""
    activities, weights = list(activities), [float(w) for w in weights]
    if len(activities) != len(weights):
        raise ValueError(
            "[braunschweig.secondary_candidates] escort_locations_activities and "
            "escort_locations_weights must have the same length, got %d and %d."
            % (len(activities), len(weights)))
    return {_ESCORT_FACILITY_STAGES[category][0]: _ESCORT_FACILITY_STAGES[category][1]
            for category, weight in zip(activities, weights)
            if category in _ESCORT_FACILITY_STAGES and weight > 0.0}


def _escort_facilities_on(sec_enabled, escort_on, source) -> bool:
    """The facility source is in use: candidates built (building potentials on) with escort on."""
    return bool(sec_enabled) and bool(escort_on) and source == ESCORT_EDUCATION_SOURCE_FACILITIES


#: Modules hashed by dotted NAME because this stage imports them inside a function body.
#: The candidate assembly lives in two submodules of the secondary_chainsolvers stage package,
#: ``candidates`` and ``srv_candidates``, which this stage imports directly rather than through
#: the package ``__init__``: that stage module would pull the whole chainsolver into this
#: token, although this stage runs none of it (ADR-0136). ``landuse_candidates`` appends the
#: landuse candidate set.
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.synthesis.locations.landuse_candidates",
    "braunschweig.synthesis.locations.secondary_chainsolvers.candidates",
    "braunschweig.synthesis.locations.secondary_chainsolvers.srv_candidates",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.synthesis.locations.secondary_chainsolvers.activity_types",
    "braunschweig.synthesis.locations.secondary_chainsolvers.candidate_columns",
    "braunschweig.synthesis.locations.secondary_chainsolvers.inverse_cdf",
    "braunschweig.synthesis.locations.secondary_chainsolvers.srv_location_types",
    # Guard rail 2 of the portal-trip feature (eqasim-bs#442): the flag key and the supply-ring
    # polygon builder this stage runs when the external centroids are bounded to the ring.
    "braunschweig.synthesis.portal_trips.config_keys",
    "braunschweig.data.spatial.cordon",
    # Declared stages this stage runs as libraries, and their imports (ADR-0194): the DAG edge covers their
    # output, not this code. ``execute`` imports ``BUILDING_CATEGORIES`` from ``bosserhof_location_category``.
    "braunschweig.data.bosserhof_location_category",
    "braunschweig.data.bosserhof_purpose",
)


def validate(context):
    """synpp validation token: structured token over the candidate-assembly helpers this stage runs.

    This stage delegates the assembly logic to the secondary_chainsolvers
    package submodules, but synpp's get_stage_hash only hashes THIS file's
    source -- without this hook a change confined to those helpers would
    silently reuse the stale cached candidate set on a partial rerun.
    :data:`_DEFERRED_HELPER_MODULE_NAMES` lists every module of this stage's import closure
    (tests/test_audit_synpp_helper_hash.py).

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it). While the
    education escort candidates come from the facilities and a school escort can be drawn, the
    token also carries ``escort_school_level_shares``, the LF-normalised digest of the SrV school
    split execute() reads (issue #748); otherwise it is exactly the source token.
    """
    token = synpp_tokens.source_token(
        (), _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if _escort_facilities_on(context.config("secondary_building_potentials"),
                             context.config("escort_purpose"),
                             context.config(KEY_ESCORT_EDUCATION_SOURCE)):
        drawn = _drawn_escort_facility_stages(context.config("escort_locations_activities"),
                                              context.config("escort_locations_weights"))
        if "school" in drawn:
            path = context.config(KEY_ESCORT_SCHOOL_LEVEL_SHARES_PATH)
            if not os.path.isfile(path):
                raise RuntimeError(
                    "[braunschweig.secondary_candidates] SrV school split missing at %s (config key %s); "
                    "the school escort candidates read it." % (path, KEY_ESCORT_SCHOOL_LEVEL_SHARES_PATH))
            token["escort_school_level_shares"] = synpp_tokens.text_file_sha256(path)
    return token


def configure(context):
    context.stage("synthesis.locations.secondary")

    # Declared unconditionally, like escort_purpose below: validate() and execute() read it with
    # the one-argument config() (issue #748).
    escort_source = context.config(KEY_ESCORT_EDUCATION_SOURCE, DEFAULT_ESCORT_EDUCATION_SOURCE)
    if escort_source not in _ESCORT_EDUCATION_SOURCES:
        raise ValueError(
            "[braunschweig.secondary_candidates] %s must be one of %s, got %r."
            % (KEY_ESCORT_EDUCATION_SOURCE, list(_ESCORT_EDUCATION_SOURCES), escort_source))

    # Defaults mirror secondary_chainsolvers.configure EXACTLY (sec/external
    # default True there); a divergent default here would silently split the
    # two consumers onto different candidate sets again.
    sec_enabled = context.config("secondary_building_potentials", True)
    if sec_enabled:
        context.stage("braunschweig.data.building_potentials")

        if context.config("secondary_external_candidates", True):
            context.stage("braunschweig.data.external_secondary_points")
            # Guard rail 2 (eqasim-bs#442): with the portal layer on, external centroids
            # outside the supply ring are dropped; the ring is built from the municipalities
            # and the same buffer the cordon network source uses (default as incommuters).
            from braunschweig.synthesis.portal_trips.config_keys import DEFAULT_ENABLED, KEY_ENABLED
            if context.config(KEY_ENABLED, DEFAULT_ENABLED):
                context.config("cordon_network_source_buffer_m", 45000.0)
                context.stage("data.spatial.municipalities")
        # Only for the external-candidates-without-cordon warning.
        context.config("cordon_enabled", False)

        # Escort candidate universe (issue #201): the education facilities are
        # only needed as candidates once escort_purpose is ON, and only make
        # sense as REPLACE candidates (with_potentials), so this STAGE
        # dependency is declared inside the sec_enabled block. The config
        # option itself gets its own unconditional declaration below (next to
        # leisure_visit_building_potential) so configure() always knows it,
        # even when this block is skipped.
        if context.config("escort_purpose", False):
            if escort_source == ESCORT_EDUCATION_SOURCE_OSM_AREA:
                context.stage("synthesis.locations.education")
            else:
                # Issue #748: the facility stages of the primary education placement, only for the
                # education types the escort draw can ask for (draw keys and defaults as in
                # secondary_chainsolvers.configure).
                from braunschweig.synthesis.locations.secondary_chainsolvers.activity_types import (
                    DEFAULT_ESCORT_LOCATIONS_ACTIVITIES,
                    DEFAULT_ESCORT_LOCATIONS_WEIGHTS,
                )
                drawn = _drawn_escort_facility_stages(
                    context.config("escort_locations_activities", DEFAULT_ESCORT_LOCATIONS_ACTIVITIES),
                    context.config("escort_locations_weights", DEFAULT_ESCORT_LOCATIONS_WEIGHTS))
                for stage in drawn.values():
                    context.stage(stage)
                # Every facility candidate gets the municipality it lies in (issue #748).
                context.stage("data.spatial.municipalities")
                if "school" in drawn:
                    context.config(KEY_ESCORT_SCHOOL_LEVEL_SHARES_PATH,
                                   DEFAULT_ESCORT_SCHOOL_LEVEL_SHARES_PATH)

    # Needed for the fail-fast cross-flag guard below (the flag itself is
    # owned by the chainsolvers stage; read-only here).
    context.config("secondary_leisure_subtype_split", False)
    context.config("secondary_other_subtype_split", False)
    context.config("leisure_visit_building_potential", False)
    # Unconditional declaration (issue #201 fix): escort_purpose must not be
    # declared ONLY inside `if sec_enabled:` above or as the right operand of
    # the `or` below -- Python's `or` short-circuits and never evaluates the
    # right operand once leisure_visit_building_potential is True, and
    # combined with secondary_building_potentials=False (which skips the
    # sec_enabled block too) escort_purpose was then never added to
    # configure()'s required config. execute() then crashed on its one-arg
    # config() read with synpp's PipelineError instead of reaching the
    # intended ValueError guard below.
    context.config("escort_purpose", False)
    # Declared unconditionally for the same reason as escort_purpose: execute() reads it with the
    # one-argument config() whenever the residential candidates are appended.
    visit_weight = context.config(KEY_VISIT_WEIGHT, DEFAULT_VISIT_WEIGHT)
    if visit_weight not in _VISIT_WEIGHTS:
        raise ValueError(
            "[braunschweig.secondary_candidates] %s must be one of %s, got %r."
            % (KEY_VISIT_WEIGHT, list(_VISIT_WEIGHTS), visit_weight))
    if context.config("leisure_visit_building_potential") or context.config("escort_purpose"):
        context.stage("braunschweig.data.buildings")
        if visit_weight == VISIT_WEIGHT_DWELLINGS:
            context.stage(_DWELLING_SLOTS_STAGE)

    # SrV-grounded location-category candidates (issue #262): declare
    # UNCONDITIONALLY, exactly like escort_purpose above -- never move this
    # inside `if sec_enabled:` or make it the right operand of a short-
    # circuited `or`, or the same #201 trap recurs (execute()'s one-arg
    # config() read would crash with synpp's PipelineError instead of
    # reaching the intended ValueError guard below).
    srv_location_types = context.config("secondary_srv_location_types", False)
    context.config("secondary_landuse_grid_spacing_meters", 150.0)
    if srv_location_types:
        context.stage("braunschweig.data.landuse")
        context.stage("braunschweig.data.bosserhof_location_category")
        context.stage("data.spatial.municipalities")


def execute(context):
    # Import from the chainsolvers' candidate module so the assembly logic exists
    # exactly once; this stage only orchestrates it.
    from braunschweig.synthesis.locations.secondary_chainsolvers.candidates import (
        append_residential_visit_candidates,
        build_secondary_candidates,
        external_candidates_cordon_warning,
        restrict_external_to_supply_ring,
    )

    df_secondary = context.stage("synthesis.locations.secondary")

    sec_enabled = context.config("secondary_building_potentials")
    leisure_visit = bool(context.config("leisure_visit_building_potential"))
    escort_on = bool(context.config("escort_purpose"))
    srv_location_types = bool(context.config("secondary_srv_location_types"))
    leisure_subtype_split = bool(context.config("secondary_leisure_subtype_split"))
    other_subtype_split = bool(context.config("secondary_other_subtype_split"))

    # Same fail-fast guards as the chainsolvers (they must hold wherever the
    # candidate set is assembled; no silent fallback to a degenerate set).
    if leisure_visit and not leisure_subtype_split:
        raise ValueError(
            "[braunschweig.secondary_candidates] leisure_visit_building_potential "
            "requires secondary_leisure_subtype_split to be ON (there is no "
            "'leisure_visit' activity without the leisure subtype split)."
        )
    if leisure_visit and not sec_enabled:
        raise ValueError(
            "[braunschweig.secondary_candidates] leisure_visit_building_potential "
            "requires secondary_building_potentials to be ON (the residential visit "
            "placement needs the pot_visit candidate column)."
        )
    if srv_location_types and not (
        sec_enabled and leisure_subtype_split and other_subtype_split and leisure_visit
    ):
        raise ValueError(
            "[braunschweig.secondary_candidates] secondary_srv_location_types requires "
            "secondary_building_potentials, secondary_leisure_subtype_split, "
            "secondary_other_subtype_split, AND leisure_visit_building_potential to all "
            "be ON (the SrV location-category candidates are built on top of the "
            "building-potential candidate set, the leisure/other subtype split, and "
            "the residential visit machinery that type-15 escort-leisure legs route "
            "onto); no silent fallback to a partial category set is performed."
        )

    if not sec_enabled:
        # OFF path: legacy candidates pass through unchanged (byte-identical).
        return df_secondary

    report = {"external_supply_ring": None, "visit_weight": None, "escort_facilities": {}, "escort_osm_area": None,
              "landuse_points": None}
    external_on = context.config("secondary_external_candidates")
    df_external = (context.stage("braunschweig.data.external_secondary_points")
                   if external_on else None)
    if df_external is not None and len(df_external):
        from braunschweig.synthesis.portal_trips.config_keys import KEY_ENABLED
        if context.config(KEY_ENABLED):
            # Guard rail 2 (eqasim-bs#442): beyond the supply ring there is no network or
            # timetable, so a centroid there is only reachable as a portal trip.
            from braunschweig.data.spatial.cordon import build_cordon_polygon
            municipalities = context.stage("data.spatial.municipalities")
            if df_external.crs != municipalities.crs:
                raise ValueError(
                    "[braunschweig.secondary_candidates] the external centroids are in CRS "
                    f"{df_external.crs} but data.spatial.municipalities is in CRS "
                    f"{municipalities.crs}; the supply-ring test would be meaningless. Reproject "
                    "braunschweig.data.external_secondary_points into the municipalities' CRS."
                )
            ring = build_cordon_polygon(
                municipalities, float(context.config("cordon_network_source_buffer_m")))
            n_before = len(df_external)
            df_external, n_dropped = restrict_external_to_supply_ring(df_external, ring)
            report["external_supply_ring"] = {"n_before": n_before, "n_kept": len(df_external),
                                              "n_dropped": int(n_dropped)}
            logger.info(
                "[braunschweig.secondary_candidates] external centroids inside the supply ring: "
                "%d/%d kept (%.1f%%), %d dropped (portal trips cover the rest, eqasim-bs#442)",
                len(df_external), n_before, 100.0 * len(df_external) / n_before, n_dropped)
    warning = external_candidates_cordon_warning(
        external_on, context.config("cordon_enabled"))
    if warning:
        print(warning, flush=True)

    df_secondary = build_secondary_candidates(
        context.stage("braunschweig.data.building_potentials"),
        df_external=df_external,
    )

    if leisure_visit or escort_on:
        # The residential rows are needed for "escort_residential" even when
        # the leisure feature itself is off (issue #201): both features share
        # the SAME candidate set (sec_res_<building_id>), so escort_on alone
        # already triggers the append.
        try:
            df_residential_buildings = context.stage("braunschweig.data.buildings")
        except Exception as exc:
            raise ValueError(
                "[braunschweig.secondary_candidates] leisure_visit_building_potential "
                "or escort_purpose is ON but the residential candidate source "
                "(braunschweig.data.buildings) could not be resolved (%s); no silent "
                "fallback to pot_leisure is performed." % exc
            ) from exc
        if context.config(KEY_VISIT_WEIGHT) == VISIT_WEIGHT_DWELLINGS:
            dwelling_slots = context.stage(_DWELLING_SLOTS_STAGE)
        else:
            # The deliberate switch, not a fallback: named once so the run log shows the unit.
            dwelling_slots = None
            logger.info(
                "[secondary candidates] visit weight from footprint area (%s=%s): the dwelling "
                "slots are not used", KEY_VISIT_WEIGHT, VISIT_WEIGHT_FOOTPRINT_AREA)
        df_secondary = append_residential_visit_candidates(
            df_secondary, df_residential_buildings, dwelling_slots, report=report)

    if escort_on:
        from braunschweig.synthesis.locations.secondary_chainsolvers.candidates import (
            append_escort_candidates,
            read_escort_school_level_shares,
        )
        if context.config(KEY_ESCORT_EDUCATION_SOURCE) == ESCORT_EDUCATION_SOURCE_OSM_AREA:
            # The deliberate switch, not a fallback: named once so the run log shows the source.
            logger.info(
                "[secondary candidates] education escort from the OSM education features weighted by "
                "area x floors (%s=%s): the facility stages are not used",
                KEY_ESCORT_EDUCATION_SOURCE, ESCORT_EDUCATION_SOURCE_OSM_AREA)
            df_secondary = append_escort_candidates(
                df_secondary, context.stage("synthesis.locations.education"), report=report)
        else:
            drawn = _drawn_escort_facility_stages(context.config("escort_locations_activities"),
                                                  context.config("escort_locations_weights"))
            if not drawn:
                logger.info("[secondary candidates] escort facilities: the escort draw asks for no "
                            "education type, so no education escort candidate is appended")
            facilities = {education_type: context.stage(stage) for education_type, stage in drawn.items()}
            school_level_shares = (
                read_escort_school_level_shares(context.config(KEY_ESCORT_SCHOOL_LEVEL_SHARES_PATH))
                if "school" in facilities else None)
            df_secondary = append_escort_candidates(
                df_secondary, facilities=facilities, school_level_shares=school_level_shares,
                df_municipalities=context.stage("data.spatial.municipalities"), report=report)

    if srv_location_types:
        from braunschweig.data.bosserhof_location_category import BUILDING_CATEGORIES
        from braunschweig.synthesis.locations.landuse_candidates import (
            LANDUSE_LAYER_TO_CATEGORY,
            grid_seed_polygons,
        )
        from braunschweig.synthesis.locations.secondary_chainsolvers.srv_candidates import (
            append_external_category_escapes,
            append_landuse_candidates,
            append_location_category_columns,
            check_category_supply,
            check_visit_pool_supply,
        )

        df_secondary = append_location_category_columns(
            df_secondary,
            context.stage("braunschweig.data.building_potentials"),
            context.stage("braunschweig.data.bosserhof_location_category"),
        )

        df_landuse = context.stage("braunschweig.data.landuse")
        df_landuse_seedable = df_landuse[df_landuse["layer"].isin(LANDUSE_LAYER_TO_CATEGORY.keys())]
        spacing_m = float(context.config("secondary_landuse_grid_spacing_meters"))
        df_landuse_points = grid_seed_polygons(df_landuse_seedable, spacing_m)

        df_secondary = append_landuse_candidates(
            df_secondary, df_landuse_points, LANDUSE_LAYER_TO_CATEGORY,
            context.stage("data.spatial.municipalities"), report=report,
        )

        # Non-empty check (CLAUDE.md fallback transparency): every SrV
        # location category must carry at least one positive-potential
        # candidate, or the wiring (mapping / grid seeding / potential join)
        # is broken. All six categories are checked -- the three leisure_*
        # categories (masking pot_leisure on sec_b_* buildings), the two
        # errand_* categories (taken from potential_errands of df_potentials by
        # append_location_category_columns, including newly appended sec_b_* rows for errand-class
        # buildings absent from the input candidates), and leisure_outdoor
        # (landuse-only, no building counterpart).
        #
        # ORDER MATTERS (re-review finding): this runs on the escape-FREE frame,
        # i.e. BEFORE append_external_category_escapes below. The escapes give
        # every external Gemeinde centroid a positive potential in all six
        # categories, so checking afterwards would make the guard unfalsifiable
        # whenever secondary_external_candidates is ON (its default) -- a broken
        # building mapping or landuse seeding would pass on external supply
        # alone. The guard must measure genuine IN-AREA supply.
        check_category_supply(df_secondary, BUILDING_CATEGORIES + ("leisure_outdoor",))

        # The SEVENTH category, leisure_visit, is placed on the residential visit
        # pool (offers_visit / pot_visit), whose column names do not follow the
        # "pot_<category>" scheme check_category_supply keys on -- hence its own
        # guard, run at the same point and on the same escape-free frame.
        # leisure_visit is deliberately excluded from the external escapes, and
        # leisure_visit_building_potential is a hard prerequisite of
        # secondary_srv_location_types, so zero visit supply here is always broken
        # wiring (a residential append that did not run, or ran on an empty /
        # zero-weight buildings frame), never thin data. Without this the omission
        # would only surface later inside the measure-only excursion
        # boundary-clip diagnostic -- the wrong place to discover it.
        check_visit_pool_supply(df_secondary)

        # Long-distance reach parity (post-Task-8 review finding): the external
        # Gemeinde centroids are category-agnostic distance escapes -- without
        # this step every category leg would be confined to in-area candidates
        # and long desired distances would clip to the region edge, a regression
        # versus the OFF path. Applied LAST: after both category-column appends
        # (so every pot_<category> column exists and the landuse mixed-pool
        # mean-normalisation above still measures BUILDING potentials only) and
        # after the supply check above (so it cannot mask missing in-area supply).
        df_secondary = append_external_category_escapes(df_secondary)

    _write_stage_report(context, report)
    return df_secondary


def _write_stage_report(context, report) -> None:
    """Write the stage's drop and replace counts (:data:`STAGE_REPORT_FILENAME`) to ``context.path()``."""
    path = os.path.join(context.path(), STAGE_REPORT_FILENAME)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, sort_keys=True, default=_json_scalar)
    logger.info("[secondary candidates] stage report written: %s", STAGE_REPORT_FILENAME)


def _json_scalar(value):
    """numpy scalars (counts and sums of the report) as plain JSON numbers."""
    if hasattr(value, "item"):
        return value.item()
    raise TypeError("report value %r is not JSON serialisable" % (value,))
