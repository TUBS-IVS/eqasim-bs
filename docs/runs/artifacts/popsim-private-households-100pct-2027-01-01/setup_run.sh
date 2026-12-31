#!/bin/bash
# One run directory of the three full runs (issue 938).      usage: setup_run.sh a|a2|b [BUNDLE]
# BUNDLE = git bundle with the branch (default: branch.bundle in the run folder). All runs: same commit, same cell file, same settings;
# a2 has another random seed, b has the switch on. Starts nothing. Outside the run folder only two git worktrees per run are
# registered in the shared checkouts (isolated_run.py setup).
set -eu
source "$(dirname "$(readlink -f "$0")")/common.sh"
ARM=${1:-}; BUNDLE=${2:-$R/branch.bundle}; A=$R/$ARM
case $ARM in
  a)  SEED=1234; SWITCH=false ;;
  a2) SEED=4321; SWITCH=false ;;
  b)  SEED=1234; SWITCH=true ;;
  *) echo "usage: setup_run.sh a|a2|b [BUNDLE]"; exit 1 ;;
esac
fail() { echo "setup of $ARM: $1"; [ -z "${2:-}" ] || tail -8 "$2"; exit 1; }
[ -f "$BUNDLE" ] || fail "no bundle $BUNDLE"
[ ! -e "$A" ] || fail "$A exists already; nothing is changed"
[ "$(disk_gb)" -ge "$DISK_GB" ] || fail "less than $DISK_GB GB of disk free"
for f in "$CACHE_SOURCE/pipeline.json" "$CELLS_100M" "$CELLS_1KM" "$PUBLISHED" "$T"; do [ -f "$f" ] || fail "missing: $f"; done
cat > "$R/source_$ARM.yml" <<YML
working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
run:
- braunschweig.synthesis.locations.home_cell
config:
  sampling_rate: 1.0
  random_seed: $SEED
  output_path: eqasim-data/output_bs_100pct_allfeat_popsim
  analysis_working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
  output_prefix: braunschweig_100pct_allfeat_popsim_
  matsim_last_iteration: 0
  $K.work_dir: eqasim-data/popsim_work_allfeat_opt
  $K.max_cells: 750
  $K.num_workers: "auto"
  $K.enforce_household_margins: true
  $K.private_households_only: $SWITCH
  cache_share_enabled: false
  cache_share_export: false
  cache_share_recompute: []
YML
"$P" "$T" setup "$A" --bs "$BRANCH" --bs-bundle "$BUNDLE" --java "$JAVA" > "$R/setup_$ARM.log" 2>&1 || fail "isolated_run setup" "$R/setup_$ARM.log"
"$P" "$T" overlay "$A" --from "$R/source_$ARM.yml" > "$R/overlay_$ARM.log" 2>&1 || fail "overlay" "$R/overlay_$ARM.log"
B=$A/eqasim-bs
for f in 100m 1km; do
  grep -qE "^  $K.cells_${f}_path: .*/cleancensus_2022_${f}.parquet *$" "$B/configs/base_bs.yml" || fail "configs/base_bs.yml does not name the CleanCensus 2022 file for $f"
done
grep -q '"braunschweig.population.popsim.private_households_only"' "$B/braunschweig/popsim/stage/config_keys.py" || fail "the commit does not know the switch private_households_only"
[ -f "$B/braunschweig/analysis/popsim_validation/run_spread.py" ] || fail "the commit has no run_spread.py"
# Scripts that are used unchanged from the folder of an earlier run; they come from the commit of the run.
if [ ! -e "$R/export_exact_targets.py" ]; then cp "$B/docs/runs/artifacts/popsim-swap-denoise-100pct-2026-12-22/export_exact_targets.py" "$R/"; fi
if [ ! -e "$R/surroundings_columns.py" ]; then cp "$B/docs/runs/artifacts/popsim-control-definitions-100pct-2026-12-31/surroundings_columns.py" "$R/"; fi
# The export of the exact targets runs the stage before the first gate, and the stage checks its PopulationSim environment.
(cd "$B/environments/populationsim" && uv sync --frozen) > "$R/uv_popsim_$ARM.log" 2>&1 || fail "uv sync" "$R/uv_popsim_$ARM.log"
# Input stages before PopulationSim, a physical copy. The completed donors are drawn, so they are not taken from an earlier run. synpp compares
# hash (with random_seed where a stage reads it) and source of every stage; the gate before the launch lists what it computes anew.
mkdir -p "$A/cache"
cp -a "$CACHE_SOURCE"/pipeline.json "$CACHE_SOURCE"/braunschweig.data.* "$CACHE_SOURCE"/data.spatial.* "$CACHE_SOURCE"/eqasim_common.* "$A/cache/"
chmod -R u+rwX "$A/cache"
[ -z "$(git -C "$B" status --porcelain)" ] || fail "the checkout has local changes"
c=$(git -C "$B" rev-parse HEAD)
for other in $ARMS; do
  [ "$other" = "$ARM" ] || [ ! -d "$R/$other/eqasim-bs" ] || [ "$c" = "$(git -C "$R/$other/eqasim-bs" rev-parse HEAD)" ] || fail "run $other has another commit"
done
echo "$ARM: commit $c, random_seed $SEED, private_households_only $SWITCH, $(du -sh "$A" | cut -f1)"
