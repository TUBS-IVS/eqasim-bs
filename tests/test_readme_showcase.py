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
from shapely.geometry import Polygon, box

from braunschweig.analysis.readme_showcase import build, census_figure, day_figures, first_run, fleet_figure, neural_net
from braunschweig.analysis.readme_showcase import registry_figures, relief, share_figure
from braunschweig.analysis.readme_showcase import svgkit as kit
from braunschweig.analysis.readme_showcase.extract import estimate, places as places_table
from braunschweig.analysis.readme_showcase.extract.durations import durations
from braunschweig.analysis.readme_showcase.extract.fleet import household_cars, per_municipality
from braunschweig.analysis.readme_showcase.extract.region import BINS, PURPOSES, STEP_S, trips_inside
from braunschweig.analysis.readme_showcase.film import compose, traffic
from braunschweig.data.kba import fleet_tables
from braunschweig.documentation import dag, registries, schema
from braunschweig.synthesis.vehicles.cars.household import gemeinde_grid_mean

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets" / "readme"
PAGES = ("README.md", "docs/HOW_IT_WORKS.md")  # the pages that show the figures


def _clock(minute_of_day: int) -> str:
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def test_the_readme_states_the_numbers_of_its_pictures():
    """A new reference run redraws the pictures; this lists every sentence that still tells the numbers of the old one."""
    facts = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))
    text = " ".join(" ".join((ROOT / page).read_text(encoding="utf-8").split()) for page in PAGES)
    run, fleet, population = facts["run"], facts["fleet"], facts["population"]
    shown, cars, maps = run["figures"], fleet["figures"]["electric-cars"], population["figures"]["census"]
    totals, day, commuters = (shown[name] for name in ("numbers", "activities", "commuters"))
    published, harmonized = (maps[f"share_of_{kind}_cells_with_consistent_household_sizes"] for kind in ("published", "harmonized"))
    later, synthetic = maps["residents_at_the_end_of_2025"], maps["synthetic_residents"]
    peak = {
        purpose: _clock(shown["departures"][f"peak_{purpose}_minute_of_day"])
        for purpose in ("work", "education", "escort", "shop", "leisure", "home")
    }
    away, away_at = f"{day['peak_away_from_home']:,} residents", _clock(day["peak_away_minute_of_day"])
    origin, destination, largest_flow = commuters["largest_flows"][0]
    share = cars["battery_electric_share_by_district"]
    first, last = max(share, key=share.get), min(share, key=share.get)
    steps = fleet["figures"]["electric-share"]
    in_district, in_municipality = steps["registered_share_of_the_district"], steps["registered_share_of_the_municipality"]
    low, high = steps["factors_of_its_cells"]
    simulation_minutes = round(shown["terminal"]["seconds_per_stage"]["matsim.simulation.run"] / 60)
    start = facts["registry"]["first-run"]
    inputs = start["inputs"]
    to_obtain = sum(inputs.values()) - inputs["provided"]
    expected = [
        f"[`{run['id']}`]({run['manifest']}), for the maps from the census to 2025 [`{population['id']}`]({population['manifest']})"
        f" and for the household cars [`{fleet['id']}`]({fleet['manifest']})",
        f"The results refer to the [reference run]({run['manifest']}) of all {totals['residents'] / 1e6:.2f} million residents.",
        f"{totals['residents']:,} residents, {totals['households']:,} households, {totals['household cars']:,} household cars"
        f" and {totals['trips on one weekday']:,} trips",
        f"In the published census, {100 * published:.0f} % of the cells of the region are consistent, after the preparation with"
        f" cleancensus {100 * harmonized:.0f} %.",
        "the household sizes do not add up to the published number of households in"
        f" {100 * (1 - published):.0f} % of the cells of the region",
        f"has learned from {maps['buildings_the_network_was_trained_on'] / 1e6:.1f} million buildings how many residents",
        f"The third map shows {later:,} residents at the end of 2025",
        f"columns show the {synthetic:,} residents of the synthetic population",
        f"the {maps['cells_that_gain']} cells of the section that gain {census_figure.NEW} or more residents until the end of"
        f" 2025, in total {maps['residents_gained']:,}.",
        f"{maps['of_them_in_private_households']:,} of {later:,} residents live in private households",
        f"The synthetic population has {synthetic:,} residents at the end of 2025.",
        f"The maximum of {away} away from home is reached at {away_at}.",
        f"The maximum in Figure 5 is reached at {away_at}, when {away}, i.e."
        f" {100 * day['peak_away_from_home'] / day['residents']:.0f} % of the population, are away from home.",
        f"the trips to work peak at {peak['work']}.",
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
        f"Among all household cars, {100 * cars['battery_electric_share']:.1f} % are battery-electric",
        f"Among the household cars, {100 * cars['battery_electric_share']:.1f} % are battery-electric. Their share is highest"
        f" in {first} with {100 * share[first]:.1f} % and lowest in {last} with {100 * share[last]:.1f} %.",
        f"In the district of {steps['district']}, {100 * in_district:.1f} % of the registered private cars are battery-electric.",
        f"In {steps['example']}, {100 * in_municipality:.1f} % of the registered private cars are battery-electric. The ratio of"
        f" both shares, {in_municipality / in_district:.1f}, is the factor of the municipality.",
        f"a second factor, which ranges from {low:.1f} to {high:.1f} in {steps['example']}.",
        f"In the model, {100 * steps['share_of_the_household_cars']:.1f} % of the household cars in {steps['example']} are"
        " battery-electric.",
        f"For {steps['example']}, the maps show {100 * in_district:.1f} % in its district, {100 * in_municipality:.1f} % in the"
        f" municipality, factors from {low:.1f} to {high:.1f} in its cells and"
        f" {100 * steps['share_of_the_household_cars']:.1f} % of the household cars.",
        f"the installation with {start['packages']} packages in fixed versions",
        f"the first persons on it, {start['small_example_persons']:,} in {start['small_example_minutes']} min.",
        f"{inputs['download']} open downloads, {inputs['apply']} application, {inputs['on_request']} requests,"
        f" {inputs['generate']} own builds and {inputs['provided']} data sets of the repository",
        f"The example generates {start['small_example_persons']:,} persons in 5,679 households with"
        f" {start['small_example_trips']:,} trips.",
        f"| **Run time** | {start['small_example_minutes']} min | {start['simulation_hours']} h for the simulation alone |",
        f"Including the year 2025, the whole model reads {sum(inputs.values())} data sets. Of these, {inputs['provided']} are part of the repository, and"
        f" the other {to_obtain} are obtained in four ways",
        *(f"| {way} | {inputs[route]} |" for way, route in (
            ("Download", "download"), ("Application", "apply"), ("Request", "on_request"), ("Own build", "generate"))),
        f"The simulation with {shown['terminal']['iterations']} iterations took {simulation_minutes // 60} h"
        f" {simulation_minutes % 60:02d} min.",
    ]
    assert [sentence for sentence in expected if sentence not in text] == []


