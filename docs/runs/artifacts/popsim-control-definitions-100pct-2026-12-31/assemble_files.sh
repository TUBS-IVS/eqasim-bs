#!/bin/bash
# Assemble the 60 batch folders with the production configuration and stop before PopulationSim. usage: assemble_files.sh 2022|2025
set -u
Y=$1; R=$HOME/runs/popsim_control_definitions_20261231; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; export PATH=$HOME/.local/bin:$PATH
JAVA=344cbc8f08328f2585be4a45002bc5357b3bfc28; K=braunschweig.population.popsim; N=files_$Y; A=$R/$N; TAG=8354ed9ae5e3
V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on/cache
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
export PYTHONUTF8=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=8 EQASIM_MEM_BUDGET=24G
renice -n 10 $$ > /dev/null
W=eqasim-data/popsim_work_allfeat_opt; [ "$Y" = 2025 ] && W=eqasim-data/popsim_work_bs_2025_$TAG
{ cat <<YML
working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
run:
- braunschweig.popsim.stage
config:
  sampling_rate: 1.0
  random_seed: 1234
  output_path: eqasim-data/output_bs_100pct_allfeat_popsim
  analysis_working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
  output_prefix: braunschweig_100pct_allfeat_popsim_
  matsim_last_iteration: 0
  $K.work_dir: $W
  $K.max_cells: 750
  $K.num_workers: "auto"
  $K.enforce_household_margins: true
  $K.assemble_batches_only: true
  cache_share_enabled: false
  cache_share_export: false
  cache_share_recompute: []
YML
[ "$Y" = 2025 ] && cat <<YML
  $K.regional_release: bs-2025-$TAG
  $K.cells_100m_path: eqasim-data/data/annual/bs-2025-$TAG/private_100m.parquet
  $K.cells_1km_path: eqasim-data/data/annual/bs-2025-$TAG/families_1km.parquet
  $K.kreis_controls_dir: eqasim-data/data/annual/bs-2025-$TAG/kreis_controls
YML
} > "$R/source_$N.yml"
"$P" "$T" setup "$A" --bs feature/i927-popsim-control-definitions --bs-bundle "$R/switch.bundle" --java $JAVA > "$R/setup_$N.log" 2>&1 || { echo "setup failed"; tail -5 "$R/setup_$N.log"; exit 1; }
if [ "$Y" = 2025 ]; then
  S=$HOME/cc-bs25-$TAG/final/eq-final; D=$A/eqasim-bs/eqasim-data/data/annual/bs-2025-$TAG; mkdir -p "$D/kreis_controls"
  ln -s "$S"/private_100m.parquet "$S"/families_1km.parquet "$D/"; ln -s "$S"/kreis_controls/*.parquet "$D/kreis_controls/"
fi
"$P" "$T" overlay "$A" --from "$R/source_$N.yml" > "$R/overlay_$N.log" 2>&1 || { echo "overlay failed"; tail -5 "$R/overlay_$N.log"; exit 1; }
mkdir -p "$A/cache"; cp -a "$V8"/pipeline.json "$V8"/braunschweig.data.* "$V8"/braunschweig.popsim.completed_donor* "$V8"/data.spatial.* "$V8"/eqasim_common.* "$A/cache/"
"$P" "$T" gate "$A" --write --allow-popsim --allow-environment-mismatch > "$R/gate_$N.log" 2>&1 || { echo "gate failed"; tail -12 "$R/gate_$N.log"; exit 1; }
"$P" "$T" launch "$A" --wait-seconds 900 > "$R/launch_$N.log" 2>&1
pid=$("$P" -c 'import json,sys; print(json.load(open(sys.argv[1]))["launches"][-1]["pid"])' "$A/run.json")
while pgrep -s "$pid" > /dev/null; do sleep 5; done
echo "$N ended $(date +%H:%M:%S), batch folders: $(find "$A/eqasim-bs/$W" -maxdepth 2 -type d -name 'batch_*' | wc -l)"; grep -h "AssembleBatchesOnly" "$A"/logs/run_*.log | tail -1 | cut -c1-250
