"""Candidate keys for the #316 handoff. No licensed factor data required."""

import csv
from pathlib import Path

import pandas as pd

from braunschweig.emissions import hbefa51
from braunschweig.emissions.vehicle_types import resolve_vehicle_type
from braunschweig.synthesis.vehicles import hbefa as fleet
from braunschweig.synthesis.vehicles import hbefa_detail


def test_refined_types_use_the_correct_fuel_and_only_supported_stages():
    # Each row ends with the expected emission concept.
    cases = [
        ("phev", "Diesel/Elektro Plug-in", "euro6", "euro6d|euro6e", "PC PHEV diesel Euro-6de"),
        ("phev", "Benzin/Elektro Plug-in", "euro6", "euro6ab|euro6c", "PC PHEV petrol Euro-6abc"),
        ("phev", "Benzin/Elektro Plug-in", "euro6", "euro6dtemp", "PC PHEV petrol Euro-6"),
        ("phev", "Diesel/Elektro Plug-in", "euro6", "euro6ab|euro6d", "PC PHEV diesel Euro-6"),
        ("phev", "Diesel/Elektro Plug-in", "euro5", "", "PC PHEV diesel Euro-5"),
        ("hybrid", "Diesel/Elektro", "euro6", "euro6dtemp", "PC diesel Euro-6d-temp"),
        ("hybrid", "Benzin/Elektro", "euro5", "", "PC petrol Euro-5"),
        ("gas", "Benzin/Autogas", "euro4", "", "PC LPG Euro-4"),
        ("gas", "Benzin/Autogas", "other", "", "PC LPG"),
        ("gas", "Benzin/Erdgas", "euro5", "", "PC CNG Euro-5"),
        ("diesel", "Diesel", "euro6ab", "euro6c", "PC diesel Euro-6c"),
        ("petrol", "Benzin", "euro6ab", "euro6c", "PC petrol Euro-6c"),
        ("petrol", "Benzin", "euro6ab", "euro6ab|euro6c", "PC petrol Euro-6ab"),
        ("diesel", "Diesel", "euro6d", "euro6c", "PC diesel Euro-6d"),
        ("phev", "Diesel/Elektro Plug-in", "euro5", "euro6d", "PC PHEV diesel"),
        ("bev", "Elektro", "electric", "", "PC BEV"),
    ]
    records = []
    for drive, fuel, stage, evidence, _ in cases:
        vt = fleet.vehicle_type_for(drive, stage, "minis")
        status = "single_group" if evidence else "weak"
        headline = "euro6" if stage.startswith("euro6") else stage
        records.append(dict(vt.as_record(), powertrain=drive, fuel_detail=fuel, euro_class=headline,
                            euro6_substage=stage if stage != headline else "not_applicable",
                            kba_emission_stages=evidence, kba_emission_status=status, hbefa_proxy=""))
    cars = pd.DataFrame(records, index=range(42, 42 + len(records)))
    cars.loc[cars.index[-2], "kba_emission_status"] = "conflict"
    hbefa_detail.attach(cars)
    assert cars.hbefa_target_emission.tolist() == [case[-1] for case in cases]
    assert cars[cars.powertrain.eq("hybrid")].hbefa_target_proxy.str.contains("hybrid").all()
    assert cars.hbefa_target_proxy.iloc[0] == "" and cars.hbefa_target_proxy.iloc[2] != ""
    coarse = cars.iloc[:1].drop(columns="euro6_substage")
    hbefa_detail.attach(coarse)
    assert coarse.hbefa_target_emission.item() == "PC PHEV diesel Euro-6"
    keys = _combined_keys()
    for row in cars.itertuples():
        resolution = resolve_vehicle_type(row.type_id, {
            "HbefaVehicleCategory": row.hbefa_cat, "HbefaTechnology": row.hbefa_target_tech,
            "HbefaSizeClass": row.hbefa_size, "HbefaEmissionsConcept": row.hbefa_target_emission,
        })
        assert (resolution.keys.technology, resolution.keys.emissions_concept) in keys


def _combined_keys():
    keys = {(e.contrib_technology, e.fleet_concept): set(e.hbefa51_subsegments)
            for e in hbefa51.load_crosswalk() if e.hbefa51_subsegments}
    with Path(hbefa51.__file__).with_name("hbefa51_fleet_candidates.csv").open(encoding="utf-8") as handle:
        for entry in csv.DictReader(handle):
            key = entry["contrib_technology"], entry["fleet_concept"]
            assert key not in keys
            names = entry["hbefa51_subsegments"].split("|")
            assert len(names) == len(set(names)) and all(names)
            keys[key] = set(names)
    return keys


def test_candidate_groups_preserve_fuel_pairs_and_do_not_mix_6c_into_confirmed_6ab():
    keys = _combined_keys()
    for fuel, mode in (("petrol", "P"), ("diesel", "D")):
        tech = f"Plug-in Hybrid {fuel}/electric"
        name = f"PC PHEV {fuel}"
        for euro in ("5", "6abc", "6de"):
            group = f"{name} Euro-{euro}"
            assert keys[tech, group] == {f"{group}_(El)", f"{group}_({mode})"}
        assert keys[tech, name + " Euro-6"] == keys[tech, name + " Euro-6abc"] | keys[tech, name + " Euro-6de"]
        assert keys[tech, name] == keys[tech, name + " Euro-5"] | keys[tech, name + " Euro-6"]
        combustion = fleet.technology_for_powertrain(fuel)
        pooled = f"PC {fuel} Euro-6ab"
        assert keys[combustion, pooled + " only"] == keys[combustion, pooled] - {f"PC {fuel} Euro-6c"}
    for euro in range(2, 7):
        assert keys["bifuel LPG/petrol", f"PC LPG Euro-{euro}"] == {
            f"PC LPG/petrol Euro-{euro}_(LPG)", f"PC LPG/petrol Euro-{euro}_(P)"}
    assert keys["bifuel LPG/petrol", "PC LPG"] == set().union(
        *(keys["bifuel LPG/petrol", f"PC LPG Euro-{euro}"] for euro in range(2, 7)))
    # The historical hot export had exactly 16 passenger-car subsegments without a fleet key.
    active = {s for e in hbefa51.load_crosswalk() for s in e.hbefa51_subsegments}
    assert set().union(*keys.values()) - active == (
        keys["bifuel LPG/petrol", "PC LPG"] | keys["Plug-in Hybrid diesel/electric", "PC PHEV diesel"])
