"""Write a 2025 release of the building work potentials (#709, ADR-0216).

A standalone command, run by hand BEFORE the model. It reads the delivered building potentials
(layer ``buildings`` of ``08_redistribution.gpkg``, read only), gives every municipality its 2025
share of the district total, pins a few evidenced sites and writes a new release into a new
directory. The model reads a release through the existing config key ``building_potentials_path``;
no stage changes. The rules are in ``braunschweig.data.building_potentials_release`` and are meant to
move into the potentials pipeline (``HANDOVER.md`` of every release says so).

Example::

    python scripts/prepare_workplace_potentials.py --release-id 2025a

Every path has a default below ``eqasim-data/data`` of this checkout; pass absolute paths to read the
inputs of another checkout. Helper mode, to find the buildings of a site outline for the pinned-sites
table::

    python scripts/prepare_workplace_potentials.py --list-buildings Standortflaechen.geojson \\
        --site "Nordzucker Werk Clauen"

Outputs in ``--out-dir`` (never overwritten; the directory must not exist): ``workplace_potentials.gpkg``
(layer ``buildings``, every row and column of the delivered layer, only ``assigned_Workers`` changed),
``building_changes.csv``, ``municipality_ledger.csv``, ``zone_sums.csv``, ``pinned_sites_applied.csv``,
``nearest_municipality_buildings.csv``, ``suppressed_cells_ledger.csv``, ``release.json`` and ``HANDOVER.md``. The GeoPackage embeds a write
timestamp, so its hash differs between identical runs; the CSV tables are byte-identical.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from braunschweig import synpp_tokens  # noqa: E402
from braunschweig.data import building_potentials as potentials_stage  # noqa: E402
from braunschweig.data import building_potentials_release as rules  # noqa: E402
from braunschweig.data.census import employees  # noqa: E402
from braunschweig.data.census.suppressed_cells import estimate_suppressed_cells  # noqa: E402

LOG = logging.getLogger("prepare_workplace_potentials")

DATA = REPO_ROOT / "eqasim-data" / "data"
DEFAULT_POTENTIALS = DATA / "braunschweig" / "buildings" / "08_redistribution.gpkg"
DEFAULT_WORKBOOK = DATA / "braunschweig" / "13111-01-03-5.xlsx"
DEFAULT_PRIORS = DATA / "braunschweig" / "svb" / "svb_workplace_suppressed_cell_priors.csv"
DEFAULT_PINNED_SITES = DATA / "braunschweig" / "svb" / "workplace_pinned_sites.csv"
DEFAULT_KREIS_TABLE = DATA / "braunschweig" / "svb" / "etr2025_employed_by_kreis.csv"
# The polygon source of the model itself (stage eqasim_common.data.population.raw, config keys
# germany.population_path and germany.population_source).
DEFAULT_MUNICIPALITIES_ZIP = DATA / "germany" / "vg250-ew_12-31.utm32s.gpkg.ebenen.zip"
DEFAULT_MUNICIPALITIES_MEMBER = "vg250-ew_12-31.utm32s.gpkg.ebenen/vg250-ew_ebenen_1231/DE_VG250.gpkg"
DEFAULT_MUNICIPALITIES_LAYER = "vg250_gem"
DEFAULT_RELEASES_DIR = DATA / "braunschweig" / "buildings" / "releases"
#: The canonical production config: it owns the two bounds of the employees stage that the script applies too.
DEFAULT_PRODUCTION_CONFIG = REPO_ROOT / "configs" / "base_bs.yml"
MAX_ESTIMATED_SHARE_KEY = "braunschweig.employees_max_estimated_weight_share"
MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY = "braunschweig.employees_max_unexplained_residual_share"
#: The defaults the employees stage gives these keys (owned by that module, used when the config lacks a key).
STAGE_BOUND_DEFAULTS = {MAX_ESTIMATED_SHARE_KEY: employees.DEFAULT_MAX_ESTIMATED_WEIGHT_SHARE,
                        MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY: employees.DEFAULT_MAX_UNEXPLAINED_RESIDUAL_SHARE}
#: Reference date of the GENESIS workbook, in one of its header rows ("Stichtag: 30.06.2025").
REFERENCE_DATE_PATTERN = re.compile(r"Stichtag:\s*(\d{2})\.(\d{2})\.(\d{4})")
WORKBOOK_HEADER_ROWS = 8
#: Inputs hashed as committed text (CRLF read as LF, like the stage tokens): one commit, one hash on every OS.
TEXT_INPUT_SUFFIXES = (".csv",)

#: Kreisfreie Staedte and Landkreise of the model region (ZGB, eight districts).
REGION_KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
KREISFREIE_STAEDTE = ("03101", "03102", "03103")

WORK_COLUMN = "assigned_Workers"
BUILDINGS_LAYER = "buildings"
ZONES_LAYER = "zones"
CRS_METRIC = "EPSG:25832"
#: Default of --max-unplaced-share: unplaced municipal targets (municipality with a target but no weighted
#: building) above this share of a district total raise. ASSUMPTION: a bound on how much of a district may
#: be left unplaced, not a literature value; the release files of a run record the rate that run reached.
DEFAULT_MAX_UNPLACED_SHARE = 0.01
#: Default of --max-nearest-municipality-share: more buildings than this share on the nearest-polygon
#: fallback of the building -> municipality join raise. ASSUMPTION: a bound that separates a few buildings
#: outside every polygon from a broken join (CRS or key mismatch), not a literature value.
DEFAULT_MAX_NEAREST_MUNICIPALITY_SHARE = 0.02
TARGET_TOLERANCE_RELATIVE = 1e-6
# Review bounds of the common factor on the free buildings of a municipality (ASSUMPTION: a factor outside
# this range deserves a look; it is a flag for review, not a validity limit).
DEFAULT_FILL_FACTOR_REVIEW_BOUNDS = (0.5, 2.0)
PINNED_COLUMNS = ["site_id", "ags", "building_ids", "headcount", "status",
                  "reference_year", "headcount_unit", "bound", "source", "note",
                  rules.LOWERING_ACCEPTED_COLUMN]
PINNED_STATUSES = ("apply", "review")
#: reference_year holds a four-digit year or stays empty; anything else belongs into the note column.
REFERENCE_YEAR_PATTERN = r"(\d{4})?"
KREIS_TABLE_COLUMNS = ["kreis", "employed_2025", "source"]
KREIS_TOTAL_SOURCES = ("etr2025", "delivered")
RELEASE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def portable_path(path) -> str:
    """Path for the generated files: relative to the repository root (forward slashes) when the file
    lies inside it, otherwise the file name only. The hash identifies a file; the path is a hint, and an
    absolute local path (user name, drive) must not reach a handover."""
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def file_record(path: Path, recorded_path: str = None, as_text: bool = False) -> dict:
    """Path, SHA-256 and size of a file. ``as_text`` hashes it as committed text
    (``synpp_tokens.text_file_sha256``: CRLF read as LF), so a Windows and a Linux checkout of one commit
    record one hash; ``sha256_basis`` says which hash it is."""
    record = {"path": recorded_path or portable_path(path),
              "sha256": synpp_tokens.text_file_sha256(path) if as_text else file_sha256(path),
              "size_bytes": Path(path).stat().st_size}
    if as_text:
        record["sha256_basis"] = "text, CRLF read as LF"
    return record


def _require_file(path: Path, what: str) -> Path:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"{what} not found: {path}")
    return path


#: The code that shapes a release: the script, its rules, the employee reader with its estimator and the
#: loader the release must reopen with. script_commit() reports whether any of them differs from the commit.
CODE_PATHS = ("scripts/prepare_workplace_potentials.py", "braunschweig/data/building_potentials_release.py",
              "braunschweig/data/census/employees.py", "braunschweig/data/census/suppressed_cells.py",
              "braunschweig/data/building_potentials.py")


def production_config_value(key: str, config_path: Path = DEFAULT_PRODUCTION_CONFIG) -> tuple[float, str]:
    """Value of a bound of the employees stage in the base production config, and where it came from.

    Reads only the ``config`` section of ``config_path`` itself, never a run overlay: an overlay in
    ``configs/overlays/`` next to it (``config_path.parent / "overlays"``) that sets ``key`` raises, because
    the value a run would use then depends on the overlay and the script cannot know which run is meant
    (pass the flag instead). A config without the key gives the stage's own default (``STAGE_BOUND_DEFAULTS``,
    the constants of ``braunschweig.data.census.employees``), logged as a warning and named in the returned
    source.
    """
    with open(_require_file(config_path, "production config"), encoding="utf-8") as handle:
        config = (yaml.safe_load(handle) or {}).get("config") or {}
    overlays = sorted((Path(config_path).parent / "overlays").glob("*.yml"))
    setting = [overlay.name for overlay in overlays
               if key in ((yaml.safe_load(overlay.read_text(encoding="utf-8")) or {}).get("config") or {})]
    if setting:
        raise ValueError(f"{key} is set by the overlays {setting} of {config_path}; this script reads only the "
                         f"base config, so it cannot know which value a run uses. Pass the bound on the command "
                         f"line (--max-estimated-share / --max-unexplained-residual-share) or remove it there.")
    if key in config:
        return float(config[key]), f"{portable_path(config_path)}: {key}"
    LOG.warning("%s not set in the config section of %s: the default of the employees stage (%s) applies",
                key, config_path, STAGE_BOUND_DEFAULTS[key])
    return float(STAGE_BOUND_DEFAULTS[key]), f"default of braunschweig.data.census.employees ({key} not in " \
                                             f"{portable_path(config_path)})"


def script_commit() -> tuple[str, bool]:
    """Commit of this checkout and whether a file of ``CODE_PATHS`` differs from it (untracked counts).

    Returns ('unknown', False) and logs a warning when git is not available.
    """
    try:
        commit = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], check=True,
                                capture_output=True, text=True).stdout.strip()
        modified = bool(subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--porcelain", "--", *CODE_PATHS],
                                       check=True, capture_output=True, text=True).stdout.strip())
        return commit, modified
    except (OSError, subprocess.CalledProcessError) as error:
        LOG.warning("script commit unknown (git failed: %s); release.json records 'unknown'", error)
        return "unknown", False


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #

class MunicipalEmployees(NamedTuple):
    """Result of :func:`read_municipal_employees`."""

    frame: pd.DataFrame  # ags, kreis, weight (int), estimated (bool)
    ledger: pd.DataFrame  # one row per estimated cell (suppressed_cells.LEDGER_COLUMNS)
    reference_date: str  # ISO date of the workbook's "Stichtag"
    estimated: dict  # counts and share of the estimated weight, with the bound applied


def read_reference_date(workbook: Path) -> str:
    """ISO reference date of a GENESIS workbook from its header rows ("Stichtag: 30.06.2025"); raises
    unless exactly one date is found."""
    header = pd.read_excel(workbook, header=None, nrows=WORKBOOK_HEADER_ROWS)
    dates = {f"{m.group(3)}-{m.group(2)}-{m.group(1)}" for value in header.to_numpy().ravel()
             if isinstance(value, str) for m in REFERENCE_DATE_PATTERN.finditer(value)}
    if len(dates) != 1:
        raise ValueError(f"{workbook}: expected one reference date ('Stichtag: DD.MM.YYYY') in the first "
                         f"{WORKBOOK_HEADER_ROWS} rows, found {sorted(dates) or 'none'}")
    return dates.pop()


def read_municipal_employees(workbook: Path, priors: Path, kreise=REGION_KREISE, max_estimated_share: float = None,
                             max_unexplained_residual_share: float = None) -> MunicipalEmployees:
    """Employees at the workplace per municipality, suppressed cells filled (ADR-0215).

    ``frame`` columns: ``ags`` (8-digit), ``kreis`` (5-digit), ``weight`` (int) and ``estimated`` (bool, True
    for a cell filled from the district residual). Only the municipalities of the Kreise ``kreise`` (default:
    the eight districts of the model region; another Kreis raises, because which 5-digit rows are kreisfreie
    Staedte is known only for these). The two bounds of the employees stage apply as in the stage; ``None``
    takes the value of the production config (``production_config_value``).
    """
    unknown = sorted(set(kreise) - set(REGION_KREISE))
    if unknown:
        raise ValueError(f"Kreise {unknown} are not districts of the model region {list(REGION_KREISE)}: the script "
                         f"knows which of those are kreisfreie Staedte (KREISFREIE_STAEDTE) and no other; extend "
                         f"both constants to read another Kreis")
    if max_estimated_share is None:
        max_estimated_share, _source = production_config_value(MAX_ESTIMATED_SHARE_KEY)
    if max_unexplained_residual_share is None:
        max_unexplained_residual_share, _source = production_config_value(MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY)
    scope = set(kreise)
    workbook = _require_file(workbook, "GENESIS 13111-01-03-5 workbook")
    reference_date = read_reference_date(workbook)
    raw = pd.read_excel(workbook, header=None, skiprows=WORKBOOK_HEADER_ROWS, names=employees.COLUMN_NAMES)
    valid_gemeinde_ags = {kreis + "000" for kreis in KREISFREIE_STAEDTE if kreis in scope}
    municipal, district_totals = employees.read_municipal_rows(raw, scope, valid_gemeinde_ags)
    prior_table = pd.read_csv(_require_file(priors, "suppressed-cell priors table"), dtype={"ags": str})
    municipal, ledger = estimate_suppressed_cells(
        municipal, district_totals, prior_table,
        unexplained_residual_raise_fraction=max_unexplained_residual_share)
    estimated = employees.check_estimated_weight_share(municipal, max_estimated_share)
    out = pd.DataFrame({"ags": municipal["ags"], "kreis": municipal["ags"].str[:5],
                        "weight": municipal["value"].astype("int64"), "estimated": municipal["estimated"]})
    LOG.info("municipal employees (reference date %s): %d rows, sum %d, %d estimated suppressed cells",
             reference_date, len(out), int(out["weight"].sum()), int(out["estimated"].sum()))
    return MunicipalEmployees(out, ledger, reference_date, estimated)


def read_municipal_polygons(zip_path: Path, member: str, layer: str, kreise) -> gpd.GeoDataFrame:
    """Municipal polygons of the model (VG250 archive) in EPSG:25832, columns ``ags`` and ``municipality_name``.

    ``ags = ARS[:5] + ARS[9:]``; ``municipality_name`` is the ``GEN`` attribute (one name per AGS after
    the dissolve).
    """
    with zipfile.ZipFile(_require_file(zip_path, "municipal polygon archive")) as archive:
        if member not in archive.namelist():
            raise ValueError(f"member '{member}' not in {zip_path}")
        # Read from a real file: GDAL warns about the in-memory name of a GeoPackage read from a stream.
        with tempfile.TemporaryDirectory() as scratch, archive.open(member) as handle:
            local = Path(scratch) / "municipalities.gpkg"
            local.write_bytes(handle.read())
            polygons = gpd.read_file(local, layer=layer)
    for column in ("ARS", "GEN"):
        if column not in polygons.columns:
            raise ValueError(f"layer '{layer}' of {zip_path}:{member} has no {column} column")
    if polygons.crs is None or polygons.crs.to_epsg() != 25832:
        raise ValueError(f"municipal polygons are in CRS {polygons.crs}; expected {CRS_METRIC} "
                         f"(no silent reprojection)")
    ars = polygons["ARS"].astype(str)
    malformed = ars[~ars.str.fullmatch(r"\d{12}")]
    if len(malformed):
        raise ValueError(f"ARS must be 12 digits in every polygon of the municipal layer; "
                         f"{len(malformed)} are not, first: {malformed.head(5).tolist()}")
    polygons["ags"] = ars.str[:5] + ars.str[9:]
    polygons = polygons[polygons["ags"].str[:5].isin(set(kreise))]
    if polygons.empty:
        raise ValueError(f"no municipal polygon in the Kreise {sorted(kreise)}")
    dissolved = polygons[["ags", "GEN", "geometry"]].rename(columns={"GEN": "municipality_name"}).dissolve(
        by="ags", as_index=False, aggfunc="first")
    LOG.info("municipal polygons: %d rows -> %d municipalities (dissolved by AGS)", len(polygons),
             len(dissolved))
    return dissolved


def read_kreis_totals_table(path: Path) -> pd.Series:
    table = pd.read_csv(_require_file(path, "district totals table"), dtype={"kreis": str})
    missing = [c for c in KREIS_TABLE_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"district totals table {path} lacks columns {missing}")
    if table["kreis"].duplicated().any():
        raise ValueError(f"district totals table {path} repeats a Kreis")
    if not (table["employed_2025"] > 0).all():
        raise ValueError(f"district totals table {path} holds a total that is not positive")
    return pd.Series(table["employed_2025"].astype(float).to_numpy(), index=table["kreis"].to_numpy())


def read_pinned_sites(path: Path) -> pd.DataFrame:
    table = pd.read_csv(_require_file(path, "pinned-sites table"), dtype=str, keep_default_na=False)
    missing = [c for c in PINNED_COLUMNS if c not in table.columns]
    if missing:
        raise ValueError(f"pinned-sites table {path} lacks columns {missing}")
    if table["site_id"].duplicated().any():
        raise ValueError(f"pinned-sites table {path}: duplicate site_id "
                         f"{sorted(table.loc[table['site_id'].duplicated(), 'site_id'])}")
    bad = sorted(set(table["status"]) - set(PINNED_STATUSES))
    if bad:
        raise ValueError(f"pinned-sites table {path}: status must be one of {PINNED_STATUSES}, got {bad}")
    bad_year = table[~table["reference_year"].str.fullmatch(REFERENCE_YEAR_PATTERN)]
    if len(bad_year):
        raise ValueError(f"pinned-sites table {path}: reference_year must be a four-digit year or empty "
                         f"(put other text into note); sites {sorted(bad_year['site_id'])}: "
                         f"{bad_year['reference_year'].tolist()}")
    # The exception mark means something only on an applied lower-bound row; anywhere else it is a slip.
    marked = table[rules.LOWERING_ACCEPTED_COLUMN]
    bad_mark = table[~marked.isin(("", rules.LOWERING_ACCEPTED))
                     | ((marked == rules.LOWERING_ACCEPTED)
                        & ~((table["status"] == "apply") & (table["bound"] == rules.BOUND_LOWER)))]
    if len(bad_mark):
        raise ValueError(f"pinned-sites table {path}: {rules.LOWERING_ACCEPTED_COLUMN} must be empty or "
                         f"'{rules.LOWERING_ACCEPTED}', and '{rules.LOWERING_ACCEPTED}' only on a row with status "
                         f"apply and bound '{rules.BOUND_LOWER}'; sites {sorted(bad_mark['site_id'])}")
    table["headcount"] = pd.to_numeric(table["headcount"].replace("", np.nan), errors="raise")
    return table


def read_delivered_buildings(path: Path) -> gpd.GeoDataFrame:
    buildings = gpd.read_file(_require_file(path, "delivered potentials"), layer=BUILDINGS_LAYER)
    if buildings.crs is None or buildings.crs.to_epsg() != 25832:
        raise ValueError(f"{path} is in CRS {buildings.crs}; expected {CRS_METRIC}")
    for column in ("building_id", "zone_no", WORK_COLUMN):
        if column not in buildings.columns:
            raise ValueError(f"layer '{BUILDINGS_LAYER}' of {path} has no column {column}")
    ids = buildings["building_id"]
    if ids.isna().any() or not ids.is_unique:
        raise ValueError(f"building ids must be unique and not missing in the delivered layer: "
                         f"{int(ids.isna().sum())} missing, {int(ids.duplicated(keep=False).sum())} rows share "
                         f"an id, first: {ids[ids.duplicated(keep=False)].unique()[:5].tolist()}")
    weight = pd.to_numeric(buildings[WORK_COLUMN], errors="raise").astype(float)
    if not np.isfinite(weight).all() or (weight < 0).any():
        raise ValueError(f"{WORK_COLUMN} of the delivered layer must be finite and not negative")
    buildings[WORK_COLUMN] = weight
    return buildings


class Location(NamedTuple):
    """Result of :func:`locate_buildings`: ``ags`` and ``nearest`` are indexed like the buildings."""

    ags: pd.Series
    nearest: pd.Series  # True where the building lay in no polygon and took the nearest one
    n_primary: int
    n_fallback: int


def locate_buildings(buildings: gpd.GeoDataFrame, polygons: gpd.GeoDataFrame) -> Location:
    """AGS per building, which buildings sit on the fallback, and the primary and fallback counts.

    Point in polygon of the representative point (primary), nearest polygon as the fallback. Reuses
    ``braunschweig.data.building_potentials.assign_commune`` and logs primary and fallback. The caller
    bounds the fallback (``check_nearest_municipality_share``).
    """
    zones = polygons.rename(columns={"ags": "commune_id"})[["commune_id", "geometry"]]
    located, primary, fallback = potentials_stage.assign_commune(
        buildings[["building_id", "geometry"]].copy(), zones)
    total = primary + fallback
    LOG.info("[building -> municipality] primary %d/%d (%.1f%%), fallback nearest %d (%.1f%%)", primary,
             total, 100.0 * primary / total if total else 0.0, fallback,
             100.0 * fallback / total if total else 0.0)
    ags = located.set_index("building_id")["commune_id"].reindex(buildings["building_id"])
    if ags.isna().any():
        raise RuntimeError(f"{int(ags.isna().sum())} buildings have no municipality")
    # assign_commune returns counts only: find the fallback buildings with the same point-in-polygon test
    # and check that both agree, so the listed buildings are exactly the counted ones.
    points = buildings[["building_id"]].copy()
    points["geometry"] = buildings.geometry.representative_point()
    inside = gpd.sjoin(gpd.GeoDataFrame(points, geometry="geometry", crs=buildings.crs),
                       polygons[["geometry"]], how="inner", predicate="within")
    nearest = ~buildings["building_id"].isin(set(inside["building_id"]))
    if int(nearest.sum()) != fallback:
        raise RuntimeError(f"the fallback buildings found here ({int(nearest.sum())}) differ from the "
                           f"count of assign_commune ({fallback})")
    return Location(pd.Series(ags.to_numpy(), index=buildings.index, name="ags"),
                    pd.Series(nearest.to_numpy(), index=buildings.index, name="nearest"), primary, fallback)


def check_nearest_municipality_share(n_primary: int, n_fallback: int, fallback_weight: float,
                                     total_weight: float, maximum_share: float) -> tuple[float, float]:
    """Raise when more than ``maximum_share`` of the buildings, or of the work weight, sit on the fallback.

    A high share almost always means a broken point-in-polygon join (CRS or key mismatch), not a few
    buildings outside every polygon; the weight is bounded too because a count share can stay small
    while the fallback buildings carry a large workplace. Returns ``(count_share, weight_share)``.
    """
    total = n_primary + n_fallback
    count_share = n_fallback / total if total else 0.0
    weight_share = fallback_weight / total_weight if total_weight else 0.0
    for what, share, detail in (("buildings", count_share, f"{n_fallback} of {total} buildings"),
                                ("work weight", weight_share,
                                 f"{fallback_weight:.1f} of {total_weight:.1f} work weight")):
        if share > maximum_share:
            raise RuntimeError(
                f"{detail} ({100 * share:.1f}% of the {what}) were assigned to the nearest municipal "
                f"polygon instead of the one containing them, above the bound of {100 * maximum_share:.1f}% "
                f"(--max-nearest-municipality-share); check the CRS and the keys of the municipal polygons.")
    return count_share, weight_share


def check_district_totals_reconcile(kreis_totals: pd.Series, kreise, weight_after_by_kreis: pd.Series,
                                    unplaced_by_kreis: pd.Series) -> None:
    """Raise unless every requested district with a positive total holds it, placed or reported unplaced.

    For every Kreis of ``kreise`` with a positive entry in ``kreis_totals``: the building weights after the
    release plus the explicitly unplaced target (status ``no_building``) must equal the district total within
    ``TARGET_TOLERANCE_RELATIVE``. A district whose municipalities all lack a positive municipal value keeps
    only its ``no_total`` weight, so the rest of its total would vanish from the release without this check.
    """
    gaps = {}
    for kreis in sorted(set(kreise) & set(kreis_totals.index)):
        total = float(kreis_totals[kreis])
        if total <= 0:
            continue
        after = float(weight_after_by_kreis.get(kreis, 0.0))
        unplaced = float(unplaced_by_kreis.get(kreis, 0.0))
        if abs(after + unplaced - total) > TARGET_TOLERANCE_RELATIVE * total:
            gaps[kreis] = (total, after, unplaced)
    if gaps:
        raise RuntimeError(
            "district totals not reconciled (weight after the release plus unplaced target differs from the "
            "district total; a district without a positive municipal value cannot place its total): "
            + "; ".join(f"Kreis {k}: total {t:,.2f}, weight after {a:,.2f}, unplaced {u:,.2f}"
                        for k, (t, a, u) in gaps.items()))


# --------------------------------------------------------------------------- #
# Helper mode
# --------------------------------------------------------------------------- #

def list_buildings(outline_file: Path, site: str, buildings: gpd.GeoDataFrame,
                   ags: pd.Series) -> pd.DataFrame:
    """Positive-weight buildings whose representative point lies in the outline(s) named ``site``."""
    outlines = gpd.read_file(_require_file(outline_file, "outline file"))
    if "Standort" not in outlines.columns:
        raise ValueError(f"{outline_file} has no column 'Standort' (the site name)")
    chosen = outlines[outlines["Standort"] == site]
    if chosen.empty:
        raise ValueError(f"site '{site}' not in {outline_file}; available: {sorted(outlines['Standort'])}")
    if chosen.crs is None:
        raise ValueError(f"{outline_file} has no CRS")
    # The outlines come in WGS84; the metric work is in EPSG:25832 (explicit reprojection).
    area = shapely.make_valid(chosen.to_crs(CRS_METRIC).geometry.union_all())
    points = buildings.geometry.representative_point()
    inside = points.within(area) & (buildings[WORK_COLUMN] > 0)
    out = pd.DataFrame({"building_id": buildings.loc[inside, "building_id"],
                        "ags": ags[inside], "weight": buildings.loc[inside, WORK_COLUMN]})
    return out.sort_values("building_id").reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Release
# --------------------------------------------------------------------------- #

def _integer_fields_as_nullable(frame: gpd.GeoDataFrame, delivered_path: Path) -> gpd.GeoDataFrame:
    """Keep integer fields integer on writing: pandas reads an integer field with NULLs as float."""
    info = pyogrio.read_info(delivered_path, layer=BUILDINGS_LAYER)
    for name, dtype in zip(info["fields"], info["dtypes"]):
        if str(dtype).startswith("int") and name in frame.columns and frame[name].dtype.kind == "f":
            frame[name] = frame[name].astype("Int64")
    return frame


def _district_table(delivered_by_kreis, kreis_used, no_total_weight, after_by_kreis, unplaced) -> pd.DataFrame:
    kreise = sorted(set(delivered_by_kreis.index))
    return pd.DataFrame({
        "kreis": kreise,
        "district_total_used": [float(kreis_used.get(k, np.nan)) for k in kreise],
        "delivered_weight_before": [float(delivered_by_kreis[k]) for k in kreise],
        "no_total_weight_kept": [float(no_total_weight.get(k, 0.0)) for k in kreise],
        "unplaced_target": [float(unplaced.get(k, 0.0)) for k in kreise],
        "weight_after": [float(after_by_kreis.get(k, 0.0)) for k in kreise],
    })


def _zones_without_target(delivered_path: Path, buildings: pd.DataFrame, municipal_targets: pd.DataFrame):
    """Zones with a delivered work target of zero in a municipality that has employees; None without layer."""
    layers = [name for name, _kind in pyogrio.list_layers(delivered_path)]
    if ZONES_LAYER not in layers:
        return None
    zones = pyogrio.read_dataframe(delivered_path, layer=ZONES_LAYER, read_geometry=False)
    needed = {"NO", "NAME", "target_Workers"}
    if not needed <= set(zones.columns):
        return None
    in_zone = buildings.dropna(subset=["zone_no"])
    municipality = (in_zone.groupby(["zone_no", "ags"]).size().reset_index(name="n")
                    .sort_values(["zone_no", "n", "ags"], ascending=[True, False, True])
                    .drop_duplicates("zone_no").set_index("zone_no")["ags"])
    zones = zones[zones["target_Workers"] == 0].copy()
    zones["ags"] = zones["NO"].map(municipality)
    has_target = set(municipal_targets["ags"])
    zones = zones[zones["ags"].isin(has_target)]
    return zones[["NO", "NAME", "ags"]].sort_values("NO").reset_index(drop=True)


def fill_factor_flags(scale_free: pd.Series, low: float, high: float) -> pd.Series:
    """Flag text per municipality: ``below_<low>``, ``above_<high>`` or empty (no factor, or inside the bounds)."""
    flags = pd.Series("", index=scale_free.index, dtype=object)
    flags[scale_free < low] = f"below_{low:g}"
    flags[scale_free > high] = f"above_{high:g}"
    return flags


def _md_table(frame: pd.DataFrame, floats: str = "{:,.1f}") -> str:
    if frame.empty:
        return "(none)\n"
    cells = frame.copy()
    for column in cells.columns:
        if cells[column].dtype.kind == "f":
            cells[column] = cells[column].map(lambda v: "" if pd.isna(v) else floats.format(v))
    lines = ["| " + " | ".join(cells.columns) + " |", "|" + "|".join("---" for _ in cells.columns) + "|"]
    for row in cells.itertuples(index=False):
        lines.append("| " + " | ".join(str(v).replace("|", "/") for v in row) + " |")
    return "\n".join(lines) + "\n"


def _handover(context: dict) -> str:
    p = context["parameters"]
    applied = context["pinned_applied"]
    review = context["pinned"][context["pinned"]["status"] == "review"]
    zones = context["zones_without_target"]
    if zones is None:
        zone_text = "The delivered file has no usable `zones` layer; this check was not run.\n"
    else:
        zone_text = (f"{len(zones)} zones have a delivered work target of zero although the municipality "
                     f"of their buildings has employees (the delivered file gives these zones no work "
                     f"target):\n\n"
                     + _md_table(zones.head(60)))
        if len(zones) > 60:
            zone_text += f"\n(first 60 of {len(zones)}; the full set follows from the `zones` layer)\n"
    ledger = context["ledger"]
    problems = ledger[ledger["status"] != rules.STATUS_OK][
        ["ags", "municipality_name", "weight_before", "target", "status"]]
    flagged = ledger[ledger["fill_factor_flag"] != ""][
        ["ags", "municipality_name", "scale_free", "target", "weight_before", "fill_factor_flag"]]
    no_total_areas = ledger[ledger["status"] == rules.STATUS_NO_TOTAL][
        ["ags", "municipality_name", "weight_before"]]
    fill_bounds = tuple(context["fill_factor_review_bounds"])
    n_primary, n_fallback = context["join_counts"]
    n_total = n_primary + n_fallback
    nearest = context["nearest"]
    etr_note = ""
    if context["kreis_totals"] == "etr2025":
        etr_note = (" The weight taken off is a weight of the delivered file while the total is an ETR count, so\n"
                    "   the subtraction mixes the two universes (ASSUMPTION: they are comparable, ADR-0216); the\n"
                    "   amounts per district are the column `no_total_weight_kept` of the district table below.")
    return f"""# Handover: workplace potentials, release {p['release_id']}

