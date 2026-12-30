"""Model series of the registered vehicle types that the type catalogue lacks (scripts/build_kba_vehicle_types.py).

Regression tests of the defects behind it: a motorhome with the engine of a passenger car, and a car of a collective entry of
the KBA ("Sonstige") with the engine of any other car of its marque or segment.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles.variant_power import Period
from scripts import build_kba_vehicle_types as builder

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")


def test_a_type_belongs_to_its_series_its_motorhomes_or_a_collective_entry():
    # Made-up type codes with the names of real types.
    catalogue = pd.DataFrame([
        ("Peugeot", "3003", "X01", "Peugeot 607 2.2 HDI", False),
        ("Peugeot", "3003", "X02", "Peugeot 206 1.4", False),
        ("MG", "2180", "X03", "MG MG4 Electric", True),
        ("Ford", "8566", "X15", "Ford Fiesta 1.0", False),
        ("Renault", "3333", "X16", "Renault Clio 1.2", False),
        ("Toyota", "5013", "X17", "Toyota Yaris 1.0", False),
        ("Lexus", "5048", "X18", "Lexus IS 200", False),
        ("Cupra", "7593", "X19", "Cupra Formentor 1.5", False),
        ("VW", "0600", "X20", "VW Käfer 1303", False),
        ("Ford", "0928", "X21", "Ford Capri 2300", False),
        ("Renault", "3004", "X22", "Renault R 4 TL", False),
    ], columns=["brand", "hsn", "tsn", "model", "undated"])
    missing = pd.DataFrame([
        ("0999", "X04", "B 525 SL;B 655 SL;B 660 S"), ("0999", "X05", "E 250 CDI,E 250 BLUETEC"),
        ("8566", "X06", "BIG NUGGET"), ("8566", "X07", "FORD NUGGET,FORD NUGGET P"), ("8566", "X08", "KUGA"),
        ("4019", "X09", "FERRARI PUROSANGUE"), ("4019", "X10", "FERRARI ROMA,ROMA"), ("4019", "X11", "488 SPIDER"),
        ("3333", "X12", "CAPTUR,SYMBIOZ"), ("5013", "X13", "LEXUS LFA"), ("1932", "X14", "E.GO LIFE"),
    ], columns=["hsn", "tsn", "trade_name"]).assign(registered_cars=433)
    table = builder.series_of_types(catalogue, missing, ft.load_segment_model(DATA_PATH))
    assert sorted(table[["tsn", "segment", "model"]].itertuples(index=False, name=None)) == [
        ("X01", "obere_mittelklasse", "SONSTIGE SONSTIGE"),  # the KBA has no series for it any more
        # X02 and X15 to X19: the catalogue has their series and their date. The KBA counts Cupra as Seat.
        ("X03", "", "MG ROEWE 4"),  # without a date
        ("X04", "wohnmobile", "MERCEDES SPRINTER"),  # not a B-Klasse
        ("X05", "", "MERCEDES E-KLASSE"),
        ("X06", "wohnmobile", "FORD TRANSIT, TOURNEO"),
        ("X07", "wohnmobile", "FORD TRANSIT CUSTOM"),
        ("X08", "", "FORD KUGA"),
        ("X09", "suv", "SONSTIGE SONSTIGE"),
        ("X10", "sportwagen", "SONSTIGE SONSTIGE"),
        ("X11", "", "FERRARI 488"),
        ("X12", "", "RENAULT CAPTUR"), ("X12", "", "RENAULT SYMBIOZ"),
        ("X13", "sportwagen", "SONSTIGE SONSTIGE"),
        # The KBA assigns them to no segment. Its series FORD CAPRI and RENAULT R4 are the electric cars of today.
        ("X14", "sonstige", "SONSTIGE SONSTIGE"), ("X20", "sonstige", "SONSTIGE SONSTIGE"),
        ("X21", "sonstige", "SONSTIGE SONSTIGE"), ("X22", "sonstige", "SONSTIGE SONSTIGE"),
    ]


def test_the_oldest_types_have_no_room_in_a_series_with_too_many_cars():
    # Made-up cars. The KBA counts only the newer generations of some series.
    periods = {name: Period(cars, start, start + 7, "assignment") for name, cars, start in (
        ("golf 1", 300, 1974), ("golf 2", 150, 1983), ("golf 3", 200, 1991), ("golf 8", 800, 2020),
        ("polo", 650, 2010), ("rio 1", 60, 2000), ("rio 2", 170, 2005), ("two marques", 100, 2003), ("one marque", 100, 2004))}
    counted = pd.Series({"GOLF": 1_000, "POLO": 500, "RIO": 205, "C-MAX": 150, "GRAND C-MAX": 50, "CAPRI": 40})
    types = {"GOLF": {"golf 1", "golf 2", "golf 3", "golf 8"}, "POLO": {"polo"}, "RIO": {"rio 1", "rio 2"},
             "C-MAX": {"two marques", "one marque"}, "GRAND C-MAX": {"two marques"}, "CAPRI": set()}
    # 150 cars too many are no reason to call the Polo of 2010 a vintage car, and 25 are less than half of the old Rio. The two
    # C-Max share a type: together they have as many cars as the KBA counts.
    assert builder.oldest_surplus(counted, types, periods) == {"GOLF": ["golf 1", "golf 2"]}
    assert builder.oldest_surplus(counted.replace(205, 200), types, periods)["RIO"] == ["rio 1"]


def test_the_committed_types_have_no_more_cars_than_the_kba_counts():
    table = ft.load_vehicle_types(DATA_PATH)
    registered = ft.load_segment_model(DATA_PATH).set_index(["segment", "model"])["count"]
    cars = table[table.segment.ne("")].groupby(["segment", "model"]).registered_cars.sum()
    # The KBA rounds nothing, but a type can also have cars in another segment.
    assert len(cars) > 25 and (cars <= 1.02 * registered.reindex(cars.index)).all()


@pytest.mark.parametrize("old, new, message", [
    ("hsn,", "maker,", "hsn"),
    ("\n0603,", "\n603,", "type code"),
    (",wohnmobile,VW TRANSPORTER", ",campers,VW TRANSPORTER", "segment"),
    (",wohnmobile,VW TRANSPORTER", ",suv,VW TRANSPORTER", "VW TRANSPORTER"),
    (",VW TRANSPORTER", ",VW T7", "VW T7"),
])
def test_an_unusable_table_stops_the_run(tmp_path, old, new, message):
    folder = tmp_path / ft.KBA_SUBDIR
    folder.mkdir(parents=True)
    for name in (ft.VEHICLE_TYPES_TABLE, ft.SEGMENT_MODEL_TABLE):
        text = (Path(DATA_PATH) / ft.KBA_SUBDIR / name).read_text(encoding="utf-8")
        if name == ft.VEHICLE_TYPES_TABLE:
            assert old in text
            text = text.replace(old, new)
        (folder / name).write_text(text, encoding="utf-8")
    with pytest.raises(RuntimeError, match=message):
        ft.load_vehicle_types(str(tmp_path))
