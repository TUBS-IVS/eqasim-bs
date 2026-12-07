"""Build the census school-degree table and the SrV school-weight factors (issue #709, shift days).

Writes two small tables into ``--out-dir``:

    zensus2022_school_degree_by_kreis_age.csv   census 2022 counts and share with a university
                                                entrance qualification among the persons with a
                                                completed school degree, per district and age band
    srv2023_school_weight_factors.csv           raking factors of the SrV person weight per
                                                district, age band, sex and school class

The committed copies live in ``eqasim-data/data/braunschweig/popsim/`` and
``eqasim-data/data/braunschweig/srv/``. All definitions live in
``braunschweig.calibration.srv_school_weight``; this script owns the I/O, the comment headers and
the printed per-district summary (share ``with`` before and after the correction, factor range).

Usage (eqasim env; point --raw at the local SrV raw folder and --census at the local JSON of
census table 2000S-2038 over ALTGR2 x GEOLK4):
    python scripts/build_srv_school_weight.py --raw <srv2023_raw dir> \
        --census <2000S-2038_ALTGR2_GEOLK4.json> --out-dir <dir>

Provenance: each header names the sha256 of every input file (raw bytes) and of this script and
the module (text digest with LF line endings, as git stores them), so a table names the exact code
and data it came from without naming a commit that cannot exist before the table is committed.

The factor table header also states how three shares of the persons the district work control
counts (aged 14 and over, at home or mobile, readable employment status; the universe of
``srv_participation_universe.build_work_by_employment_aggregate``) move from the plain to the
corrected weight: the employed share, the share with a work-purpose trip (``E_ZWECK_9`` 1 or 2) and
the work-trip share among the employed. The trips file ``SrV2023_Wege.csv`` is read for this only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_participation_universe as U  # noqa: E402
from braunschweig.calibration import srv_school_weight as S  # noqa: E402
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE  # noqa: E402
from braunschweig.popsim import kreis_attribute_control as KAC  # noqa: E402
from braunschweig.synpp_tokens import file_sha256, text_file_sha256  # noqa: E402

SCRIPT_PATH = Path(__file__).resolve()
MODULE_PATH = Path(S.__file__).resolve()

CENSUS_TABLE = "zensus2022_school_degree_by_kreis_age.csv"
FACTOR_TABLE = "srv2023_school_weight_factors.csv"
TRIPS_FILE = "SrV2023_Wege.csv"

ASSUMPTIONS = (
    "ASSUMPTION 1: SrV V_SCHULAB code 3, the MiD class bildung1 == 4 and the census class "
    "Fachhochschul- or Hochschulreife (ABSCH-FHRABI) mean the same degree. "
    "ASSUMPTION 2: the school-degree bias among the workers of an age band equals that of the "
    "whole band (the factor is fitted on all persons of the band and applied to the workers).")


def _write(path: Path, header: list, table: pd.DataFrame) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for line in header:
            handle.write("# %s\n" % line)
        table.to_csv(handle, index=False, lineterminator="\n")


def _share_with(persons: pd.DataFrame, weight: pd.Series) -> pd.Series:
    """Weighted share of class with among the persons of class with or without, ages 20-69, per district."""
    bands = S.age_band(persons["age"])
    mask = bands.notna() & persons["school_class"].isin([S.SCHOOL_WITH, S.SCHOOL_WITHOUT])
    frame = pd.DataFrame({"kreis": persons["kreis"], "with": persons["school_class"].eq(S.SCHOOL_WITH),
                          "weight": weight})[mask]
    totals = frame.groupby("kreis")["weight"].sum()
    return frame[frame["with"]].groupby("kreis")["weight"].sum().reindex(totals.index, fill_value=0.0) / totals


def work_control_shares(persons: pd.DataFrame, corrected: pd.Series, households: pd.DataFrame,
                        legs: pd.DataFrame) -> pd.DataFrame:
    """Employed share, work-trip share and work-trip share among the employed, plain and corrected weight.

    Parameters
    ----------
    persons:
        :func:`srv_school_weight.read_srv_persons` result (plain weight, raw universe columns).
    corrected:
        Corrected weight aligned with ``persons``.
    households, legs:
        SrV households (``HHNR, AGS``) and trips (``HHNR, PNR, E_ZWECK_9``).

    Returns
    -------
    pd.DataFrame
        Index ``employed_share``, ``work_trip_share``, ``work_trip_share_among_employed``; columns
        ``plain``, ``corrected``; ``.attrs["n_persons"]`` is the raw size of the universe (the persons
        the district work control counts: aged ``WORK_BY_EMPLOYMENT_MIN_AGE_YEARS`` and over, readable
        employment status).
    """
    universe, _ = U.prepare_universe_persons(persons[U.PERSON_COLUMNS], households)
    adults = universe[(universe["age"] >= KAC.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS) & universe["employed"].notna()]
    work_pids, _ = U.persons_with_purpose(legs[U.LEG_COLUMNS], U.WORK_E_ZWECK_9)
    pid = persons["HHNR"].astype(str) + "_" + persons["PNR"].astype(str)
    weights = pd.DataFrame({"plain": persons["weight_plain"].to_numpy(), "corrected": corrected.to_numpy()},
                           index=pid.to_numpy())
    frame = weights.reindex(adults["pid"].to_numpy())
    if frame.isna().any().any():
        raise ValueError("%d persons of the work-control universe have no plain or corrected weight"
                         % int(frame.isna().any(axis=1).sum()))
    employed = adults["employed"].astype(bool).to_numpy()
    work = adults["pid"].isin(work_pids).to_numpy()
    rows = {}
    for column in ("plain", "corrected"):
        w = frame[column].to_numpy(float)
        rows[column] = {"employed_share": w[employed].sum() / w.sum(),
                        "work_trip_share": w[work].sum() / w.sum(),
                        "work_trip_share_among_employed": w[employed & work].sum() / w[employed].sum()}
    table = pd.DataFrame(rows)
    table.attrs["n_persons"] = int(len(adults))
    return table


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw", type=Path, required=True, help="folder of the SrV 2023 raw files")
    parser.add_argument("--census", type=Path, required=True,
                        help="JSON of census table 2000S-2038 over ALTGR2 x GEOLK4")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--build-date", type=dt.date.fromisoformat, default=None,
                        help="date written into the 'Built' header line (YYYY-MM-DD; default today); only the "
                             "regression test of the date-independent downstream digests sets it")
    args = parser.parse_args(argv)
    build_date = args.build_date or dt.date.today()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not args.census.is_file():
        raise FileNotFoundError("census file %s is missing; fetch table 2000S-2038 first" % args.census)
    # The census database delivers UTF-8; some category codes carry a section sign, so decode explicitly.
    with open(args.census, encoding="utf-8") as handle:
        document = json.load(handle)
    census = S.census_school_shares(document, ZGB_KREISE)
    persons = S.read_srv_persons(args.raw)
    factors = S.rake_school_weight(persons, census)
    corrected = S.apply_school_weight(persons, factors)
    built_line = ("Built %s by scripts/build_srv_school_weight.py (text sha256 %s) with "
                  "braunschweig/calibration/srv_school_weight.py (text sha256 %s)"
                  % (build_date.isoformat(), text_file_sha256(SCRIPT_PATH), text_file_sha256(MODULE_PATH)))
    srv_digests = ", ".join("%s sha256 %s" % (name, file_sha256(args.raw / name))
                            for name in (S.PERSONS_FILE, S.HOUSEHOLDS_FILE))
    households = pd.read_csv(args.raw / S.HOUSEHOLDS_FILE, usecols=U.HOUSEHOLD_COLUMNS, **S.CSV_READ_KWARGS)
    legs = pd.read_csv(args.raw / TRIPS_FILE, usecols=U.LEG_COLUMNS, **S.CSV_READ_KWARGS)
    shares = work_control_shares(persons, corrected, households, legs)
    shares_line = (
        "Effect on the persons the district work control counts (%d persons aged %d and over, at home or mobile, "
        "readable employment status; trips from %s sha256 %s), plain -> corrected weight: %s"
        % (shares.attrs["n_persons"], KAC.WORK_BY_EMPLOYMENT_MIN_AGE_YEARS, TRIPS_FILE,
           file_sha256(args.raw / TRIPS_FILE),
           "; ".join("%s %.4f -> %.4f" % (name, row["plain"], row["corrected"]) for name, row in shares.iterrows())))
    args.out_dir.mkdir(parents=True, exist_ok=True)

    census_header = [
        "Zensus 2022 table 2000S-2038 (Personen ab 15 Jahren: Alter - Hoechster Schulabschluss), file "
        "%s (sha256 %s), census database of the Statistische Aemter des Bundes und der Laender, "
        "dl-de/by-2-0" % (args.census.name, file_sha256(args.census)),
        "n_with = BILSA4 ABSCH-FHRABI (Fachhochschul- or Hochschulreife); n_completed = BILSA3 ABSCH-ALLG "
        "(completed general school degree: Haupt-/Volksschule, Realschule, POS, Fachhochschul- or "
        "Hochschulreife); pupils and persons without a degree are in neither count",
        "A share over several age bands is sum(n_with) / sum(n_completed), never a mean of shares",
        built_line,
    ]
    _write(args.out_dir / CENSUS_TABLE, census_header, census)

    attrs = factors.attrs
    factor_header = [
        "Raking factors of the SrV 2023 person weight GEWICHT_P_ZENSUS for the school degree; corrected "
        "weight = GEWICHT_P_ZENSUS x factor (braunschweig.calibration.srv_school_weight)",
        "Sources: SrV 2023 Braunschweig + RGB scientific-use files SrV2023_Personen.csv and "
        "SrV2023_Haushalte.csv (local only; %s); census shares from %s" % (srv_digests, CENSUS_TABLE),
        "Per district and age band 20-69: weighted totals by sex kept, weighted share with among with + "
        "without set to the census share; class other (V_SCHULAB 4, -9, -10) and ages outside 20-69 keep "
        "factor 1 and have no row",
        ASSUMPTIONS,
        "Persons: %d read, %d dropped for a negative weight, %d eligible, %d outside the age bands, %d of "
        "class other, %d with a missing or zero weight"
        % (persons.attrs["n_persons_total"], persons.attrs["n_negative_weight"], attrs["n_eligible"],
           attrs["n_outside_bands"], attrs["n_other_class"], attrs["n_missing_or_zero_weight"]),
        shares_line,
        built_line,
    ]
    _write(args.out_dir / FACTOR_TABLE, factor_header, factors)

    pooled = census.groupby("kreis")[["n_with", "n_completed"]].sum()
    summary = pd.DataFrame({
        "census_share_with": pooled["n_with"] / pooled["n_completed"],
        "srv_share_with_before": _share_with(persons, persons["weight_plain"]),
        "srv_share_with_after": _share_with(persons, corrected),
        "factor_min": factors.groupby("kreis")["factor"].min(),
        "factor_max": factors.groupby("kreis")["factor"].max(),
    })
    print("Per district, ages 20-69, share with among with + without (census share from summed counts):")
    print(summary.to_string(float_format=lambda v: "%.4f" % v))
    print("All factors: %.4f to %.4f over %d rows" % (factors["factor"].min(), factors["factor"].max(), len(factors)))
    print("Work-control universe (%d persons), plain -> corrected weight:" % shares.attrs["n_persons"])
    print(shares.to_string(float_format=lambda v: "%.4f" % v))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
