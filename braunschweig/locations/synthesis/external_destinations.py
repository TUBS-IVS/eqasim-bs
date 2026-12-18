"""External workplace Gemeinde from the VerBindungen 2019 home-cell flows (#419, experimental, default off).

Production gives every out-commuter a destination KREIS from the BA Pendleratlas and a destination
GEMEINDE inside it from the primary-location assignment over ``braunschweig.data.external_workplaces``,
whose employees split the Kreis flow by population. With
``braunschweig.verbindungen.external_workplaces_by_home`` the Kreis stays and only the Gemeinde is
redrawn: from the VerBindungen QZM commuter flows out of the worker's home cell into that Kreis, a
destination cell's flow split over its Gemeinden by their employee weights.

The drawn Gemeinden of one (home cell, destination Kreis) group are then handed to the group's workers
by rank: the farthest drawn Gemeinde (straight line from the group's mean home) to the worker with the
longest donor commute distance, as the far-class rank of ``synthesis.population.spatial.primary.locations``
does for production (ADR-0164). The draw fixes the Gemeinde shares; the rank only decides who gets which.

Workers whose (home cell, Kreis) pair has no VerBindungen flow, or whose home cell is unknown, keep their
production Gemeinde (fallback, counted and logged).

ASSUMPTION: VerBindungen removes relations below 10 commuters (``braunschweig.data.verbindungen.work_od``), so
inside a covered group a destination cell without a published flow gets probability 0; the draw concentrates
on the cells with published flows. The share of the commuter mass that reaches an external Gemeinde workplace is
counted (``weights``), the censored mass is not observable. Measured against the BA 2025 Gemeinde table in run
manifest ``docs/runs/i419-verbindungen-external-destinations-100pct-2026-12-18.yml``.
"""

import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig.data.verbindungen import work_od, zones

#: Second element of the random stream, so the draw never shares a stream with another stage.
STREAM = 419
#: Config key and default of the fallback share above which the stage warns (primary method mostly unused).
WARN_FALLBACK_SHARE_KEY = "braunschweig.verbindungen.external_fallback_warn_share"
WARN_FALLBACK_SHARE = 0.5
#: Fixed routed-distance thresholds (km) whose crossings are counted; the far threshold of the day absence
#: (``commute_day_far_threshold_km``) is passed in and counted as ``under_far``/``over_far``.
CROSSING_THRESHOLDS_KM = (50, 100)
logger = logging.getLogger(__name__)


def weights(cells, relations, places):
    """Destination-Gemeinde probabilities per (origin cell, destination Kreis).

    ``cells``: national VerBindungen cells with ``zell_id`` and ``ags_0``; ``relations``: QZM rows
    (``wo_zell_id``, ``ao_zell_id``, ``gesamtpendler``) whose origin lies in the study area and whose
    destination lies outside it; ``places``: workplaces with ``commune_id`` and ``employees``, of which
    the ``EXT<AGS8>`` rows are the external Gemeinden. Each destination cell's flow is split over its
    Gemeinden by employees; Gemeinden without employees take nothing. Returns ``(probabilities, counts)``:
    ``origin, district, commune_id, probability`` with probabilities summing to 1 per (origin, district), and
    the commuter mass in and mapped to an external Gemeinde workplace plus the Gemeinden dropped for having no
    employees.
    """
    external = places.loc[places.commune_id.str.startswith("EXT"), ["commune_id", "employees"]].copy()
    if (external.commune_id.duplicated().any() or not external.commune_id.str.fullmatch(r"EXT\d{8}").all()
            or not np.isfinite(external.employees).all() or external.employees.lt(0).any()):
        raise ValueError("Invalid external municipality pool: ids must be unique EXT<AGS8>, employees finite and >= 0")
    lookup = cells[["zell_id", "ags_0"]].copy()
    lookup["zell_id"] = lookup.zell_id.astype(str)
    lookup["codes"] = lookup.ags_0.map(zones.parse_ags_list)
    if lookup.zell_id.duplicated().any() or lookup.codes.map(len).eq(0).any():
        raise ValueError("Missing or repeated VerBindungen cell in the national cell table")
    lookup["district"] = lookup.codes.map(lambda codes: codes[0][:5])
    lookup = lookup.explode("codes")
    if not lookup.codes.str[:5].eq(lookup.district).all():
        raise ValueError("A VerBindungen cell crosses a Kreis boundary")
    lookup["commune_id"] = "EXT" + lookup.codes
    lookup = lookup.merge(external, on="commune_id", validate="m:1")
    without_employees = int(lookup.employees.le(0).sum())
    lookup = lookup.loc[lookup.employees.gt(0)].copy()
    lookup["split"] = lookup.employees / lookup.groupby("zell_id").employees.transform("sum")
    joined = relations.merge(lookup, left_on="ao_zell_id", right_on="zell_id")
    joined["mass"] = joined.gesamtpendler * joined.split
    mapped = float(joined.mass.sum())
    total = float(relations.gesamtpendler.sum())
    logger.info("[external destinations] VerBindungen commuter mass on destination cells with an external "
                "Gemeinde workplace: %.0f/%.0f (%.1f%%)", mapped, total, 100.0 * mapped / max(total, 1.0))
    if total and mapped < total / 2:
        logger.warning("[external destinations] most VerBindungen commuter mass falls outside the external "
                       "Gemeinde workplaces: check the Gemeinde keys of both sources")
    result = joined.groupby(["wo_zell_id", "district", "commune_id"], as_index=False).mass.sum()
    result = result.rename(columns={"wo_zell_id": "origin"})
    result["probability"] = result.mass / result.groupby(["origin", "district"]).mass.transform("sum")
    counts = dict(commuter_mass_leaving=total, commuter_mass_mapped=mapped,
                  gemeinden_without_employees=without_employees)
    return result[["origin", "district", "commune_id", "probability"]], counts