def test_figures_are_numbered_in_order_and_no_picture_is_left_over():
    pages = [(ROOT / page).read_text(encoding="utf-8") for page in PAGES]
    for page in pages:
        captions = [int(number) for number in re.findall(r"<b>Figure (\d+)\.</b>", page)]
        assert captions == list(range(1, len(captions) + 1))
    assert [path.name for path in sorted(ASSETS.glob("*.svg")) if not any(f"/{path.name}" in page for page in pages)] == []


def _tables(private: int = 30_000):
    """Small tables as ``extract/`` writes them: a town in the section of the maps and a cell far away."""
    random, side = np.random.default_rng(1), census_figure.CELLS
    east, north = np.divmod(random.choice(side * side, 400, replace=False), side)
    cell = np.r_[(census_figure.WEST + east) * 100000 + census_figure.SOUTH + north, 1]
    residents = np.r_[random.integers(20, 200, 400), 50].astype(float)
    added = np.zeros(401)
    added[[0, 1, 2, 400]] = census_figure.NEW, census_figure.NEW - 1, 80, 300
    facts = {
        "cells_with_published_households": 400,
        "cells_whose_published_sizes_add_up": 100,
        "cells_whose_harmonized_sizes_add_up": 400,
    }
    about = {"layers": [6, 9, 4, 1], "trained_on_buildings": 31_700_000}
    first, second = np.c_[np.arange(9) % 6, np.arange(9)], np.c_[np.arange(12) % 9, np.repeat(np.arange(4), 3)]
    census = {"cell": cell[1:], "residents": residents[1:], "published_adds_up": np.ones(400), "facts": json.dumps(facts)}
    runs = {"cell": cell, "before": residents, "after": residents + added, "facts": json.dumps({"residents_2025": 30_000})}
    later = {"cell": cell, "residents": residents + added, "first": first, "second": second,
             "facts": json.dumps({"residents": 31_000, "private_residents": private, "network": about})}
    return census, runs, later


