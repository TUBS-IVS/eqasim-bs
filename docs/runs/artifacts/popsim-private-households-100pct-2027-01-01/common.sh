# Settings of the three full runs a, a2 and b (issue 938), sourced by every shell script of this folder.
# CONTROL_RUN_ROOT moves everything to another folder. A file rehearsal_settings.sh in that folder overrides the settings below; only the
# rehearsal (rehearse_queue.sh) writes one, and the queue logs that it was used.
R=${CONTROL_RUN_ROOT:-$HOME/runs/popsim_private_households_20270101}
P=$HOME/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; E=$R/eval
ARMS="a a2 b"                                                    # order of the starts
CACHE_SOURCE=$HOME/runs/v8_bs4_20261228/eqasim-bs/eqasim-data/v8-bs4-on/cache   # finished run of 28 December: stages before PopulationSim
CELLS=$HOME/eqasim-bs/eqasim-data/data/braunschweig/popsim/cells
CELLS_100M=$CELLS/cleancensus_2022_100m.parquet; CELLS_1KM=$CELLS/cleancensus_2022_1km.parquet
PUBLISHED=$HOME/runs/v8_verified_margins_20261227/targets.parquet  # published values, masks and solver areas of the 43,598 cells
WORK=eqasim-bs/eqasim-data/popsim_work_allfeat_opt; BATCHES=60
JAVA=344cbc8f08328f2585be4a45002bc5357b3bfc28; BRANCH=feature/i938-popsim-private-households; K=braunschweig.population.popsim
MEMINFO=/proc/meminfo; POLL_S=10; START_GAP_S=600                 # seconds between two looks, and between two starts
START_GB=34; START_LOOKS=3; STOP_GB=8; MEASURE_GB=15; DISK_GB=25; ATTEMPTS=6
export PATH=$HOME/.local/bin:$PATH PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 NUMBA_NUM_THREADS=2
export EQASIM_CPU_BUDGET=8 EQASIM_MEM_BUDGET=34G                  # the same for every run, whatever else is running
[ ! -f "$R/rehearsal_settings.sh" ] || source "$R/rehearsal_settings.sh"
say() { echo "$(date '+%d.%m. %H:%M:%S') $*" >> "$R/queue.log"; }
free_gb() { awk '/MemAvailable/ {print int($2/1048576)}' "$MEMINFO"; }
disk_gb() { df -P -BG "$R" | awk 'NR==2 {sub("G","",$4); print $4}'; }
