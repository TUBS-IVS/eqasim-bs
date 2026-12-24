"""Write the exact (unrounded) 100 m targets of one arm; stops the stage before any PopulationSim batch.

    python export_exact_targets.py RUN.yml OUT.parquet     (from the arm's eqasim-bs checkout)
RUN.yml is a copy of the arm's overlay with its own working_directory and popsim work_dir, so that nothing of
the arm is written. The stage builds its cells frame as in the arm; it is saved right after the last target
columns are added, then the run is ended on purpose. Aggregated census targets only, no survey records.
"""
import runpy
import sys

from braunschweig.popsim import stage

run_yml, out = sys.argv[1:]
original = stage._inject_ownership_grid_columns


def export(*args, **kwargs):
    cells = original(*args, **kwargs)
    keep = [c for c in cells.columns if c in ("ZENSUS100m", "ZENSUS1km") or "_AGE_" in c or "Tenure" in c
            or c.startswith(("building_type_", "EMPLOYED_")) or "Groesse_des_privaten_Haushalts" in c]
    cells[keep].to_parquet(out, index=False)
    print("exact targets written:", len(cells), "cells,", len(keep), "columns", flush=True)
    raise SystemExit(0)


stage._inject_ownership_grid_columns = export
sys.argv = ["scripts/run_synpp.py", "configs/base_bs.yml", run_yml]
runpy.run_path("scripts/run_synpp.py", run_name="__main__")
