#!/bin/bash
# One run directory of the two-arm control run (issue 927).   usage: setup_run.sh today|new [BUNDLE]
# BUNDLE = git bundle with the branch (default: branch.bundle in the run folder). Both arms: same commit, same cell file (v8),
# seed 1234; only the three switches differ. Starts nothing. Outside the run folder only two git worktrees are registered in the
# shared checkouts (isolated_run.py setup).
set -eu
source "$(dirname "$(readlink -f "$0")")/common.sh"
ARM=${1:-}; BUNDLE=${2:-$R/branch.bundle}; A=$R/$ARM
case $ARM in
  today) MODE=own_dwelling; DEGREE=false; SHARE=0.0 ;;    # the code defaults, written out
  new)   MODE=surroundings; DEGREE=true;  SHARE=0.27 ;;
  *) echo "usage: setup_run.sh today|new [BUNDLE]"; exit 1 ;;
esac
[ -f "$BUNDLE" ] || { echo "no bundle $BUNDLE"; exit 1; }
[ ! -e "$A" ] || { echo "$A exists already; nothing is changed"; exit 1; }
[ "$(disk_gb)" -ge 25 ] || { echo "less than 25 GB of disk free"; exit 1; }
cat > "$R/source_$ARM.yml" <<YML
working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
run:
- braunschweig.synthesis.locations.home_cell
- synthesis.population.trips
config:
  sampling_rate: 1.0
  random_seed: 1234
  output_path: eqasim-data/output_bs_100pct_allfeat_popsim
  analysis_working_directory: eqasim-data/cache_bs_100pct_allfeat_popsim
  output_prefix: braunschweig_100pct_allfeat_popsim_
  matsim_last_iteration: 0
  $K.work_dir: eqasim-data/popsim_work_allfeat_opt
  $K.max_cells: 750
  $K.num_workers: "auto"
  $K.enforce_household_margins: true
  $K.building_type_control: $MODE
  $K.seed_resolve_vocational_degree: $DEGREE
  $K.lone_parent_further_adult_share: $SHARE
  cache_share_enabled: false
  cache_share_export: false
  cache_share_recompute: []
YML
"$P" "$T" setup "$A" --bs "$BRANCH" --bs-bundle "$BUNDLE" --java $JAVA > "$R/setup_$ARM.log" 2>&1 || { tail -8 "$R/setup_$ARM.log"; exit 1; }
"$P" "$T" overlay "$A" --from "$R/source_$ARM.yml" > "$R/overlay_$ARM.log" 2>&1 || { tail -8 "$R/overlay_$ARM.log"; exit 1; }
# The cell files come from the base configuration of the commit; the run is only comparable with v8.
for f in 100m 1km; do
  grep -qE "^  $K.cells_${f}_path: .*/zensus2022_grid_${f}_de_v8_denoised.parquet *$" "$A/eqasim-bs/configs/base_bs.yml" \
    || { echo "configs/base_bs.yml of the commit does not name the v8 cell file for $f"; exit 1; }
done
# The export of the exact targets runs the stage before the first gate, and the stage checks its PopulationSim environment.
(cd "$A/eqasim-bs/environments/populationsim" && uv sync --frozen) > "$R/uv_popsim_$ARM.log" 2>&1 || { tail -8 "$R/uv_popsim_$ARM.log"; exit 1; }
# The stages before PopulationSim, a physical copy from the run of 28 December (no population, no solved batch). synpp compares hash and
# source of each one and recomputes what the branch changed; the gate before the launch lists those stages.
mkdir -p "$A/cache"
cp -a "$V8"/cache/pipeline.json "$V8"/cache/braunschweig.data.* "$V8"/cache/braunschweig.popsim.completed_donor* "$V8"/cache/data.spatial.* "$V8"/cache/eqasim_common.* "$A/cache/"
chmod -R u+rwX "$A/cache"
other=$([ "$ARM" = today ] && echo new || echo today); c=$(git -C "$A/eqasim-bs" rev-parse HEAD)
echo "commit $c, dirty entries: $(git -C "$A/eqasim-bs" status --porcelain | wc -l)"
if [ -d "$R/$other/eqasim-bs" ]; then
  [ "$c" = "$(git -C "$R/$other/eqasim-bs" rev-parse HEAD)" ] && echo "same commit as arm $other" || { echo "ARM $other HAS ANOTHER COMMIT"; exit 1; }
  diff "$R/source_today.yml" "$R/source_new.yml" || true
fi
sed '/^##/d' "$A/run.yml"; du -sh "$A" | cut -f1
