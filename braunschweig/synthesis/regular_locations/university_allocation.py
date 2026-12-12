"""Resident university stock and modelled external students for the regular education register."""
from __future__ import annotations

import numpy as np
import pandas as pd

from braunschweig.data.education import student_flows_inputs as flows
from braunschweig.synthesis.locations import university_assignment as university
from braunschweig.synthesis.locations.education_gravity import (
    DEFAULT_FIT_MAX_ITERATIONS, DEFAULT_FIT_TOLERANCE, _largest_remainder,
)

_LOCATION = "education_regular_location_id"
_LEVEL = "education_regular_level"
_KEYS = ["home_ars5", "destination_id"]
_REGISTER_STREAM = 0x554E4956


def allocate_regular_universities(roles, homes, home_zones, day, facilities, od, random_seed, *,
                                  fit_tolerance=DEFAULT_FIT_TOLERANCE, fit_max_iterations=DEFAULT_FIT_MAX_ITERATIONS):
    """Return all resident university memberships (including unresolved rows) and the resident OD balance.

    Supply classify_education_roles output, resident home points with person_id and household_id,
    household home zones, the primary education day frame, university facilities and load_od_table output.
    The sampled persons already define the row totals. Sum the additive balance columns by destination
    for site totals. A null destination marks an origin without support for a supplement.
    """
    retained = roles[_LEVEL].eq("university").fillna(False)
    supplement = roles.education_supplement_eligible & roles.education_role.eq("student")
    people = roles.loc[retained | supplement, ["person_id", _LOCATION, _LEVEL]].set_index(
        "person_id", verify_integrity=True).sort_index()
    if homes.crs is None or homes.crs.to_epsg() != 25832:
        raise ValueError("University register home coordinates require EPSG:25832")
    homes = homes.set_index("person_id", verify_integrity=True).loc[people.index]
    people["home_ars5"] = homes.household_id.map(flows.home_kreis_by_household(home_zones))
    if people.home_ars5.isna().any():
        raise ValueError("University register resident without a home Kreis")

    fixed = people[_LOCATION].notna()
    people["destination_id"] = pd.Series(index=people.index, dtype="object")
    if fixed.any():
        day_sites = day.set_index("person_id", verify_integrity=True)
        people.loc[fixed, "destination_id"] = day_sites.loc[people.index[fixed], "destination_id"]
        if people.loc[fixed, "destination_id"].isna().any():
            raise ValueError("Retained university building without a day destination_id")
    people["unresolved_reason"] = pd.Series(index=people.index, dtype="string")
    facilities = facilities.sort_values("location_id")
    sites = facilities.set_index("location_id", verify_integrity=True).destination_id
    if sites.index.hasnans:
        raise ValueError("University facility without a location_id")
    known_fixed = fixed & people[_LOCATION].isin(sites.index)
    if not people.loc[known_fixed, _LOCATION].map(sites).eq(people.loc[known_fixed, "destination_id"]).all():
        raise ValueError("Retained university building belongs to a different destination_id")

    seed = flows.region_seed(od)
    shares, _ = flows.destination_shares(od)
    supported = people.home_ars5.isin(seed.loc[seed.seed.gt(0), "home_ars5"])
    people.loc[~supported & ~fixed, "unresolved_reason"] = "no_supported_site"
    totals = people.loc[supported].groupby("home_ars5").size()
    fitted, _ = university.fit_flow_matrix(seed, totals, shares, fit_tolerance, fit_max_iterations)
    rng = np.random.default_rng([random_seed, _REGISTER_STREAM])
    target = university.controlled_round(fitted, rng) if len(fitted) else fitted.astype(int)
    centres = university.destination_centres(facilities.loc[facilities.capacity.ne(0)])
    for origin, members in people.loc[supported & ~fixed].groupby("home_ars5"):
        row = target.loc[origin]
        fixed_counts = people.loc[fixed & people.home_ars5.eq(origin), "destination_id"].value_counts()
        residual = (row - fixed_counts.reindex(row.index, fill_value=0)).clip(lower=0)
        quota = _largest_remainder(len(members), residual[residual.gt(0)], rng)
        # Preserve the OD shortfall when a site has no drawable building. Without a centre,
        # distance cannot distinguish the people left unresolved at that site.
        absent = quota[~quota.index.isin(centres.destination_id)]
        ids = members.index
        if len(absent):
            ids = rng.permutation(ids)
            n_missing = int(absent.sum())
            people.loc[ids[:n_missing], "destination_id"] = np.repeat(absent.index, absent.values)
            people.loc[ids[:n_missing], "unresolved_reason"] = "no_building"
            ids = ids[n_missing:]
        if len(ids):
            points = homes.loc[ids].geometry
            candidates = pd.DataFrame({"person_id": ids, "x": points.x.values, "y": points.y.values, "leg_km": np.nan})
            allotted = university.allot_within_kreis(candidates, quota.drop(absent.index), centres,
                                                    university.RULE_HOME_DISTANCE, 0.0, rng, label=origin)
            people.loc[ids, "destination_id"] = allotted.destination_id.to_numpy()
    placed = ~fixed & people.unresolved_reason.isna()
    people.loc[placed, _LOCATION] = university.draw_buildings(people.loc[placed, "destination_id"], facilities, rng)
    people.loc[placed, _LEVEL] = "university"

    counts = people[_KEYS].assign(retained=fixed, supplemented=placed, unresolved=people.unresolved_reason.notna(),
                                  retained_building_missing=fixed & ~people[_LOCATION].isin(sites.index))
    counts = counts.groupby(_KEYS, dropna=False).sum()
    targets = pd.concat([fitted.stack().rename("fitted_target"), target.stack().rename("target")], axis=1)
    # Keep even zero-demand OD rows, including surrounding destinations of residents.
    keys = seed[_KEYS].merge(targets.reset_index(), on=_KEYS, how="outer")
    balance = keys.merge(counts.reset_index(), on=_KEYS, how="outer")
    balance["fitted_target"] = balance.fitted_target.fillna(0.0)
    numeric = ["target", *counts.columns]
    balance[numeric] = balance[numeric].fillna(0).astype(int)
    balance["fixed_overage"] = (balance.retained - balance.target).clip(lower=0)
    balance["achieved"] = balance.retained + balance.supplemented
    balance["target_minus_achieved"] = balance.target - balance.achieved
    return people.reset_index(), balance


def modelled_student_incommuters(frames):
    """Read each modelled student's origin, site, physical building and actual education activity ID."""
    columns = ["person_id", *_KEYS, _LOCATION, _LEVEL, "education_day_location_id"]
    persons = frames["persons"]
    if persons.empty:
        return pd.DataFrame(columns=columns)
    people = persons.set_index("person_id", verify_integrity=True)[["orig_ars5", "destination_id", "education_building_id"]]
    activities = frames["activities"]
    keys = ["person_id", "activity_index"]
    education = activities.loc[activities.purpose.eq("education"), keys]
    day = education.merge(frames["locations"][[*keys, "location_id"]], on=keys, how="left", validate="one_to_one")
    locations = day.set_index("person_id", verify_integrity=True).location_id
    if len(locations.index.difference(people.index)):
        raise ValueError("Education activity without a modelled student in-commuter")
    result = people.rename(columns={"orig_ars5": "home_ars5", "education_building_id": _LOCATION})
    result["education_day_location_id"] = locations
    if result.index.hasnans or result.isna().any().any():
        raise ValueError("Modelled student in-commuter without person, origin, site, building or day location")
    result[_LEVEL] = "university"
    return result.reset_index()[columns]
