#!/bin/bash
# Two run directories of the control run (#864): fin2 without, fin3 with the household swap; same commits as the comparison.
R=~/runs/denoise_swap_20261222; P=~/miniforge3/envs/eqasim/bin/python; T=$R/isolated_run.py; export PATH=$HOME/.local/bin:$PATH
for a in fin2 fin3; do
  $P $T setup $R/$a --bs 55ad7eeb2 --java 344cbc8f08328f2585be4a45002bc5357b3bfc28 > $R/setup_$a.log 2>&1 || { echo "setup $a failed"; tail -5 $R/setup_$a.log; exit 1; }
  sed 's#cells_denoised_100m.parquet#cells_final_100m.parquet#' $R/source_arm${a#fin}.yml > $R/source_$a.yml
  $P $T overlay $R/$a --from $R/source_$a.yml > $R/overlay_$a.log 2>&1 || { echo "overlay $a failed"; tail -5 $R/overlay_$a.log; exit 1; }
  (cd $R/$a/eqasim-bs/environments/populationsim && uv sync --frozen) > $R/uv_popsim_$a.log 2>&1 || { echo "uv sync $a failed"; exit 1; }
  echo "$a $(git -C $R/$a/eqasim-bs rev-parse --short HEAD)"; diff $R/arm${a#fin}/run.yml $R/$a/run.yml
done
