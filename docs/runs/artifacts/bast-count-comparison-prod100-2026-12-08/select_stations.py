#!/usr/bin/env python3
"""Measurement helper for issue #693. NOT pipeline code. Reads no model volumes.

Step 1 of the BASt count comparison: select the BASt permanent count stations of one year whose
coordinates (Koor_UTM32_E/N, ETRS89 / UTM 32N = EPSG:25832, the model CRS) lie inside the study area,
and write the extract of the columns the pre-registered rule of issue #693 uses
(comment 7408528081) plus the identification columns.

Study area: union of the VG250 municipalities (layer vg250_gem) whose AGS starts with one of the
district prefixes of the model (config braunschweig.political_prefix), the same territorial definition
as the indicator zones (braunschweig.indicators.zones). A station on the boundary is inside if the
point lies within the dissolved polygon; no buffer.

BASt number format: German (thousands '.', decimal ','). Values are written as plain numbers;
empty cells stay empty (no value for that year, never imputed).
"""
import argparse
import csv
import io
import zipfile

import geopandas as gpd
from shapely.geometry import Point

ID_COLUMNS = ["Jahr", "DZ_Nr", "DZ_Name", "Land_Code", "Str_Kl", "Str_Nr", "Str_Zus", "Erf_Art",
              "Fernziel_Ri1", "Nahziel_Ri1", "Hi_Ri1", "Fernziel_Ri2", "Nahziel_Ri2", "Hi_Ri2",
              "Anz_Fs_Q", "Koor_UTM32_E", "Koor_UTM32_N"]
VALUE_COLUMNS = ["DTV_Kfz_W_MobisFr_Q", "DTV_Kfz_W_MobisFr_Ri1", "DTV_Kfz_W_MobisFr_Ri2",
                 "DTV_SV_W_MobisFr_Q", "pSV_W_MobisFr_Q"]
INTEGER_COLUMNS = {"Koor_UTM32_E", "Koor_UTM32_N", "DTV_Kfz_W_MobisFr_Q", "DTV_Kfz_W_MobisFr_Ri1",
                   "DTV_Kfz_W_MobisFr_Ri2", "DTV_SV_W_MobisFr_Q"}


def german_number(text, integer):
    text = text.strip()
    if text == "":
        return ""
    plain = text.replace(".", "").replace(",", ".")
    return str(int(plain)) if integer else str(float(plain))


def study_area(vg250_zip, member, prefixes):
    with zipfile.ZipFile(vg250_zip) as archive:
        with archive.open(member) as handle:
            municipalities = gpd.read_file(io.BytesIO(handle.read()), layer="vg250_gem")
    municipalities = municipalities.to_crs("EPSG:25832")
    selected = municipalities[municipalities["AGS"].astype(str).str[:5].isin(prefixes)]
    if selected.empty:
        raise SystemExit("no municipality matches the district prefixes")
    print("municipalities in study area: %d, districts: %s" % (
        len(selected), sorted(selected["AGS"].astype(str).str[:5].unique())))
    return selected.geometry.union_all() if hasattr(selected.geometry, "union_all") else selected.geometry.unary_union


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bast", required=True)
    parser.add_argument("--vg250-zip", required=True)
    parser.add_argument("--vg250-member", required=True)
    parser.add_argument("--prefixes", required=True, help="comma-separated district AGS prefixes")
    parser.add_argument("--year", default="2024")
    parser.add_argument("--encoding", default="utf-8")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    area = study_area(args.vg250_zip, args.vg250_member, args.prefixes.split(","))
    with open(args.bast, encoding=args.encoding, newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        missing = [c for c in ID_COLUMNS + VALUE_COLUMNS if c not in reader.fieldnames]
        if missing:
            raise SystemExit("columns missing in the BASt file: %s" % missing)
        rows = [r for r in reader if r["Jahr"].strip() == args.year]
    print("stations in year %s: %d" % (args.year, len(rows)))

    inside, no_coordinates = [], 0
    for row in rows:
        east, north = row["Koor_UTM32_E"].strip(), row["Koor_UTM32_N"].strip()
        if not east or not north:
            no_coordinates += 1
            continue
        point = Point(float(german_number(east, True)), float(german_number(north, True)))
        if area.contains(point):
            inside.append(row)
    print("stations without coordinates: %d (cannot be placed, listed nowhere)" % no_coordinates)
    print("stations inside the study area: %d" % len(inside))

    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(ID_COLUMNS + VALUE_COLUMNS)
        for row in sorted(inside, key=lambda r: int(r["DZ_Nr"])):
            values = []
            for column in ID_COLUMNS + VALUE_COLUMNS:
                if column in INTEGER_COLUMNS:
                    values.append(german_number(row[column], True))
                elif column == "pSV_W_MobisFr_Q":
                    values.append(german_number(row[column], False))
                else:
                    values.append(row[column].strip())
            writer.writerow(values)
            print(" ".join(values))


if __name__ == "__main__":
    main()
