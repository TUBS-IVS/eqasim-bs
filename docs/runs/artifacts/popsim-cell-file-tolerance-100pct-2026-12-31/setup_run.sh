#!/bin/bash
# Run directory of the PopulationSim control run for the tolerance variant of the household step (pre-test of 2026-12-31).
# Same commit, configuration, seed and donor pool as run popsim-bs4-v8-2026-12-28 and as the control run of 2026-12-30; only
# the 100 m cell file differs. It holds the 43,660 cells of the region (build_candidate.py); the 1 km file is the one the run
# of 2026-12-30 read (byte-identical to v8). Nothing outside the run folder is changed, apart from two git worktrees that the
# shared checkouts register.
set -e
R=$HOME/runs/popsim_cells_tol_20261231; O=$HOME/runs/popsim_cells_v10_20261230; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; export PATH=$HOME/.local/bin:$PATH
BS=77a95977b048c8a9eeaddbc54f481c37c62af06e; JAVA=344cbc8f08328f2585be4a45002bc5357b3bfc28; K=braunschweig.population.popsim
V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on/cache
A=$R/tol_on
[ -f "$R/cells/region_100m_tol.parquet" ] || { echo "no candidate file"; exit 1; }
[ -f "$O/cells/zensus2022_grid_1km_de_v10_denoised.parquet" ] || { echo "no 1 km file"; exit 1; }
cat > "$R/source_tol_on.yml" <<YML
working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
run:
- braunschweig.synthesis.locations.home_cell
config:
  sampling_rate: 1.0
  random_seed: 1234
  output_path: eqasim-data/output_bs_100pct_allfeat_popsim
  analysis_working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
  output_prefix: braunschweig_100pct_allfeat_popsim_
  matsim_last_iteration: 0
  $K.work_dir: eqasim-data/popsim_work_allfeat_opt
  $K.max_cells: 750
  $K.num_workers: "auto"
  $K.enforce_household_margins: true
  $K.cells_100m_path: $R/cells/region_100m_tol.parquet
  $K.cells_1km_path: $O/cells/zensus2022_grid_1km_de_v10_denoised.parquet
  cache_share_enabled: false
  cache_share_export: false
  cache_share_recompute: []
YML
"$P" "$T" setup "$A" --bs $BS --java $JAVA > "$R/setup_tol_on.log" 2>&1 || { tail -8 "$R/setup_tol_on.log"; exit 1; }
"$P" "$T" overlay "$A" --from "$R/source_tol_on.yml" > "$R/overlay_tol_on.log" 2>&1 || { tail -8 "$R/overlay_tol_on.log"; exit 1; }
(cd "$A/eqasim-bs/environments/populationsim" && uv sync --frozen) > "$R/uv_popsim_tol_on.log" 2>&1 || { tail -8 "$R/uv_popsim_tol_on.log"; exit 1; }
# The stages before PopulationSim do not read the cell files: take them from the v8 run (physical copy, no solved batch).
mkdir -p "$A/cache"
cp -a "$V8"/pipeline.json "$V8"/braunschweig.data.* "$V8"/braunschweig.popsim.completed_donor* "$V8"/data.spatial.* "$V8"/eqasim_common.* "$A/cache/"
echo "commit $(git -C "$A/eqasim-bs" rev-parse HEAD) dirty: $(git -C "$A/eqasim-bs" status --porcelain | wc -l)"
sed '/^##/d' "$A/run.yml"; ls "$A/cache" | cut -c1-90; du -sh "$A" | cut -f1
