"""Command line of the README figures; the README of this package explains the steps."""

from __future__ import annotations

import argparse
import logging
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
ASSETS = os.path.join(ROOT, "docs", "assets", "readme")


def _film(arguments) -> None:
    from braunschweig.analysis.readme_showcase import build
    from braunschweig.analysis.readme_showcase.film import compose, encode, traffic

    region, events = build.load_table(arguments.tables, "region"), build.load_table(arguments.tables, "events")
    moves = traffic.trajectories(events, region)
    logging.getLogger("braunschweig").info(
        "[readme_showcase] %d link movements; %.1f %% have no later event in the box and end at an assumed speed",
        len(moves.t0),
        100 * moves.share_assumed,
    )
    facts = {"link_movements": len(moves.t0), "share_at_an_assumed_speed": round(moves.share_assumed, 3)}
    for name, view in compose.VIEWS.items():
        frames = os.path.join(arguments.frames, name)
        table = [os.path.join(arguments.tables, f"{part}.npz") for part in ("city", "region")]
        counts = compose.render(*table, moves, view, frames, workers=arguments.workers)
        files = encode.encode(frames, arguments.output, "city-day" if name == "wide" else f"city-day-{name}")
        facts[name] = {"files": files, "still": dict(zip([label for label, _ in compose.LABELS], counts[compose.STILL_FRAME]))}
    build.update_facts(arguments.output, "film", facts)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m braunschweig.analysis.readme_showcase", description=__doc__)
    parser.add_argument("--output", default=ASSETS, help="directory of the figures (default: docs/assets/readme)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("registry", help="first run, pipeline, origins and overview cards, from docs/registry and the run records")
    run = commands.add_parser("run", help="all figures of a simulation run, except for the population and the household cars")
    population = commands.add_parser("population", help="the maps from the census to the population of 2025, from a run up to the home")
    fleet = commands.add_parser("fleet", help="the household cars, from a simulation run or a draw of the fleet alone")
    for command in (run, population, fleet):
        command.add_argument("--manifest", required=True, help="run manifest, e.g. docs/runs/<run id>.yml")
    run.add_argument("--iterations", type=int, required=True, help="number of simulated iterations, iteration 0 included")
    film = commands.add_parser("film", help="the city film; needs several minutes and about 6 GB of memory")
    film.add_argument("--frames", required=True, help="directory for the rendered frames (about 2 GB)")
    film.add_argument("--workers", type=int, default=6)
    for command in (run, population, fleet, film):
        command.add_argument("--tables", required=True, help="directory of the .npz files written by extract/")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    from braunschweig.analysis.readme_showcase import build

    if arguments.command == "registry":
        build.build_registry_figures(ROOT, arguments.output)
    elif arguments.command == "run":
        build.build_run_figures(ROOT, arguments.manifest, arguments.tables, arguments.iterations, arguments.output)
    elif arguments.command == "population":
        build.build_population_figure(ROOT, arguments.manifest, arguments.tables, arguments.output)
    elif arguments.command == "fleet":
        build.build_fleet_figures(ROOT, arguments.manifest, arguments.tables, arguments.output)
    else:
        _film(arguments)


if __name__ == "__main__":
    main()
