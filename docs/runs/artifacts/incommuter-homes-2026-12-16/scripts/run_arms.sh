#!/bin/bash
# Three arms one after the other, low priority. Markers: ARM <name> START / OK / FAILED, ALL DONE.
set -u
PY=~/miniforge3/envs/eqasim/bin/python; SRC=~/prod100_i748_joint_20261211b; R=~/runs/incommuter_homes_20261216
KEY=braunschweig.incommuters.home_by_workplace_distance_enabled
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
arm() { name=$1; repo=$2; shift 2
  echo "ARM $name START $(date -Is)"; cd "$repo" || exit 1
  if nice -n 15 $PY $R/replay_incommuters.py --overlay $SRC/run.yml --source-cache $SRC/cache --view-dir $R/view_$name "$@" > $R/$name.log 2>&1
  then echo "ARM $name OK $(date -Is)"; else echo "ARM $name FAILED $(date -Is)"; tail -5 $R/$name.log; echo "ALL STOPPED"; exit 1; fi; }
arm on   ~/runs/incommuter_homes_branch/eqasim-bs --set $KEY=true
arm off  ~/runs/incommuter_homes_branch/eqasim-bs --set $KEY=false
arm main ~/runs/incommuter_homes_main/eqasim-bs
cd ~/runs/incommuter_homes_branch/eqasim-bs && nice -n 15 $PY $R/compare_incommuters.py --main $R/view_main --off $R/view_off --on $R/view_on --out $R/result > $R/compare.log 2>&1 && echo "COMPARE OK" || echo "COMPARE FAILED"
echo "ALL DONE $(date -Is)"
