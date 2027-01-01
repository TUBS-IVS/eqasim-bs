"""Shared spatial helpers for the Braunschweig analysis modules.

Exposes the ZGB-8 Kreise map, VG250 / RegioStaR path constants, and loaders
that attach Kreis, commune_id and RegioStaR-7 to home points.  Extracted from
``braunschweig.analysis.run_mid_validation`` so multiple analysis modules can
share the same definitions without duplication.

This module is also the single owner of VG250 archive access (issue #293):
before this, ``braunschweig.analysis.spatial`` and
``braunschweig.analysis.dashboard.spatial_metrics`` each located the archive,
extracted it and read ``DE_VG250.gpkg`` independently, with different
caching strategies (re-read-per-call vs. extract-once) and -- the part that
mattered scientifically -- different opinions on what a missing archive
means (one raised, the other returned ``None`` with no log line). Both now
go through :func:`load_vg250_layer` / :func:`_resolve_vg250_gpkg` below:

- The **strict** analysis/validation path (this module's ``load_kreise`` and
  ``load_gemeinden``) raises ``FileNotFoundError`` naming the expected path.
  A missing per-Kreis geography there would silently invalidate the whole
  validation run, so failing loudly is the only defensible behaviour.
- The **tolerant** dashboard path (``dashboard.spatial_metrics._ensure_vg250``)
  returns ``None`` so the rest of the dashboard still renders without the
  per-Kreis panel -- but it now logs an explicit ``warning`` naming the
  missing archive and the metrics that will be omitted, so the gap is never
  silent (see CLAUDE.md "Fallback transparency"). A one-shot warning is
  correct here, not a fallback rate: this is a single input either present
  or absent, not a per-item primary/fallback split.

Both callers also now share one caching decision: the archive is extracted
once into :data:`VG250_CACHE` and re-extracted whenever the archive's content
digest changes (so a data refresh in ``eqasim-data`` can not silently keep
serving stale cached content, which was a risk of the dashboard's former
extract-once-forever cache).
"""

from __future__ import annotations

import logging
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.bbsr import regiostar as _regiostar_stage

LOGGER = logging.getLogger("braunschweig.analysis.spatial")

REPO_ROOT = Path(__file__).resolve().parents[2]

# ZGB-8 Kreise: AGS-5 -> display name.  Kept consistent with
# `braunschweig.analysis.dashboard.build_dashboard.KREIS_NAMES`.
ZGB8: dict[str, str] = {
    "03101": "SK Braunschweig",
    "03102": "SK Salzgitter",
    "03103": "SK Wolfsburg",
    "03151": "LK Gifhorn",
    "03153": "LK Goslar",
    "03154": "LK Helmstedt",
    "03157": "LK Peine",
    "03158": "LK Wolfenbüttel",
}

# VG250 zip shipped alongside the rest of the spatial inputs.
VG250_ZIP = (
    REPO_ROOT
    / "eqasim-data"
    / "data"
    / "germany"
    / "vg250-ew_12-31.utm32s.gpkg.ebenen.zip"
)
VG250_INNER = (
    "vg250-ew_12-31.utm32s.gpkg.ebenen/"
    "vg250-ew_ebenen_1231/DE_VG250.gpkg"
)

# Shared extract-once cache for the VG250 GeoPackage (gitignored via the
# repo-wide "**/.cache/" rule). Both the strict and tolerant callers read
# through this single location; see the module docstring for why.
VG250_CACHE = REPO_ROOT / ".cache" / "vg250" / "DE_VG250.gpkg"

# RegioStaR-7 reference for per-Raumtyp diagnostics: the same file, sheet and
# columns as the synthesis stage ``braunschweig.data.bbsr.regiostar`` (ADR-0180),
# so a home's Raumtyp here equals the one the population was built with. Filename
# pinned via scripts/download_regiostar.py; not regenerated here.
REGIOSTAR_XLSX = (
    REPO_ROOT / "eqasim-data" / "data" / "regiostar"
    / "regiostar_referenzdateien_2024.xlsx"
)
REGIOSTAR_SHEET = _regiostar_stage.SHEET
REGIOSTAR_CODE_COLUMN = f"gem_{_regiostar_stage.SHEET_YEAR_SUFFIX}"
REGIOSTAR7_LABELS: dict[int, str] = {
    71: "Metropole",
    72: "Regiopole/Großstadt",
    73: "Mittelstadt/städt. Raum",
    74: "Kleinstadt/dörfl. Raum",
    75: "Zentrale Stadt (ländlich)",
    76: "Mittelstadt (ländlich)",
    77: "Kleinstadt/dörfl. (ländlich)",
}


