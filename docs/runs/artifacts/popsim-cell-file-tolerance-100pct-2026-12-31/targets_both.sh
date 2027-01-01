#!/bin/bash
# Exact 100 m targets of the regional cut of v10 (proof that a regional file gives the stage the same targets as the national
# file of the run of 2026-12-30) and of the candidate, side by side, lowest priority. End: targets_both.exit.
R=$HOME/runs/popsim_cells_tol_20261231; O=$HOME/runs/popsim_cells_v10_20261230; K=$O/cells/zensus2022_grid_1km_de_v10_denoised.parquet
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
rm -f "$R/targets_both.exit"
bash "$R/targets.sh" v10_region "$R/tol_on/eqasim-bs" "$R/cells/region_100m_v10.parquet" "$K" &
bash "$R/targets.sh" tol_on "$R/tol_on/eqasim-bs" "$R/cells/region_100m_tol.parquet" "$K" &
wait
echo "done $(date -Is)" > "$R/targets_both.exit"
