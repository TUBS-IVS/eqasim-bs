"""Measure the five fixed criteria G1 to G5 for one 100 m cell file.

    python gate_metrics.py --published PUBLISHED --v8 V8_CELLS --v10 V10_CELLS --candidate CELLS --raw RAW --out JSON

h_k are the six household sizes of the candidate, obs_k the published sizes with a blank class as 0, k = 1..6
(six and more counts as six persons).

G1  cells with published residents > 0 in which sum_k k*h_k exceeds the published residents by more than 4.
G2  sum of |h_k - obs_k| over all classes of the cells with published households > 0.
G3  per class, mean of (h_k - obs_k)^2 over the cells with published households > 0 in which v10 differs from v8 by at
    least 0.5 households (half the sum of the absolute differences of the six sizes).
G4  share of the variance of the published mean age explained inside 1 km squares by the shares of sizes 2..6
    (five folds by square), computed as in within_square.py.
G5  persons short (sum over all cells of max(0, sum_k k*h_k - residents in private households)) of the candidate
    divided by the same for v8. Residents and residents outside private households are those of the candidate.

G1 to G4 use the cells of the published values; G5 and the moved households use all cells of the cell files.
"""
import os
import sys
from pathlib import Path

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_variable] = "1"
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

SNAPSHOT = Path(__file__).resolve().parent / "original"
_PATHS = [str(SNAPSHOT), str(SNAPSHOT / "tools")]
sys.path[:0] = _PATHS
os.environ["PYTHONPATH"] = os.pathsep.join(_PATHS)

import argparse
import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from cleancensus import ab90, households as h, parallel
from cleancensus.ab90_grid import OUTSIDE, private_residents

SIZES = list(h._CATEGORIES[:6])
CELL_COLUMNS = [h._CELL, h._POP, OUTSIDE, *SIZES]
EXCESS_PERSONS = 4          # G1: more persons than this above the published residents
MOVED_HOUSEHOLDS = 0.5      # G3: cell set in which v10 moved at least this many households
TOLERANCE_PERSONS = 1.41    # reported for information next to G5
SEED = 20261230             # folds of G4, the seed of within_square.py


def worker_module() -> str:
    import cleancensus.ab90

    return cleancensus.ab90.__file__


def verify_snapshot() -> None:
    with ProcessPoolExecutor(max_workers=1, mp_context=parallel.mp_context()) as pool:
        in_worker = pool.submit(worker_module).result()
    for label, path in (("parent", ab90.__file__), ("worker", in_worker)):
        print(f"{label} imports {path}", flush=True)
        if not Path(path).resolve().is_relative_to(SNAPSHOT):
            raise RuntimeError(f"{label} imports cleancensus from outside {SNAPSHOT}")


def read_cells(path: Path) -> pd.DataFrame:
    cells = pd.read_parquet(path, columns=CELL_COLUMNS).set_index(h._CELL, verify_integrity=True)
    if not np.isfinite(cells[[h._POP, *SIZES]].to_numpy(float)).all():
        raise ValueError(f"{path}: residents and household sizes must be finite")
    return cells


def join(cells: pd.DataFrame, ids: pd.Index, path: Path) -> pd.DataFrame:
    missing = ids.difference(cells.index)
    if len(missing):
        raise ValueError(f"{path}: {len(missing)} of {len(ids)} cell ids are missing, for example {missing[0]}")
    return cells.loc[ids]


def moved(a: pd.DataFrame, b: pd.DataFrame) -> np.ndarray:
    return np.abs(a[SIZES].to_numpy(float) - b[SIZES].to_numpy(float)).sum(axis=1) / 2


def explained_share(sizes: np.ndarray, ref: pd.DataFrame) -> tuple[float, int]:
    """G4, the line "published mean age", "all cells" of within_square.py."""
    square = pd.factorize(ref.ZENSUS1km)[0]
    n = square.max() + 1
    # The fold draw is the first call on the generator, as in within_square.py.
    fold = np.random.default_rng(SEED).integers(0, 5, n)[square]
    population = ref.v8_p.to_numpy(float)

    def centre(x, w):
        sw = np.bincount(square, w, n)
        if x.ndim == 1:
            return x - (np.bincount(square, w * x, n) / np.where(sw > 0, sw, 1))[square]
        return np.column_stack([centre(x[:, j], w) for j in range(x.shape[1])])

    base = ref.m1_mask.to_numpy(bool) & ref.v8_rawh.gt(0).to_numpy()
    y = ref.observed_mean_age.to_numpy(float)
    w = np.where(base, population, 0.0)
    yc = centre(np.nan_to_num(y), w)
    households = sizes.sum(1)
    share = sizes[:, 1:] / np.where(households > 0, households, 1)[:, None]
    X = centre(np.nan_to_num(share), w)
    error = np.zeros(len(ref))
    for f in range(5):
        train, test = base & (fold != f), base & (fold == f)
        k = np.sqrt(w[train])
        beta = np.linalg.lstsq(X[train] * k[:, None], yc[train] * k, rcond=None)[0]
        error[test] = yc[test] - X[test] @ beta
    total = np.where(base, w * yc ** 2, 0).sum()
    return float(1 - np.where(base, w * error ** 2, 0).sum() / total), int(base.sum())


