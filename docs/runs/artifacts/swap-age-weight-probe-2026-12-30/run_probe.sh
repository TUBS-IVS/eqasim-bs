#!/bin/bash
# Throwaway probe: the household swap with a higher age weight on copies of the solved batches of the v10 run, then the
# evaluation. Lowest priority. Stops a run that would solve a batch again or that leaves less than 6 GB of free memory.
# Progress: probe/queue.log, end: probe/queue.exit (0 = all done, 1 = stopped). Writes only below probe/ and the two arm
# folders v10a28_on and v10a42_on (links) of the run folder.
R=$HOME/runs/popsim_cells_v10_20261230; Q=$R/probe; P=$HOME/miniforge3/envs/eqasim/bin/python
C=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells; V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on
[ -d "$R/v10_on/cache" ] && [ -n "$Q" ] || exit 1
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
# The same budgets as the recorded run, so that no derived setting of a batch can differ.
export PYTHONUTF8=1 PATH=$PATH:$HOME/.local/bin OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=8 EQASIM_MEM_BUDGET=52G
say() { echo "$(date '+%d.%m. %H:%M:%S') $*" >> "$Q/queue.log"; }
stop() { say "STOP: $*"; echo 1 > "$Q/queue.exit"; exit 1; }
free_gb() { awk '/MemAvailable/ {print int($2/1048576)}' /proc/meminfo; }
end_run() { pkill -TERM -s "$1"; sleep 15; pkill -KILL -s "$1"; }
rm -f "$Q/queue.exit"; say "probe starts, load $(cut -d' ' -f1-3 /proc/loadavg), $(free_gb) GB free"
(cd "$Q" && sha256sum plan.yml swap_probe_stage.py compare_population.py run_probe.sh) | while read -r h f; do say "sha256 $f $h"; done

# An own copy of the checkout, so that nothing relative to the working directory can reach the recorded run.
if [ ! -e "$Q/code/scripts/run_synpp.py" ]; then
  mkdir -p "$Q/code"
  (cd "$R/v10_on/eqasim-bs" && tar cf - --exclude=./eqasim-data/popsim_work_allfeat_opt --exclude='./eqasim-data/output_*' .) | (cd "$Q/code" && tar xf -) || stop "copy of the checkout failed"
fi
ls "$Q/code/eqasim-data/data"/*/ > /dev/null 2>&1 || stop "the copied checkout does not reach the input data"

prepare() {  # $1 arm
  local A=$Q/$1
  [ -e "$A/done" ] && return 0
  rm -rf "$A"; mkdir -p "$A/cache" "$A/output"
  cp -a "$R/v10_on/eqasim-bs/eqasim-data/popsim_work_allfeat_opt" "$A/batches" || stop "$1: copy of the batches failed"
  (cd "$R/v10_on/cache" && cp -a pipeline.json braunschweig.data.* braunschweig.popsim.completed_donor* data.spatial.* eqasim_common.* "$A/cache/") || stop "$1: copy of the cache failed"
  "$P" - "$R/v10_on/run.yml" "$A" <<'PY' || stop "$1: run.yml"
import sys, yaml
src, a = sys.argv[1:]
c = yaml.safe_load(open(src)); k = "braunschweig.population.popsim."
c["working_directory"] = a + "/cache"; c["run"] = ["braunschweig.popsim.stage"]
c["config"].update({"analysis_working_directory": a + "/cache", "output_path": a + "/output", k + "work_dir": a + "/batches"})
c["config"].pop("synpp_expected_stale_stages", None)
yaml.safe_dump(c, open(a + "/run.yml", "w"))
PY
}
launch() {  # $1 arm, $2 age weight
  local A=$Q/$1
  [ -e "$A/done" ] && return 0
  cd "$Q/code" || stop "no checkout"
  PYTHONPATH=. setsid nohup "$P" -B "$Q/swap_probe_stage.py" "$A/probe" "$2" "$A/run.yml" 264751 828212.4914842901 > "$A/run.log" 2>&1 &
  echo $! > "$A/pid"; say "$1 launched with age weight $2, session $(cat "$A/pid"), $(free_gb) GB free"
}
watch() {  # $1 arm: the solved batches must be reused, then wait for the end
  local A=$Q/$1 pid line
  [ -e "$A/done" ] && return 0
  pid=$(cat "$A/pid")
  while :; do
    line=$(grep -m1 "batch output reuse by input fingerprint" "$A/run.log")
    [ -n "$line" ] && break
    kill -0 "$pid" 2>/dev/null || { say "$1: the run ended before the batch phase, see run.log"; return 1; }
    [ "$(free_gb)" -lt 6 ] && { say "$1: only $(free_gb) GB free, stopped"; end_run "$pid"; return 1; }
    sleep 3
  done
  if ! echo "$line" | grep -q " 60 unchanged"; then
    say "$1: batches would be solved again, stopped: $(echo "$line" | cut -c1-220)"; end_run "$pid"; return 1
  fi
  say "$1: all 60 solved batches are reused"
  while kill -0 "$pid" 2>/dev/null; do
    [ "$(free_gb)" -lt 6 ] && { say "$1: only $(free_gb) GB free, stopped"; end_run "$pid"; return 1; }
    sleep 5
  done
  if ls "$A"/cache/braunschweig.popsim.stage__*.p > /dev/null 2>&1 && grep -q "identical to the recorded run: True" "$A/run.log" && [ -f "$A/probe/variant.json" ]; then
    touch "$A/done"; say "$1 done: $(grep 'swap probe\] age weight' "$A/run.log" | tail -1 | cut -c1-140)"; return 0
  fi
  say "$1: no stage result, see run.log: $(tail -1 "$A/run.log" | cut -c1-200)"; return 1
}

prepare a28; prepare a42
launch a28 2.8; sleep 60; launch a42 4.2
watch a28; r1=$?; watch a42; r2=$?
[ $r1 = 0 ] && [ $r2 = 0 ] || stop "a probe run failed"

say "both runs done, evaluation starts"
mkdir -p "$Q/eval"
for a in a28 a42; do
  n=v10${a}_on; mkdir -p "$R/$n/eqasim-bs/eqasim-data"
  ln -sfn "$Q/$a/cache" "$R/$n/cache"; ln -sfn "$Q/$a/batches" "$R/$n/eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
  ln -sfn "$R/exact_targets_v10_on.parquet" "$R/exact_targets_$n.parquet"
done
cd "$Q/code" || stop "no checkout"; export PYTHONPATH=.
"$P" -B "$R/evaluate_arms.py" "$R" "$Q/eval" "$C/zensus2022_grid_100m_de_prepared.parquet" v8_off v8_on v10_off v10_on v10a28_on v10a42_on > "$Q/eval/arms.log" 2>&1 & p1=$!
"$P" -B "$Q/compare_population.py" "$Q/eval/compare" "$HOME/runs/v8_verified_margins_20261227/targets.parquet" v8 "$V8/cache" v10 "$R/v10_on/cache" a28 "$Q/a28/cache" a42 "$Q/a42/cache" > "$Q/eval/compare.log" 2>&1 & p2=$!
wait $p2 || stop "compare_population failed"; say "compare done"
wait $p1 || stop "evaluate_arms failed"
echo 0 > "$Q/queue.exit"; say "all done"
