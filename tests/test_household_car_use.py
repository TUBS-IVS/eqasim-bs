"""The report on the use of the household cars, on a hand-made run archive of three households (#846)."""
import gzip
import json

import pandas as pd
import pytest

from braunschweig.analysis import household_car_use

PREFIX = "run_"

#: Household 10: one car, persons 1 and 2 away at the same time, both on routing cars (marked). Household 20: one
#: electric company car, persons 3 and 4 one after the other (4 leaves at the second 3 is back). Household 30: two cars,
#: one driver. Person 99 is no resident.
LEGS = [
    ("1", "08:00:00", "00:30:00", 4000, "h1", "w", "1:routing"),
    ("1", "16:00:00", "00:30:00", 4000, "w", "h1", "1:routing"),
    ("2", "08:15:00", "00:30:00", 1000, "h1", "x", "2:car"),
    ("2", "09:00:00", "00:30:00", 1000, "x", "h1", "2:car"),
    ("3", "08:00:00", "00:20:00", 10000, "h2", "s", "3:car:0"),
    ("3", "08:20:00", "00:20:00", 10000, "s", "h2", "3:car:0"),
    ("4", "08:40:00", "00:10:00", 5000, "h2", "t", "3:car:0"),
    ("4", "09:00:00", "00:10:00", 5000, "t", "h2", "3:car:0"),
    ("5", "10:00:00", "00:10:00", 3000, "h3", "y", "5:car:0"),
    ("5", "11:00:00", "00:10:00", 3000, "y", "h3", "5:car:0"),
    ("99", "08:00:00", "00:30:00", 7000, "g", "h1", "99:car"),
]
VEHICLES = """owner_id;household_id;mode;vehicle_id;type_id;powertrain;age;holder_type
1;10;car;1:car:0;car_a;petrol;3;private
2;10;car;2:car;default_car;;;
2;10;car_passenger;2:passenger;default_car_passenger;;;
3;20;car;3:car:0;car_b;bev;12;company
5;30;car;5:car:0;car_c;diesel;22;private
5;30;car;5:car:1;car_d;petrol;7;company
"""
MODES = {"1": ["car"] * 2, "2": ["car"] * 2, "3": ["car", "car", "walk", "walk"], "4": ["car"] * 2,
         "5": ["car"] * 2, "99": ["pt"]}


def _write_households(archive, marked):
    with gzip.open(archive / "matsim_output" / "output_households.xml.gz", "wt") as file:
        file.write('<households xmlns="http://www.matsim.org/files/dtd">' + "".join(
            f'<household id="{hid}"><members>' + "".join(f'<personId refId="{p}"/>' for p in members)
            + "</members><vehicles>" + "".join(f'<vehicleDefinitionId refId="{c}"/>' for c in cars)
            + '</vehicles><attributes><attribute name="householdVehicleCountV1" class="java.lang.Integer">'
            + f"{len(cars)}</attribute>"
            + ('<attribute name="householdCarsUnresolved" class="java.lang.Boolean">true</attribute>'
               if marked and hid == "10" else "")
            + "</attributes></household>"
            for hid, members, cars in (("10", ["1", "2"], ["1:car:0"]), ("20", ["3", "4"], ["3:car:0"]),
                                       ("30", ["5"], ["5:car:0", "5:car:1"]))) + "</households>")


def _write_legs(archive, legs):
    """Every leg is a car trip of its own; the links h1, h2 and h3 are the homes. The trips without a car come from MODES."""
    table = pd.DataFrame(legs, columns=["person", "dep_time", "trav_time", "distance", "start_link", "end_link",
                                        "vehicle_id"]).assign(mode="car")
    table["trip_id"] = table["person"] + "_" + table.groupby("person").cumcount().astype(str)
    table.to_csv(archive / "matsim_output" / "output_legs.csv.gz", sep=";", index=False)
    trips = pd.DataFrame({"person": table["person"], "trip_id": table["trip_id"], "main_mode": "car"})
    for end, link in (("start", "start_link"), ("end", "end_link")):
        trips[f"{end}_activity_type"] = table[link].str.startswith("h").map({True: "home", False: "work"})
    others = pd.DataFrame([(person, f"{person}_other{number}", mode, "home", "home") for person, modes in MODES.items()
                           for number, mode in enumerate(modes) if mode != "car"], columns=trips.columns)
    pd.concat([trips[trips["person"] != "99"], others]).to_csv(
        archive / "matsim_output" / "output_trips.csv.gz", sep=";", index=False)


def _archive(tmp_path):
    archive = tmp_path / "output"
    (archive / "matsim_output").mkdir(parents=True)
    (archive / f"{PREFIX}persons.csv").write_text("person_id;household_id\n1;10\n2;10\n3;20\n4;20\n5;30\n")
    (archive / f"{PREFIX}vehicles.csv").write_text(VEHICLES)
    _write_households(archive, marked=True)
    _write_legs(archive, LEGS)
    # Person 4 has a trip over the border: still a resident of the synthesis table.
    pd.DataFrame({"person": list(MODES), "isOutside": [p == "4" for p in MODES]}).to_csv(
        archive / "matsim_output" / "output_persons.csv.gz", sep=";", index=False)
    return archive


