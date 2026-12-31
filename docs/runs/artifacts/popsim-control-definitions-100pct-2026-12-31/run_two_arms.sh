#!/bin/bash
# Both arms of the control run one after the other (today, then new), then the evaluation. Start it detached:
#     setsid nohup bash run_two_arms.sh > queue.out 2>&1 < /dev/null &
# With the word targets-only it ends after the checks and the exact targets of both arms; a later start goes on from there.
# Lowest priority. Below 8 GB of free memory it stops only its own run and goes on when memory is free again (solved batches
# are kept). Below 25 GB of free disk no arm starts. Stops at the first other error; progress: queue.log, end: queue.exit.
source "$(dirname "$(readlink -f "$0")")/common.sh"
unset REHEARSAL
echo 1000 > /proc/self/oom_score_adj; renice -n 19 $$ > /dev/null; ionice -c 3 -p $$
exec 9> "$R/queue.lock"; flock -n 9 || { echo "a queue of this folder is already running" >&2; exit 1; }
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
wait_memory() { local ok=0; while [ $ok -lt 6 ]; do if [ "$(free_gb)" -ge "$1" ]; then ok=$((ok+1)); else ok=0; sleep 45; fi; sleep 5; done; }
budget() { local b=$(($(free_gb) - 14)); [ $b -gt 52 ] && b=52; echo ${b}G; }
guard() {  # $1 session id: waits until the session has ended; returns 9 if it was stopped for lack of memory
  while pgrep -s "$1" > /dev/null; do
    if [ "$(free_gb)" -lt 8 ]; then
      say "only $(free_gb) GB free, session $1 is stopped"; pkill -TERM -s "$1"; sleep 20; pkill -KILL -s "$1"; sleep 5; return 9
    fi
    sleep 5
  done
}
done_run() {  # both results are there and the last run of the arm ended without an error (a stopped run can leave half a file)
  [ "$(ls "$R/$1"/cache/braunschweig.synthesis.locations.home_cell__*.p "$R/$1"/cache/braunschweig.popsim.trips_stage__*.p 2>/dev/null | wc -l)" = 2 ] || return 1
  tail -3 "$(ls "$R/$1"/logs/run_*.log | tail -1)" | grep -q "exit=0 end="
}
run_arm() {
  local a=$1 try pid
  need_disk "before arm $a"
  for try in 1 2 3 4 5 6; do
    done_run "$a" && break
    wait_memory 34
    # Only the brotli packages of the environment differ from the snapshot of the commit; the gate log and run.json record it.
    "$P" "$T" gate "$R/$a" --write --allow-popsim --allow-environment-mismatch 9>&- > "$R/gate_$a.log" 2>&1 || stop "gate failed, see gate_$a.log"
    grep "differs from the snapshot" "$R/gate_$a.log" | sed 's/.*differs from the snapshot of this run.s commit: //; s/ Fix: .*//' | while read -r line; do say "$a environment differs: $line"; done
    say "$a stale: $(awk '$1 == "STALE" {print $2}' "$R/gate_$a.log" | sort -u | tr '\n' ' ')"
    export EQASIM_MEM_BUDGET=$(budget); say "launch $a, attempt $try, $(free_gb) GB free, budget $EQASIM_MEM_BUDGET"
    "$P" "$T" launch "$R/$a" --wait-seconds 900 9>&- > "$R/launch_$a.log" 2>&1 || stop "launch failed, see launch_$a.log"
    pid=$("$P" -c 'import json,sys; print(json.load(open(sys.argv[1]))["launches"][-1]["pid"])' "$R/$a/run.json")
    guard "$pid"; [ $? = 9 ] && continue
    "$P" "$T" status "$R/$a" > "$R/status_$a.txt" 2>&1
    done_run "$a" || stop "$a has no home placement or no trips, see status_$a.txt"
  done
  done_run "$a" || stop "six attempts without enough memory"
  [ "$(ls -d "$R/$a/$WORK"/batch_* | wc -l)" = 60 ] || stop "$a does not have 60 batches"
  say "$a done, $(du -sh "$R/$a" | cut -f1) of disk"
}
[ ! -e "$R/queue.exit" ] || mv "$R/queue.exit" "$R/queue.exit.previous"
say "queue starts, load $(cut -d' ' -f1-3 /proc/loadavg), $(free_gb) GB of memory free"
# Refuse to start on anything the pre-registration does not describe.
commit=$(git -C "$R/today/eqasim-bs" rev-parse HEAD) || stop "arm today is not set up"
[ "$commit" = "$(git -C "$R/new/eqasim-bs" rev-parse HEAD)" ] || stop "the arms have different commits"
[ -z "$(git -C "$R/today/eqasim-bs" status --porcelain)$(git -C "$R/new/eqasim-bs" status --porcelain)" ] || stop "a checkout has local changes"
grep -qE "^  commit: $commit\$" "$R/preregistration.yml" || stop "preregistration.yml does not name commit $commit"
[ -f "$R/today/eqasim-bs/braunschweig/analysis/popsim_batch_diagnostics/donor_fit.py" ] || stop "the commit has no donor_fit (rules 9 to 11)"
[ ! -e "$R/eval" ] || stop "eval exists already; move it away first"
say "commit $commit in both arms"
(cd "$R" && sha256sum preregistration.yml judge.py evaluate.sh evaluate_arms.py surroundings_columns.py make_off_arm.py compare_cell_files.py reported_only.py check_targets.py export_exact_targets.py targets.sh setup_run.sh common.sh run_two_arms.sh source_today.yml source_new.yml "$TARGETS") > "$R/scripts_sha256.txt" || stop "an evaluation file is missing"
while read -r h f; do say "sha256 $(basename "$f") $h"; done < "$R/scripts_sha256.txt"
sha256sum "$CELLS_100M" "$CELLS_1KM" "$PUBLISHED" > "$R/cells_sha256.txt" || stop "a cell file is missing"
while read -r h f; do say "sha256 $(basename "$f") $h"; done < "$R/cells_sha256.txt"
# Exact targets of both arms first: a wrong target shows before hours of solving.
need_disk "before the targets"
for a in today new; do
  if [ ! -e "$R/exact_targets_$a.parquet" ]; then
    wait_memory 20; bash "$R/targets.sh" $a 9>&- || stop "no exact targets of $a, see targets_$a/export.log"
  fi
  say "exact targets of $a: sha256 $(sha256sum "$R/exact_targets_$a.parquet" | cut -d' ' -f1)"
  for s in on off; do [ -e "$R/exact_targets_${a}_$s.parquet" ] || ln -s "$R/exact_targets_$a.parquet" "$R/exact_targets_${a}_$s.parquet"; done
  if [ $a = today ] && [ ! -e "$R/donor_cache_shared" ]; then
    # The completed donors do not depend on the switches (same stage hash in both arms), so they are computed once and copied over the
    # stale files of the same name. pipeline.json goes along; the gate of each arm still checks hash and source and lists a stage as
    # stale if the copy did not fit.
    for d in "$R/today/cache" "$R/new/cache"; do
      for s in $DONOR_STAGES; do cp -a "$R/targets_today/cache/$s"__* "$d/" || stop "copy of $s failed"; done
      cp -a "$R/targets_today/cache/pipeline.json" "$d/pipeline.json" || stop "copy of pipeline.json failed"
    done
    touch "$R/donor_cache_shared"; say "completed donors of the targets run copied into both arms"
  fi
done
(cd "$R/new/eqasim-bs" && PYTHONPATH=. "$P" "$R/check_targets.py" "$R/exact_targets_today.parquet" "$R/exact_targets_new.parquet" "$R/targets_check.csv") > "$R/targets_check.log" 2>&1 \
  || stop "the targets of the arms differ where they must not, see targets_check.log"
say "targets checked: $(tail -1 "$R/targets_check.log")"
[ "${1:-}" != targets-only ] || { echo 0 > "$R/queue.exit"; say "stopped after the target check as asked"; exit 0; }
run_arm today
run_arm new
# The evaluation reads <arm>_on (finished population) and <arm>_off (solved batches before the swap).
for a in today new; do [ -e "$R/${a}_on" ] || ln -s "$R/$a" "$R/${a}_on"; done
need_disk "before the evaluation"
wait_memory 20
bash "$R/evaluate.sh" today new "$R/new/eqasim-bs" || stop "evaluation failed, see queue.log and eval"
echo 0 > "$R/queue.exit"; say "all done"