Generated by `scripts/prepare_workplace_potentials.py` (commit `{context['commit']}`, rule code
modified since that commit: {context['dirty']}) on {context['created_utc']}. The rules below belong into the potentials
pipeline: until it delivers them itself, this script is an interim layer on top of the delivered file.
Only `{WORK_COLUMN}` of layer `{BUILDINGS_LAYER}` differs from the delivered file; every other column and
row is identical. Weights are the model's relative work potentials.

## Rules in plain words

1. Every building gets a municipality: point in polygon of its representative point in the municipal
   polygons, the nearest polygon where the point lies in none. In this run {n_primary} of {n_total} buildings
   lay inside a polygon and {n_fallback} ({100.0 * n_fallback / n_total if n_total else 0.0:.2f}%) were assigned to
   the nearest polygon; they carry {nearest['work_weight']:,.1f} of the delivered work weight
   ({100.0 * nearest['work_weight_share']:.2f}%) and are listed in `nearest_municipality_buildings.csv`. The bound
   on both shares is {p['max_nearest_municipality_share']} (an assumption; more raises).
2. Municipal employees: employees at the workplace per municipality from the GENESIS workbook (reference
   date {context['employees'].reference_date}, read from the workbook); suppressed cells are estimated from the
   district residual (ADR-0215). In this run {context['employees'].estimated['cells_estimated']} cells were
   estimated, {context['employees'].estimated['estimated_weight']:,.0f} of
   {context['employees'].estimated['in_scope_weight']:,.0f} employees
   ({100.0 * context['employees'].estimated['estimated_share']:.2f}%; bound {p['max_estimated_share']}, from
   {context['bounds_source']['max_estimated_share']}; the bound on an unexplained district residual is
   {p['max_unexplained_residual_share']}, from {context['bounds_source']['max_unexplained_residual_share']});
   `suppressed_cells_ledger.csv` lists them, and `municipality_ledger.csv` gives every
   municipality its employee count (`employees`) and whether it is an estimate (`is_estimated`).
