"""Working-day-to-year factors by vehicle class from the BASt permanent count stations (issue #838).

The model simulates one average working day. A yearly total is 365 x factor x working-day value, with

    factor = DTV of all days / DTV of the working days Monday to Friday

per vehicle class. This script reads both averages of every station of the study area from the raw BASt
annual file and writes three files into ``--out-dir``:

* ``bast_dz_<year>_annual_factors_by_station.csv``: one row per station, the excluded ones included
  (``used`` = 0 and an ``exclusion_reason``);
* ``bast_dz_<year>_annual_factors_summary.csv``: traffic-weighted mean, mean, median, minimum and maximum
  per road type and vehicle class, for the main selection and for the sensitivity variants;
* ``bast_dz_<year>_annual_factors_report.json``: input hashes, parameters, every exclusion counted, remarks.

Definitions (columns of the BASt file; both directions together, per 24 h):

* all days: ``DTV_<class>_MobisSo_Q``;
* working day: ``DTV_<class>_W_MobisFr_Q``, Monday to Friday outside public AND school holidays, the
  column the count comparison of issue #693 uses. Sensitivity: ``DTV_<class>_WU_MobisFr_Q``, Monday to
  Friday with the school holidays;
* classes: ``all_motor_vehicles`` (Kfz), ``heavy`` (SV, above 3.5 t gross weight, buses included) and
  ``light`` = Kfz minus SV, derived here (cars, vans up to 3.5 t, motorcycles; not a BASt column).

The stations are those of the committed extract ``bast_dz_2024_study_area.csv`` (point-in-polygon selection
of ``docs/runs/artifacts/bast-count-comparison-prod100-2026-12-08/select_stations.py``), so both tables
describe the same stations. The working-day values are checked against that extract.

The factors describe cross-sections of motorways and federal roads, no municipal or state road. They are
observed ratios used for reporting; they validate nothing. Standard library only.

    python scripts/build_bast_annual_factors.py --bast <path>/Jawe2023.csv
"""
import argparse
import csv
import hashlib
import json
import logging
import statistics
from pathlib import Path

logger = logging.getLogger(__name__)

COUNTS_DIRECTORY = Path("eqasim-data/data/braunschweig/counts")
#: Raw file of the data record bast_permanent_counts_2024 (download of 8 December 2026).
RECORDED_SHA256 = "939ce314542079002c91eda76d90674d0b02c7dd185f88759ba12afd13c4debe"
CLASSIFIED_RECORDING_TYPE = "8+1"  # the recording type that measures SV; type "2" only counts "truck-like" vehicles
ROAD_TYPES = {"A": "motorway", "B": "federal_road"}
VEHICLE_CLASSES = ("all_motor_vehicles", "heavy", "light")
PERIODS = {
    "all_days": "MobisSo",
    "working_day": "W_MobisFr",
    "working_day_incl_school_holidays": "WU_MobisFr",
}
DAY_COLUMNS = {
    "counted_days": "vT_MobisSo",
    "counted_working_days_mon_sat": "vT_W",
    "counted_school_holiday_working_days_mon_sat": "vT_U",
    "counted_sundays_public_holidays": "vT_S",
}
STATION_COLUMNS = (
    ["count_year", "station_id", "station_name", "road_type", "road", "recording_type"] + list(DAY_COLUMNS)
    + [f"{name}_vehicles_per_day_{period}" for name in VEHICLE_CLASSES for period in PERIODS]
    + [f"factor_{name}" for name in VEHICLE_CLASSES]
    + [f"factor_{name}_incl_school_holidays" for name in VEHICLE_CLASSES]
    + ["bast_remark", "used", "exclusion_reason"])
SUMMARY_COLUMNS = ["count_year", "variant", "road_type", "vehicle_class", "stations", "traffic_weighted_mean",
                   "mean", "median", "minimum", "maximum"]


