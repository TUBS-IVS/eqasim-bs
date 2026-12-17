#!/bin/bash
R=$HOME/runs/i818_chain_repair_20261216; T=$R/tree_branch
cd $HOME/prod100_i748_joint_20261211b/eqasim-bs || exit 9
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 PYTHONPATH=$T
echo "TREE $(git -C $T rev-parse --short HEAD) $(date -Is)"
nice -n 10 $HOME/miniforge3/envs/eqasim/bin/python -u $R/speed_tails.py --replay $T/docs/runs/artifacts/secondary-chain-repair-2026-12-16/replay.py \
  --tree $T --cache ../cache --trips $HOME/runs/i748_return_20261215/trips.pkl --out $R/out_speed > $R/log_speed.txt 2>&1
c=$?; echo "EXIT $c $(date -Is)"; echo ALLDONE; exit $c
