"""CLI entry point: popsim_mid control-fit validation against census marginals.

Compares the synthesized popsim_mid population (expanded synthetic households/persons)
against the census marginals that PopulationSim was fitted to, using the same
evaluate / summarize / assess / family_scores machinery as the baseline population
validation.

Usage (PowerShell, conda env eqasim):
    $env:PYTHONUTF8=1; python -m braunschweig.analysis.popsim_validation.run_popsim_control_validation `
        --run-output-dir eqasim-data/output_popsim_25pct `
        --label popsim_25pct --sampling-rate 0.25

The targets follow the production values of configs/base_bs.yml by default, including the control
definitions of #927 (ADR-0309); a run made with other values needs the matching options
(analysis_suite passes the run's own values). A run of another year, such as the 2025 model, stops
unless the three paths lead to the released targets of its year (configs/releases). A run made before these definitions became the
default needs --building-type-target-basis households (or dwellings), --no-vocational-from-15 and
--lone-parent-further-adult-share 0. A run from before 2027-01-01 (ADR-0312) and the 2025 model need
--no-private-households-only.

Output files (in --analysis-out or <source>/analysis/popsim_validation/):
    controls_long.csv       -- per-(control, geo, category) deviations
    controls_summary.csv    -- per-(control, category) summary statistics
    control_coverage.csv    -- per control with a target: measured or not, and the reason if not
    quality_summary.csv     -- per-control fit measures + grade
    quality_by_family.csv   -- headline roll-up by family (backbone/hh/reference)
    cell_yardstick.csv      -- mean age / household size per 100 m cell vs published census, and
                               the distance to the household-size targets (full population only)
    summary.md              -- human-readable markdown report
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd

from braunschweig.analysis import spatial
from braunschweig.analysis.population_validation import (
    control_validation as CV,
    quality_assessment as QA,
    population_source as PS,
)
from braunschweig.analysis.popsim_validation import cell_yardstick as CY
from braunschweig.analysis.popsim_validation import controls as C
from braunschweig.data.census.release import bundle_id, digest
from braunschweig.popsim.control_spec import FAMILY_CONTROLS_MODES
from braunschweig.popsim.tenure_targets import DEFAULT_MIN_HOUSEHOLDS_OUTSIDE

LOGGER = logging.getLogger("braunschweig.analysis.popsim_validation")
REPO_ROOT = spatial.REPO_ROOT
DATA_PATH = str(REPO_ROOT / "eqasim-data" / "data")
CENSUS_YEAR = "2022"
#: One record per year other than the census, with the digests of its released tables.
RELEASES = REPO_ROOT / "configs" / "releases"


def _sampling_rate(text: str) -> float:
    """Parse ``--sampling-rate``: a number above 0 and at most 1."""
    try:
        rate = float(text)
    except ValueError:
        rate = float("nan")
    if not 0.0 < rate <= 1.0:
        raise argparse.ArgumentTypeError(f"must be a number above 0 and at most 1, got {text!r}")
    return rate


def _parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-output-dir", default=None)
    ap.add_argument("--sim-cache", default=None)
    ap.add_argument("--prefix", default=None)
    ap.add_argument("--analysis-out", default=None)
    ap.add_argument("--label", default=None)
    ap.add_argument("--cells-100m", type=Path, default=Path(DATA_PATH) / C._PARQUET_SUBPATH)
    ap.add_argument("--cells-1km", type=Path, default=Path(DATA_PATH) / C.PARQUET_1KM_SUBPATH)
    ap.add_argument("--kreis-controls-dir", type=Path)
    ap.add_argument(
        "--building-type-target-basis", choices=C.BUILDING_TYPE_TARGET_BASES,
        default="surroundings",
        help="basis of the building_type target (default 'surroundings', as in production, ADR-0309); "
             "pass 'households' for a run with braunschweig.population.popsim.building_type_control "
             "'own_dwelling', or 'dwellings' if that run also had ...building_type_targets_to_households off")
    ap.add_argument(
        "--vocational-from-15", action=argparse.BooleanOptionalAction, default=True,
        help="count the vocational degrees of persons from 15 only (default on, as in production); pass "
             "--no-vocational-from-15 for a run with braunschweig.population.popsim."
             "seed_resolve_vocational_degree off")
    ap.add_argument(
        "--lone-parent-further-adult-share", type=float, default=0.27,
        help="the run's braunschweig.population.popsim.lone_parent_further_adult_share (0 <= x < 1, default "
             "0.27, as in production); pass 0 for a run without it")
    ap.add_argument(
        "--tenure-owner-limited-to-dwellings", action=argparse.BooleanOptionalAction,
        default=False,
        help="validate the tenure target with the owner households limited to the dwellings "
             "of the cell; pass it for a run with braunschweig.population.popsim."
             "tenure_owner_limited_to_dwellings on (default off, as in production: the "
             "denoised cell file already carries the correction, ADR-0293)")
    ap.add_argument(
        "--tenure-min-households-outside", type=float,
        default=DEFAULT_MIN_HOUSEHOLDS_OUTSIDE,
        help="households outside any dwelling a cell needs before the owner limit changes it "
             "(the run's ...tenure_min_households_outside_dwellings); read only with "
             "--tenure-owner-limited-to-dwellings")
    ap.add_argument(
        "--family-controls", choices=FAMILY_CONTROLS_MODES, default="minor_child_1km",
        help="the run's braunschweig.population.popsim.family_controls (default "
             "'minor_child_1km', as in production); decides which family rows are scored as "
             "PopulationSim controls. Pass 'zensus_family5' for a run from before issue #659")
    ap.add_argument(
        "--private-households-only", action=argparse.BooleanOptionalAction, default=True,
        help="count the residents of private households only in the targets (default on, as in production, "
             "ADR-0312); pass --no-private-households-only for a run with braunschweig.population.popsim."
             "private_households_only off: a run from before 2027-01-01 or the 2025 model")
    ap.add_argument(
        "--sampling-rate", type=_sampling_rate, default=1.0,
        help="the run's sampling_rate, above 0 and at most 1 (default 1.0, the full population); "
             "below 1 the cell yardstick is not computed, because it compares the households of "
             "whole cells")
    ns = ap.parse_args(argv)
    if (ns.run_output_dir is None) == (ns.sim_cache is None):
        ap.error("pass exactly ONE of --run-output-dir / --sim-cache")
    return ns


def _annotate_target_basis(long: pd.DataFrame, basis: str) -> pd.DataFrame:
    """Add a ``target_basis`` column: the building_type basis on its rows, empty elsewhere."""
    if long.empty:
        return long
    long = long.copy()
    long["target_basis"] = ["" if c != "building_type" else basis for c in long["control"]]
    return long


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT)
        ).decode().strip()
    except Exception:
        return "unknown"


def _interpretation_markdown(quality: pd.DataFrame) -> str:
    if quality.empty:
        return "_No controls with a target were evaluated._"
    good = quality[quality["grade"].isin(["very good", "good"])].head(10)
    bad = (quality[quality["grade"].isin(["acceptable", "needs improvement"])]
           .sort_values("mean_abs_delta_pp", ascending=False))
    lines = ["### Where are we good", ""]
    for r in good.itertuples():
        lines.append(
            f"- **{r.control}** ({r.grade}, mean |delta| "
            f"{r.mean_abs_delta_pp:.2f} pp, SRMSE {r.srmse:.3f})"
        )
    lines += ["", "### What can be improved", ""]
    for r in bad.itertuples():
        lines.append(
            f"- **{r.control}** ({r.grade}, mean |delta| "
            f"{r.mean_abs_delta_pp:.2f} pp, SRMSE {r.srmse:.3f})"
        )
    lines += ["", "### Possible causes", ""]
    for r in bad.itertuples():
        if getattr(r, "cause_hint", ""):
            lines.append(f"- **{r.control}**: {r.cause_hint}")
    return "\n".join(lines)


def check_target_year(ns, prefix: str) -> None:
    """Refuse targets that are not the released ones of the year of the run. The census targets are the defaults.

    The files are held against the digests of the release record. A path proves nothing: the census files can be named in
    many ways, and a directory can mix two packages.
    """
    years = re.findall(r"(?:^|_)(20\d\d)(?=_|$)", prefix)
    if not years or years[-1] == CENSUS_YEAR:
        return
    year = years[-1]
    record = RELEASES / f"bs-{year}.json"
    if not record.is_file():
        raise ValueError(f"{prefix!r} is a run of {year}, but there is no release record of its targets ({record.name})")
    release = json.loads(record.read_bytes())
    tag, tags = bundle_id(release), re.findall(r"_([0-9a-f]{12})(?=_|$)", prefix)
    if tags and tags[-1] != tag:
        raise ValueError(f"{prefix!r} is a run of package {tags[-1]}, but the released targets of {year} are those of {tag}")
    counties = Path(ns.kreis_controls_dir) if ns.kreis_controls_dir else None
    given = {"private_100m.parquet": ns.cells_100m, "families_1km.parquet": ns.cells_1km}
    wrong = []
    for name, wanted in release["prepared_sha256"].items():
        path = given.get(name) or (counties / Path(name).name if counties else None)
        if path is None or not Path(path).is_file() or digest(Path(path)) != wanted:
            wrong.append(name)
    if ns.private_households_only:
        wrong.append("the rule for private households")
    if wrong:
        raise ValueError(f"{prefix!r} is a run of {year}, but its targets are not the released ones of that year. "
                         f"Pass --cells-100m, --cells-1km and --kreis-controls-dir of package {tag} and "
                         f"--no-private-households-only (missing or different: {', '.join(wrong)})")


def run(ns) -> dict:
    frames = PS.load_population(
        run_output_dir=ns.run_output_dir, sim_cache=ns.sim_cache, prefix=ns.prefix
    )
    check_target_year(ns, frames.prefix)
    # persons.csv lacks the attributes of several controls; the check table beside it holds them (issue #771).
    frames = PS.with_check_attributes(frames)
    source_path = Path(frames.source_path)
    out = (
        Path(ns.analysis_out)
        if ns.analysis_out
        else source_path / "analysis" / "popsim_validation"
    )
    out.mkdir(parents=True, exist_ok=True)
    label = ns.label or frames.prefix.rstrip("_")

    # Build geo mapping: household_id -> ars5 / commune_id.
    kreise = spatial.load_kreise(frames.homes.crs)
    homes_geo = spatial.assign_geographies(frames.homes, kreise=kreise)
    geo = homes_geo[["household_id", "ars5", "commune_id"]].drop_duplicates("household_id")

    basis = ns.building_type_target_basis
    LOGGER.info("building_type target basis: %s", basis)
    tenure_limited = bool(ns.tenure_owner_limited_to_dwellings)
    LOGGER.info("tenure target: owner households limited to dwellings: %s", tenure_limited)
    private_only = bool(ns.private_households_only)
    LOGGER.info("targets count residents of private households only: %s", private_only)
    inputs = C.ValidationInputs(DATA_PATH, ns.cells_100m, ns.cells_1km, ns.kreis_controls_dir,
                                private_households_only=private_only)
    registry = C.build_registry(
        inputs, building_type_target_basis=basis,
        tenure_owner_limited_to_dwellings=tenure_limited,
        tenure_min_households_outside=ns.tenure_min_households_outside,
        family_controls=ns.family_controls,
        vocational_from_15=ns.vocational_from_15,
        lone_parent_further_adult_share=ns.lone_parent_further_adult_share)
    # Recorded only when a run uses them, so the outputs of every other run stay as they were.
    definitions = {key: value for key, value in (
        ("vocational_from_15", ns.vocational_from_15),
        ("lone_parent_further_adult_share", ns.lone_parent_further_adult_share),
        ("private_households_only", private_only)) if value}
    try:
        long = _annotate_target_basis(CV.evaluate_all(registry, frames, geo, inputs), basis)
    finally:
        # The target loaders share one in-process copy of the national cells parquet
        # (controls._load_cells); release it so the rest of the analysis suite does not
        # carry it in memory.
        C.clear_cells_cache()
    summary = CV.summarize(long)
    quality = QA.assess(long)
    fam = QA.family_scores(quality)
    coverage = CV.control_coverage(registry, long, frames.persons)
    coverage_json = CV.coverage_report(coverage, len(frames.persons))
    CV.log_coverage(coverage_json, "popsim_validation")

    coverage.to_csv(out / "control_coverage.csv", index=False)
    long.to_csv(out / "controls_long.csv", index=False)
    summary.to_csv(out / "controls_summary.csv", index=False)
    quality.to_csv(out / "quality_summary.csv", index=False)
    fam.to_csv(out / "quality_by_family.csv", index=False)

    report = {
        "label": label,
        "source_kind": frames.source_kind,
        "source_path": frames.source_path,
        "prefix": frames.prefix,
        "git_commit": _git_commit(),
        "building_type_target_basis": basis,
        "tenure_owner_limited_to_dwellings": tenure_limited,
        "tenure_min_households_outside": float(ns.tenure_min_households_outside),
        "family_controls": ns.family_controls,
        **definitions,
        "sampling_rate": ns.sampling_rate,
        "n_persons": int(len(frames.persons)),
        "n_households": int(len(frames.households)),
        "control_coverage": coverage_json,
        "family_scores": fam.to_dict(orient="records"),
        "quality": quality.to_dict(orient="records"),
    }
    (out / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    yardstick_section = CY.write_cell_yardstick(
        frames.persons, frames.homes, inputs.cells_100m, out,
        sampling_rate=ns.sampling_rate, private_households_only=private_only)

    md = [
        f"# Popsim control-fit validation - {label}", "",
        f"- Source: `{frames.source_path}` ({frames.source_kind})",
        f"- Git commit: `{report['git_commit']}`",
        f"- building_type target basis: {basis}",
        f"- tenure target: owner households limited to dwellings: {tenure_limited}",
        *(f"- {key}: {value}" for key, value in definitions.items()),
        f"- Persons: {report['n_persons']:,} | Households: {report['n_households']:,}", "",
        *CV.coverage_markdown(coverage, len(frames.persons)),
        "## Headline quality by family", "",
        fam.to_string(index=False) if not fam.empty else "_no targets_", "",
        "## Interpretation", "",
        _interpretation_markdown(quality), "",
        yardstick_section, "",
    ]
    (out / "summary.md").write_text("\n".join(md), encoding="utf-8")
    LOGGER.info("Wrote popsim control-fit validation to %s", out)
    return report


def main(argv=None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
    )
    run(_parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())
