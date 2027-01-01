#!/bin/bash
# Control run for the tolerance variant of the household step: PopulationSim up to the home placement, then the evaluation
# against the v8 run. Lowest priority. It starts only when memory and disk allow (another control run and a nationwide build
# share the server today). Below 8 GB of free memory it stops only its own run and goes on when memory is free again (solved
# batches are kept). Below 5 GB of free disk it stops its own run for good and removes the checkpoint files of its unsolved
# batches, so that the other runs keep their room. Stops at the first other error; progress: queue.log, end: queue.exit.
R=$HOME/runs/popsim_cells_tol_20261231; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; a=tol_on
C=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells; V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
export PYTHONUTF8=1 PATH=$PATH:$HOME/.local/bin OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=8
say() { echo "$(date '+%d.%m. %H:%M:%S') $*" >> "$R/queue.log"; }
stop() { say "STOP: $*"; echo 1 > "$R/queue.exit"; exit 1; }
free_gb() { awk '/MemAvailable/ {print int($2/1048576)}' /proc/meminfo; }
disk_gb() { df -BG --output=avail "$R" | tail -1 | tr -dc '0-9'; }
wait_memory() { local ok=0; while [ $ok -lt 6 ]; do if [ "$(free_gb)" -ge "$1" ]; then ok=$((ok+1)); else ok=0; sleep 45; fi; sleep 5; done; }
wait_disk() { local told=0; while [ "$(disk_gb)" -lt "$1" ]; do [ $told = 0 ] && say "only $(disk_gb) GB of disk free, waiting for $1 GB"; told=1; sleep 60; done; }
budget() { local b=$(($(free_gb) - 14)); [ $b -gt 52 ] && b=52; echo ${b}G; }
guard() {  # $1 session id: waits until the session has ended; returns 9 if it was stopped for lack of memory, 8 for lack of disk
  while pgrep -s "$1" > /dev/null; do
    if [ "$(free_gb)" -lt 8 ]; then
      say "only $(free_gb) GB free, session $1 is stopped"; pkill -TERM -s "$1"; sleep 20; pkill -KILL -s "$1"; sleep 5; return 9
    fi
    if [ "$(disk_gb)" -lt 5 ]; then
      say "only $(disk_gb) GB of disk free, session $1 is stopped"; pkill -TERM -s "$1"; sleep 20; pkill -KILL -s "$1"; sleep 5
      find "$R/$a/eqasim-bs/eqasim-data/popsim_work_allfeat_opt" -name pipeline.h5 -delete; say "checkpoint files of the own unsolved batches removed, $(disk_gb) GB of disk free"; return 8
    fi
    sleep 5
  done
}
done_run() { ls "$R/$a"/cache/braunschweig.synthesis.locations.home_cell__*.p > /dev/null 2>&1; }
rm -f "$R/queue.exit"; say "queue starts, load $(cut -d' ' -f1-3 /proc/loadavg), $(free_gb) GB free, $(disk_gb) GB of disk free"
(cd "$R" && sha256sum preregistration.yml evaluate_arms.py small_cells_population.py make_off_arm.py compare_cell_files.py districts_large_households.py export_exact_targets.py judge.py compare_batch_inputs.py build_candidate.py setup_run.sh targets.sh run_tol.sh cells/region_100m_tol.parquet exact_targets_tol_on.parquet) | while read -r h f; do say "sha256 $f $h"; done
[ -f "$R/exact_targets_tol_on.parquet" ] || stop "no exact targets of the candidate"
[ -e "$R/exact_targets_tol_off.parquet" ] || ln -s "$R/exact_targets_tol_on.parquet" "$R/exact_targets_tol_off.parquet"
for try in 1 2 3 4 5 6; do
  done_run && break
  wait_memory 34; wait_disk 16
  "$P" "$T" gate "$R/$a" --write --allow-popsim > "$R/gate_$a.log" 2>&1 || stop "gate failed, see gate_$a.log"
  export EQASIM_MEM_BUDGET=$(budget); say "launch $a, attempt $try, $(free_gb) GB free, budget $EQASIM_MEM_BUDGET, $(disk_gb) GB of disk free"
  "$P" "$T" launch "$R/$a" --wait-seconds 900 > "$R/launch_$a.log" 2>&1 || stop "launch failed, see launch_$a.log"
  pid=$("$P" -c 'import json,sys; print(json.load(open(sys.argv[1]))["launches"][-1]["pid"])' "$R/$a/run.json")
  guard "$pid"; rc=$?
  [ $rc = 9 ] && continue
  [ $rc = 8 ] && stop "disk nearly full, own run stopped"
  "$P" "$T" status "$R/$a" > "$R/status_$a.txt" 2>&1
  done_run || stop "$a has no home placement, see status_$a.txt"
done
done_run || stop "six attempts without enough memory"
say "$a done, evaluation starts"
cd "$R/$a/eqasim-bs" || stop "no checkout"; export PYTHONPATH=.; mkdir -p "$R/eval"
"$P" -B "$R/make_off_arm.py" "$R" tol_on tol_off > "$R/eval/off_tol.log" 2>&1 || stop "rebuild of the state before the swap failed"
# Independent parts, side by side.
"$P" -B "$R/evaluate_arms.py" "$R" "$R/eval" "$C/zensus2022_grid_100m_de_prepared.parquet" v8_off v8_on tol_off tol_on > "$R/eval/arms.log" 2>&1 & p1=$!
"$P" -B "$R/small_cells_population.py" "$R" "$C/zensus2022_grid_100m_de_v8_denoised.parquet" "$C/zensus2022_grid_1km_de_v8_denoised.parquet" v8_off v8_on tol_off tol_on > "$R/eval/small_cells_population.txt" 2> "$R/eval/small_cells.err" & p2=$!
"$P" -B "$R/compare_cell_files.py" "$R/eval/compare" "$HOME/runs/v8_verified_margins_20261227/targets.parquet" v8 "$V8/cache" "$R/exact_targets_v8_on.parquet" tol "$R/$a/cache" "$R/exact_targets_tol_on.parquet" > "$R/eval/compare.log" 2>&1 & p3=$!
(cd "$R/cells" && sha256sum *.parquet) > "$R/cells_sha256.txt" 2>&1 & p4=$!
wait $p3 || stop "compare_cell_files failed"; say "compare done"
wait $p2 || stop "small_cells_population failed"; wait $p4
wait $p1 || stop "evaluate_arms failed"
echo 0 > "$R/queue.exit"; say "all done"
