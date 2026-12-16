import pyrosm
import pandas as pd
import numpy as np
import geopandas as gpd
import copy
import json
import os
import warnings

from braunschweig import synpp_tokens
from eqasim_common.data.osm import education_sites as _education_sites

# Helpers whose code this stage runs (ADR-0194): the education site rule of ADR-0229.
_HELPER_MODULES = (_education_sites,)
_DEFERRED_HELPER_MODULE_NAMES = ()

OSM_FILTERS = [
    { 
        "location_type": "education", 
        "filter": {
            "building": ["school", "university", "kindergarten"],
            "amenity": ["school", "university", "kindergarten"],
        }
    },
    { 
        "location_type": "shop", 
        "filter": {
            "building": ["retails", "apartments;commerical", "mixd_use", "mixed", "kiosk", "supermarket", "mixed_use", "mall", "commercial", "shop", "retail"],
            "amenity": ["pharmacy", "convenience_store", "commercial", "marketplace", "winery", "food_court", "convenience"],
        }
    },
    {
        "location_type": "leisure",
        "filter": {
            "amenity": ["social_facility", "theatre", "swimming_pool", "place_of_worship", "library", "science_park", "social_centre", "arts_centre", "community_centre", "restaurant", "events_centre", "pub", "cafe", "commercial", "cinema", "winery", "bar", "amphitheatre", "concert_hall", "studio", "nightclub", "food_court", "bbq", "music_venue", "senior_center", "pool", "casino", "events_venue", "spa", "boat_rental", "senior_centre", "music_venue;bar", "community_center", "ice_cream","church", "park", "stripclub", "swingerclub", "biergarten", "music_rehearsal_place", "cafeteria", "meditation_centre", "gym", "planetarium", "clubhouse", "dive_centre", "community_hall", "event_hall", "bicycle_rental", "club", "gambling"]
        }
    },
    {
        "location_type": "work", 
        "filter": {
            "building": ["hotel", "tower", "police_station", "retail", "shop", "arena", "transportation", "office", "commercial", "hangar", "industrial", "terminal", "mall", "warehouse", "multi_level_parking", "university", "dormitory", "museum", "theatre", "stadium", "fire_station", "control_tower", "manufacture", "sports_centre", "hospital", "train_station", "civic", "church",  "gymnasium", "temple", "mixed_use", "central_office", "amphitheatre", "business", "barn", "data_center", "cinema", "service", "supermarket",  "weapon_armory", "cathedral", "farm_auxiliary", "factory", "station", "library", "farm", "mosque","stable", "historic_building", "carousel", "synagogue", "convent", "mortuary", "prison", "brewery", "office", "monastery", "clinic", "kiosk", "carpark", "mixed", "mixd_use", "motel", "community_center", "research", "charity", "medical", "offices", "community_centre", "synogogue", "Athletic_field_house", "depot", "Laundry", "chapel", "lighthouse", "clubhouse", "guardhouse", "bungalow", "retails", "tech_cab", "commerical", "gasstation", "yes;offices", "castle"],
            "amenity": ["school", "bank", "hospital", "social_facility", "police", "pharmacy", "theatre", "university", "college", "swimming_pool", "place_of_worship", "library", "clinic", "science_park", "conference_centre", "trailer_park", "social_centre", "arts_centre", "courthouse", "post_office", "community_centre", "car_rental", "restaurant", "ranger_station", "events_centre", "convenience_store", "townhall", "mortuary", "fuel", "car_wash", "fast_food", "pub", "fire_station", "cafe", "doctors", "commercial", "nursing_home", "marketplace", "cinema", "public_building", "winery", "dentist", "bar", "amphitheatre", "ferry_terminal", "concert_hall", "studio", "nightclub", "kindergarten", "civic", "food_court", "childcare", "prison", "caravan_rental", "monastery", "dialysis", "veterinary", "music_venue", "senior_center", "pool", "casino", "events_venue", "preschool", "animal_shelter", "spa", "boat_rental", "senior_centre", "brokerage", "vehicle_inspection", "healthcare", "music_venue;bar", "community_center", "embassy", "ice_cream", "tailor", "coworking_space", "church", "storage_rental", "stripclub", "swingerclub", "office", "biergarten", "music_rehearsal_place", "cafeteria", "truck_rental", "sperm_bank", "meditation_centre", "funeral_parlor", "cruise_terminal", "crematorium", "gym", "planetarium", "clubhouse", "language_school", "convenience", "music_school", "dive_centre", "community_hall", "event_hall", "research_institute", "club",  "gambling", "retirement_village"],
        }
    }
]

