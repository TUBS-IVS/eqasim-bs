"""Names and types the scraped type catalogue lacks: a car gets an engine of its own model series (ADR-0291).

Regression tests of the defect behind it. The catalogue files the petrol Ford Ecosport as "Eco Sport" and lacks types that
are younger than the scrape, so such cars got an engine of their brand.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data.kba import catalogue_additions, hsn_tsn, vehicle_emissions
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
_needs_local_catalogue = pytest.mark.skipif(
    not all(path.exists() for path in (Path(DATA_PATH) / hsn_tsn.HSN_TSN_RELATIVE_PATH, DERIVED / MODEL_TABLE,
                                       DERIVED / vehicle_emissions.TABLE)),
    reason="local-only type catalogue or KBA type tables absent")

#: brand, type code, name, fuel, kW, spelled like the scraped catalogue; the additions hold the last one as well.
SCRAPED = [
    ("Ford", "8566/BKU", "Ford Ecosport 1.5 TDCi", "Diesel", 70),
    ("Ford", "8566/BGW", "Ford Eco Sport 1.0", "Benzin", 92),
    ("Ford", "8566/AAB", "Ford Mustang 5.0", "Benzin", 331),
    ("BMW", "0005/CSX", "BMW X1 sDrive18i", "Benzin", 100),
    ("BMW", "0005/DRX", "BMW iX1 xDrive30", "Elektro", 100),
    ("BMW", "0005/DHG", "BMW iX xDrive40", "Elektro", 140),
    ("Renault", "3333/BPV", "Renault Austral, Espace, Rafale 1.2", "Benzin/Elektro", 96),
    ("Opel", "0035/AFN", "Opel Zafira 2.0 CDTI", "Diesel", 96),
    ("Opel", "3003/BBA", "Opel Vivaro / Zafira  Life 2.0 CDTI", "Diesel", 130),
    ("VW", "0603/CXT", "VW T-Roc 1.5 eTSI", "Benzin/Elektro", 110),
]


@pytest.fixture
def lookups(tmp_path):
    """The lookup of the scraped catalogue above, with and without the committed additions."""
    frame = pd.DataFrame(SCRAPED, columns=["brand", "code", "model", "fuel", "power_kw"])
    frame[["hsn", "tsn"]] = frame.code.str.split("/", expand=True)
    path = tmp_path / hsn_tsn.HSN_TSN_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    frame.assign(power_ps=136, displacement_ccm=1500).drop(columns="code").to_csv(path, index=False)
    additions = catalogue_additions.read(DATA_PATH)
    return {name: hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), additions=chosen)
            for name, chosen in (("with", additions), ("without", None))}


def _engines(lookup, model, powertrain, cars=40):
    """Type codes and match tiers of some cars of one series, as the engine step draws them."""
    frame = pd.DataFrame(dict(brand=model.split()[0], model=model, powertrain=powertrain, segment="suv"), index=range(cars))
    out = hsn_tsn.attach_hsn_tsn(frame, lookup=lookup, strict_matching=True, random_seed=1)
    return set(out.hsn + "/" + out.tsn), set(out.hsn_tsn_match_tier), out


@pytest.mark.parametrize("model, powertrain, codes", [
    ("FORD ECOSPORT", "petrol", {"8566/BGW"}),
    ("FORD ECOSPORT", "diesel", {"8566/BKU"}),  # its own name still counts
    ("BMW X1", "bev", {"0005/DRX"}),  # whole words: not the iX
    ("RENAULT ESPACE", "hybrid", {"3333/BPV"}),  # one type code of several series
    ("RENAULT RAFALE", "hybrid", {"3333/BPV"}),
    ("OPEL ZAFIRA LIFE", "diesel", {"3003/BBA"}),  # not the compact van that shares its first word
    ("OPEL ZAFIRA", "diesel", {"0035/AFN"}),
    ("VW T-ROC", "hybrid", {"0603/CXT", "0603/CZT", "0603/CXU"}),  # younger than the scrape
])
def test_a_series_finds_its_types_under_other_names(lookups, model, powertrain, codes):
    found, tiers, _ = _engines(lookups["with"], model, powertrain)
    assert (found, tiers) == (codes, {"exact"})


def test_without_the_additions_the_catalogue_is_as_scraped(lookups):
    assert _engines(lookups["without"], "FORD ECOSPORT", "petrol")[1] == {"brand"}
    assert _engines(lookups["without"], "VW T-ROC", "hybrid")[0] == {"0603/CXT"}


def test_a_type_without_a_public_code_brings_its_engine(lookups):
    codes, tiers, cars = _engines(lookups["with"], "LAMBORGHINI URUS", "petrol")
    assert (codes, tiers) == ({"/"}, {"exact"})
    assert set(zip(cars.engine_power_kw, cars.engine_power_ps, cars.displacement_ccm)) == {(478, 650, 3996), (490, 666, 3996)}


def test_a_type_the_catalogue_lists_by_now_is_not_added_again(lookups):
    pool, _ = lookups["with"]._strict_pool("VW", "VW T-ROC", "hybrid", ["Benzin/Elektro"], "suv")
    assert sorted(pool.tsn) == ["CXT", "CXU", "CZT"]


def test_every_addition_belongs_to_a_registered_series():
    additions = catalogue_additions.read(DATA_PATH)
    fuel = ft.load_model_fuel(DATA_PATH)
    assert set(additions.names) <= set(fuel.model)
    drives = {(hsn_tsn._technical_family(hsn_tsn.canonical_brand(model.split()[0]), model), name)
              for name in ("petrol", "hybrid", "phev", "bev") for model in fuel.model[fuel[f"{name}_share"] > 0]}
    for row in additions.types.itertuples():
        assert (hsn_tsn._technical_family(row.brand, row.model), FUEL_STRING_TO_POWERTRAIN[row.fuel]) in drives, row.model


@pytest.mark.parametrize("old, new, message", [
    ("Lotus Elise SC,162", "Lotus Elise SC,0", "power"),
    ("0603,CXU", "0603,", "type code"),
    ("Benzin/Elektro Plug-in", "Plug-in", "fuel"),
    ("Lamborghini,,,Lamborghini Urus,", "Lambo,,,Lambo Urus,", "brand"),
    ("power_kw", "power", "power_kw"),
])
def test_an_unusable_table_of_types_stops_the_run(tmp_path, old, new, message):
    text = (DERIVED / catalogue_additions.TABLE).read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / ft.KBA_SUBDIR / catalogue_additions.TABLE
    path.parent.mkdir(parents=True)
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        catalogue_additions.read(str(tmp_path))


@_needs_local_catalogue
def test_nearly_every_registered_car_finds_a_type_of_its_series(caplog):
    # Reads the whole catalogue (about 20 s): only the real files can show that a name or a type is still missing.
    targets = VariantTargets.read(DERIVED / MODEL_TABLE, model_age=True)
    series = ft.load_model_fuel(DATA_PATH).merge(ft.load_segment_model(DATA_PATH)[["segment", "model", "count"]],
                                                 on=["segment", "model"])
    cars = pd.DataFrame([dict(brand=row["model"].split()[0], model=row["model"], segment=row["segment"], powertrain=drive,
                              cars=row["count"] * row.get(f"{drive}_share", 0.0))
                         for row in series.to_dict("records") for drive in ("petrol", "gas", "diesel", "hybrid", "phev", "bev")])
    with caplog.at_level("INFO"):
        lookup = hsn_tsn.HsnTsnLookup.from_data_path(
            DATA_PATH, fuel_codes=targets.fuel_codes, emissions=vehicle_emissions.read(DERIVED / vehicle_emissions.TABLE),
            additions=catalogue_additions.read(DATA_PATH))
        out = hsn_tsn.attach_hsn_tsn(cars, lookup=lookup, strict_matching=True, random_seed=1)
    assert "names without a type: none" in caplog.text
    cars["found"] = out.hsn_tsn_match_tier.to_numpy() == "exact"
    # The KBA counts gas cars as petrol. A series the catalogue does not know at all gets an engine of its brand instead.
    cells = cars.replace({"powertrain": {"gas": "petrol"}}).groupby(["segment", "model", "powertrain"], as_index=False).agg(
        cars=("cars", "sum"), found=("found", "any"))
    known = cells.groupby("model").found.transform("any")
    # Of 49.5 million. The rest are old electric versions, conversions and imports without a type code.
    assert cells.cars[known & ~cells.found].sum() < 2_000
