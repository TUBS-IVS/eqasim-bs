"""Extract the committed Kita (kindergarten) Plaetze reference from the LSN file.

One-time extraction. Reads the LSN K2300112 "Kindertageseinrichtungen, taetige
Personen und Plaetze" Excel-2003 SpreadsheetML, keeps the ZGB-8 units (kreisfreie
Staedte at the 3-digit Kreis level + Landkreis Einheits-/Samtgemeinden at the
6-digit level), and writes nds_kitas_zgb.csv. The synpp pipeline reads ONLY the CSV.

Usage:
  python scripts/extract_nds_kitas.py `
    --xml "C:/Users/bienzeisler/Downloads/Kitas NDS/K2300112_Kindertageseinrichtungen_Plaetze_2025.xml" `
    --out eqasim-data/data/braunschweig/schools/nds_kitas_zgb.csv
"""
from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd

_NS = "{urn:schemas-microsoft-com:office:spreadsheet}"
ZGB_KREISFREI = {"101", "102", "103"}
ZGB_LANDKREISE = {"151", "153", "154", "157", "158"}


def _read_rows(xml_path):
    root = ET.parse(xml_path).getroot()
    rows = []
    for row in root.iter(_NS + "Row"):
        cells = []
        for c in row.findall(_NS + "Cell"):
            d = c.find(_NS + "Data")
            cells.append((d.text or "").strip() if d is not None else "")
        rows.append(cells)
    return rows


def _to_float(s):
    s = (s or "").replace(".", "").replace(",", ".").strip()
    try:
        return float(s)
    except ValueError:
        return None


def parse_kita_rows(rows):
    """From the raw SpreadsheetML cell rows return dicts with lsn_code, name,
    einrichtungen, plaetze for the data rows (those whose first cell starts with a
    numeric code)."""
    out = []
    for cells in rows:
        if not cells or not cells[0]:
            continue
        head = cells[0].split(None, 1)
        code = head[0]
        if not code.isdigit():
            continue
        name = head[1].strip() if len(head) > 1 else ""
        einr = _to_float(cells[1]) if len(cells) > 1 else None
        plaetze = _to_float(cells[6]) if len(cells) > 6 else None
        if plaetze is None:
            continue
        out.append({"lsn_code": code, "name": name,
                    "einrichtungen": einr if einr is not None else 0.0,
                    "plaetze": plaetze})
    return out


def filter_zgb_units(parsed):
    """Keep kreisfreie Staedte (3-digit code in ZGB_KREISFREI) + Landkreis
    Einheits-/Samtgemeinden (6-digit code whose Kreis prefix is in
    ZGB_LANDKREISE). Drops the 3-digit Landkreis totals (would double-count)."""
    keep = []
    for r in parsed:
        c = r["lsn_code"]
        if len(c) == 3 and c in ZGB_KREISFREI:
            keep.append(r)
        elif len(c) == 6 and c[:3] in ZGB_LANDKREISE:
            keep.append(r)
    return keep


def parse_kita_controls(rows: list) -> pd.DataFrame:
    """Keep local facility counts by observed age class, including suppressed cells."""
    def count(value):
        if value == "-":
            return 0
        if value in ("", ".", "...", "/"):
            return pd.NA
        number = int(value.replace(".", ""))
        if number < 0:
            raise ValueError(f"Negative LSN count {value}")
        return number

    records = []
    for row in rows:
        if not row or not row[0].strip():
            continue
        code = row[0].split()[0]
        if not code.isdigit() or not filter_zgb_units([{"lsn_code": code}]):
            continue
        if len(row) < 7:
            raise ValueError(f"Incomplete LSN counts for {code}")
        values = [count(v.strip()) for v in row[1:7]]
        if not any(pd.isna(v) for v in values[:5]) and sum(values[1:5]) != values[0]:
            raise ValueError(f"Facility classes do not sum to total for {code}")
        records.append([code, *values])
    columns = ["lsn_code", "facilities", "u3_only", "preschool", "school_only", "mixed", "places"]
    return pd.DataFrame(records, columns=columns).set_index("lsn_code", verify_integrity=True).astype("Int64")


def _attendance(rows, codes, prefix):
    records = []
    for row in rows:
        if not row or not row[0].strip():
            continue
        code = row[0].split()[0]
        if code in codes:
            values = [row[i].strip() for i in (1, 2, 5, 8, 10)]
            records.append([code, *[0 if v == "-" else int(v) if v.isdigit() else pd.NA for v in values]])
    ages = ["total", "u3", "age3_5", "age6_10", "age11_13"]
    frame = pd.DataFrame(records, columns=["lsn_code", *ages]).set_index("lsn_code", verify_integrity=True)
    if set(frame.index) != set(codes):
        raise ValueError("Incomplete set of LSN attendance codes")
    frame = frame.astype("Int64")
    if (frame.iloc[:, 1:].sum(axis=1, min_count=4) != frame.total).any():
        raise ValueError("Attendance by age does not reconcile")
    return frame.add_prefix(prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xml", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--audit", type=Path, help="Optional type and attendance audit CSV")
    parser.add_argument("--children", type=Path, help="K2300223 children by age")
    parser.add_argument("--schoolchildren", type=Path, help="K2300223 schoolchildren")
    args = parser.parse_args()
    if args.audit:
        if not args.children or not args.schoolchildren or args.audit.resolve() == args.out.resolve():
            parser.error("--audit requires both K2300223 inputs and a separate output")
        audit = parse_kita_controls(_read_rows(args.xml))
        for path, prefix in ((args.children, "children_"), (args.schoolchildren, "pupils_")):
            audit = audit.join(_attendance(_read_rows(path), audit.index, prefix))
        args.audit.parent.mkdir(parents=True, exist_ok=True)
        audit.to_csv(args.audit)

    parsed = parse_kita_rows(_read_rows(args.xml))
    units = filter_zgb_units(parsed)
    df = pd.DataFrame(units, columns=["lsn_code", "name", "einrichtungen", "plaetze"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False)
    print("[extract_nds_kitas] %d ZGB units, %d facilities, %d Plaetze -> %s"
          % (len(df), int(df["einrichtungen"].sum()), int(df["plaetze"].sum()), args.out))


if __name__ == "__main__":
    main()
