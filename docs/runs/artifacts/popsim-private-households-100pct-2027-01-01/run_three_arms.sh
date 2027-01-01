#!/bin/bash
# The three runs a, a2 and b side by side, the limits from a and a2, then the verdict on b. Start it detached:
#     setsid nohup bash run_three_arms.sh > queue.out 2>&1 < /dev/null &
# With the word targets-only it ends after the checks and the exact targets; a later start goes on from there. A start after a stop goes on
# as well: finished runs are kept, a run that is still going is taken over, solved batches are not solved again.
#
# Order of the results: limits.csv is written from a and a2 and its checksum goes into queue.log. Only after that a script reads a result of b.
# Lowest priority. A run starts when START_GB of memory are free, ten minutes after the last start at the earliest. Below STOP_GB
# the run of this queue that started last is stopped and resumed later; no other process is ever touched. A run that fails is
# not repeated: the others go on to their end, then the queue stops. Progress: queue.log, end: queue.exit (0 or 1).
source "$(dirname "$(readlink -f "$0")")/common.sh"
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
exec 9> "$R/queue.lock"; flock -n 9 || { echo "a queue of this folder is already running" >&2; exit 1; }
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
stop() { say "STOP: $*"; echo "STOP: $*" >&2; echo 1 > "$R/queue.exit"; exit 1; }
wait_free() { until [ "$(free_gb)" -ge "$1" ]; do sleep "$POLL_S"; done; }

declare -A state session tries
failed=""; last_start=0; job=""; job_name=""

last_session() { "$P" -c 'import json,sys; print((json.load(open(sys.argv[1])).get("launches") or [{}])[-1].get("pid", ""))' "$R/$1/run.json"; }
alive() { [ -n "$1" ] && pgrep -s "$1" > /dev/null; }
done_run() {  # the homes are there, the last launch ended without an error, every batch is solved
  local log; log=$(ls "$R/$1"/logs/run_*.log 2>/dev/null | tail -1)
  [ -n "$log" ] && tail -3 "$log" | grep -q "exit=0 end=" || return 1
  [ "$(ls "$R/$1"/cache/braunschweig.synthesis.locations.home_cell__*.p 2>/dev/null | wc -l)" = 1 ] || return 1
  [ "$(ls "$R/$1/$WORK"/batch_*/output/final_expanded_household_ids.csv 2>/dev/null | wc -l)" = "$BATCHES" ]
}
fail_arm() { state[$1]=failed; failed="$failed $1"; say "FAILED: run $1, $2; the other runs go on, then the queue stops"; }

start_gate() {
  local a=$1
  tries[$a]=$((${tries[$a]} + 1)); state[$a]=gating
  [ "$(disk_gb)" -ge "$DISK_GB" ] || { fail_arm "$a" "only $(disk_gb) GB of disk free, $DISK_GB GB are needed"; return; }
  # Only the brotli packages of the environment differed from the snapshot in the last runs; the gate log and run.json record it.
  "$P" "$T" gate "$R/$a" --write --allow-popsim --allow-environment-mismatch 9>&- > "$R/gate_$a.log" 2>&1 &
  session[$a]=$!
}
launch() {
  local a=$1
  grep "differs from the snapshot" "$R/gate_$a.log" | sed "s/.*differs from the snapshot of this run.s commit: //; s/ Fix: .*//" | while read -r line; do say "$a environment differs: $line"; done
  say "$a stale: $(awk '$1 == "STALE" {print $2}' "$R/gate_$a.log" | sort -u | tr '\n' ' ')"
  # The queue itself watches the run, so the launch does not wait for the first lines of the log.
  "$P" "$T" launch "$R/$a" --wait-seconds 0 9>&- > "$R/launch_$a.log" 2>&1 || { fail_arm "$a" "launch refused, see launch_$a.log"; return; }
  session[$a]=$(last_session "$a"); state[$a]=running; last_start=$(date +%s)
  say "launch $a, attempt ${tries[$a]}, $(free_gb) GB of memory and $(disk_gb) GB of disk free, budget $EQASIM_CPU_BUDGET cores and $EQASIM_MEM_BUDGET"
}
stop_last_run() {  # too little memory: only the run of this queue that started last
  local a last="" newest=0 when
  for a in $ARMS; do
    [ "${state[$a]}" = running ] || continue
    when=$(stat -c %Y "$R/launch_$a.log")
    if [ "$when" -ge "$newest" ]; then newest=$when; last=$a; fi
  done
  [ -n "$last" ] || return 0
  say "only $(free_gb) GB of memory free, run $last is stopped and resumed later"
  pkill -TERM -s "${session[$last]}"; sleep $((2 * POLL_S)); pkill -KILL -s "${session[$last]}"; sleep 2
  state[$last]=waiting; last_start=$(date +%s)
}

