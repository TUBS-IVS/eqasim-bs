#!/bin/bash
# Rehearsal of the evaluation on known data, before any v10 batch is solved: the v8 run against the early v9 file of 2026-12-27.
R=$HOME/runs/popsim_cells_v10_20261230; P=$HOME/miniforge3/envs/eqasim/bin/python
V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on; V9=$HOME/runs/cleancensus_v9_20261227
export PYTHONUTF8=1 OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 PYTHONPATH=.
mkdir -p "$R/v8_on/eqasim-bs/eqasim-data" "$R/rehearsal"
[ -e "$R/v8_on/cache" ] || ln -s "$V8/cache" "$R/v8_on/cache"
[ -e "$R/v8_on/eqasim-bs/eqasim-data/popsim_work_allfeat_opt" ] || ln -s "$V8/batches" "$R/v8_on/eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
for a in v8_on v8_off; do [ -e "$R/exact_targets_$a.parquet" ] || ln -s "$HOME/runs/control_cells_v8_20261226/exact_targets_new_on.parquet" "$R/exact_targets_$a.parquet"; done
cd "$R/v10_on/eqasim-bs" || exit 1
(nice -n 10 "$P" -B "$R/make_off_arm.py" "$R" v8_on v8_off > "$R/rehearsal/off_v8.log" 2>&1; echo "exit $?" >> "$R/rehearsal/off_v8.log") &
nice -n 10 "$P" -B "$R/compare_cell_files.py" "$R/rehearsal/v8_v9" "$HOME/runs/v8_verified_margins_20261227/targets.parquet" \
  v8 "$V8/cache" "$R/exact_targets_v8_on.parquet" v9early "$V9/paired/cache" "$V9/candidate/zensus2022_grid_100m_de_v9_midctrl_dn.parquet" > "$R/rehearsal/compare.log" 2>&1
echo "exit $?" >> "$R/rehearsal/compare.log"; wait
cat "$R/rehearsal/off_v8.log" "$R/rehearsal/compare.log"