def german_integer(text: str):
    """``'95.955'`` -> 95955; an empty cell -> None (no value for that year, never imputed)."""
    text = text.strip()
    return int(text.replace(".", "")) if text else None


def sha256(path: Path) -> str:
    """SHA-256 of the raw bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_raw(path: Path, station_ids: set, years: set) -> dict:
    """``{(year, station id): row}`` of the wanted stations and years, cells stripped."""
    required = (["Jahr", "DZ_Nr", "DZ_Name", "Str_Kl", "Str_Nr", "Erf_Art", "Anmerkungen"]
                + list(DAY_COLUMNS.values())
                + [f"DTV_{name}_{suffix}_Q" for name in ("Kfz", "SV") for suffix in PERIODS.values()])
    rows = {}
    with open(path, encoding="iso-8859-1", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        missing = [column for column in required if column not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: columns missing in the BASt file: {missing}")
        for row in reader:
            if row["DZ_Nr"] is None:  # a short line; the BASt file ends with a line of blanks
                if row["Jahr"].strip():
                    raise ValueError(f"{path}: truncated line {reader.line_num}")
                continue
            key = (row["Jahr"].strip(), row["DZ_Nr"].strip())
            if key[0] in years and key[1] in station_ids:
                if key in rows:
                    raise ValueError(f"{path}: station {key[1]} appears twice in year {key[0]}")
                rows[key] = {column: (row[column] or "").strip() for column in required}
    return rows


def station_row(raw: dict, minimum_counted_days: int) -> dict:
    """Values, factors and the first exclusion reason that applies to one station and year."""
    if raw["Str_Kl"] not in ROAD_TYPES:
        raise ValueError(f"station {raw['DZ_Nr']}: unknown road class {raw['Str_Kl']!r}")
    out = {"count_year": raw["Jahr"], "station_id": raw["DZ_Nr"], "station_name": raw["DZ_Name"],
           "road_type": ROAD_TYPES[raw["Str_Kl"]], "road": raw["Str_Kl"] + raw["Str_Nr"],
           "recording_type": raw["Erf_Art"], "bast_remark": raw["Anmerkungen"]}
    out.update({name: german_integer(raw[column]) for name, column in DAY_COLUMNS.items()})
    volume = {}
    for period, suffix in PERIODS.items():
        every, heavy = (german_integer(raw[f"DTV_{name}_{suffix}_Q"]) for name in ("Kfz", "SV"))
        light = None if every is None or heavy is None else every - heavy
        if (every is not None and every <= 0) or (heavy is not None and heavy <= 0) or (light is not None and light <= 0):
            raise ValueError(f"station {raw['DZ_Nr']}, {raw['Jahr']}, {period}: Kfz {every} and SV {heavy} vehicles "
                             "per day are not plausible (both must be positive and SV below Kfz)")
        volume[period] = dict(zip(VEHICLE_CLASSES, (every, heavy, light)))
    for name in VEHICLE_CLASSES:
        for period in PERIODS:
            out[f"{name}_vehicles_per_day_{period}"] = volume[period][name]
        for column, period in ((f"factor_{name}", "working_day"),
                               (f"factor_{name}_incl_school_holidays", "working_day_incl_school_holidays")):
            total, base = volume["all_days"][name], volume[period][name]
            out[column] = None if total is None or base is None else round(total / base, 4)

    if any(volume[period]["all_motor_vehicles"] is None for period in PERIODS):
        reason = "no_traffic_value"
    elif raw["Erf_Art"] != CLASSIFIED_RECORDING_TYPE:
        reason = "heavy_vehicles_not_classified"
    elif any(volume[period]["heavy"] is None for period in PERIODS):
        reason = "no_heavy_vehicle_value"
    elif out["counted_days"] is None or out["counted_days"] < minimum_counted_days:
        reason = "too_few_counted_days"
    else:
        reason = ""
    out["exclusion_reason"], out["used"] = reason, int(not reason)
    return out


def summarise(rows: list, year: str, variant: str, denominator: str = "working_day") -> list:
    """Spread of the station ratios per road type and class. Weighted mean = sum all days / sum working day."""
    result = []
    for road_type in [*ROAD_TYPES.values(), "all"]:
        selected = [row for row in rows if road_type in ("all", row["road_type"])]
        if not selected:
            continue  # e.g. no federal road among the stations of one motorway; the row count shows it
        for name in VEHICLE_CLASSES:
            totals = [row[f"{name}_vehicles_per_day_all_days"] for row in selected]
            bases = [row[f"{name}_vehicles_per_day_{denominator}"] for row in selected]
            ratios = [total / base for total, base in zip(totals, bases)]
            result.append(dict(zip(SUMMARY_COLUMNS, [year, variant, road_type, name, len(selected)] + [
                f"{value:.4f}" for value in (sum(totals) / sum(bases), statistics.mean(ratios),
                                             statistics.median(ratios), min(ratios), max(ratios))])))
    return result


def check_against_extract(rows: list, extract: dict) -> None:
    """The factors must divide by exactly the working-day values the count comparison used."""
    different = [row["station_id"] for row in rows if any(
        (str(row[f"{name}_vehicles_per_day_working_day"] or "")) != extract[row["station_id"]][column]
        for name, column in (("all_motor_vehicles", "DTV_Kfz_W_MobisFr_Q"), ("heavy", "DTV_SV_W_MobisFr_Q")))]
    if different:
        raise ValueError(f"working-day values differ from the committed extract at stations {different}: "
                         "another edition of the BASt file, or an extract that was not regenerated with it")


def write_csv(path: Path, columns: list, rows: list) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    logger.info("wrote %s (%d rows)", path, len(rows))


def count_by(rows: list, column: str) -> dict:
    values = [row[column] for row in rows if row[column]]
    return {value: values.count(value) for value in sorted(set(values))}


def build(bast: Path, stations: Path, out_dir: Path, year: str, other_years: list, minimum_counted_days: int,
          stricter_counted_days: int, transit_road: str, expected_sha256: str) -> dict:
    for path in (bast, stations):
        if not path.is_file():
            raise FileNotFoundError(f"input file not found: {path}")
    digest = sha256(bast)
    if expected_sha256 and digest != expected_sha256:
        raise ValueError(f"{bast}: SHA-256 {digest} is not the recorded {expected_sha256}. For another edition of the "
                         "file pass --expected-sha256 and update the data record.")
    with open(stations, encoding="utf-8", newline="") as handle:
        extract = {row["DZ_Nr"]: row for row in csv.DictReader(handle)}
    raw = read_raw(bast, set(extract), {year, *other_years})
    absent = sorted(set(extract) - {station for row_year, station in raw if row_year == year})
    if absent:
        raise ValueError(f"stations of the extract without a row in year {year}: {absent}")

    def rows_of(one_year):
        return [station_row(raw[key], minimum_counted_days) for key in sorted(raw) if key[0] == one_year]

    rows = rows_of(year)
    check_against_extract(rows, extract)
    used = [row for row in rows if row["used"]]
    if not used:
        raise ValueError("every station is excluded; no factor can be computed")
    with_values = [row for row in rows if row["used"] or row["exclusion_reason"] == "too_few_counted_days"]

    summary = summarise(used, year, "main")
    summary += summarise(used, year, "working_day_incl_school_holidays", "working_day_incl_school_holidays")
    summary += summarise(with_values, year, "without_minimum_of_counted_days")
    summary += summarise([row for row in with_values if (row["counted_days"] or 0) >= stricter_counted_days], year,
                         f"at_least_{stricter_counted_days}_counted_days")
    summary += summarise([row for row in used if not row["bast_remark"]], year, "without_bast_remark")
    summary += summarise([row for row in used if row["road"] == transit_road], year, f"only_{transit_road}")
    summary += summarise([row for row in used if row["road"] != transit_road], year, f"without_{transit_road}")
    other = {}
    for other_year in other_years:
        other_rows = rows_of(other_year)
        other[other_year] = {"stations": len(other_rows), "used": sum(row["used"] for row in other_rows),
                             "excluded": count_by(other_rows, "exclusion_reason")}
        summary += summarise([row for row in other_rows if row["used"]], other_year, "main")

    report = {
        "source": {"file": bast.name, "sha256": digest, "stations_file": stations.name,
                   "stations_sha256_lf": hashlib.sha256(stations.read_bytes().replace(b"\r\n", b"\n")).hexdigest()},
        "attribution": "Bundesanstalt fuer Strassen- und Verkehrswesen (BASt), automatische Dauerzaehlstellen, "
                       f"Jahresergebnisse {', '.join(sorted({year, *other_years}))}, CC BY 4.0; stations and columns selected, ratios and Kfz minus SV derived",
        "parameters": {"count_year": year, "minimum_counted_days": minimum_counted_days,
                       "stricter_counted_days": stricter_counted_days, "transit_road": transit_road,
                       "other_years": other_years},
        "stations": len(rows), "used": len(used),
        "used_by_road_type": count_by(used, "road_type"),
        "excluded": count_by(rows, "exclusion_reason"),
        "excluded_stations": {row["station_id"]: row["exclusion_reason"] for row in rows if not row["used"]},
        "used_with_bast_remark": count_by(used, "bast_remark"),
        "counted_days_of_used_stations": {"minimum": min(row["counted_days"] for row in used),
                                          "median": statistics.median(row["counted_days"] for row in used),
                                          "maximum": max(row["counted_days"] for row in used)},
        "other_years": other,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"bast_dz_{year}_annual_factors"
    write_csv(out_dir / f"{stem}_by_station.csv", STATION_COLUMNS, rows)
    write_csv(out_dir / f"{stem}_summary.csv", SUMMARY_COLUMNS, summary)
    with open(out_dir / f"{stem}_report.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    logger.info("stations: %d used of %d; excluded %s; used with a BASt remark (kept) %d", len(used), len(rows),
                report["excluded"], sum(report["used_with_bast_remark"].values()))
    for line in summary[:9]:
        logger.info("%(road_type)s %(vehicle_class)s: weighted %(traffic_weighted_mean)s, median %(median)s, "
                    "range %(minimum)s to %(maximum)s, n %(stations)d", line)
    return report


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bast", type=Path, required=True, help="raw BASt annual file (all years, ISO-8859-1)")
    parser.add_argument("--stations", type=Path, default=COUNTS_DIRECTORY / "bast_dz_2024_study_area.csv",
                        help="committed extract that names the stations of the study area")
    parser.add_argument("--out-dir", type=Path, default=COUNTS_DIRECTORY)
    parser.add_argument("--year", default="2024", help="count year; must be the year of the extract")
    parser.add_argument("--other-years", default="2022,2023,2025",
                        help="comma-separated years summarised as a stability check, may be empty")
    parser.add_argument("--minimum-counted-days", type=int, default=90,
                        help="ASSUMPTION: stations with fewer completely counted days are excluded (a quarter of a year)")
    parser.add_argument("--stricter-counted-days", type=int, default=183, help="sensitivity: the same selection with this bound instead (half a year)")
    parser.add_argument("--transit-road", default="A2",
                        help="road summarised on its own and left out: the A2 carries long-distance traffic, whose "
                             "light vehicles do not drop on weekends, and holds several stations in a row")
    parser.add_argument("--expected-sha256", default=RECORDED_SHA256, help="empty string switches the check off")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[bast_annual_factors] %(message)s")
    build(args.bast, args.stations, args.out_dir, args.year, [y for y in args.other_years.split(",") if y],
          args.minimum_counted_days, args.stricter_counted_days, args.transit_road, args.expected_sha256)


if __name__ == "__main__":
    main()
