#!/bin/bash
# Run the variants of one job file in parallel (experiment harness, see the run manifest).
# usage: run.sh <code checkout> <output directory> <job file> [parallel runs]
# job file: one job per line, name|districts|flags|spec-json ; lines starting with # are skipped
# The prepared inputs are expected in ../prepared next to this script's directory.
# PYTHON names the interpreter of the locked environment (default: python).
set -u
CODE=$(readlink -f "$1"); OUT=$(readlink -f "$2"); JOBS=$(readlink -f "$3"); PAR=${4:-8}
H=$(dirname "$(readlink -f "$0")"); PREP=$(readlink -f "$H/../prepared")
PYTHON=${PYTHON:-python}
export CODE OUT H PREP PYTHON
export PYTHONPATH=$CODE OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
mkdir -p "$OUT"; cd "$CODE"
run_one() {
  IFS='|' read -r name districts flags spec <<< "$1"
  "$PYTHON" -B "$H/variant.py" --prepared "$PREP" --out "$OUT" --name "$name" --districts "$districts" $flags --spec "$spec" >> "$OUT/_stdout.log" 2>&1
  echo "$name exit $?" >> "$OUT/_done.log"
}
export -f run_one
grep -v '^#' "$JOBS" | grep -v '^$' | xargs -d '\n' -P "$PAR" -I{} bash -c 'run_one "$@"' _ {}
echo "ALL_DONE $(basename "$JOBS")" >> "$OUT/_done.log"
