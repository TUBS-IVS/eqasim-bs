"""HBEFA 5.1 export -> emissions-contrib warm and cold tables (#688, ADR-0209).

The synthetic export below has the column layout of a real HBEFA 5.1 "emission factor result"
export (measured on the export of 2026-12-08) and invented, round factors: no HBEFA value is
involved. Contract: the average table is the vehicle-km weighted mean of the sub-segments, a
fleet key gets the weighted mean of the sub-segments its crosswalk entry names (both energies of a
plug-in hybrid included), every fleet key the vehicle stage can produce is covered, and every
departure from the primary method (a missing sub-segment, an unknown pollutant, a group without
weight) is refused or counted.
"""
from __future__ import annotations

import csv
import itertools
from pathlib import Path

import pytest

from braunschweig.emissions import hbefa51
from braunschweig.emissions import table_keys
from braunschweig.emissions.hbefa_tables import REQUIRED_COLUMNS
from braunschweig.emissions.vehicle_types import HbefaKeys, resolve_vehicle_type
from braunschweig.synthesis.vehicles import hbefa as fleet

HEADER = (
    "index,Reference year,Country,Emission category,Pollutant,Traffic scenario,Ambient cond. pattern,"
    "Vehicle category,Technology,Size class,Emission concept,Subsegment,IDSubsegment,Energy,Road category,"
    "Traffic situation,Gradient,Area type,Road type,Speed limit,Level of service,EF unit,Weight,v,v_0%,"
    "v_100%,EFA,EFA_0%,EFA_100%,Cum. mileage"
).split(",")

# Traffic situation -> the 5.1 column "Level of service" (spellings of the real export).
SITUATIONS = {"URB/Local/50/Freeflow": "Freeflow", "URB/Local/50/St+Go2": "Stop+go_II"}

# (vehicle category, technology, subsegment, energy, weight, v, EFA) for the NOx rows; the same
# sub-segments are written for EC with EFA * 10. Weights sum to 1 per category and situation.
PC_ROWS = (
    ("pass. car", "petrol (4S)", "PC petrol Euro-6de", "petrol", 0.5, 40.0, 0.1),
    ("pass. car", "diesel", "PC diesel Euro-6de", "diesel", 0.2, 50.0, 0.5),
    ("pass. car", "Plug-in Hybrid petrol/electric", "PC PHEV petrol Euro-6de_(El)", "electricity", 0.06, 30.0, 0.0),
    ("pass. car", "Plug-in Hybrid petrol/electric", "PC PHEV petrol Euro-6de_(P)", "petrol", 0.04, 30.0, 0.2),
    ("pass. car", "electricity", "PC BEV", "electricity", 0.2, 35.0, 0.0),
)
HGV_ROWS = (("HGV", "diesel", "TT/AT >40-50t Euro-VI", "diesel", 1.0, 30.0, 4.0),)


def _write_export(path: Path, rows=PC_ROWS + HGV_ROWS, pollutants=("NOx", "EC"), situations=SITUATIONS,
                  year="2024", extra_rows=(), gradient="0%", ec_unit="MJ/vehkm") -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        index = 0
        for pollutant, situation, (category, technology, subsegment, energy, weight, v, efa) in itertools.product(
                pollutants, situations, rows):
            factor = efa * 10 if pollutant == "EC" else efa
            writer.writerow([
                index, year, "D", "hot", pollutant, "REF D HB51_v3", "�germany, 2019-2023", category, technology,
                "not specified", subsegment, subsegment, 1000 + index, energy, "Urban", situation, gradient, "Urban",
                "Access", "50", SITUATIONS.get(situation, "Saturated"), ec_unit if pollutant == "EC" else "g/vehkm", weight,
                v, "", "", factor, "", "", 1000.0,
            ])
            index += 1
        for row in extra_rows:
            writer.writerow(row)
    return path


def _subset_crosswalk(monkeypatch, entries):
    """Replace the committed crosswalk by ``entries`` (contrib technology, concept, subsegments)."""
    crosswalk = tuple(hbefa51.CrosswalkEntry(technology, concept, tuple(subsegments), "test")
                      for technology, concept, subsegments in entries)
    monkeypatch.setattr(hbefa51, "load_crosswalk", lambda: crosswalk)


SMALL_CROSSWALK = (
    ("petrol (4S)", "PC petrol Euro-6d", ["PC petrol Euro-6de"]),
    ("Plug-in Hybrid petrol/electric", "PC PHEV petrol", ["PC PHEV petrol Euro-6de_(El)", "PC PHEV petrol Euro-6de_(P)"]),
    ("electricity", "PC BEV", ["PC BEV"]),
)


