"""The pictures of the README: GitHub can show them, and the text around them states the numbers they show."""
from __future__ import annotations

import datetime
import json
import re
import xml.etree.ElementTree as ElementTree
from collections import Counter
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from braunschweig.analysis.readme_showcase import build, day_figures, fleet_figure, registry_figures
from braunschweig.analysis.readme_showcase.extract.durations import durations
from braunschweig.analysis.readme_showcase.extract.fleet import household_cars, per_municipality
from braunschweig.analysis.readme_showcase.extract.region import BINS, PURPOSES, STEP_S, trips_inside
from braunschweig.analysis.readme_showcase.film import compose, traffic
from braunschweig.documentation import dag, registries, schema

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets" / "readme"


def _clock(minute_of_day: int) -> str:
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def test_the_readme_states_the_numbers_of_its_pictures():
    """A new reference run redraws the pictures; this lists every sentence that still tells the numbers of the old one."""
    facts = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))
    run, fleet = facts["run"], facts["fleet"]
    shown, cars = run["figures"], fleet["figures"]["electric-cars"]
    totals, day, commuters = (shown[name] for name in ("numbers", "activities", "commuters"))
    published, harmonized = (
        shown["census"][f"share_of_{kind}_cells_with_consistent_household_sizes"] for kind in ("published", "harmonized")
    )
    peak = {
        purpose: _clock(shown["departures"][f"peak_{purpose}_minute_of_day"])
        for purpose in ("work", "education", "escort", "shop", "leisure", "home")
    }
    away, away_at = f"{day['peak_away_from_home']:,} residents", _clock(day["peak_away_minute_of_day"])
    origin, destination, largest_flow = commuters["largest_flows"][0]
    share = cars["battery_electric_share_by_district"]
    first, last = max(share, key=share.get), min(share, key=share.get)
    simulation_minutes = round(shown["terminal"]["seconds_per_stage"]["matsim.simulation.run"] / 60)
    expected = [
        f"[`{run['id']}`]({run['manifest']})",
        f"[`{fleet['id']}`]({fleet['manifest']})",
        f"[separate draw of the household cars]({fleet['manifest']})",
        f"{totals['residents'] / 1e6:.2f} million residents",
        f"{totals['residents']:,} residents, {totals['households']:,} households, {totals['household cars']:,} household cars"
        f" and {totals['trips on one weekday']:,} trips",
        f"In the published census, {100 * published:.0f} % of the cells of the region are consistent, after the preparation with"
        f" cleancensus {100 * harmonized:.0f} %.",
        "the household sizes do not add up to the published number of households in"
        f" {100 * (1 - published):.0f} % of the cells of the region",
        f"The maximum of {away} away from home is reached at {away_at}.",
        f"The maximum is reached at {away_at}, when {away}, i.e. {100 * day['peak_away_from_home'] / day['residents']:.0f} % of the"
        " population, are away from home.",
        f"Departures to work peak at {peak['work']}, to education at {peak['education']}, for escorting at {peak['escort']}, for"
        f" shopping at {peak['shop']}, for leisure at {peak['leisure']} and to home at {peak['home']}.",
        f"The departures to work peak at {peak['work']} and those to education at {peak['education']}, whereas shopping trips peak"
        f" at {peak['shop']} and leisure trips at {peak['leisure']}.",
        "Trips with other purposes and trips to destinations outside the region are not shown. They account for"
        f" {100 * shown['departures']['trips_not_shown'] / totals['trips on one weekday']:.0f} % of all trips.",
        f"Each moving dot represents {commuters['commuters_per_dot']} commuters.",
        f"{commuters['commuters_between_municipalities']:,} residents commute to a workplace in a different municipality",
        f"The largest flow leads from {origin} to {destination} with {largest_flow:,} commuters.",
        f"the {commuters['flows_drawn']} largest flows, which cover {100 * commuters['share_of_commuters_drawn']:.0f} % of these"
        " commuters",
        f"from {100 * share[first]:.1f} % in {first} to {100 * share[last]:.1f} % in {last}",
        f"Of {cars['household_cars']:,} household cars, {cars['battery_electric_cars']:,} are battery-electric, i.e."
        f" {100 * cars['battery_electric_share']:.1f} %. Their share is highest in {first} with {100 * share[first]:.1f} % and"
        f" lowest in {last} with {100 * share[last]:.1f} %.",
        f"The simulation with {shown['terminal']['iterations']} iterations took {simulation_minutes // 60} h"
        f" {simulation_minutes % 60:02d} min.",
    ]
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert [sentence for sentence in expected if sentence not in readme] == []


