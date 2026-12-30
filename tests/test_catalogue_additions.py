"""Names and types the scraped type catalogue lacks: a car gets an engine of its own model series (ADR-0295).

Regression tests of the defect behind it. The catalogue files the petrol Ford Ecosport as "Eco Sport", has no MG and lacks
types that are younger than the scrape, so such cars got any engine of their marque or segment.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data.kba import catalogue_additions, hsn_tsn, vehicle_emissions, vehicle_type_codes
from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.vehicle_type_codes import TypeCode
from braunschweig.synthesis.vehicles.emission_evidence import Evidence
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, Period, VariantTargets

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
_needs_local_catalogue = pytest.mark.skipif(
    not all(path.exists() for path in (Path(DATA_PATH) / hsn_tsn.HSN_TSN_RELATIVE_PATH, DERIVED / MODEL_TABLE,
                                       DERIVED / vehicle_emissions.TABLE, DERIVED / vehicle_type_codes.TABLE)),
    reason="local-only type catalogue or KBA type tables absent")

#: brand, type code, name, fuel, kW, spelled like the scraped catalogue. Codes with an "X" are made up. The additions hold the
#: VW T-Roc as well.
SCRAPED = [
    ("Ford", "8566/BKU", "Ford Ecosport 1.5 TDCi", "Diesel", 70),
    ("Ford", "8566/BGW", "Ford Eco Sport 1.0", "Benzin", 92),
    ("Ford", "8566/AAB", "Ford Mustang 5.0", "Benzin", 331),
    ("Ford", "8566/X01", "Ford Focus 1.6", "Benzin", 74),
    ("Ford", "8566/X02", "Ford Focus C-Max 1.6", "Benzin", 74),
    ("BMW", "0005/CSX", "BMW X1 sDrive18i", "Benzin", 100),
    ("BMW", "0005/DRX", "BMW iX1 xDrive30", "Elektro", 100),
    ("BMW", "0005/DHG", "BMW iX xDrive40", "Elektro", 140),
    ("Mini", "0005/X03", "Mini Cooper 1.6", "Benzin", 85),
    ("Mini", "7115/X04", "Mini Cooper 1.3", "Benzin", 46),
    ("Renault", "3333/BPV", "Renault Austral, Espace, Rafale 1.2", "Benzin/Elektro", 96),
    ("Opel", "0035/AFN", "Opel Zafira 2.0 CDTI", "Diesel", 96),
    ("Opel", "0035/X05", "Opel Vivaro Combi 2.0 CDTI", "Diesel", 84),
    ("Opel", "3003/BBA", "Opel Vivaro / Zafira  Life 2.0 CDTI", "Diesel", 130),
    ("VW", "0603/CXT", "VW T-Roc 1.5 eTSI", "Benzin/Elektro", 110),
    ("Fiat", "4136/X06", "Fiat Grande Punto 1.2", "Benzin", 48),
    ("Fiat", "4136/X07", "Fiat Grande Panda 1.2", "Benzin", 74),
    ("Mercedes-Benz", "1313/X08", "Mercedes-Benz E 220 CDI", "Diesel", 125),
    ("Mercedes-Benz", "1313/X09", "Mercedes-Benz E 220 CDI Cabrio", "Diesel", 125),
    ("Citroen", "1889/X10", "Citroen DS 7 2.0 BlueHDi", "Diesel", 130),
    ("Citroen", "3001/X13", "Citroen Xsara 1.6", "Benzin", 80),
    ("Citroen", "3001/X14", "Citroen Xsara Picasso 1.8", "Benzin", 85),
    ("Seat", "7593/X11", "Seat Ateca 1.5 TSI", "Benzin", 110),
    ("Seat", "7593/X12", "Seat Ateca Cupra 2.0", "Benzin", 221),
    ("Cupra", "7593/X12", "Cupra Ateca Cupra 2.0", "Benzin", 221),
]


def _write_catalogue(root, rows, displacement_ccm=1500):
    frame = pd.DataFrame(rows, columns=["brand", "code", "model", "fuel", "power_kw"])
    frame[["hsn", "tsn"]] = frame.code.str.split("/", expand=True)
    path = root / hsn_tsn.HSN_TSN_RELATIVE_PATH
    path.parent.mkdir(parents=True)
    frame.assign(power_ps=136, displacement_ccm=displacement_ccm).drop(columns="code").to_csv(path, index=False)


@pytest.fixture
def lookups(tmp_path):
    """The lookup of the scraped catalogue above, with and without the committed additions."""
    _write_catalogue(tmp_path, SCRAPED)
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
    ("FORD C-MAX", "petrol", {"8566/X02"}),  # the longer name wins
    ("FORD FOCUS", "petrol", {"8566/X01"}),
    ("RENAULT ESPACE", "hybrid", {"3333/BPV"}),  # one type code of several series
    ("RENAULT RAFALE", "hybrid", {"3333/BPV"}),
    ("OPEL ZAFIRA LIFE", "diesel", {"3003/BBA"}),  # not the compact van that shares its first word
    ("OPEL ZAFIRA", "diesel", {"0035/AFN"}),
    ("OPEL VIVARO", "diesel", {"0035/X05"}),
    ("FIAT GRANDE PANDA", "petrol", {"4136/X07"}),  # without names of its own, but the Grande Punto belongs to FIAT PUNTO
    ("MINI MINI", "petrol", {"0005/X03"}),  # the maker number tells the British Mini
    ("AUSTIN MINI", "petrol", {"7115/X04"}),
    ("MERCEDES E-KLASSE COUPE", "diesel", {"1313/X09"}),  # words in between
    ("MERCEDES E-KLASSE", "diesel", {"1313/X08"}),
    ("DS 7", "diesel", {"1889/X10"}),  # filed under another marque
    ("CITROEN XSARA", "petrol", {"3001/X13"}),  # the KBA has no series for the Xsara Picasso
    ("MG ROEWE 4", "bev", {"2180/AAL", "2180/AAM", "2180/AAP"}),  # a marque the catalogue lacks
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
    lookups["with"].additions.label_displacements(cars)
    assert set(cars.displacement_source) == {"looked_up"}


@pytest.mark.parametrize("brand, model, powertrain, fuel, codes", [
    ("VW", "VW T-ROC", "hybrid", "Benzin/Elektro", ["CXT", "CXU", "CZT"]),  # the catalogue lists an added type by now
    ("Seat", "SEAT ATECA", "petrol", "Benzin", ["X11", "X12"]),  # the catalogue lists it under Seat and Cupra
])
def test_a_type_listed_twice_counts_once(lookups, brand, model, powertrain, fuel, codes):
    pool, tier = lookups["with"]._strict_pool(brand, model, powertrain, [fuel], None)
    assert (sorted(pool.tsn), tier) == (codes, "exact")


def test_a_gas_car_was_built_for_gas_or_converted_later(tmp_path):
    """Half of the gas cars left the factory as petrol cars. The catalogue knows only the types built for gas, so a series
    without one took the engine of another series, and a 20-year-old Golf got a type of 2014."""
    _write_catalogue(tmp_path, [
        ("VW", "0603/X20", "VW Golf VII 1.4 TGI", "Benzin", 81),
        ("VW", "0603/X21", "VW Golf VI 1.6", "Benzin", 75),
        ("VW", "0603/X22", "VW Golf V 1.4", "Benzin/Autogas", 55),  # the scraped catalogue calls some petrol types gas types
        ("VW", "0603/X23", "VW Golf IV 1.6 CNG", "Benzin/Erdgas", 74),
        ("Toyota", "5013/X24", "Toyota Yaris 1.0", "Benzin", 51),
        ("Toyota", "5013/X28", "Toyota Yaris 1.5", "Benzin", 92),
        ("Mazda", "7118/X25", "Mazda RX-8 2.6", "Wankel", 141),
        ("Mazda", "7118/X26", "Mazda RX-8 2.6", "Benzin", 170),
    ])
    emissions = {("0603", "X20", 81): {"0007": ("36W0",)}, ("0603", "X21", 75): {"0001": ("35A0",)},
                 ("5013", "X24", 51): {"0001": ("0446",)}, ("0603", "X27", 66): {"0007": ("36AP",)}}
    targets = VariantTargets({("0603", "X20", 81): Period(1_000, 2010, 2014, "assignment"),
                              ("0603", "X21", 75): Period(50_000, 2010, 2014, "assignment"),
                              ("0603", "X22", 55): Period(20_000, 2010, 2014, "assignment"),
                              ("5013", "X24", 51): Period(9_000, 2000, 2004, "assignment"),
                              ("5013", "X28", 92): Period(5_000, 2020, 2024, "assignment"),
                              ("0603", "X27", 66): Period(80_000, 2020, 2024, "assignment")}, {})
    additions, targets = catalogue_additions.read(DATA_PATH).with_registrations(emissions, targets, {})
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), fuel_codes={}, emissions=emissions, additions=additions)
    fuels = [fuel for fuel, drive in FUEL_STRING_TO_POWERTRAIN.items() if drive == "gas"]

    pool, tier = lookup._strict_pool("VW", "VW GOLF", "gas", fuels, None)
    labels = dict(zip(pool.tsn, pool.mixed_fuels))
    assert (labels, tier) == ({"X20": "Benzin/Erdgas", "X23": "Benzin/Erdgas", "X21": "Benzin/Autogas",
                               "X22": "Benzin/Autogas"}, "exact")
    assert additions.counts["turned_into_petrol_types"] == {"called_gas_types": 1, "rotary_engines": 1}
    assert additions.counts["gas_cars"]["of_types_built_for_gas"] == 81_000  # X20 and X27
    # Of the cars from 2010 to 2014, the KBA counts 6,099,560 petrol and 64,208 gas cars, here 1,000 of them built for gas.
    converted = 63_208 / (6_099_560 + 63_208)
    prior = dict(zip(pool.tsn, targets.prior(pool, "10_to_14")[0]))
    assert prior["X21"] / prior["X20"] == pytest.approx(50 * converted)
    assert prior["X22"] / prior["X21"] == pytest.approx(20 / 50)

    pool, tier = lookup._strict_pool("Toyota", "TOYOTA YARIS", "gas", fuels, None)
    assert (list(pool.tsn), pool.fuel_detail, tier) == (["X24", "X28"], "Benzin/Autogas", "exact")
    assert targets.prior(pool, "20_to_24")[0].tolist() == [1, 0]
    # More young types built for gas are registered than the KBA counts young gas cars (74,309). A young gas car of a series
    # without one is a converted car all the same, and not one of any age.
    assert targets.prior(pool, "under_5")[0].tolist() == [0, 1]
    # A petrol car still finds the petrol types alone, with their full stock.
    pool, _ = lookup._strict_pool("VW", "VW GOLF", "petrol", ["Benzin"], None)
    assert dict(zip(pool.tsn, targets.prior(pool, "10_to_14")[0])) == pytest.approx({"X21": 5 / 7, "X22": 2 / 7})
    assert set(lookup._strict_pool("Mazda", "MAZDA RX-8", "petrol", ["Benzin", "Wankel"], None)[0].tsn) == {"X25", "X26"}

    cars = pd.DataFrame(dict(hsn="0603", tsn=["X20", "X21"], engine_power_kw=[81, 75], age_band="10_to_14", powertrain="gas",
                             hsn_tsn_match_tier="exact", fuel_detail=["Benzin/Erdgas", "Benzin/Autogas"]))
    evidence = Evidence(emissions, targets, substages=False)
    assert [match.fuel for match in evidence.for_cars(cars)] == ["0007", "0001"]
    with pytest.raises(ValueError, match="Incompatible KBA fuel for 0603/X21"):  # not marked as converted
        evidence.for_cars(cars.assign(fuel_detail="Benzin"))


def _with_kba_types(rows, **others):
    """The committed additions with these rows in place of the types from the lists of the KBA, and with ``others`` replaced."""
    table = pd.DataFrame(rows, columns=["code", "registered_cars", "segment", "model"])
    table[["hsn", "tsn"]] = table.code.str.split("/", expand=True)
    return dataclasses.replace(catalogue_additions.read(DATA_PATH), vehicle_types=table.assign(trade_name=table.code), **others)


def test_the_lists_of_the_kba_bring_the_types_the_catalogue_lacks(tmp_path):
    """The catalogue follows the type classes of the insurers, which know no motorhomes and few vans: most Ducato got the engine
    of one of a few types. The KBA publishes the cars, the rating and the fuel of the others."""
    _write_catalogue(tmp_path, [
        ("Fiat", "4136/BAA", "Fiat Ducato 2.3 JTD", "Diesel", 88),
        ("Fiat", "4136/BAE", "Fiat Panda 1.2", "Benzin", 51),
        ("Renault", "3333/BNM", "Renault Arkana 1.3", "Benzin", 96),  # to the KBA a hybrid with 103 kW
    ])
    additions = _with_kba_types([
        ("4136/BAC", 300, "", "FIAT DUCATO"), ("1727/AAB", 900, "", "FIAT DUCATO"),
        ("1727/AAC", 700, "wohnmobile", "FIAT DUCATO"),
        ("4136/BAD", 40, "", "FIAT DUCATO"),  # without a published rating
        ("3333/BNM", 10_569, "", "RENAULT ARKANA"),
        ("4019/AAA", 60, "sportwagen", "SONSTIGE SONSTIGE"),
    ])
    emissions = {("4136", "BAA", 88): {"0002": ("35A0",)}, ("4136", "BAC", 110): {"0002": ("35A0",)},
                 ("1727", "AAB", 103): {"0002": ("35J0",)}, ("1727", "AAC", 132): {"0002": ("35J0",)},
                 ("3333", "BNM", 103): {"0008": ("36AP",)}, ("4019", "AAA", 397): {"0001": ("0463",)}}
    periods = {("4136", "BAA", 88): Period(500, 2010, 2014, "assignment"),
               ("4136", "BAE", 51): Period(800, 2014, 2018, "assignment")}
    additions, targets = additions.with_registrations(emissions, VariantTargets(periods, {}), {
        ("4136", "BAC"): TypeCode(2012, None), ("1727", "AAB"): TypeCode(2011, None)})
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), fuel_codes={}, emissions=emissions, additions=additions)

    def pool_of(model, drive, segment):
        fuels = [fuel for fuel, value in FUEL_STRING_TO_POWERTRAIN.items() if value == drive]
        pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, drive, fuels, segment)
        assert tier == "exact"
        return pool

    pool = pool_of("FIAT DUCATO", "diesel", "utilities")
    assert dict(zip(pool.tsn, pool.power_kw)) == {"BAA": 88, "BAC": 110, "AAB": 103}
    # Of codes from 2012 and 2011: the 300 and 900 cars count for three and four of the five years they were registered in.
    assert dict(zip(pool.tsn, targets.prior(pool, "10_to_14")[0])) == pytest.approx(
        {"BAA": 500 / 1400, "BAC": 180 / 1400, "AAB": 720 / 1400})
    assert set(pool_of("FIAT DUCATO", "diesel", "wohnmobile").tsn) == {"BAA", "BAC", "AAB", "AAC"}
    assert list(pool_of("RENAULT ARKANA", "hybrid", "suv").power_kw) == [103]
    assert list(pool_of("SONSTIGE SONSTIGE", "petrol", "sportwagen").power_kw) == [397]
    # A car without a type of its series still gets an engine from the catalogue.
    assert list(lookup.brand_fuel_pools["Fiat", "Diesel"].tsn) == ["BAA"]
    # The label of the catalogue stays, also where the KBA has another fuel. The added types carry the one of the KBA.
    assert (lookup.original_fuels["3333", "BNM", 103], lookup.original_fuels["4136", "BAC", 110]) == ("Benzin", "Diesel")

    counts = json.loads(json.dumps(additions.counts, allow_nan=False))  # as in the report file of the stage
    assert counts["types_of_the_kba_lists"] == {"with_rating": 5, "all": 6, "cars_with_rating": 12_529, "cars": 12_569}
    assert counts["types_added_from_the_kba_lists"] == {"types": 4, "cars": 1_960}
    assert counts["ratings_replaced"] == 1
    assert counts["year_of_added_types"] == {"types": {"sv42": 2, "younger": 3}, "cars": {"sv42": 1_200, "younger": 11_329}}
    assert (counts["types_by_series"]["found_by_code"], counts["types_by_series"]["listed_by_code"]) == (5, 6)


def test_a_type_is_as_old_as_its_code_in_the_list_of_the_kba():
    """The model took the year from the codes around: the KBA assigns them in alphabetical order, but it fills gaps later. The
    code of a hybrid Mazda CX-5 of 2025 stands between one of 2011 and one of 2020, so cars of 2012 got its engine."""
    additions = _with_kba_types([("5003/AAP", 2, "", "MAZDA CX-5"), ("5003/AAQ", 900, "", "MAZDA CX-5")])
    emissions = {("5003", "AAP", 104): {"0008": ("36EB",)}, ("5003", "AAQ", 121): {"0008": ("36AP",)}}
    around = {("5003", "AAO", 110): Period(50, 2011, 2015, "assignment"),
              ("5003", "AAU", 135): Period(70, 2020, 2024, "assignment")}
    _, targets = additions.with_registrations(emissions, VariantTargets(around, {}), {("5003", "AAQ"): TypeCode(2022, 1998)})
    assert targets.periods == {**around, ("5003", "AAQ", 121): Period(900, 2022, 2026, "assignment"),
                               ("5003", "AAP", 104): Period(2, 2025, 2029, "assignment")}  # younger than the list
    assert targets.cars_by_age(("5003", "AAQ", 121)).tolist() == [900, 0, 0, 0, 0, 0, 0]
    assert not targets.cars_by_age(("5003", "AAP", 104)).any()  # the fleet has no car of 2025


def test_an_added_type_has_its_published_displacement_or_that_of_the_most_similar_type(tmp_path):
    """The lists with the cars, the rating and the fuel give no displacement: it was empty for nearly every motorhome."""
    catalogue = [("4136/BAA", "Fiat Ducato 2.8 JTD", "Diesel", 110, 2800),  # 21 years older than CAC
                 ("4136/BAB", "Fiat Ducato 3.0 JTD", "Diesel", 130, 2999),
                 ("4136/BAC", "Fiat Ducato 2.0 JTD", "Diesel", 103, 1997),
                 ("4136/BAD", "Fiat Ducato 2.5 JTD", "Diesel", 110, 2499),  # of unknown year
                 ("4136/BAE", "Fiat Ducato 2.0", "Benzin", 110, 1998),
                 ("4136/BAF", "Fiat Freemont 2.0 JTD", "Diesel", 110, 1956)]
    _write_catalogue(tmp_path, [("Fiat", *row[:4]) for row in catalogue], [row[4] for row in catalogue])
    added = {("4136", "CAA", 103): ("0002", 300, "FIAT DUCATO"), ("4136", "CAB", 103): ("0002", 200, "FIAT DUCATO"),
             ("4136", "CAC", 110): ("0002", 90, "FIAT DUCATO"), ("4136", "CAD", 90): ("0004", 50, "FIAT DUCATO"),
             ("4136", "CAE", 103): ("0002", 20, "FIAT DUCATO"),
             ("5013", "AJZ", 114): ("0015", 40, "TOYOTA MIRAI"), ("4019", "AAA", 456): ("0001", 6, "FERRARI ROMA")}
    first_year = dict.fromkeys(added, 2020) | {
        ("4136", "BAA", 110): 2001, ("4136", "BAB", 130): 2022, ("4136", "BAC", 103): 2020, ("4136", "BAE", 110): 2022,
        ("4136", "BAF", 110): 2022, ("4136", "CAC", 110): 2022}
    emissions = {key: {fuel: ("36AP",)} for key, (fuel, *_) in added.items()}
    additions, targets = _with_kba_types(
        [(f"{hsn}/{tsn}", cars, "", model) for (hsn, tsn, _), (_, cars, model) in added.items()],
        displacements_by_hand={("4136", "CAE"): 2287, ("4136", "CAA"): 1}).with_registrations(
        emissions, VariantTargets({key: Period(10, year, year + 4, "assignment") for key, year in first_year.items()}, {}),
        {("4136", "CAA"): TypeCode(2020, 2184), ("4136", "CAB"): TypeCode(2020, 2184), ("4136", "CAD"): TypeCode(2020, None)})
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), fuel_codes={}, emissions=emissions, additions=additions)

    def drawn(model, powertrain):
        cars = _engines(lookup, model, powertrain, cars=200)[2]
        additions.label_displacements(cars)
        return set(zip(cars.tsn, cars.displacement_ccm.fillna(-1), cars.displacement_source))

    # CAC follows BAC, CAA, CAB and CAE, two years older and 7 kW weaker. Two of these four have 2184 cm3.
    assert drawn("FIAT DUCATO", "diesel") == {
        ("BAA", 2800, "catalogue"), ("BAB", 2999, "catalogue"), ("BAC", 1997, "catalogue"), ("BAD", 2499, "catalogue"),
        ("CAA", 2184, "sv42"), ("CAB", 2184, "sv42"), ("CAC", 2184, "similar_type"), ("CAE", 2287, "looked_up")}
    assert drawn("FIAT DUCATO", "bev") == {("CAD", 0, "not_applicable")}
    assert drawn("FERRARI ROMA", "petrol") == {("AAA", -1, "unknown")}  # no other type of the series
    assert additions.counts["displacement_of_added_types"] == {  # neither the electric van nor the fuel-cell car has one
        "types": {"sv42": 2, "looked_up": 1, "similar_type": 1, "unknown": 1, "not_applicable": 2},
        "cars": {"sv42": 500, "looked_up": 20, "similar_type": 90, "unknown": 6, "not_applicable": 90}}


def test_motorhomes_without_a_published_type_get_the_types_of_similar_ones(tmp_path):
    """The KBA publishes no rating for half of the motorhomes. Their entry only had the types it does publish, and a "VW
    SONSTIGE" got the engine of any car of the marque. A type now counts as many cars as motorhomes it stands for."""
    _write_catalogue(tmp_path, [("Fiat", "4136/BAA", "Fiat Ducato 2.3 JTD", "Diesel", 88),
                                ("Fiat", "4136/BAB", "Fiat Ducato 2.8 JTD", "Diesel", 94),
                                ("Fiat", "4136/BAX", "Fiat Panda 1.3", "Diesel", 51),
                                ("Renault", "3333/CAB", "Renault Master 2.5", "Diesel", 84),
                                ("Peugeot", "3003/EAA", "Peugeot J5 2.5", "Diesel", 55),
                                ("Peugeot", "3003/EAB", "Peugeot Boxer 2.2", "Diesel", 88),
                                ("MAN", "0005/CAX", "Mini Clubman One D", "Diesel", 66)])
    campers = [("1727/AAC", 600, 132, "FIAT DUCATO"), ("4136/BAD", 20, 107, "FIAT SONSTIGE"),
               ("3333/CAA", 400, 120, "RENAULT MASTER"), ("7731/DAA", 10, 206, "MAN SONSTIGE")]
    stock = {("4136", "BAA", 88): 500, ("4136", "BAB", 94): 500, ("4136", "BAX", 51): 9_000, ("3333", "CAB", 84): 100,
             ("3003", "EAB", 88): 60, **{(*code.split("/"), power_kw): cars for code, cars, power_kw, _ in campers}}
    old = {("4136", "BAB", 94), ("3333", "CAB", 84)}
    targets = VariantTargets({key: Period(cars, *((1995, 1999) if key in old else (2010, 2014)), "assignment")
                              for key, cars in stock.items()}, {})
    emissions = {key: {"0002": ("35J0",)} for key in stock}
    registered = pd.DataFrame({"diesel": {"FIAT DUCATO": 1_000, "FIAT SONSTIGE": 122, "RENAULT MASTER": 300, "RENAULT TRAFIC": 7,
                                          "PEUGEOT BOXER": 40, "PEUGEOT J5": 5, "MAN SONSTIGE": 30, "SONSTIGE SONSTIGE": 50}})
    additions, targets = _with_kba_types([(code, cars, "wohnmobile", model) for code, cars, _, model in campers],
                                         motorhomes=registered).with_registrations(emissions, targets, {})
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), fuel_codes={}, emissions=emissions, additions=additions)

    def pool_of(model, segment="wohnmobile"):
        pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, "diesel", ["Diesel"], segment)
        assert tier == "exact"
        return pool

    def shares(model, band):
        pool = pool_of(model)
        return {tsn: share for tsn, share in zip(pool.tsn, targets.prior(pool, band)[0]) if share}

    # 400 of the 1,000 Ducato have no type of their own. All 1,600 cars of the series stand for them, each for a quarter.
    assert shares("FIAT DUCATO", "10_to_14") == pytest.approx({"AAC": 750 / 875, "BAA": 125 / 875})
    assert shares("FIAT DUCATO", "25_to_29") == {"BAB": 1}
    # In the collective entry of the marque, 102 of 122 are like its own type (20 cars) and the 1,000 Ducato above.
    assert shares("FIAT SONSTIGE", "10_to_14") == pytest.approx({"BAD": 22 / 109.5, "AAC": 75 / 109.5, "BAA": 12.5 / 109.5})
    # The types of the Master explain all of them. Another type still counts for an age they do not have.
    assert shares("RENAULT MASTER", "10_to_14") == {"CAA": 1} and shares("RENAULT MASTER", "25_to_29") == {"CAB": 1}
    assert shares("RENAULT TRAFIC", "10_to_14") == {"CAA": 1}  # a series without a type
    assert set(pool_of("PEUGEOT J5").tsn) == {"EAA"}  # its own type, although nothing gives its cars and years
    assert shares("MAN SONSTIGE", "10_to_14") == {"DAA": 1}  # trucks, never a Mini that the catalogue files under MAN
    assert shares("SONSTIGE SONSTIGE", "10_to_14").keys() == {"AAC", "BAA", "BAD", "CAA", "DAA", "EAB"}
    assert additions.counts["motorhomes"] == {"registered": 1_554, "of_a_published_type": 930, "others_by_source": {
        "series": 445, "marque": 129, "all motorhomes": 50}}
    # A Ducato that is no motorhome keeps the types of the series with their full stock.
    pool = pool_of("FIAT DUCATO", "utilities")
    assert (sorted(pool.tsn), pool.stock_factors) == (["BAA", "BAB"], None)