measure() {  # results of one run; checks_ARM.json is written last
  local a=$1
  [ ! -e "$E/checks_$a.json" ] || return 0
  wait_free "$MEASURE_GB"; say "measuring $a"
  (cd "$R/a/eqasim-bs" && PYTHONPATH=. "$P" -B "$R/measure_run.py" "$R/$a" "$R/exact_targets_a.parquet" "$R/exact_targets_$a.parquet" \
    "$CELLS_100M" "$PUBLISHED" "$R/official_65plus_by_county.csv" "$E" "$a") > "$E/measure_$a.log" 2>&1 && return 0
  say "measuring $a failed: $(tail -1 "$E/measure_$a.log" | cut -c1-300), see eval/measure_$a.log"; return 1
}
make_limits() {
  measure a && measure a2 || return 1
  if [ ! -e "$E/limits.csv" ]; then
    (cd "$R/a/eqasim-bs" && PYTHONPATH=. "$P" -B "$R/limits.py" "$E" a a2 "$R/exact_targets_a.parquet" "$R/exact_targets_a2.parquet") > "$E/limits.log" 2>&1 \
      || { say "limits.py failed: $(tail -1 "$E/limits.log" | cut -c1-300), see eval/limits.log"; return 1; }
    grep WARNING "$E/limits.log" | while read -r line; do say "$line"; done
  fi
  grep -q " sha256 limits.csv " "$R/queue.log" || say "sha256 limits.csv $(sha256sum "$E/limits.csv" | cut -d' ' -f1)"
}
judge_b() {
  measure b || return 1
  "$P" -I "$R/judge.py" "$E" a b > "$E/verdict.txt" 2>&1 || { say "judge.py stopped: $(tail -1 "$E/verdict.txt" | cut -c1-300)"; return 1; }
  say "$(tail -1 "$E/verdict.txt")"
}

[ ! -e "$R/queue.exit" ] || mv "$R/queue.exit" "$R/queue.exit.previous"
say "queue starts, load $(cut -d' ' -f1-3 /proc/loadavg), $(free_gb) GB of memory and $(disk_gb) GB of disk free"
[ ! -f "$R/rehearsal_settings.sh" ] || say "REHEARSAL: settings of rehearsal_settings.sh are used"
# Refuse to start on anything the pre-registration does not describe.
commit=$(git -C "$R/a/eqasim-bs" rev-parse HEAD) || stop "run a is not set up"
for a in $ARMS; do
  [ "$commit" = "$(git -C "$R/$a/eqasim-bs" rev-parse HEAD)" ] || stop "run $a is not set up or has another commit"
  [ -z "$(git -C "$R/$a/eqasim-bs" status --porcelain)" ] || stop "the checkout of $a has local changes"
done
grep -qE "^  commit: $commit\$" "$R/preregistration.yml" || stop "preregistration.yml does not name commit $commit"
(cd "$R" && sha256sum preregistration.yml measure_run.py limits.py judge.py check_targets.py surroundings_columns.py export_exact_targets.py \
  official_65plus_by_county.csv targets.sh setup_run.sh common.sh run_three_arms.sh isolated_run.py source_a.yml source_a2.yml source_b.yml "$PUBLISHED") \
  > "$R/scripts_sha256.now" || stop "a script or table is missing"
if [ -e "$R/scripts_sha256.txt" ]; then
  cmp -s "$R/scripts_sha256.now" "$R/scripts_sha256.txt" || stop "a script or preregistration.yml changed since the first start, compare scripts_sha256.now and scripts_sha256.txt"
  say "commit $commit in all runs, scripts and preregistration.yml unchanged since the first start"
else
  [ ! -e "$E" ] || stop "eval exists before the first start; move it away first"
  mv "$R/scripts_sha256.now" "$R/scripts_sha256.txt"
  say "commit $commit in all runs"
  while read -r h f; do say "sha256 $(basename "$f") $h"; done < "$R/scripts_sha256.txt"
  sha256sum "$CELLS_100M" "$CELLS_1KM" > "$R/cells_sha256.txt" || stop "a cell file is missing"
  while read -r h f; do say "sha256 $(basename "$f") $h"; done < "$R/cells_sha256.txt"
fi
mkdir -p "$E"

