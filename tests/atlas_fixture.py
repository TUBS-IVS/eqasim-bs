"""A tiny synthetic run for the results page tests (not a test module: no ``test_`` prefix).

Three municipalities of 3 km x 3 km (EPSG:25832, y 5,790,000 to 5,793,000):

* A ``03101000`` (x 600-603 km, RegioStaR 72): 50,000 residents, every cell reliable;
* B ``03151001`` (x 603-606 km, RegioStaR 77): 20 residents, every person-based cell ``low_sample``;
* C ``03153001`` (x 606-609 km, RegioStaR 77): no residents, so only zone totals (US01, US04, US06) have rows.

Hand-chosen values the tests assert on: MB03 car 52.46 % in the study area (shown as 52 on every page);
MB01 numerator 100,000 trips; TS02 bus 1,000 + rail 500 vehicle-km; MB18 departures: 10 car trips at 07:00
and 4 walk trips at 08:00 in A, 2 car trips at 07:00 in B. The archive, the analysis suite outputs, the
VG250 archive, the land use, run.json, the run manifests (with the digests of the files they record), the BASt verdict
and a ``views.yml`` that knows the fixture's count manifest are written by ``write_run``.

Results page v2: 50,020 residents, 5 of them with a trip across the border (the indicator stage counts
them, ADR-0221); five stuck events on three links and one without a link (MATSim's "Stuck Agents" = 4 links);
per-mode figures (walk teleported at 1.25 m/s), the EU SU.1 classes, every group value of views.yml (one low_sample
cell), the comparison and cordon outputs, Data Registry records for the about page, and optional inputs written on
demand: a climate stage (``write_climate``) and a rerun of the MiD validation (``write_mid_rerun``).
"""
from __future__ import annotations

import gzip
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml
from shapely.geometry import box

from braunschweig import synpp_tokens
from braunschweig.analysis import spatial
from braunschweig.analysis.atlas import inputs as atlas_inputs
from braunschweig.analysis.atlas import views as atlas_views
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
PERSON_INDICATORS = [("MB01", ""), ("MB02", ""), ("MB05", ""), ("MB06", ""), ("MB07", ""), ("MB08", ""), ("MB09", ""),
                     ("MB17", ""), ("MB10", ""), ("MB11", ""), ("MB12", ""), ("US05", ""), ("US07", ""), ("US08", "shop"),
                     ("US08", "education"), ("US09", "shop"), ("US12", ""), ("CI11", ""), ("CI11", "bev"),
                     ("CI11", "phev"), ("CI12", "")]
ZONE_TOTALS = [("US04", ""), ("US06", "")]
#: Zone totals of the urban-form maps (with settlement types); US10 is per resident: C has no value.
FORM_TOTALS = {"US02": {A: 120.0, B: 1.0, C: 0.0}, "US03": {A: 5700.0, B: 3.0, C: 0.1},
               "US10": {A: 18.8, B: 400.0, C: float("nan")}}
VALUES = {"MB01": 3.0, "MB02": 82.0, "MB05": 25.0, "MB06": 58.0, "MB07": 17.17, "MB08": 28.0, "MB09": 29.78,
          "MB17": 17.0, "MB10": 11.0, "MB11": 16.78, "MB12": 1.2016, "US05": 79.1, "US07": 97.0, "US08": 367.08,
          "US09": 93.0, "US12": 4000.0, "US04": 0.3, "US06": 5.0, "CI11": 5.89, "CI12": 17.85}
#: Qualifier-specific values (indicator, qualifier) overriding VALUES.
QUALIFIED = {("US08", "education"): 575.4, ("CI11", "bev"): 4.27, ("CI11", "phev"): 1.63}
#: MB13 mean trip distance (km) and MB14 mean speed (km/h) by mode; walk moves at the configured 4.5 km/h.
MB13 = {"car": 11.06, "car_passenger": 10.46, "pt": 13.55, "bicycle": 3.25, "walk": 0.58}
MB14 = {"car": 36.29, "car_passenger": 41.51, "pt": 18.48, "bicycle": 15.007, "walk": 4.5025}
#: Trips of the residents with main mode outside (MB03 numerator): counted under the per-mode table.
OUTSIDE_TRIPS = 7
MB16 = {"walking": 582181.0, "cycling": 347228.0, "individual_motorised": 1980227.0, "public_transport": 210945.0,
        "other": 0.0, "unknown_leaves_model": 0.0}
