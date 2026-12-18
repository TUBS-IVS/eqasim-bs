"""A tiny synthetic run for the results page tests (not a test module: no ``test_`` prefix).

Three municipalities of 3 km x 3 km (EPSG:25832, y 5,790,000 to 5,793,000):

* A ``03101000`` (x 600-603 km, RegioStaR 72): 50,000 residents, every cell reliable;
* B ``03151001`` (x 603-606 km, RegioStaR 77): 20 residents, every person-based cell ``low_sample``;
* C ``03153001`` (x 606-609 km, RegioStaR 77): no residents, so only zone totals (US01, US04, US06) have rows.

Hand-chosen values the tests assert on: MB03 car 52.46 % in the study area (shown as 52 on every page);
MB01 numerator 100,000 trips; TS02 bus 1,000 + rail 500 vehicle-km; MB18 departures: 10 car trips at 07:00
and 4 walk trips at 08:00 in A, 2 car trips at 07:00 in B. The archive, the analysis suite outputs, the
VG250 archive, the land use, run.json, the run manifests and the BASt verdict are written by ``write_run``.
"""
from __future__ import annotations

import gzip
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import box

from braunschweig import synpp_tokens
from braunschweig.analysis import spatial
from braunschweig.emissions import inputs as emissions_inputs
from braunschweig.indicators import aggregate
from braunschweig.indicators import catalogue as catalogue_module

RUN_ID = "fixture_run"
INDICATOR_MANIFEST = "indicators-fixture"
COUNT_MANIFEST = "counts-fixture"
A, B, C = "03101000", "03151001", "03153001"
RS7 = {A: "72", B: "77", C: "77"}
BOXES = {A: box(600000, 5790000, 603000, 5793000), B: box(603000, 5790000, 606000, 5793000),
         C: box(606000, 5790000, 609000, 5793000)}
MODES = ["car", "car_passenger", "pt", "bicycle", "walk"]
#: MB03/MB04 shares per zone; outside 0.2 pp stays below the 1 pp bound of "other".
SHARES = {"car": 52.46, "car_passenger": 11.0, "pt": 7.0, "bicycle": 11.0, "walk": 18.34, "outside": 0.2,
          "truck": 0.0, "other": 0.0}
PERSON_INDICATORS = [("MB01", ""), ("MB02", ""), ("MB05", ""), ("MB06", ""), ("MB08", ""), ("MB17", ""), ("MB10", ""),
                     ("US07", ""), ("US09", "shop"), ("US12", "")]
ZONE_TOTALS = [("US04", ""), ("US06", "")]
VALUES = {"MB01": 3.0, "MB02": 82.0, "MB05": 25.0, "MB06": 58.0, "MB08": 28.0, "MB17": 17.0, "MB10": 11.0,
          "US07": 97.0, "US09": 93.0, "US12": 4000.0, "US04": 0.3, "US06": 5.0}


def _row(indicator, qualifier, system, zone, value, *, numerator=np.nan, denominator=np.nan, n=np.nan, low=False):
    return {"indicator_id": indicator, "qualifier": qualifier, "zone_system": system, "zone_id": zone,
            "group_dimension": "all", "group_value": "all", "value": value, "unit": "", "numerator": numerator,
            "denominator": denominator, "n_persons_sample": n, "low_sample": low}


