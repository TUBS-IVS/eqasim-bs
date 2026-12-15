"""Prepare HBEFA 5.1 candidate keys on the final household inventory (ADR-0251).

These are proposed archive attributes, not active MATSim types. The existing
category and size still apply. Never change the draw, type ID or actual proxy.
"""

import logging

from braunschweig.synthesis.vehicles import hbefa

LOG = logging.getLogger(__name__)
_TARGET = ["hbefa_target_tech", "hbefa_target_emission", "hbefa_target_proxy"]
_FUEL = {
    "Benzin/Elektro": "petrol", "Diesel/Elektro": "diesel",
    "Benzin/Elektro Plug-in": "petrol", "Diesel/Elektro Plug-in": "diesel",
}


def _candidate(drive, detail, euro, evidence, status, substage=None):
    # B29 can have several codes for a single stage. A simulated label alone
    # cannot select one of several different technical versions.
    conflict = status == "conflict"
    stages = set()
    if substage is not None and euro == "euro6" and status in ("single_group", "unique_code"):
        stages = set(evidence.split("|"))

    if drive in ("petrol", "diesel"):
        if substage != "euro6ab" or stages not in ({"euro6ab"}, {"euro6c"}):
            return None
        suffix = "6c" if stages == {"euro6c"} else "6ab only"
        return hbefa.technology_for_powertrain(drive), f"PC {drive} Euro-{suffix}", ""

    if drive == "gas":
        if detail not in ("Benzin/Autogas", "Autogas"):
            return None
        tech = "bifuel LPG/petrol"
        if conflict or euro not in ("euro2", "euro3", "euro4", "euro5", "euro6"):
            return tech, "PC LPG", "pooled_lpg_as_bifuel"
        proxy = "lpg_as_bifuel" if detail == "Autogas" else ""
        return tech, f"PC LPG {hbefa.EURO_TO_HBEFA_STAGE[euro]}", proxy

    fuel = _FUEL[detail]
    if drive == "phev":
        # Preserve the archive spelling when the existing technology is already correct.
        tech = hbefa.technology_for_powertrain("phev") if fuel == "petrol" else "Plug-in Hybrid diesel/electric"
        name = f"PC PHEV {fuel}"
        if conflict or euro not in ("euro5", "euro6"):
            return tech, name, f"pooled_{fuel}_phev"
        if euro == "euro5":
            return tech, name + " Euro-5", ""
        if stages and stages <= {"euro6ab", "euro6c"}:
            return tech, name + " Euro-6abc", ""
        if stages and stages <= {"euro6d", "euro6e"}:
            return tech, name + " Euro-6de", ""
        # The available 5.1 material does not locate 6d-TEMP in either PHEV group.
        return tech, name + " Euro-6", f"pooled_{fuel}_phev_euro6"

    # No separate non-plug-in hybrid factors in the reviewed passenger-car export.
    tech = hbefa.technology_for_powertrain(fuel)
    if conflict or euro == "other":
        return tech, f"PC {fuel} all stages", f"hybrid_as_pooled_{fuel}"
    concept = hbefa.emission_concept_for(fuel, euro)
    if stages == {"euro6ab"}:
        concept = f"PC {fuel} Euro-6ab only"
    elif stages == {"euro6c"}:
        concept = f"PC {fuel} Euro-6c"
    elif stages == {"euro6ab", "euro6c"}:
        concept = f"PC {fuel} Euro-6ab"
    elif stages == {"euro6dtemp"}:
        concept = f"PC {fuel} Euro-6d-temp"
    elif stages and stages <= {"euro6d", "euro6e"}:
        concept = f"PC {fuel} Euro-6d"
    return tech, concept, f"hybrid_as_{fuel}"


def attach(cars):
    """Add candidates before routing defaults, once per distinct set of evidence."""
    values = cars[["hbefa_tech", "hbefa_emission", "hbefa_proxy"]].to_numpy(copy=True)
    # fuel_detail is the corrected fuel of the final variant, including catalogue-only matches.
    fields = ["powertrain", "fuel_detail", "euro_class", "kba_emission_stages", "kba_emission_status"]
    selected = cars.powertrain.isin(["hybrid", "phev", "gas"])
    if "euro6_substage" in cars:
        fields.append("euro6_substage")
        selected |= cars.powertrain.isin(["petrol", "diesel"]) & cars.euro6_substage.eq("euro6ab")
    positions = selected.to_numpy().nonzero()[0]
    subset = cars.loc[selected, fields]
    for key, rows in subset.groupby(fields, observed=True, sort=False, dropna=False).indices.items():
        candidate = _candidate(*key)
        if candidate is not None:
            values[positions[rows]] = candidate
    for i, column in enumerate(_TARGET):
        cars[column] = values[:, i]
    changed = (cars.hbefa_tech.ne(cars.hbefa_target_tech)
               | cars.hbefa_emission.ne(cars.hbefa_target_emission))
    LOG.info("[fleet_hbefa_detail] proposed key changes=%d/%d target proxies=%s",
             changed.sum(), len(cars), cars.hbefa_target_proxy.value_counts().to_dict())
