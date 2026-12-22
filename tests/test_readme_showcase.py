"""The pictures of the README: GitHub can show them, and the text around them states the numbers they show."""
from __future__ import annotations

import datetime
import json
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from urllib.parse import unquote

import pytest

from braunschweig.analysis.readme_showcase import build, registry_figures
from braunschweig.analysis.readme_showcase.extract.durations import durations
from braunschweig.documentation import schema

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets" / "readme"
PAGES = ("README.md", "braunschweig/analysis/readme_showcase/README.md")


def _clock(minute_of_day: int) -> str:
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def test_the_readme_states_the_numbers_of_its_pictures():
    """A new reference run redraws the pictures; this lists every sentence that still tells the numbers of the old one."""
    run = json.loads((ASSETS / build.FACTS_FILE).read_text(encoding="utf-8"))["run"]
    shown = run["figures"]
    totals, pulse, commuters, cars = (shown[name] for name in ("numbers", "pulse", "commuters", "electric-cars"))
    peak = {
        purpose: _clock(shown["departures"][f"peak_{purpose}_minute_of_day"])
        for purpose in ("work", "education", "escort", "shop", "leisure", "home")
    }
    away, away_at = f"{pulse['peak_away_from_home']:,}", _clock(pulse["peak_away_minute_of_day"])
    origin, destination, largest_flow = commuters["largest_flows"][0]
    share = cars["battery_electric_share_by_district"]
    first, last = max(share, key=share.get), min(share, key=share.get)
    simulation_minutes = round(shown["terminal"]["seconds_per_stage"]["matsim.simulation.run"] / 60)
    expected = [
        f"[`{run['id']}`]({run['manifest']})",
        f"{totals['residents'] / 1e6:.2f} million residents",
        f"{totals['residents']:,} residents, {totals['households']:,} households, {totals['household cars']:,} household cars"
        f" and {totals['trips on one weekday']:,} trips",
        f"At {away_at}, {100 * pulse['peak_away_from_home'] / pulse['residents']:.0f} % of the residents are away from home",
        f"{away} people away from home at {away_at}",
        f"the peak of the simulated day: {away} people",
        f"Trips to work peak at {peak['work']}, to learn at {peak['education']}, to bring someone at {peak['escort']}, to shop at"
        f" {peak['shop']}, for leisure at {peak['leisure']} and back home at {peak['home']}.",
        f"Trips to work peak at {peak['work']}, trips to learn at {peak['education']}, shopping at {peak['shop']} and leisure at"
        f" {peak['leisure']}.",
        f"{commuters['commuters_between_municipalities']:,} people work in another municipality",
        f"The largest flow is {origin} to {destination} with {largest_flow:,} people",
        f"the {commuters['flows_drawn']} largest flows between municipalities, {100 * commuters['share_of_commuters_drawn']:.0f} %"
        " of these commuters",
        f"{first} leads in electric cars",
        f"{cars['battery_electric_cars']:,} of {cars['household_cars']:,} household cars are battery-electric; {first} leads with"
        f" {100 * share[first]:.1f} %, {last} is last with {100 * share[last]:.1f} %",
        f"Simulating the day {shown['terminal']['iterations']} times takes {simulation_minutes // 60} h"
        f" {simulation_minutes % 60:02d} min",
    ]
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert [sentence for sentence in expected if sentence not in readme] == []


def _prose(path: Path) -> str:
    """Markdown without code, where brackets and hash signs are no links and headings."""
    text = re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)
    return re.sub(r"`[^`\n]*`", lambda code: code[0].strip("`").replace("[", "").replace("](", ""), text)


def _anchors(path: Path) -> set:
    """Heading ids as GitHub builds them."""
    found = set()
    for heading in re.findall(r"^#{1,6} (.+?)\s*$", _prose(path), flags=re.M):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug, number = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"), 0
        while f"{slug}-{number}" if number else slug in found:
            number += 1
            if f"{slug}-{number}" not in found:
                break
        found.add(f"{slug}-{number}" if number else slug)
    return found


@pytest.mark.parametrize("page", PAGES)
def test_every_link_and_picture_of_the_page_exists(page):
    text = _prose(ROOT / page)
    targets = [a or b for a, b in re.findall(r"\]\(([^)\s]+)\)|(?:href|src|srcset)=\"([^\"]+)\"", text)]
    broken = []
    for target in targets:
        if re.match(r"[a-z]+:", target):
            continue  # another website
        name, _, anchor = target.partition("#")
        file = (ROOT / page).parent / unquote(name) if name else ROOT / page
        if not file.exists() or anchor and anchor not in _anchors(file):
            broken.append(target)
    assert broken == []
    assert [image for image in re.findall(r"<img [^>]*>", text) if not re.search(r'alt="[^"]{15,}"', image)] == []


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
    graph = json.loads((ROOT / "docs/registry/dag/production.json").read_text(encoding="utf-8"))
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