def _rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter=";"))


def test_the_average_table_is_the_weighted_mean_and_uses_the_contrib_names(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    result = hbefa51.convert_warm(_write_export(tmp_path / "export.csv"))
    paths = hbefa51.write_warm_tables(result, tmp_path / "out")
    rows = _rows(paths["warm_average"])
    assert set(REQUIRED_COLUMNS["warm_average"]) <= set(rows[0])
    car = {(row["Component"], row["TrafficSit"]): row for row in rows if row["VehCat"] == "pass. car"}
    assert set(car) == {(c, s) for c in ("NOx", "FC_MJ") for s in ("URB/Local/50/Freeflow", "URB/Local/50/St+Go2")}
    nox = car[("NOx", "URB/Local/50/St+Go2")]
    assert float(nox["EFA_weighted"]) == pytest.approx(0.5 * 0.1 + 0.2 * 0.5 + 0.04 * 0.2)
    assert float(nox["V_weighted"]) == pytest.approx(0.5 * 40 + 0.2 * 50 + 0.1 * 30 + 0.2 * 35)
    assert float(car[("FC_MJ", "URB/Local/50/Freeflow")]["EFA_weighted"]) == pytest.approx(10 * 0.158)
    assert {row["Gradient"] for row in rows} == {"0%"}
    assert rows[0]["Case"].startswith("HBEFA 5.1 REF D HB51_v3 2024 D")


def test_a_plug_in_hybrid_combines_its_two_energies_by_their_share_of_the_vehicle_km(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    result = hbefa51.convert_warm(_write_export(tmp_path / "export.csv"))
    rows = _rows(hbefa51.write_warm_tables(result, tmp_path / "out")["warm_detailed"])
    assert set(REQUIRED_COLUMNS["warm_detailed"]) <= set(rows[0])
    phev = [row for row in rows if row["EmConcept"] == "PC PHEV petrol" and row["Component"] == "NOx"
            and row["TrafficSit"] == "URB/Local/50/Freeflow"]
    assert {row["SizeClasse"] for row in phev} == set(fleet.HBEFA_SIZE_CLASSES)
    assert {row["Technology"] for row in phev} == {"Plug-in Hybrid petrol/electric"}
    assert float(phev[0]["EFA"]) == pytest.approx((0.06 * 0.0 + 0.04 * 0.2) / 0.1)
    assert float(phev[0]["V"]) == pytest.approx(30.0)
    assert result.report["fleet_keys"]["Plug-in Hybrid petrol/electric|PC PHEV petrol"]["subsegments_found"] == 2


def test_every_fleet_key_the_vehicle_stage_can_write_has_a_crosswalk_entry():
    entries = {(entry.contrib_technology, entry.fleet_concept) for entry in hbefa51.load_crosswalk()}
    euro_classes = list(fleet.EURO_TO_HBEFA_STAGE) + [fleet.ELECTRIC_EURO]
    missing = set()
    for powertrain, euro in itertools.product(fleet.POWERTRAIN_TO_TECHNOLOGY, euro_classes):
        if powertrain in fleet.COMBUSTION_POWERTRAINS and euro == fleet.ELECTRIC_EURO:
            continue
        attributes = {
            "HbefaVehicleCategory": fleet.HBEFA_VEHICLE_CATEGORY,
            "HbefaTechnology": fleet.technology_for_powertrain(powertrain),
            "HbefaSizeClass": "medium",
            "HbefaEmissionsConcept": fleet.emission_concept_for(powertrain, euro),
        }
        keys = resolve_vehicle_type("car_any", attributes).keys
        if (keys.technology, keys.emissions_concept) not in entries:
            missing.add((keys.technology, keys.emissions_concept))
    assert not missing


def test_pollutants_the_contrib_cannot_use_are_left_out_and_counted(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    result = hbefa51.convert_warm(_write_export(tmp_path / "export.csv", pollutants=("NOx", "Zn-ex", "SO2")))
    assert {row["Component"] for row in result.average} == {"NOx"}
    rows_per_pollutant = 2 * len(PC_ROWS + HGV_ROWS)
    assert result.report["pollutants_left_out"] == {
        "SO2": {"status": "incomplete_in_export", "rows": rows_per_pollutant},
        "Zn-ex": {"status": "not_in_contrib", "rows": rows_per_pollutant}}
    assert result.report["converted_rows"] == rows_per_pollutant


def test_the_committed_tables_name_only_known_pollutants_and_statuses():
    pollutants = hbefa51.load_pollutants()
    assert pollutants["EC"] == "FC_MJ" and pollutants["PM10-ex"] == "PM"
    assert "Zn-ex" not in pollutants and hbefa51.load_dropped_pollutants()["Zn-ex"] == "not_in_contrib"
    # Every committed contrib spelling is one the contrib parser accepts (replay of EmissionUtils.getPollutant).
    for component in pollutants.values():
        table_keys._component(component)
    assert {entry.status for entry in hbefa51.load_crosswalk()} <= {
        "identity", "renamed", "merged", "ASSUMPTION_unverified", "no_hbefa51_data"}


def test_a_crosswalk_subsegment_missing_from_the_export_is_refused(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK + (("diesel", "PC diesel Euro-6d", ["PC diesel Euro-6dX"]),))
    with pytest.raises(ValueError, match="PC diesel Euro-6dX"):
        hbefa51.convert_warm(_write_export(tmp_path / "export.csv"))


@pytest.mark.parametrize("kwargs, message", [
    ({"pollutants": ("NOx", "XYZ-ex")}, "XYZ-ex"),
    ({"situations": ("URB/Local/50/Stop+go_II",)}, "level of service"),
    ({"gradient": "+2%"}, "gradient"),
    ({"ec_unit": "kWh/vehkm"}, "kWh/vehkm"),
])
def test_an_export_the_contrib_would_misread_is_refused(tmp_path, monkeypatch,
                                                                                   kwargs, message):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    with pytest.raises(ValueError, match=message):
        hbefa51.convert_warm(_write_export(tmp_path / "export.csv", **kwargs))


def test_a_second_reference_year_is_refused(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    path = _write_export(tmp_path / "a.csv")
    other = _rows_of_csv(_write_export(tmp_path / "b.csv", year="2030"))[:1]
    _append(path, other)
    with pytest.raises(ValueError, match="Reference year"):
        hbefa51.convert_warm(path)


def test_weights_that_do_not_sum_to_one_are_refused(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    rows = (PC_ROWS[0][:4] + (0.9,) + PC_ROWS[0][5:],) + PC_ROWS[1:] + HGV_ROWS
    with pytest.raises(ValueError, match="weights"):
        hbefa51.convert_warm(_write_export(tmp_path / "export.csv", rows=rows))


def test_a_group_without_weight_takes_the_plain_mean_and_is_counted(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    rows = list(PC_ROWS)
    rows[2] = rows[2][:4] + (0.0,) + rows[2][5:]
    rows[3] = rows[3][:4] + (0.0,) + rows[3][5:]
    rows[0] = rows[0][:4] + (0.6,) + rows[0][5:]
    path = _write_export(tmp_path / "export.csv", rows=tuple(rows) + HGV_ROWS)
    with pytest.raises(ValueError, match="without weight"):
        hbefa51.convert_warm(path)
    result = hbefa51.convert_warm(path, max_unweighted_share=1.0)
    assert result.report["unweighted_groups"] == {"count": 4, "of": 12, "share": pytest.approx(4 / 12)}
    phev = [row for row in result.detailed if row["EmConcept"] == "PC PHEV petrol" and row["Component"] == "NOx"]
    assert float(phev[0]["EFA"]) == pytest.approx(0.1)


def test_a_key_without_hbefa51_data_writes_no_row_and_is_reported(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK + (("FuelCell", "PC Fuel Cell", []),))
    result = hbefa51.convert_warm(_write_export(tmp_path / "export.csv"))
    assert not [row for row in result.detailed if row["EmConcept"] == "PC Fuel Cell"]
    assert result.report["keys_without_hbefa51_data"] == ["FuelCell|PC Fuel Cell"]


# Column layout of the real 5.1 cold-start export (vehicle-category export of 2026-12-17) plus the
# sub-segment columns of the hot export; factors are invented: (1 km, 2 km) per sub-segment.
COLD_HEADER = (
    "index,Reference year,Country,Emission category,Pollutant,Traffic scenario,Ambient cond. pattern,"
    "Vehicle category,Technology,Size class,Emission concept,Subsegment,IDSubsegment,Energy,Road category,"
    "EF unit,Weight,v,v_0%,v_100%,EFA,EFA_0%,EFA_100%,Cum. mileage"
).split(",")
PARKING_CLASSES = [f"{hour}-{hour + 1}h" for hour in range(12)] + [">12h"]
COLD_PATTERNS = [f"T\u00d8,{parking},{distance}" for distance in ("0-1km", "1-2km") for parking in PARKING_CLASSES]


def _write_cold_export(path: Path, patterns=COLD_PATTERNS, pollutants=("NOx", "EC"), category="start",
                       unit="g/start", without=()) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLD_HEADER)
        for index, (pollutant, pattern, row) in enumerate(itertools.product(pollutants, patterns, PC_ROWS + HGV_ROWS)):
            vehicle_category, technology, subsegment, energy, weight, _, efa = row
            if (subsegment, pollutant) in without:
                continue
            factor = efa * (10 if pollutant == "EC" else 1) * (3 if pattern.endswith("1-2km") else 1)
            writer.writerow([
                index, "2024", "D", category, pollutant, "REF D HB51_v3", pattern, vehicle_category, technology,
                "not specified", subsegment, subsegment, 1000 + index, energy, "unspecified",
                "MJ/start" if pollutant == "EC" else unit, weight, 0, "", "", factor, "", "", "",
            ])
    return path


def test_a_cold_export_becomes_the_two_cold_tables_the_contrib_looks_up(tmp_path, monkeypatch):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    result = hbefa51.convert_cold(_write_cold_export(tmp_path / "cold.csv"))
    paths = hbefa51.write_cold_tables(result, tmp_path / "out")
    average, detailed = _rows(paths["cold_average"]), _rows(paths["cold_detailed"])
    assert set(REQUIRED_COLUMNS["cold_average"]) <= set(average[0])
    assert set(REQUIRED_COLUMNS["cold_detailed"]) <= set(detailed[0])
    nox = {(row["VehCat"], row["AmbientCondPattern"]): float(row["EFA_weighted"])
           for row in average if row["Component"] == "NOx"}
    assert nox[("pass. car", "T\u00d8,0-1h,0-1km")] == pytest.approx(0.158)
    assert nox[("pass. car", "T\u00d8,>12h,1-2km")] == pytest.approx(3 * 0.158)
    assert nox[("HGV", "T\u00d8,>12h,0-1km")] == pytest.approx(4.0)
    phev = [row for row in detailed if row["EmConcept"] == "PC PHEV petrol" and row["Component"] == "FC_MJ"
            and row["AmbientCondPattern"] == "T\u00d8,3-4h,0-1km"]
    assert {row["SizeClasse"] for row in phev} == set(fleet.HBEFA_SIZE_CLASSES)
    assert float(phev[0]["EFA"]) == pytest.approx(10 * (0.06 * 0.0 + 0.04 * 0.2) / 0.1)
    # The contrib's own parser (replayed) finds all 26 lookups it makes, for cars and trucks.
    warm = hbefa51.write_warm_tables(hbefa51.convert_warm(_write_export(tmp_path / "hot.csv")), tmp_path / "out")
    index = table_keys.read_table_keys({kind: path for kind, path in {**warm, **paths}.items() if kind != "report"})
    table_keys.check_table_keys(index)
    for kind, category in (("cold_average", "HEAVY_GOODS_VEHICLE"), ("cold_detailed", "PASSENGER_CAR")):
        assert {key[4:] for key in index[kind]["lookups"] if key[0] == category} == set(table_keys.COLD_PATTERNS)


@pytest.mark.parametrize("kwargs, message", [
    ({"patterns": COLD_PATTERNS[:-1]}, "parking and distance classes"),
    ({"patterns": COLD_PATTERNS[:-1] + ["T+10,>12h,1-2km"]}, "temperature"),
    ({"patterns": COLD_PATTERNS + ["T\u00d8,t\u00d8,0-1km"]}, "t\u00d8"),
    ({"patterns": COLD_PATTERNS + ["T\u00d8,>12h,2-3km"]}, "no parking/distance class"),
    ({"unit": "g/vehkm"}, "g/vehkm"),
    ({"category": "hot"}, "emission category"),
    ({"without": [(PC_ROWS[0][2], "NOx")]}, "have no row"),
    ({"without": [(row[2], "NOx") for row in HGV_ROWS]}, "have no row"),
])
def test_a_cold_export_that_leaves_lookups_open_or_mixes_temperatures_is_refused(tmp_path, monkeypatch, kwargs,
                                                                                message):
    _subset_crosswalk(monkeypatch, SMALL_CROSSWALK)
    with pytest.raises(ValueError, match=message):
        hbefa51.convert_cold(_write_cold_export(tmp_path / "cold.csv", **kwargs))



# Two concepts of one technology that share a sub-segment: the technology average must count it once.
SHARED_CROSSWALK = (
    ("petrol (4S)", "PC petrol Euro-6d", ["PC petrol Euro-6de"]),
    ("Plug-in Hybrid petrol/electric", "PC PHEV a", ["PC PHEV petrol Euro-6de_(El)"]),
    ("Plug-in Hybrid petrol/electric", "PC PHEV b", ["PC PHEV petrol Euro-6de_(El)", "PC PHEV petrol Euro-6de_(P)"]),
)


@pytest.mark.parametrize("family", ["warm", "cold"])
def test_both_detailed_tables_carry_the_technology_average_the_consistency_checker_demands(tmp_path, monkeypatch,
                                                                                          family):
    # The 2026w12 HbefaConsistencyChecker stops the run under tryDetailedThenTechnologyAverage* when the
    # SizeClasse or EmConcept column of either detailed table holds no "average" (ADR-0251).
    _subset_crosswalk(monkeypatch, SHARED_CROSSWALK)
    if family == "warm":
        result = hbefa51.convert_warm(_write_export(tmp_path / "export.csv"))
        paths = hbefa51.write_warm_tables(result, tmp_path / "out")
        situation_column, situations = "TrafficSit", set(SITUATIONS)
        nox_situation, scale = "URB/Local/50/Freeflow", 1
    else:
        result = hbefa51.convert_cold(_write_cold_export(tmp_path / "cold.csv"))
        paths = hbefa51.write_cold_tables(result, tmp_path / "out")
        situation_column, situations = "AmbientCondPattern", set(COLD_PATTERNS)
        nox_situation, scale = "T\u00d8,>12h,1-2km", 3
    detailed = _rows(paths[f"{family}_detailed"])
    # Every category other than the passenger car gets one category-average row per component and
    # situation, equal to its average-table row: under AverageSpeed the tool takes its traffic speeds
    # from the detailed warm table alone and stopped at the first truck without one (run of 2026-12-18).
    category_rows = [row for row in detailed if row["VehCat"] != "pass. car"]
    assert {(row["VehCat"], row["Technology"], row["SizeClasse"], row["EmConcept"]) for row in category_rows} == {
        ("HGV", "average", "average", "average")}
    assert len(category_rows) == 2 * len(situations) == result.report["category_average_rows"]
    average_table = {(row["Component"], row[situation_column]): row for row in _rows(paths[f"{family}_average"])
                     if row["VehCat"] == "HGV"}
    for row in category_rows:
        twin = average_table[(row["Component"], row[situation_column])]
        assert row["EFA"] == twin["EFA_weighted"] and (family == "cold" or row["V"] == twin["V_weighted"])
    detailed = [row for row in detailed if row["VehCat"] == "pass. car"]
    averages = [row for row in detailed if row["SizeClasse"] == "average" or row["EmConcept"] == "average"]
    # The concept rows are untouched: 3 crosswalk keys x 2 components x situations x 3 size classes.
    assert len(detailed) - len(averages) == 3 * 2 * len(situations) * len(fleet.HBEFA_SIZE_CLASSES)
    assert {(row["SizeClasse"], row["EmConcept"]) for row in averages} == {("average", "average")}
    by_key = {(row["Technology"], row["Component"], row[situation_column]): float(row["EFA"]) for row in averages}
    assert set(by_key) == {(technology, component, situation)
                           for technology in ("petrol (4S)", "Plug-in Hybrid petrol/electric")
                           for component in ("NOx", "FC_MJ") for situation in situations}
    assert by_key[("petrol (4S)", "NOx", nox_situation)] == pytest.approx(scale * 0.1)
    # Union of the two PHEV concepts' sub-segments, (El) once: (0.06 * 0.0 + 0.04 * 0.2) / 0.10.
    assert by_key[("Plug-in Hybrid petrol/electric", "NOx", nox_situation)] == pytest.approx(scale * 0.08)
    assert result.report["technology_average_rows"] == len(averages)
    # The contrib parser (replayed) keeps every key once, and a concept the tables lack now ends at the
    # technology average instead of the vehicle-category average table.
    other = (hbefa51.write_cold_tables(hbefa51.convert_cold(_write_cold_export(tmp_path / "c2.csv")), tmp_path / "o2")
             if family == "warm" else
             hbefa51.write_warm_tables(hbefa51.convert_warm(_write_export(tmp_path / "w2.csv")), tmp_path / "o2"))
    index = table_keys.read_table_keys({kind: path for kind, path in {**paths, **other}.items() if kind != "report"})
    table_keys.check_table_keys(index)
    rest = next(key[4:] for key in index[f"{family}_detailed"]["lookups"] if key[1] == "petrol (4S)")
    keys = HbefaKeys("PASSENGER_CAR", "petrol (4S)", "medium", "PC petrol Euro-6d-unknown")
    assert table_keys.lookup_level(index, family, keys, rest,
                                   "tryDetailedThenTechnologyAverageThenAverageTable") == "technology_average"

def _rows_of_csv(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))[1:]


def _append(path: Path, rows) -> None:
    with path.open("a", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(rows)
