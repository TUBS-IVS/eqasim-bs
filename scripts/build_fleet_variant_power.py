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
from braunschweig.data.kba.hsn_tsn import ELECTRIFIED_FUELS, HSN_TSN_RELATIVE_PATH
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, MODEL_TABLE, TABLE, VariantTargets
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
SV_ROW = re.compile(r"^([A-Z0-9]{4}) ([A-Z0-9]{3}) .+? (\d{4})-\d\d-\d\d \S+ \S+ (\d{4}) (\d+) ")

# https://www.volkswagen-newsroom.com/en/vehicle-data-golf-7-profile-20039
# The GTE key uses combustion power. The profile reports 150 kW combined.
GOLF_VII = {
    ("VW Golf VII 1.0 TSI", 85): (2017, 2019),
    ("VW Golf VII 1.4 TSI", 90): (2013, 2014),
    ("VW Golf VII 1.5 TSI", 96): (2017, 2019),
    ("VW Golf VII 1.5 TSI", 110): (2017, 2019),
    ("VW Golf VII 1.6 TDI", 77): (2013, 2014),
    ("VW Golf VII 1.6 TDI", 81): (2015, 2016),
    ("VW Golf VII 1.6 TDI", 85): (2017, 2019),
    ("VW Golf VII 2.0 TDI", 110): (2013, 2019),
    ("VW Golf VII GTD 2.0 TDI", 135): (2014, 2019),
    ("VW Golf VII 1.4 GTE Hybrid", 110): (2014, 2018),
    ("VW Golf VII Elektro", 85): (2014, 2016),
    ("VW Golf VII Elektro", 100): (2017, 2020),
}
# Generation envelopes only. The first possible year is also bounded by
# the TSN assignment. Exclude bodies with separate production histories.
# https://www.volkswagen-newsroom.com/en/passat-19532
# https://www.volkswagen-newsroom.com/en/polo-19061
# https://www.media.stellantis.com/em-en/opel/press/40-years-of-opel-corsa-a-success-story-in-six-acts
# https://www.media.stellantis.com/em-en/opel/press/opel-kadett-and-astra-90-years-as-defining-force-of-compact-class
SERIES = {
    "VW Passat": {"B1": (1973, 1980), "B2": (1980, 1988), "B3": (1988, 1993),
                  "B4": (1993, 1997), "B5": (1996, 2005), "B6": (2005, 2010), "B7": (2010, 2014)},
    "VW Polo": {"I": (1975, 1981), "II": (1981, 1994), "III": (1994, 2001),
                "IV": (2001, 2009), "V": (2009, 2017)},
    "Opel Corsa": {"A": (1982, 1993), "B": (1993, 2000), "C": (2000, 2006),
                   "D": (2006, 2014), "E": (2014, 2019)},
    "Opel Astra": {"F": (1991, 1997), "G": (1998, 2004), "H": (2004, 2009),
                   "J": (2009, 2015), "K": (2015, 2021)},
}


def reviewed_period(model, kw, assigned):
    """Return additional manufacturer evidence only for an identified generation."""
    if (model, kw) in GOLF_VII:
        return (*GOLF_VII[model, kw], "engine")
    match = re.match(r"^(VW Passat|VW Polo|Opel Astra|Opel Corsa)[ -]([A-Z0-9]+)\+?(?: |$)", model)
    if not match or re.search(r"Cabrio|GTC|Coupe|Classic|Caravan|STH|Alltrack|Country", model, re.I):
        return None
    bounds = SERIES[match[1]].get(match[2])
    if bounds and (assigned is None or assigned <= bounds[1]):
        return max(bounds[0], assigned or bounds[0]), bounds[1], "generation"
    return None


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


def parse_dates(lines, fuel_codes=None):
    years = {}
    for line in lines:
        match = SV_ROW.match(line)
        if match:
            hsn, tsn, year, fuel, kw = match.groups()
            key = hsn, tsn, int(kw)
            if years.setdefault(key, int(year)) != int(year):
                raise ValueError(f"Conflicting SV 4.2 assignment years for {key}")
            if fuel_codes is not None and fuel_codes.setdefault(key, fuel) != fuel:
                raise ValueError(f"Conflicting SV 4.2 fuel codes for {key}")
    return years


