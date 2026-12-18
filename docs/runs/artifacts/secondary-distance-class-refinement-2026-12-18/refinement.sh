#!/bin/bash
# Replay of the class refinement of the distance layers (issue #818): arms off and on, then the criteria check.
# Run from the server's tmux or a holder-protected session; paths only through $HOME and the variables below.
PRIOR=$HOME/runs/i818_chain_repair_20261216             # run folder of PR 823 (base.pkl, the committed final arm)
R=$HOME/runs/i818_distance_class_refinement_20261218    # this run
T=$R/tree_branch                                        # the pinned tree: a clean checkout of the branch
REF=$PRIOR/out_mixed/motorised_legs                     # the committed final arm of PR 823 (null case reference)
RUN_DIR=$HOME/prod100_i748_joint_20261211b/eqasim-bs    # the archived 100 % run (its config paths are relative)
TRIPS=$HOME/runs/i748_return_20261215/trips.pkl
WORKERS=20
PY=$HOME/miniforge3/envs/eqasim/bin/python
A=$T/docs/runs/artifacts/secondary-chain-repair-2026-12-16
W=$T/docs/runs/artifacts/secondary-distance-class-refinement-2026-12-18/refinement_replay.py  # the pinned tree's wrapper
cd "$RUN_DIR" || exit 9
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 PYTHONPATH=$T
mkdir -p "$R"
echo "TREE $(git -C "$T" rev-parse HEAD) tracked changes: $(git -C "$T" status --porcelain --untracked-files=no | wc -l)"
echo "WRAPPER $(sha256sum "$W")"
echo "REFERENCE ARM $REF"
run_arm() {  # arm: off|on
  D=$R/out/$1; mkdir -p "$D"
  ln -sf "$PRIOR/out/base.pkl" "$D/base.pkl"  # the replay reads the first draws of the code before the repair
  echo "START $1 $(date -Is)"
  nice -n 10 "$PY" -u "$W" run --arm "$1" --replay "$A/replay.py" --tree "$T" --cache ../cache \
    --trips "$TRIPS" --workers $WORKERS --out "$D" > "$R/log_refinement_$1.txt" 2>&1
  c=$?; echo "EXIT $1 $c $(date -Is)"; [ $c -eq 0 ] || { echo ALLDONE; exit $c; }
}
run_arm off
run_arm on
nice -n 10 "$PY" -u "$W" check --off "$R/out/off" --on "$R/out/on" --reference-arm "$REF" \
  --out "$R/out" > "$R/log_refinement_check.txt" 2>&1
c=$?
echo "CHECK $c $(date -Is)"
echo ALLDONE
exit $c