#: Group values of every dimension of views.yml; MB01 by income quintile is hand-chosen, the cell
#: pt_subscription=other_ticket is low_sample (shown without a value, counted).
GROUPS = {"income_quintile": ["q1", "q2", "q3", "q4", "q5"], "age_band": ["0-17", "18-29", "30-64", "65+"],
          "sex": ["f", "m"], "employed": ["true", "false"], "car_availability": ["none", "some", "all"],
          "pt_subscription": ["never_pt", "single_ticket", "multi_ride_ticket", "weekly_monthly_no_subscription",
                              "monthly_or_annual_subscription", "deutschlandticket", "job_or_semester_ticket",
                              "other_ticket"]}
GROUP_MB01 = {"q1": 2.6365, "q5": 3.2022}
CI13 = {"petrol_incl_hev/euro_5_6c": 10.0, "zev/none": 2.0, "diesel_incl_hev/euro_6d": 3.0}
#: Residents (persons without a subpopulation), and how many of them have a trip across the border (isOutside true).
RESIDENTS, RESIDENTS_CROSS_BORDER = 50020, 5


def _row(indicator, qualifier, system, zone, value, *, numerator=np.nan, denominator=np.nan, n=np.nan, low=False,
         group=("all", "all")):
    return {"indicator_id": indicator, "qualifier": qualifier, "zone_system": system, "zone_id": zone,
            "group_dimension": group[0], "group_value": group[1], "value": value, "unit": "", "numerator": numerator,
            "denominator": denominator, "n_persons_sample": n, "low_sample": low}


def long_table() -> pd.DataFrame:
    rows = []
    person_zones = [("study_area", "study_area", False), ("regiostar7", "72", False), ("regiostar7", "77", False),
                    ("gemeinde", A, False), ("gemeinde", B, True)]
    for indicator, qualifier in PERSON_INDICATORS:
        for system, zone, low in person_zones:
            numerator = 100000.0 if (indicator, zone) == ("MB01", "study_area") else np.nan
            value = QUALIFIED.get((indicator, qualifier), VALUES[indicator])
            rows.append(_row(indicator, qualifier, system, zone, value, numerator=numerator,
                             n=20 if low else 1000, low=low))
    for indicator, values in (("MB13", MB13), ("MB14", MB14)):
        for qualifier in [*MODES, *(["truck", "other"] if indicator == "MB13" else [])]:
            for system, zone, low in person_zones:
                rows.append(_row(indicator, qualifier, system, zone, values.get(qualifier, np.nan),
                                 n=20 if low else 1000, low=low))
    for name, value in MB16.items():
        rows.append(_row("MB16", name, "study_area", "study_area", value))
    for qualifier, value in CI13.items():
        rows.append(_row("CI13", qualifier, "study_area", "study_area", value))
    for indicator, by_zone in FORM_TOTALS.items():
        rows.append(_row(indicator, "", "study_area", "study_area", 74.5))
        for code in ("72", "77"):
            rows.append(_row(indicator, "", "regiostar7", code, by_zone[A] if code == "72" else by_zone[B]))
        for zone, value in by_zone.items():
            rows.append(_row(indicator, "", "gemeinde", zone, value))
    for qualifier, value in (("HO.3_access_nodes", 7250.0), ("AC.1_any_peak_window", 1175.0),
                             ("AC.1_all_peak_windows", 701.0)):
        rows.append(_row("TS05", qualifier, "study_area", "study_area", value))
    for qualifier, value in (("congestion_index/all", 0.851), ("avg_speed_kmh/all", 43.867),
                             ("congestion_index/unclassified", 0.851), ("avg_speed_kmh/unclassified", 43.867)):
        rows.append(_row("TS03", qualifier, "study_area", "study_area", value))
    for dimension, values in GROUPS.items():
        for value in values:
            low = (dimension, value) == ("pt_subscription", "other_ticket")
            group = (dimension, value)
            for qualifier, share in SHARES.items():
                rows.append(_row("MB03", qualifier, "study_area", "study_area", share, n=3 if low else 900, low=low,
                                 group=group))
            for indicator in ("MB01", "MB05", "MB17"):
                figure = GROUP_MB01.get(value, VALUES["MB01"]) if indicator == "MB01" else VALUES[indicator]
                rows.append(_row(indicator, "", "study_area", "study_area", figure, n=3 if low else 900, low=low,
                                 group=group))
    for indicator in ("MB03", "MB04"):
        for qualifier, value in SHARES.items():
            for system, zone, low in person_zones:
                trips = 100.0 if qualifier in MODES else OUTSIDE_TRIPS if qualifier == "outside" else 0.0
                rows.append(_row(indicator, qualifier, system, zone, value, n=20 if low else 1000, low=low,
                                 numerator=trips if indicator == "MB03" else np.nan))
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


