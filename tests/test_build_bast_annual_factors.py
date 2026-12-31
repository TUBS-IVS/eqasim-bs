"""Working-day-to-year factors from the BASt count stations (issue #838)."""
import csv
import json
from pathlib import Path

import pytest

from scripts import build_bast_annual_factors as factors

COUNTS = Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig/counts"
RAW_COLUMNS = (["Jahr", "DZ_Nr", "DZ_Name", "Str_Kl", "Str_Nr", "Erf_Art", "Anmerkungen"]
               + list(factors.DAY_COLUMNS.values())
               + [f"DTV_{name}_{suffix}_Q" for name in ("Kfz", "SV") for suffix in factors.PERIODS.values()])


def _raw(station, road="A2", days="300", recording="8+1", remark="", year="2024",
         kfz=("9.000", "10.000", "9.900"), sv=("1.500", "2.000", "1.900")):
    # The BASt file pads its cells with blanks; volumes are in the order of factors.PERIODS.
    cells = [year, station, f"Station {station}", road[0], road[1:], recording, remark, days, "200", "50", "50",
             *kfz, *sv]
    return [f" {cell} " if cell else "" for cell in cells]


def _run(tmp_path, rows, working_day=None):
    bast, stations = tmp_path / "raw.csv", tmp_path / "stations.csv"
    with open(bast, "w", encoding="iso-8859-1", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(RAW_COLUMNS)
        writer.writerows(rows)
        handle.write("    \n")  # the real file ends with a line of blanks
    kfz, sv = RAW_COLUMNS.index("DTV_Kfz_W_MobisFr_Q"), RAW_COLUMNS.index("DTV_SV_W_MobisFr_Q")
    with open(stations, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["DZ_Nr", "DTV_Kfz_W_MobisFr_Q", "DTV_SV_W_MobisFr_Q"])
        for row in rows:
            writer.writerow([row[1].strip(), working_day or row[kfz].strip().replace(".", ""),
                             row[sv].strip().replace(".", "")])
    factors.main(["--bast", str(bast), "--stations", str(stations), "--out-dir", str(tmp_path / "out"),
                  "--other-years", "", "--stricter-counted-days", "50", "--expected-sha256", ""])
    stem = tmp_path / "out" / "bast_dz_2024_annual_factors"
    with open(f"{stem}_by_station.csv", encoding="utf-8", newline="") as handle:
        by_station = {row["station_id"]: row for row in csv.DictReader(handle)}
    with open(f"{stem}_summary.csv", encoding="utf-8", newline="") as handle:
        summary = {(row["variant"], row["road_type"], row["vehicle_class"]): row for row in csv.DictReader(handle)}
    return by_station, summary, json.loads(Path(f"{stem}_report.json").read_text(encoding="utf-8"))


def test_factors_and_every_exclusion_are_reported(tmp_path):
    empty = ("", "", "")
    by_station, summary, report = _run(tmp_path, [
        _raw("1"),
        _raw("2", road="B4", remark="Baustelle in 2024", kfz=("1.100", "1.000", "1.050"), sv=("70", "100", "95")),
        _raw("3", kfz=empty, sv=empty, days=""),
        _raw("4", sv=empty),
        _raw("5", days="89"),
        _raw("6", recording="2"),
    ])
    # Hand-computed: light = Kfz minus SV, 7500 / 8000 and 1030 / 900.
    assert [by_station["1"][f"factor_{name}"] for name in factors.VEHICLE_CLASSES] == ["0.9", "0.75", "0.9375"]
    assert by_station["2"]["factor_light"] == "1.1444"
    assert report["stations"] == 6 and report["used"] == 2
    assert report["excluded_stations"] == {"3": "no_traffic_value", "4": "no_heavy_vehicle_value",
                                           "5": "too_few_counted_days", "6": "heavy_vehicles_not_classified"}
    assert report["used_with_bast_remark"] == {"Baustelle in 2024": 1}
    # The weighted mean is the ratio of the sums (8530 / 8900), not the mean of the ratios.
    light = summary["main", "all", "light"]
    assert (light["stations"], light["traffic_weighted_mean"], light["mean"]) == ("2", "0.9584", "1.0410")
    assert summary["working_day_incl_school_holidays", "motorway", "heavy"]["traffic_weighted_mean"] == "0.7895"
    assert summary["without_minimum_of_counted_days", "motorway", "heavy"]["stations"] == "2"
    # This bound replaces the minimum of the main selection, so station 5 (89 days) is back in.
    assert summary["at_least_50_counted_days", "motorway", "heavy"]["stations"] == "2"
    assert summary["without_A2", "all", "heavy"]["traffic_weighted_mean"] == "0.7000"


@pytest.mark.parametrize("rows, working_day, message", [
    ([_raw("1")], "10001", "differ from the committed extract"),
    ([_raw("1", sv=("1.500", "10.000", "1.900"))], None, "not plausible"),
    ([_raw("1"), _raw("1")], None, "appears twice"),
    ([_raw("1", year="2023")], None, "without a row in year 2024"),
])
def test_inconsistent_input_stops_the_script(tmp_path, rows, working_day, message):
    with pytest.raises(ValueError, match=message):
        _run(tmp_path, rows, working_day)


def test_another_edition_of_the_raw_file_is_refused(tmp_path):
    raw = tmp_path / "raw.csv"
    raw.write_text("other", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        factors.main(["--bast", str(raw), "--stations", str(raw), "--out-dir", str(tmp_path)])


def test_committed_tables_belong_together():
    # A regenerated extract without regenerated factors would leave the two tables on different stations or volumes.
    with open(COUNTS / "bast_dz_2024_study_area.csv", encoding="utf-8", newline="") as handle:
        extract = {row["DZ_Nr"]: row for row in csv.DictReader(handle)}
    with open(COUNTS / "bast_dz_2024_annual_factors_by_station.csv", encoding="utf-8", newline="") as handle:
        stations = list(csv.DictReader(handle))
    assert {row["station_id"] for row in stations} == set(extract)
    factors.check_against_extract(stations, extract)