# Exact targets first: a wrong target shows before hours of solving. The completed donors come along: once for a and b, a2 has its own.
[ "$(disk_gb)" -ge "$DISK_GB" ] || stop "only $(disk_gb) GB of disk free, $DISK_GB GB are needed"
share_stages() {  # $1 run whose targets were computed, $2 run that gets the stages before PopulationSim; the gate still checks each one
  [ ! -e "$R/stages_of_$1_copied_into_$2" ] || return 0
  local x=$R/targets_$1/cache
  [ "$(ls "$x"/braunschweig.popsim.completed_donor__*.p 2>/dev/null | wc -l)" = 1 ] || stop "the targets run of $1 left no completed donors, or more than one"
  cp -a "$x"/pipeline.json "$x"/braunschweig.data.* "$x"/braunschweig.popsim.completed_donor__* "$x"/data.spatial.* "$x"/eqasim_common.* "$R/$2/cache/" || stop "copy of the stages of $1 into $2 failed"
  touch "$R/stages_of_$1_copied_into_$2"; say "stages before PopulationSim of the targets run of $1 copied into $2"
}
export_targets() { [ -e "$R/exact_targets_$1.parquet" ] || bash "$R/targets.sh" "$1" 9>&-; }
wait_free "$START_GB"
export_targets a & first=$!
export_targets a2 & second=$!
wait $first || stop "no exact targets of a, see targets_a/export.log"
wait $second || stop "no exact targets of a2, see targets_a2/export.log"
share_stages a a; share_stages a2 a2; share_stages a b
export_targets b || stop "no exact targets of b, see targets_b/export.log"
for a in $ARMS; do say "exact targets of $a: sha256 $(sha256sum "$R/exact_targets_$a.parquet" | cut -d' ' -f1)"; done
(cd "$R/a/eqasim-bs" && PYTHONPATH=. "$P" -B "$R/check_targets.py" "$R/exact_targets_a.parquet" "$R/exact_targets_a2.parquet" "$R/exact_targets_b.parquet") > "$R/targets_check.log" 2>&1 \
  || stop "the exact targets do not fit together: $(tail -1 "$R/targets_check.log" | cut -c1-300)"
while read -r line; do say "targets: $line"; done < "$R/targets_check.log"
[ "${1:-}" != targets-only ] || { echo 0 > "$R/queue.exit"; say "stopped after the target check as asked"; exit 0; }

for a in $ARMS; do
  tries[$a]=0; state[$a]=waiting; session[$a]=$(last_session "$a") || stop "run.json of $a cannot be read"
  if done_run "$a"; then state[$a]=done; say "run $a is done already"
  elif alive "${session[$a]}"; then state[$a]=running; last_start=$(date +%s); say "run $a is still going, taken over"; fi
done
limits=missing; verdict=missing; looks=0
while :; do
  [ "$(free_gb)" -ge "$STOP_GB" ] || stop_last_run
  gating=""; waiting=""; running=""
  for a in $ARMS; do
    case ${state[$a]} in
      gating)
        if kill -0 "${session[$a]}" 2>/dev/null; then gating=$a
        elif ! wait "${session[$a]}"; then fail_arm "$a" "gate refused, see gate_$a.log"
        elif [ "$(free_gb)" -ge "$START_GB" ]; then launch "$a"
        else say "gate of $a done, but only $(free_gb) GB of memory free: it waits"; state[$a]=waiting; tries[$a]=$((${tries[$a]} - 1)); fi ;;
      running)
        if ! alive "${session[$a]}"; then
          "$P" "$T" status "$R/$a" > "$R/status_$a.txt" 2>&1
          if done_run "$a"; then state[$a]=done; say "run $a done, $(du -sh "$R/$a" | cut -f1) of disk"
          else fail_arm "$a" "it ended without homes, with an error or with unsolved batches, see status_$a.txt and $a/logs"; fi
        fi ;;
    esac
    case ${state[$a]} in running) running="$running $a" ;; gating) gating=$a ;; waiting) [ -n "$waiting" ] || waiting=$a ;; esac
  done
  if [ -n "$waiting" ] && [ -z "$gating" ]; then
    if [ "$(free_gb)" -ge "$START_GB" ]; then looks=$((looks + 1)); else looks=0; fi
    if [ "${tries[$waiting]}" -ge "$ATTEMPTS" ]; then fail_arm "$waiting" "$ATTEMPTS attempts without enough memory"
    elif [ $looks -ge "$START_LOOKS" ] && [ $(($(date +%s) - last_start)) -ge "$START_GAP_S" ]; then looks=0; start_gate "$waiting"; fi
  fi
  if [ -n "$job" ] && ! kill -0 "$job" 2>/dev/null; then
    if wait "$job"; then declare "$job_name=done"; else failed="$failed $job_name"; declare "$job_name=failed"; say "FAILED: $job_name, see the line above"; fi
    job=""
  fi
  if [ -z "$job" ] && [ "$limits" = missing ] && [ "${state[a]}" = done ] && [ "${state[a2]}" = done ]; then
    job_name=limits; make_limits 9>&- & job=$!
    limits=running
  elif [ -z "$job" ] && [ "$limits" = done ] && [ "$verdict" = missing ] && [ "${state[b]}" = done ]; then
    job_name=verdict; judge_b 9>&- & job=$!
    verdict=running
  fi
  [ "$verdict" != done ] || break
  if [ -n "$failed" ] && [ -z "$job$running$gating$waiting" ]; then stop "failed:$failed; nothing else is left to do"; fi
  sleep "$POLL_S"
done
echo 0 > "$R/queue.exit"; say "all done"