def test_only_marques_without_a_type_are_reported_as_unmapped(lookups, caplog):
    cars = pd.DataFrame(dict(brand=["MG", "SONSTIGE"], model=["MG ROEWE 4", "SONSTIGE SONSTIGE"], powertrain="bev",
                             segment="kompaktklasse"))
    out = hsn_tsn.attach_hsn_tsn(cars, lookup=lookups["with"], strict_matching=True, random_seed=1)
    assert list(out.hsn_tsn_match_tier) == ["exact", "global"]
    assert "SONSTIGE=1" in caplog.text and "MG=" not in caplog.text


def test_an_old_type_leaves_its_series_only_for_a_group_of_its_own(tmp_path):
    """The KBA counts the first Golf in no segment, although it has the name of a series. A fleet without a group for such cars
    (``fleet_registered_proportions_enabled`` off) still has it as a Golf."""
    _write_catalogue(tmp_path, [("VW", "0600/X30", "VW Golf I 1.6", "Benzin", 55), ("VW", "0603/X31", "VW Golf VIII 1.5", "Benzin", 96)])
    table = pd.DataFrame([("0600", "X30", "", "VW GOLF"), ("0600", "X30", ft.UNASSIGNED_SEGMENT, ft.COLLECTIVE_ENTRY)],
                         columns=["hsn", "tsn", "segment", "model"]).assign(trade_name="GOLF", registered_cars=9_364)

    def types(unassigned, model, segment):
        additions = catalogue_additions.read(DATA_PATH, unassigned=unassigned, vehicle_types=table)
        lookup = hsn_tsn.HsnTsnLookup.from_data_path(str(tmp_path), additions=additions)
        pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, "petrol", ["Benzin"], segment)
        return tier, set(pool.tsn)

    assert types(True, "VW GOLF", "kompaktklasse") == ("exact", {"X31"})
    assert types(True, ft.COLLECTIVE_ENTRY, ft.UNASSIGNED_SEGMENT) == ("exact", {"X30"})
    assert types(False, "VW GOLF", "kompaktklasse") == ("exact", {"X30", "X31"})
    assert types(False, ft.COLLECTIVE_ENTRY, ft.UNASSIGNED_SEGMENT)[0] == "global"


