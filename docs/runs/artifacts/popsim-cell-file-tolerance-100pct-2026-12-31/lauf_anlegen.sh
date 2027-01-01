#!/bin/bash
# New run folder for the control run of the tolerance variant, from the scripts of the control run of 2026-12-30.
# The evaluation scripts are copied unchanged (cmp). judge.py differs in one printed sentence. setup_run.sh, targets.sh and
# run_tol.sh are uploaded; their differences to the scripts of 2026-12-30 are written to script_differences.txt.
set -e
O=$HOME/runs/popsim_cells_v10_20261230; R=$HOME/runs/popsim_cells_tol_20261231; mkdir -p "$R/cells"; cd "$R"
for f in isolated_run.py evaluate_arms.py small_cells_population.py make_off_arm.py compare_cell_files.py districts_large_households.py export_exact_targets.py compare_batch_inputs.py; do cp -p "$O/$f" .; cmp "$O/$f" "$f"; done
sed 's/"v10 becomes the production file"/"the candidate passes all ten conditions"/' "$O/judge.py" > judge.py
[ "$(diff "$O/judge.py" judge.py | grep -c '^[<>]')" = 2 ] || { echo "judge.py differs in more than one line"; exit 1; }
chmod +x setup_run.sh targets.sh run_tol.sh
{ for pair in "setup_run.sh setup_run.sh" "targets.sh targets.sh" "run_v10.sh run_tol.sh" "judge.py judge.py"; do set -- $pair; echo "===== $1 of 2026-12-30 against $2"; diff "$O/$1" "$2" || true; done; } > script_differences.txt
# The reference arm is the v8 run itself, as in the run of 2026-12-30 (rehearse.sh).
ln -sfn "$O/v8_on" v8_on; ln -sfn "$O/v8_off" v8_off
for a in v8_on v8_off; do ln -sfn "$(readlink -f "$O/exact_targets_$a.parquet")" "exact_targets_$a.parquet"; done
ls -la "$R"/v8_on/ "$R"/v8_off/ | cut -c1-200; ls -la | cut -c1-10,28-200