def test_every_resident_away_from_home_is_in_an_area_of_the_activities_figure():
    """The marked maximum once counted residents outside the region, whom no area showed."""
    facts = {"persons": 1000, "pulse_names": PURPOSES, "pulse_step_s": STEP_S}
    pulse, moving = np.zeros((len(PURPOSES), BINS), int), np.zeros((1, BINS), int)
    pulse[PURPOSES.index("home")] = 1000
    pulse[:, 144] = [300, 200, 100, 50, 50, 50, 50, 150]  # noon, in the order of PURPOSES; 50 residents travel
    moving[0, 144] = 50
    _, numbers = day_figures.activities({"pulse": pulse, "moving": moving}, facts)
    assert numbers["peak_away_from_home"] == 700
    with pytest.raises(ValueError, match="in none of the areas"):
        day_figures.activities({"pulse": pulse, "moving": 0 * moving}, facts)


def test_the_way_beyond_the_border_is_no_trip():
    """The cutter splits a trip that leaves the region; 132,681 of its pieces were once counted as trips."""
    trips = pd.DataFrame({"person_id": [1, 1, 1, 2], "mode": ["car", "outside", "car", "walk"]})
    assert trips_inside(trips, persons=[1]).index.tolist() == [0, 2]


def test_the_film_shows_every_vehicle_once_and_as_many_lights_as_vehicles():
    """Once, a change of links in the second of a frame counted twice, and the lights showed the mean of the last 2.5 hours."""
    enters, leaves = 10 * traffic.KIND_ENTERS_LINK, 10 * traffic.KIND_LEAVES_TRAFFIC
    events = []  # vehicle, second, link, event; the three links form a triangle in the picture
    for vehicle in range(100):  # a morning peak; frames are 180 s apart, so that each frame meets a change of links
        begin, end = (6 * 3600, 9 * 3600) if vehicle < 30 else (7 * 3600, 8 * 3600)
        events += [(vehicle, second, second // 6 % 3, enters) for second in range(begin, end, 6)]
        events.append((vehicle, end, (end // 6 - 1) % 3, leaves))
    noon = 12 * 3600
    # leaves the box and is back before the assumed end of its first link; enters two links in the same second
    events += [(100, noon - 5, 0, enters), (100, noon - 2, 2, enters), (100, noon + 60, 2, leaves)]
    events += [(101, noon, 0, enters), (101, noon, 1, enters), (101, noon + 60, 1, leaves)]
    vehicle, second, link, kind = np.array(events).T
    x, y, _ = compose.VIEWS["phone"].target
    corners = np.array([(x, y), (x + 60, y), (x, y + 60)])
    moves = traffic.trajectories(
        {"ev_t": second, "ev_link": link, "ev_veh": vehicle, "ev_kind": kind},
        {"l_xy": np.c_[corners, np.roll(corners, -1, axis=0)], "l_fr": np.arange(3), "l_to": np.array([1, 2, 0])},
    )
    first, end, _, driving = compose.light_schedule(moves, compose.VIEWS["phone"].camera())
    expected = {5.5: 0, 6.5: 30, 7.25: 100, 7.75: 100, 8.25: 30, 8.75: 30, 9.5: 0, 12.0: 2}
    frame = {hour: round((hour * 3600 - compose.DAY_START_S) / compose.SECONDS_PER_FRAME) for hour in expected}
    assert {hour: driving[f] for hour, f in frame.items()} == expected
    assert {hour: ((first <= f) & (f < end)).sum() for hour, f in frame.items()} == expected


def test_the_census_table_of_another_run_is_refused(tmp_path):
    """An old census table would show the population of an old run under the name of the new one."""
    run = {"persons": 10, "households": 4}
    tables = {
        "region": {"l_id": np.arange(3), "facts": json.dumps(run)},
        "events": {"link_ids": np.arange(3)},
        "city": {"unused": np.arange(1)},
        "durations": {"facts": json.dumps({})},
        "census": {"facts": json.dumps({"synthetic_residents": 11, "synthetic_households": run["households"]})},
    }
    for name, arrays in tables.items():
        np.savez(tmp_path / f"{name}.npz", **arrays)
    manifest = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))["run"]["manifest"]
    with pytest.raises(ValueError, match="census.npz counts"):
        build.build_run_figures(str(ROOT), manifest, str(tmp_path), 58, str(tmp_path / "figures"))


def _car_table(cars):
    """Counts as ``extract/fleet.py`` writes them, from rows of (district, segment, drive type, series, age, class of the power)."""
    place, car = Counter(row[:3] for row in cars), Counter(row[1:] for row in cars)
    facts = {"cars": len(cars), "power_limits_kw": [50, 75, 100, 125, 150, 200]}
    return {
        "facts": json.dumps(facts),
        "place_key": np.array(list(place)), "place_n": np.array(list(place.values())),
        "car_key": np.array(list(car)), "car_n": np.array(list(car.values())),
    }


def test_the_first_two_shares_of_a_car_refer_to_its_district_and_the_others_to_the_region():
    """The README says so. A bar over the wrong cars would still look right."""
    examples = [(e.district, e.segment, e.drive, e.series, e.age, str(e.power)) for e in fleet_figure.EXAMPLES]
    district, segment, drive, series, age, power = examples[0]
    others = [
        (district, "suv", "diesel", "BMW X1", age, power),  # half of the district has another segment
        ("03102", segment, "diesel", "VW GOLF", age, power),  # another drive type, but not in the district
        ("03102", segment, drive, "OPEL ASTRA", age, power),  # another series, age and power in the rest of the region
        ("03102", segment, drive, series, "under_5", power),
        ("03102", segment, drive, series, age, "3"),
    ]
    _, numbers = fleet_figure.household_cars(_car_table(examples + others))
    shares = {name: value[1] for name, value in numbers["examples"][0].items() if name != "district"}
    expected = {"segment": 1 / 2, "drive_type": 1, "model_series": 3 / 4, "age": 2 / 3, "rated_power": 1 / 2}
    assert shares == pytest.approx(expected, abs=1e-4)
    with pytest.raises(ValueError, match="no car with"):  # an example that a later fleet no longer contains
        fleet_figure.household_cars(_car_table(examples[1:]))


def test_routing_cars_of_persons_without_a_car_are_no_household_cars(tmp_path):
    """The vehicle stage gives them the median of every number, ``household_id`` included, and empty names."""
    path = tmp_path / "vehicles.csv"
    head = "household_id;type_id;mode;segment;powertrain;model;age_band;engine_power_kw;kreis_ags5;gemeinde\n"
    own = "7;pc_petrol;car;suv;petrol;VW TIGUAN;under_5;110;03101;BRAUNSCHWEIG, STADT\n"
    path.write_text(head + own + "7;default_car;car;;;;;110;;\n" + "7;default_car_passenger;car_passenger;;;;;;;\n")
    cars = household_cars(path)
    assert cars[["type_id", "kreis_ags5", "power_class"]].values.tolist() == [["pc_petrol", "03101", 3]]
    path.write_text(head + own.replace(";petrol;", ";;"))
    with pytest.raises(ValueError, match="without a value: {'powertrain': 1}"):
        household_cars(path)


def test_cars_of_a_forest_do_not_count_for_the_town_of_the_same_name():
    """Three towns of the district of Helmstedt share their name with an area that belongs to no municipality."""
    square = [box(i, 0, i + 1, 1) for i in range(3)]
    places = gpd.GeoDataFrame(
        {"AGS": ["03154028", "03154502", "03154019"], "GEN": ["Helmstedt", "Helmstedt", "Schöningen"],
         "BEZ": ["Stadt", "Gemeindefreies Gebiet", "Stadt"]},
        geometry=square,
    )
    cars = pd.DataFrame({
        "kreis_ags5": "03154",
        "gemeinde": 3 * ["HELMSTEDT, STADT"] + 2 * ["HELMSTEDT, GEMFR. GEBIET"] + ["SCHÖNINGEN, STADT"],
        "powertrain": ["bev", "petrol", "diesel", "bev", "bev", "petrol"],
    })
    joined = per_municipality(cars, places).set_index("AGS")
    assert joined[["cars", "bev"]].to_dict("index") == {"03154028": {"cars": 3, "bev": 1}, "03154019": {"cars": 1, "bev": 0}}
    with pytest.raises(ValueError, match="only one of both files"):
        per_municipality(cars[cars.gemeinde != "SCHÖNINGEN, STADT"], places)


def test_figures_work_as_locked_images():
    """GitHub shows an SVG without scripts, fonts, linked files and raster images, and a phone gets a layout of its own."""
    figures = sorted(ASSETS.glob("*.svg"))
    assert figures
    problems = []
    for path in figures:
        text = path.read_text(encoding="utf-8")
        tags = {element.tag.split("}")[-1] for element in ElementTree.fromstring(text).iter()}
        checks = {
            "script, raster image or live text": not tags & {"script", "image", "foreignObject", "text"},
            "link to something outside the file": not re.search(r"@import|@font-face|href=\"(?!#)|url\((?!#)", text),
            "no description for screen readers": {"title", "desc"} <= tags,
            "no still picture for reduced motion": "prefers-reduced-motion" in text,
            "no phone layout": path.stem.endswith("-phone") or path.with_name(f"{path.stem}-phone.svg").exists(),
        }
        problems += [(path.name, problem) for problem, passed in checks.items() if not passed]
    assert problems == []


def test_registry_figures_can_be_drawn_for_every_valid_stage_record(tmp_path):
    build.build_registry_figures(str(ROOT), str(tmp_path))
    drawn = json.loads((tmp_path / build.FACTS_FILE).read_text(encoding="utf-8"))["registry"]
    graph = dag.load_snapshot(str(ROOT), "production")
    # documentation check D8 compares this value with the graph and the records of its own context
    assert drawn["graph"] == dag.fingerprint(graph, registries.load_stages(str(ROOT)))
    origins = drawn["origins"]
    assert drawn["pipeline"]["stages"] == len(graph["nodes"])
    assert origins["new"] + origins["replaced_or_extended"] + origins["used_as_it_is"] == len(graph["nodes"])
    # a layer or an origin that the registry allows but no figure knows would stop the drawing one day
    layers = [layer for _, _, members in registry_figures.FAMILIES for layer in members]
    assert sorted(layers) == sorted(schema.MODEL_AREAS)
    types = [kind for _, members, _ in registry_figures.ORIGINS for kind in members]
    assert sorted(types) == sorted(set(schema.LINEAGE_TYPES) - {"retired"})


def test_stage_durations_survive_midnight_silent_days_and_a_restart():
    """Pipeline lines carry no date: a stage of 34 hours once counted as 10."""
    log = [
        "19:38:45 | INFO | Executing stage popsim.stage__0a1b2c ...",
        "20:08:45 | INFO | Finished running popsim.stage__0a1b2c.",
        "20:09:00 | INFO | Executing stage network.stage__77 ...",  # stopped and started again
        "23:59:30 | INFO | Executing stage network.stage__77 ...",
        "00:01:00 | INFO | Finished running network.stage__77.",
        "00:02:00 | INFO | Executing stage matsim.simulation.run__ff ...",
        "2026-12-06T18:00:00,101  INFO Controler: iteration 20",
        "2026-12-07T08:00:00,101  INFO Controler: iteration 57",
        "10:02:00 | INFO | Finished running matsim.simulation.run__ff.",
    ]
    assert durations(log, datetime.datetime(2026, 12, 5, 19, 38, 45)) == {
        "popsim.stage": 1800,
        "network.stage": 90,
        "matsim.simulation.run": 34 * 3600,
    }