3. District total ({p['kreis_totals']}): `{context['kreis_totals_note']}`. The delivered weight of
   municipalities without a municipal value (unincorporated areas, value `-` or no row; status
   `no_total`) is taken off the district total first, and those buildings keep their weight.{etr_note}
4. Municipal target = district total (after step 3) x municipal employees / sum of the municipal
   employees of the district.
5. Pinned sites (table below, status `apply`): a site gets `min(headcount, {p['max_site_share']} x target
   of its municipality)`, split over its buildings in proportion to their previous weight (equally when all
   are zero). A site whose headcount is a lower bound (column `bound`) must not end below it, nor below its
   delivered weight unless its row carries `{rules.LOWERING_ACCEPTED}` in `{rules.LOWERING_ACCEPTED_COLUMN}` (the
   exception of ADR-0216); the script stops for review otherwise.
6. Every other building of a municipality is multiplied by one common factor so that the municipality sums
   to its target. A municipality with a target but no building of positive weight stays empty
   (status `no_building`); its target is reported and not placed.

ASSUMPTION: a reported headcount of a pinned site is comparable with the municipal target (a count of employed
persons when the district totals are ETR, a weight of the delivered file when they are the delivered sums);
full-time equivalents and lower bounds are taken as stated in the table (ADR-0216).

