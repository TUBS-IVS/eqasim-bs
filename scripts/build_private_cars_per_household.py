"""Build the register table of private cars per census household (#868).

The district targets for cars per household (``target2026_number_of_cars_by_kreis.csv``)
are corrected with this table. It divides the private passenger cars registered in each
district (KBA FZ 27.17, 1 January 2025) by the private households of the census 2022
(15 May 2022) and converts the register ratio to the survey definition of "cars in the
household" with one state-wide factor:

    conversion_factor = private cars of Lower Saxony (KBA FZ 27.5)
                        / census households of Lower Saxony
                        / mean of H_ANZAUTO in MiD 2023 (weighted, Lower Saxony)

ASSUMPTION: the factor is one ratio for the whole state and is applied to every
district. It absorbs the part of the household fleet that is not a private registration
(company cars used privately, cars of other registration places) and the difference
between the three reference dates. Whether it differs between districts is not known
from these sources.

Inputs are local files (the raw census and KBA workbook are gitignored, the MiD household
file is restricted). From the MiD file only the weighted mean of ``H_ANZAUTO`` and the number
of households are used and committed. Only file names, reference dates and SHA-256 are
written to the table header, never a local path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

DATA = REPO / "eqasim-data/data"
KBA_DIR = DATA / "braunschweig/kba"
DEFAULT_CENSUS = DATA / "braunschweig/5000H-2001_de_flat.csv"
DEFAULT_KBA_WORKBOOK = KBA_DIR / "fz27_202501.xlsx"
DEFAULT_MUNICIPALITY_TABLE = KBA_DIR / "derived/kba_gemeinde_private_bev.csv"
DEFAULT_MID = REPO.parent / "popsimprep/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV"
DEFAULT_OUTPUT = KBA_DIR / "derived/kba_private_cars_per_household.csv"

MID_HOUSEHOLD_FILE = "MiD2023_Haushalte.csv"
KBA_SHEET = "FZ 27.5"
KBA_STATE_NAME = "Niedersachsen"
STATE_DISTRICT_PREFIX = "03"
STATE_ROW_ID = "03NDS"
CAR_COUNTS = (0, 1, 2, 3)  # H_ANZAUTO; 3 means three or more
NO_ANSWER_CODE = 99
RATIO_DECIMALS = 6
CENSUS_REFERENCE_DATE = "2022-05-15"
KBA_REFERENCE_DATE = "2025-01-01"
LOG = logging.getLogger("build_private_cars_per_household")


def _census_total_rows(path: Path) -> pd.DataFrame:
    """Published total row of every municipality of the census table, checked."""
    columns = ["1_variable_attribute_code", "2_variable_attribute_code",
               "3_variable_attribute_code", "value"]
    frame = pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype=str, keep_default_na=False,
                        usecols=columns)
    totals = frame.loc[frame["2_variable_attribute_code"].eq("")
                       & frame["3_variable_attribute_code"].eq("")]
    municipality = totals["1_variable_attribute_code"]
    if totals.empty or not municipality.str.fullmatch(r"\d{12}").all():
        raise ValueError(f"{path.name}: expected twelve-digit municipality keys in every total row")
    if municipality.duplicated().any():
        raise ValueError(f"{path.name}: a municipality has more than one total row")
    return totals


def census_households(path: Path) -> pd.Series:
    """Households per five-digit district (census 2022), all of Germany.

    Only the published total row of each municipality is used: the rows whose size code
    and type code are both empty. The size and type classes are never summed because
    single cells of them are suppressed. ``-`` means no household. The index is the
    first five digits of the twelve-digit municipality key.
    """
    totals = _census_total_rows(path)
    municipality = totals["1_variable_attribute_code"]
    value = totals["value"].where(totals["value"].ne("-"), "0")
    if not value.str.fullmatch(r"\d+").all():
        raise ValueError(f"{path.name}: a total row has a value that is neither a count nor '-'")
    households = value.astype(np.int64).groupby(municipality.str.slice(stop=5)).sum()
    households.index.name = "ars5"
    LOG.info("census %s: %d municipalities, %d districts, %d households",
             CENSUS_REFERENCE_DATE, len(totals), len(households), households.sum())
    return households


def census_municipality_counts(path: Path) -> pd.Series:
    """Number of municipalities with a published total row per five-digit district."""
    municipality = _census_total_rows(path)["1_variable_attribute_code"]
    counts = municipality.groupby(municipality.str.slice(stop=5)).size()
    counts.index.name = "ars5"
    return counts


def survey_cars_per_household(path: Path, state: int = 3) -> tuple[float, int]:
    """Weighted mean of ``H_ANZAUTO`` (0 to 3) in one state and the number of households.

    The weight is ``H_HOCH``. Code 99 (no answer) is dropped and counted in the log.
    Only these two aggregates leave the function: the file is restricted.
    """
    frame = pd.read_csv(path, usecols=["BLAND", "H_ANZAUTO", "H_HOCH"], encoding="latin-1",
                        dtype=str)
    frame = frame.loc[frame.BLAND.astype(int).eq(state)]
    cars = frame.H_ANZAUTO.astype(int)
    no_answer = cars.eq(NO_ANSWER_CODE)
    if not cars[~no_answer].isin(CAR_COUNTS).all():
        raise ValueError(f"{path.name}: unexpected H_ANZAUTO code in state {state}")
    # The MiD 2023 file writes a decimal point; a decimal comma is accepted as well.
    weight = frame.H_HOCH.str.replace(",", ".", regex=False).astype(float)
    kept = ~no_answer
    if not kept.any() or not (np.isfinite(weight[kept]) & (weight[kept] > 0)).all():
        raise ValueError(f"{path.name}: no households or invalid H_HOCH weights in state {state}")
    mean = float(np.average(cars[kept], weights=weight[kept]))
    LOG.info("MiD 2023 state %d: %d households kept, %d without answer (code %d) dropped, "
             "weighted mean cars per household %.6f",
             state, kept.sum(), no_answer.sum(), NO_ANSWER_CODE, mean)
    return mean, int(kept.sum())


def state_private_cars(path: Path, state_name: str = KBA_STATE_NAME) -> int:
    """Private passenger cars of one state from KBA FZ 27.5, total column."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(workbook[KBA_SHEET].iter_rows(min_row=9, values_only=True))
    finally:
        workbook.close()
    state, found = None, []
    for row in rows:
        if row[1] is not None:  # the state name stands on the first row of the state only
            state = str(row[1]).strip()
        if state == state_name and row[2] is not None and str(row[2]).startswith("Private"):
            found.append(row[10])
    if len(found) != 1 or not isinstance(found[0], (int, float)) or found[0] <= 0:
        raise ValueError(f"{path.name} sheet {KBA_SHEET}: expected one private row with a positive "
                         f"total for {state_name}, found {found}")
    LOG.info("KBA %s %s: %d private cars on %s", KBA_SHEET, state_name, found[0], KBA_REFERENCE_DATE)
    return int(found[0])


