#!/bin/bash
# Does the switched configuration read the new production files? Fresh checkout of the local branch, input check of the
# repository, and the exact 100 m targets through configs/base_bs.yml without any path override. Solves nothing.
R=$HOME/runs/popsim_cells_2022_20261231; O=$HOME/runs/popsim_cells_v10_20261230; P=$HOME/miniforge3/envs/eqasim/bin/python; X=$R/switch_check
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
export PYTHONUTF8=1 PATH=$PATH:$HOME/.local/bin OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=8 EQASIM_MEM_BUDGET=20G
rm -f "$R/switch_check.exit"
"$P" "$R/isolated_run.py" setup "$X" --bs feature/i864-cleancensus-2022 --bs-bundle "$R/switch.bundle" --java 344cbc8f08328f2585be4a45002bc5357b3bfc28 > "$R/setup_switch.log" 2>&1 || { echo "setup failed" > "$R/switch_check.exit"; exit 1; }
cd "$X/eqasim-bs" || exit 1
echo "commit $(git rev-parse HEAD) dirty: $(git status --porcelain | wc -l)"; grep -n "cells_1" configs/base_bs.yml
"$P" scripts/verify_braunschweig_inputs.py > "$R/switch_inputs.log" 2>&1; echo "input check exit $?"
mkdir -p "$X/cache"; cp -a "$O"/v10_on/cache/{pipeline.json,braunschweig.data.*,braunschweig.popsim.completed_donor*,data.spatial.*,eqasim_common.*} "$X/cache/"
"$P" - "$O/source_v10_on.yml" "$X" <<'PY'
import sys, yaml
src, x = sys.argv[1:]
c = yaml.safe_load(open(src)); k = "braunschweig.population.popsim."
for key in ("cells_100m_path", "cells_1km_path"):
    c["config"].pop(k + key, None)
c["working_directory"] = x + "/cache"; c["run"] = ["braunschweig.popsim.stage"]
c["config"].update({"analysis_working_directory": x + "/cache", "output_path": x + "/output", k + "work_dir": x + "/popsim_work"})
assert not [key for key in c["config"] if "cells_1" in key]
yaml.safe_dump(c, open(x + "/run_targets.yml", "w"))
PY
rm -f "$R/exact_targets_switch.parquet"
PYTHONPATH=. "$P" -B "$O/export_exact_targets.py" "$X/run_targets.yml" "$R/exact_targets_switch.parquet" > "$R/switch_export.log" 2>&1; echo "export exit $?"
"$P" -B -I "$R/compare_targets.py" "$R/exact_targets_national.parquet" "$R/exact_targets_switch.parquet"
sha256sum "$R/exact_targets_national.parquet" "$R/exact_targets_switch.parquet"
echo done > "$R/switch_check.exit"
