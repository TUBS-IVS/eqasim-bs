"""Compare two SrV first-departure references cell by cell (issue #709, shift days, task 6).

Reads two ``srv2023_departure_time_reference.csv`` tables (for example the plain one and the one
with the school-corrected weight, ADR-0219 decision 12) and writes one row per (segment, purpose)
cell of position ``first``, the cells the srv_mapped departure-time model maps onto
(ADR-0114): the share of first departures before 06:00 (bins 0 to 23 of 15 minutes), from 06:00 to
08:59 (bins 24 to 35) and from 12:00 on (bins 48 and later) in each table, and the earth mover's
distance between the two de-rounded distributions.

The earth mover's distance is the sum over the 15-minute bins of the absolute difference of the two
cumulative distributions, times the bin width: the mean number of minutes the distribution moves, with
the bin as the unit (a shift inside one bin is not seen). The shares are of ``share_derounded``, the
column the model reads. A cell without legs (``n_unweighted`` 0) keeps its row with empty shares and
distance. The weights of the two tables, not the number of legs, differ: ``n_unweighted`` is the same.

Usage:
    python scripts/compare_srv_departure_time_references.py --plain <plain.csv> --corrected <corrected.csv> \\
        --out <comparison.csv>
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_departure_times as D  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("compare_srv_departure_time_references")

POSITION = "first"
SHARE_COLUMN = "share_derounded"
# Bin ranges [first, last + 1) of the three reported windows (06:00 = bin 24, 09:00 = bin 36, 12:00 = bin 48).
WINDOWS = {"share_before_0600": (0, 24), "share_0600_to_0859": (24, 36), "share_from_1200": (48, D.N_BINS)}
OUTPUT_COLUMNS = (["segment", "purpose", "n_unweighted"]
                  + ["%s_%s" % (window, side) for window in WINDOWS for side in ("plain", "corrected")]
                  + ["emd_minutes"])


def _cells(table: pd.DataFrame) -> dict:
    """``{(segment, purpose): (shares over the 112 bins, n_unweighted)}`` of position first, bins in order."""
    first = table[table["position"] == POSITION].sort_values(["segment", "purpose", "bin_15min"])
    cells = {}
    for key, cell in first.groupby(["segment", "purpose"], sort=True):
        if len(cell) != D.N_BINS or not (cell["bin_15min"].to_numpy() == np.arange(D.N_BINS)).all():
            raise ValueError("cell %s of position %s does not carry the %d bins in order" % (key, POSITION, D.N_BINS))
        cells[key] = (cell[SHARE_COLUMN].to_numpy(dtype=float), int(cell["n_unweighted"].iloc[0]))
    return cells


def compare_first_departures(plain: pd.DataFrame, corrected: pd.DataFrame) -> pd.DataFrame:
    """One row per (segment, purpose) cell of position first: three shares in each table and the distance.

    Raises ``ValueError`` when the two tables do not carry the same cells or a cell has a different
    ``n_unweighted`` (the tables differ in weights only, never in legs).
    """
    plain_cells, corrected_cells = _cells(plain), _cells(corrected)
    if plain_cells.keys() != corrected_cells.keys():
        raise ValueError("the two tables carry different (segment, purpose) cells of position %s" % POSITION)
    rows = []
    for key in sorted(plain_cells):
        (share_plain, n_plain), (share_corrected, n_corrected) = plain_cells[key], corrected_cells[key]
        if n_plain != n_corrected:
            raise ValueError("cell %s: n_unweighted %d (plain) against %d (corrected); the tables must differ in "
                             "weights only" % (key, n_plain, n_corrected))
        row = {"segment": key[0], "purpose": key[1], "n_unweighted": n_plain}
        for window, (low, high) in WINDOWS.items():
            row["%s_plain" % window] = float(share_plain[low:high].sum()) if n_plain else float("nan")
            row["%s_corrected" % window] = float(share_corrected[low:high].sum()) if n_plain else float("nan")
        row["emd_minutes"] = (float(np.abs(np.cumsum(share_plain) - np.cumsum(share_corrected)).sum() * D.BIN_MINUTES)
                              if n_plain else float("nan"))
        rows.append(row)
    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plain", required=True, help="reference built with the plain weight")
    parser.add_argument("--corrected", required=True, help="reference built with the school-corrected weight")
    parser.add_argument("--out", required=True, help="comparison CSV to write")
    args = parser.parse_args(argv)
    for path in (args.plain, args.corrected):
        if not Path(path).is_file():
            raise FileNotFoundError("reference table missing: %s" % path)
    comparison = compare_first_departures(pd.read_csv(args.plain, comment="#"),
                                          pd.read_csv(args.corrected, comment="#"))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    comparison.to_csv(out, index=False, lineterminator="\n", float_format="%.10g")
    logger.info("wrote %s (%d cells)", out, len(comparison))
    return 0


if __name__ == "__main__":
    sys.exit(main())