def measure(published: Path, v8_path: Path, v10_path: Path, candidate_path: Path) -> dict:
    ref = pd.read_parquet(published)
    if not ref.index.is_unique:
        raise ValueError(f"{published}: cell ids are not unique")
    v8, v10, candidate = (read_cells(p) for p in (v8_path, v10_path, candidate_path))
    ids = candidate.index
    v8_all, v10_all = join(v8, ids, v8_path), join(v10, ids, v10_path)
    cand_ref = join(candidate, ref.index, candidate_path)

    sizes = cand_ref[SIZES].to_numpy(float)
    observed = ref[[f"observed_size_{k}" for k in range(1, 7)]].to_numpy(float)
    blank = np.isnan(observed)
    obs0 = np.where(blank, 0.0, observed)

    residents = ref.v8_rawp.to_numpy(float)
    has_residents = residents > 0
    g1 = int((sizes[has_residents] @ h._k - residents[has_residents] > EXCESS_PERSONS).sum())

    has_households = ref.v8_rawh.gt(0).to_numpy()
    distance = np.abs(sizes - obs0)[has_households]
    g2_blank = float(distance[blank[has_households]].sum())
    g2_published = float(distance[~blank[has_households]].sum())

    g3_cells = has_households & (moved(join(v10, ref.index, v10_path), join(v8, ref.index, v8_path)) >= MOVED_HOUSEHOLDS)
    g3 = ((sizes - obs0)[g3_cells] ** 2).mean(axis=0)

    g4, g4_cells = explained_share(sizes, ref)

    private = private_residents(candidate[h._POP].to_numpy(float), candidate[OUTSIDE].to_numpy(float))
    short_candidate, short_v8 = (np.maximum(0.0, cells[SIZES].to_numpy(float) @ h._k - private)
                                 for cells in (candidate, v8_all))
    above_candidate, above_v8 = (np.maximum(0.0, s - TOLERANCE_PERSONS).sum() for s in (short_candidate, short_v8))

    return {
        "cells": len(candidate),
        "published_cells": len(ref),
        "g1": g1,
        "g2": g2_published + g2_blank,
        "g2_published": g2_published,
        "g2_blank": g2_blank,
        "g3": [float(v) for v in g3],
        "g3_cells": int(g3_cells.sum()),
        "g4": g4,
        "g4_cells": g4_cells,
        "g5": float(short_candidate.sum() / short_v8.sum()),
        "g5_above_tolerance": float(above_candidate / above_v8),
        "shortfall_persons": float(short_candidate.sum()),
        "shortfall_persons_v8": float(short_v8.sum()),
        "moved_households_vs_v8": float(moved(candidate, v8_all).sum()),
        "v10_moved_households_vs_v8": float(moved(v10_all, v8_all).sum()),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--published", type=Path, required=True, help="published_values.parquet")
    ap.add_argument("--v8", type=Path, required=True, help="100 m cell file before the household step")
    ap.add_argument("--v10", type=Path, required=True, help="100 m cell file after the unchanged household step")
    ap.add_argument("--candidate", type=Path, required=True, help="100 m cell file to measure")
    ap.add_argument("--raw", type=Path, required=True, help="Destatis archives; accepted for later use, not read")
    ap.add_argument("--out", type=Path, required=True, help="JSON file for the result")
    args = ap.parse_args()
    verify_snapshot()
    result = measure(args.published, args.v8, args.v10, args.candidate)
    result["candidate"] = str(args.candidate)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"candidate {args.candidate}")
    for key, value in result.items():
        if key != "candidate":
            text = " ".join(f"{v:.4f}" for v in value) if key == "g3" else (
                f"{value:.4f}" if isinstance(value, float) else str(value))
            print(f"  {key:28s} {text}")


if __name__ == "__main__":
    main()
