"""Experimental VerBindungen destination choice conditional on the assigned BA district."""

import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig.data.verbindungen import work_od, zones

STREAM = 419
logger = logging.getLogger(__name__)


def weights(cells, relations, places):
    """Split each observed destination cell by D's employee weights, then normalise within Kreis."""
    external = places.loc[places.commune_id.str.startswith("EXT"), ["commune_id", "employees"]].copy()
    if (external.commune_id.duplicated().any() or not external.commune_id.str.fullmatch(r"EXT\d{8}").all()
            or not np.isfinite(external.employees).all() or external.employees.lt(0).any()):
        raise ValueError("Invalid external municipality pool")
    lookup = cells[["zell_id", "ags_0"]].copy()
    lookup["zell_id"] = lookup.zell_id.astype(str)
    lookup["codes"] = lookup.ags_0.map(zones.parse_ags_list)
    if lookup.zell_id.duplicated().any() or lookup.codes.map(len).eq(0).any():
        raise ValueError("Missing or repeated VerBindungen cell")
    lookup["district"] = lookup.codes.map(lambda codes: codes[0][:5])
    lookup = lookup.explode("codes")
    if not lookup.codes.str[:5].eq(lookup.district).all():
        raise ValueError("VerBindungen cell crosses a district boundary")
    lookup["commune_id"] = "EXT" + lookup.codes
    lookup = lookup.merge(external, on="commune_id", validate="m:1")
    lookup = lookup.loc[lookup.employees.gt(0)].copy()
    lookup["split"] = lookup.employees / lookup.groupby("zell_id").employees.transform("sum")
    joined = relations.merge(lookup, left_on="ao_zell_id", right_on="zell_id")
    joined["mass"] = joined.gesamtpendler * joined.split
    mapped = round(float(joined.mass.sum()))
    total = int(relations.gesamtpendler.sum())
    logger.info("External OD commuter mass on representable destination cells %d/%d", mapped, total)
    if total and mapped < total / 2:
        logger.warning("Most external OD commuter mass is outside the available destinations")
    result = joined.groupby(["wo_zell_id", "district", "commune_id"], as_index=False).mass.sum()
    result = result.rename(columns={"wo_zell_id": "origin"})
    result["probability"] = result.mass / result.groupby(["origin", "district"]).mass.transform("sum")
    return result[["origin", "district", "commune_id", "probability"]]


def origin_cells(homes, cells, cell_commune):
    """Keep the registered commune authoritative even near a boundary."""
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
            raise ValueError("Ambiguous VerBindungen home cell")
        origin.loc[hits.index] = hits.cell_id
    logger.info("Home cell by commune %d, split commune %d, unresolved %d",
                int((~ambiguous & origin.notna()).sum()), int((ambiguous & origin.notna()).sum()),
                int(origin.isna().sum()))
    return origin


def assign(work, persons, homes, cells, cell_commune, places, probabilities, seed, detour):
    """Keep actual workers and assigned districts fixed, including unsupported pairs."""
    for frame in (homes, cells, places):
        if frame.crs is None or frame.crs.to_epsg() != 25832:
            raise ValueError("External workplace assignment requires EPSG:25832")
    if not probabilities.commune_id.str[3:8].eq(probabilities.district).all():
        raise ValueError("Destination outside the assigned district")
    draws = probabilities.sort_values(["origin", "district", "commune_id"])
    grouped = draws.groupby(["origin", "district"])
    if (not np.allclose(grouped.probability.sum(), 1) or draws.probability.isna().any()
            or draws.probability.lt(0).any()):
        raise ValueError("Invalid external municipality probabilities")
    by_town = places.loc[places.commune_id.str.startswith("EXT")].set_index("commune_id", verify_integrity=True)
    subset = work.loc[work.commune_id.str.startswith("EXT")].set_index("person_id", verify_integrity=True)
    subset = subset.sort_index()
    hh = persons.set_index("person_id", verify_integrity=True).household_id
    points = homes.set_index("household_id", verify_integrity=True).geometry.reindex(hh.loc[subset.index])
    points.index = subset.index
    relevant = homes.loc[homes.household_id.isin(hh.loc[subset.index])]
    origins = hh.loc[subset.index].map(origin_cells(relevant, cells, cell_commune))
    target = pd.DataFrame({"origin": origins, "district": subset.commune_id.str[3:8]})
    rng = np.random.default_rng([seed, STREAM])
    chosen = subset.commune_id.copy()
    covered = 0
    lookup = grouped.indices
    for key, ids in target.dropna().groupby(["origin", "district"]).groups.items():
        if key not in lookup:
            continue
        options = draws.iloc[lookup[key]]
        chosen.loc[ids] = rng.choice(options.commune_id, size=len(ids), p=options.probability)
        covered += len(ids)
    if not chosen.str[3:8].equals(target.district):
        raise ValueError("External assignment changed a destination district")
    changed = chosen.loc[chosen.ne(subset.commune_id)]
    result = work.copy()
    update = result.person_id.isin(changed.index)
    new_towns = result.loc[update, "person_id"].map(changed)
    for name in ("location_id", "geometry"):
        result.loc[update, name] = by_town.loc[new_towns, name].array
    result.loc[update, "commune_id"] = new_towns.to_numpy()
    count = len(subset)
    info = dict(external=count, covered=covered, changed=len(changed), fallback=count - covered,
                missing_home_cell=int(target.origin.isna().sum()), fallback_share=(count - covered) / max(count, 1))
    if info["fallback"] > covered:
        logger.warning("Most external assignments use the original destination: %s", info)
    before = points.distance(gpd.GeoSeries(subset.geometry.array, index=subset.index, crs=25832)) * detour / 1000
    new_points = by_town.loc[chosen, "geometry"].set_axis(chosen.index)
    after = points.distance(new_points) * detour / 1000
    for threshold in (50, 100, 200):
        old = before.gt(threshold) if threshold == 200 else before.ge(threshold)
        new = after.gt(threshold) if threshold == 200 else after.ge(threshold)
        info[f"under_{threshold}"] = int((old & ~new).sum())
        info[f"over_{threshold}"] = int((~old & new).sum())
    return result, info


def read_weights(folder, cells, places):
    folder = Path(folder)
    national = gpd.read_file(f"zip://{folder / zones.SHAPE_ZIP}!{zones.LAYER}.shp", ignore_geometry=True)
    od = work_od.read_qzm_csv(folder / work_od.QZM_NAME)
    external = od.wo_zell_id.isin(cells.cell_id) & ~od.ao_zell_id.isin(cells.cell_id)
    if not external.any():
        raise ValueError("No VerBindungen relations leave the study area")
    return weights(national, od.loc[external], places)
