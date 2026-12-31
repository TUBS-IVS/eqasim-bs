#!/bin/bash
# Evaluation of two arms, then the eleven rules, then the reported-only measures.    usage: evaluate.sh OLD NEW CHECKOUT
# Reads ROOT/<arm>_on (cache of the finished run, batch folders) and ROOT/exact_targets_<arm>_{on,off}.parquet; writes ROOT/eval.
# With REHEARSAL=1 the donor measures and the trips are stand-ins that already lie in ROOT/eval (never set by run_two_arms.sh).
source "$(dirname "$(readlink -f "$0")")/common.sh"
OLD=$1; NEW=$2; E=$R/eval; mkdir -p "$E"; cd "$3" || exit 1; export PYTHONPATH=.
fail() { say "evaluation: $*"; echo "evaluation: $*" >&2; exit 1; }
only() { [ $# = 1 ] && [ -f "$1" ] || fail "expected exactly one file, got: $*"; echo "$1"; }
for a in "$OLD" "$NEW"; do
  "$P" -B "$R/make_off_arm.py" "$R" "${a}_on" "${a}_off" > "$E/off_$a.log" 2>&1 || fail "rebuild of $a before the swap failed, see off_$a.log"
done
"$P" -B "$R/evaluate_arms.py" "$R" "$E" "$PUBLISHED" "${OLD}_off" "${OLD}_on" "${NEW}_off" "${NEW}_on" > "$E/arms.log" 2>&1 & p1=$!
"$P" -B "$R/compare_cell_files.py" "$E/compare" "$TARGETS" "$OLD" "$R/${OLD}_on/cache" "$R/exact_targets_${OLD}_on.parquet" \
  "$NEW" "$R/${NEW}_on/cache" "$R/exact_targets_${NEW}_on.parquet" > "$E/compare.log" 2>&1 & p2=$!
wait $p2; c2=$?; wait $p1; c1=$?
[ $c1 = 0 ] || fail "evaluate_arms failed, see arms.log"
[ $c2 = 0 ] || fail "compare_cell_files failed, see compare.log"
say "cell measures done"
for a in "$OLD" "$NEW"; do
  if [ "${REHEARSAL:-0}" = 1 ]; then say "REHEARSAL: donors_$a.csv is a stand-in"; continue; fi
  stage=$(only "$R/${a}_on"/cache/braunschweig.popsim.stage__*.p) || exit 1
  "$P" -B -m braunschweig.analysis.popsim_batch_diagnostics.donor_fit --stage-output "$stage" --batches "$R/${a}_on/$WORK" \
    --cells-100m "$CELLS_100M" --out "$E/donors_$a.csv" > "$E/donors_$a.log" 2>&1 || fail "donor_fit of $a failed, see donors_$a.log"
done
"$P" -I "$R/judge.py" "$E" "$OLD" "$NEW" "$E/rules.csv" > "$E/verdict.txt" 2>&1 || { cat "$E/verdict.txt" >&2; fail "judge.py stopped, see verdict.txt"; }
say "$(tail -1 "$E/verdict.txt")"
"$P" -B "$R/reported_only.py" "$R" "$E" "$CELLS_100M" "$OLD" "$NEW" $([ "${REHEARSAL:-0}" = 1 ] && echo NO_TRIPS) > "$E/reported_only.log" 2>&1 || fail "reported_only failed (the verdict above stands), see reported_only.log"
say "reported-only measures done"