def _resolve_vg250_gpkg(*, strict: bool) -> Path | None:
    """Return a local path to the extracted ``DE_VG250.gpkg``, the single
    place that decides what a missing VG250 archive means.

    Extracts the archive into :data:`VG250_CACHE` once and re-uses that copy
    on subsequent calls. A marker file next to the cache records the sha256 of
    the archive it was extracted from; the archive is extracted again whenever
    that digest differs, so a replaced archive is picked up even when the copy
    kept an older modification time, and the extracted file always matches the
    digest the stages put into their cache tokens (:func:`vg250_archive_digest`).

    Parameters
    ----------
    strict:
        ``True`` (the analysis/validation callers): raise
        ``FileNotFoundError`` naming the expected archive path when it is
        missing. A missing per-Kreis geography would silently invalidate the
        whole run, so failing loudly is the only defensible behaviour there.

        ``False`` (the dashboard caller): log an explicit ``warning`` naming
        the missing archive and the metrics that will be omitted, then
        return ``None`` so the rest of the dashboard still renders. This is
        a single input either present or absent -- a one-shot warning is the
        right instrument, not a fallback rate (see CLAUDE.md "Fallback
        transparency").
    """
    if not VG250_ZIP.exists():
        if strict:
            raise FileNotFoundError(
                f"VG250 archive missing: {VG250_ZIP}.  Re-run the synpp data download."
            )
        LOGGER.warning(
            "VG250 archive not found at %s; per-Kreis dashboard metrics "
            "(Kreis polygons, per-Kreis mode share/km, OD matrix) will be "
            "omitted for this run.  Re-run the synpp data download to restore it.",
            VG250_ZIP,
        )
        return None
    archive_digest = synpp_tokens.file_sha256(VG250_ZIP)
    marker = VG250_CACHE.with_name(f"{VG250_CACHE.name}.source-sha256")
    cached_digest = marker.read_text(encoding="ascii").strip() if marker.is_file() else None
    if not VG250_CACHE.exists() or cached_digest != archive_digest:
        VG250_CACHE.parent.mkdir(parents=True, exist_ok=True)
        # Extract to a unique temporary file in the SAME directory and then
        # os.replace() it into place: that call is atomic on one filesystem, so
        # a concurrent reader either sees the previous complete copy or the new
        # complete one, never a half-written gpkg. The marker is written only
        # after the gpkg is in place, so a process that dies in between leaves
        # a marker that does not match and the next call extracts again.
        pid = os.getpid()
        temporary_path = VG250_CACHE.with_name(f"{VG250_CACHE.name}.{pid}.part")
        temporary_marker = marker.with_name(f"{marker.name}.{pid}.part")
        try:
            with zipfile.ZipFile(VG250_ZIP) as z, z.open(VG250_INNER) as src:
                with open(temporary_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            os.replace(temporary_path, VG250_CACHE)
            temporary_marker.write_text(archive_digest, encoding="ascii")
            os.replace(temporary_marker, marker)
        finally:
            temporary_path.unlink(missing_ok=True)
            temporary_marker.unlink(missing_ok=True)
        LOGGER.info("Extracted %s from %s (sha256 %s) into %s", VG250_INNER, VG250_ZIP,
                    archive_digest, VG250_CACHE)
    return VG250_CACHE


def vg250_archive_digest(*, strict: bool) -> str | None:
    """Content digest (sha256) of :data:`VG250_ZIP` for the ``validate()`` token of a stage that
    reads the archive through this module, so a replaced archive invalidates its cached result.

    It hashes the exact file :func:`_resolve_vg250_gpkg` extracts (anchored at the repository
    root, not at the run's ``data_path``) and mirrors that function's ``strict`` contract:

    ``True``: a missing archive raises ``RuntimeError`` naming the path, so the run stops when the
    stage graph is built instead of deep inside the stage.

    ``False`` (stages whose ``execute`` does not raise without the archive: the parts that need it
    are skipped or recorded as failed): log a ``warning`` naming the path and return ``None``;
    the token then changes once the archive appears.
    """
    if strict:
        return synpp_tokens.input_file_sha256(VG250_ZIP, "VG250 archive")
    if not VG250_ZIP.is_file():
        LOGGER.warning(
            "VG250 archive not found at %s; the stage's cache token carries no archive digest "
            "and every part of it that needs the Kreis/Gemeinde geography will be skipped or "
            "recorded as failed.", VG250_ZIP)
        return None
    return synpp_tokens.file_sha256(VG250_ZIP)


def regiostar_sheet_digest() -> str | None:
    """Content digest (sha256) of :data:`REGIOSTAR_XLSX`, the workbook :func:`load_regiostar` reads
    from the repository root; ``None`` with a logged ``warning`` when it is missing, because the
    loader tolerates that (the RS7 columns stay NA) and the token must change once it appears."""
    if not REGIOSTAR_XLSX.is_file():
        LOGGER.warning(
            "RegioStaR reference missing (%s); the stage's cache token carries no digest for it "
            "and its RS7 breakdowns will be skipped.", REGIOSTAR_XLSX)
        return None
    return synpp_tokens.file_sha256(REGIOSTAR_XLSX)


#: Dataset ids (``docs/registry/data``) of the repository-anchored files this module reads; the keys
#: of :func:`input_file_digests`.
INPUT_DATASET_IDS = ("vg250_ew", "regiostar")


def input_file_digests(*, strict: bool) -> dict:
    """The ``files`` part of the ``validate()`` token of a stage that reads through this module:
    one content digest per dataset id of :data:`INPUT_DATASET_IDS`. ``strict`` is the VG250 contract
    of :func:`vg250_archive_digest`; the RegioStaR sheet is always optional
    (:func:`regiostar_sheet_digest`)."""
    return {"vg250_ew": vg250_archive_digest(strict=strict), "regiostar": regiostar_sheet_digest()}


def load_vg250_layer(layer: str, *, strict: bool = True, vg250_zip: Path | None = None) -> gpd.GeoDataFrame | None:
    """Read one VG250 layer (e.g. ``"vg250_gem"``, ``"vg250_krs"``) through
    the shared extract-once cache.

    See :func:`_resolve_vg250_gpkg` for the ``strict``/tolerant failure-mode
    contract. Returns ``None`` only when ``strict=False`` and the archive is
    absent; with ``strict=True`` (the default) a missing archive always
    raises, so callers that pass the default never see ``None``.

    ``vg250_zip``: an explicit archive of the same edition and layout as
    :data:`VG250_ZIP` (for callers that run outside a checkout carrying the
    data, e.g. the results page builder). It is read in place, without the
    cache, and must exist (always strict).
    """
    if vg250_zip is not None:
        vg250_zip = Path(vg250_zip)
        if not vg250_zip.is_file():
            raise FileNotFoundError(f"VG250 archive missing: {vg250_zip}.  Pass the path of "
                                    f"vg250-ew_12-31.utm32s.gpkg.ebenen.zip.")
        return gpd.read_file(f"/vsizip/{vg250_zip.as_posix()}/{VG250_INNER}", layer=layer)
    path = _resolve_vg250_gpkg(strict=strict)
    if path is None:
        return None
    return gpd.read_file(path, layer=layer)


def load_kreise(homes_crs: Any) -> gpd.GeoDataFrame:
    """Load ZGB-8 Kreis polygons keyed by 5-digit ARS (``ars5``).

    VG250 ``ARS`` is 12 digits; ``ars5`` is the first 5 digits (Land(2) +
    Kreis(3)), which is the standard 5-digit Kreiskennziffer used throughout
    the pipeline.  Geometries are dissolved to one polygon per Kreis,
    reprojected to ``homes_crs``, and a ``kreis_name`` column is added from
    the :data:`ZGB8` display-name map.
    """
    vg = load_vg250_layer("vg250_gem", strict=True)
    vg["ars5"] = vg["ARS"].astype(str).str[:5]
    kreise = (
        vg[vg["ars5"].isin(ZGB8)][["ars5", "geometry"]]
        .dissolve(by="ars5", as_index=False)
        .to_crs(homes_crs)
    )
    kreise["kreis_name"] = kreise["ars5"].map(ZGB8)
    return kreise


def load_gemeinden(homes_crs: Any, vg250_zip: Path | None = None, *, with_names: bool = False) -> gpd.GeoDataFrame:
    """Load ZGB-8 Gemeinde polygons keyed by 8-digit AGS (commune_id).

    VG250 ``ARS`` is 12 digits (Land(2) + RB(1) + Kreis(2) + VG(4) + Gem(3)).
    The 8-digit AGS used by the RegioStaR reference and downstream stages
    is ``ARS[0:5] + ARS[9:12]`` (Kreis prefix + 3-digit Gemeinde number).

    ``vg250_zip``: read this archive instead of :data:`VG250_ZIP` (see
    :func:`load_vg250_layer`). ``with_names``: add the column ``name``, the
    VG250 ``GEN`` of the municipality (one name per ``commune_id``: VG250 can
    hold several rows of one municipality, e.g. land and water parts, all
    with the same ``GEN``; differing names raise). The default call returns
    ``commune_id`` and ``geometry`` only, as before.
    """
    vg = load_vg250_layer("vg250_gem", strict=True, vg250_zip=vg250_zip)
    ars = vg["ARS"].astype(str).str.zfill(12)
    vg["commune_id"] = ars.str[:5] + ars.str[9:12]
    vg["ars5"] = vg["commune_id"].str[:5]
    gem = (
        vg[vg["ars5"].isin(ZGB8)][["commune_id", "geometry"]]
        .dissolve(by="commune_id", as_index=False)
        .to_crs(homes_crs)
    )
    if with_names:
        names = vg[vg["ars5"].isin(ZGB8)].groupby("commune_id")["GEN"].unique()
        ambiguous = names[names.map(len) != 1]
        if not ambiguous.empty:
            raise ValueError(f"VG250 names several municipalities under one commune_id: {ambiguous.head().to_dict()}")
        gem["name"] = gem["commune_id"].map(names.map(lambda values: str(values[0])))
    return gem


def load_regiostar() -> pd.DataFrame:
    """Load the RegioStaR-7 reference (commune_id -> regiostar7).

    Returns an empty frame with the expected schema if the source file is
    missing -- RS7 diagnostics will then be skipped (with a logged WARNING)
    instead of failing the whole validation run.
    """
    if not REGIOSTAR_XLSX.exists():
        LOGGER.warning(
            "RegioStaR reference missing (%s); RS7 breakdowns will be skipped.",
            REGIOSTAR_XLSX,
        )
        return pd.DataFrame(columns=["commune_id", "regiostar7"])
    raw = pd.read_excel(REGIOSTAR_XLSX, sheet_name=REGIOSTAR_SHEET, header=0)
    df = pd.DataFrame({
        "commune_id": raw[REGIOSTAR_CODE_COLUMN].astype("Int64").astype(str).str.zfill(8),
        "regiostar7": pd.to_numeric(raw["RegioStaR7"], errors="coerce")
                       .astype("Int64"),
    }).dropna(subset=["regiostar7"])
    df["regiostar7"] = df["regiostar7"].astype(int)
    df["rs7_label"] = df["regiostar7"].map(REGIOSTAR7_LABELS).fillna("unknown")
    return df


def assign_geographies(
    homes: gpd.GeoDataFrame,
    kreise: gpd.GeoDataFrame | None = None,
) -> gpd.GeoDataFrame:
    """Attach ars5 (Kreis), commune_id (8-digit AGS) and regiostar7 to each home.

    One row per household_id. Logs the share of homes that could not be matched
    to a Kreis / Gemeinde (no silent fallback: a high unmatched rate is a bug
    signal, see CLAUDE.md 'Fallback transparency').

    Parameters
    ----------
    homes:
        GeoDataFrame of home points; must contain ``household_id``.
    kreise:
        Optional pre-loaded Kreis polygons as returned by :func:`load_kreise`.
        Pass an already-loaded frame to avoid re-reading VG250 when the caller
        has loaded it for another purpose (e.g. map plotting).  When ``None``
        the frame is loaded from VG250 automatically.
    """
    if kreise is None:
        kreise = load_kreise(homes.crs)
    homes_kreis = gpd.sjoin(
        homes, kreise[["ars5", "kreis_name", "geometry"]],
        how="left", predicate="within",
    ).drop(columns="index_right")

    regiostar = load_regiostar()
    if not regiostar.empty:
        gemeinden = load_gemeinden(homes.crs)
        homes_gem = gpd.sjoin(
            homes, gemeinden[["commune_id", "geometry"]],
            how="left", predicate="within",
        ).drop(columns="index_right")
        rs7_per_household = (
            homes_gem[["household_id", "commune_id"]]
            .merge(regiostar[["commune_id", "regiostar7", "rs7_label"]],
                   on="commune_id", how="left")
            .drop_duplicates("household_id")
        )
        homes_kreis = homes_kreis.merge(
            rs7_per_household[["household_id", "commune_id", "regiostar7", "rs7_label"]],
            on="household_id", how="left",
        )
    else:
        homes_kreis["commune_id"] = pd.NA
        homes_kreis["regiostar7"] = pd.NA
        homes_kreis["rs7_label"] = pd.NA

    n = len(homes_kreis)
    n_no_kreis = int(homes_kreis["ars5"].isna().sum())
    n_no_gem = int(homes_kreis["commune_id"].isna().sum())
    LOGGER.info(
        "assign_geographies: %d homes; Kreis matched %d (%.2f%%), unmatched %d; "
        "Gemeinde unmatched %d",
        n, n - n_no_kreis, 100.0 * (n - n_no_kreis) / max(n, 1), n_no_kreis, n_no_gem,
    )
    if n and n_no_kreis / n > 0.02:
        LOGGER.warning(
            "assign_geographies: %.2f%% of homes have no Kreis match -- check the "
            "home CRS vs VG250 (expected EPSG:25832).", 100.0 * n_no_kreis / n,
        )
    return homes_kreis
