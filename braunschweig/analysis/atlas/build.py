"""Build the results page of one run: one data package and one static page in an output folder.

Output folder::

    index.html            the page (template copied unchanged)
    assets/atlas.js       the page script (copied unchanged)
    assets/atlas.css      generated :root block and font faces from the tokens + the hand-written style
    assets/fonts/         Barlow and Newsreader (woff2) with their OFL licence texts
    data/package.js       window.ATLAS = {...}: the data package, loaded by <script>, not fetch
    data/<page>.csv       the values each page shows, one row each (the machine-readable copy)
    data/summary.csv      the single numbers of every page that are no row of its table (headlines, counts, ledger)
    media/                the optional video of the overview page
    PROVENANCE.txt        run, commits, manifests, every input with its sha256

The page opens by double-click (file://): no server, no network, no fetch, no modules.
"""
from __future__ import annotations

import datetime as _datetime
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

import geopandas as gpd
import pandas as pd

from braunschweig.analysis import spatial as _spatial
from braunschweig.analysis.atlas import about as _about
from braunschweig.analysis.atlas import climate as _climate
from braunschweig.analysis.atlas import compare as _compare
from braunschweig.analysis.atlas import geometry as _geometry
from braunschweig.analysis.atlas import inputs as _inputs
from braunschweig.analysis.atlas import outward as _outward
from braunschweig.analysis.atlas import pro as _pro
from braunschweig.analysis.atlas import text as _text
from braunschweig.analysis.atlas import tokens as _tokens
from braunschweig.analysis.atlas import views as _views
from braunschweig.emissions import inputs as _emissions_inputs
from braunschweig.indicators import archive_tables as _tables

LOGGER = logging.getLogger(__name__)
_TAG = "[atlas.build]"
SCHEMA_VERSION = 2
WEB_DIR = Path(__file__).parent / "web"
FONT_FACES = (("display", 300, "normal", "barlow-latin-300-normal.woff2"),
              ("display", 400, "normal", "barlow-latin-400-normal.woff2"),
              ("display", 500, "normal", "barlow-latin-500-normal.woff2"),
              ("text", 300, "normal", "newsreader-latin-300-normal.woff2"),
              ("text", 300, "italic", "newsreader-latin-300-italic.woff2"),
              ("text", 400, "normal", "newsreader-latin-400-normal.woff2"))
LANDUSE_COLUMNS = ["layer", "geometry"]
PROVENANCE_MARKER = "Results page: provenance"
#: Pages in navigation order: outward pages (German and English), then the modeller pages (German).
PAGE_ORDER = ("region", "travel", "groups", "car", "day", "network", "form", "climate", "about",
              "run", "compare", "counts")


#: Entries of a page block that ``data/summary.csv`` leaves out, by name at any depth: they are rows of the page's own
#: table, geometry, display formats, or a tally of those rows (the histogram bins).
_IN_PAGE_TABLE = {"values", "classes", "no_value", "histogram", "paths", "rs7", "study", "gemeinde", "formats", "decimals"}
#: The same per page, by path in the page block.
_IN_PAGE_TABLE_BY_PAGE = {
    "region": {"facts"}, "travel": {"shares", "stats", "per_mode.MB13", "per_mode.MB14", "eu_su1"},
    "groups": {"dimensions", "whole"}, "day": {"hours"},
    "network": {"ts01", "ts03.congestion_index", "ts03.speed_kmh"}, "form": {"labels"},
    "climate": {"fleet.ci11_split", "fleet.ci13.matrix", "emissions.totals", "emissions.pollutants",
                "emissions.by_technology"},
    "about": {"sources"}, "run": {"convergence", "runtime.iterations", "runtime.total_min", "runtime.mobsim_min"},
    "compare": {"items"}, "counts": {"stations", "health.empty"},
}


def is_previous_output(folder: Path) -> bool:
    """True when ``folder`` holds a PROVENANCE.txt written by this builder."""
    marker = Path(folder) / "PROVENANCE.txt"
    return marker.is_file() and marker.read_text(encoding="utf-8").startswith(PROVENANCE_MARKER)