def origin_cells(homes, cells, cell_commune):
    """VerBindungen home cell per household (index ``household_id``; NaN where none is found).

    The registered home commune decides: a commune inside one cell takes that cell; a commune split over
    several cells takes the cell that contains the home point, among that commune's cells only.
    """
    homes = homes.set_index("household_id", verify_integrity=True)
    mapping = cell_commune[["commune_id", "cell_id"]].drop_duplicates()
    split = mapping.commune_id.duplicated(keep=False)
    origin = homes.commune_id.map(mapping.loc[~split].set_index("commune_id").cell_id)
    ambiguous = homes.commune_id.isin(mapping.loc[split, "commune_id"])
    if ambiguous.any():
        hits = gpd.sjoin(homes.loc[ambiguous, ["commune_id", "geometry"]],
                         cells[["cell_id", "geometry"]], how="inner", predicate="within")
        allowed = pd.MultiIndex.from_frame(mapping)
        hits = hits.loc[pd.MultiIndex.from_frame(hits[["commune_id", "cell_id"]]).isin(allowed)]
        if not hits.index.is_unique:
            raise ValueError("A home lies in more than one VerBindungen cell of its commune")
        origin.loc[hits.index] = hits.cell_id
    logger.info("[external destinations] home cell by commune %d, by point in a split commune %d, unresolved %d",
                int((~ambiguous & origin.notna()).sum()), int((ambiguous & origin.notna()).sum()),
                int(origin.isna().sum()))
    return origin


def rank_by_donor_distance(drawn_distance_m, donor_distance_m):
    """Order the drawn destinations so the farthest goes to the longest donor commute distance.

    Both arrays belong to one group, in the group's worker order. Returns, per worker, the index into
    the drawn destinations. A missing donor distance takes the group's median donor distance (0 when
    the group has none), as ``define_far_class_rank_ordering`` does (ADR-0164). Ties keep input order.
    """
    desired = np.asarray(donor_distance_m, dtype=float)
    finite = np.isfinite(desired)
    desired = np.where(finite, desired, np.median(desired[finite]) if finite.any() else 0.0)
    pick = np.empty(len(desired), dtype=int)
    pick[np.argsort(desired, kind="mergesort")] = np.argsort(np.asarray(drawn_distance_m, dtype=float),
                                                              kind="mergesort")
    return pick


