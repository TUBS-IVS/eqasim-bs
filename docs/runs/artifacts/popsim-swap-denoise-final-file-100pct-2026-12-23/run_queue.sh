#!/bin/bash
# Queue of the control run (#864): exact targets of the final cell file, then fin2, then fin3 from the solved batches of fin2.
# Before the start: cells_final_100m.parquet and cells_final_sha256.txt exist and the file is checked. Stops at the first error.
R=$HOME/runs/denoise_swap_20261222; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py
W=eqasim-bs/eqasim-data/popsim_work_allfeat_opt
source $HOME/miniforge3/etc/profile.d/conda.sh; conda activate eqasim; export PYTHONUTF8=1 PATH=$HOME/.local/bin:$PATH
say() { echo "$(date -Is) $*" >> $R/driver_fin.log; }
stop() { say "STOP: $*"; echo 1 > $R/driver_fin.exit; exit 1; }
rm -f $R/driver_fin.exit
sha256sum -c --quiet $R/cells_final_sha256.txt || stop "cell file differs from its checksum"
upstream() {  # $1 from, $2 to: upstream stage caches, no solved batches
  mkdir -p $2/cache
  cp -a $R/$1/cache/pipeline.json $R/$1/cache/braunschweig.data.* $R/$1/cache/braunschweig.popsim.completed_donor* $2/cache/ || stop "copy of the upstream cache from $1 failed"
}
targets() {  # $1 arm, $2... arms with the same targets
  local a=$1 X=$R/targets_$1; shift; rm -rf $X; upstream arm0 $X
  $P - $R/source_$a.yml $X <<'PY' || stop "configuration for the targets of $a failed"
import sys, yaml
c = yaml.safe_load(open(sys.argv[1])); x = sys.argv[2]
key = "braunschweig.population.popsim.cells_100m_path"
c["working_directory"] = x + "/cache"
c["config"].update({"analysis_working_directory": x + "/cache", "output_path": x + "/output",
                    "braunschweig.population.popsim.work_dir": x + "/popsim_work"})
assert c["config"]["braunschweig.population.popsim.tenure_owner_limited_to_dwellings"] is False
print(c["config"][key])
yaml.safe_dump(c, open(x + "/run.yml", "w"))
PY
  (cd $R/$a/eqasim-bs && PYTHONPATH=. $P $R/export_exact_targets.py $X/run.yml $R/exact_targets_$a.parquet) > $X/export.log 2>&1
  [ -f $R/exact_targets_$a.parquet ] || stop "export of the exact targets of $a failed"
  for b in "$@"; do cp $R/exact_targets_$a.parquet $R/exact_targets_$b.parquet; done; say "exact targets $a"
}
run() {
  $P $T gate $R/$1 --write --allow-popsim > $R/gate_$1.log 2>&1 || stop "$1 gate failed"
  say "launch $1"; $P $T launch $R/$1 > $R/launch_$1.log 2>&1 || stop "$1 launch failed"
  sleep 10; while pgrep -af run_synpp.py | grep -q "$R/$1/"; do sleep 20; done
  sleep 5; $P $T status $R/$1 > $R/status_$1.txt 2>&1
  ls $R/$1/cache/braunschweig.popsim.stage__*.p >/dev/null 2>&1 || stop "$1 has no stage output"
  say "$1 done"
}
rm -f $R/exact_targets_fin2.parquet $R/exact_targets_fin3.parquet
targets fin2 fin3
upstream arm0 $R/fin2; run fin2
upstream fin2 $R/fin3; rm -rf $R/fin3/$W; cp -a $R/fin2/$W $R/fin3/$W; run fin3
echo 0 > $R/driver_fin.exit; say "control run done"
