#!/bin/bash
# Second replay, after the entry gate draw got its own slope: arms on and off side by side, low priority. The arm main
# is the one of the first replay (same commit, same inputs). Markers: ARM <name> START / OK / FAILED, ALL DONE.
set -u
PY=~/miniforge3/envs/eqasim/bin/python; SRC=~/prod100_i748_joint_20261211b; R=~/runs/incommuter_homes_20261216; N=$R/rerun
KEY=braunschweig.incommuters.home_by_workplace_distance_enabled
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
cd ~/runs/incommuter_homes_branch/eqasim-bs || exit 1
echo "COMMIT $(git rev-parse HEAD)"
arm() { name=$1; echo "ARM $name START $(date -Is)"
  if nice -n 15 $PY $R/replay_incommuters.py --overlay $SRC/run.yml --source-cache $SRC/cache --view-dir $N/view_$name --set $KEY=$2 > $N/$name.log 2>&1
  then echo "ARM $name OK $(date -Is)"; else echo "ARM $name FAILED $(date -Is)"; tail -5 $N/$name.log; return 1; fi; }
arm on true & a=$!; arm off false & b=$!
wait $a; ra=$?; wait $b; rb=$?
if [ $ra -ne 0 ] || [ $rb -ne 0 ]; then echo "ALL STOPPED"; exit 1; fi
nice -n 15 $PY $R/compare_incommuters.py --main $R/view_main --off $N/view_off --on $N/view_on --out $N/result > $N/compare.log 2>&1 && echo "COMPARE OK" || echo "COMPARE FAILED"
nice -n 15 $PY $R/fit_gate_slope.py --overlay $SRC/run.yml --arm on=$N/view_on --out $N/slope > $N/slope.log 2>&1 && echo "SLOPE OK" || echo "SLOPE FAILED"
echo "ALL DONE $(date -Is)"
