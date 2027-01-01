#!/bin/bash
# Exact (unrounded) 100 m targets of one cell file with one code state: targets.sh NAME CHECKOUT CELLS_100M CELLS_1KM
# Stops the stage before any PopulationSim batch (export_exact_targets.py) and writes nothing into a run arm.
R=$HOME/runs/popsim_cells_tol_20261231; P=$HOME/miniforge3/envs/eqasim/bin/python
X=$R/targets_$1; mkdir -p "$X/cache"
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
export PYTHONUTF8=1 PATH=$PATH:$HOME/.local/bin OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=8 EQASIM_MEM_BUDGET=40G
[ -f "$X/cache/pipeline.json" ] || cp -a "$R"/tol_on/cache/{pipeline.json,braunschweig.data.*,braunschweig.popsim.completed_donor*,data.spatial.*,eqasim_common.*} "$X/cache/"
"$P" - "$R/source_tol_on.yml" "$X" "$3" "$4" <<'PY'
import sys, yaml
src, x, fine, coarse = sys.argv[1:]
c = yaml.safe_load(open(src)); k = "braunschweig.population.popsim."
c["working_directory"] = x + "/cache"; c["run"] = ["braunschweig.popsim.stage"]
c["config"].update({"analysis_working_directory": x + "/cache", "output_path": x + "/output", k + "work_dir": x + "/popsim_work",
                    k + "cells_100m_path": fine, k + "cells_1km_path": coarse})
yaml.safe_dump(c, open(x + "/run.yml", "w"))
PY
rm -f "$R/exact_targets_$1.parquet"
cd "$2" && PYTHONPATH=. nice -n 19 "$P" "$R/export_exact_targets.py" "$X/run.yml" "$R/exact_targets_$1.parquet" > "$X/export.log" 2>&1
echo "exit $? $(date -Is) $(ls -la "$R/exact_targets_$1.parquet" 2>&1)" > "$X/export.exit"
