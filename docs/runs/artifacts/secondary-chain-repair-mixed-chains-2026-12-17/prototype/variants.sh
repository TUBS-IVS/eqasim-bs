#!/bin/bash
# Four arms of the mixed-chain measurement (issue #818), one after the other; the null case gates the variants.
R=$HOME/runs/i818_chain_repair_20261216; T=$R/tree_branch
A=$T/docs/runs/artifacts/secondary-chain-repair-2026-12-16
PY=$HOME/miniforge3/envs/eqasim/bin/python
cd $HOME/prod100_i748_joint_20261211b/eqasim-bs || exit 9
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 PYTHONPATH=$T
echo "TREE $(git -C $T rev-parse --short HEAD)"
for v in control minimal tiered strict; do
  D=$R/out_variants/$v; mkdir -p $D
  for f in base.pkl arm_off.json arm_redraw.json placed_off.pkl placed_redraw.pkl chains_off.csv chains_redraw.csv \
           leave_home_off.csv leave_home_redraw.csv; do ln -sf $R/out/$f $D/$f; done
  echo "START $v $(date -Is)"
  nice -n 10 $PY -u $R/variant_harness.py run --variant $v --replay $A/replay.py --tree $T --cache ../cache \
    --trips $HOME/runs/i748_return_20261215/trips.pkl --workers 20 --out $D > $R/log_variant_$v.txt 2>&1
  c=$?; echo "EXIT $v $c $(date -Is)"; [ $c -eq 0 ] || { echo ALLDONE; exit $c; }
  if [ $v = control ]; then
    nice -n 10 $PY -u $R/variant_harness.py null-case --replay $A/replay.py --base-out $R/out --variant-out $D \
      --committed $A > $R/log_variant_null_case.txt 2>&1
    c=$?; grep "NULL CASE" $R/log_variant_null_case.txt; [ $c -eq 0 ] || { echo ALLDONE; exit 3; }
  fi
done
nice -n 10 $PY -u $R/variant_harness.py compare --replay $A/replay.py --base-out $R/out --variants-out $R/out_variants \
  > $R/log_variant_compare.txt 2>&1
c=$?
echo "COMPARE $c $(date -Is)"
echo ALLDONE
exit $c