DEFAULT_FLOORS = 2

# Share of fallback items above which a warning is printed
FALLBACK_WARN_RATE = 0.05

#: Config switch (default true), owned by ``education_sites.READ_ALL_SITES_SWITCH``.
READ_ALL_SITES_SWITCH = _education_sites.READ_ALL_SITES_SWITCH

#: Config key (metres, default ``education_sites.NODE_DUPLICATE_DISTANCE_METERS``): an education node
#: within this distance of a read way or relation of the same education type is not read (ADR-0229).
NODE_DUPLICATE_DISTANCE_KEY = "education_node_duplicate_distance_meters"

#: Amenity values the education filter reads in addition when READ_ALL_SITES_SWITCH is on;
#: their education type is set by ``education_sites.READ_ALL_SITES_AMENITY_EDUCATION_TYPES``.
EDUCATION_EXTRA_AMENITIES = sorted(_education_sites.READ_ALL_SITES_AMENITY_EDUCATION_TYPES)

#: Tag columns kept from pyrosm's output.
TAG_COLUMNS = ["building", "amenity", "building:levels"]

def report_fallback_rates(chunk_attempts, chunks_dropped, poi_total, floors_defaulted):
    """Print primary/fallback rates of the OSM POI extraction (output is not changed).

    A chunk attempt is one (location type, municipality chunk) pair. pyrosm raises
    KeyError/AttributeError when a chunk simply has no matching feature, so such a chunk
    is "not applicable" (docs/codebase/notes/fallback-counter-states.md), not a fallback.
    A chunk whose read raised but whose read without relations found features is counted by
    ``report_read_all_sites`` (ADR-0229).
    """
    chunk_rate = chunks_dropped / max(chunk_attempts, 1)
    print("[osm.locations] chunks with POIs {}/{}, without POIs of this type "
          "(pyrosm KeyError/AttributeError, None or empty result) {} ({:.1f}%)".format(
        chunk_attempts - chunks_dropped, chunk_attempts, chunks_dropped, 100 * chunk_rate))

    floors_rate = floors_defaulted / max(poi_total, 1)
    print("[osm.locations] floors primary {}/{} ({:.1f}%), default {} floors for {} ({:.1f}%)".format(
        poi_total - floors_defaulted, poi_total, 100 * (1 - floors_rate),
        DEFAULT_FLOORS, floors_defaulted, 100 * floors_rate))

    # No warning for chunks: a missing feature cannot be told apart from a read error here,
    # so a threshold would fire on every normal run (many chunks have no POI of a type).
    if floors_rate > FALLBACK_WARN_RATE:
        print("[osm.locations] WARNING: {:.1f}% of POIs use the default floors (> {:.0f}%)".format(
            100 * floors_rate, 100 * FALLBACK_WARN_RATE))

#: Outcomes of ``read_chunk_features``; each has a ``chunks_<outcome>`` counter per location type.
CHUNK_OUTCOMES = ("primary", "retried", "nodes_only", "empty")

def new_read_report(read_all_sites, node_duplicate_distance_meters):
    """Counters of ``read_chunk_features`` for ``osm_locations_report.json``; all zero when off."""
    return {
        "switch": READ_ALL_SITES_SWITCH, "enabled": bool(read_all_sites), "adr": "ADR-0229",
        "by_location_type": {
            osm_filter["location_type"]: dict({"chunks_" + outcome: 0 for outcome in CHUNK_OUTCOMES},
                                              retry_errors = 0)
            for osm_filter in OSM_FILTERS},
        "education_nodes": {"read": 0, "dropped_as_duplicates": 0, "kept": 0},
        "education_node_read_errors": 0,
        "childcare_rows": 0,
        "node_duplicate_distance_meters": float(node_duplicate_distance_meters),
    }

def _warn_read_errors(label, errors, attempts):
    """A read that raises loses that chunk's features silently: any error is a WARNING with its rate."""
    if errors > 0:
        print("[osm.locations] WARNING: {} in {}/{} chunks ({:.1f}%); their features are lost".format(
            label, errors, attempts, 100 * errors / max(attempts, 1)))

