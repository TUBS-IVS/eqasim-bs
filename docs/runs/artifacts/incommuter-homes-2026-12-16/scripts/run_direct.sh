#!/bin/bash
# Third replay: departure by the direct way home - workplace (ADR-0262). Arm on, then arm off, one after the other; the
# kernel kills this job first if memory runs short. The baseline is the second replay's arm on (rerun/view_on).
set -u
PY=~/miniforge3/envs/eqasim/bin/python; SRC=~/prod100_i748_joint_20261211b; R=~/runs/incommuter_homes_20261216; N=$R/direct
KEY=braunschweig.incommuters.direct_home_work_time_enabled
choom -n 1000 -p $$ > /dev/null
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
cd ~/runs/incommuter_homes_branch/eqasim-bs || exit 1
echo "COMMIT $(git rev-parse HEAD)"
for arm in on off; do
  [ $arm = on ] && value=true || value=false
  echo "ARM $arm START $(date -Is)"
  if nice -n 15 $PY $R/replay_incommuters.py --overlay $SRC/run.yml --source-cache $SRC/cache --view-dir $N/view_$arm --set $KEY=$value --set java_memory=40G > $N/$arm.log 2>&1
  then echo "ARM $arm OK $(date -Is)"; else echo "ARM $arm FAILED $(date -Is)"; tail -5 $N/$arm.log; echo "ALL STOPPED"; exit 1; fi
done
mkdir -p $N/result
nice -n 15 $PY $R/compare_direct_departure.py --overlay $SRC/run.yml --set java_memory=40G --inputs-view $N/view_off --baseline $R/rerun/view_on --off $N/view_off --on $N/view_on --out $N/result > $N/compare.log 2>&1 && echo "COMPARE OK" || echo "COMPARE FAILED"
echo "ALL DONE $(date -Is)"