def sv42_lines(path):
    """The text lines of KBA SV 4.2, one vehicle type each apart from headers and explanations."""
    import pypdfium2 as pdf

    with pdf.PdfDocument(path) as document:
        for i in range(len(document)):
            page = document[i]
            text = page.get_textpage().get_text_range()
            if i == 7 and "15. August 2025" not in text:
                raise ValueError(f"{path}: expected SV 4.2 dated 15 August 2025")
            yield from text.splitlines()
            page.close()


def registered_types(path):
    """``hsn, tsn, trade_name, registered_cars`` of every vehicle type in KBA FZ 6.1, 1 January 2026."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if book["Impressum"]["C9"].value != "1. Januar 2026":
            raise ValueError(f"{path}: expected FZ 6 for 1 January 2026")
        types = {}
        for _, hsn, _, tsn, name, count in book["FZ 6.1"].iter_rows(min_row=9, values_only=True):
            if tsn is None and count is None:
                continue
            if (hsn, tsn) in types or type(count) is not int or count < 1:
                raise ValueError(f"{path}: duplicate or invalid FZ 6.1 count for {hsn}/{tsn}")
            types[hsn, tsn] = str(name).strip(), count
    finally:
        book.close()
    return pd.DataFrame([(*code, *row) for code, row in types.items()], columns=["hsn", "tsn", "trade_name", "registered_cars"])


def stock_counts(path):
    types = registered_types(path)
    return dict(zip(zip(types.hsn, types.tsn), types.registered_cars.tolist()))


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

    def add(segment, drive, band, subset):
        hist, kept, effective = _supported_histogram(subset)
        if hist.any():
            rows.append(dict(segment=segment, powertrain=drive, age_band=band,
                             shares=hist.tolist(), households=kept.H_ID.nunique(),
                             effective_households=effective, weight=kept.A_GEW.sum()))
            if segment != "all" and band != "all":
                # The overall cell mean includes valid cars from thin bins.
                # Their individual class shares remain suppressed.
                rows[-1]["mean_kw"] = float(np.average(subset.A_KW, weights=subset.A_GEW))

    for (segment, drive), group in cars.groupby(["segment", "powertrain"]):
        add(segment, drive, "all", group)
        for band, subset in group.groupby("age_band", observed=True):
            add(segment, drive, band, subset)
    # Pool survey cars before the household screen. Averaging released
    # segment shares would omit the sparse classes that need this margin.
    for (drive, band), group in cars.groupby(["powertrain", "age_band"], observed=True):
        add("all", drive, band, group)
    if not rows:
        raise ValueError(f"{path}: no supported MiD power cells")
    return rows


def build_periods(catalogue, stock, dates, *, model_age=False):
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
        assigned = dates.get((r.hsn, r.tsn, kw))
        period = reviewed_period(r.model, kw, assigned) if model_age else None
        period = period or period_for(r.model, kw, assigned)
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
    codes = {}
    dates = parse_dates(sv42_lines(args.sv42), codes)
    if not dates or not stock:
        raise ValueError("No SV 4.2 assignment years or FZ 6 stock counts parsed")
    digests = {p.name: sha256(p.read_bytes()).hexdigest() for p in (mid, catalogue, args.fz6, args.sv42)}
    frame = pd.read_csv(catalogue, dtype={"hsn": str, "tsn": str})
    keys = set(zip(frame.hsn, frame.tsn, frame.power_kw))
    fuels = [(*key, code) for key, code in codes.items()
             if code in ELECTRIFIED_FUELS and key in keys and key[2] > 0]
    for version, name in [(1, TABLE), (2, MODEL_TABLE)]:
        periods, audit = build_periods(catalogue, stock, dates, model_age=version == 2)
        cells = targets if version == 2 else [
            {k: v for k, v in r.items() if k != "mean_kw"} for r in targets if r["segment"] != "all"]
        data = dict(schema=version, source_sha256=digests, audit=audit, periods=periods, targets=cells)
        if version == 2:
            data["fuel_codes"] = fuels
        output = args.data_path / KBA_SUBDIR / name
        output.parent.mkdir(exist_ok=True, parents=True)
        temp = output.with_suffix(".tmp")
        temp.write_text(json.dumps(data, allow_nan=False) + "\n", encoding="utf-8")
        VariantTargets.read(temp, model_age=version == 2, age_margins=version == 2)
        temp.replace(output)
        print(f"{name}: FZ6={len(stock)}, SV4.2={len(dates)}, periods={len(periods)} "
              f"{dict(audit)}, survey cells={len(cells)}, fuel codes={len(data.get('fuel_codes', []))}, "
              f"source SHA-256={digests}")


if __name__ == "__main__":
    main()