def report_read_all_sites(read_report):
    """Print the chunk read outcomes, the education nodes and the childcare rows (ADR-0229).

    Outcomes per (location type, chunk): ``primary`` (``get_buildings`` found features), ``retried``
    (it raised and the read without relations found features), ``nodes_only`` (no way or relation,
    education nodes only) and ``empty`` (no feature at all; ``report_fallback_rates`` counts the
    same chunks as without POIs). A chunk read again without relations is a fallback (its relations
    are lost); its share of the chunks with ways or relations warns above FALLBACK_WARN_RATE. A
    read without relations that raises as well, and a node read that raises, warn whenever they
    occur, with their share of the chunks of the type. Off prints one DISABLED line and no counts.
    """
    if not read_report["enabled"]:
        print("[osm.locations] read all education sites: DISABLED ({}=false); no retry without relations, "
              "no education nodes, no childcare".format(read_report["switch"]))
        return

    for location_type, counts in read_report["by_location_type"].items():
        attempts = sum(counts["chunks_" + outcome] for outcome in CHUNK_OUTCOMES)
        with_ways = counts["chunks_primary"] + counts["chunks_retried"]
        retry_rate = counts["chunks_retried"] / max(with_ways, 1)
        print("[osm.locations] {} chunks read primary {}/{} ({:.1f}%), read without relations after a pyrosm "
              "error {} ({:.1f}%), education nodes only {}, empty {} (retry errors {})".format(
            location_type, counts["chunks_primary"], with_ways, 100 * (1 - retry_rate) if with_ways else 0.0,
            counts["chunks_retried"], 100 * retry_rate, counts["chunks_nodes_only"], counts["chunks_empty"],
            counts["retry_errors"]))
        if retry_rate > FALLBACK_WARN_RATE:
            print("[osm.locations] WARNING: {} {:.1f}% of the chunks with POIs were read without relations "
                  "(> {:.0f}%)".format(location_type, 100 * retry_rate, 100 * FALLBACK_WARN_RATE))
        _warn_read_errors("{} read without relations raised an error (retry error)".format(location_type),
                          counts["retry_errors"], attempts)

    education_counts = read_report["by_location_type"]["education"]
    _warn_read_errors("education node read raised an error",
                      read_report["education_node_read_errors"],
                      sum(education_counts["chunks_" + outcome] for outcome in CHUNK_OUTCOMES))

    nodes = read_report["education_nodes"]
    print("[osm.locations] education nodes read {}, dropped as duplicates {} (a same-type feature within {:.0f} m), "
          "kept {}; node read errors {}; childcare rows {}".format(
        nodes["read"], nodes["dropped_as_duplicates"], read_report["node_duplicate_distance_meters"],
        nodes["kept"], read_report["education_node_read_errors"], read_report["childcare_rows"]))

def location_filter(osm_filter, read_all_sites):
    """The pyrosm filter of one location type: the ``OSM_FILTERS`` entry itself when off; when on, the
    education filter in a new dict with ``EDUCATION_EXTRA_AMENITIES`` appended."""
    if not read_all_sites or osm_filter["location_type"] != "education":
        return osm_filter["filter"]
    custom_filter = copy.deepcopy(osm_filter["filter"])
    custom_filter["amenity"] = custom_filter["amenity"] + EDUCATION_EXTRA_AMENITIES
    return custom_filter

def _quietly(reader, *args, **kwargs):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category = UserWarning)
        warnings.filterwarnings("ignore", category = FutureWarning)
        return reader(*args, **kwargs)

def _has_rows(df):
    return df is not None and len(df) > 0

def _select(df, crs, childcare=False):
    columns = ["geometry"] + [optional for optional in TAG_COLUMNS if optional in df]
    selected = df[columns].to_crs(crs)
    if childcare:
        # Preserve feature identity, age evidence and original geometry before reducing to points.
        selected["kita_shape"] = selected.geometry.to_wkb()
        selected["kita_source"] = (df["osm_type"].astype(str) + "/" + df["id"].astype(str)
                                   if "osm_type" in df else None)
        # Some node tags are dicts. Keep a single serialisable column type.
        selected["kita_tags"] = (df["tags"].map(lambda t: json.dumps(t) if isinstance(t, dict) else t)
                                 if "tags" in df else None)
        selected["kita_name"] = df.get("name")
    return selected