def _config(sample_size: float) -> str:
    modules = {
        "controller": {"lastIteration": "150"},
        "eqasim": {"sampleSize": str(sample_size), "useScheduleBasedTransport": "true"},
        "eqasim:termination": {"threshold": "0.001", "horizon": "10", "smoothing": "20"},
        "global": {"coordinateSystem": "EPSG:25832"},
        "qsim": {"flowCapacityFactor": "1.0", "storageCapacityFactor": "1.0", "endTime": "30:00:00"},
    }
    parts = ['<?xml version="1.0" ?>', "<config>"]
    for name, params in modules.items():
        parts.append(f'\t<module name="{name}" >')
        parts += [f'\t\t<param name="{key}" value="{value}" />' for key, value in params.items()]
        parts.append("\t</module>")
    parts += ['\t<module name="routing" >', '\t\t<parameterset type="teleportedModeParameters" >',
              '\t\t\t<param name="mode" value="walk" />', '\t\t\t<param name="teleportedModeSpeed" value="1.25" />',
              "\t\t</parameterset>", "\t</module>"]
    parts += ['\t<module name="replanning" >', '\t\t<parameterset type="strategysettings" >',
              '\t\t\t<param name="strategyName" value="ReRoute" />', '\t\t\t<param name="subpopulation" value="null" />',
              '\t\t\t<param name="weight" value="0.1" />', "\t\t</parameterset>", "\t</module>", "</config>"]
    return "\n".join(parts) + "\n"


