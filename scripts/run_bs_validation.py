"""Drive the validation harness against any Braunschweig sampling rate.

Reuses the package ``scripts.validate_bs_10pct`` (originally hard-coded to
10 %) by patching its ``config`` module BEFORE the submodules
(``io``, ``metrics``, ``plots``, ``report``, ``diagnostics``,
``references``) are imported. The submodules read ``OUTPUT_DIR``,
``PREFIX``, ``SAMPLING_RATE``, and ``CACHE_DIR`` at first import — see
``scripts/validate_bs_10pct/config.py`` — so this driver only works
when called as a fresh Python process (no prior import of the
submodules).

Usage:
    python -m scripts.run_bs_validation --rate {1|10|25|100} [--layout {auto|canonical|legacy|2025}] [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Optional

import yaml

from braunschweig.analysis.synpp_cache import find_cached_stage

LOG = logging.getLogger("run_bs_validation")

# The canonical overlays own their output paths and prefixes. The 10 % rate
# has no overlay and keeps the original validation layout.
CANONICAL_RATES = (1, 25, 100)
# "auto" picks the canonical layout for CANONICAL_RATES and the legacy one otherwise;
# "legacy" reads a run of the legacy fixtures (configs/fixtures/config_local_braunschweig_*pct.yml,
# output_bs_<rate>pct); "canonical" requires an overlay rate.
# Legacy fixture per rate; the fixture YAML is the single owner of that run's directories and prefix.
LEGACY_FIXTURES = {
    1: "config_local_braunschweig.yml",
    10: "config_local_braunschweig_10pct.yml",
    25: "config_local_braunschweig_25pct.yml",
}
LAYOUTS = ("auto", "canonical", "legacy", "2025")
#: What a reader must know about the references of the report, per kind of run.
REPORT_NOTES = {
    "2025": "This run describes residents of private households on 31 December 2025. The population references of this "
            "report count all residents at the census date, so a deviation also holds the change of year and population.",
    "census": "This run describes residents of private households. The population references of this report count all "
              "residents, so the run has fewer persons, above all among the oldest (ADR-0312). The summary card and the "
              "regression guard judge its total against the residents of private households in its census cells. The tables "
              "and maps show the difference to all residents.",
    "unknown": "It is unknown whom this run counts, because its cache does not lead to the report of its PopulationSim stage. "
               "The population references of this report count all residents, a run since ADR-0312 only those of private "
               "households.",
}


def population_report(cache_dir: Path) -> Path:
    """Report of the PopulationSim stage that the output files of the run were computed from; LookupError without one.

    A cache can hold several variants of this stage (shared cache, changed settings), so the age of a report says nothing.
    The index of the cache names the stages that each stage was computed from, and the way leads back from the output.
    """
    output, reason = find_cached_stage(cache_dir, "synthesis.output")
    if output is None:
        raise LookupError(reason)
    index = json.loads((cache_dir / "pipeline.json").read_text(encoding="utf-8"))
    pending, behind = [output.stem], set()
    while pending:
        stage = pending.pop()
        if stage not in behind:
            behind.add(stage)
            pending.extend(index.get(stage, {}).get("dependencies", ()))
    reports = [cache_dir / f"{stage}.cache" / "census_filtered_report.json" for stage in sorted(behind)
               if stage.startswith("braunschweig.popsim.stage__")]
    if len(reports) != 1 or not reports[0].is_file():
        raise LookupError(f"{output.stem} leads to {[str(path) for path in reports]}, expected one existing report")
    return reports[0]


def population_basis(rate_pct: int, layout: str, cache_dir: Path) -> tuple[str, Optional[float]]:
    """(note, private residents) for ``config.REPORT_NOTE`` and ``config.PRIVATE_RESIDENTS``, read from the run itself.

    The folders keep their names over the years, so the settings of this checkout can differ from those of the run.
    The section private_households of the stage report says whom the run counts. A report without it is from before
    ADR-0312: that run counts all residents, like the references.
    """
    if layout == "2025":
        return REPORT_NOTES["2025"], None
    if layout == "legacy" or rate_pct not in CANONICAL_RATES:
        return "", None
    try:
        path = population_report(cache_dir)
    except (LookupError, OSError) as reason:
        LOG.warning("unknown whom the run counts: %s", reason)
        return REPORT_NOTES["unknown"], None
    section = json.loads(path.read_text(encoding="utf-8")).get("private_households") or {}
    if not section.get("enabled"):
        LOG.info("the run counts all residents (%s)", path)
        return "", None
    private_residents = float(section["report"]["private_residents"])
    LOG.info("the run counts private households only, reference of its total: %s residents (%s)", f"{private_residents:,.0f}", path)
    return REPORT_NOTES["census"], private_residents


def rate_layout(rate_pct: int, repo: Path, layout: str = "auto") -> tuple[Path, Path, str]:
    """Return (output dir, cache dir, file prefix) the run of ``rate_pct`` % writes."""
    if layout not in LAYOUTS:
        raise ValueError(f"unknown layout {layout!r}; expected one of {LAYOUTS}")
    if layout == "canonical" and rate_pct not in CANONICAL_RATES:
        raise ValueError(
            f"rate {rate_pct}% has no canonical overlay in configs/overlays/; "
            f"canonical rates are {CANONICAL_RATES}, use --layout legacy"
        )
    if layout == "2025":
        path = repo / "configs" / "overlays" / "bs_2025.yml"
    elif layout != "legacy" and rate_pct in CANONICAL_RATES:
        path = repo / "configs" / "overlays" / f"test_{rate_pct}pct.yml"
    else:
        fixture_name = LEGACY_FIXTURES.get(rate_pct)
        if fixture_name is None:
            raise ValueError(
                f"rate {rate_pct}% has no legacy fixture in configs/fixtures/; "
                f"legacy rates are {tuple(LEGACY_FIXTURES)}"
            )
        path = repo / "configs" / "fixtures" / fixture_name
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    if layout == "2025" and settings["config"]["sampling_rate"] != rate_pct / 100:
        raise ValueError("The 2025 overlay requires --rate 100")
    return (repo / settings["config"]["output_path"],
            repo / settings["working_directory"],
            settings["config"]["output_prefix"])


def _patch_config(rate_pct: int, layout: str = "auto") -> Path:
    # Import the config module first; submodules MUST NOT yet be imported.
    from scripts.validate_bs_10pct import config

    rate = rate_pct / 100.0
    out_dir, cache_dir, prefix = rate_layout(rate_pct, config.REPO, layout)

    if not out_dir.exists():
        raise FileNotFoundError(
            f"output directory for rate {rate_pct}% (layout {layout!r}) not found: {out_dir}; "
            f"if the run used the other directory layout, pass --layout canonical or --layout legacy"
        )

    config.SAMPLING_RATE = rate
    config.OUTPUT_DIR = out_dir
    config.CACHE_DIR = cache_dir
    config.PREFIX = prefix
    config.REPORT_NOTE, config.PRIVATE_RESIDENTS = population_basis(rate_pct, layout, cache_dir)
    return out_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Run BS validation for any rate")
    parser.add_argument("--rate", type=int, choices=[1, 10, 25, 100], required=True)
    parser.add_argument("--out", type=Path, default=None,
                        help="Output directory (default: <output>/validation)")
    parser.add_argument("--layout", choices=LAYOUTS, default="auto",
                        help="Use '2025' for the annual model, 'auto' (canonical overlay layout for "
                             "1/25/100 %%, legacy for 10 %%), 'canonical' or 'legacy' "
                             "(a run of configs/fixtures/config_local_braunschweig_*pct.yml)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")

    # Refuse if any of the harness submodules has already been imported in
    # this process (would have captured stale OUTPUT_DIR / PREFIX values).
    leaked = [
        name for name in (
            "scripts.validate_bs_10pct.io",
            "scripts.validate_bs_10pct.metrics",
            "scripts.validate_bs_10pct.plots",
            "scripts.validate_bs_10pct.report",
            "scripts.validate_bs_10pct.diagnostics",
            "scripts.validate_bs_10pct.references",
        ) if name in sys.modules
    ]
    if leaked:
        raise RuntimeError(
            "Run me as a fresh process; these modules were already imported "
            "and have captured the default 10 % paths: " + ", ".join(leaked)
        )

    out = _patch_config(args.rate, args.layout)
    LOG.info("Running validation for rate=%d%% (layout %s) on %s", args.rate, args.layout, out)

    # Now safe to import the submodules — they capture the patched config.
    from scripts.validate_bs_10pct import plots, report
    from scripts.validate_bs_10pct.config import OUTPUT_DIR

    out_dir = args.out or (OUTPUT_DIR / "validation")
    out_dir.mkdir(parents=True, exist_ok=True)
    LOG.info("Writing report to %s", out_dir)

    LOG.info("Rendering plots ...")
    plot_files = plots.render_all(out_dir)
    LOG.info("Rendered %d plots", len(plot_files))

    LOG.info("Building HTML ...")
    html_path = report.build_report(plot_files, out_dir)
    LOG.info("HTML written: %s", html_path)

    log.info("Writing JSON summary ...")
    json_path = report.write_json_summary(out_dir)
    log.info("JSON written: %s", json_path)

    print()
    print(f"  Open: {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