def read_chunk_features(osm, osm_filter, read_all_sites, crs,
                        node_duplicate_distance_meters = _education_sites.NODE_DUPLICATE_DISTANCE_METERS,
                        childcare=False):
    """Read the features of one location type from one chunk; returns ``(frame or None, chunk_report)``.

    The frame holds the tag columns of ``TAG_COLUMNS`` that pyrosm returned and the original
    geometries in ``crs``. ``chunk_report["outcome"]`` is one of ``CHUNK_OUTCOMES`` (see
    ``report_read_all_sites``). With ``read_all_sites`` on (ADR-0229): a raising read is retried on
    ways only, and for education the chunk's nodes are added unless a read way or relation of the
    same type lies within ``node_duplicate_distance_meters``.
    """
    custom_filter = location_filter(osm_filter, read_all_sites)
    chunk_report = {"outcome": "empty", "retry_error": False, "node_read_error": False,
                    "nodes_read": 0, "nodes_dropped_as_duplicates": 0}

    raised = False
    try:
        df_selection = _quietly(osm.get_buildings, custom_filter)
    except (AttributeError, KeyError):
        # pyrosm raises when the chunk has no matching feature, and also when a matched relation has no
        # assembled geometry (a relation clipped by the chunk), which loses every way of the chunk
        df_selection = None
        raised = True

    if _has_rows(df_selection):
        chunk_report["outcome"] = "primary"
    elif raised and read_all_sites:
        # get_buildings requires the building key; keep its filter semantics for the ways-only read
        ways_filter = copy.deepcopy(custom_filter)
        ways_filter.setdefault("building", [True])
        try:
            df_selection = _quietly(osm.get_data_by_custom_criteria, custom_filter = ways_filter,
                                    keep_nodes = False, keep_ways = True, keep_relations = False)
        except (AttributeError, KeyError):
            df_selection = None
            chunk_report["retry_error"] = True
        if _has_rows(df_selection):
            chunk_report["outcome"] = "retried"

    df_selection = _select(df_selection, crs, childcare) if _has_rows(df_selection) else None

    if read_all_sites and osm_filter["location_type"] == "education":
        try:
            df_nodes = _quietly(osm.get_data_by_custom_criteria, custom_filter = copy.deepcopy(custom_filter),
                                keep_nodes = True, keep_ways = False, keep_relations = False)
        except (AttributeError, KeyError):
            df_nodes = None
            chunk_report["node_read_error"] = True

        if _has_rows(df_nodes):
            df_nodes = _select(df_nodes[df_nodes.geometry.geom_type == "Point"], crs, childcare)
            duplicate = _education_sites.duplicate_education_nodes(
                df_nodes, df_selection, node_duplicate_distance_meters)
            chunk_report["nodes_read"] = len(df_nodes)
            chunk_report["nodes_dropped_as_duplicates"] = int(duplicate.sum())
            df_nodes = df_nodes[~duplicate.to_numpy()]
            if len(df_nodes) > 0:
                if df_selection is None:
                    df_selection = df_nodes
                    chunk_report["outcome"] = "nodes_only"
                else:
                    df_selection = pd.concat([df_selection, df_nodes], ignore_index = True)

    return df_selection, chunk_report

def configure(context):
    context.stage("eqasim_common.data.osm.chunked")
    context.stage("data.spatial.municipalities")
    context.stage("data.spatial.iris")

    # Retry broken chunks without relations, read education nodes and childcare (ADR-0229)
    context.config(READ_ALL_SITES_SWITCH, True)
    context.config("kita_service_areas", True)
    # Metres; a node this close to a read same-type way or relation is not read (ADR-0229 decision 6)
    context.config(NODE_DUPLICATE_DISTANCE_KEY, _education_sites.NODE_DUPLICATE_DISTANCE_METERS)

