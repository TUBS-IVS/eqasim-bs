#!/bin/bash
# Replay of the mixed-chain rule on the final code (issue #818): three arms, then the reference check.
R=$HOME/runs/i818_chain_repair_20261216; T=$R/tree_branch
A=$T/docs/runs/artifacts/secondary-chain-repair-2026-12-16
PY=$HOME/miniforge3/envs/eqasim/bin/python
W=$T/docs/runs/artifacts/secondary-chain-repair-mixed-chains-2026-12-17/final/mixed_replay.py  # the pinned tree's wrapper
cd $HOME/prod100_i748_joint_20261211b/eqasim-bs || exit 9
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 PYTHONPATH=$T
echo "TREE $(git -C $T rev-parse --short HEAD)"
echo "WRAPPER $(sha256sum $W)"
run_arm() {  # name rule offset
  D=$R/out_mixed/$1; mkdir -p $D
  for f in base.pkl arm_off.json arm_redraw.json placed_off.pkl placed_redraw.pkl chains_off.csv chains_redraw.csv \
           leave_home_off.csv leave_home_redraw.csv; do ln -sf $R/out/$f $D/$f; done
  echo "START $1 $(date -Is)"
  nice -n 10 $PY -u $W run --rule $2 --seed-offset $3 --replay $A/replay.py --tree $T --cache ../cache \
    --trips $HOME/runs/i748_return_20261215/trips.pkl --workers 20 --out $D > $R/log_mixed_$1.txt 2>&1
  c=$?; echo "EXIT $1 $c $(date -Is)"; [ $c -eq 0 ] || { echo ALLDONE; exit $c; }
}
run_arm motorised_legs motorised_legs 0
run_arm all_legs all_legs 0
run_arm all_legs_seed1 all_legs 1
nice -n 10 $PY -u $W check --replay $A/replay.py --base-out $R/out \
  --prototype-strict $R/out_variants/strict --arms-out $R/out_mixed > $R/log_mixed_check.txt 2>&1
c=$?
echo "CHECK $c $(date -Is)"
echo ALLDONE
exit $c
