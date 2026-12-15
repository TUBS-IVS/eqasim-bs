"""MiD 2023 validation as a runnable script.

Ports `braunschweig/analysis/validation_mid2023.ipynb` to a parametrised
CLI tool so any eqasim run output directory can be analysed without
opening Jupyter.

Usage (PowerShell, conda env `eqasim` activated):

    python -m braunschweig.analysis.run_mid_validation `
        --output-dir eqasim-data/output_bs_25pct_parking `
        --prefix braunschweig_25pct_parking_ `
        --analysis-out eqasim-data/output_bs_25pct_parking/analysis/mid_validation

The script
  1. reads the eqasim CSV / GPKG outputs of one run,
  2. spatially joins home points to the eight ZGB Kreise (VG250),
  3. computes commute distance bands per Kreis vs MiD P13,
  4. computes employment / driver-license rate vs MiD P9 / P17.1,
  5. computes education-trip distance per RegioStaR-7 + level vs MiD
     Tabelle 43 (the targets the education gravity slopes were calibrated to),
  6. writes a battery of PNGs + per-table CSVs + a `report.json` that
     mirrors the metric structure consumed by the dashboard.

All intermediate tables are also written so a downstream comparison
(e.g. parking-on vs no-parking) can join on them without re-reading the
GPKG inputs.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from braunschweig.analysis import noise_bands, spatial
from braunschweig.analysis.freight_filter import drop_freight_agents
from braunschweig.analysis.matsim_archive import EQASIM_TRIPS_FILE_NAMES, find_eqasim_trips_file
from braunschweig.analysis.pipeline_trips_file import (
    is_pre_portal_trips_path, pre_portal_commutes_work_layer, resolve_pipeline_trips_path,
    resolve_pre_portal_commutes_path)
from braunschweig.synthesis.portal_trips.config_keys import PRE_PORTAL_EDUCATION_LAYER
from braunschweig.calibration.circuity import LEGACY_DETOUR_FACTOR
from braunschweig.data.mid.school_distance import build_target_table

LOGGER = logging.getLogger("braunschweig.analysis.mid_validation")

# Re-exported from spatial so callers and tests can import them from here
# while the single source of truth lives in braunschweig.analysis.spatial.
REPO_ROOT = spatial.REPO_ROOT
ZGB8 = spatial.ZGB8

# MiD P13 distance bands (km).  Matches the keys in
# `eqasim-data/data/braunschweig/mid/mid2023_P13.csv`.
BANDS: list[tuple[float, float, str]] = [
    (0.0, 0.5, "d_0"),
    (0.5, 5.0, "d_0_5"),
    (5.0, 10.0, "d_5_10"),
    (10.0, 20.0, "d_10_20"),
    (20.0, 30.0, "d_20_30"),
    (30.0, 50.0, "d_30_50"),
    (50.0, 100.0, "d_50_100"),
    (100.0, np.inf, "d_100p"),
]

MID_DIR = REPO_ROOT / "eqasim-data" / "data" / "braunschweig" / "mid"

#: CRS of every coordinate the pipeline writes (metres). The vendored ``commutes.gpkg`` carries no CRS metadata, so
#: line lengths read from it are interpreted in this CRS (see ``_line_lengths_km``).
PIPELINE_CRS = "EPSG:25832"

# eqasim main mode -> MiD P12_1 category. Deliberately NOT the same mapping as
# braunschweig.analysis.dashboard.comparisons.MODE_LABEL (which the dashboard
# facade re-exports): only the four MiD P12_1 columns
# (auto / oeffentlich / fahrrad / zu_fuss) have a reference, so car_passenger is
# folded into "Car" here, whereas MODE_LABEL keeps it as its own label. Keep the
# four shared labels spelled identically to MODE_LABEL's, so the two comparisons
# report the same category names.
MODE_TO_MID: dict[str, str] = {
    "car": "Car",
    "car_passenger": "Car",
    "pt": "PT",
    "bicycle": "Bicycle",
    "walk": "Walk",
}

# Order in which the four comparable MiD P12_1 modes are reported.
MID_MODE_ORDER: list[str] = ["Car", "PT", "Bicycle", "Walk"]


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Args:
    output_dir: Path
    prefix: str
    analysis_out: Path
    label: str
    sim_cache: Path | None
    noise_bands: Path | None


def _parse_args(argv: list[str] | None) -> _Args:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--output-dir",
        required=True,
        help="eqasim run output directory containing *_persons.csv / *_homes.gpkg / ...",
    )
    ap.add_argument(
        "--prefix",
        required=False,
        default=None,
        help="Filename prefix shared by all CSV/GPKG files. "
        "Auto-detected from the directory name when omitted.",
    )
    ap.add_argument(
        "--analysis-out",
        required=False,
        default=None,
        help="Destination folder for figures + tables + report.json. "
        "Defaults to <output-dir>/analysis/mid_validation/.",
    )
    ap.add_argument(
        "--label",
        required=False,
        default=None,
        help="Human-readable label written into report.json. Defaults to the prefix.",
    )
    ap.add_argument(
        "--sim-cache",
        required=False,
        default=None,
        help="MATSim simulation output location: either a directory holding "
        "eqasim_trips.csv.gz (or the older plain .csv) directly (e.g. <output_path>/matsim_output written "
        "by matsim.output) or a synpp cache directory containing "
        "matsim.simulation.run__*.cache/simulation_output/. When given, the "
        "all-trip modal split is read from the MATSim simulation output (the "
        "eqasim pipeline trips.csv carries no mode). Omitted -> the "
        "modal-split block is skipped.",
    )
    ap.add_argument(
        "--noise-bands",
        required=False,
        default=None,
        help="Path to a Monte-Carlo sampling-noise-band CSV, as written by "
        "scripts/run_noise_bands.py (issue #126). When given, the tidy "
        "metric_id/group view of this report is annotated with "
        "band_q05/band_q95/within_noise_band and the honest-reporting note is "
        "printed. Omitted (default) -> output is byte-identical to a run "
        "without this flag.",
    )
    ns = ap.parse_args(argv)

    output_dir = Path(ns.output_dir).resolve()
    if not output_dir.is_dir():
        ap.error(f"--output-dir does not exist: {output_dir}")

    prefix = ns.prefix
    if prefix is None:
        # Pick any *_persons.csv and strip "persons.csv".
        candidates = list(output_dir.glob("*_persons.csv"))
        if not candidates:
            ap.error(
                f"No *_persons.csv in {output_dir}; pass --prefix explicitly."
            )
        prefix = candidates[0].name[: -len("persons.csv")]

    analysis_out = (
        Path(ns.analysis_out).resolve()
        if ns.analysis_out is not None
        else output_dir / "analysis" / "mid_validation"
    )
    analysis_out.mkdir(parents=True, exist_ok=True)

    sim_cache = Path(ns.sim_cache).resolve() if ns.sim_cache is not None else None
    if sim_cache is not None and not sim_cache.is_dir():
        ap.error(f"--sim-cache does not exist: {sim_cache}")

    noise_bands_path = Path(ns.noise_bands).resolve() if ns.noise_bands is not None else None
    if noise_bands_path is not None and not noise_bands_path.is_file():
        ap.error(f"--noise-bands file does not exist: {noise_bands_path}")

    return _Args(
        output_dir=output_dir,
        prefix=prefix,
        analysis_out=analysis_out,
        label=ns.label or prefix.rstrip("_"),
        sim_cache=sim_cache,
        noise_bands=noise_bands_path,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def band_share(distances_km: np.ndarray) -> dict[str, float]:
    """Percentage share of commute distances per MiD P13 band.

    Returns a dict mapping band name → share in percent.  Missing values
    contribute 0%.
    """
    distances_km = np.asarray(distances_km, dtype=float)
    distances_km = distances_km[~np.isnan(distances_km)]
    if distances_km.size == 0:
        return {name: 0.0 for _, _, name in BANDS}
    return {
        name: float(100.0 * np.mean((distances_km >= lo) & (distances_km < hi)))
        for lo, hi, name in BANDS
    }


def mode_share(modes: pd.Series) -> dict[str, float]:
    """Percentage share of each transport mode in ``modes``.

    Returns a dict mapping mode name -> share in percent over the
    NaN-dropped observations.  The shares sum to 100 for any non-empty
    input and to nothing (empty dict) for empty / all-NaN input, so the
    helper is safe to call before knowing whether a run carries mode
    information at all.
    """
    valid = modes.dropna()
    if valid.empty:
        return {}
    counts = valid.value_counts(normalize=True) * 100.0
    return {str(mode): float(share) for mode, share in counts.items()}


def _bool_share(series: pd.Series) -> float:
    """Share of truthy values in ``series`` as a percentage.

    Accepts the eqasim convention where booleans are stringified
    (``"True"`` / ``"False"`` / ``"1"`` / ``"0"``).
    """
    if len(series) == 0:
        return float("nan")
    truthy = series.astype(str).str.lower().isin(["true", "1", "yes"])
    return float(100.0 * truthy.mean())


def _load_mid() -> dict[str, pd.DataFrame]:
    tables: dict[str, pd.DataFrame] = {}
    for code in ("P9", "P12_1", "P13", "P17_1"):
        path = MID_DIR / f"mid2023_{code}.csv"
        if not path.exists():
            raise FileNotFoundError(
                f"Missing MiD reference table: {path}. "
                "Run scripts/seed_mid_constraint_tables.py first."
            )
        # dtype=str at READ time (same rationale as _load_noise_bands below):
        # int64 inference would strip the ars5 leading zero irreversibly; a
        # post-hoc .astype(str) cannot repair it.
        df = pd.read_csv(path, dtype={"ars5": str, "kreis": str})
        tables[code] = df
    return tables


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------


def _read_csv(output_dir: Path, prefix: str, name: str) -> pd.DataFrame:
    return pd.read_csv(output_dir / f"{prefix}{name}.csv", sep=";")


def _read_pipeline_trips(output_dir: Path, prefix: str) -> tuple[pd.DataFrame, bool]:
    """The pipeline trips the report counts and whether they are the pre-portal trips.

    Returns ``(trips, is_pre_portal)``: ``<prefix>trips_pre_portal.csv`` when it exists and is current, else
    ``<prefix>trips.csv``. The report compares the written diary with MiD, so while the portal layer is on it
    reads the donor day before the outside stays (eqasim-bs#442); the choice is logged by
    ``resolve_pipeline_trips_path``. Raises ``FileNotFoundError`` naming ``<prefix>trips.csv`` when neither file
    exists.
    """
    path = resolve_pipeline_trips_path(output_dir, prefix)
    if path is None:
        raise FileNotFoundError(f"No {prefix}trips.csv (and no {prefix}trips_pre_portal.csv) in {output_dir}.")
    return pd.read_csv(path, sep=";"), is_pre_portal_trips_path(path)


def _activity_purpose_counts_from_trips(trips: pd.DataFrame, person_ids) -> pd.Series:
    """Activity counts per purpose derived from a written trips table, with the activities file's definition.

    The vendored activities stage (``synthesis.population.activities``) writes one activity per trip start (the
    ``preceding_purpose`` of every trip), one closing activity per person (the ``following_purpose`` of the last
    trip) and a single ``home`` activity for every person without a trip; the output stage then keeps only the
    activities of persons in ``persons.csv``. This reproduces exactly that count from the trip table, so that on a
    run without portal stays it equals ``activities['purpose'].value_counts()`` of ``<prefix>activities.gpkg``
    (tests/test_pre_portal_trips_output.py pins that against the vendored stage). Fed with the pre-portal trips it
    gives the activity mix of the donor day, which the post-portal activities file cannot.
    """
    person_ids = pd.Index(pd.unique(pd.Series(list(person_ids))))
    in_persons = trips[trips["person_id"].isin(person_ids)]
    closing = in_persons.loc[in_persons["is_last"].astype(bool), "following_purpose"]
    n_without_trip = int((~person_ids.isin(in_persons["person_id"].unique())).sum())
    without_trip = pd.Series(["home"] * n_without_trip, dtype=object)
    purposes = pd.concat([in_persons["preceding_purpose"].astype(object), closing.astype(object), without_trip])
    return purposes.value_counts()


def _activity_purpose_counts(
    activities: gpd.GeoDataFrame, trips: pd.DataFrame, trips_are_pre_portal: bool, person_ids
) -> tuple[pd.Series, str]:
    """Activity counts per purpose for ``03_activity_purposes.png`` and which source they came from.

    With the pre-portal trips in use the counts are derived from them (the activities file is the post-portal day,
    where a far workplace is an ``outside`` activity); otherwise they are those of ``<prefix>activities.gpkg``,
    unchanged. The source is logged.
    """
    if trips_are_pre_portal:
        LOGGER.info(
            "03_activity_purposes: activity counts derived from the pre-portal trips (the written activities file "
            "is the post-portal day and would count far workplaces as 'outside', eqasim-bs#442)")
        return _activity_purpose_counts_from_trips(trips, person_ids), "pre_portal_trips"
    LOGGER.info("03_activity_purposes: activity counts read from the activities geopackage")
    return activities["purpose"].value_counts(), "activities_gpkg"


def _read_pre_portal_commute_lines(output_dir: Path, prefix: str):
    """``(work_lines, education_lines)`` of ``<prefix>commutes_pre_portal.gpkg``, or ``None`` when it is absent/stale.

    The file (written by the output stage while the portal layer is on) holds the home -> work lines as its first
    layer and the home -> education lines as the layer ``education``, both built from the assigned primary
    locations, so they include the workers whose workplace the portal layer turned into an ``outside`` stay. The
    resolver ignores a file older than ``<prefix>commutes.gpkg`` and logs the choice.
    """
    path = resolve_pre_portal_commutes_path(output_dir, prefix)
    if path is None:
        return None
    # The GeoPackage has two layers, so both are named explicitly (the default layer is not guessed).
    return (gpd.read_file(path, layer=pre_portal_commutes_work_layer(path)),
            gpd.read_file(path, layer=PRE_PORTAL_EDUCATION_LAYER))


def _line_lengths_km(lines: gpd.GeoDataFrame) -> pd.Series:
    """Length of each line in kilometres, in the pipeline CRS (EPSG:25832, metres).

    The vendored ``commutes.gpkg`` is CRS-less (``clean_gpkg`` drops the CRS metadata) and the pre-portal commutes
    keep that schema, so a file without a CRS is read as EPSG:25832, the CRS every coordinate of the pipeline is in
    (ASSUMPTION, the same one ``braunschweig.analysis.simwrapper.commuter_tabs`` makes for this file). A file that
    does carry a CRS is converted to EPSG:25832 first, so the lengths are metres in either case and never degrees.
    """
    lines = lines.set_crs(PIPELINE_CRS) if lines.crs is None else lines.to_crs(PIPELINE_CRS)
    return lines.geometry.length / 1000.0


def _commute_distances_from_lines(lines: gpd.GeoDataFrame, persons_kreis: pd.DataFrame) -> pd.DataFrame:
    """Commute table rows from home -> work lines, with the same distance definition as ``_commute_distances``.

    The Euclidean home -> work distance is the length of the line (metres, see ``_line_lengths_km``), then the project's constant detour factor is
    applied exactly as in ``_commute_distances`` (tests/test_pre_portal_trips_output.py pins that both agree on a
    run without portal stays). Columns: ``person_id``, ``distance_km``, ``ars5``, ``kreis_name``.
    """
    commute = pd.DataFrame({"person_id": lines["person_id"].to_numpy()})
    if commute.empty:
        return commute.assign(distance_km=[], ars5=[], kreis_name=[])
    from braunschweig.calibration.metrics import apply_detour
    commute["distance_km"] = apply_detour(_line_lengths_km(lines).to_numpy())
    return commute.merge(persons_kreis[["person_id", "ars5", "kreis_name"]], on="person_id", how="left")


def _education_distances_from_lines(lines: gpd.GeoDataFrame, persons_kreis: pd.DataFrame) -> pd.DataFrame:
    """Education table rows from home -> education lines, as ``_education_distances`` (straight-line km)."""
    education = pd.DataFrame({"person_id": lines["person_id"].to_numpy()})
    if education.empty:
        return education.assign(distance_km=[], regiostar7=[], age=[], level=[])
    education["distance_km"] = _line_lengths_km(lines).to_numpy()
    education = education.merge(persons_kreis[["person_id", "age", "regiostar7"]], on="person_id", how="left")
    education["level"] = education["age"].map(education_level_for_age)
    return education


def _commute_table_scope(
    commute: pd.DataFrame, trips: pd.DataFrame, trips_are_pre_portal: bool, commute_source: str = "activities_gpkg"
) -> dict[str, Any]:
    """Source and coverage of the commute tables, logged.

    ``commute_source`` is ``"pre_portal_commutes"`` when the lines come from ``<prefix>commutes_pre_portal.gpkg``
    (built from the assigned primary locations, so far commuters are included) and ``"activities_gpkg"`` when they
    come from the written activities, where the workplace of a far commuter is an ``outside`` activity. With the
    pre-portal trips in use the persons with a ``work`` trip but no commute row are counted: zero is expected for the
    pre-portal commutes, and a positive count on the activities source is the warned-about scope limit.
    """
    scope: dict[str, Any] = {"source": commute_source, "n_commute_rows": int(len(commute))}
    if not trips_are_pre_portal:
        LOGGER.info("Commute tables: home->work distances from %s", commute_source)
        return scope
    work_persons = set(
        trips.loc[(trips["following_purpose"] == "work") | (trips["preceding_purpose"] == "work"), "person_id"])
    missing = work_persons - set(commute["person_id"])
    scope["n_work_persons_pre_portal_trips"] = int(len(work_persons))
    scope["n_work_persons_without_commute_row"] = int(len(missing))
    if commute_source == "pre_portal_commutes":
        log = LOGGER.info if not missing else LOGGER.warning
        log("Commute tables: home->work distances from the pre-portal commutes; %d of %d persons with a work trip in "
            "the pre-portal trips have no row.", len(missing), len(work_persons))
        return scope
    LOGGER.warning(
        "Commute tables: home->work distances from the activities geopackage, the post-portal day; %d of %d persons "
        "with a work trip in the pre-portal trips have no row (their workplace lies beyond the portal threshold and "
        "is an 'outside' activity there). The tables describe workplaces inside the threshold only (eqasim-bs#442).",
        len(missing), len(work_persons))
    return scope


def _read_gpkg(output_dir: Path, prefix: str, name: str) -> gpd.GeoDataFrame:
    return gpd.read_file(output_dir / f"{prefix}{name}.gpkg")


def _find_sim_trips(sim_cache: Path | None) -> tuple[pd.DataFrame | None, Path | None]:
    """Load the MATSim simulation-output trips (mode + purpose) and name the file read: ``(trips, path)``.

    The eqasim pipeline trips.csv has no realised mode; the mode is written by
    the MATSim mobility simulation to the eqasim trip table
    (``eqasim_trips.csv.gz``, or ``eqasim_trips.csv`` in outputs older than the
    gzip pin; resolved by ``matsim_archive.find_eqasim_trips_file``).  Two layouts
    are accepted (#354): ``--sim-cache`` may point at a directory holding the
    table directly (e.g. the ``<output_path>/matsim_output`` archive written by
    ``matsim.output``) or at a synpp cache root containing
    ``matsim.simulation.run__*.cache/simulation_output/``.  The lookup mirrors
    ``braunschweig.analysis.dashboard.build_dashboard._find_sim_output`` so both
    analysis entry points resolve the same file.  The path is the file actually
    read (report.json ``eqasim_trips_path`` and summary.md name it).  Returns
    ``(None, None)`` when no --sim-cache is given (the suite records that as a
    named skip) and, with a WARNING, when the table is absent; the modal-split
    block is then skipped.
    """
    if sim_cache is None:
        return None, None
    directories = [sim_cache] + [cache_dir / "simulation_output"
                                 for cache_dir in sim_cache.glob("matsim.simulation.run__*.cache")]
    for directory in directories:
        trips_path = find_eqasim_trips_file(directory)
        if trips_path is not None:
            df_trips = pd.read_csv(trips_path, sep=";")
            LOGGER.info("Read %d realised trips (mode + purpose) from %s", len(df_trips), trips_path)
            df_trips = drop_freight_agents(df_trips, label="mid_validation")
            return df_trips, trips_path
    LOGGER.warning(
        "No eqasim trip table (%s) under %s (neither directly nor via "
        "matsim.simulation.run__*.cache/simulation_output/); "
        "modal-split and long-distance blocks skipped.",
        " or ".join(EQASIM_TRIPS_FILE_NAMES), sim_cache,
    )
    return None, None


def _save_fig(fig: plt.Figure, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path, dpi=120, bbox_inches="tight")
    plt.close(fig)


def _df_to_markdown(df: pd.DataFrame) -> str:
    """Render ``df`` as a GitHub-flavoured markdown table.

    Provided locally so the script does not depend on the optional
    ``tabulate`` package (`pandas.DataFrame.to_markdown` requires it).
    """
    if df.empty:
        return "(no rows)"
    cols = [str(c) for c in df.columns]
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    rows: list[str] = []
    for _, row in df.iterrows():
        cells: list[str] = []
        for value in row.values:
            if isinstance(value, float):
                cells.append(f"{value:.2f}")
            else:
                cells.append(str(value))
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join([header, sep, *rows])


def _commute_distances(
    activities: gpd.GeoDataFrame,
    homes_kreis: gpd.GeoDataFrame,
    persons_kreis: pd.DataFrame,
) -> pd.DataFrame:
    work = (
        activities[activities["purpose"] == "work"]
        .drop_duplicates("person_id")[["person_id", "household_id", "geometry"]]
        .rename(columns={"geometry": "work_geom"})
    )
    home_lookup = (
        homes_kreis[["household_id", "geometry"]]
        .rename(columns={"geometry": "home_geom"})
        .drop_duplicates("household_id")
    )
    commute = work.merge(home_lookup, on="household_id", how="inner")
    if commute.empty:
        return commute.assign(distance_km=[], ars5=[], kreis_name=[])
    # Apples-to-apples with MiD P13 (self-reported ROUTE lengths): apply the
    # project's constant detour factor to the Euclidean home->work distance,
    # exactly like the calibration corner does. Comparing raw Euclidean km to
    # P13 fabricated a ~-23% mean-distance gap (2026-07-12 validation audit).
    from braunschweig.calibration.metrics import apply_detour
    commute["distance_km"] = apply_detour(commute.apply(
        lambda r: r["home_geom"].distance(r["work_geom"]) / 1000.0, axis=1
    ).to_numpy())
    commute = commute.merge(
        persons_kreis[["person_id", "ars5", "kreis_name"]],
        on="person_id",
        how="left",
    )
    return commute


def _commute_band_table(
    commute: pd.DataFrame, mid_p13: pd.DataFrame
) -> pd.DataFrame:
    p13 = mid_p13.set_index("ars5")
    band_names = [name for _, _, name in BANDS]
    rows: list[dict[str, Any]] = []
    for ars5, label in ZGB8.items():
        sub = commute[commute["ars5"] == ars5]
        if sub.empty:
            continue
        syn = band_share(sub["distance_km"].values)
        ref = p13.loc[ars5]
        # Renormalise the P13 distance bands to 100 over the 8 distance
        # classes: the published rows include keine_feste_arbeit/keine_angabe
        # mass (band sums 85-99 per Kreis), while the synthetic side is
        # conditioned on having a work place. Without renormalisation every
        # synthetic band carries a spurious positive offset (2026-07-12 audit;
        # same convention as calibration targets._p13_row_to_band_shares).
        ref_bands = np.array([float(ref.get(name, np.nan)) for name in band_names])
        ref_total = np.nansum(ref_bands)
        if ref_total > 0:
            ref_bands = ref_bands * (100.0 / ref_total)
        for name, mid_pct in zip(band_names, ref_bands):
            rows.append(
                {
                    "ars5": ars5,
                    "kreis": label,
                    "band": name,
                    "synthetic_pct": syn[name],
                    "mid_pct": float(mid_pct),
                }
            )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Overall (all-trip) modal split  (model-improvement item #10)
# ---------------------------------------------------------------------------
#
# The eqasim *pipeline* trips.csv carries no mode (mode is assigned by the
# MATSim mobility simulation), so the realised modal split is read from the
# simulation output's eqasim trip table when a --sim-cache is supplied.  There
# is currently NO committed all-trip modal-split reference table for the ZGB
# region; this block therefore *measures* the synthetic distribution fully and
# only compares the work-commute subset to the committed MiD P12_1 table.  The
# all-trip figures are reported as awaiting an external SrV-Braunschweig / MiD
# all-trip reference.


def _mode_share_table(
    trips: pd.DataFrame, mid_p12_1: pd.DataFrame | None
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build the all-trip modal-split tables from a mode-carrying trips frame.

    Returns three frames:

    * ``all_tbl``       — overall modal split (``mode``, ``n_trips``,
      ``share_pct``); ``share_pct`` sums to 100.
    * ``by_purpose``    — modal split per ``following_purpose`` (each purpose's
      ``share_pct`` sums to 100), present only if the column exists.
    * ``commute_cmp``   — work-commute synthetic vs MiD P12_1 comparison over
      the four comparable MiD modes (``mode``, ``synthetic_pct``, ``mid_pct``,
      ``delta_pp``).  Empty when either the work subset or the P12_1 reference
      is unavailable.

    All three frames are empty when ``trips`` has no ``mode`` column, so the
    feature degrades gracefully on runs without a simulation output.
    """
    empty = pd.DataFrame()
    if "mode" not in trips.columns:
        return empty, empty, empty

    # Drop cordon out-of-scope legs: "outside" is the eqasim marker for the part of
    # a trip beyond the cordon (set by the scenario cutter), not a real transport
    # mode. Excluding it keeps the modal split about real modes inside the study
    # area. No-op when the cordon is off ("outside" absent).
    trips = trips[trips["mode"] != "outside"]

    # --- Overall (all-trip) modal split. ---
    overall = mode_share(trips["mode"])
    n_by_mode = trips["mode"].dropna().value_counts()
    all_tbl = pd.DataFrame(
        {
            "mode": list(overall.keys()),
            "n_trips": [int(n_by_mode.get(m, 0)) for m in overall],
            "share_pct": [round(v, 2) for v in overall.values()],
        }
    )

    # --- Modal split per following_purpose (descriptive, no reference). ---
    by_rows: list[dict[str, Any]] = []
    if "following_purpose" in trips.columns:
        for purpose, sub in trips.groupby("following_purpose"):
            for mode, share in mode_share(sub["mode"]).items():
                by_rows.append(
                    {
                        "following_purpose": str(purpose),
                        "mode": mode,
                        "n_trips": int((sub["mode"] == mode).sum()),
                        "share_pct": round(share, 2),
                    }
                )
    by_purpose = pd.DataFrame(
        by_rows, columns=["following_purpose", "mode", "n_trips", "share_pct"]
    )

    # --- Work-commute subset vs MiD P12_1 (the only referenced comparison). ---
    commute_cmp = empty
    if mid_p12_1 is not None and "following_purpose" in trips.columns:
        work = trips[trips["following_purpose"] == "work"]
        if not work.empty:
            # Map eqasim modes to the four MiD P12_1 categories and aggregate.
            syn_raw = mode_share(work["mode"])
            syn_mid: dict[str, float] = {label: 0.0 for label in MID_MODE_ORDER}
            for mode, share in syn_raw.items():
                label = MODE_TO_MID.get(mode)
                if label is not None:
                    syn_mid[label] += share
            ref_row = mid_p12_1[mid_p12_1["ars5"] == "03ZGB"]
            mid_cols = {"Car": "auto", "PT": "oeffentlich",
                        "Bicycle": "fahrrad", "Walk": "zu_fuss"}
            ref = ref_row.iloc[0] if not ref_row.empty else None
            rows: list[dict[str, Any]] = []
            for label in MID_MODE_ORDER:
                mid_val = (
                    float(ref[mid_cols[label]])
                    if ref is not None and mid_cols[label] in ref_row.columns
                    else float("nan")
                )
                rows.append(
                    {
                        "mode": label,
                        "synthetic_pct": round(syn_mid[label], 1),
                        "mid_pct": round(mid_val, 1) if mid_val == mid_val else mid_val,
                        "delta_pp": round(syn_mid[label] - mid_val, 1)
                        if mid_val == mid_val else float("nan"),
                    }
                )
            commute_cmp = pd.DataFrame(
                rows, columns=["mode", "synthetic_pct", "mid_pct", "delta_pp"]
            )

    return all_tbl, by_purpose, commute_cmp


# ---------------------------------------------------------------------------
# Cross-boundary / long-distance trips (eqasim-bs#442)
# ---------------------------------------------------------------------------


def _long_distance_trip_block(trips: pd.DataFrame) -> dict[str, Any]:
    """Describe the simulated trips that touch an ``outside`` activity.

    Portal stays of residents (cordon gates) and in-commuter trips (home outside
    the scenario) carry an ``outside`` activity at one end; they form a
    cross-boundary / long-distance category of their own (eqasim-bs#442).  The
    block is purely additive: it reads the same ``trips`` frame as
    :func:`_mode_share_table` but does not change any existing comparison (the
    MiD reference side is not filtered, so those comparisons stay
    apples-to-apples).  No reference value exists for this category, so it is
    reported for measurement only.

    The inside end of a long-distance trip is the purpose at the end that is not
    ``outside``; a trip whose both ends are ``outside`` has no inside end and is
    counted under the purpose ``outside``.  Cutter legs with the pseudo-mode
    ``outside`` are dropped first (as :func:`_mode_share_table` does, and the
    dropped count is logged), so ``n_trips_total`` equals the denominator of the
    neighbouring modal-split tables.

    Returns ``{}`` when ``preceding_purpose`` / ``following_purpose`` / ``mode``
    are missing (logged), otherwise a dict with ``n_trips_total``,
    ``n_long_distance_trips``, ``share_pct`` (of all trips), ``n_trips_by_mode``,
    ``mode_share_pct``, ``n_trips_by_inside_purpose`` and
    ``inside_purpose_share_pct`` (shares in percent of the long-distance trips).
    """
    required = ("preceding_purpose", "following_purpose", "mode")
    missing = [column for column in required if column not in trips.columns]
    if missing:
        LOGGER.warning(
            "Long-distance trip block skipped: simulated trips lack columns %s "
            "(cross-boundary trips cannot be identified).", missing)
        return {}

    n_pseudo_mode = int((trips["mode"] == "outside").sum())
    trips = trips[trips["mode"] != "outside"]
    LOGGER.info(
        "Long-distance trip block: dropped %d cutter legs with pseudo-mode 'outside' "
        "(same filter as the modal-split tables)", n_pseudo_mode)
    preceding_is_outside = trips["preceding_purpose"] == "outside"
    following_is_outside = trips["following_purpose"] == "outside"
    long_distance = trips[preceding_is_outside | following_is_outside]
    # Inside end = the end that is not "outside"; both ends outside -> "outside".
    inside_purpose = long_distance["following_purpose"].where(
        long_distance["preceding_purpose"] == "outside", long_distance["preceding_purpose"]
    )
    n_total = int(len(trips))
    n_long = int(len(long_distance))
    share_pct = round(100.0 * n_long / n_total, 2) if n_total else 0.0
    LOGGER.info(
        "Long-distance trips (touch an outside activity): %d of %d (%.2f%%)",
        n_long, n_total, share_pct)
    return {
        "n_trips_total": n_total,
        "n_long_distance_trips": n_long,
        "share_pct": share_pct,
        "n_trips_by_mode": {
            str(k): int(v) for k, v in long_distance["mode"].dropna().value_counts().items()
        },
        "mode_share_pct": {k: round(v, 2) for k, v in mode_share(long_distance["mode"]).items()},
        "n_trips_by_inside_purpose": {
            str(k): int(v) for k, v in inside_purpose.dropna().value_counts().items()
        },
        "inside_purpose_share_pct": {
            k: round(v, 2) for k, v in mode_share(inside_purpose).items()
        },
    }


# ---------------------------------------------------------------------------
# Education-trip distance vs MiD Tabelle 43 (per RegioStaR-7, per level)
# ---------------------------------------------------------------------------

# Education targets use the constant detour factor (LEGACY_DETOUR_FACTOR = 1.3),
# byte-identical to the pre-Tier-3 legacy. The distance-dependent circuity curve
# was measured immaterial for ZGB (EMD delta ~0.003) and is opt-in only:
# pass mode="curve" to build_target_table / _education_distance_table explicitly.

# Pupil-age -> school level, matching the SYNTHESIS assignment bands
# (braunschweig.synthesis.locations.education_gravity._SCHOOL_BANDS: 0-5 / 6-9 /
# 10-15 / 16-19), so each realised education distance is validated against the
# T43 target of the level the pupil was actually ASSIGNED to. The previous local
# bands (0-6/7-10/11-13/14-17) mislabelled the 6, 10, 14 and 15 year olds
# (2026-07-12 validation audit). KNOWN CAVEAT: the 16-19 band ('oberstufe'
# target) unavoidably includes BBS-assigned pupils because the run output does
# not carry the realised school level; T43 has no BBS target, so their
# (typically longer) distances bias the oberstufe comparison upward.
# University pupils (20+) have no T43 target and are not validated here.
_EDU_AGE_LEVELS: list[tuple[int, int, str]] = [
    (0, 5, "kindergarten"),
    (6, 9, "grundschule"),
    (10, 15, "sekundar_1"),
    (16, 19, "oberstufe"),
]


def education_level_for_age(age: Any) -> str | None:
    """MiD Tabelle 43 school level for a pupil age (synthesis banding), or None."""
    if pd.isna(age):
        return None
    a = int(age)
    for lower, upper, level in _EDU_AGE_LEVELS:
        if lower <= a <= upper:
            return level
    return None


def _education_distances(
    activities: gpd.GeoDataFrame,
    homes_kreis: gpd.GeoDataFrame,
    persons_kreis: pd.DataFrame,
) -> pd.DataFrame:
    """Straight-line home->education distance (km) per pupil, with home RS7 and
    the MiD Tabelle 43 level derived from the pupil's age."""
    education = (
        activities[activities["purpose"] == "education"]
        .drop_duplicates("person_id")[["person_id", "household_id", "geometry"]]
        .rename(columns={"geometry": "edu_geom"})
    )
    home_lookup = (
        homes_kreis[["household_id", "geometry"]]
        .rename(columns={"geometry": "home_geom"})
        .drop_duplicates("household_id")
    )
    education = education.merge(home_lookup, on="household_id", how="inner")
    if education.empty:
        return education.assign(distance_km=[], regiostar7=[], age=[], level=[])
    education["distance_km"] = education.apply(
        lambda r: r["home_geom"].distance(r["edu_geom"]) / 1000.0, axis=1
    )
    education = education.merge(
        persons_kreis[["person_id", "age", "regiostar7"]],
        on="person_id",
        how="left",
    )
    education["level"] = education["age"].map(education_level_for_age)
    return education


def _education_distance_table(
    education: pd.DataFrame,
    t43_raw: pd.DataFrame,
    detour_factor: float | None = LEGACY_DETOUR_FACTOR,
) -> pd.DataFrame:
    """Per (RegioStaR-7, level): pupil count, mean synthetic straight-line km,
    the MiD Tabelle 43 straight-line target, and the signed deviation.

    ``detour_factor=LEGACY_DETOUR_FACTOR`` (default, 1.3): targets use the proven
    constant detour factor — byte-identical to the pre-Tier-3 legacy.
    Pass ``detour_factor=None`` and ``mode="curve"`` to build_target_table directly
    to opt into the distance-dependent circuity curve (found immaterial for ZGB).
    """
    targets = build_target_table(t43_raw, detour_factor)
    valid = education.dropna(subset=["level", "regiostar7"])
    rows: list[dict[str, Any]] = []
    for (rs7, level), sub in valid.groupby(["regiostar7", "level"]):
        target = targets[
            (targets["regiostar7"] == int(rs7)) & (targets["level"] == level)
        ]
        if target.empty:
            continue
        rows.append(
            {
                "regiostar7": int(rs7),
                "level": level,
                "n_pupils": int(len(sub)),
                "mean_synthetic_km": round(float(sub["distance_km"].mean()), 2),
                "target_km": round(float(target["target_km"].iloc[0]), 2),
                "routed_km": round(float(target["routed_km"].iloc[0]), 2),
            }
        )
    table = pd.DataFrame(
        rows,
        columns=["regiostar7", "level", "n_pupils",
                 "mean_synthetic_km", "target_km", "routed_km"],
    )
    if not table.empty:
        table["delta_km"] = (
            table["mean_synthetic_km"] - table["target_km"]
        ).round(2)
    return table


def _load_t43() -> pd.DataFrame | None:
    """Load the committed MiD Tabelle 43 reference, or None if absent (the
    education-distance validation block is then skipped)."""
    path = MID_DIR / "mid2023_T43_school_distance_by_rs7.csv"
    if not path.exists():
        return None
    return pd.read_csv(path)


def _plot_commute_bands(compare: pd.DataFrame, path: Path) -> None:
    fig, axes = plt.subplots(2, 4, figsize=(16, 7), sharey=True)
    band_labels = [name for _, _, name in BANDS]
    band_x = np.arange(len(band_labels))
    for ax, ars5 in zip(axes.ravel(), ZGB8.keys()):
        sub = compare[compare["ars5"] == ars5]
        if sub.empty:
            ax.set_axis_off()
            continue
        ax.bar(
            band_x - 0.2,
            sub["synthetic_pct"],
            width=0.4,
            label="synth",
            color="tab:blue",
        )
        ax.bar(
            band_x + 0.2,
            sub["mid_pct"],
            width=0.4,
            label="MiD",
            color="tab:orange",
        )
        ax.set_xticks(band_x)
        ax.set_xticklabels(band_labels, rotation=45, ha="right")
        ax.set_title(f"{ars5} {ZGB8[ars5]}")
        ax.set_ylabel("% of commuters")
    axes[0, 0].legend()
    fig.suptitle("Commute distance: synthetic vs MiD 2023 P13")
    _save_fig(fig, path)


def _plot_license(table: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(10, 4))
    x = np.arange(len(table))
    ax.bar(x - 0.2, table["synthetic_pct"], width=0.4, label="synthetic (KBA)")
    ax.bar(x + 0.2, table["mid_pct"], width=0.4, label="MiD P17.1")
    ax.set_xticks(x)
    ax.set_xticklabels(table["kreis"], rotation=35, ha="right")
    ax.set_ylabel("% with license (age >= 17)")
    ax.set_title("Driver license rate per Kreis")
    ax.legend()
    _save_fig(fig, path)


def _plot_employment(table: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(10, 4))
    x = np.arange(len(table))
    ax.bar(x - 0.2, table["synthetic_pct"], width=0.4, label="synthetic")
    ax.bar(x + 0.2, table["mid_pct"], width=0.4, label="MiD P9")
    ax.set_xticks(x)
    ax.set_xticklabels(table["kreis"], rotation=35, ha="right")
    ax.set_ylabel("% employed (age 15-74)")
    ax.set_title("Employment rate per Kreis")
    ax.legend()
    _save_fig(fig, path)


def _plot_rs7_kpis(table: pd.DataFrame, path: Path) -> None:
    """Bar chart of synthetic KPIs per RegioStaR-7 class.

    Plots license %, employment %, PT-subscription % and mean commute km
    side-by-side; commute km is shown on a secondary y-axis because it
    has a different scale from percentage shares.
    """
    if table.empty:
        return
    fig, ax = plt.subplots(figsize=(11, 4.5))
    x = np.arange(len(table))
    width = 0.22
    ax.bar(x - 1.5 * width, table["license_pct"], width=width, label="license %")
    ax.bar(x - 0.5 * width, table["employment_pct"], width=width, label="employment %")
    ax.bar(x + 0.5 * width, table.get("pt_subscription_pct", 0),
           width=width, label="PT subscription %")
    ax.set_ylabel("% of persons")
    ax.set_xticks(x)
    ax.set_xticklabels(
        [f"{int(c)}\n{lab}" for c, lab in zip(table["regiostar7"], table["rs7_label"])],
        rotation=0, ha="center", fontsize=8,
    )
    ax2 = ax.twinx()
    ax2.plot(x, table["mean_commute_km"], color="black",
             marker="o", linewidth=1.5, label="mean commute km")
    ax2.set_ylabel("mean commute (km)")
    ax.set_title("KPIs per RegioStaR-7 class (synthetic only)")
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8)
    _save_fig(fig, path)


def _hhsize_counts(households: pd.DataFrame) -> pd.Series:
    """Household-size counts in natural order WITHOUT dropping any label.

    The previous hardcoded ``reindex(["1","2","3","4","5+"])`` silently
    dropped every household of size >= 5 on the popsim_mid path (raw counts
    "5","6","7",...) and the "6+" bin of the 6-bin IPF scheme -- the labels
    present in the data define the axis, not a fixed list.
    """
    counts = households["household_size"].astype(str).value_counts()

    def _order_key(label: str):
        stripped = label.rstrip("+")
        try:
            return (float(stripped), label.endswith("+"))
        except ValueError:
            return (float("inf"), True)

    return counts.reindex(sorted(counts.index, key=_order_key))


def _plot_demographics(
    persons: pd.DataFrame, households: pd.DataFrame, path: Path
) -> None:
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.5))
    persons["age"].hist(bins=30, ax=axes[0])
    axes[0].set_title("Age")
    _hhsize_counts(households).plot.bar(ax=axes[1])
    axes[1].set_title("Household size")
    households["number_of_cars"].value_counts().sort_index().plot.bar(ax=axes[2])
    axes[2].set_title("Cars per HH")
    _save_fig(fig, path)


