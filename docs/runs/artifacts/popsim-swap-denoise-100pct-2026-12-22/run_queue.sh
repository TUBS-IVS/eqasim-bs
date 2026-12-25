#!/bin/bash
# One queue for the comparison: cell files, exact targets, ref0 -> arm1, arm2 -> arm3, arm3e. Stops at the first error.
# Before the start: unpack the final CleanCensus commit into cleancensus/ and write its hash to cleancensus/COMMIT.
R=${RUN_ROOT:-$HOME/runs/denoise_swap_20261222}; P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py
W=eqasim-bs/eqasim-data/popsim_work_allfeat_opt; O=$R/cleancensus/data/outputs
PROD=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells/zensus2022_grid_100m_de_prepared.parquet
source $HOME/miniforge3/etc/profile.d/conda.sh; conda activate eqasim; export PYTHONUTF8=1 PATH=$HOME/.local/bin:$PATH
say() { echo "$(date -Is) $*" >> $R/driver.log; }
stop() { say "STOP: $*"; echo 1 > $R/driver_all.exit; exit 1; }
# "resume" as first argument: the cell files are built and checked, start with the exact targets.
if [ "$1" = resume ]; then rm -f $R/driver_all.exit; sha256sum -c --quiet $R/cells_sha256.txt || stop "cell files changed since the check"; say "resume after the cell build"; else
rm -f $R/driver_all.exit $R/cells.exit $R/GO
[ -s $R/cleancensus/COMMIT ] || stop "cleancensus/COMMIT is missing"
ls $O/*.parquet >/dev/null 2>&1 && stop "old cell files in data/outputs, clear them first"
say "build cells from $(cat $R/cleancensus/COMMIT)"
bash $R/build_cells.sh; [ "$(cat $R/cells.exit 2>/dev/null)" = 0 ] || stop "cell build failed, see cells_progress.log"
tag() { sed -n 's/^version_tag *= *"\([^"]*\)".*/\1/p' $R/cleancensus/config_$1.toml; }
PLAIN=$O/zensus2022_grid_100m_de_$(tag mid_controls).parquet; DENOISED=$O/zensus2022_grid_100m_de_$(tag denoise).parquet
[ -f $PLAIN ] && [ -f $DENOISED ] || stop "expected cell file names not found in data/outputs"
sha256sum $PLAIN $DENOISED > $R/cells_sha256.txt
ln -sfn $PLAIN $R/cells_plain_100m.parquet; ln -sfn $DENOISED $R/cells_denoised_100m.parquet
$P -I $R/compare_cell_files.py $PROD $PLAIN $DENOISED $R/cell_file_comparison.csv > $R/compare_cells.log 2>&1 || stop "cell files do not match, see compare_cells.log"
say "cell files built and compared"
say "waiting for the file GO: compare the changed columns with the list of the CleanCensus commit first"
until [ -f $R/GO ]; do sleep 10; done; rm -f $R/GO; say "released"
fi
# The PopulationSim environment of every checkout (the gate would sync it later, the target export needs it first).
for a in ref0 arm1 arm2 arm3 arm3e; do
  (cd $R/$a/eqasim-bs/environments/populationsim && uv sync --frozen) > $R/uv_popsim_$a.log 2>&1 || stop "uv sync of $a failed"
done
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
rm -f $R/exact_targets_{ref0,arm1,arm2,arm3,arm3e}.parquet
targets ref0 arm1; targets arm2 arm3 arm3e
upstream arm0 $R/ref0;  run ref0
upstream ref0 $R/arm1;  rm -rf $R/arm1/$W; cp -a $R/ref0/$W $R/arm1/$W; run arm1
upstream arm0 $R/arm2;  run arm2
upstream arm2 $R/arm3;  rm -rf $R/arm3/$W; cp -a $R/arm2/$W $R/arm3/$W; run arm3
upstream arm2 $R/arm3e; run arm3e
echo 0 > $R/driver_all.exit; say "all runs done"