def test_every_addition_belongs_to_a_registered_series():
    additions = catalogue_additions.read(DATA_PATH)
    fuel = ft.load_model_fuel(DATA_PATH)
    assert set(additions.names) <= set(fuel.model)
    lookup = hsn_tsn.HsnTsnLookup.from_frame(additions.types)  # the added types alone
    lookup.additions = additions
    found = set()
    for name, group in additions.types.fuel.groupby(additions.types.fuel.map(FUEL_STRING_TO_POWERTRAIN)):
        for model in fuel.model[fuel[f"{name}_share"] > 0]:
            pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, name, sorted(set(group)), None)
            if tier == "exact":
                found |= set(zip(pool.hsn, pool.tsn, pool.power_kw))
    types = additions.types
    assert set(zip(types.hsn, types.tsn, types.power_kw)) <= found
    # A wrong code in the table of displacements would only leave the type with an estimate.
    listed = additions.vehicle_types
    assert set(additions.displacements_by_hand) <= set(zip(listed.hsn, listed.tsn))


@pytest.mark.parametrize("table, old, new, message", [
    (catalogue_additions.TABLE, "Lotus Elise SC,162", "Lotus Elise SC,0", "power"),
    (catalogue_additions.TABLE, "0603,CXU", "0603,", "type code"),
    (catalogue_additions.TABLE, "Benzin/Elektro Plug-in", "Plug-in", "fuel"),
    (catalogue_additions.TABLE, "Lamborghini,,,Lamborghini Urus,", "Lambo,,,Lambo Urus,", "brand"),
    (catalogue_additions.TABLE, "power_kw", "power", "power_kw"),
    (catalogue_additions.DISPLACEMENT_TABLE, "CX-5 2.5 e-Skyactiv G,2488", "CX-5 2.5 e-Skyactiv G,2.5", "displacement"),
    (catalogue_additions.DISPLACEMENT_TABLE, "5003,AAP", "5003,", "type code"),
    (catalogue_additions.DISPLACEMENT_TABLE, "0005,DPN", "0005,DPM", "repeated type"),
])
def test_an_unusable_table_written_by_hand_stops_the_run(tmp_path, table, old, new, message):
    folder = tmp_path / ft.KBA_SUBDIR
    folder.mkdir(parents=True)
    for name in (catalogue_additions.TABLE, catalogue_additions.DISPLACEMENT_TABLE):
        text = (DERIVED / name).read_text(encoding="utf-8")
        if name == table:
            assert old in text
            text = text.replace(old, new)
        (folder / name).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        catalogue_additions.read(str(tmp_path))


