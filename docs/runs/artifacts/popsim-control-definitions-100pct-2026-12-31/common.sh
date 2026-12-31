# Settings of the two-arm control run (issue 927), sourced by every shell script of this folder.
# CONTROL_RUN_ROOT moves the whole run to another folder (rehearsal); everything else follows from it.
R=${CONTROL_RUN_ROOT:-$HOME/runs/popsim_control_definitions_20261231}
P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py
V8=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on   # finished run of 28 December: source of the caches before PopulationSim
C=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells
CELLS_100M=$C/zensus2022_grid_100m_de_v8_denoised.parquet; CELLS_1KM=$C/zensus2022_grid_1km_de_v8_denoised.parquet
PUBLISHED=$C/zensus2022_grid_100m_de_prepared.parquet            # published census values of the cell yardstick, the same for both arms
TARGETS=$HOME/runs/v8_verified_margins_20261227/targets.parquet  # published values and masks of compare_cell_files.py
WORK=eqasim-bs/eqasim-data/popsim_work_allfeat_opt
JAVA=344cbc8f08328f2585be4a45002bc5357b3bfc28; BRANCH=feature/i927-popsim-control-definitions; K=braunschweig.population.popsim
DONOR_STAGES="braunschweig.popsim.completed_donor braunschweig.data.inkar.household_income"  # stages the branch makes stale, equal in both arms
export PATH=$HOME/.local/bin:$PATH PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2 EQASIM_CPU_BUDGET=${EQASIM_CPU_BUDGET:-8}
say() { echo "$(date '+%d.%m. %H:%M:%S') $*" >> "$R/queue.log"; }
stop() { say "STOP: $*"; echo "STOP: $*" >&2; echo 1 > "$R/queue.exit"; exit 1; }
free_gb() { awk '/MemAvailable/ {print int($2/1048576)}' /proc/meminfo; }
disk_gb() { df -P -BG "$R" | awk 'NR==2 {sub("G","",$4); print $4}'; }
need_disk() { local d; d=$(disk_gb); say "$1: $d GB of disk free"; [ "$d" -ge 25 ] || stop "$1: only $d GB of disk free, 25 GB are needed"; }
