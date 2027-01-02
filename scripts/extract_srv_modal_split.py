# scripts/extract_srv_modal_split.py
"""Extract the committed SrV 2023 modal split over all trips of the residents (eqasim-bs#23, ADR-0317).

Reads the LOCAL-ONLY SrV 2023 "Braunschweig und RGB" scientific-use files (trips, persons, households) and writes ONE
aggregate, ``srv2023_modal_split.csv``. Definitions, uncertainty and the disclosure rule:
``braunschweig.calibration.srv_modal_split``.

Usage (eqasim env, from a worktree; point --raw at the main checkout's raw directory):
    python scripts/extract_srv_modal_split.py \
        --raw C:/Users/bienzeisler/Documents/GitHub/eqasim-bs/eqasim-data/data/braunschweig/srv/srv2023_raw \
        --out-dir eqasim-data/data/braunschweig/srv
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_modal_split as M  # noqa: E402
from braunschweig.calibration import srv_weight_options as weights  # noqa: E402
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE  # noqa: E402
from braunschweig.calibration.srv_mode_by_distance_band import DEFAULT_DETOUR_FACTOR  # noqa: E402
from braunschweig.calibration.srv_participation_universe import MIN_DISCLOSURE_HOUSEHOLDS  # noqa: E402

OUT_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
RAW_DEFAULT = OUT_DEFAULT / "srv2023_raw"
CSV_READ_KWARGS = dict(sep=";", decimal=",", encoding="cp1252", low_memory=False)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("extract_srv_modal_split")


def _header(log: dict, detour_factor: float) -> list[str]:
    return [
        f"# {M.TABLE_FILE_NAME} -- generated {dt.date.today().isoformat()} by scripts/extract_srv_modal_split.py "
        "(eqasim-bs#23, ADR-0317)",
        "# Source: SrV 2023 Braunschweig + RGB SciUse trips, persons and households (local only). Observed data.",
        f"# Scope: residents of all ages of the {log['n_municipalities']} surveyed municipalities in {log['n_kreise']} Kreise, "
        "average weekday (Tue-Thu).",
        "#   Wolfsburg is NOT surveyed and has no row. A kreis row covers the surveyed municipalities of that Kreis only.",
        "# Unit: trip, weight GEWICHT_W_ZENSUS; mode E_HVM_5 (main mode by the survey's hierarchy). All trips count, also",
        "#   trips without a valid GIS length, business trips, walks for recreation and trips that leave the region.",
        "# n_trips, n_persons, n_households: unweighted, with at least one trip of known main mode in the cell.",
        "# se / ci95: household as sampling unit within the study area ST_CODE (ASSUMPTION: the strata of the sample),",
        "#   linearised ratio, Korn-Graubard interval. Weights taken as fixed.",
        f"# distance_band: straight-line km = GIS length / {detour_factor}; no_valid_length = trips without GIS_LAENGE_GUELTIG.",
        "#   No trip of 100 km routed length or more is valid, so the top band ends there.",
        "# variant: the region under one changed definition:",
        *[f"#   {name}: {text}" for name, text in M.VARIANTS.items()],
        "# car_combined = car + car_passenger (not a sixth mode).",
        f"# Disclosure: no value rests on 1 to {MIN_DISCLOSURE_HOUSEHOLDS - 1} households. Therefore trips of unknown purpose "
        "have no row, the top band",
        "#   starts at 20 km, and bands from 10 km on have walk_bicycle = walk + bicycle instead of the two.",
        "# Counts: " + ", ".join(f"{key}={value:.6f}" if isinstance(value, float) else f"{key}={value}"
                                  for key, value in log.items()),
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", default=str(RAW_DEFAULT), help="directory with the SrV 2023 CSV files (local only)")
    parser.add_argument("--out-dir", default=str(OUT_DEFAULT), help="directory of the committed aggregate")
    parser.add_argument("--detour-factor", type=float, default=DEFAULT_DETOUR_FACTOR)
    weights.add_arguments(parser)
    args = parser.parse_args(argv)
    raw, out_dir = Path(args.raw), Path(args.out_dir)
    if args.plain_weight and out_dir.resolve() == OUT_DEFAULT.resolve():
        parser.error("--plain-weight must not overwrite the committed table; pass another --out-dir "
                     "(the committed table has the plain weight as the variant plain_weight)")
    trips = pd.read_csv(raw / "SrV2023_Wege.csv", usecols=M.TRIP_COLUMNS, **CSV_READ_KWARGS)
    persons = pd.read_csv(raw / "SrV2023_Personen.csv", usecols=M.PERSON_COLUMNS, **CSV_READ_KWARGS)
    households = pd.read_csv(raw / "SrV2023_Haushalte.csv", usecols=M.HOUSEHOLD_COLUMNS, **CSV_READ_KWARGS)
    trips["plain_weight"] = trips["GEWICHT_W_ZENSUS"]
    trips = weights.reweight(trips, raw, args, "GEWICHT_W_ZENSUS")
    table, log = M.build_table(trips, persons, households, ZGB_KREISE, detour_factor=args.detour_factor)
    for key, value in log.items():
        logger.info("%s = %s", key, value)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / M.TABLE_FILE_NAME
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(_header(log, args.detour_factor)
                               + weights.provenance(args, "All estimates except the variant plain_weight")) + "\n")
        table.to_csv(handle, index=False, float_format="%.6f", lineterminator="\n")
    M.load_table(out_dir)
    logger.info("wrote %s (%d rows)", path, len(table))
    return 0


if __name__ == "__main__":
    sys.exit(main())