Effect on the model: the district totals of a release change no model result by themselves, except in two places
(ADR-0216). (a) Pinned sites: a site takes a fixed headcount while the municipal target scales with the district
total, so the share of the site inside its municipality depends on the district total. (b) The weight kept in
`no_total` areas: it stays at its delivered value while the rest of its Kreis scales with the district total, and
the workplaces of in-commuters are drawn with the weights normalised over the whole destination Kreis, so the
share of a `no_total` area in that draw depends on the district total.

## Parameters

{_md_table(pd.DataFrame({'parameter': list(p), 'value': [str(v) for v in p.values()]}))}
## Totals per district, before and after

{_md_table(context['districts'], '{:,.1f}')}
Unplaced targets: {context['unplaced_total']:,.1f}; municipalities `no_total`: {context['n_no_total']},
`no_building`: {context['n_no_building']}.

{_md_table(problems)}
## Pinned sites applied

{_md_table(applied)}
## Sites with status review (not applied)

{_md_table(review[['site_id', 'ags', 'municipality_name', 'headcount', 'headcount_unit', 'reference_year', 'bound', 'note', 'source']], '{:,.0f}')}
## Zones whose delivered work target is zero

{zone_text}
## Fill factors for review and areas without a total

Every municipality with status `ok` meets its work total (checked after the build, relative tolerance
{TARGET_TOLERANCE_RELATIVE}). The common factor on its free buildings (`scale_free`) is flagged in
`fill_factor_flag` of `municipality_ledger.csv` when it lies outside {fill_bounds[0]:g} to {fill_bounds[1]:g}
(`--fill-factor-review-bounds`; a review flag, not an error). {len(flagged)} flagged:

