"""Writes the figures of the README and the record of the numbers they show."""

from __future__ import annotations

import json
import logging
import os
from typing import Callable, Dict, Iterable, Tuple

import numpy as np
import yaml

from braunschweig.analysis.readme_showcase import cards, census_figure, day_figures, first_run, fleet_figure, hero, map_figures
from braunschweig.analysis.readme_showcase import registry_figures, share_figure, strips, svgkit as kit
from braunschweig.documentation import dag

logger = logging.getLogger("braunschweig")

FACTS_FILE = "facts.json"
TABLES = ("region", "events", "city", "durations")
Figure = Callable[[int], Tuple[str, dict]]  # width -> (svg, numbers shown in the figure)


def load_table(directory: str, name: str):
    path = os.path.join(directory, name + ".npz")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"{path} is missing. extract/{name}.py writes it; the README of this package shows the commands.")
    return np.load(path)


def write(output: str, name: str, content: str) -> None:
    path = os.path.join(output, name)
    os.makedirs(output, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    logger.info("[readme_showcase] wrote %s (%.0f KB)", path, len(content.encode()) / 1024)


def write_figures(figures: Dict[str, Figure], output: str) -> Dict[str, dict]:
    """Write every figure for a wide column and for a phone; returns the numbers per figure."""
    numbers = {}
    for name, draw in figures.items():
        svg, numbers[name] = draw(kit.WIDE)
        write(output, f"{name}.svg", svg)
        write(output, f"{name}-phone.svg", draw(kit.PHONE)[0])
    return numbers


def update_facts(output: str, section: str, content: dict) -> None:
    """Replace one section of facts.json and keep the others."""
    path, facts = os.path.join(output, FACTS_FILE), {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as handle:
            facts = json.load(handle)
    facts[section] = content
    write(output, FACTS_FILE, json.dumps(dict(sorted(facts.items())), indent=1, ensure_ascii=False) + "\n")


def build_registry_figures(root: str, output: str) -> None:
    """The figures that only need the committed registries and records, and the overview cards."""
    registry = registry_figures.load_registry(root)
    start = first_run.facts(root, len(registry["nodes"]))
    numbers = write_figures(
        {
            "pipeline": lambda width: registry_figures.pipeline(registry, width),
            "origins": lambda width: registry_figures.origins(registry, width),
            "first-run": lambda width: first_run.first_run(start, width),
        },
        output,
    )
    for name in cards.CARDS:
        write(output, f"card-{name}.svg", cards.card(name, kit.WIDE))
        write(output, f"card-{name}-phone.svg", cards.card(name, kit.PHONE))
    update_facts(output, "registry", {**numbers, "graph": dag.fingerprint(registry, registry["stages"].values())})


def update_run_facts(root: str, manifest: str, output: str, section: str, tables: Iterable, numbers: Dict[str, dict]) -> None:
    """Record the numbers of the figures together with the run and the files they come from."""
    with open(os.path.join(root, manifest), encoding="utf-8") as handle:
        run = yaml.safe_load(handle)
    sources = sorted({tuple(source) for table in tables for source in json.loads(str(table["sources"]))})
    content = {
        "id": run["id"],
        "manifest": manifest,
        "commit": run["repository"]["commit"],
        "sampling_rate": run["sampling"]["rate"],
        "sources": [{"file": name, "bytes": size} for name, size in sources],
        "figures": numbers,
    }
    update_facts(output, section, content)


def build_fleet_figures(root: str, manifest: str, tables: str, output: str) -> None:
    """The figures of the household cars. Their run can be a draw of the fleet alone, so it has a manifest of its own."""
    fleet, places = load_table(tables, "fleet"), load_table(tables, "places")
    numbers = write_figures(
        {
            "household-cars": lambda width: fleet_figure.household_cars(fleet, width),
            "electric-share": lambda width: share_figure.electric_share(places, fleet, root, width),
            "electric-cars": lambda width: map_figures.electric_cars(fleet, width),
        },
        output,
    )
    update_run_facts(root, manifest, output, "fleet", [fleet, places], numbers)


def build_population_figure(root: str, manifest: str, tables: str, output: str) -> None:
    """The maps from the census to the population of 2025. Their run ends at the home, so it has a manifest of its own."""
    loaded = [load_table(tables, name) for name in ("census", "annual", "estimate")]
    maps = census_figure.joined(*loaded)
    numbers = write_figures({"census": lambda width: census_figure.population_basis(maps, width)}, output)
    update_run_facts(root, manifest, output, "population", loaded, numbers)


def build_run_figures(root: str, manifest: str, tables: str, iterations: int, output: str) -> None:
    """The figures drawn from the tables of one finished run; ``manifest`` is the path of its run manifest."""
    loaded = [load_table(tables, name) for name in TABLES]
    region, events, _, durations = loaded
    if not np.array_equal(events["link_ids"], region["l_id"]):
        raise ValueError("events.npz and region.npz list different links; both must come from the same run")
    facts, stage_seconds = (json.loads(str(table["facts"])) for table in (region, durations))
    numbers = write_figures(
        {
            "hero": lambda width: hero.hero(region, events, width),
            "numbers": lambda width: strips.numbers(facts, width),
            "activities": lambda width: day_figures.activities(region, facts, width),
            "departures": lambda width: day_figures.departures(region, facts, width),
            "commuters": lambda width: map_figures.commuters(region, facts, width),
            "terminal": lambda width: strips.terminal(stage_seconds, iterations, width),
        },
        output,
    )
    update_run_facts(root, manifest, output, "run", loaded, numbers)