def district_private_cars(path: Path, census_municipalities: pd.Series | None = None) -> pd.Series:
    """Private cars per district: sum of the municipality ``private_total`` values.

    A municipality that is missing in a KBA edition would lower the sum of its district
    without a trace. With ``census_municipalities`` (municipalities per district of the
    census) the number of municipalities per district is compared and a difference raises
    ``ValueError`` naming the district and both counts.
    """
    municipalities = pd.read_csv(path, dtype={"kreis_ags5": str})
    if municipalities.private_total.isna().any():
        raise ValueError(f"{path.name}: a municipality has no private_total")
    grouped = municipalities.groupby("kreis_ags5")
    if census_municipalities is not None:
        counts = grouped.size()
        for district, count in counts.items():
            expected = int(census_municipalities.get(district, 0))
            if count != expected:
                raise ValueError(f"{path.name}: district {district} has {count} municipalities, "
                                 f"the census has {expected}; a municipality is missing or "
                                 "added in this KBA edition, so the district sum is not comparable.")
        LOG.info("municipalities per district equal the census in all %d districts (%d in total)",
                 len(counts), counts.sum())
    private = grouped.private_total.sum().sort_index()
    private.index.name = "ars5"
    return private


def private_cars_per_household(private: pd.Series, households: pd.Series,
                               state_private: float, survey_mean: float) -> pd.DataFrame:
    """One row per district of ``private`` plus the state row ``03NDS``.

    ``conversion_factor`` is the same in every row (ASSUMPTION: one state-wide ratio for
    every district). The state households are the sum over all districts of the state
    in ``households``, not only over the districts of ``private``.
    """
    missing = sorted(set(private.index) - set(households.index))
    if missing:
        raise ValueError(f"districts without census households: {missing}")
    state_households = int(households[households.index.str.startswith(STATE_DISTRICT_PREFIX)].sum())
    factor = state_private / state_households / survey_mean
    table = pd.DataFrame({
        "ars5": [*private.index, STATE_ROW_ID],
        "private_cars": [*private.to_numpy(), state_private],
        "households": [*households.loc[private.index].to_numpy(), state_households],
    })
    table["private_cars_per_household"] = table.private_cars / table.households
    table["conversion_factor"] = factor
    table["cars_per_household"] = table.private_cars_per_household / factor
    return table


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build(census_path: Path, workbook_path: Path, mid_path: Path, municipality_path: Path,
          output_path: Path) -> pd.DataFrame:
    """Read the inputs, build the table and write it with a provenance header."""
    mid_file = mid_path / MID_HOUSEHOLD_FILE
    for path in (census_path, workbook_path, mid_file, municipality_path):
        if not path.is_file():
            raise FileNotFoundError(f"missing input {path.name}: pass its location with the "
                                    f"matching option of {Path(__file__).name}")
    households = census_households(census_path)
    survey_mean, mid_households = survey_cars_per_household(mid_file)
    state_private = state_private_cars(workbook_path)
    private = district_private_cars(municipality_path, census_municipality_counts(census_path))
    table = private_cars_per_household(private, households, state_private, survey_mean)
    LOG.info("ASSUMPTION: one conversion factor %.6f for every district", table.conversion_factor[0])
    LOG.info("\n%s", table.to_string(index=False))

    header = {
        "sources": {
            "private_cars_district": "KBA FZ 27.17 private cars per municipality, "
                                     f"{KBA_REFERENCE_DATE} (kba_gemeinde_private_bev.csv, committed)",
            "private_cars_state": f"KBA FZ 27.5 sheet {KBA_SHEET}, {KBA_STATE_NAME}, private holders, "
                                  f"total, {KBA_REFERENCE_DATE} ({workbook_path.name})",
            "households": f"Census 2022 table 5000H-2001, published municipality total, "
                          f"{CENSUS_REFERENCE_DATE} ({census_path.name})",
            "survey_mean": f"MiD 2023 B1 {MID_HOUSEHOLD_FILE}, H_ANZAUTO 0-3 weighted with H_HOCH, "
                           f"Lower Saxony, code 99 dropped",
        },
        "sha256": {census_path.name: _sha256(census_path), workbook_path.name: _sha256(workbook_path),
                   MID_HOUSEHOLD_FILE: _sha256(mid_file)},
        "mid_households": mid_households,
        "mid_weighted_mean_cars_per_household": round(survey_mean, RATIO_DECIMALS),
        "assumption": "ASSUMPTION: conversion_factor is one state-wide ratio applied to every district",
    }
    out = table.assign(private_cars=table.private_cars.astype(np.int64),
                       households=table.households.astype(np.int64))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("# " + json.dumps(header) + "\n")
        out.to_csv(stream, index=False, lineterminator="\n", float_format=f"%.{RATIO_DECIMALS}f")
    LOG.info("wrote %s (%d rows)", output_path.name, len(out))
    return table


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--census-path", type=Path, default=DEFAULT_CENSUS,
                        help="census 2022 flat table 5000H-2001 (CSV)")
    parser.add_argument("--kba-workbook", type=Path, default=DEFAULT_KBA_WORKBOOK,
                        help="KBA FZ 27 workbook (sheet FZ 27.5)")
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="MiD B1 CSV directory")
    parser.add_argument("--municipality-table", type=Path, default=DEFAULT_MUNICIPALITY_TABLE,
                        help="committed private cars per municipality (kba_gemeinde_private_bev.csv)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="output CSV")
    args = parser.parse_args()
    build(args.census_path, args.kba_workbook, args.mid_path, args.municipality_table, args.output)