def _write_csv(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_archive(output_path: Path, sample_size: float = 1.0) -> None:
    matsim = output_path / "matsim_output"
    matsim.mkdir(parents=True)
    (matsim / "output_events.xml.gz").write_bytes(gzip.compress(b"<events></events>"))
    (matsim / "ARCHIVE_INFO.json").write_text(json.dumps({"created": "2026-12-18"}), encoding="utf-8")
    (matsim / "output_config.xml").write_text(_config(sample_size), encoding="utf-8")
    links = ("link;from_node;to_node;length;lanes;modes;vol_car;vol_truck;osm:way:highway;geometry\n"
             "1;n1;n2;1000;2;car;50000;3000;motorway;LINESTRING (600500 5791000, 601500 5791000)\n"
             "2;n2;n3;500;1;car;3000;0;residential;LINESTRING (601500 5791000, 602000 5791000)\n"
             "3;n3;n4;500;1;car;100;0;residential;LINESTRING (602000 5791000, 602500 5791000)\n")
    (matsim / "output_links.csv.gz").write_bytes(gzip.compress(links.encode("utf-8")))
    _write_csv(matsim / "scorestats.csv", "iteration;avg_executed\n0;-30.0\n1;-1.234\n")
    _write_csv(matsim / "modestats.csv", "iteration;car;car_passenger;pt;bicycle;walk\n"
                                         "0;0.5;0.1;0.1;0.1;0.2\n1;0.5246;0.11;0.07;0.11;0.1854\n")
    _write_csv(matsim / "stuck_analysis.csv", "iteration;count\n0;100\n1;5\n")
    _write_csv(matsim / "stopwatch.csv", "iteration;BEGIN iteration;mobsim;iteration\n"
                                         "0;10:00:00;00:20:00;00:30:00\n1;10:30:00;00:25:00;00:40:00\n")
    # the last row carries the label of the row before it (the defect of #772)
    _write_csv(matsim / "eqasim_termination.csv", "iteration;indicator:mode_share:car;criterion:mode_share:car\n"
                                                  "0;0.6;\n0;0.63;0.0005\n")
    _write_csv(matsim / "traveldistancestats.csv", "ITERATION;avg. Average Leg distance;avg. Average Trip distance\n"
                                                   "0;4378.9;10945.18\n1;4489.6;11202.23\n")
    persons = ["person;subpopulation;isOutside"] + [f"r{i};;false" for i in range(RESIDENTS - RESIDENTS_CROSS_BORDER)] \
        + [f"x{i};;true" for i in range(RESIDENTS_CROSS_BORDER)] + ["freight_1;freight;", "c1;incommuter;true"]
    (matsim / "output_persons.csv.gz").write_bytes(gzip.compress(("\n".join(persons) + "\n").encode("utf-8")))
    (output_path / "fixture_meta.json").write_text(json.dumps({"sampling_rate": 1.0, "hts": "entd", "random_seed": 1234,
                                                               "version": "0.1.0-bs", "commit": "7ce106ac"}),
                                                   encoding="utf-8")
    population = matsim / "analysis" / "population"
    # MATSim's StuckAgentAnalysis writes the number of distinct stuck LINKS into the row "Stuck Agents"
    _write_csv(population / "stuck_agents.csv", "Total mobile Agents,49000,user-group\nStuck Agents,4,person-circle-xmark\n"
                                                "Proportion of stuck agents,.01%,chart-pie\n")
    _write_csv(population / "mode_share.csv", "dist_group,main_mode,subpopulation,groupOfSubpopulation,modelType,"
                                              "Count [trip_id],share_total\n"
               "0 - 1000,walk,,u,u,70,0\n0 - 1000,car,,u,u,20,0\n0 - 1000,bicycle,,u,u,10,0\n0 - 1000,outside,,u,u,5,0\n"
               "0 - 1000,car,freight,u,u,99,0\n20000+,car,,u,u,5246,0\n20000+,pt,,u,u,4754,0\n")
    _write_csv(matsim / "analysis" / "general" / "run_info.csv", "info;value\n")  # header only: a defect to report
    analysis = output_path / "analysis"
    (analysis / "stuck").mkdir(parents=True)
    (analysis / "stuck" / "stuck_summary.json").write_text(json.dumps({"n_stuck": 5, "by_subpopulation": {"residents": {
        "n_persons": RESIDENTS, "n_stuck": 5, "share_stuck": 0.0001,
        "by_mode": {"walk": 3, "pt": 1, "none": 1}}}}), encoding="utf-8")
    # five stuck events on three links and one without a link (MATSim counts it as link "unknown"): 4 links
    _write_csv(analysis / "stuck" / "stuck_agents.csv", "person;time;leg_mode;link;subpopulation;frozen;at_end\n"
               "x0;108000;walk;10;residents;True;True\nr1;108000;walk;10;residents;False;True\n"
               "r2;50000;pt;11;residents;False;False\nr3;108000;walk;12;residents;False;True\n"
               "r4;108000;;;residents;False;True\n")
    _write_compare_outputs(output_path, sample_size)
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


def _write_compare_outputs(output_path: Path, sample_size: float) -> None:
    """The analysis outputs of the comparisons and cordon pages (hand-chosen values the tests assert on)."""
    analysis = output_path / "analysis"
    _write_csv(analysis / "commute_day_state_phase_a" / "work_participation_by_kreis.csv",
               "code,n_employed,n_with_work_trip,share_work_trip,share_no_work_trip,srv_n_persons,srv_share_work_trip,"
               "srv_share_home_office_day,srv_share_neither,delta_work_trip_pp\n"
               "03101,100,63,0.628336,0.371664,2268,0.627528,0.178,0.194,0.080865\n"
               "03103,100,66,0.655444,0.344556,0,,,,\n"
               "zgb,200,129,0.634523,0.365477,8016,0.651122,0.14,0.21,-1.659966\n")
    _write_csv(analysis / "mid_validation" / "commute_bands_vs_p13.csv",
               "ars5,kreis,band,synthetic_pct,mid_pct\n3101,SK Braunschweig,d_0,1.582685,2.105263\n"
               "3101,SK Braunschweig,d_0_5,31.460592,24.210526\n")
    _write_csv(analysis / "mid_validation" / "education_distance_vs_t43.csv",
               "regiostar7,level,n_pupils,mean_synthetic_km,target_km,routed_km,delta_km\n72,grundschule,16363,1.40,1.54,2.0,-0.14\n")
    srv = analysis / "srv_distance_validation"
    _write_csv(srv / "commute_by_kreis.csv", "code,scope,emd,noise_floor,classification,source,n_reference_persons\n"
               "03101,all,0.034794,0.020524,ok,srv,1272\n03157,all,0.080341,0.027274,gap,srv,581\n"
               "zgb,all,0.0378,0.012268,ok,srv,4543\n03101,inter,0.064375,0.024516,ok,srv,353\n")
    (srv / "decisions.json").write_text(json.dumps({"work": {"all": {"build": True, "gap_codes": ["03157", "zgb"]}}}),
                                        encoding="utf-8")
    (srv / "provenance.json").write_text(json.dumps({"parameters": {"emd_threshold": 0.08, "min_persons": 200}}),
                                         encoding="utf-8")
    _write_csv(srv / "education_by_kreis_level.csv", "code,education_level,emd,noise_floor,classification,n_reference_persons\n"
               "03101,kindergarten,0.050736,0.036517,ok,188\n03103,kindergarten,0.080332,0.031966,gap,241\n"
               "zgb,kindergarten,0.019190,0.020245,ok,647\n")
    _write_csv(analysis / "verbindungen" / "verbindungen_validation_summary.csv",
               "# REFERENCE ROLE: FIT -- the OD was calibrated to this reference, not independent validation.\n"
               "# VerBindungen validation (fixture)\nmetric,value\nunassigned_person_share,0.1278\nweighted_tvd,0.11725\n"
               "censored_model_share,0.01656\nn_origins_compared,41\nband_emd,0.14483\nintra_cell_share_model,0.4375\n"
               "intra_cell_share_reference,0.46874\nmargin_srmse,0.08294\nmargin_pearson_r,0.99845\nreference_role,fit\n")
    _write_csv(output_path / "integerizer_quality" / "error_by_kreis.csv",
               "kreis,mean_total_abs_error,sum_total_abs_error,n_cells\n3101.0,16.351672,77278,4726\n")
    _write_csv(analysis / "students_vs_srv" / "student_level_by_kreis.csv",
               "code,model_student_share_adults,srv_student_share_adults,difference_in_se_adults\n"
               "03101,0.055463,0.077650,-3.213607\n03103,0.022648,,\n03ZGB,0.028738,0.042440,-5.427486\n")
    cordon = analysis / "cordon"
    _write_csv(cordon / "gate_volumes.csv", "gate_id,inbound,outbound,n_kreise,gate_x,gate_y\n"
               "gate_0000,3757,4804,165,601000,5791000\ngate_0004,5830,2021,99,604000,5791500\n")
    _write_csv(cordon / "gates.csv", "entry_x,entry_y,entry_kind,direction,mode,n,gate_id\n"
               "1,1,real_origin,ein,car,60,gate_0000\n604000,5791500,road_gate,ein,car,25,gate_0004\n"
               "1,1,real_origin,ein,pt,15,gate_0000\n2,2,rail_station,ein,pt,10,gate_0000\n3,3,road_gate,ein,car,3,\n")
    _write_csv(cordon / "commuter_validation.csv", "ars5,direction,n,n_target,n_scaled,abs_dev,pct_dev\n"
               f"1001,ein,10,10,{10 / sample_size:.0f},0,0.0\n1002,ein,40,41,{40 / sample_size:.0f},-1,-2.4\n")


def write_registry(repo_root: Path, dataset_ids: list) -> None:
    """Minimal Data Registry records for the data sources the about page lists."""
    folder = repo_root / "docs" / "registry" / "data"
    folder.mkdir(parents=True, exist_ok=True)
    for dataset_id in dataset_ids:
        (folder / f"{dataset_id}.yml").write_text(
            f"dataset: {dataset_id}\ntitle: Title of {dataset_id}\nprovider: Provider\nvintage: |\n  2023\n  edition\n"
            "licensing:\n  license: CC BY 4.0\n", encoding="utf-8")


def write_manifest(runs_dir: Path, manifest_id: str, files: list, **fields) -> None:
    """A run manifest that records the sha256 of ``files`` in its notes, as the committed ones do."""
    notes = "; ".join(f"{path.name} sha256 {atlas_inputs.sha256(path)}" for path in files)
    (runs_dir / f"{manifest_id}.yml").write_text(yaml.safe_dump({"id": manifest_id, "status": {"notes": notes}, **fields}),
                                                 encoding="utf-8")


def write_climate(root: Path, runs_dir: Path) -> dict:
    """A climate stage directory (CI rows of braunschweig.indicators.climate), the emission summary report and a run
    manifest; returns the keyword arguments of ``build.build`` that add them."""
    stage = root / "climate"
    stage.mkdir(parents=True)
    rows = [("CI01", "CO2_rep", "study_area", "study_area", 7122.43), ("CI04", "CO2_rep", "study_area", "study_area", 221.65),
            ("CI06", "FC_MJ", "study_area", "study_area", 3.298), ("CI15", "FC_MJ", "study_area", "study_area", 29438.3),
            ("CI15", "FC_MJ/electricity", "study_area", "study_area", 100.4),
            ("CI15", "FC_MJ/petrol", "study_area", "study_area", 20000.6),
            ("CI15", "FC_MJ/car", "study_area", "study_area", 19562.6),  # by vehicle class: no technology row
            ("CI05", "NOx", "study_area", "study_area", 13137.8), ("CI05", "NOx/per_resident", "study_area", "study_area", 12.592),
            ("CI14", "CO2_rep", "study_area", "study_area", 5000.4), ("CI14", "NOx", "study_area", "study_area", 9000.2),
            ("CI14", "CO2_rep/per_km2", "study_area", "study_area", 1.9),
            ("CI14", "CO2_rep/per_km2", "regiostar7", "72", 0.7), ("CI14", "CO2_rep/per_km2", "regiostar7", "77", 6.2),
            ("CI14", "CO2_rep/per_km2", "gemeinde", A, 0.7), ("CI14", "CO2_rep/per_km2", "gemeinde", B, 0.1),
            ("CI14", "CO2_rep/per_km2", "gemeinde", C, 12.0),
            ("CI03", "territorial_per_resident", "study_area", "study_area", 0.0999)]
    pd.DataFrame([_row(*r) for r in rows], columns=aggregate.LONG_COLUMNS).to_csv(
        stage / "climate_indicators_long.csv", index=False)
    report = {"settings": {"co2": "CO2_rep", "energy": "FC_MJ", "air": ["NOx"]}, "residents_scaled": float(RESIDENTS),
              "per_link": {"counts": {"links_in_emission_file": 3, "links_matched": 3, "links_outside_territory": 1},
                           "pollutants": {"CO2_rep": {"study_area_kg": 5000400.0, "all_links_kg": 6000000.0,
                                                      "summary_before_24h_kg": 7000000.0, "summary_total_kg": 7070000.0}}}}
    (stage / "climate_indicators_report.json").write_text(json.dumps(report), encoding="utf-8")
    emissions = root / "emissions_summary_report.json"
    emissions.write_text(json.dumps({"settings": {"computation_method": "StopAndGoFraction"},
                                     "hbefa_tables": {"cold_average": {"case": "HBEFA 5.1 fixture"}},
                                     "excluded_types": ["Bus"],
                                     "summary": {"pollutants": {"CO2_rep": {"total_kg": 7122430.0}}}}), encoding="utf-8")
    write_manifest(runs_dir, "climate-fixture", [stage / "climate_indicators_long.csv",
                                                 stage / "climate_indicators_report.json", emissions],
                   configuration={"notes": f"Compute stage: run {INDICATOR_MANIFEST}."})
    return {"climate_dir": stage, "climate_manifest_id": "climate-fixture", "emissions_report": emissions}


def write_mid_rerun(root: Path, runs_dir: Path, output_path: Path) -> dict:
    """The rerun of run_mid_validation with the simulated trips, and its run manifest."""
    folder = root / "mid_rerun"
    folder.mkdir(parents=True)
    report = {"output_dir": str(output_path), "eqasim_trips_path": str(output_path / "matsim_output" / "eqasim_trips.csv.gz"),
              "mode_share_pct": {"car": 52.54, "walk": 18.7},
              "mode_share_commute_vs_p12_1": [{"mode": "Car", "synthetic_pct": 78.04, "mid_pct": 70.0, "delta_pp": 8.04},
                                              {"mode": "PT", "synthetic_pct": 9.0, "mid_pct": 11.0, "delta_pp": -2.0}]}
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    write_manifest(runs_dir, "mid-rerun-fixture", [folder / "report.json"])
    return {"mid_rerun_dir": folder, "mid_rerun_manifest_id": "mid-rerun-fixture"}


def write_stage(stage_dir: Path, output_path: Path, sample_size: float = 1.0) -> None:
    stage_dir.mkdir(parents=True)
    long = long_table()
    long.to_csv(stage_dir / "indicators_long.csv.gz", index=False)
    report = {
        "archive_info": emissions_inputs.archive_identity(output_path), "sample_size": sample_size,
        "catalogue_sha256": synpp_tokens.text_file_sha256(catalogue_module.CATALOGUE_FILE),
        "settings": {"proximity_threshold_meters": 1000.0},
        "counts": {"residents": RESIDENTS, "links_total": 3, "homes_from_activities": 50000,
                   "homes_from_plan_first_activity": 20, "residents_without_home": 0,
                   "resident homes_outside_municipalities": 0, "resident homes_total": 50020,
                   "links_outside_municipalities": 0, "workplaces_outside_municipalities": 0, "workplaces_total": 10,
                   "mb18_departures_after_24h": 0, "mb18_resident_trips": 16, "mb18_last_hour": 23},
        "coverage": {"produced": sorted(set(long["indicator_id"])),
                     "by_status": {"computed": sorted(set(long["indicator_id"])), "pending_emission_factors": ["CI01"],
                                   "not_modellable": []}},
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


def write_records(runs_dir: Path, repo_root: Path, output_path: Path, stage_dir: Path) -> Path:
    runs_dir.mkdir(parents=True)
    artifact = "docs/runs/artifacts/counts-fixture/verdict_fixture_run.csv"
    write_manifest(runs_dir, INDICATOR_MANIFEST, [stage_dir / "indicators_long.csv.gz", stage_dir / "indicators_report.json"],
                   repository={"commit": "abc12345"})
    write_manifest(runs_dir, COUNT_MANIFEST, [], artifacts=[artifact])
    _write_csv(repo_root / artifact,
               "DZ_Nr,DZ_Name,road,count_kfz,model_kfz,relative_difference_pct,sqv,verdict,count_sv_share_pct,"
               "model_sv_share_pct\n1,Nord,A2,1000,900,-10.0,0.900,pass,20.0,15.0\n2,Sued,A39,,,,,,,\n")
    _write_csv(repo_root / "eqasim-data" / "data" / "braunschweig" / "counts" / "bast_dz_2024_study_area.csv",
               "DZ_Nr,Koor_UTM32_E,Koor_UTM32_N\n1,601000,5791000\n2,604000,5791500\n")
    record = output_path.parent / "run.json"
    record.write_text(json.dumps({"run_name": RUN_ID, "run_dir": str(output_path.parent), "setup": {"repositories": {
        "eqasim-bs": {"commit": "7ce106acf29176ec"}, "eqasim-java-bs": {"commit": "8f0d5d75d6cff512"}}}}),
        encoding="utf-8")
    return record


def write_views(path: Path) -> Path:
    """The committed display settings plus what the count page states about the fixture's count manifest."""
    settings = atlas_views.load()
    settings["count_comparisons"].append({**settings["count_comparisons"][0], "manifest": COUNT_MANIFEST, "year": 2031})
    path.write_text(yaml.safe_dump(settings, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def write_run(root: Path, sample_size: float = 1.0) -> dict:
    """Every input of a build under ``root``; returns the keyword arguments of ``build.build``. ``sample_size`` is what
    the config and the stage report say of the same small tables."""
    output_path = root / "output"
    write_archive(output_path, sample_size)
    write_stage(root / "stage", output_path, sample_size)
    write_vg250(root / "vg250.zip")
    write_landuse(root / "landuse.parquet")
    record = write_records(root / "runs", root / "repo", output_path, root / "stage")
    write_registry(root / "repo", atlas_views.load()["about"]["data_sources"])
    return {"run_id": RUN_ID, "indicator_manifest_id": INDICATOR_MANIFEST, "count_manifest_id": COUNT_MANIFEST,
            "indicators_dir": root / "stage", "archive_dir": output_path, "run_record": record,
            "vg250_zip": root / "vg250.zip", "landuse": root / "landuse.parquet", "out": root / "page",
            "views_path": write_views(root / "views.yml"), "runs_dir": root / "runs", "repo_root": root / "repo"}