{_md_table(flagged)}
Areas with status `no_total` (unincorporated areas without a municipal statistic) keep their delivered
weight: {len(no_total_areas)} listed.

{_md_table(no_total_areas)}
## Files

`workplace_potentials.gpkg` (the release), `building_changes.csv`, `municipality_ledger.csv`,
`zone_sums.csv` (per zone, for the pipeline author), `pinned_sites_applied.csv`,
`nearest_municipality_buildings.csv`, `suppressed_cells_ledger.csv` (the estimated municipal cells),
`release.json` (inputs, outputs, hashes, counts).

`workplace_potentials.gpkg` embeds a write timestamp, so its hash differs between identical runs; the CSV
tables are the reproducible part (identical inputs give identical bytes).
"""


def run_release(args: argparse.Namespace, *, published_dir: Path = None,
                published_potentials: Path = None, published_pinned_sites: Path = None) -> Path:
    """Build a release. A caller staging an enclosing release can supply the final paths of the inputs it
    staged (the potentials and a merged pinned-sites table), which the release records instead of the staging ones."""
    out_dir = Path(args.out_dir)
    if out_dir.exists():
        raise FileExistsError(f"output directory exists: {out_dir}; a release is never overwritten "
                              f"(choose a new --release-id or --out-dir)")
    if not RELEASE_ID_PATTERN.match(args.release_id):
        raise ValueError(f"release id '{args.release_id}' must match {RELEASE_ID_PATTERN.pattern}")
    if args.kreis_totals not in KREIS_TOTAL_SOURCES:
        raise ValueError(f"--kreis-totals must be one of {KREIS_TOTAL_SOURCES}")
    if not 0 < args.max_site_share <= 1:
        raise ValueError("--max-site-share must be in (0, 1]")
    bounds_source = {}
    for name, key in (("max_estimated_share", MAX_ESTIMATED_SHARE_KEY),
                      ("max_unexplained_residual_share", MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY)):
        if getattr(args, name) is None:
            value, bounds_source[name] = production_config_value(key, args.production_config)
            setattr(args, name, value)
        else:
            bounds_source[name] = "a command-line override"
    for name in ("max_unplaced_share", "max_nearest_municipality_share", "max_estimated_share",
                 "max_unexplained_residual_share"):
        if not 0 <= getattr(args, name) <= 1:
            raise ValueError(f"--{name.replace('_', '-')} must be in [0, 1]")
    kreise = tuple(args.kreise)
    for path, what in ((args.potentials, "delivered potentials"), (args.employees_workbook, "employees workbook"),
                       (args.suppressed_priors, "suppressed-cell priors"), (args.pinned_sites, "pinned-sites table"),
                       (args.municipalities_zip, "municipal polygon archive")):
        _require_file(path, what)
    if args.kreis_totals == "etr2025":
        _require_file(args.kreis_totals_table, "district totals table")
    started = datetime.datetime.now(datetime.timezone.utc)

    delivered = read_delivered_buildings(args.potentials)
    polygons = read_municipal_polygons(args.municipalities_zip, args.municipalities_member,
                                       args.municipalities_layer, kreise)
    location = locate_buildings(delivered, polygons)
    # The join keys live beside the delivered frame, never in it: a supplier column named like them must
    # reach the release unchanged.
    building_ags = location.ags
    building_kreis = building_ags.str[:5]
    fallback_weight = float(delivered.loc[location.nearest, WORK_COLUMN].sum())
    total_weight = float(delivered[WORK_COLUMN].sum())
    check_nearest_municipality_share(location.n_primary, location.n_fallback, fallback_weight, total_weight,
                                     args.max_nearest_municipality_share)
    nearest = {"buildings": int(location.n_fallback), "work_weight": fallback_weight,
               "work_weight_share": fallback_weight / total_weight if total_weight else 0.0,
               "file": "nearest_municipality_buildings.csv"}
    LOG.info("delivered: %d buildings, work weight %.2f", len(delivered), delivered[WORK_COLUMN].sum())

    municipal_employees = read_municipal_employees(
        args.employees_workbook, args.suppressed_priors, kreise=kreise, max_estimated_share=args.max_estimated_share,
        max_unexplained_residual_share=args.max_unexplained_residual_share)
    svb = municipal_employees.frame
    if svb["ags"].duplicated().any():
        raise RuntimeError(f"duplicate municipality in the municipal employees: "
                           f"{sorted(svb.loc[svb['ags'].duplicated(), 'ags'].unique())}")
    # A municipality without a positive municipal value has no share to distribute by (value "-" is a
    # disclosed zero): its buildings keep their weight and it is listed as no_total.
    svb_valid = svb[svb["weight"] > 0].copy()
    LOG.info("municipal values: %d with a positive value, %d zero or missing (no_total if they hold weight)",
             len(svb_valid), len(svb) - len(svb_valid))

    weight_by_ags = delivered[WORK_COLUMN].groupby(building_ags).sum()
    # Every municipality that holds a building and has no positive municipal value is no_total, also one whose
    # buildings all have weight 0 (it takes nothing off the district total): the same set as the ledger's.
    no_total_ags = sorted(a for a in weight_by_ags.index if a not in set(svb_valid["ags"]))
    no_total_by_kreis = weight_by_ags[no_total_ags].groupby(lambda a: a[:5]).sum()
    delivered_by_kreis = delivered[WORK_COLUMN].groupby(building_kreis).sum()
    if args.kreis_totals == "etr2025":
        kreis_totals = read_kreis_totals_table(args.kreis_totals_table)
        totals_note = f"ETR 2025 employed persons per Kreis ({portable_path(args.kreis_totals_table)})"
    else:
        kreis_totals = delivered_by_kreis.copy()
        totals_note = "sums of the delivered weights per Kreis"
    # Total to distribute per Kreis: the district total less the delivered weight that stays untouched.
    distributable = kreis_totals - no_total_by_kreis.reindex(kreis_totals.index).fillna(0.0)
    in_use = distributable.reindex(sorted(set(svb_valid["kreis"]) & set(distributable.index)))
    if (in_use <= 0).any():
        raise RuntimeError(f"district total not positive after taking off the no_total weight: "
                           f"{in_use[in_use <= 0].to_dict()}")

    targets = rules.municipal_targets(svb_valid, distributable)
    pinned = read_pinned_sites(args.pinned_sites)
    work = pd.DataFrame({"building_id": delivered["building_id"], "ags": building_ags, "kreis": building_kreis,
                         "zone_no": delivered["zone_no"], "weight": delivered[WORK_COLUMN]})
    controlled, ledger = rules.apply_controls(work, targets[["ags", "target"]], pinned,
                                              max_site_share=args.max_site_share)
    names = polygons.set_index("ags")["municipality_name"]
    ledger.insert(1, "municipality_name", ledger["ags"].map(names).fillna(""))
    # The municipal employee count behind each target, and whether it is an estimate (ADR-0215); appended, so
    # the earlier columns keep their place. Empty count: the workbook has no row for that area.
    ledger["employees"] = ledger["ags"].map(svb.set_index("ags")["weight"]).astype("Int64")
    ledger["is_estimated"] = ledger["ags"].map(svb.set_index("ags")["estimated"]).fillna(False).astype(bool)

    low, high = (float(b) for b in args.fill_factor_review_bounds)
    if not 0 < low < high:
        raise ValueError(f"--fill-factor-review-bounds needs 0 < LOW < HIGH, got {low} {high}")
    ledger["fill_factor_flag"] = fill_factor_flags(ledger["scale_free"], low, high)
    n_flagged = int((ledger["fill_factor_flag"] != "").sum())
    LOG.info("[fill factors] %d of %d municipalities outside the review bounds %g to %g (flagged for review)",
             n_flagged, len(ledger), low, high)

    no_building = ledger[ledger["status"] == rules.STATUS_NO_BUILDING]
    unplaced = no_building.groupby(no_building["ags"].str[:5])["target"].sum()
    # The bound is a share of the whole district total (the retained no_total weight included).
    unplaced_share = (unplaced / kreis_totals.reindex(unplaced.index)) if len(unplaced) else unplaced
    LOG.info("[municipalities] ok %d, no_total %d, no_building %d (unplaced target %.1f)",
             int((ledger["status"] == rules.STATUS_OK).sum()), len(no_total_ags), len(no_building),
             float(no_building["target"].sum()))
    if (unplaced_share > args.max_unplaced_share).any():
        raise RuntimeError(
            f"unplaced municipal targets exceed {100 * args.max_unplaced_share:.1f}% of a district "
            f"total (--max-unplaced-share): "
            f"{unplaced_share[unplaced_share > args.max_unplaced_share].to_dict()}; "
            f"municipalities {no_building['ags'].tolist()} have a target but no weighted building")

    # Checks before anything is written.
    new_weight = controlled["weight"].to_numpy(dtype=float)
    if not np.isfinite(new_weight).all() or (new_weight < 0).any():
        raise RuntimeError("new weights must be finite and not negative")
    if not controlled["building_id"].is_unique:
        raise RuntimeError("building ids must be unique")
    ok = ledger[ledger["status"] == rules.STATUS_OK]
    relative = (ok["weight_after"] - ok["target"]).abs() / ok["target"]
    if (relative > TARGET_TOLERANCE_RELATIVE).any():
        raise RuntimeError(f"municipal work total not met within {TARGET_TOLERANCE_RELATIVE} (relative) for "
                           f"municipalities (AGS) {ok.loc[relative > TARGET_TOLERANCE_RELATIVE, 'ags'].tolist()}")
    check_district_totals_reconcile(kreis_totals, kreise, controlled.groupby(controlled["kreis"])["weight"].sum(),
                                    unplaced)
    conflicts = rules.lower_bound_conflicts(controlled, pinned)
    if len(conflicts):
        raise RuntimeError(
            "pinned sites whose headcount is a lower bound would be set below it or below their delivered "
            "weight; edit the pinned-sites table or the parameters after review (ADR-0216): "
            + "; ".join(f"{r.site_id}: {r.conflict} (headcount {r.headcount:,.1f}, delivered "
                        f"{r.weight_before:,.2f}, after {r.weight_after:,.2f})"
                        for r in conflicts.itertuples(index=False)))

    nearest_table = pd.DataFrame({"building_id": delivered["building_id"], "ags": building_ags,
                                  "weight_before": delivered[WORK_COLUMN]})[location.nearest]
    nearest_table.insert(2, "municipality_name", nearest_table["ags"].map(names).fillna(""))
    nearest_table["weight_after"] = nearest_table["building_id"].map(controlled.set_index("building_id")["weight"])
    nearest_table = nearest_table.sort_values("building_id").reset_index(drop=True)

    release = delivered.copy()
    release[WORK_COLUMN] = new_weight
    release = _integer_fields_as_nullable(release, Path(args.potentials))

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = out_dir.parent / f".{out_dir.name}.partial-{os.getpid()}"
    staging.mkdir()
    try:
        _write_release(ReleaseContext(
            args=args, out_dir=published_dir or out_dir, published_potentials=published_potentials,
            published_pinned_sites=published_pinned_sites,
            delivered=delivered, release=release, controlled=controlled,
            ledger=ledger, targets=targets, pinned=pinned, kreis_totals=kreis_totals,
            no_total_by_kreis=no_total_by_kreis, delivered_by_kreis=delivered_by_kreis, unplaced=unplaced,
            totals_note=totals_note, started=started, no_total_ags=tuple(no_total_ags),
            join_counts=(location.n_primary, location.n_fallback), nearest=nearest,
            nearest_table=nearest_table, municipality_names=names, employees=municipal_employees,
            bounds_source=bounds_source), staging)
        # os.rename replaces an empty directory on POSIX: check again right before it (no lock needed
        # for a script run by hand, but a second run with the same id must not be overwritten).
        if out_dir.exists():
            raise FileExistsError(f"output directory appeared while the release was written: {out_dir}")
        os.rename(staging, out_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    LOG.info("release written: %s", out_dir)
    return out_dir


@dataclass(frozen=True)
class ReleaseContext:
    """Everything ``_write_release`` needs, computed and checked before anything is written."""

    args: argparse.Namespace
    out_dir: Path
    published_potentials: Path | None
    delivered: gpd.GeoDataFrame
    release: gpd.GeoDataFrame
    controlled: pd.DataFrame
    ledger: pd.DataFrame
    targets: pd.DataFrame
    pinned: pd.DataFrame
    kreis_totals: pd.Series
    no_total_by_kreis: pd.Series
    delivered_by_kreis: pd.Series
    unplaced: pd.Series
    totals_note: str
    started: datetime.datetime
    no_total_ags: tuple
    join_counts: tuple
    nearest: dict
    nearest_table: pd.DataFrame
    municipality_names: pd.Series
    employees: MunicipalEmployees
    bounds_source: dict
    published_pinned_sites: Path | None = None


def _published_input_path(ctx: ReleaseContext, name: str):
    """Final path of an input an enclosing release staged (None: the input's own path is recorded)."""
    published = {"potentials": ctx.published_potentials, "pinned_sites": ctx.published_pinned_sites}.get(name)
    return None if published is None else portable_path(published)


def _write_release(ctx: ReleaseContext, staging: Path):
    args, out_dir, delivered, release = ctx.args, ctx.out_dir, ctx.delivered, ctx.release
    controlled, ledger, targets, pinned = ctx.controlled, ctx.ledger, ctx.targets, ctx.pinned
    kreis_totals, no_total_by_kreis = ctx.kreis_totals, ctx.no_total_by_kreis
    delivered_by_kreis, unplaced, totals_note, started = ctx.delivered_by_kreis, ctx.unplaced, ctx.totals_note, ctx.started
    no_total_ags, join_counts, municipality_names = ctx.no_total_ags, ctx.join_counts, ctx.municipality_names
    gpkg = staging / "workplace_potentials.gpkg"
    release.to_file(gpkg, layer=BUILDINGS_LAYER, driver="GPKG")

    # The release must reopen with the loader of the model and equal the delivered file but the weight.
    potentials_stage.load_potentials(str(gpkg))
    reread = gpd.read_file(gpkg, layer=BUILDINGS_LAYER)
    if reread.crs != delivered.crs or list(reread.columns) != list(delivered.columns):
        raise RuntimeError("the release differs from the delivered layer in CRS or columns")
    for column in reread.columns:
        if column == "geometry":
            same = bool((reread.geometry.to_wkb() == delivered.geometry.to_wkb()).all())
        elif column == WORK_COLUMN:
            same = bool(np.array_equal(reread[column].to_numpy(), controlled["weight"].to_numpy()))
        else:
            same = bool(reread[column].equals(delivered[column]))
        if not same:
            raise RuntimeError(f"column '{column}' of the release is not as expected after writing")

    changes = controlled[["building_id", "ags", "zone_no", "weight_before", "weight", "reason"]].rename(
        columns={"weight": "weight_after"})
    changes["zone_no"] = changes["zone_no"].astype("Int64")
    changes.to_csv(staging / "building_changes.csv", index=False)
    ledger.to_csv(staging / "municipality_ledger.csv", index=False)
    zone_sums = (changes.groupby("zone_no", dropna=False)[["weight_before", "weight_after"]].sum()
                 .reset_index())
    zone_sums.to_csv(staging / "zone_sums.csv", index=False)

    applied = pinned[pinned["status"] == "apply"].copy()
    by_building = controlled.set_index("building_id")
    rows = []
    for site in applied.itertuples(index=False):
        ids = rules.parse_building_ids(site.building_ids)
        sub = by_building.loc[ids]
        rows.append({"site_id": site.site_id, "ags": site.ags,
                     "municipality_name": municipality_names.get(site.ags, ""), "headcount": site.headcount,
                     "headcount_unit": site.headcount_unit, "reference_year": site.reference_year,
                     "bound": site.bound, "n_buildings": len(ids),
                     "municipality_target": float(targets.set_index("ags")["target"][site.ags]),
                     "weight_before": float(sub["weight_before"].sum()),
                     "weight_after": float(sub["weight"].sum()),
                     "capped": bool(sub["weight"].sum() < site.headcount - 1e-9), "source": site.source})
    applied_table = pd.DataFrame(rows, columns=["site_id", "ags", "municipality_name", "headcount", "headcount_unit",
                                                "reference_year", "bound", "n_buildings",
                                                "municipality_target", "weight_before", "weight_after",
                                                "capped", "source"])
    applied_table.to_csv(staging / "pinned_sites_applied.csv", index=False)
    ctx.nearest_table.to_csv(staging / "nearest_municipality_buildings.csv", index=False)
    ctx.employees.ledger.to_csv(staging / "suppressed_cells_ledger.csv", index=False)

    after_by_kreis = controlled.groupby(controlled["ags"].str[:5])["weight"].sum()
    districts = _district_table(delivered_by_kreis, kreis_totals, no_total_by_kreis, after_by_kreis, unplaced)
    commit, dirty = script_commit()
    created = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    parameters = {"release_id": args.release_id, "kreis_totals": args.kreis_totals,
                  "kreis_totals_table": portable_path(args.kreis_totals_table) if args.kreis_totals == "etr2025" else "",
                  "max_site_share": args.max_site_share, "kreise": ",".join(args.kreise),
                  "max_unplaced_share_of_district": args.max_unplaced_share,
                  "max_nearest_municipality_share": args.max_nearest_municipality_share,
                  "max_estimated_share": args.max_estimated_share,
                  "max_unexplained_residual_share": args.max_unexplained_residual_share,
                  "fill_factor_review_bounds": [float(bound) for bound in args.fill_factor_review_bounds]}
    no_building = ledger[ledger["status"] == rules.STATUS_NO_BUILDING]
    zones = _zones_without_target(Path(args.potentials), controlled, targets)
    (staging / "HANDOVER.md").write_text(_handover({
        "parameters": parameters, "commit": commit, "dirty": dirty, "created_utc": created,
        "kreis_totals": args.kreis_totals, "kreis_totals_note": totals_note, "districts": districts,
        "pinned": pinned.assign(municipality_name=pinned["ags"].map(municipality_names).fillna("")),
        "pinned_applied": applied_table, "ledger": ledger, "zones_without_target": zones,
        "join_counts": join_counts, "nearest": ctx.nearest, "employees": ctx.employees,
        "bounds_source": ctx.bounds_source, "fill_factor_review_bounds": args.fill_factor_review_bounds,
        "unplaced_total": float(no_building["target"].sum()), "n_no_total": len(no_total_ags),
        "n_no_building": len(no_building)}), encoding="utf-8", newline="\n")

    inputs = {"potentials": args.potentials, "employees_workbook": args.employees_workbook,
              "suppressed_priors": args.suppressed_priors, "pinned_sites": args.pinned_sites,
              "municipalities_zip": args.municipalities_zip}
    if args.kreis_totals == "etr2025":
        inputs["kreis_totals_table"] = args.kreis_totals_table
    # The files are renamed into place below, so their recorded path is the final one.
    outputs = {path.name: file_record(path, portable_path(out_dir / path.name))
               for path in sorted(staging.iterdir())}
    estimated = ctx.employees.estimated
    manifest = {
        "release_id": args.release_id, "created_utc": created,
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "script": "scripts/prepare_workplace_potentials.py", "script_commit": commit,
        "script_modified_since_commit": dirty, "parameters": parameters,
        "municipalities_member": args.municipalities_member,
        "municipalities_layer": args.municipalities_layer,
        "inputs": {name: file_record(
            Path(path),
            recorded_path=_published_input_path(ctx, name),
            as_text=Path(path).suffix.lower() in TEXT_INPUT_SUFFIXES,
        ) for name, path in inputs.items()},
        "bounds_source": ctx.bounds_source,
        "municipal_employees": {
            "reference_date": ctx.employees.reference_date, "rows": int(len(ctx.employees.frame)),
            "cells_estimated": int(estimated["cells_estimated"]),
            "estimated_weight": float(estimated["estimated_weight"]),
            "in_scope_weight": float(estimated["in_scope_weight"]),
            "estimated_share": float(estimated["estimated_share"]), "file": "suppressed_cells_ledger.csv"},
        "outputs": outputs,
        "row_counts": {"buildings": int(len(release)), "n_buildings_primary": int(join_counts[0]),
                       "n_buildings_nearest_fallback": int(join_counts[1]),
                       "municipalities_in_ledger": int(len(ledger)),
                       "pinned_sites_applied": int(len(applied_table))},
        "totals": {"work_weight_before": float(controlled["weight_before"].sum()),
                   "work_weight_after": float(controlled["weight"].sum()),
                   "per_district": districts.to_dict(orient="records")},
        "nearest_fallback": ctx.nearest,
        "no_total": {"count": len(no_total_ags), "ags": list(no_total_ags)},
        "no_building": {"count": int(len(no_building)), "ags": no_building["ags"].tolist(),
                        "unplaced_target": float(no_building["target"].sum())},
    }
    (staging / "release.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                          encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split("Example::")[0].strip(),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--release-id", help="name of the release, e.g. 2025a (required to write a release)")
    parser.add_argument("--potentials", type=Path, default=DEFAULT_POTENTIALS,
                        help="delivered potentials GeoPackage, read only (default: %(default)s)")
    parser.add_argument("--employees-workbook", type=Path, default=DEFAULT_WORKBOOK,
                        help="GENESIS 13111-01-03-5 workbook (default: %(default)s)")
    parser.add_argument("--suppressed-priors", type=Path, default=DEFAULT_PRIORS,
                        help="priors of the suppressed municipal cells (default: %(default)s)")
    parser.add_argument("--pinned-sites", type=Path, default=DEFAULT_PINNED_SITES,
                        help="pinned-sites table, edited by hand (default: %(default)s)")
    parser.add_argument("--municipalities-zip", type=Path, default=DEFAULT_MUNICIPALITIES_ZIP,
                        help="VG250 archive, the file the stage eqasim_common.data.population.raw reads "
                             "(config germany.population_path; default: %(default)s)")
    parser.add_argument("--municipalities-member", default=DEFAULT_MUNICIPALITIES_MEMBER,
                        help="GeoPackage inside the archive (config germany.population_source; "
                             "default: %(default)s)")
    parser.add_argument("--municipalities-layer", default=DEFAULT_MUNICIPALITIES_LAYER,
                        help="municipal layer with the 12-digit ARS and the name GEN; ags = ARS[:5] + ARS[9:] "
                             "(default: %(default)s)")
    parser.add_argument("--kreise", nargs="+", default=list(REGION_KREISE),
                        help="5-digit Kreis codes of the region: the municipal polygons and the municipal "
                             "employees are restricted to them (default: the eight districts of the model)")
    parser.add_argument("--kreis-totals", choices=KREIS_TOTAL_SOURCES, default="etr2025",
                        help="district totals: the ETR 2025 table, or the sums of the delivered weights "
                             "(default: %(default)s)")
    parser.add_argument("--kreis-totals-table", type=Path, default=DEFAULT_KREIS_TABLE,
                        help="ETR table: kreis, employed_2025, source (default: %(default)s)")
    parser.add_argument("--max-site-share", type=float, default=0.9,
                        help="largest share of its municipal target one pinned site may take "
                             "(default: %(default)s; an assumption, not a literature value)")
    parser.add_argument("--max-unplaced-share", type=float, default=DEFAULT_MAX_UNPLACED_SHARE,
                        help="largest share of a district total that may stay unplaced because a municipality "
                             "with a target has no weighted building; more raises (default: %(default)s; an "
                             "ASSUMPTION, not a literature value)")
    parser.add_argument("--max-nearest-municipality-share", type=float,
                        default=DEFAULT_MAX_NEAREST_MUNICIPALITY_SHARE,
                        help="largest share of the buildings, and of the work weight, that may be assigned to "
                             "the nearest municipal polygon because they lie in none; more raises, as it "
                             "points to a broken join (default: %(default)s; an ASSUMPTION, not a literature "
                             "value)")
    parser.add_argument("--max-estimated-share", type=float, default=None,
                        help="largest share of the in-scope employees that may rest on estimated suppressed cells; "
                             "more raises (default: " + MAX_ESTIMATED_SHARE_KEY + " of --production-config, else the "
                             "default of the employees stage)")
    parser.add_argument("--max-unexplained-residual-share", type=float, default=None,
                        help="largest unexplained district residual (no suppressed cell) as a share of the district "
                             "total; more raises (default: " + MAX_UNEXPLAINED_RESIDUAL_SHARE_KEY + " of "
                             "--production-config, else the default of the employees stage)")
    parser.add_argument("--production-config", type=Path, default=DEFAULT_PRODUCTION_CONFIG,
                        help="production config whose config section owns the two bounds above "
                             "(default: %(default)s)")
    parser.add_argument("--fill-factor-review-bounds", type=float, nargs=2, metavar=("LOW", "HIGH"),
                        default=list(DEFAULT_FILL_FACTOR_REVIEW_BOUNDS),
                        help="a municipality whose common factor on the free buildings (ledger column "
                             "scale_free) lies below LOW or above HIGH is flagged in the ledger column "
                             "fill_factor_flag and listed in HANDOVER.md for review; a review flag, never "
                             "an error (default: %(default)s)")
    parser.add_argument("--out-dir", type=Path,
                        help="new directory of the release (default: <data>/braunschweig/buildings/"
                             "releases/<release-id>); must not exist")
    parser.add_argument("--list-buildings", type=Path, metavar="OUTLINE_FILE",
                        help="helper mode: print the positive-weight buildings inside the outline "
                             "named --site (column 'Standort', WGS84) and exit")
    parser.add_argument("--site", help="site name for --list-buildings")
    return parser


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args(argv)
    if args.list_buildings:
        if not args.site:
            raise SystemExit("--list-buildings needs --site")
        buildings = read_delivered_buildings(args.potentials)
        polygons = read_municipal_polygons(args.municipalities_zip, args.municipalities_member,
                                           args.municipalities_layer, args.kreise)
        found = list_buildings(args.list_buildings, args.site, buildings,
                               locate_buildings(buildings, polygons).ags)
        print(found.to_string(index=False))
        print("buildings: %d, weight %.2f, municipalities: %s" % (
            len(found), found["weight"].sum(), ",".join(sorted(set(found["ags"])))))
        print("building_ids: " + "|".join(found["building_id"]))
        return 0
    if not args.release_id:
        raise SystemExit("--release-id is required")
    if args.out_dir is None:
        args.out_dir = DEFAULT_RELEASES_DIR / args.release_id
    run_release(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
