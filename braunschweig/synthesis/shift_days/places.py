"""The place of every workplace: type, shift-place flag, town and site (issue #709, ADR-0219 decision 9).

A *place* is the building a workplace candidate stands for. Its type comes from the building's use class
through the committed place-type table (``place_fit.read_place_types``, joined on the cleaned class
``bosserhof_class_clean`` of ``braunschweig.data.building_potentials``, the same key as
``place_fit.shift_weight_share_by_unit``). Production, logistics and care are the shift places
(``place_fit.SHIFT_PLACE_TYPES``).

A *site* is a row of the pinned-sites table of the 2025 work-potential release (every row, whatever its
status). It names the buildings of one establishment. A site changes no type and no weight: it is a name for
the reports (the exchange, the measurement and the analyses).

A workplace has NO place when it is a synthetic centroid (``fake``) or an external workplace (``commune_id``
starting with ``EXT``): type ``other``, no shift place, no site. Every other workplace must carry the id of a
building of the building file; one that does not raises (the building potentials are switched off, or the
candidates and the building file belong to different runs). Nothing is replaced silently.
"""
from __future__ import annotations

import logging
from typing import Mapping

import numpy as np
import pandas as pd

from braunschweig.data.building_potentials_release import parse_building_ids
from braunschweig.synthesis.shift_days import place_fit

logger = logging.getLogger(__name__)

EXTERNAL_PREFIX = "EXT"
OTHER_TYPE = "other"
NO_SITE = ""
PLACE_COLUMNS = ["location_id", "has_place", "place_type", "is_shift_place", "town", "site_id"]
WEIGHT_CLASSES = ("early", "late", "evening")


def _site_of_building(sites: pd.DataFrame) -> tuple[dict, list]:
    """``({supplier building id: site id}, [site ids without building ids])`` over EVERY row of ``sites``.

    Raises
    ------
    ValueError
        On a site id used twice, or on a building that two sites hold (both sites named).
    """
    missing = {"site_id", "building_ids"} - set(sites.columns)
    if missing:
        raise ValueError("the pinned-sites table lacks the columns %s" % sorted(missing))
    duplicated = sites["site_id"][sites["site_id"].duplicated()].tolist()
    if duplicated:
        raise ValueError("site id %s appears twice in the pinned-sites table" % duplicated)
    owner, without_ids = {}, []
    for site_id, building_ids in zip(sites["site_id"], sites["building_ids"]):
        ids = [] if pd.isna(building_ids) else parse_building_ids(building_ids)
        if not ids:
            without_ids.append(site_id)
        for building in ids:
            if building in owner:
                raise ValueError("building %s belongs to two sites: %s and %s" % (building, owner[building], site_id))
            owner[building] = site_id
    return owner, without_ids


def shift_sites(sites: pd.DataFrame, excluded_buildings: list[str]) -> pd.DataFrame:
    """Remove independently operated buildings from shift rosters, leaving release weights intact."""
    if not isinstance(excluded_buildings, list) or not all(isinstance(s, str) for s in excluded_buildings):
        raise ValueError("excluded_site_buildings must be a list of supplier building ids")
    if not excluded_buildings:
        return sites
    owners, _ = _site_of_building(sites)
    excluded = set(excluded_buildings)
    unknown = excluded.difference(owners)
    if unknown:
        raise ValueError("excluded_site_buildings absent from pinned sites: %s" % sorted(unknown))
    result = sites.copy()
    for site in {owners[key] for key in excluded}:
        mask = result["site_id"] == site
        ids = parse_building_ids(result.loc[mask, "building_ids"].item())
        result.loc[mask, "building_ids"] = "|".join(key for key in ids if key not in excluded)
    return result


