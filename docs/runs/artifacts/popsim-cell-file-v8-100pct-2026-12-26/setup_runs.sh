#!/bin/bash
# Four run directories of the control run for the cell file v8 (#864, ADR-0298), one commit: previous and new cell file,
# each without (off) and with (on) the household swap. Nothing outside the run folder is changed (worktrees, links to the inputs).
R=$HOME/runs/control_cells_v8_20261226; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; export PATH=$HOME/.local/bin:$PATH
BS=c0fe8a3b842f28f2e3c6bca8be987c16fda709e2; JAVA=344cbc8f08328f2585be4a45002bc5357b3bfc28; K=braunschweig.population.popsim
C=eqasim-data/data/braunschweig/popsim/cells
for a in prev_off prev_on new_off new_on; do
  [ ${a#*_} = on ] && SWAP=true || SWAP=false
  cat > $R/source_$a.yml <<YML
working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
run:
- braunschweig.popsim.stage
config:
  sampling_rate: 1.0
  output_path: eqasim-data/output_bs_100pct_allfeat_popsim
  analysis_working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
  output_prefix: braunschweig_100pct_allfeat_popsim_
  matsim_last_iteration: 0
  $K.work_dir: eqasim-data/popsim_work_allfeat_opt
  $K.max_cells: 750
  $K.num_workers: "auto"
  $K.household_swap: $SWAP
  cache_share_enabled: false
  cache_share_export: false
  cache_share_recompute: []
YML
  [ ${a%_*} = prev ] && printf '  %s.cells_100m_path: %s/zensus2022_grid_100m_de_v6_denoised.parquet\n  %s.cells_1km_path: %s/zensus2022_grid_1km_de_v6_denoised.parquet\n' $K $C $K $C >> $R/source_$a.yml
  $P $T setup $R/$a --bs $BS --java $JAVA > $R/setup_$a.log 2>&1 || { echo "setup $a: exit $?"; tail -5 $R/setup_$a.log; [ -f $R/$a/run.json ] || exit 1; }
  $P $T overlay $R/$a --from $R/source_$a.yml > $R/overlay_$a.log 2>&1 || { echo "overlay $a failed"; tail -5 $R/overlay_$a.log; exit 1; }
  (cd $R/$a/eqasim-bs/environments/populationsim && uv sync --frozen) > $R/uv_popsim_$a.log 2>&1 || { echo "uv sync $a failed"; tail -5 $R/uv_popsim_$a.log; exit 1; }
  echo "$a $(git -C $R/$a/eqasim-bs rev-parse --short HEAD) dirty: $(git -C $R/$a/eqasim-bs status --porcelain | wc -l)"; sed '/^##/d' $R/$a/run.yml | grep -E 'cells_|swap|working_directory|work_dir|output_path'
done
