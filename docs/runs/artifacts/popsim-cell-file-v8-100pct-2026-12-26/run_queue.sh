#!/bin/bash
# Queue of the control run for the cell file v8 (#864): exact targets of both files, prev_off -> prev_on, new_off -> new_on, evaluation.
# Runs with the lowest priority. Below 8 GB of free memory it stops only its own run and goes on when memory is free again
# (solved batches are kept). Stops at the first other error; progress: queue.log, end: queue.exit.
R=$HOME/runs/control_cells_v8_20261226; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py
W=eqasim-bs/eqasim-data/popsim_work_allfeat_opt; C=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
source $HOME/miniforge3/etc/profile.d/conda.sh; conda activate eqasim
export PYTHONUTF8=1 PATH=$PATH:$HOME/.local/bin OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2
say() { echo "$(date '+%d.%m. %H:%M:%S') $*" >> $R/queue.log; }
stop() { say "STOP: $*"; echo 1 > $R/queue.exit; exit 1; }
free_gb() { awk '/MemAvailable/ {print int($2/1048576)}' /proc/meminfo; }
wait_memory() { local ok=0; while [ $ok -lt 6 ]; do if [ "$(free_gb)" -ge $1 ]; then ok=$((ok+1)); else [ $ok -gt 0 ] || sleep 45; ok=0; fi; sleep 10; done; }
budget() { local b=$(($(free_gb) - 14)); [ $b -gt 52 ] && b=52; echo ${b}G; }
guard() {  # $1 session id: waits until the session has ended; returns 9 if it was stopped for lack of memory
  while pgrep -s $1 > /dev/null; do
    if [ "$(free_gb)" -lt 8 ]; then
      say "only $(free_gb) GB free, session $1 is stopped"; pkill -TERM -s $1; sleep 20; pkill -KILL -s $1; sleep 5; return 9
    fi
    sleep 5
  done
}
upstream() {  # $1 from, $2 to: caches of the stages before PopulationSim, no solved batches
  mkdir -p $R/$2/cache; cp -a $R/$1/cache/pipeline.json $R/$1/cache/braunschweig.data.* $R/$1/cache/braunschweig.popsim.completed_donor* $R/$2/cache/ || stop "copy of the upstream cache from $1 to $2 failed"
}
targets() {  # $1 arm, $2 partner with the same targets
  local X=$R/targets_$1 pid
  $P - $R/source_$1.yml $X <<'PY' || stop "configuration for the targets of $1 failed"
import sys, yaml
c = yaml.safe_load(open(sys.argv[1])); x = sys.argv[2]
c["working_directory"] = x + "/cache"
c["config"].update({"analysis_working_directory": x + "/cache", "output_path": x + "/output", "braunschweig.population.popsim.work_dir": x + "/popsim_work"})
yaml.safe_dump(c, open(x + "/run.yml", "w"))
PY
  for try in 1 2 3 4 5 6; do
    wait_memory 30; say "exact targets $1, attempt $try, $(free_gb) GB free"
    export EQASIM_MEM_BUDGET=$(budget)
    (cd $R/$1/eqasim-bs && export PYTHONPATH=. && exec setsid $P $R/export_exact_targets.py $X/run.yml $R/exact_targets_$1.parquet) > $X/export.log 2>&1 &
    pid=$!; sleep 3; guard $pid; [ $? = 9 ] && continue
    [ -f $R/exact_targets_$1.parquet ] || stop "export of the exact targets of $1 failed, see $X/export.log"
    cp $R/exact_targets_$1.parquet $R/exact_targets_$2.parquet; say "exact targets $1 done"; return
  done
  stop "exact targets of $1: six attempts without enough memory"
}
run() {  # $1 arm
  local pid
  for try in 1 2 3 4 5 6 7 8; do
    wait_memory 34
    $P $T gate $R/$1 --write --allow-popsim > $R/gate_$1.log 2>&1 || stop "$1 gate failed"
    export EQASIM_MEM_BUDGET=$(budget); say "launch $1, attempt $try, $(free_gb) GB free, budget $EQASIM_MEM_BUDGET"
    $P $T launch $R/$1 --wait-seconds 900 > $R/launch_$1.log 2>&1 || stop "$1 launch failed"
    pid=$($P -c 'import json,sys; print(json.load(open(sys.argv[1]))["launches"][-1]["pid"])' $R/$1/run.json)
    guard $pid; [ $? = 9 ] && continue
    $P $T status $R/$1 > $R/status_$1.txt 2>&1
    ls $R/$1/cache/braunschweig.popsim.stage__*.p > /dev/null 2>&1 || stop "$1 has no stage output, see status_$1.txt"
    say "$1 done"; return
  done
  stop "$1: eight attempts without enough memory"
}
rm -f $R/queue.exit; say "queue starts, $(cat /proc/loadavg | cut -d' ' -f1-3)"
(cd $R && sha256sum popsim-cell-file-v8-100pct-2026-12-26.yml evaluate_arms.py small_cells_population.py export_exact_targets.py setup_runs.sh run_queue.sh) | while read -r h f; do say "sha256 $f $h"; done
for a in prev_off new_off; do mkdir -p $R/targets_$a/cache; done
if [ ! -f $R/exact_targets_prev_off.parquet ]; then targets prev_off prev_on; fi
if [ ! -f $R/exact_targets_new_off.parquet ]; then upstream targets_prev_off targets_new_off; targets new_off new_on; fi
upstream targets_prev_off prev_off; run prev_off
upstream prev_off prev_on; rm -rf $R/prev_on/$W; cp -a $R/prev_off/$W $R/prev_on/$W; run prev_on
upstream targets_prev_off new_off; run new_off
upstream new_off new_on; rm -rf $R/new_on/$W; cp -a $R/new_off/$W $R/new_on/$W; run new_on
say "checksums of the cell files"; (cd $C && sha256sum zensus2022_grid_{100m,1km}_de_{v6,v8}_denoised.parquet zensus2022_grid_100m_de_prepared.parquet) > $R/cells_sha256.txt 2>&1
wait_memory 24; say "evaluation"
(cd $R/new_on/eqasim-bs && PYTHONPATH=. $P -B $R/evaluate_arms.py $R $R/eval $C/zensus2022_grid_100m_de_prepared.parquet prev_off prev_on new_off new_on) > $R/eval.log 2>&1 || stop "evaluation failed, see eval.log"
$P -B $R/small_cells_population.py $R $C/zensus2022_grid_100m_de_v8_denoised.parquet $C/zensus2022_grid_1km_de_v8_denoised.parquet prev_off prev_on new_off new_on > $R/eval/small_cells_population.txt 2> $R/small_cells.err || stop "small cells failed, see small_cells.err"
echo 0 > $R/queue.exit; say "all done"
