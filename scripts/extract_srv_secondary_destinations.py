"""Extract the committed SrV 2023 destination shares of secondary activities (issue #748, Task 9b).

Reads the LOCAL-ONLY SrV 2023 "Braunschweig und RGB" scientific-use microdata (persons, trips,
households; cp1252, semicolon, decimal comma), weights every trip with the school-corrected weight of
``srv_school_weight.harmonise_srv_school_corrected`` (``GEWICHT_W_ZENSUS`` times the person's factor of
``--school-weight-factors``, default the committed ``srv2023_school_weight_factors.csv``) and writes two
aggregate tables:

    --out                                              (default srv2023_secondary_destination_shares.csv)
    srv2023_secondary_district_shares_braunschweig.csv (beside --out)

All definitions -- the purpose mapping, the destination categories, the home area, the pooling of small
cells, the cluster bootstrap -- live in ``braunschweig.calibration.srv_secondary_destinations``; this
script owns the raw I/O, the CLI, the invariant checks and the provenance headers. The data record is
``docs/registry/data/srv2023_secondary_destination_shares.yml``. Log lines and headers name files, never
the local directories.

Usage (eqasim env, from a worktree; point --raw-dir at the local raw directory):
    python scripts/extract_srv_secondary_destinations.py --raw-dir <main checkout>/eqasim-data/data/braunschweig/srv/srv2023_raw \
        --out eqasim-data/data/braunschweig/srv/srv2023_secondary_destination_shares.csv --source-commit <sha>
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_plan_structure as SRV  # noqa: E402
from braunschweig.calibration import srv_school_weight as SCHOOL  # noqa: E402
from braunschweig.calibration import srv_secondary_destinations as D  # noqa: E402

SRV_DIR = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
RAW_DEFAULT = SRV_DIR / "srv2023_raw"
OUT_DEFAULT = SRV_DIR / D.DESTINATION_SHARES_TABLE
FACTORS_DEFAULT = SRV_DIR / "srv2023_school_weight_factors.csv"
CSV_READ_KWARGS = SCHOOL.CSV_READ_KWARGS
PERSONS_FILE, TRIPS_FILE, HOUSEHOLDS_FILE = "SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv"
CODEBOOK_FILE = "SrV2023_Datenkodierung_SciUse.xlsx"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("extract_srv_secondary_destinations")


def _read(path: Path, columns: list) -> pd.DataFrame:
    """Read the named columns; fail early with the file name and the missing column(s)."""
    header = pd.read_csv(path, nrows=0, **CSV_READ_KWARGS)
    missing = [c for c in columns if c not in header.columns]
    if missing:
        raise ValueError("%s: missing required column(s) %s" % (path.name, missing))
    return pd.read_csv(path, usecols=columns, **CSV_READ_KWARGS)


def check_invariants(shares: pd.DataFrame, districts: pd.DataFrame) -> None:
    """Raise on a table the module contract rules out (checked before anything is written)."""
    share_columns = ["share_%s" % c for c in D.DESTINATION_CATEGORIES]
    se_columns = ["share_%s_se" % c for c in D.DESTINATION_CATEGORIES]
    problems = []
    if list(shares[D.GROUP_COLUMN].unique()) != list(D.ACTIVITY_GROUPS):
        problems.append("destination shares: groups %s, expected %s" % (list(shares[D.GROUP_COLUMN].unique()),
                                                                         list(D.ACTIVITY_GROUPS)))
    if not np.allclose(shares[share_columns].sum(axis=1), 1.0, atol=1e-9):
        problems.append("destination shares: a row's shares do not sum to 1")
    if ((shares[share_columns] < 0) | (shares[share_columns] > 1)).any().any():
        problems.append("destination shares: a share outside [0, 1]")
    if not np.isfinite(shares[se_columns].to_numpy()).all():
        problems.append("destination shares: a standard error is not finite")
    if shares.loc[shares["home_area"] == D.ALL_AREAS, "pooled"].any():
        problems.append("destination shares: an all row is marked pooled")
    for _, row in shares[(shares["structural_zero"] != D.NO_STRUCTURAL_ZERO) & ~shares["pooled"]].iterrows():
        category = row["structural_zero"]
        if row["share_%s" % category] != 0 or row["share_%s_se" % category] != 0:
            problems.append("destination shares: the structural zero %s of %s %s is not 0"
                            % (category, row[D.GROUP_COLUMN], row["home_area"]))
    sums = districts.groupby([D.GROUP_COLUMN, "home_district"])["share"].sum()
    if not np.allclose(sums, 1.0, atol=1e-9):
        problems.append("district shares: a (group, home district) does not sum to 1")
    if not np.isfinite(districts["share_se"].to_numpy()).all():
        problems.append("district shares: a standard error is not finite")
    if problems:
        raise ValueError("invariants violated: " + "; ".join(problems))


def _common_header(table_name: str, args, factors_name: str) -> list:
    return [
        "# Source: SrV 2023 Braunschweig + Regionalverband Grossraum Braunschweig scientific-use microdata",
        "#   (local-only, data record srv2023_raw; files %s, %s, %s), generated by" % (PERSONS_FILE, TRIPS_FILE,
                                                                                    HOUSEHOLDS_FILE),
        "#   scripts/extract_srv_secondary_destinations.py on %s." % dt.date.today().isoformat(),
        "# Code state: eqasim-bs %s; definitions in braunschweig/calibration/srv_secondary_destinations.py," % (
            args.source_commit),
        "#   data record docs/registry/data/srv2023_secondary_destination_shares.yml.",
        "# Table: %s" % table_name,
        "# Role: observed CALIBRATION TARGET of the distance weights of the secondary destination scorer (issue",
        "#   #748); the scorer calibration is to run the same module functions on model legs of residents of the",
        "#   SrV sample municipalities. Observed survey aggregates, not a validation of the model.",
        "# Weight: GEWICHT_W_ZENSUS (ADR-0055) x the school-degree factor of the person (ADR-0219 decision 12,",
        "#   factor table %s). Universe: trips of the average weekday (MITTL_WERKTAG == 1 for" % factors_name,
        "#   every trip, checked) whose V_ZWECK is in an activity group; trips without a valid weight or",
        "#   destination municipality are dropped and counted below, never put into a share.",
        "# Purpose mapping (V_ZWECK, labels of the codebook %s as transcribed in" % CODEBOOK_FILE,
        "#   braunschweig/calibration/srv_fine_purpose.py):",
    ] + ["#   %s -> %s" % (", ".join("%d %s" % (code, D.V_ZWECK_LABELS[code]) for code, g in
                                     D.ACTIVITY_GROUP_BY_V_ZWECK.items() if g == group), group)
         for group in D.ACTIVITY_GROUPS] + [
        "#   out of scope: %s" % ", ".join(str(code) for code in D.OUT_OF_SCOPE_V_ZWECK),
        "# Standard errors: cluster bootstrap over households (drawn with replacement within the home Kreis),",
        "#   %d replicates, numpy default_rng seed %d. Cells with fewer than %d unweighted trips carry the"
        % (args.replicates, args.seed, args.min_cell_trips),
        "#   shares and errors of their group's all row and are marked pooled=True. A share of 0 has a",
        "#   standard error of 0 because no replicate can draw a trip nobody reported; it is no evidence",
        "#   that the true share is 0.",
    ]


def _exclusions(diagnostics: dict) -> str:
    return "# Exclusions: " + ", ".join("%s=%s" % (key, value) for key, value in diagnostics.items())


def school_weight_effect(corrected: pd.DataFrame, plain: pd.DataFrame) -> dict:
    """Largest change of a share between the school-corrected and the plain-weight table, in pp.

    Compares the rows that are pooled in neither table (``comparable_rows``), separately for the
    home-Kreis rows and the ``all`` rows; returns the size, the cell and its unweighted trips for each.
    """
    corrected_rows, plain_rows = D.comparable_rows(corrected, plain)
    effect = {}
    for level, rows in (("kreis", corrected_rows["home_area"] != D.ALL_AREAS),
                        ("all", corrected_rows["home_area"] == D.ALL_AREAS)):
        change = pd.DataFrame({c: (corrected_rows.loc[rows, "share_%s" % c] - plain_rows.loc[rows, "share_%s" % c]).abs()
                               for c in D.DESTINATION_CATEGORIES})
        position, category = np.unravel_index(int(np.argmax(change.to_numpy())), change.shape)
        row = corrected_rows.loc[rows].iloc[position]
        effect[level] = dict(change_pp=100.0 * float(change.to_numpy()[position, category]),
                             group=row[D.GROUP_COLUMN], home_area=row["home_area"],
                             category=D.DESTINATION_CATEGORIES[category], n_trips=int(row["n_trips"]))
    return effect


def _school_weight_line(effect: dict) -> str:
    kreis, overall = effect["kreis"], effect["all"]
    return ("# School-weight correction: against GEWICHT_W_ZENSUS alone the largest change of a share is %.2f pp on a "
            "home-Kreis row (%s, %s, %s, %d trips) and %.2f pp on an all row (%s, %s); rows pooled in either table "
            "left out." % (kreis["change_pp"], kreis["group"], kreis["home_area"], kreis["category"], kreis["n_trips"],
                           overall["change_pp"], overall["group"], overall["category"]))


def _destination_header(table: pd.DataFrame, harmonised: dict, effect: dict, args, factors_name: str) -> list:
    lines = _common_header(D.DESTINATION_SHARES_TABLE, args, factors_name) + [
        "# Destination categories (exclusive, in this order, so a row's six shares sum to 1): own_municipality",
        "#   (destination AGS == home AGS); braunschweig 03101000, wolfsburg 03103000, salzgitter 03102000 (when",
        "#   not the home); other_region (another municipality of the eight ZGB Kreise); outside_region (the rest).",
        "# home_area: home Kreis (first five digits of the household AGS) or all; Wolfsburg households are not in",
        "#   the SrV sample, so Wolfsburg is a destination only.",
        "# SrV harmonisation: " + ", ".join("%s=%s" % (k, v) for k, v in harmonised.items()),
        _exclusions(table.attrs["diagnostics"]),
        _school_weight_line(effect),
        "# Columns: activity_group, home_area, n_trips and n_households (unweighted, after the drops), pooled",
        "#   (the row carries the all shares: compare it with nothing, see comparable_rows), structural_zero (the",
        "#   category that is 0 by construction for the home area, a city for its own residents; none elsewhere;",
        "#   every other 0 is a sampling zero), share_<category> (weighted share), share_<category>_se (bootstrap",
        "#   standard error).",
        "# Rows: %d (%d activity groups x home areas)." % (len(table), table[D.GROUP_COLUMN].nunique()),
    ]
    return lines


def _district_header(table: pd.DataFrame, args, factors_name: str) -> list:
    return _common_header(D.DISTRICT_SHARES_TABLE, args, factors_name) + [
        "# Block: residents of Braunschweig (home AGS 03101000) only; home_district = household OBERBEZIRK 1 to 6",
        "#   or all; destination_district = V_ZIEL_OBERBEZIRK 1 to 6 of a destination in Braunschweig, or",
        "#   outside_braunschweig for any other known destination municipality. A trip to Braunschweig whose",
        "#   Oberbezirk is a missing code (-7) is dropped from this block and counted below.",
        _exclusions(table.attrs["diagnostics"]),
        "# Columns: activity_group, home_district, destination_district, n_trips and n_households (unweighted,",
        "#   of the (group, home district) cell), pooled, share (weighted; sums to 1 per group and home",
        "#   district), share_se (bootstrap standard error).",
        "# Rows: %d." % len(table),
    ]


def _write(table: pd.DataFrame, path: Path, header: list) -> None:
    """Write the provenance-headed CSV with LF line endings and lossless floats."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        for line in header:
            handle.write(line + "\n")
        table.to_csv(handle, index=False, lineterminator="\n", float_format="%.10g")
    logger.info("wrote %s (%d rows)", path.name, len(table))


