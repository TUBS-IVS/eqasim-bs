#!/bin/bash
# National CleanCensus files: same commit (cleancensus/COMMIT), once without and once with denoising.
cd ~/runs/denoise_swap_20261222/cleancensus || exit 1
export PATH=$HOME/.local/bin:$PATH OPENBLAS_NUM_THREADS=4 OMP_NUM_THREADS=4 PYTHONUNBUFFERED=1
uv sync --frozen --no-dev --python 3.13 > ../uv_sync.log 2>&1 || { echo uv >../cells.exit; exit 1; }
for arm in mid_controls denoise; do
  echo "start $arm $(date -Is)" >> ../cells_progress.log
  /usr/bin/time -v uv run --no-sync cleancensus --config config_$arm.toml > ../cells_$arm.log 2>&1
  rc=$?; echo "end $arm rc=$rc $(date -Is)" >> ../cells_progress.log
  [ $rc = 0 ] || { echo "$arm $rc" > ../cells.exit; exit $rc; }
done
echo 0 > ../cells.exit
