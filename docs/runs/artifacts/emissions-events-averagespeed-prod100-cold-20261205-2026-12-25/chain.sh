#!/bin/bash
# Both methods one after the other; ends early when the disk gets tight (shared server).
cd ~/felix_emissions/events_prod100; umask 077
echo 1000 > /proc/self/oom_score_adj   # if memory runs out, this run goes first, not the other jobs
for m in StopAndGoFraction AverageSpeed; do
  free=$(df --output=avail -BG ~ | tail -1 | tr -dc 0-9)
  [ "$free" -lt 110 ] && { echo "$m not started: only $free GB free"; break; }
  echo "$(date -Is) start $m, $free GB free"
  nice -n 10 taskset -c 8-23 ~/miniforge3/envs/eqasim/bin/python events_run.py $m > run_$m.out 2>&1 &
  p=$!
  while kill -0 $p 2>/dev/null; do sleep 60
    free=$(df --output=avail -BG ~ | tail -1 | tr -dc 0-9)
    if [ "$free" -lt 50 ]; then echo "$(date -Is) stopping $m: only $free GB free"; pkill -P $p; kill $p; break 2; fi
  done
  wait $p; echo "$(date -Is) end $m: $(tail -1 run_$m.out | cut -c1-200)"
done
echo CHAIN_DONE