def _log_headline(table: pd.DataFrame) -> None:
    for _, row in table[table["home_area"] == D.ALL_AREAS].iterrows():
        logger.info("headline %s (all, n=%d trips, %d households): %s", row[D.GROUP_COLUMN], row["n_trips"],
                    row["n_households"], ", ".join("%s %.3f (se %.3f)" % (c, row["share_%s" % c], row["share_%s_se" % c])
                                                   for c in D.DESTINATION_CATEGORIES))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw-dir", type=Path, default=RAW_DEFAULT,
                        help="directory of the LOCAL SrV 2023 raw files (%s, %s, %s)"
                             % (PERSONS_FILE, TRIPS_FILE, HOUSEHOLDS_FILE))
    parser.add_argument("--out", type=Path, default=OUT_DEFAULT,
                        help="path of the destination-share table; the district table is written beside it")
    parser.add_argument("--seed", type=int, default=D.DEFAULT_BOOTSTRAP_SEED, help="seed of the bootstrap draws")
    parser.add_argument("--replicates", type=int, default=D.DEFAULT_BOOTSTRAP_REPLICATES,
                        help="number of bootstrap replicates")
    parser.add_argument("--min-cell-trips", type=int, default=D.DEFAULT_MIN_CELL_TRIPS,
                        help="unweighted trips a cell needs for its own shares; fewer -> pooled into all")
    parser.add_argument("--school-weight-factors", type=Path, default=FACTORS_DEFAULT,
                        help="CSV of the school-degree factors of srv_school_weight (default: the committed table)")
    parser.add_argument("--source-commit", default="unknown",
                        help="git commit of the code state, recorded in the provenance header")
    args = parser.parse_args(argv)

    for name in (PERSONS_FILE, TRIPS_FILE, HOUSEHOLDS_FILE):
        if not (args.raw_dir / name).is_file():
            raise FileNotFoundError("SrV raw file %s is missing in --raw-dir (local-only delivery, data record "
                                    "srv2023_raw)" % name)
    if not args.school_weight_factors.is_file():
        raise FileNotFoundError("school-weight factor table %s is missing" % args.school_weight_factors.name)

    person_columns = list(SRV.PERSON_COLUMNS) + [SCHOOL.SCHOOL_DEGREE_COLUMN]
    trip_columns = list(dict.fromkeys(list(SRV.TRIP_COLUMNS) + D.SRV_TRIP_COLUMNS))
    household_columns = list(dict.fromkeys(list(SRV.HOUSEHOLD_COLUMNS) + D.SRV_HOUSEHOLD_COLUMNS))
    raw_persons = _read(args.raw_dir / PERSONS_FILE, person_columns)
    raw_trips = _read(args.raw_dir / TRIPS_FILE, trip_columns)
    households = _read(args.raw_dir / HOUSEHOLDS_FILE, household_columns)
    logger.info("read %d persons, %d trips, %d households", len(raw_persons), len(raw_trips), len(households))

    factors = SCHOOL.read_school_weight_factors(args.school_weight_factors)
    _, weighted_trips = SCHOOL.harmonise_srv_school_corrected(raw_persons, raw_trips[SRV.TRIP_COLUMNS],
                                                              households[SRV.HOUSEHOLD_COLUMNS], factors)
    trips = D.harmonise_srv_trips(raw_trips, households, weighted_trips)
    options = dict(min_cell_trips=args.min_cell_trips, n_replicates=args.replicates, seed=args.seed)
    shares = D.destination_shares(trips, "weight", **options)
    districts = D.braunschweig_district_shares(trips, "weight", **options)
    check_invariants(shares, districts)
    _log_headline(shares)

    # The same table with GEWICHT_W_ZENSUS alone, only to state in the header how far the school-degree
    # correction moves the shares; it is not written.
    _, plain_weighted_trips = SRV.harmonise_srv(raw_persons[SRV.PERSON_COLUMNS], raw_trips[SRV.TRIP_COLUMNS],
                                                households[SRV.HOUSEHOLD_COLUMNS])
    plain = D.destination_shares(D.harmonise_srv_trips(raw_trips, households, plain_weighted_trips), "weight",
                                 **options)
    effect = school_weight_effect(shares, plain)
    logger.info("school-weight effect: %s", effect)

    factors_name = args.school_weight_factors.name
    _write(shares, args.out, _destination_header(shares, trips.attrs["diagnostics"], effect, args, factors_name))
    _write(districts, args.out.parent / D.DISTRICT_SHARES_TABLE, _district_header(districts, args, factors_name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