@pytest.mark.parametrize("width", [kit.WIDE, kit.PHONE])
def test_the_map_of_2025_marks_the_cells_of_the_section_that_gain_many_residents(width):
    census, runs, later = _tables()
    maps = census_figure.joined(census, runs, later)
    svg, numbers = census_figure.population_basis(maps, width)
    of_the_census = maps["cell"] == runs["cell"][0]  # the census does not know the first cell, so all its residents are new
    assert maps["census_residents"][of_the_census] == 0 and maps["published_adds_up"][of_the_census] == -1
    gained = runs["after"][0] + 80
    assert (numbers["cells_that_gain"], numbers["residents_gained"]) == (2, gained)
    assert svg.count('fill="url(#shaft)"') == 2
    assert (numbers["residents_at_the_end_of_2025"], numbers["synthetic_residents"]) == (31_000, 30_000)


def test_a_synthetic_population_of_another_estimate_is_refused():
    """The maps would show the residents of one grid and the households of another one."""
    with pytest.raises(ValueError, match="must come from the same estimate"):
        census_figure.joined(*_tables(private=29_900))


def test_the_lines_of_the_network_are_its_strongest_connections():
    weights = np.array([[0.1, -3.0], [-2.0, 0.5], [1.0, 1.0]])  # three neurons that feed two others
    assert estimate.strongest(weights, 1).tolist() == [[1, 0], [0, 1]]
    assert estimate.strongest(weights, 2).tolist() == [[1, 0], [2, 0], [0, 1], [2, 1]]


def test_every_neuron_has_a_seat_of_its_own_in_its_layer():
    place = neural_net.Place(500.0, (300.0, 200.0, 100.0, 50.0), (60.0, 90.0, 40.0), 0.3, (0.0, 0.0))
    for seats, size, y, radius in zip(neural_net.layers(_tables()[2], place), (6, 9, 4), place.heights, place.radii):
        assert len(np.unique(seats.round(6), axis=0)) == len(seats) == size
        assert (np.hypot((seats[:, 0] - place.centre) / radius, (seats[:, 1] - y) / radius / place.tilt) < 1).all()


def test_the_first_run_names_the_times_of_the_reference_run():
    """The figure is drawn by another command than the figures of the run, so a new run once would have left it on the old numbers."""
    facts = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))
    shown, run = facts["registry"]["first-run"], facts["run"]["figures"]
    seconds = run["terminal"]["seconds_per_stage"]["matsim.simulation.run"]
    of_the_run = {
        "simulation_hours": round(seconds / 3600),
        "iterations": run["terminal"]["iterations"],
        "residents": run["numbers"]["residents"],
        "trips": run["numbers"]["trips on one weekday"],
    }
    assert {name: shown[name] for name in of_the_run} == of_the_run, "run: python -m braunschweig.analysis.readme_showcase registry"


def test_the_first_run_shows_every_way_to_obtain_an_input_and_ends_before_the_loop_begins_again():
    numbers = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))["registry"]["first-run"]
    numbers = {**numbers, "inputs": {route: 400 + k for k, (route, _, _) in enumerate(first_run.ROUTES)}}
    for width in (kit.WIDE, kit.PHONE):
        svg, shown = first_run.first_run(numbers, width)
        assert shown == numbers and ElementTree.fromstring(svg) is not None
        loop = float(re.search(r"\.grow\{animation:grow ([\d.]+)s", svg)[1])
        for name in ("fall", "grow"):  # a part with a delay must have left when the next loop draws the empty plate
            states = re.search(rf"@keyframes {name}\{{(.*?)\}}\}}", svg)[1]
            gone = [float(share) for share in re.findall(r"([\d.]+)%\{", states)][-2]
            latest = max(float(delay) for delay in re.findall(rf'class="{name}" style="animation-delay:([\d.]+)s"', svg))
            assert gone / 100 * loop + latest <= loop, name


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