def build(*, run_id: str, indicator_manifest_id: str, count_manifest_id: str, indicators_dir: Path,
          archive_dir: Path, run_record: Path, vg250_zip: Path, landuse: Path, out: Path,
          video: Path | None = None, video_poster: Path | None = None, video_manifest_id: str | None = None,
          climate_dir: Path | None = None, climate_manifest_id: str | None = None, emissions_report: Path | None = None,
          mid_rerun_dir: Path | None = None, mid_rerun_manifest_id: str | None = None,
          overwrite: bool = False, views_path: Path = _views.VIEWS_FILE,
          runs_dir: Path = _inputs.RUNS_DIR, repo_root: Path = _inputs.REPO_ROOT) -> dict:
    started = _datetime.datetime.now(_datetime.timezone.utc)
    if video_poster is not None and video is None:
        raise ValueError("--video-poster needs --video")
    if climate_dir is not None and (not climate_manifest_id or emissions_report is None):
        raise ValueError("--climate-dir needs --climate-manifest and --emissions-report")
    if (climate_manifest_id or emissions_report is not None) and climate_dir is None:
        raise ValueError("--climate-manifest and --emissions-report belong to --climate-dir")
    if (mid_rerun_dir is None) != (not mid_rerun_manifest_id):
        raise ValueError("--mid-rerun-dir and --mid-rerun-manifest go together")
    out = Path(out)
    check_output_folder(out, overwrite)
    views = _views.load(views_path)
    tokens = _tokens.load()
    strings = _text.load()

    stage = _inputs.StageTables(indicators_dir)
    archive_dir = Path(archive_dir)
    identity = _inputs.check_archive_identity(stage.report, archive_dir)
    catalogue = _inputs.check_catalogue(stage.report)
    if catalogue["mismatch"]:
        LOGGER.warning("%s the catalogue changed since the indicator run (run %s, labels %s): the page says so",
                       _TAG, catalogue["run"], catalogue["labels"])
    stage_files = stage.files()
    indicator_manifest = _inputs.read_run_manifest(indicator_manifest_id, runs_dir)
    _inputs.check_manifest_digests(indicator_manifest, {name: stage_files[f"indicator stage/{name}"] for name in
                                                        ("indicators_long.csv.gz", "indicators_report.json")})
    count_manifest = _inputs.read_run_manifest(count_manifest_id, runs_dir)
    record = _inputs.read_run_record(run_record)
    if record["run_name"] != run_id:
        raise ValueError(f"{run_record} names run {record['run_name']!r}, not {run_id!r}")
    _inputs.check_run_folder(record, archive_dir)
    matsim = archive_dir / "matsim_output"
    sample_size = _emissions_inputs.archive_sample_size(matsim)
    if sample_size is None or abs(sample_size - float(stage.report["sample_size"])) > 1e-12:
        raise ValueError(f"sample size of the archive ({sample_size}) differs from the indicator run's "
                         f"({stage.report['sample_size']})")
    scale = 1.0 / sample_size

    projection = views["projection"]
    gemeinden = _spatial.load_gemeinden(projection["crs"], vg250_zip, with_names=True)
    union = gemeinden.unary_union
    projector = _geometry.Projector(union.bounds, projection["view_width"], projection["padding_meters"],
                                    projection["coordinate_decimals"])
    layer = _geometry.municipality_layer(gemeinden, projector, projection["simplify_meters"]["gemeinde"])
    rs7 = _outward.rs7_by_gemeinde(stage.link_zones)
    residents = _outward.residents_by_gemeinde(stage)
    for row in layer:
        row["rs7"] = rs7.get(row["id"], "")
        row["residents"] = round(residents.get(row["id"], 0.0))
    unknown_rows = sorted(set(stage.rows("US01", "", "gemeinde")["zone_id"]) - {row["id"] for row in layer})
    if unknown_rows:
        raise ValueError(f"the long table holds municipalities that VG250 does not: {unknown_rows[:10]}")
    without_type = [row["id"] for row in layer if row["residents"] > 0 and not row["rs7"]]
    if without_type:
        raise ValueError(f"municipalities with residents but no RegioStaR-7 type in link_zones: {without_type}")
    districts = _geometry.district_layer(gemeinden, projector, projection["simplify_meters"]["kreis"], _spatial.ZGB8)
    cities = [row["id"] for row in layer if row["residents"] >= views["city_label_min_residents"]]

    links = _tables.read_links(matsim)
    run_config = _pro.read_config(matsim / "output_config.xml")
    day_end = run_config["modules"]["qsim"]["endTime"]
    stuck_summary = json.loads((archive_dir / "analysis" / "stuck" / "stuck_summary.json").read_text(encoding="utf-8"))
    residents = _pro.residents_ledger(matsim, stage, stuck_summary)

    climate, climate_files, emissions = None, {}, None
    if climate_dir is not None:
        climate = _inputs.ClimateTables(climate_dir)
        climate_files = {**climate.files(), "emissions_summary_report.json": _inputs.sha256(emissions_report)}
        climate_manifest = _inputs.read_run_manifest(climate_manifest_id, runs_dir)
        _inputs.check_manifest_digests(climate_manifest, climate_files)
        # an equal number of residents does not tie the two stages: two runs of one population have it too
        _inputs.check_manifest_names(climate_manifest, indicator_manifest_id, "the climate stage was run on another "
                                     "compute stage, or its manifest has to say which one it read")
        emissions = json.loads(Path(emissions_report).read_text(encoding="utf-8"))
    else:
        LOGGER.info("%s no --climate-dir given: the climate page shows the emission block as pending", _TAG)
    mid_rerun = None
    if mid_rerun_dir is not None:
        mid_rerun = _inputs.read_mid_rerun(mid_rerun_dir, archive_dir)
        _inputs.check_manifest_digests(_inputs.read_run_manifest(mid_rerun_manifest_id, runs_dir),
                                       {"report.json of the MiD rerun": mid_rerun["report_sha256"]})
    else:
        LOGGER.info("%s no --mid-rerun-dir given: commute mode vs MiD P12_1 is shown as a gap", _TAG)
    basemap, basemap_counts = _basemap(views, landuse, links, union, projector)

    media, video_manifest, video_files = None, None, {}
    if video is not None:
        video = Path(video)
        if not video.is_file():
            raise FileNotFoundError(f"video {video} does not exist")
        if not video_manifest_id:
            raise ValueError("a video needs --video-manifest: the run manifest that records how it was rendered")
        video_manifest = _inputs.read_run_manifest(video_manifest_id, runs_dir)
        media = {"src": f"media/{video.name}", **_views.video_texts(views, video_manifest_id)}
        video_files["video " + video.name] = _inputs.sha256(video)
        if video_poster is not None:
            video_poster = Path(video_poster)
            if not video_poster.is_file():
                raise FileNotFoundError(f"video poster {video_poster} does not exist")
            media["poster"] = f"media/{video_poster.name}"
            video_files["video poster " + video_poster.name] = _inputs.sha256(video_poster)
        _inputs.check_manifest_digests(video_manifest, video_files)
        _inputs.check_manifest_names(video_manifest, run_id, "the video shows another run, or its manifest has to say "
                                                             "which one was rendered")
    else:
        LOGGER.info("%s no --video given: the overview page leaves the video slot out", _TAG)

    built = {
        "region": _outward.region_page(stage, views, layer, scale, media),
        "travel": _outward.travel_page(stage, views, layer, run_config["teleported_kmh"], scale=scale),
        "groups": _outward.groups_page(stage, views, scale=scale),
        "car": _outward.car_page(stage, views, layer),
        "day": _outward.day_page(stage, views, scale=scale),
        "network": _outward.network_page(stage, views, links, projector, sample_size, day_end,
                                         _views.known_defects(views, run_id, "network")),
        "form": _outward.form_page(stage, views, layer),
        "climate": _climate.climate_page(stage, views, layer, climate, emissions, sample_size, climate_manifest_id),
        "run": _pro.run_page(archive_dir, stage, record, indicator_manifest, views, mid_rerun, residents),
        "compare": _compare.compare_page(archive_dir, views, mid_rerun, mid_rerun_manifest_id),
        "counts": _pro.counts_page(count_manifest, run_id, projector, repo_root, stage, archive_dir, views, sample_size),
    }

    files = {**stage_files, **climate_files, **video_files,
             "VG250 archive": _inputs.sha256(vg250_zip), "land use": _inputs.sha256(landuse),
             "run.json": _inputs.sha256(run_record)}
    if mid_rerun is not None:
        files["MiD rerun report.json"] = mid_rerun["report_sha256"]
    # every archive table and committed count file whose values the pages show
    archive_tables = [f"matsim_output/{_tables.LINKS_FILE}", f"matsim_output/{_tables.PERSONS_FILE}",
                      *_pro.archive_files(archive_dir), *_compare.ARCHIVE_FILES]
    files.update({f"archive/{name}": _inputs.sha256(archive_dir / name) for name in archive_tables})
    files.update({f"repository/{name}": _inputs.sha256(Path(repo_root) / name)
                  for name in _pro.count_files(count_manifest, run_id, views)})
    builder_commit = _git_commit(repo_root)
    provenance = {
        "run_id": run_id, "simulation_commits": record["commits"],
        "indicator_manifest": indicator_manifest_id, "indicator_commit": indicator_manifest["repository"]["commit"],
        "count_manifest": count_manifest_id, "archive": str(archive_dir), "archive_identity": identity,
        "catalogue": catalogue, "builder_commit": builder_commit, "built": started.isoformat(timespec="seconds"),
        "sample_size": sample_size, "files": files, "basemap": basemap_counts,
        "simplify_meters": projection["simplify_meters"], "crs": projection["crs"],
        "accepted_status_quo": False,
        "video_manifest": video_manifest_id if video is not None else None,
        "climate_manifest": climate_manifest_id, "mid_rerun_manifest": mid_rerun_manifest_id,
        # how the video was made (renderer commit and patches, time window, extent), from its run manifest
        "video_notes": " ".join(str((video_manifest or {}).get(block, {}).get("notes") or "")
                                for block in ("repository", "configuration")).strip() or None,
    }
    built["about"] = _about.about_page(views, repo_root, built["compare"][0], built["counts"][0], provenance)
    pages_and_tables = [(page_id, built[page_id]) for page_id in PAGE_ORDER]
    pages = [page for _, (page, _table) in pages_and_tables]
    package = {
        "schema_version": SCHEMA_VERSION, "provenance": provenance, "tokens": tokens,
        # stage settings some texts name (e.g. the proximity radius of US09), from the indicator report
        "settings": {"proximity_km": round(float(stage.report["settings"]["proximity_threshold_meters"]) / 1000.0, 1),
                     # residents whose distances and times end at the area border (ADR-0221), named under those
                     # figures; the ledger counts persons of the sample, the pages name them at full scale
                     "residents_cross_border": round(residents["cross_border"] * scale)},
        "geo": {"view": {"w": projector.width, "h": projector.height, "metres_per_unit": round(projector.metres_per_unit, 3)},
                "gemeinden": layer, "kreise": districts, "cities": cities, "basemap": basemap},
        "pages": pages,
    }
    script = (WEB_DIR / "atlas.js").read_text(encoding="utf-8")
    _check_texts(strings, script, package, views)
    package["text"] = _text.resolve(strings)
    # Written beside the target and moved into place when complete: a build that fails leaves an existing page as it is.
    target = out.resolve()
    staging = target.with_name(f".{target.name}.building-{os.getpid()}")
    staging.mkdir(parents=True)
    try:
        _write(staging, package, pages_and_tables, tokens, [p for p in (video, video_poster) if p is not None], provenance)
        # The budget bounds the page and its data; the optional video is an asset of its own size (logged).
        size = sum(path.stat().st_size for path in staging.rglob("*")
                   if path.is_file() and path.relative_to(staging).parts[0] != "media")
        media_size = sum(path.stat().st_size for path in (staging / "media").rglob("*")) if media else 0
        limit = views["max_output_megabytes"] * 1e6
        if size > limit:
            raise ValueError(f"the page and its data hold {size / 1e6:.1f} MB, above max_output_megabytes "
                             f"{views['max_output_megabytes']}; raise the volume thresholds or the limit knowingly")
        check_output_folder(target, overwrite)  # again: the folder may have been filled since the start of the build
        _swap(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    LOGGER.info("%s wrote %s (%.1f MB page and data, %.1f MB media, %d pages)", _TAG, out, size / 1e6,
                media_size / 1e6, len(pages))
    return {"out": str(out), "megabytes": round(size / 1e6, 2), "media_megabytes": round(media_size / 1e6, 2),
            "pages": [page["id"] for page in pages]}


def check_output_folder(out: Path, overwrite: bool) -> None:
    """Refuse an output folder with content, unless ``--overwrite`` is given and this builder wrote that content
    (its PROVENANCE.txt marker): the folder is deleted when the new page is complete."""
    if not out.exists() or not any(out.iterdir()):
        return
    if not overwrite:
        raise FileExistsError(f"{out} exists and is not empty; pass --overwrite to replace it")
    if not is_previous_output(out):
        raise FileExistsError(f"{out} is not a results page folder (no {PROVENANCE_MARKER!r} in PROVENANCE.txt); "
                              "refusing to delete it")


def _swap(staging: Path, target: Path) -> None:
    """Move the finished page to ``target``; an existing page is moved aside first and deleted last. Whatever stops the
    swap (an interrupt included), one of the two pages is at ``target`` afterwards."""
    if not target.exists():
        staging.rename(target)
        return
    LOGGER.warning("%s replacing the existing output folder %s", _TAG, target)
    previous = target.with_name(f"{staging.name}-previous")
    try:
        target.rename(previous)
        staging.rename(target)
    except BaseException:
        if previous.exists() and not target.exists():
            previous.rename(target)
        raise
    try:
        shutil.rmtree(previous)
    except OSError as error:
        LOGGER.warning("%s the new page is in place, but the previous one could not be deleted (%s): remove %s by hand",
                       _TAG, error, previous)


def _basemap(views, landuse_path: Path, links: pd.DataFrame, union, projector) -> tuple:
    spec = views["basemap"]
    tolerance = views["projection"]["simplify_meters"]["basemap"]
    landuse = gpd.read_parquet(landuse_path, columns=LANDUSE_COLUMNS).to_crs(views["projection"]["crs"])
    minx, miny, maxx, maxy = union.bounds
    landuse = landuse.cx[minx:maxx, miny:maxy]
    forest, forest_counts = _geometry.landuse_layer(landuse, union, spec["forest"]["layer_keywords"],
                                                    spec["forest"]["min_area_m2"], projector, tolerance)
    water, water_counts = _geometry.landuse_layer(landuse, union, spec["water"]["layer_keywords"],
                                                  spec["water"]["min_area_m2"], projector, tolerance)
    motorway = links[links["osm:way:highway"].isin(spec["motorway_classes"])]
    motorway_path = _geometry.segments_path(_geometry.link_segments(motorway), projector)
    labels = [{"key": f"basemap.{name}", "x": projector.xy(*xy)[0], "y": projector.xy(*xy)[1]}
              for name, xy in spec["labels"].items()]
    return ({"forest": forest, "water": water, "motorway": motorway_path, "labels": labels},
            {"forest": forest_counts, "water": water_counts, "motorway_links": int(len(motorway))})


def _check_texts(strings: dict, script: str, package: dict, views) -> None:
    used = _text.keys_in_script(script) | _text.keys_in_package(package)
    prefixes = {key for key in used if _text.is_prefix(key)}
    pages = {page["id"]: page for page in package["pages"]}
    climate, items = pages["climate"], pages["compare"]["items"]
    emissions = climate["emissions"]
    series = {key for page in pages.values() for key in (page.get("series") or [])} \
        | {key for r in pages["form"]["relations"] for key in (r["x"], r["y"])} | {"US01"} \
        | set(pages["form"]["indicator_keys"]) | set(climate["fleet"]["keys"]) | set(pages["groups"]["figures"]) \
        | ({emissions["map_series"]} if emissions["state"] == "computed" else set())
    shown_modes = ["car", "car_passenger", "pt", "bicycle", "walk"]
    dimensions = pages["groups"]["dimensions"]
    pollutants = ([emissions["co2"], emissions["energy"], *[p["pollutant"] for p in emissions["pollutants"]],
                   *emissions["not_reported"]]
                  if emissions["state"] == "computed" else [])
    levels = sorted({r["level"] for r in items["education_t43"]["rows"]} | {r["level"] for r in items["education_srv"]["rows"]})
    classifications = sorted({r["classification"] for r in items["srv_commute"]["rows"]}
                             | {r["classification"] for r in items["education_srv"]["rows"]}
                             | ({items["srv_commute"]["region"]["classification"]} if items["srv_commute"]["region"] else set()))
    terms = pages["run"]["termination"]["modes"]
    enumerations = {
        "mode.": sorted({*views["modes"], "other", *[m["mode"] for m in terms], *pages["counts"]["cordon"]["mode_pct"],
                         *[m for m in pages["counts"]["health"]["stuck_by_mode"] if m != "none"]}),
        "mode_long.": shown_modes,
        "rs7.": sorted({row["rs7"] for row in package["geo"]["gemeinden"] if row["rs7"]}
                       | {r["rs7"] for r in items["education_t43"]["rows"]}),
        "group.": pages["network"]["groups"],
        "ind.": sorted(series | set(_outward.TRAVEL_STATS)),
        "unit.": sorted(series),
        "rel.": [r["id"] for r in pages["form"]["relations"]],
        "page.": list(pages),
        "title.": list(pages),
        "kind.": ["model", "fit", "independent", "partial"],
        "kreis.": [row["id"] for row in package["geo"]["kreise"]],
        "plan.": [row["metric"] for row in items["plan"]["rows"]],
        "car.lead_": ["MB03", "MB04", "MB17", "MB10", "MB12", "MB11"],
        "network.headline_unit_": ["car", "truck"],
        "form.expected_": ["minus", "plus"],
        "eu.": list(views["eu_su1_classes"]),
        "grp_dim.": [d["id"] for d in dimensions],
        "grp.": [f"{d['id']}.{c['value']}" for d in dimensions for c in d["values"]],
        "groups.caption_": [d["id"] for d in dimensions],
        "climate.fact_": [r["id"] for r in emissions.get("totals", [])],
        "climate.coverage_": sorted({r["coverage"] for r in emissions.get("totals", [])}),
        "pollutant.": pollutants,
        "euro.": list(views["climate"]["euro_classes"]),
        "energy.": list(views["climate"]["energy_classes"]),
        "about.role_": ["model", "fit", "independent", "partial"],
        "pro.strategy.": sorted({s["strategy"] for s in pages["run"]["strategies"]}),
        "pro.subpop.": sorted({s["subpopulation"] for s in pages["run"]["strategies"]} | set(pages["run"]["agents"])),
        "pro.cmp.": sorted(items),
        "pro.caption.": sorted(set(items) - {"verbindungen"}),
        "pro.caption.verbindungen_": [items["verbindungen"]["role"]],
        "pro.group.": [g["id"] for g in pages["compare"]["groups"]],
        "pro.level.": levels,
        "pro.cls.": classifications,
        "pro.source.": sorted({r["source"] for r in items["srv_commute"]["rows"]}),
        "pro.vb.": [m["metric"] for m in items["verbindungen"]["metrics"]],
        "pro.p12.": sorted({r["mode"] for r in items["commute_mode"]["rows"]}),
        "pro.band.": list(items["commute_bands"]["bands"]),
        "pro.independence.": sorted({row["independence"] for row in items["population"]["rows"]}),
        "pro.entry.": sorted(pages["counts"]["cordon"]["entry_kinds"]),
        "pro.status.": sorted(k for k, v in pages["counts"]["health"]["coverage_by_status"].items() if v),
        "pro.ledger.checked_": sorted({r["checked"] for r in pages["run"]["ledger"]["car"] if r["checked"]}),
        "pro.ledger.evidence_": sorted(_views.LEDGER_CHECKS),
        "tech.": sorted({r["technology"] for r in emissions.get("by_technology", [])}),
        "common.flag_": ["none", "low", "missing"],
        "common.no_value_": ["none", "low", "missing"],
    }
    unknown_prefixes = sorted(prefixes - set(enumerations))
    if unknown_prefixes:
        raise ValueError(f"atlas.js builds keys from prefixes the builder does not enumerate: {unknown_prefixes}")
    for prefix, ids in enumerations.items():
        if prefix in prefixes:
            used |= {prefix + str(item) for item in ids}
    _text.check_used(strings, used - prefixes)


def summary_rows(pages: list, settings: dict) -> list:
    """The single values of every page block that are no row of the page's own table: headline, class and exclusion
    counts, coverage, run card, ledger, cordon, health board; and the package settings that texts of several pages name
    (``page`` = ``settings``). With the page tables every number on the page is in a CSV, equal to the package
    (ADR-0273 D2)."""
    rows = [{"page": "settings", "field": name, "value": value} for name, value in settings.items()]

    def collect(page_id: str, path: str, value) -> None:
        if path in _IN_PAGE_TABLE_BY_PAGE.get(page_id, ()) or path.rsplit(".", 1)[-1] in _IN_PAGE_TABLE:
            return
        if isinstance(value, dict):
            for name, inner in value.items():
                collect(page_id, f"{path}.{name}" if path else str(name), inner)
        elif isinstance(value, (list, tuple)):
            for index, inner in enumerate(value):
                collect(page_id, f"{path}[{index}]", inner)
        else:
            rows.append({"page": page_id, "field": path, "value": value})

    for page in pages:
        collect(page["id"], "", {name: value for name, value in page.items() if name not in ("id", "register")})
    return rows


def _write(out: Path, package: dict, pages_and_tables, tokens: dict, media: list, provenance: dict) -> None:
    (out / "assets" / "fonts").mkdir(parents=True, exist_ok=True)
    (out / "data").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(WEB_DIR / "index.html", out / "index.html")
    shutil.copyfile(WEB_DIR / "atlas.js", out / "assets" / "atlas.js")
    for font in sorted((WEB_DIR / "fonts").iterdir()):
        shutil.copyfile(font, out / "assets" / "fonts" / font.name)
    faces = "".join(
        f"@font-face {{ font-family: '{tokens['font'][role]}'; font-weight: {weight}; font-style: {style}; "
        f"src: url('fonts/{file}') format('woff2'); font-display: block; }}\n" for role, weight, style, file in FONT_FACES)
    css = ("/* generated from design/tokens.json by braunschweig.analysis.atlas: do not edit */\n"
           + _tokens.css_variables(tokens) + faces + (WEB_DIR / "atlas.css").read_text(encoding="utf-8"))
    (out / "assets" / "atlas.css").write_text(css, encoding="utf-8")
    payload = json.dumps(package, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    (out / "data" / "package.js").write_text("window.ATLAS = " + payload + ";\n", encoding="utf-8")
    for page_id, (page, table) in pages_and_tables:
        table.insert(0, "run_id", provenance["run_id"])
        table.to_csv(out / "data" / f"{page_id}.csv", index=False)
        if page_id == "counts":
            empty = pd.DataFrame(page["health"]["empty"]
                                 + [{"path": folder, "state": "missing_folder"} for folder in page["health"]["missing_folders"]],
                                 columns=["path", "state"])
            empty.insert(0, "run_id", provenance["run_id"])
            empty.to_csv(out / "data" / "counts_empty_tables.csv", index=False)
    summary = pd.DataFrame(summary_rows(package["pages"], package["settings"]), columns=["page", "field", "value"])
    summary.insert(0, "run_id", provenance["run_id"])
    summary.to_csv(out / "data" / "summary.csv", index=False)
    if media:
        (out / "media").mkdir()
        for path in media:
            shutil.copyfile(path, out / "media" / Path(path).name)
    lines = [
        PROVENANCE_MARKER,
        f"run: {provenance['run_id']} (model output; NOT accepted as the status quo)",
        f"simulation commits: {json.dumps(provenance['simulation_commits'])}",
        f"indicator run manifest: {provenance['indicator_manifest']} (indicator stage commit {provenance['indicator_commit']})",
        f"count comparison manifest: {provenance['count_manifest']}",
        f"archive: {provenance['archive']} identity {json.dumps(provenance['archive_identity'])}",
        f"catalogue sha256: run {provenance['catalogue']['run']}, labels {provenance['catalogue']['labels']}"
        + (" (DIFFERENT: definitions changed since the run)" if provenance["catalogue"]["mismatch"] else ""),
        f"builder commit: {provenance['builder_commit']}",
        f"built: {provenance['built']}",
        f"sample size: {provenance['sample_size']}; CRS {provenance['crs']}; simplification (m): "
        f"{json.dumps(provenance['simplify_meters'])}",
        f"basemap: {json.dumps(provenance['basemap'])}",
        f"video: {('render run manifest ' + provenance['video_manifest']) if provenance['video_manifest'] else 'none'}",
        f"climate stage: {('run manifest ' + provenance['climate_manifest']) if provenance['climate_manifest'] else 'none (emission block pending)'}",
        f"MiD rerun: {('run manifest ' + provenance['mid_rerun_manifest']) if provenance['mid_rerun_manifest'] else 'none (commute mode gap)'}",
        *([f"  {provenance['video_notes']}"] if provenance["video_notes"] else []),
        "inputs (sha256):",
        *[f"  {name}: {digest}" for name, digest in sorted(provenance["files"].items())],
        "pages and their rows: data/<page>.csv; single numbers of the pages: data/summary.csv",
    ]
    (out / "PROVENANCE.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _git_commit(repo_root: Path) -> str:
    """The builder's code commit, with '-dirty' when the working tree differs (never silently clean)."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True,
                                check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo_root,
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as error:
        LOGGER.warning("%s no git commit of the builder (%s): provenance says unknown", _TAG, error)
        return "unknown"
    return commit + ("-dirty" if dirty else "")