@_needs_local_catalogue
def test_the_public_pages_give_the_displacement_of_the_official_list():
    """A mistyped displacement shows here. The types of the first table that SV 4.2 has as well have the same one, those of the
    second table, which it lacks, one that other types have."""
    listed = vehicle_type_codes.read(DERIVED / vehicle_type_codes.TABLE)
    official = {code: known.displacement_ccm for code, known in listed.items() if known.displacement_ccm}
    types = catalogue_additions.read_supplement(DATA_PATH)
    pages = dict(zip(zip(types.hsn, types.tsn), types.displacement_ccm))
    both = [code for code, cm3 in pages.items() if code in official and cm3 > 0]
    assert len(both) > 20 and {code: pages[code] for code in both} == {code: official[code] for code in both}
    assert set(catalogue_additions.read_displacements(DATA_PATH).values()) <= set(official.values())


@_needs_local_catalogue
def test_the_official_list_lacks_no_older_type_that_the_model_can_use():
    """The model takes a registered type that SV 4.2 lacks for one of 2025. Hardly a type of the scraped catalogue is that young."""
    listed = vehicle_type_codes.read(DERIVED / vehicle_type_codes.TABLE)
    scraped = pd.read_csv(Path(DATA_PATH) / hsn_tsn.HSN_TSN_RELATIVE_PATH, usecols=["hsn", "tsn"], dtype=str)
    rated = catalogue_additions.ratings(vehicle_emissions.read(DERIVED / vehicle_emissions.TABLE))
    older = rated.keys() & set(zip(scraped.hsn, scraped.tsn))
    assert len(older) > 10_000 and len(older - listed.keys()) < 0.001 * len(older)