def test_the_registered_shares_of_the_example_are_those_of_the_committed_tables():
    """The figure is drawn from tables that the model reads. A new edition of them has to redraw it."""
    shown = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))["fleet"]["figures"]["electric-share"]
    data = str(ROOT / "eqasim-data" / "data")
    district = fleet_tables.load_kreis_fuel(data, household=True, holder="private").set_index("kreis_ags5").bev_share
    listed = fleet_tables.load_gemeinde_private_bev(data)
    private = listed[(listed.kreis_ags5 == share_figure.EXAMPLE[:5]) & (listed.gemeinde == shown["example"].upper())]
    assert shown["registered_share_of_the_district"] == round(float(district[share_figure.EXAMPLE[:5]]), 4)
    assert shown["registered_share_of_the_municipality"] == round(float(private.private_bev_share.item()), 4)


def test_the_factor_of_a_cell_in_the_figure_is_the_one_of_the_model():
    """The model divides the share of a cell by the mean of the homes and not by the mean of the cells."""
    east, north = 1000 * share_figure.WEST, 1000 * share_figure.SOUTH
    # row of the area, corner of the cell, households
    homes = [[1, east, north, 300], [1, east + 5000, north, 100], [0, east + 5000, north, 900]]
    table = {
        "facts": json.dumps({"places": [{"ags": "03101000"}, {"ags": share_figure.EXAMPLE}]}),
        "households": np.array(homes),
    }
    south = share_figure.SIDE - share_figure.CELL
    share = np.repeat([0.04, 0.08], [300, 100])
    cars = pd.DataFrame({"household_id": range(400), "commune_id": share_figure.EXAMPLE, "grid_ev_share": share})
    of_the_model = np.unique(share / gemeinde_grid_mean(cars).to_numpy())
    assert share_figure._factors(table, {f"0/{south}": 0.04, f"5/{south}": 0.08}) == pytest.approx(of_the_model)
    assert of_the_model == pytest.approx([0.8, 1.6])


def test_blocks_are_drawn_from_the_back_to_the_front_and_cover_their_areas():
    """A wall is drawn longer than it is high. It only looks right if everything in front of it is drawn later."""
    bay = Polygon([(0, 0), (4, 0), (4, 3), (3, 3), (3, 1), (1, 1), (1, 3), (0, 3)])  # open to the front
    areas = {"bay": bay, "inside": box(1, 1, 3, 3), "front": box(0, 3, 4, 4)}
    pieces = relief.pieces(areas, 10, 3, 4)
    for name, area in areas.items():
        drawn = [Polygon(np.r_[p.back, p.front[::-1]]).area for p in pieces if p.area == name]
        assert sum(drawn) == pytest.approx(area.area * 2 * 10 * 3), name
    assert all((np.diff(edge[:, 0]) >= 0).all() for p in pieces for edge in (p.back, p.front))
    for x in np.linspace(-39.7, 39.3, 80):
        depths = [p.middle(x) for p in pieces if p.back[0, 0] < x < p.back[-1, 0]]
        assert depths and depths == sorted(depths), x


def test_walls_are_long_enough_for_every_map_that_shares_their_shapes():
    """The household cars use the shapes of the registered cars, and their tallest block was once higher than its walls."""
    view, areas = share_figure.LAYOUTS[kit.WIDE], {"a": box(0, 0, share_figure.SIDE, share_figure.SIDE)}
    maps = [share_figure._Map(areas, {"a": (s, s)}, 1000, share_figure.MODEL, (0, 0.1), ()) for s in (0.02, 0.06)]
    drawn = [share_figure._content(view, maps, n) for n in (0, 1)]
    bottom = float(re.search(r'class="w" d="[^"]*V([\d.]+)H', drawn[0][0])[1])
    assert bottom - share_figure.SIDE * view.km[1] >= 0.06 * 1000  # below the front corner of the map
    assert drawn[1][0] == "" and 'href="#k0"' in drawn[1][2]


def test_simplified_municipalities_neither_overlap_nor_leave_gaps():
    """Each outline simplified on its own would tear the common border apart."""
    border = [(5000 + 300 * (i % 2), 1000 * i) for i in range(11)]
    west, east = Polygon([(0, 0), *border, (0, 10000)]), Polygon([(12000, 0), (12000, 10000), *border[::-1]])
    places = gpd.GeoDataFrame({"GEN": ["West", "East"]}, geometry=[west, east], crs=places_table.GRID_CRS)
    points, start, row = places_table.simplified(places)
    shapes = [Polygon(points[a:b]) for a, b in zip(start, start[1:])]
    assert sorted(row) == [0, 1] and len(points) < 14
    assert shapes[0].intersection(shapes[1]).area == pytest.approx(0) and sum(s.area for s in shapes) == pytest.approx(1.2e8)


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
