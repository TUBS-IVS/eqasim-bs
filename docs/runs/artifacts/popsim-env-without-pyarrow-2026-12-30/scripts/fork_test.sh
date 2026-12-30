#!/usr/bin/env bash
# Check 6 of popsim-env-without-pyarrow-2026-12-30 (ADR-0200 decision 5): run the fork's balancer fast-path tests at the
# pinned release tag in the environment of each arm, as docs/codebase/notes/populationsim-fork.md describes.
# Usage: fork_test.sh <root>
# Clones TUBS-IVS/populationsim at tag v0.10.0+bs.4 into <root>/fork_<arm> with its own NUMBA_CACHE_DIR and writes
# <root>/pytest_<arm>.log (first line: the commit of the clone) and <root>/pytest_<arm>.exit.
set -uo pipefail
ROOT="$1"
UV="$HOME/.local/bin/uv"
TAG="v0.10.0+bs.4"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
for arm in old new; do
  log="$ROOT/pytest_$arm.log"
  git clone -q --depth 1 --branch "$TAG" https://github.com/TUBS-IVS/populationsim "$ROOT/fork_$arm" || exit 1
  ( cd "$ROOT/fork_$arm"
    export NUMBA_CACHE_DIR="$ROOT/numba_$arm"
    git rev-parse HEAD > "$log"
    rc=0
    PYTHONPATH="$ROOT/fork_$arm" "$UV" run --project "$ROOT/$arm" --no-sync --with pytest \
      python -m pytest tests/test_bs_balancer_fast_path.py -q -p no:cacheprovider >> "$log" 2>&1 || rc=$?
    echo "exit $rc" > "$ROOT/pytest_$arm.exit" ) &
done
wait