def long_table() -> pd.DataFrame:
    rows = []
    person_zones = [("study_area", "study_area", False), ("regiostar7", "72", False), ("regiostar7", "77", False),
                    ("gemeinde", A, False), ("gemeinde", B, True)]
    for indicator, qualifier in PERSON_INDICATORS:
        for system, zone, low in person_zones:
            numerator = 100000.0 if (indicator, zone) == ("MB01", "study_area") else np.nan
            rows.append(_row(indicator, qualifier, system, zone, VALUES[indicator], numerator=numerator,
                             n=20 if low else 1000, low=low))
    for indicator in ("MB03", "MB04"):
        for qualifier, value in SHARES.items():
            for system, zone, low in person_zones:
                rows.append(_row(indicator, qualifier, system, zone, value, n=20 if low else 1000, low=low))
    for indicator, qualifier in ZONE_TOTALS:
        for system, zone in (("study_area", "study_area"), ("gemeinde", A), ("gemeinde", B), ("gemeinde", C)):
            rows.append(_row(indicator, qualifier, system, zone, VALUES[indicator]))
    residents = {A: 50000.0, B: 20.0, C: 0.0}
    for zone, count in residents.items():
        rows.append(_row("US01", "", "gemeinde", zone, count / 9.0, numerator=count, denominator=9.0))
    rows.append(_row("US01", "", "study_area", "study_area", 50020.0 / 27.0, numerator=50020.0, denominator=27.0))
    for qualifier, value in (("car", 1000.0), ("car/motorway", 600.0), ("car/residential", 400.0),
                             ("truck", 100.0), ("truck/motorway", 100.0)):
        rows.append(_row("TS01", qualifier, "study_area", "study_area", value))
    rows += [_row("TS02", "bus", "study_area", "study_area", 1000.0),
             _row("TS02", "rail", "study_area", "study_area", 500.0)]
    departures = {(A, "car", 7): 10.0, (A, "walk", 8): 4.0, (B, "car", 7): 2.0}
    for system, zones in (("study_area", ["study_area"]), ("gemeinde", [A, B])):
        for zone in zones:
            for mode in [*MODES, "outside", "truck", "other"]:
                for hour in range(24):
                    if zone == "study_area":
                        value = sum(v for (z, m, h), v in departures.items() if m == mode and h == hour)
                    else:
                        value = departures.get((zone, mode, hour), 0.0)
                    rows.append(_row("MB18", f"{mode}/{hour:02d}", system, zone, value))
    return pd.DataFrame(rows, columns=aggregate.LONG_COLUMNS)


def _config() -> str:
    modules = {
        "controller": {"lastIteration": "150"},
        "eqasim": {"sampleSize": "1.0", "useScheduleBasedTransport": "true"},
        "eqasim:termination": {"threshold": "0.001", "horizon": "10", "smoothing": "20"},
        "global": {"coordinateSystem": "EPSG:25832"},
        "qsim": {"flowCapacityFactor": "1.0", "storageCapacityFactor": "1.0", "endTime": "30:00:00"},
    }
    parts = ['<?xml version="1.0" ?>', "<config>"]
    for name, params in modules.items():
        parts.append(f'\t<module name="{name}" >')
        parts += [f'\t\t<param name="{key}" value="{value}" />' for key, value in params.items()]
        parts.append("\t</module>")
    parts += ['\t<module name="replanning" >', '\t\t<parameterset type="strategysettings" >',
              '\t\t\t<param name="strategyName" value="ReRoute" />', '\t\t\t<param name="subpopulation" value="null" />',
              '\t\t\t<param name="weight" value="0.1" />', "\t\t</parameterset>", "\t</module>", "</config>"]
    return "\n".join(parts) + "\n"