def assign(work, persons, homes, cells, cell_commune, places, probabilities, donor_distance, seed, detour,
           far_threshold_km, warn_fallback_share=WARN_FALLBACK_SHARE):
    """Redraw the external workers' Gemeinde inside their assigned Kreis; return (work, counts).

    ``work``: workplaces (``person_id``, ``commune_id``, ``location_id``, ``geometry``), external rows with
    ``EXT<AGS8>`` ids; ``persons``: ``person_id``, ``household_id``; ``homes``: ``household_id``,
    ``commune_id``, home point; ``cells``/``cell_commune``: the study-area VerBindungen cells and their
    commune mapping; ``places``: the workplace pool; ``probabilities``: output of ``weights``;
    ``donor_distance``: Series of donor work commute distances (m, straight line) by ``person_id``;
    ``seed``: the pipeline seed; ``detour``: routed/straight factor for the crossing counts;
    ``far_threshold_km``: the far threshold of the day absence (routed km, strictly beyond counts as far);
    ``warn_fallback_share``: fallback share above which a warning is logged.
    All geometries in EPSG:25832. Every worker keeps the Kreis; workers outside a covered
    (home cell, Kreis) group keep their workplace.
    """
    for frame in (homes, cells, places):
        if frame.crs is None or frame.crs.to_epsg() != 25832:
            raise ValueError("External workplace assignment requires EPSG:25832 geometries")
    if not probabilities.commune_id.str[3:8].eq(probabilities.district).all():
        raise ValueError("A destination Gemeinde lies outside its Kreis")
    draws = probabilities.sort_values(["origin", "district", "commune_id"]).reset_index(drop=True)
    grouped = draws.groupby(["origin", "district"])
    if (not np.allclose(grouped.probability.sum(), 1) or draws.probability.isna().any()
            or draws.probability.lt(0).any()):
        raise ValueError("External Gemeinde probabilities must be non-negative and sum to 1 per group")
    by_town = places.loc[places.commune_id.str.startswith("EXT")].set_index("commune_id", verify_integrity=True)
    subset = work.loc[work.commune_id.str.startswith("EXT")].set_index("person_id", verify_integrity=True)
    subset = subset.sort_index()
    household = persons.set_index("person_id", verify_integrity=True).household_id.loc[subset.index]
    points = homes.set_index("household_id", verify_integrity=True).geometry.reindex(household)
    points.index = subset.index
    relevant = homes.loc[homes.household_id.isin(household)]
    origins = household.map(origin_cells(relevant, cells, cell_commune))
    target = pd.DataFrame({"origin": origins, "district": subset.commune_id.str[3:8]})
    wanted = donor_distance.reindex(subset.index).to_numpy(dtype=float)
    rng = np.random.default_rng([seed, STREAM])
    chosen = subset.commune_id.copy()
    covered = 0
    median_filled = 0
    lookup = grouped.indices
    position = pd.Series(np.arange(len(subset)), index=subset.index)
    for key, ids in target.dropna().groupby(["origin", "district"]).groups.items():
        if key not in lookup:
            continue
        options = draws.iloc[lookup[key]]
        drawn = rng.choice(options.commune_id.to_numpy(), size=len(ids), p=options.probability.to_numpy())
        group_points = points.loc[ids]
        centre = np.array([group_points.x.mean(), group_points.y.mean()])
        drawn_points = by_town.geometry.loc[drawn]
        drawn_distance = np.hypot(drawn_points.x.to_numpy() - centre[0], drawn_points.y.to_numpy() - centre[1])
        group_wanted = wanted[position.loc[ids].to_numpy()]
        chosen.loc[ids] = drawn[rank_by_donor_distance(drawn_distance, group_wanted)]
        covered += len(ids)
        median_filled += int((~np.isfinite(group_wanted)).sum())
    if not chosen.str[3:8].equals(target.district):
        raise ValueError("External assignment changed a destination Kreis")
    changed = chosen.loc[chosen.ne(subset.commune_id)]
    result = work.copy()
    update = result.person_id.isin(changed.index)
    new_towns = result.loc[update, "person_id"].map(changed)
    for name in ("location_id", "geometry"):
        result.loc[update, name] = by_town.loc[new_towns, name].array
    result.loc[update, "commune_id"] = new_towns.to_numpy()
    count = len(subset)
    counts = dict(external=count, covered=covered, changed=len(changed), fallback=count - covered,
                  missing_home_cell=int(target.origin.isna().sum()),
                  missing_donor_distance_ranked_at_median=median_filled,
                  fallback_share=(count - covered) / max(count, 1))
    logger.info("[external destinations] primary (VerBindungen draw, distance rank) %d/%d (%.1f%%), "
                "fallback (production Gemeinde kept) %d (%.1f%%); changed %d; without home cell %d; "
                "ranked at the group median for a missing donor distance %d", covered, count, 100.0 * covered / max(count, 1), count - covered,
                100.0 * counts["fallback_share"], len(changed), counts["missing_home_cell"],
                counts["missing_donor_distance_ranked_at_median"])
    if counts["fallback_share"] > warn_fallback_share:
        logger.warning("[external destinations] most external workers kept the production Gemeinde: %s", counts)
    before = points.distance(gpd.GeoSeries(subset.geometry.array, index=subset.index, crs=25832)) * detour / 1000
    after = points.distance(by_town.geometry.loc[chosen].set_axis(chosen.index)) * detour / 1000
    for threshold in CROSSING_THRESHOLDS_KM:
        old, new = before.ge(threshold), after.ge(threshold)
        counts[f"under_{threshold}"] = int((old & ~new).sum())
        counts[f"over_{threshold}"] = int((~old & new).sum())
    old, new = before.gt(far_threshold_km), after.gt(far_threshold_km)
    counts.update(far_threshold_km=float(far_threshold_km), under_far=int((old & ~new).sum()),
                  over_far=int((~old & new).sum()))
    return result, counts


def read_weights(folder, cells, places):
    """Read the national cells and the QZM flows from ``folder`` and return ``weights`` (probabilities, counts)
    for the flows that leave the study area (origin among ``cells.cell_id``, destination outside)."""
    folder = Path(folder)
    national = gpd.read_file(f"zip://{folder / zones.SHAPE_ZIP}!{zones.LAYER}.shp", ignore_geometry=True)
    od = work_od.read_qzm_csv(folder / work_od.QZM_NAME)
    external = od.wo_zell_id.isin(cells.cell_id) & ~od.ao_zell_id.isin(cells.cell_id)
    if not external.any():
        raise ValueError("No VerBindungen relations leave the study area: check the cell ids of both files")
    return weights(national, od.loc[external], places)
