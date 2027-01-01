#!/bin/bash
# Exact (unrounded) 100 m targets of one run -> exact_targets_ARM.parquet.     usage: targets.sh a|a2|b
# Runs the checkout and the overlay of the run with its own cache and work folder and stops the stage before any PopulationSim batch
# (export_exact_targets.py), so nothing of the run itself is written. The stages before PopulationSim that it computes, the completed donors
# above all, stay in targets_ARM/cache; run_three_arms.sh copies them into the run.
source "$(dirname "$(readlink -f "$0")")/common.sh"
ARM=$1; X=$R/targets_$ARM; OUT=$R/exact_targets_$ARM.parquet; mkdir -p "$X/cache"
[ ! -e "$OUT" ] || { echo "$OUT exists already" >&2; exit 1; }
source "$HOME/miniforge3/etc/profile.d/conda.sh"; conda activate eqasim
[ -f "$X/cache/pipeline.json" ] || cp -a "$R/$ARM/cache/." "$X/cache/" || exit 1
"$P" - "$R/source_$ARM.yml" "$X" <<'PY' || exit 1
import sys, yaml
src, x = sys.argv[1:]
c = yaml.safe_load(open(src)); k = "braunschweig.population.popsim."
c["working_directory"] = x + "/cache"; c["run"] = ["braunschweig.popsim.stage"]
c["config"].update({"analysis_working_directory": x + "/cache", "output_path": x + "/output", k + "work_dir": x + "/popsim_work"})
yaml.safe_dump(c, open(x + "/run.yml", "w"))
PY
cd "$R/$ARM/eqasim-bs" && PYTHONPATH=. nice -n 19 "$P" "$R/export_exact_targets.py" "$X/run.yml" "$OUT.partial" > "$X/export.log" 2>&1
code=$?; echo "exit $code $(date -Is)" > "$X/export.exit"
[ $code = 0 ] && [ -s "$OUT.partial" ] || { tail -5 "$X/export.log" >&2; exit 1; }
mv "$OUT.partial" "$OUT"
