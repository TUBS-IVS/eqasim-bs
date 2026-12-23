#!/bin/bash
# The four arms of the paired replay of the student in-commuter rules (issue #875), one after the other and each only
# if the previous one succeeded, then the comparison. Low priority. Markers: ARM <name> START / OK / FAILED,
# COMPARE OK / FAILED, ALL DONE / ALL STOPPED.
#
# Arms: main = checkout of origin/main (no switches); off = branch, both switches false; home = home rule on, departure
# rule off; both = both on (production). Every arm runs only the stage braunschweig.synthesis.student_incommuters
# (seed from the overlay) on the SAME archived input set.
#
# All locations come from the environment (no default is a path of any machine):
#   PY            python of the eqasim environment
#   SRC           directory of the archived run: SRC/run.yml (overlay) and SRC/cache (synpp cache, read only)
#   WORK          directory for this replay: view_<arm>/, <arm>.log, result/ (must not exist yet for the views)
#   MAIN_REPO     checkout of origin/main (arm main)
#   BRANCH_REPO   checkout of the branch fix/i875-student-incommuter-homes (arms off, home, both and the comparison)
#   DATA_PATH     data root with the VG250 archive and the student tables (as data_path of the run)
# Optional: JAVA_MEMORY (for example 40G), passed as --set java_memory=...
#
#   PY=... SRC=... WORK=... MAIN_REPO=... BRANCH_REPO=... DATA_PATH=... bash run_arms.sh
set -u
: "${PY:?}" "${SRC:?}" "${WORK:?}" "${MAIN_REPO:?}" "${BRANCH_REPO:?}" "${DATA_PATH:?}"
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
STAGE=braunschweig.synthesis.student_incommuters
HOME_KEY=braunschweig.student_incommuters.home_by_site_distance_enabled      # KEY_HOME_BY_SITE_DISTANCE
DIRECT_KEY=braunschweig.student_incommuters.direct_home_education_time_enabled   # KEY_DIRECT_TIME
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
mkdir -p "$WORK" || exit 1
EXTRA=()
if [ -n "${JAVA_MEMORY:-}" ]; then EXTRA=(--set "java_memory=$JAVA_MEMORY"); fi

arm() { name=$1; repo=$2; shift 2
  echo "ARM $name START $(date -Is)"; cd "$repo" || exit 1
  echo "ARM $name COMMIT $(git rev-parse HEAD)"
  if nice -n 15 "$PY" "$SCRIPTS/replay_stage.py" --stage $STAGE --overlay "$SRC/run.yml" --source-cache "$SRC/cache" \
       --view-dir "$WORK/view_$name" ${EXTRA[@]+"${EXTRA[@]}"} "$@" > "$WORK/$name.log" 2>&1
  then echo "ARM $name OK $(date -Is)"
  else echo "ARM $name FAILED $(date -Is)"; tail -5 "$WORK/$name.log"; echo "ALL STOPPED"; exit 1; fi; }

arm main "$MAIN_REPO"
arm off  "$BRANCH_REPO" --set $HOME_KEY=false --set $DIRECT_KEY=false
arm home "$BRANCH_REPO" --set $HOME_KEY=true  --set $DIRECT_KEY=false
arm both "$BRANCH_REPO" --set $HOME_KEY=true  --set $DIRECT_KEY=true

cd "$BRANCH_REPO" || exit 1
if nice -n 15 "$PY" "$SCRIPTS/compare_student_arms.py" --main "$WORK/view_main" --off "$WORK/view_off" \
     --home "$WORK/view_home" --both "$WORK/view_both" --data-path "$DATA_PATH" --overlay "$SRC/run.yml" \
     --out-dir "$WORK/result" > "$WORK/compare.log" 2>&1
then echo "COMPARE OK"; else echo "COMPARE FAILED (a criterion missed or an error: see compare.log)"; fi
echo "ALL DONE $(date -Is)"
