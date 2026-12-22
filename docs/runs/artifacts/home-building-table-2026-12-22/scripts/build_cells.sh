#!/usr/bin/env bash
# Builds and checks the national cell file with harmonized buildings by type.
# Runs on the run server and writes below $RUN only. The current cell files are read
# through links and never written.
#
# Expected in $RUN/transfer (sent from a CleanCensus checkout and its data folder):
#   cleancensus.tar             git -c core.autocrlf=false archive --format=tar f2246cf
#   raw_inputs.tar              tar -C data/raw -cf - z22/10km destatis/Gebaeude_mit_Wohnraum_nach_Gebaeudetyp_Groesse.zip
#   pilot_stock_cells.parquet   data/outputs/joint-pilot/stock/cells.parquet
# and in $RUN/scripts the files of this folder.
#
# Usage: setsid nohup systemd-run --user --scope -q -p MemoryMax=30G \
#          bash build_cells.sh {prepare|build|check} > ../logs/<step>.log 2>&1 &
#
# The server runs cgroup v1, where a user scope does not enforce MemoryMax. guarded()
# therefore measures the memory of the step itself and stops it above the limit.
set -euo pipefail

RUN=${RUN:-$HOME/runs/building_types_20261222}
CELLS=${CELLS:-$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells}
CODE=$RUN/cleancensus
INPUTS=$CODE/data/inputs
OUTPUTS=$CODE/data/outputs
SCRIPTS=$RUN/scripts
LOGS=$RUN/logs
TAG=v3_midctrl_geb
OLD_100M=zensus2022_grid_100m_de_prepared.parquet
OLD_1KM=zensus2022_grid_1km_de_binned.parquet

LIMIT_KIB=$((30 * 1024 * 1024))           # of this step, all its processes together
MIN_AVAILABLE_KIB=$((40 * 1000 * 1000))   # left on the server for everyone else

export CLEANCENSUS_MAX_WORKERS=16
export CLEANCENSUS_COLOR=none
export UV_PYTHON_INSTALL_DIR=$RUN/uv-python
PATH=$HOME/.local/bin:$PATH

# Memory of all processes of a session; shared pages are counted once.
session_kib() {
  local pid
  for pid in $(ps -o pid= -s "$1"); do
    cat "/proc/$pid/smaps_rollup" 2>/dev/null || true
  done | awk '/^Pss:/ {sum += $2} END {print sum + 0}'
}

# guarded NAME COMMAND...: low priority, time and peak memory to $LOGS/NAME.*
guarded() {
  local name=$1 peak=0 used available status=0
  shift
  setsid nice -n 15 /usr/bin/time -v -o "$LOGS/$name.time" "$@" &
  local pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    used=$(session_kib "$pid")
    available=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
    if ((used > peak)); then peak=$used; fi
    if ((used > LIMIT_KIB || available < MIN_AVAILABLE_KIB)); then
      echo "stopping $name: it uses $used KiB, $available KiB are available" >&2
      kill -TERM -- "-$pid"
    fi
    sleep 2
  done
  wait "$pid" || status=$?
  echo "$peak" > "$LOGS/$name.peak_kib"
  echo "$name: exit status $status, peak memory $peak KiB"
  return "$status"
}

production_state() {
  (cd "$CELLS" && stat -L -c '%n %s %.9Y' "$OLD_100M" "$OLD_1KM")
}

prepare() {
  if [ -e "$CODE" ]; then echo "$CODE exists, remove it to start again" >&2; exit 1; fi
  production_state > "$LOGS/production_before.txt"
  mkdir -p "$CODE"
  git get-tar-commit-id < "$RUN/transfer/cleancensus.tar" > "$LOGS/cleancensus_commit.txt"
  tar -xf "$RUN/transfer/cleancensus.tar" -C "$CODE"
  tar -xf "$RUN/transfer/raw_inputs.tar" -C "$CODE/data/raw"
  cp "$SCRIPTS/config_building_types.toml" "$CODE/"
  (cd "$CODE" && uv sync --frozen --no-dev --python 3.13)
  ln -s "$CELLS/$OLD_100M" "$INPUTS/zensus2022_grid_100m_de_prepared.parquet"
  ln -s "$CELLS/$OLD_1KM" "$INPUTS/zensus2022_grid_1km_de_prepared.parquet"
  guarded make_10km "$CODE/.venv/bin/python" "$SCRIPTS/make_10km.py" \
    "$CODE/data/raw/z22/10km" "$CODE/data/raw/destatis" \
    "$INPUTS/zensus2022_grid_1km_de_prepared.parquet" \
    "$INPUTS/zensus2022_grid_10km_de_prepared.parquet"
  (cd "$CODE" && .venv/bin/cleancensus --config config_building_types.toml --dry-run)
}

build() {
  (cd "$CODE" && guarded build .venv/bin/cleancensus --config config_building_types.toml)
  production_state | diff "$LOGS/production_before.txt" -
  # CleanCensus writes a copy next to its input if column names repeat; there must be none.
  ls "$INPUTS"
  test "$(ls "$INPUTS" | wc -l)" -eq 3
}

check() {
  guarded check "$CODE/.venv/bin/python" "$SCRIPTS/check_cells.py" \
    "$CELLS/$OLD_100M" "$OUTPUTS/zensus2022_grid_100m_de_$TAG.parquet" \
    "$CELLS/$OLD_1KM" "$OUTPUTS/zensus2022_grid_1km_de_$TAG.parquet" \
    "$RUN/transfer/pilot_stock_cells.parquet" "$RUN/check_cells.json" --run-dir "$RUN"
}

case "${1:-}" in
  prepare | build | check) "$1" ;;
  *) echo "usage: build_cells.sh {prepare|build|check}" >&2; exit 2 ;;
esac