def _write_csv(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_archive(output_path: Path) -> None:
    matsim = output_path / "matsim_output"
    matsim.mkdir(parents=True)
    (matsim / "output_events.xml.gz").write_bytes(gzip.compress(b"<events></events>"))
    (matsim / "ARCHIVE_INFO.json").write_text(json.dumps({"created": "2026-12-18"}), encoding="utf-8")
    (matsim / "output_config.xml").write_text(_config(), encoding="utf-8")
    links = ("link;from_node;to_node;length;lanes;modes;vol_car;vol_truck;osm:way:highway;geometry\n"
             "1;n1;n2;1000;2;car;50000;3000;motorway;LINESTRING (600500 5791000, 601500 5791000)\n"
             "2;n2;n3;500;1;car;3000;0;residential;LINESTRING (601500 5791000, 602000 5791000)\n"
             "3;n3;n4;500;1;car;100;0;residential;LINESTRING (602000 5791000, 602500 5791000)\n")
    (matsim / "output_links.csv.gz").write_bytes(gzip.compress(links.encode("utf-8")))
    _write_csv(matsim / "scorestats.csv", "iteration;avg_executed\n0;-30.0\n1;-1.234\n")
    _write_csv(matsim / "modestats.csv", "iteration;car;car_passenger;pt;bicycle;walk\n"
                                         "0;0.5;0.1;0.1;0.1;0.2\n1;0.5246;0.11;0.07;0.11;0.1854\n")
    _write_csv(matsim / "stuck_analysis.csv", "iteration;count\n0;100\n1;10\n")
    _write_csv(matsim / "stopwatch.csv", "iteration;BEGIN iteration;iteration\n0;10:00:00;00:30:00\n1;10:30:00;00:40:00\n")
    _write_csv(matsim / "eqasim_termination.csv", "iteration;indicator:mode_share:car\n0;0.6\n1;0.63\n")
    _write_csv(matsim / "analysis" / "general" / "run_info.csv", "info;value\n")  # header only: a defect to report
    analysis = output_path / "analysis"
    (analysis / "stuck").mkdir(parents=True)
    (analysis / "stuck" / "stuck_summary.json").write_text(json.dumps({"by_subpopulation": {"residents": {
        "n_persons": 50020, "n_stuck": 5, "share_stuck": 0.0001, "by_mode": {"walk": 5}}}}), encoding="utf-8")
    (analysis / "analysis_suite_summary.json").write_text(json.dumps(
        {"ran": ["mid_validation"], "skipped": [], "failed": []}), encoding="utf-8")
    metrics = ["trips_per_person", "mobility_rate", "trips_per_mobile_person", "tours_per_mobile", "participation_work",
               "participation_education", "participation_shop", "participation_leisure", "purpose_share_work",
               "purpose_share_education", "purpose_share_shop", "purpose_share_leisure", "purpose_share_other",
               "purpose_share_escort"]
    headline = "segment,metric,model,srv,delta_pp,n_srv\n" + "".join(
        f"all,{m},{0.8456 if m == 'mobility_rate' else 0.5},{0.8437 if m == 'mobility_rate' else 0.5},"
        f"{0.19 if m == 'mobility_rate' else 0.0},100\n" for m in metrics)
    _write_csv(analysis / "plan_structure_vs_srv" / "headline.csv", headline)
    _write_csv(analysis / "departure_time_vs_srv" / "comparison.csv",
               "segment,purpose,position,bin_15min,share_model,share_srv_derounded\n"
               + "".join(f"all,all,all,{b},0.25,0.25\n" for b in range(4)))
    _write_csv(analysis / "departure_time_vs_srv" / "emd.csv",
               "segment,purpose,position,emd_vs_derounded\nall,all,all,0.00664\n")
    _write_csv(analysis / "mid_validation" / "commute_mean_vs_p13.csv",
               "ars5,kreis,mean_synthetic_km,mean_mid_km,delta_km\n03101,SK Braunschweig,27.95,19.1,8.85\n")
    _write_csv(analysis / "mid_validation" / "license_vs_p17_1.csv",
               "ars5,kreis,synthetic_pct,mid_pct,delta_pp\n03101,SK Braunschweig,85.7,82.0,3.7\n")
    _write_csv(analysis / "mid_validation" / "employment_vs_p9.csv",
               "ars5,kreis,synthetic_pct,mid_pct,delta_pp\n03101,SK Braunschweig,62.6,51.0,11.6\n")
    (analysis / "mid_validation" / "report.json").write_text(json.dumps({"mode_share_commute_vs_p12_1": []}),
                                                             encoding="utf-8")
    quality = "control,family,independence,n_cells,srmse,mean_abs_delta_pp\nsex,census,fit_check,16,0.0046,0.24\n"
    _write_csv(analysis / "popsim_validation" / "quality_summary.csv", quality)
    _write_csv(analysis / "population_validation" / "quality_summary.csv",
               quality.replace("fit_check", "partially_independent"))


def write_stage(stage_dir: Path, output_path: Path) -> None:
    stage_dir.mkdir(parents=True)
    long = long_table()
    long.to_csv(stage_dir / "indicators_long.csv.gz", index=False)
    report = {
        "archive_info": emissions_inputs.archive_identity(output_path), "sample_size": 1.0,
        "catalogue_sha256": synpp_tokens.text_file_sha256(catalogue_module.CATALOGUE_FILE),
        "settings": {"proximity_threshold_meters": 1000.0},
        "counts": {"residents": 50020, "links_total": 3, "homes_from_activities": 50000,
                   "homes_from_plan_first_activity": 20, "residents_without_home": 0,
                   "resident homes_outside_municipalities": 0, "resident homes_total": 50020,
                   "links_outside_municipalities": 0, "workplaces_outside_municipalities": 0, "workplaces_total": 10,
                   "mb18_departures_after_24h": 0, "mb18_resident_trips": 16},
        "coverage": {"produced": sorted(set(long["indicator_id"]))},
        "rows": int(len(long)), "low_sample_rows": int(long["low_sample"].sum()),
    }
    (stage_dir / "indicators_report.json").write_text(json.dumps(report), encoding="utf-8")
    relations = "hypothesis_id,explanatory,outcome,expected_sign,mechanism,spearman_rho,n_municipalities,observed_sign_matches,status\n"
    for hypothesis_id, x, y in (("H01", "US01", "MB17"), ("H02", "US01", "MB04:car"), ("H03", "US04", "MB03:walk"),
                                ("H04", "US06", "MB03:walk"), ("H05", "US07", "MB03:pt"), ("H06", "US09:shop", "MB03:walk"),
                                ("H07", "US07", "MB10"), ("H08", "US12", "MB17")):
        relations += f"{hypothesis_id},{x},{y},-,mechanistic,-0.5,1,True,computed\n"
    (stage_dir / "indicator_relations_gemeinde.csv").write_text(relations, encoding="utf-8")
    link_zones = "link,study_area,gemeinde,regiostar7\n" + "".join(
        f"{i},study_area,{zone},{RS7[zone]}\n" for i, zone in enumerate((A, B, C), start=1))
    (stage_dir / "link_zones.csv.gz").write_bytes(gzip.compress(link_zones.encode("utf-8")))


def write_vg250(path: Path) -> None:
    layer = gpd.GeoDataFrame({"ARS": ["031010000000", "031510001001", "031530001001"],
                              "GEN": ["Astadt", "Bdorf", "Cforst"]},
                             geometry=[BOXES[A], BOXES[B], BOXES[C]], crs="EPSG:25832")
    gpkg = path.with_suffix(".gpkg")
    layer.to_file(gpkg, layer="vg250_gem", driver="GPKG")
    with zipfile.ZipFile(path, "w") as handle:
        handle.write(gpkg, spatial.VG250_INNER)


def write_landuse(path: Path) -> None:
    gpd.GeoDataFrame({"layer": ["Forstwirtschaft", "Wasserwirtschaft", "Wohnnutzung"]},
                     geometry=[box(606500, 5790500, 608500, 5792500), box(600500, 5790500, 601500, 5791000),
                               box(600000, 5792000, 600500, 5792500)], crs="EPSG:25832").to_parquet(path)


def write_records(runs_dir: Path, repo_root: Path, output_path: Path) -> Path:
    runs_dir.mkdir(parents=True)
    artifact = "docs/runs/artifacts/counts-fixture/verdict_fixture_run.csv"
    (runs_dir / f"{INDICATOR_MANIFEST}.yml").write_text(
        f"id: {INDICATOR_MANIFEST}\nrepository:\n  commit: abc12345\n", encoding="utf-8")
    (runs_dir / f"{COUNT_MANIFEST}.yml").write_text(
        f"id: {COUNT_MANIFEST}\nartifacts:\n- {artifact}\n", encoding="utf-8")
    _write_csv(repo_root / artifact,
               "DZ_Nr,DZ_Name,road,count_kfz,model_kfz,relative_difference_pct,sqv,verdict,count_sv_share_pct,"
               "model_sv_share_pct\n1,Nord,A2,1000,900,-10.0,0.900,pass,20.0,15.0\n2,Sued,A39,,,,,,,\n")
    _write_csv(repo_root / "eqasim-data" / "data" / "braunschweig" / "counts" / "bast_dz_2024_study_area.csv",
               "DZ_Nr,Koor_UTM32_E,Koor_UTM32_N\n1,601000,5791000\n2,604000,5791500\n")
    record = output_path.parent / "run.json"
    record.write_text(json.dumps({"run_name": RUN_ID, "setup": {"repositories": {
        "eqasim-bs": {"commit": "7ce106acf29176ec"}, "eqasim-java-bs": {"commit": "8f0d5d75d6cff512"}}}}),
        encoding="utf-8")
    return record


def write_run(root: Path) -> dict:
    """Every input of a build under ``root``; returns the keyword arguments of ``build.build``."""
    output_path = root / "output"
    write_archive(output_path)
    write_stage(root / "stage", output_path)
    write_vg250(root / "vg250.zip")
    write_landuse(root / "landuse.parquet")
    record = write_records(root / "runs", root / "repo", output_path)
    return {"run_id": RUN_ID, "indicator_manifest_id": INDICATOR_MANIFEST, "count_manifest_id": COUNT_MANIFEST,
            "indicators_dir": root / "stage", "archive_dir": output_path, "run_record": record,
            "vg250_zip": root / "vg250.zip", "landuse": root / "landuse.parquet", "out": root / "page",
            "runs_dir": root / "runs", "repo_root": root / "repo"}