@_needs_local_catalogue
def test_the_registered_cars_find_the_types_of_their_series(caplog):
    # Reads the whole catalogue (about 25 s): only the real files can show that a name or a type is still missing, or that a
    # name takes the types of another series.
    emissions = vehicle_emissions.read(DERIVED / vehicle_emissions.TABLE)
    with caplog.at_level("INFO"):
        additions, targets = catalogue_additions.read(DATA_PATH).with_registrations(
            emissions, VariantTargets.read(DERIVED / MODEL_TABLE, model_age=True),
            vehicle_type_codes.read(DERIVED / vehicle_type_codes.TABLE))
        lookup = hsn_tsn.HsnTsnLookup.from_data_path(
            DATA_PATH, fuel_codes=targets.fuel_codes, emissions=emissions, additions=additions)
        lookup._technical_pools
    assert "names without a type: none" in caplog.text
    # About 1 % of the cars have a type that the list with the years and the displacements lacks. Every one looked up by hand is
    # used: a newer list that has the type makes its row superfluous.
    years = additions.counts["year_of_added_types"]["cars"]
    assert years["younger"] < 0.02 * years["sv42"]
    types, cars = (additions.counts["displacement_of_added_types"][name] for name in ("types", "cars"))
    assert cars["looked_up"] + cars["similar_type"] < 0.01 * cars["sv42"] and cars["unknown"] == 0
    assert types["looked_up"] == len(additions.displacements_by_hand)

    series = ft.load_model_fuel(DATA_PATH).merge(ft.load_segment_model(DATA_PATH)[["segment", "model", "count"]],
                                                 on=["segment", "model"])
    series = series[series.segment.ne("wohnmobile")]
    without, near, large, ratio = 0.0, 0.0, 0.0, {}
    for name in ("petrol", "diesel", "hybrid", "phev", "bev"):
        registered = (series["count"] * series[f"{name}_share"]).groupby(series.model).sum()
        for model, cars in registered[registered > 0].items():
            if model.endswith("SONSTIGE"):  # the rest of a marque, not a series
                continue
            types = set()
            for drive in ("petrol", "gas") if name == "petrol" else (name,):  # the KBA counts gas cars as petrol
                fuels = [fuel for fuel, value in FUEL_STRING_TO_POWERTRAIN.items() if value == drive]
                pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, drive, fuels, None)
                if tier == "exact":
                    types |= set(zip(pool.hsn, pool.tsn, pool.power_kw))
            if not types:
                without += cars
                continue
            ratio[model, name] = sum(targets.periods[key].stock for key in types.intersection(targets.periods)) / cars
            if cars >= 1_000:
                large += cars
                near += cars * (0.9 <= ratio[model, name] <= 1.1)
    # Of 47.2 million cars, 1,300 are left (2.8 million without the additions), mostly electric conversions.
    assert without < 2_500
    # 95.5 % of the cars are in a series whose types have within 10 % as many cars (85 % without the additions). The rest are
    # mostly types that several series share, and types without a published rating.
    assert near / large > 0.95
    # A name that is too short or missing moves types to a sibling series. That hardly shows in the total. The old types of the
    # Golf, the 7 Series and the Fiat 500 are among the cars without a segment.
    for key in (("AUDI A7", "diesel"), ("BMW 7ER", "petrol"), ("CITROEN C4 CACTUS", "petrol"), ("CITROEN XSARA", "petrol"),
                ("FIAT 500", "petrol"), ("VW GOLF", "petrol"),
                ("MITSUBISHI SPACE STAR", "petrol"), ("PEUGEOT 2008", "petrol"), ("PEUGEOT 308", "phev"),
                ("RENAULT MEGANE", "petrol"), ("RENAULT SCENIC", "petrol"), ("TOYOTA COROLLA", "hybrid")):
        assert ratio[key] == pytest.approx(1, abs=0.02), key

    # The types of a motorhome entry stand for as many cars as it has, no matter how many marques or entries list a type. Nothing
    # gives the cars and years of the few types of two old series.
    for model, cars in additions.motorhomes.diesel.items():
        pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split()[0]), model, "diesel", ["Diesel"], "wohnmobile")
        stock = [targets.periods[key].stock if key in targets.periods else 0 for key in zip(pool.hsn, pool.tsn, pool.power_kw)]
        expected = 0 if model in ("CITROEN C25", "MERCEDES MB 100") else cars
        assert (sum(stock * pool.stock_factors[:, 0]), tier) == (pytest.approx(expected, abs=2), "exact"), model