def test_the_report_reproduces_the_hand_computed_use_of_the_cars(tmp_path):
    archive = _archive(tmp_path)
    out = tmp_path / "report" / "car_use.json"
    household_car_use.main(["--archive", str(archive), "--prefix", PREFIX, "--out", str(out)])
    result = json.loads(out.read_text())

    assert (result["drivers"], result["car_legs"], result["trips"], result["unresolved_households"]) == (5, 10, 12, 1)
    assert result["car_km"] == pytest.approx(46)
    assert result["drivers_on_routing_car_share"] == pytest.approx(2 / 5)
    assert result["km_on_routing_car_share"] == pytest.approx(10 / 46)
    assert result["households_with_car_trip"] == 3
    assert result["households_over_stock"] == 1
    assert result["households_over_stock_unmarked"] == 0
    assert result["km_share_by_drive"] == pytest.approx(
        {"bev": 30 / 46, "diesel": 6 / 46, "petrol": 0.0, "routing_car": 10 / 46})
    # Per car of the class, used or not: one of the two petrol cars is 1:car:0, the other 5:car:1; neither moves.
    assert result["km_per_day_by_drive"] == {"bev": 30.0, "diesel": 6.0, "petrol": 0.0}
    assert result["km_per_day_by_age"] == {"0-4": 0.0, "5-9": 0.0, "10-14": 30.0, "15-19": None, "20+": 6.0}
    assert result["km_per_day_by_holder"] == {"company": 15.0, "private": 3.0}
    assert result["mode_shares"] == pytest.approx({"car": 10 / 12, "walk": 2 / 12})
    # The main car is the company car, also where it is listed second (5: the petrol car); 2 and 4 own none.
    assert result["mode_shares_by_holder"] == {"company": pytest.approx({"car": 4 / 6, "walk": 2 / 6}),
                                               "private": {"car": 1.0, "walk": 0.0},
                                               "no_own_car": {"car": 1.0, "walk": 0.0}}
    assert result["mode_shares_by_drive"] == {"bev": {"car": 0.5, "walk": 0.5}, "petrol": {"car": 1.0, "walk": 0.0},
                                              "no_own_car": {"car": 1.0, "walk": 0.0}}

    # Since the fleet names the driven car, its choice counts: here person 5 drives the diesel car.
    table = pd.read_csv(archive / f"{PREFIX}vehicles.csv", sep=";")
    table.assign(owner_main_car=table["vehicle_id"].ne("5:car:1")).to_csv(archive / f"{PREFIX}vehicles.csv", sep=";", index=False)
    named = household_car_use.car_use(archive, PREFIX)
    assert named["mode_shares_by_drive"]["diesel"] == {"car": 1.0, "walk": 0.0}
    assert named["mode_shares_by_holder"]["company"] == {"car": 0.5, "walk": 0.5}
    assert named["km_per_day_by_drive"] == result["km_per_day_by_drive"]

    _write_households(archive, marked=False)
    unmarked = household_car_use.car_use(archive, PREFIX)
    assert (unmarked["unresolved_households"], unmarked["households_over_stock"],
            unmarked["households_over_stock_unmarked"]) == (0, 1, 1)


@pytest.mark.parametrize("legs, over_stock", [
    # Person 4 wants to leave at 08:30 and waits until the car is back at 08:40. The table counts the wait as travel.
    ([LEGS[4], LEGS[5], ("4", "08:30:00", "00:20:00", 5000, "h2", "t", "3:car:0"), LEGS[7]], 0),
    # The day begins at work, after a night shift. The car is home at 07:20.
    ([("3", "07:00:00", "00:20:00", 9000, "w", "h2", "3:car:0"), LEGS[6], LEGS[7]], 0),
    # A car that stands at work since yesterday is away while person 4 drives another one.
    ([("3", "18:00:00", "00:20:00", 9000, "w", "h2", "3:car:0"),
      ("4", "08:40:00", "00:10:00", 5000, "h2", "t", "4:routing"), ("4", "09:00:00", "00:10:00", 5000, "t", "h2", "4:routing")], 1),
    # Person 3 comes home without the car, which stays away.
    ([LEGS[4], ("4", "10:00:00", "00:10:00", 5000, "h2", "t", "4:routing")], 1),
])
def test_cars_are_counted_while_they_are_away_and_not_the_drivers_who_wait_for_them(tmp_path, legs, over_stock):
    archive = _archive(tmp_path)
    _write_legs(archive, legs)
    result = household_car_use.car_use(archive, PREFIX)
    assert result["households_over_stock"] == result["households_over_stock_unmarked"] == over_stock


def test_an_unknown_car_fails_and_an_old_table_without_holders_reports_none(tmp_path, caplog):
    archive = _archive(tmp_path)
    table = pd.read_csv(archive / f"{PREFIX}vehicles.csv", sep=";")
    table.drop(columns="holder_type").to_csv(archive / f"{PREFIX}vehicles.csv", sep=";", index=False)
    result = household_car_use.car_use(archive, PREFIX)
    assert result["km_per_day_by_holder"] is None and result["mode_shares_by_holder"] is None
    assert "holder_type" in caplog.text
    _write_legs(archive, LEGS + [("5", "12:00:00", "00:10:00", 100, "h3", "y", "7:car:0")])
    with pytest.raises(ValueError, match=r"1 car leg.*7:car:0"):
        household_car_use.car_use(archive, PREFIX)