def _plot_trips(trips: pd.DataFrame, path: Path) -> None:
    trips = trips.copy()
    trips["duration_min"] = (
        trips["arrival_time"] - trips["departure_time"]
    ) / 60.0
    trips["departure_hour"] = (trips["departure_time"] // 3600).astype(int) % 24
    fig, axes = plt.subplots(1, 2, figsize=(12, 3.5))
    trips["departure_hour"].value_counts().sort_index().plot.bar(
        ax=axes[0], title="Trip departure hour"
    )
    trips["duration_min"].clip(upper=120).hist(bins=40, ax=axes[1])
    axes[1].set_title("Trip duration (min, clipped at 120)")
    _save_fig(fig, path)


def _plot_purposes(purpose_counts: pd.Series, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(8, 3.5))
    purpose_counts.plot.bar(ax=ax, title="Activity purposes (count)")
    _save_fig(fig, path)


def _plot_homes_map(
    homes: gpd.GeoDataFrame,
    activities: gpd.GeoDataFrame,
    kreise: gpd.GeoDataFrame,
    path: Path,
) -> None:
    fig, ax = plt.subplots(figsize=(10, 9))
    kreise.boundary.plot(ax=ax, color="black", linewidth=0.5)
    homes.sample(min(len(homes), 5000), random_state=0).plot(
        ax=ax, markersize=1, color="tab:blue", label="homes", alpha=0.4
    )
    for purpose, color in [
        ("shop", "tab:orange"),
        ("leisure", "tab:green"),
        ("other", "tab:red"),
    ]:
        sub = activities[activities["purpose"] == purpose]
        if sub.empty:
            continue
        sub.sample(min(len(sub), 2000), random_state=0).plot(
            ax=ax, markersize=1, color=color, label=purpose, alpha=0.4
        )
    ax.set_title("Homes and secondary activity locations (ZGB-8)")
    ax.legend()
    ax.set_axis_off()
    _save_fig(fig, path)


# ---------------------------------------------------------------------------
# Optional Monte-Carlo noise-band annotation (issue #126, task 4)
# ---------------------------------------------------------------------------
#
# A noise band (built by scripts/run_noise_bands.py) quantifies how much a
# validation metric moves under pure re-seeding at a FIXED sampling rate. It
# is a triage signal, never a significance test and never a calibration
# input -- see braunschweig/analysis/noise_bands.py's module docstring and
# CLAUDE.md "No invented reference values; convergence is not validation".

NOISE_BAND_REQUIRED_COLUMNS: tuple[str, ...] = (
    "metric_id", "group", "mean", "q05", "q95", "n_draws",
    "sampling_rate", "pipeline_commit", "created_utc",
)


def annotate_with_bands(
    tables: dict[str, pd.DataFrame],
    bands: pd.DataFrame,
    *,
    metric_col: str = "metric_id",
    group_col: str = "group",
    value_col: str = "value",
) -> dict[str, pd.DataFrame]:
    """Annotate every tidy metric/group table in ``tables`` with noise bands.

    Design choice (see the task brief for issue #126, task 4): this function
    annotates the TIDY metric_id/group/value view of a report, not the wide
    per-Kreis tables ``run()`` writes to CSV (``commute_mean_vs_p13.csv``,
    ``license_vs_p17_1.csv``, ``employment_vs_p9.csv``, ...). Those wide
    tables each use their own per-metric column names (``mean_synthetic_km``,
    ``delta_pp``, ``delta_km``, ...), so mapping a band onto each one directly
    would require a bespoke melt/merge/unmelt per table shape -- duplicating
    the join ``noise_bands.merge_bands_into_report`` already implements once.
    Instead, the caller (``_apply_noise_bands`` below) flattens the report
    into the SAME tidy metric_id/group convention ``noise_bands.
    _flatten_mid_report`` already defines for the Monte-Carlo sweep, and
    passes only that single tidy table here -- ``merge_bands_into_report``
    stays the ONE place the metric/group join happens.

    Any table in ``tables`` that does not carry all of ``metric_col``,
    ``group_col`` and ``value_col`` is not expressible in that convention
    (e.g. a raw pass-through frame) and is returned UNCHANGED; no attempt is
    made to guess a mapping for it, so callers can safely pass a mix of
    banded and non-banded tables through one call.

    Parameters
    ----------
    tables:
        Mapping of table name -> DataFrame.
    bands:
        A noise-band frame as validated by ``_load_noise_bands`` (columns
        ``metric_id``, ``group``, ``mean``, ``q05``, ``q95``, ``n_draws``,
        plus provenance columns).

    Returns
    -------
    A NEW dict with the same keys as ``tables``. Tables expressible in the
    tidy convention carry the added ``band_q05``, ``band_q95``,
    ``within_noise_band`` columns (via ``noise_bands.merge_bands_into_report``);
    every other table is passed through as the SAME object, unmodified.
    """
    required_columns = {metric_col, group_col, value_col}
    out: dict[str, pd.DataFrame] = {}
    for name, table in tables.items():
        if required_columns.issubset(table.columns):
            out[name] = noise_bands.merge_bands_into_report(
                table, bands,
                metric_col=metric_col, group_col=group_col, value_col=value_col,
            )
        else:
            out[name] = table
    return out


def _load_noise_bands(path: Path) -> pd.DataFrame:
    """Load and validate a noise-band CSV (as written by ``scripts/run_noise_bands.py``).

    Fails fast, listing every missing column, rather than letting a malformed
    file silently produce all-NaN band columns downstream (see CLAUDE.md
    "Fallback transparency" -- a missing column here must never look like "no
    matching band" further down the pipeline).
    """
    # "group" carries ars5 Kreis codes with a leading zero (e.g. "03101") and
    # "<regiostar7>_<level>" strings. dtype=str is passed at READ time (not
    # via a later .astype(str)) because pandas' own int64 inference during
    # pd.read_csv already strips the leading zero irreversibly for a
    # purely-numeric "group" column -- a post-hoc cast would just re-stringify
    # the already-wrong "3101". A silently mismatched group would otherwise
    # show up only as an unexplained 100 % "no matching band" rate downstream.
    bands = pd.read_csv(path, dtype={"group": str})
    missing = [c for c in NOISE_BAND_REQUIRED_COLUMNS if c not in bands.columns]
    if missing:
        raise ValueError(
            f"[mid_validation] --noise-bands file {path} is missing required "
            f"column(s) {missing}; expected the schema written by "
            f"scripts/run_noise_bands.py: {', '.join(NOISE_BAND_REQUIRED_COLUMNS)}."
        )
    return bands


def _print_noise_band_note(bands: pd.DataFrame) -> None:
    """Print the mandatory honest-reporting caveat for noise-band annotation.

    ``scripts/run_noise_bands.py`` stamps the same ``sampling_rate`` /
    ``pipeline_commit`` / ``created_utc`` on every row of one band file, so
    the first row's values are representative of the whole file.
    """
    sampling_rate = bands["sampling_rate"].iloc[0]
    n_draws = bands["n_draws"].iloc[0]
    pipeline_commit = bands["pipeline_commit"].iloc[0]
    print(
        f"Noise bands measured at sampling_rate={sampling_rate} (N={n_draws}, "
        f"commit {pipeline_commit}): a deviation INSIDE the band is "
        "indistinguishable from sampling noise at that rate; outside is a "
        "triage signal, not a significance test. Bands measured at a low "
        "sampling rate are a conservative upper bound of the noise at "
        "higher rates."
    )


def _apply_noise_bands(
    report: dict[str, Any], noise_bands_path: Path | None, analysis_out: Path
) -> dict[str, Any]:
    """Optionally annotate ``report`` with pre-measured Monte-Carlo noise bands.

    When ``noise_bands_path`` is ``None`` (the default -- no ``--noise-bands``
    CLI flag): returns ``report`` UNCHANGED, as the SAME object. No file is
    written and nothing is printed, so ``run()``'s output stays byte-identical
    to a run without this feature.

    When a path is given: loads and validates the band CSV (see
    ``_load_noise_bands``), flattens ``report`` into the tidy metric_id/group
    convention shared with ``noise_bands._flatten_mid_report`` -- the same
    flattening the Monte-Carlo sweep (``scripts/run_noise_bands.py`` via
    ``noise_bands.harvest_draw_metrics``) uses to harvest metrics from each
    draw, so a band file produced by that sweep actually joins onto this
    report -- annotates it via ``annotate_with_bands``, writes it to
    ``<analysis_out>/noise_band_annotated_metrics.csv``, adds it to the
    returned report dict under ``"noise_band_annotated_metrics"``, and PRINTS
    the honest-reporting note (see ``_print_noise_band_note``).
    """
    if noise_bands_path is None:
        return report
    bands = _load_noise_bands(noise_bands_path)
    # draw_seed=0 is a placeholder: this ``report`` is one finished run, not a
    # Monte-Carlo draw, but _flatten_mid_report's shared REQUIRED_DRAW_COLUMNS
    # schema always carries a draw_seed column; it is dropped again below
    # because it carries no meaning here.
    flattened = noise_bands._flatten_mid_report(report, draw_seed=0).drop(columns=["draw_seed"])
    annotated = annotate_with_bands({"mid_metrics": flattened}, bands)
    annotated_metrics = annotated["mid_metrics"]
    annotated_metrics.to_csv(analysis_out / "noise_band_annotated_metrics.csv", index=False)
    _print_noise_band_note(bands)
    out_report = dict(report)
    # merge_bands_into_report leaves within_noise_band as pandas' nullable
    # "boolean" pd.NA for any report metric/group absent from the band file
    # (a real case: a band sweep never has to cover every metric this report
    # can produce). json.dumps cannot serialise pd.NA (TypeError), so it is
    # converted to plain None here -- report.json must stay writable even
    # when the band file only partially covers this report's metrics.
    records = annotated_metrics.copy()
    records["within_noise_band"] = records["within_noise_band"].apply(
        lambda v: None if pd.isna(v) else bool(v)
    )
    out_report["noise_band_annotated_metrics"] = records.to_dict(orient="records")
    return out_report


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run(args: _Args) -> dict[str, Any]:
    LOGGER.info("Loading run outputs from %s (prefix=%s)", args.output_dir, args.prefix)

    persons = _read_csv(args.output_dir, args.prefix, "persons")
    households = _read_csv(args.output_dir, args.prefix, "households")
    trips, trips_are_pre_portal = _read_pipeline_trips(args.output_dir, args.prefix)
    homes = _read_gpkg(args.output_dir, args.prefix, "homes")
    activities = _read_gpkg(args.output_dir, args.prefix, "activities")

    for col in ("number_of_cars", "number_of_bicycles"):
        households[col] = pd.to_numeric(households[col], errors="coerce")
    households["household_size"] = households["household_size"].astype(str)

    LOGGER.info("Loading VG250 polygons + MiD reference tables")
    kreise = spatial.load_kreise(homes.crs)
    mid = _load_mid()

    LOGGER.info("Spatial-joining home points to ZGB-8 Kreise + Gemeinden (assign_geographies)")
    homes_kreis = spatial.assign_geographies(homes, kreise=kreise)

    persons_kreis = persons.merge(
        homes_kreis[["household_id", "ars5", "kreis_name",
                     "commune_id", "regiostar7", "rs7_label"]],
        on="household_id",
        how="left",
    )

    out = args.analysis_out
    LOGGER.info("Writing intermediate tables + figures to %s", out)

    persons_kreis.to_csv(out / "persons_with_kreis.csv", index=False)

    # --- Demographics + trips + purposes plots (no MiD reference rows). ---
    _plot_demographics(persons_kreis, households, out / "01_demographics.png")
    _plot_trips(trips, out / "02_trips.png")
    activity_purpose_counts, activity_purpose_source = _activity_purpose_counts(
        activities, trips, trips_are_pre_portal, persons["person_id"])
    _plot_purposes(activity_purpose_counts, out / "03_activity_purposes.png")
    _plot_homes_map(homes, activities, kreise, out / "04_homes_map.png")

    # --- Commute distance vs MiD P13. ---
    LOGGER.info("Computing commute distances vs MiD P13")
    # While the portal layer is on, the commute lines come from the pre-portal commutes file (assigned primary
    # locations, far commuters included) when it exists; the activities file lacks the workers whose workplace is
    # an 'outside' stay.
    pre_portal_commute_lines = _read_pre_portal_commute_lines(args.output_dir, args.prefix)
    if pre_portal_commute_lines is not None:
        commute = _commute_distances_from_lines(pre_portal_commute_lines[0], persons_kreis)
        commute_source = "pre_portal_commutes"
    else:
        commute = _commute_distances(activities, homes_kreis, persons_kreis)
        commute_source = "activities_gpkg"
    commute_table_scope = _commute_table_scope(commute, trips, trips_are_pre_portal, commute_source)
    commute_band = _commute_band_table(commute, mid["P13"])
    commute_band.to_csv(out / "commute_bands_vs_p13.csv", index=False)
    _plot_commute_bands(commute_band, out / "05_commute_distance_p13.png")

    mean_syn = commute.groupby("ars5")["distance_km"].mean()
    mean_mid = mid["P13"].set_index("ars5")["mittel"]
    commute_mean = pd.DataFrame(
        {
            "ars5": mean_syn.index,
            "kreis": mean_syn.index.map(ZGB8),
            "mean_synthetic_km": mean_syn.round(2).values,
            "mean_mid_km": mean_mid.reindex(mean_syn.index).round(2).values,
        }
    )
    commute_mean["delta_km"] = (
        commute_mean["mean_synthetic_km"] - commute_mean["mean_mid_km"]
    ).round(2)
    commute_mean.to_csv(out / "commute_mean_vs_p13.csv", index=False)

    # --- Education-trip distance vs MiD Tabelle 43 (per RegioStaR-7, level). ---
    # Validates the realised home->education distances of a finished run against
    # the same per-(RS7, level) targets the education gravity slopes were
    # calibrated to. Skipped if the T43 reference is not present.
    LOGGER.info("Computing education-trip distances vs MiD Tabelle 43")
    t43_raw = _load_t43()
    if t43_raw is not None:
        if pre_portal_commute_lines is not None:
            education = _education_distances_from_lines(pre_portal_commute_lines[1], persons_kreis)
            LOGGER.info("Education tables: home->education distances from the pre-portal commutes")
        else:
            education = _education_distances(activities, homes_kreis, persons_kreis)
            LOGGER.info("Education tables: home->education distances from the activities geopackage")
        # Use the constant detour factor (LEGACY_DETOUR_FACTOR = 1.3) so the
        # validation report is byte-identical to the pre-Tier-3 legacy.
        # The distance-dependent circuity curve is opt-in only (mode="curve").
        education_table = _education_distance_table(
            education, t43_raw, detour_factor=LEGACY_DETOUR_FACTOR
        )
        education_table.to_csv(out / "education_distance_vs_t43.csv", index=False)
    else:
        education_table = pd.DataFrame()

    # --- License rate (KBA) vs MiD P17.1. ---
    # MiD 2023 P17.1 reports licence shares for the population aged 14+
    # (Tabelle A, page 87).  We mirror that base population here even
    # though the synthesis floor is LICENSE_MIN_AGE = 18 (BF17 ignored).
    # Because all 14–17-year-olds are deterministically "nein", the
    # synthetic share is structurally lowered by ~the share of that
    # cohort (~4–5 pp) compared to a 14+ MiD reference that includes
    # ~19 % BF17 holders.  The deviation is reported in summary.md.
    LOGGER.info("Computing license rate vs MiD P17.1 (population 14+)")
    lic_pop = persons_kreis[persons_kreis["age"] >= 14]
    lic_syn = (
        lic_pop.groupby("ars5")["has_driving_license"]
        .apply(_bool_share)
        .rename("synthetic_pct")
    )
    lic_mid = mid["P17_1"].set_index("ars5")["ja"]
    lic_tbl = pd.DataFrame(
        {
            "ars5": lic_syn.index,
            "kreis": lic_syn.index.map(ZGB8),
            "synthetic_pct": lic_syn.round(1).values,
            "mid_pct": lic_mid.reindex(lic_syn.index).round(1).values,
        }
    )
    lic_tbl["delta_pp"] = (
        lic_tbl["synthetic_pct"] - lic_tbl["mid_pct"]
    ).round(1)
    lic_tbl.to_csv(out / "license_vs_p17_1.csv", index=False)
    _plot_license(lic_tbl, out / "06_license_rate.png")

    # --- Employment vs MiD P9. ---
    LOGGER.info("Computing employment rate vs MiD P9")
    work_pop = persons_kreis[persons_kreis["age"].between(15, 74)]
    emp_syn = (
        work_pop.groupby("ars5")["employed"]
        .apply(_bool_share)
        .rename("synthetic_pct")
    )
    p9 = mid["P9"].set_index("ars5")
    emp_mid = (
        p9["vollzeit"].fillna(0)
        + p9["teilzeit"].fillna(0)
        + p9["geringfuegig"].fillna(0)
        + p9["sonstiges"].fillna(0)
        + p9["erwerbstaetig_unspec"].fillna(0)
    )
    emp_tbl = pd.DataFrame(
        {
            "ars5": emp_syn.index,
            "kreis": emp_syn.index.map(ZGB8),
            "synthetic_pct": emp_syn.round(1).values,
            "mid_pct": emp_mid.reindex(emp_syn.index).round(1).values,
        }
    )
    emp_tbl["delta_pp"] = (
        emp_tbl["synthetic_pct"] - emp_tbl["mid_pct"]
    ).round(1)
    emp_tbl.to_csv(out / "employment_vs_p9.csv", index=False)
    _plot_employment(emp_tbl, out / "07_employment_rate.png")

    # --- Per-RegioStaR-7 diagnostic (no MiD reference; descriptive only). ---
    # Aggregates the same KPIs (commute distance, license, employment,
    # PT-subscription) across the seven BMV/BBSR Raumtypen so urban vs
    # rural disparities become visible. The MiD 2023 Großraum-BS report
    # has no RS7 breakdown, so this table compares synthetic shares only.
    rs7_tbl = pd.DataFrame()
    if persons_kreis["regiostar7"].notna().any():
        LOGGER.info("Aggregating KPIs per RegioStaR-7 class")
        commute_rs7 = commute.dropna(subset=["distance_km"]).merge(
            persons_kreis[["person_id", "regiostar7", "rs7_label"]],
            on="person_id", how="left",
        )
        commute_mean_rs7 = (
            commute_rs7.dropna(subset=["regiostar7"])
                       .groupby(["regiostar7", "rs7_label"])["distance_km"]
                       .mean().round(2).rename("mean_commute_km")
        )
        lic_rs7 = (
            lic_pop.dropna(subset=["regiostar7"])
                   .groupby(["regiostar7", "rs7_label"])["has_driving_license"]
                   .apply(_bool_share).round(1).rename("license_pct")
        )
        emp_rs7 = (
            work_pop.dropna(subset=["regiostar7"])
                    .groupby(["regiostar7", "rs7_label"])["employed"]
                    .apply(_bool_share).round(1).rename("employment_pct")
        )
        if "has_pt_subscription" in persons_kreis.columns:
            pt_rs7 = (
                persons_kreis.dropna(subset=["regiostar7"])
                             .groupby(["regiostar7", "rs7_label"])["has_pt_subscription"]
                             .apply(_bool_share).round(1).rename("pt_subscription_pct")
            )
        else:
            pt_rs7 = pd.Series(dtype=float, name="pt_subscription_pct")
        n_rs7 = (
            persons_kreis.dropna(subset=["regiostar7"])
                         .groupby(["regiostar7", "rs7_label"]).size()
                         .rename("n_persons")
        )
        rs7_tbl = (
            pd.concat([n_rs7, commute_mean_rs7, lic_rs7, emp_rs7, pt_rs7], axis=1)
              .reset_index()
              .sort_values("regiostar7")
        )
        rs7_tbl.to_csv(out / "kpis_by_regiostar7.csv", index=False)
        _plot_rs7_kpis(rs7_tbl, out / "08_kpis_by_regiostar7.png")

    # --- Secondary-location success. ---
    valid = activities["geometry"].notna() & ~activities["geometry"].is_empty
    by_purpose = pd.DataFrame(
        {
            "total": activities.groupby("purpose").size(),
            "valid_geom": activities[valid].groupby("purpose").size(),
        }
    ).fillna(0).astype(int)
    by_purpose["success_pct"] = (
        100.0 * by_purpose["valid_geom"] / by_purpose["total"]
    ).round(2)
    by_purpose.to_csv(out / "secondary_success.csv")

    # --- Overall (all-trip) modal split (model-improvement item #10). ---
    # Measures the realised modal split from the MATSim simulation output (the
    # eqasim pipeline trips.csv has no mode).  The all-trip split has NO
    # external reference yet; only the work-commute subset is compared to MiD
    # P12_1.  Skipped entirely when no --sim-cache / no eqasim trip table.
    LOGGER.info("Computing all-trip modal split (sim-cache=%s)", args.sim_cache)
    sim_trips, sim_trips_path = _find_sim_trips(args.sim_cache)
    mode_all_tbl = pd.DataFrame()
    mode_by_purpose_tbl = pd.DataFrame()
    mode_commute_cmp = pd.DataFrame()
    long_distance_block: dict[str, Any] = {}
    if sim_trips is not None:
        long_distance_block = _long_distance_trip_block(sim_trips)
        mode_all_tbl, mode_by_purpose_tbl, mode_commute_cmp = _mode_share_table(
            sim_trips, mid.get("P12_1")
        )
        if not mode_all_tbl.empty:
            mode_all_tbl.to_csv(out / "mode_share_all.csv", index=False)
        if not mode_by_purpose_tbl.empty:
            mode_by_purpose_tbl.to_csv(out / "mode_share_by_purpose.csv", index=False)
        if not mode_commute_cmp.empty:
            mode_commute_cmp.to_csv(out / "mode_share_commute_vs_p12_1.csv", index=False)

    # --- report.json ---
    report = {
        "label": args.label,
        "output_dir": str(args.output_dir),
        "prefix": args.prefix,
        "n_persons": int(len(persons)),
        "n_households": int(len(households)),
        "n_trips": int(len(trips)),
        # With the pre-portal trips in use the activity count is the one derived from them (same definition).
        "n_activities": int(activity_purpose_counts.sum() if trips_are_pre_portal else len(activities)),
        "trips_source": "pre_portal_trips" if trips_are_pre_portal else "trips_csv",
        "activity_purpose_source": activity_purpose_source,
        "commute_table_scope": commute_table_scope,
        "unassigned_homes": int(persons_kreis["ars5"].isna().sum()),
        "trips_per_person": float(round(len(trips) / max(len(persons), 1), 4)),
        "commute_mean_km_synth": dict(
            zip(commute_mean["ars5"], commute_mean["mean_synthetic_km"])
        )
        if not commute_mean.empty
        else {},
        "commute_mean_km_mid": dict(
            zip(commute_mean["ars5"], commute_mean["mean_mid_km"])
        )
        if not commute_mean.empty
        else {},
        "license_pct_synth": dict(zip(lic_tbl["ars5"], lic_tbl["synthetic_pct"])),
        "license_pct_mid": dict(zip(lic_tbl["ars5"], lic_tbl["mid_pct"])),
        "employment_pct_synth": dict(zip(emp_tbl["ars5"], emp_tbl["synthetic_pct"])),
        "employment_pct_mid": dict(zip(emp_tbl["ars5"], emp_tbl["mid_pct"])),
        "secondary_success_pct": by_purpose["success_pct"].to_dict(),
        "education_distance_vs_t43": (
            education_table.to_dict(orient="records")
            if not education_table.empty else []
        ),
        "kpis_by_regiostar7": (
            rs7_tbl.assign(regiostar7=rs7_tbl["regiostar7"].astype(int))
                   .to_dict(orient="records")
            if not rs7_tbl.empty else []
        ),
        # Overall (all-trip) modal split — measurement only, no all-trip
        # reference yet; the work subset is compared to MiD P12_1 separately.
        "mode_share_pct": (
            dict(zip(mode_all_tbl["mode"], mode_all_tbl["share_pct"]))
            if not mode_all_tbl.empty else {}
        ),
        "mode_share_commute_vs_p12_1": (
            mode_commute_cmp.to_dict(orient="records")
            if not mode_commute_cmp.empty else []
        ),
        # Cross-boundary / long-distance trips (touch an outside activity, #442);
        # additive, measurement only (no reference). Empty without a --sim-cache.
        "long_distance_trips": long_distance_block,
        # The simulated trip table both blocks above were read from (gzip or plain, the newer when both exist);
        # None without a --sim-cache or without a table.
        "eqasim_trips_path": str(sim_trips_path) if sim_trips_path is not None else None,
    }

    # --- Optional Monte-Carlo noise-band annotation (issue #126, task 4). ---
    # No-op (returns `report` unchanged) when --noise-bands was not given, so
    # report.json / summary.md stay byte-identical to a run without this flag.
    report = _apply_noise_bands(report, args.noise_bands, out)

    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # --- summary.md ---
    md_lines: list[str] = [
        f"# MiD 2023 validation — {args.label}",
        "",
        f"- Output directory: `{args.output_dir}`",
        f"- Prefix: `{args.prefix}`",
        f"- Persons: {report['n_persons']:,}",
        f"- Households: {report['n_households']:,}",
        f"- Trips: {report['n_trips']:,}  (trips/person = {report['trips_per_person']})",
        f"- Unassigned homes (no Kreis match): {report['unassigned_homes']}",
        "",
        "## Driver license rate vs MiD P17.1 (% with license, age >= 14)",
        "",
        _df_to_markdown(lic_tbl),
        "",
        "_Note:_ MiD P17.1 base population is 14+. The synthesis floor is "
        "`LICENSE_MIN_AGE = 18` (BF17/begleitetes Fahren intentionally "
        "ignored), so the synthetic share is structurally lowered by the "
        "fraction of 14–17-year-olds with a (BF17) licence — about 19 % "
        "of that cohort per the MiD age margin, i.e. ~1 pp on the total.",
        "",
        "## Employment rate vs MiD P9 (% employed, age 15-74)",
        "",
        _df_to_markdown(emp_tbl),
        "",
        "## Mean commute distance vs MiD P13 (km)",
        "",
        _df_to_markdown(commute_mean),
        "",
    ]
    if not education_table.empty:
        md_lines += [
            "## Education-trip distance vs MiD Tabelle 43 "
            "(km, straight-line, per RegioStaR-7 + level)",
            "",
            "_Realised home->education distances of school-age pupils (ages "
            "0-17, the T43 scope) compared to the per-(RS7, level) targets the "
            "education gravity slopes were calibrated to (constant detour factor "
            "1.3). BBS / university pupils are out of T43 scope and not shown._",
            "",
            _df_to_markdown(education_table),
            "",
        ]
    if not rs7_tbl.empty:
        md_lines += [
            "## KPIs per RegioStaR-7 class (synthetic only — no MiD reference)",
            "",
            _df_to_markdown(rs7_tbl),
            "",
        ]
    # Overall (all-trip) modal split — measurement addition (item #10).
    if not mode_all_tbl.empty:
        md_lines += [
            "## Overall (all-trip) modal split — measurement only",
            "",
            "_Realised main-mode share over ALL trips of the run, read from the "
            f"MATSim simulation output (`{sim_trips_path}`). There is currently "
            "**no committed all-trip modal-split reference** for the ZGB region, "
            "so these figures are reported for measurement only and are awaiting "
            "an external SrV-Braunschweig / MiD all-trip modal split. Only the "
            "work-commute subset below is compared to a reference (MiD P12_1)._",
            "",
            _df_to_markdown(mode_all_tbl),
            "",
        ]
        if not mode_by_purpose_tbl.empty:
            md_lines += [
                "### Modal split per following activity purpose (descriptive)",
                "",
                _df_to_markdown(mode_by_purpose_tbl),
                "",
            ]
        if not mode_commute_cmp.empty:
            md_lines += [
                "### Work-commute modal split vs MiD P12_1 (ZGB total)",
                "",
                "_The only referenced modal-split comparison. MiD P12_1 reports "
                "'every mode used per commute' (rows can sum >100 %); the "
                "synthetic column is the simulated MAIN mode, so an exact match "
                "is not expected. car_passenger is folded into Car._",
                "",
                _df_to_markdown(mode_commute_cmp),
                "",
            ]
    if long_distance_block:
        md_lines += [
            "## Cross-boundary / long-distance trips — measurement only",
            "",
            "_Simulated trips with an `outside` activity at one end (portal stays "
            "of residents and in-commuter trips; eqasim-bs#442), counted over the "
            "same trips as the modal-split tables (cutter legs with the pseudo-mode "
            "`outside` are dropped). No reference table exists for this category. "
            "The modal-split tables above are unchanged and still include these "
            "trips._",
            "",
            f"- Trips touching an outside activity: "
            f"{long_distance_block['n_long_distance_trips']:,} of "
            f"{long_distance_block['n_trips_total']:,} "
            f"({long_distance_block['share_pct']} %)",
            f"- Mode share (% of these trips): {long_distance_block['mode_share_pct']}",
            f"- Purpose of the inside end (% of these trips): "
            f"{long_distance_block['inside_purpose_share_pct']}",
            "",
        ]
    (out / "summary.md").write_text("\n".join(md_lines), encoding="utf-8")

    LOGGER.info("Done. Wrote %d files to %s", len(list(out.iterdir())), out)
    return report


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
    )
    args = _parse_args(argv)
    run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
