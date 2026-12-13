"""Build the local #316 stock, period and age-specific MiD power inputs."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS, KBA_SUBDIR
from braunschweig.data.kba.hsn_tsn import HSN_TSN_RELATIVE_PATH
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, TABLE, VariantTargets
from scripts.build_mid_age_by_segment_status import SURVEY_YEAR, _AGE_BINS, _BAUJ_MAX, _BAUJ_MIN
from scripts.build_mid_power import SOURCE_NAME, _read_cars, _supported_histogram

# Volkswagen Classic profiles, inclusive production years. Match body and kW.
# https://www.volkswagen-newsroom.com/en/vehicle-data-golf-1-gti-profile-19499
# https://www.volkswagen-newsroom.com/en/vehicle-data-golf-6-profile-19485
# https://www.volkswagen-newsroom.com/en/vehicle-data-golf-6-variant-profile-19529
ENGINES = {
    ("VW Golf I GTI", 81): (1976, 1982),
    ("VW Golf I GTI", 82): (1982, 1983),
    ("VW Golf VI 1.4 TSI", 118): (2008, 2012),
    ("VW Golf VI 1.2 TSI", 63): (2010, 2012),
    ("VW Golf VI 1.2 TSI", 77): (2009, 2012),
    ("VW Golf VI 1.6 TDI", 77): (2009, 2012),
    ("VW Golf VI 2.0 TDI", 81): (2008, 2009),
    ("VW Golf VI 1.2 TSI Variant", 63): (2010, 2013),
    ("VW Golf VI 1.2 TSI Variant", 77): (2009, 2013),
}
# https://www.volkswagen-newsroom.com/en/50-years-of-golf-2024-17906
# Only the basic hatchback. Golf VI 1.4 production extended into 2013.
GENERATIONS = {"I": (1974, 1983), "II": (1983, 1991), "III": (1991, 1997),
               "IV": (1997, 2003), "V": (2003, 2008), "VI": (2008, 2013), "VII": (2012, 2019)}
SV_ROW = re.compile(r"^([A-Z0-9]{4}) ([A-Z0-9]{3}) .+? (\d{4})-\d\d-\d\d \S+ \S+ \d{4} (\d+) ")


def period_for(model: str, kw: int, assigned: int | None):
    """Distinguish observed periods from a one-age-band assignment proxy."""
    if (model, kw) in ENGINES:
        return (*ENGINES[model, kw], "engine")
    match = re.match(r"VW Golf ([IV]+) ", model)
    if match and match[1] in GENERATIONS and not re.search(
            r"Cabrio|Variant|Plus|Sportsvan|Country|Citystromer", model, re.I):
        start, end = GENERATIONS[match[1]]
        if assigned is None or assigned <= end:
            return max(start, assigned or start), end, "generation"
    if assigned is not None:
        # Assumed five-year window, not a reported production end.
        return assigned, assigned + 4, "assignment"
    return None


def parse_dates(lines):
    years = {}
    for line in lines:
        match = SV_ROW.match(line)
        if match:
            hsn, tsn, year, kw = match.groups()
            key = hsn, tsn, int(kw)
            if years.setdefault(key, int(year)) != int(year):
                raise ValueError(f"Conflicting SV 4.2 assignment years for {key}")
    return years


def _lines(path):
    import pypdfium2 as pdf

    with pdf.PdfDocument(path) as document:
        for i in range(len(document)):
            page = document[i]
            text = page.get_textpage().get_text_range()
            if i == 7 and "15. August 2025" not in text:
                raise ValueError(f"{path}: expected SV 4.2 dated 15 August 2025")
            yield from text.splitlines()
            page.close()


def stock_counts(path):
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if book["Impressum"]["C9"].value != "1. Januar 2026":
            raise ValueError(f"{path}: expected FZ 6 for 1 January 2026")
        counts = {}
        for _, hsn, _, tsn, _, count in book["FZ 6.1"].iter_rows(min_row=9, values_only=True):
            if tsn is None and count is None:
                continue
            if (hsn, tsn) in counts or type(count) is not int or count < 1:
                raise ValueError(f"{path}: duplicate or invalid FZ 6.1 count for {hsn}/{tsn}")
            counts[hsn, tsn] = count
        return counts
    finally:
        book.close()


def survey_cars(path):
    cars, _ = _read_cars(path)
    years = pd.read_csv(path, usecols=["A_BAUJ"])["A_BAUJ"].loc[cars.index]
    cars["age_band"] = pd.cut(SURVEY_YEAR - years.where(years.between(_BAUJ_MIN, _BAUJ_MAX)),
                              bins=_AGE_BINS, labels=AGE_BAND_LABELS, right=False)
    cars = cars.loc[cars.powertrain.isin(DRIVES) & cars.age_band.notna()].copy()
    cars["bin"] = np.searchsorted(CUTS_KW, cars.A_KW, side="right")
    return cars


def survey_targets(path):
    cars = survey_cars(path)
    rows = []
    for (segment, drive), group in cars.groupby(["segment", "powertrain"]):
        for band, subset in [("all", group), *group.groupby("age_band", observed=True)]:
            hist, kept, effective = _supported_histogram(subset)
            if hist.any():
                rows.append(dict(segment=segment, powertrain=drive, age_band=band,
                                 shares=hist.tolist(), households=kept.H_ID.nunique(),
                                 effective_households=effective, weight=kept.A_GEW.sum()))
    if not rows:
        raise ValueError(f"{path}: no supported MiD power cells")
    return rows


def build_periods(catalogue, stock, dates):
    frame = pd.read_csv(catalogue, dtype={"hsn": str, "tsn": str})
    keys = ["hsn", "tsn"]
    frame = frame.drop_duplicates(keys + ["model", "power_kw", "fuel", "displacement_ccm"])
    ambiguous = frame.duplicated(keys, keep=False)
    rows = []
    audit = Counter(ambiguous_rows=int(ambiguous.sum()))
    for r in frame.loc[~ambiguous].itertuples():
        count = stock.get((r.hsn, r.tsn))
        if not count:
            audit["no_stock"] += 1
            continue
        kw = int(r.power_kw)
        period = period_for(r.model, kw, dates.get((r.hsn, r.tsn, kw)))
        if not period or kw <= 0 or kw != r.power_kw:
            audit["no_period_or_rating"] += 1
            continue
        rows.append((r.hsn, r.tsn, kw, count, *period))
        audit[period[-1]] += 1
    return rows, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, required=True, help="B1 Autos file or CSV directory")
    parser.add_argument("--fz6", type=Path, required=True, help="KBA FZ 6 workbook, January 2026")
    parser.add_argument("--sv42", type=Path, required=True, help="KBA SV 4.2 PDF, August 2025")
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data")
    args = parser.parse_args()
    mid = args.mid_path / SOURCE_NAME if args.mid_path.is_dir() else args.mid_path
    catalogue = args.data_path / HSN_TSN_RELATIVE_PATH
    targets = survey_targets(mid)
    stock = stock_counts(args.fz6)
    dates = parse_dates(_lines(args.sv42))
    if not dates or not stock:
        raise ValueError("No SV 4.2 assignment years or FZ 6 stock counts parsed")
    periods, audit = build_periods(catalogue, stock, dates)
    digests = {p.name: sha256(p.read_bytes()).hexdigest() for p in (mid, catalogue, args.fz6, args.sv42)}
    data = dict(schema=1, source_sha256=digests, audit=audit, periods=periods, targets=targets)
    output = args.data_path / KBA_SUBDIR / TABLE
    output.parent.mkdir(exist_ok=True, parents=True)
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(data, allow_nan=False) + "\n", encoding="utf-8")
    VariantTargets.read(temp)
    temp.replace(output)
    print(f"{output.name}: FZ6={len(stock)}, SV4.2={len(dates)}, periods={len(periods)} "
          f"{dict(audit)}, survey cells={len(targets)}, source SHA-256={digests}")


if __name__ == "__main__":
    main()