def execute(context):
    df_zones = context.stage("data.spatial.iris")[["geometry", "commune_id", "iris_id"]]
    chunk_ids = context.stage("eqasim_common.data.osm.chunked")
    read_all_sites = context.config(READ_ALL_SITES_SWITCH)
    childcare = context.config("kita_service_areas")
    node_duplicate_distance_meters = float(context.config(NODE_DUPLICATE_DISTANCE_KEY))
    if not node_duplicate_distance_meters >= 0.0:
        raise ValueError("{} must be a distance >= 0 metres, got {!r}".format(
            NODE_DUPLICATE_DISTANCE_KEY, context.config(NODE_DUPLICATE_DISTANCE_KEY)))

    df_locations = []
    # Fallback counters (CLAUDE.md "Fallback transparency")
    chunk_attempts = 0
    chunks_dropped = 0
    poi_total = 0
    floors_defaulted = 0
    read_report = new_read_report(read_all_sites, node_duplicate_distance_meters)

    for osm_filter in OSM_FILTERS:
        print("Processing {} ...".format(osm_filter["location_type"]))
        type_counts = read_report["by_location_type"][osm_filter["location_type"]]

        for chunk in context.progress(chunk_ids, total = len(chunk_ids)):
            osm = pyrosm.OSM("{}/{}.osm.pbf".format(context.path("eqasim_common.data.osm.chunked"), chunk))
            df_selection, chunk_report = read_chunk_features(
                osm, osm_filter, read_all_sites, df_zones.crs, node_duplicate_distance_meters,
                childcare=childcare and osm_filter["location_type"] == "education")

            chunk_attempts += 1
            # No POIs of this type: pyrosm raised (and the retry found none), or returned None or an empty frame
            if df_selection is None or len(df_selection) == 0:
                chunks_dropped += 1

            if read_all_sites:
                type_counts["chunks_" + chunk_report["outcome"]] += 1
                type_counts["retry_errors"] += int(chunk_report["retry_error"])
                read_report["education_node_read_errors"] += int(chunk_report["node_read_error"])
                read_report["education_nodes"]["read"] += chunk_report["nodes_read"]
                read_report["education_nodes"]["dropped_as_duplicates"] += chunk_report["nodes_dropped_as_duplicates"]
                read_report["education_nodes"]["kept"] += \
                    chunk_report["nodes_read"] - chunk_report["nodes_dropped_as_duplicates"]

            if df_selection is not None and len(df_selection) > 0:
                columns = list(df_selection.columns)

                # Education sites that contain their own buildings are flagged on the polygons of this
                # chunk, before the centroid replaces them (ADR-0229); every other location type is False.
                if osm_filter["location_type"] == "education":
                    site_columns = _education_sites.classify_education_sites(df_selection, read_all_sites)
                    for column in site_columns.columns:
                        df_selection[column] = site_columns[column]
                else:
                    df_selection[_education_sites.FLAG_COLUMN] = False
                    df_selection[_education_sites.KEPT_TYPED_OTHERWISE_COLUMN] = False

                df_selection["area"] = df_selection["geometry"].area
                df_selection["geometry"] = df_selection["geometry"].centroid

                # Fix area (in one case negative)
                df_selection["area"] = np.abs(df_selection["area"])

                # Handle number of floors
                if "building:levels" in columns:
                    df_selection["floors"] = pd.to_numeric(df_selection["building:levels"], errors = "coerce")
                    df_selection = df_selection.drop(columns = ["building:levels"])
                else:
                    df_selection["floors"] = np.nan

                poi_total += len(df_selection)
                floors_defaulted += int(df_selection["floors"].isna().sum())
                df_selection["floors"] = df_selection["floors"].fillna(DEFAULT_FLOORS)
                df_selection["floors"] = np.maximum(df_selection["floors"], 1) # avoid negative

                df_local = df_zones[df_zones["commune_id"] == chunk]
                df_selection = gpd.sjoin(df_selection, df_local[["commune_id", "iris_id", "geometry"]])
                df_selection = df_selection.drop(columns = ["index_right"])

                df_selection["location_type"] = osm_filter["location_type"]
                if read_all_sites and osm_filter["location_type"] == "education" and "amenity" in df_selection:
                    read_report["childcare_rows"] += int((df_selection["amenity"] == "childcare").sum())
                df_locations.append(df_selection)
    
    report_fallback_rates(chunk_attempts, chunks_dropped, poi_total, floors_defaulted)
    report_read_all_sites(read_report)
    with open(os.path.join(context.path(), "osm_locations_report.json"), "w", encoding = "utf-8") as handle:
        json.dump(read_report, handle, indent = 2, sort_keys = True)

    df_locations = pd.concat(df_locations)

    if not "floors" in df_locations: df_locations["floors"] = np.nan
    df_locations["floors"] = df_locations["floors"].fillna(DEFAULT_FLOORS).astype(int)

    return df_locations

def validate(context):
    return {
        "helpers": synpp_tokens.source_token(
            _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
            stage_label=__name__ + ".validate()"),
    }