def places_of_workplaces(workplaces: pd.DataFrame, buildings: pd.DataFrame, place_types: pd.DataFrame,
                         sites: pd.DataFrame) -> pd.DataFrame:
    """Place type, shift-place flag, town and site of every workplace candidate.

    Parameters
    ----------
    workplaces : pandas.DataFrame
        ``location_id, building_id, fake, commune_id`` (``braunschweig.locations.work``); ``building_id`` is
        the stage id of ``braunschweig.data.building_potentials`` (nullable integer).
    buildings : pandas.DataFrame
        ``building_id, source_building_id, bosserhof_class_clean`` of ``braunschweig.data.building_potentials``.
    place_types : pandas.DataFrame
        ``bosserhof_class, place_type`` (``place_fit.read_place_types``); must cover every use class of
        ``buildings``.
    sites : pandas.DataFrame
        The pinned-sites table: ``site_id, building_ids`` (supplier ids separated by ``|``); any other column
        is ignored.

    Returns
    -------
    pandas.DataFrame
        ``location_id, has_place, place_type, is_shift_place, town, site_id`` in the row order of
        ``workplaces``. ``town`` is ``commune_id`` (also without a place); ``site_id`` is empty where the
        building belongs to no site.

    Raises
    ------
    ValueError
        A use class missing from ``place_types`` (named), a workplace with a place but no building (the
        building potentials are off), a building id the building file does not hold, a duplicated building
        id, a building in two sites, a duplicated site id.
    """
    if not buildings["building_id"].is_unique:
        raise ValueError("the building file names a building id twice")
    unknown = sorted(set(buildings["bosserhof_class_clean"]) - set(place_types["bosserhof_class"]))
    if unknown:
        raise ValueError("use class(es) %s missing from the place type table; add them before using the places"
                         % unknown)
    owner, _ = _site_of_building(sites)

    commune = workplaces["commune_id"].astype(str)
    has_place = ~(workplaces["fake"].astype(bool) | commune.str.startswith(EXTERNAL_PREFIX))
    has_place = has_place.to_numpy()

    # Everything below works by POSITION (numpy), so a workplace frame with a repeated index label is safe.
    location_id = workplaces["location_id"].to_numpy()
    building_id = workplaces["building_id"].astype("Int64")
    no_building = has_place & building_id.isna().to_numpy()
    if no_building.any():
        raise ValueError("%d workplace(s) with a place have no building (first: %s): the shift features need the "
                         "building potentials (work_building_potentials true); the work candidates must come from "
                         "the building file" % (int(no_building.sum()), location_id[no_building][0]))
    ids = building_id.to_numpy(dtype="int64", na_value=-1)[has_place]
    absent = sorted(set(ids.tolist()) - set(buildings["building_id"].astype(int)))
    if absent:
        raise ValueError("workplace building id(s) %s are not in the building file; the work candidates and the "
                         "building file are from different runs" % absent[:5])

    by_building = buildings.set_index(buildings["building_id"].astype(int))
    type_of_class = dict(zip(place_types["bosserhof_class"], place_types["place_type"]))
    place_type = np.full(len(workplaces), OTHER_TYPE, dtype=object)
    site_id = np.full(len(workplaces), NO_SITE, dtype=object)
    place_type[has_place] = by_building.loc[ids, "bosserhof_class_clean"].map(type_of_class).to_numpy()
    site_id[has_place] = by_building.loc[ids, "source_building_id"].map(owner).fillna(NO_SITE).to_numpy()

    out = pd.DataFrame({"location_id": location_id, "has_place": has_place, "place_type": place_type,
                        "is_shift_place": np.isin(place_type, place_fit.SHIFT_PLACE_TYPES) & has_place,
                        "town": commune.to_numpy(), "site_id": site_id}, columns=PLACE_COLUMNS)
    logger.info("[places] %d workplaces: %d with a place (%d at shift places, %d in a site), %d without a place",
                len(out), int(has_place.sum()), int(out["is_shift_place"].sum()), int((out["site_id"] != NO_SITE).sum()),
                int((~has_place).sum()))
    return out


def site_coverage(places: pd.DataFrame, buildings: pd.DataFrame, sites: pd.DataFrame) -> dict:
    """Which sites the places can and cannot name (the stage report).

    Returns
    -------
    dict
        ``sites_total``; ``sites_located`` (at least one building id found in the building file);
        ``sites_not_locatable`` (no building ids at all: the site cannot be placed);
        ``sites_with_unknown_building_ids`` (``{site: [ids the building file does not hold]}``);
        ``sites_without_workers`` (located, but no workplace of the candidates stands in it).
    """
    owner, without_ids = _site_of_building(sites)
    known = set(buildings["source_building_id"].astype(str))
    unknown, located = {}, set()
    for building, site in owner.items():
        if building in known:
            located.add(site)
        else:
            unknown.setdefault(site, []).append(building)
    with_workers = set(places["site_id"]) - {NO_SITE}
    return {"sites_total": int(len(sites)), "sites_located": len(located),
            "sites_not_locatable": [s for s in sites["site_id"] if s in set(without_ids)],
            "sites_with_unknown_building_ids": unknown,
            "sites_without_workers": [s for s in sites["site_id"] if s in located and s not in with_workers]}


def place_weights(places: pd.DataFrame, weights: Mapping[str, float]) -> pd.DataFrame:
    """Weight of every workplace per work-time class: the class weight at a shift place, 1.0 elsewhere.

    Pure: the weights come from the caller (the exchange of ADR-0219 decision 10), this module reads no weights table.

    Parameters
    ----------
    places : pandas.DataFrame
        The frame of :func:`places_of_workplaces` (``location_id, is_shift_place``).
    weights : Mapping[str, float]
        One weight per class of :data:`WEIGHT_CLASSES` (``early, late, evening``), each finite and non-negative.
        Zero is legal: a config override of the exchange may set it, and the exchange never draws a slot of weight
        zero (shift places then take no part for that class).

    Returns
    -------
    pandas.DataFrame
        ``location_id, weight_early, weight_late, weight_evening``.
    """
    missing = [name for name in WEIGHT_CLASSES if name not in weights]
    if missing:
        raise ValueError("the place weights lack the class(es) %s" % missing)
    out = pd.DataFrame({"location_id": places["location_id"].to_numpy()})
    for name in WEIGHT_CLASSES:
        value = float(weights[name])
        if not value >= 0 or value == float("inf"):
            raise ValueError("the place weight of class %s must be finite and non-negative, got %r" % (name, value))
        out["weight_" + name] = places["is_shift_place"].map({True: value, False: 1.0}).to_numpy(dtype=float)
    return out
