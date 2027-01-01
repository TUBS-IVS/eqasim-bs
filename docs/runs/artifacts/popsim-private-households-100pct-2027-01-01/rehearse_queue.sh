#!/bin/bash
# Rehearsal of run_three_arms.sh with stand-ins for isolated_run.py, the targets export and the measuring (a few minutes, no data needed).
#     bash rehearse_queue.sh NEW_FOLDER CHECKOUT        CHECKOUT: an eqasim-bs code folder with run_spread.py
# Real are the queue, common.sh, limits.py and judge.py. Three cases, each in its own folder below NEW_FOLDER:
# memory   b ends first; when memory gets short the run started last is stopped and resumed; the verdict comes after the limits
# failure  a2 fails: the others end, the queue stops with a clear line; the next start repeats only a2 and reaches the verdict
# changed  a script was changed after the first start: the queue refuses
set -eu
HERE=$(dirname "$(readlink -f "$0")"); TOP=$(readlink -m "$1"); CODE=$(readlink -f "$2")
[ ! -e "$TOP" ] || { echo "$TOP exists already"; exit 1; }
mkdir -p "$TOP"

prepare() {  # $1 case; the plan of a run is "seconds exit-code" per attempt, one line each
  local r=$TOP/$1 a f
  mkdir -p "$r/seed/docs"
  cp "$HERE"/{common.sh,run_three_arms.sh,setup_run.sh,limits.py,judge.py,official_65plus_by_county.csv} "$r/"
  for f in surroundings_columns.py export_exact_targets.py; do echo "# stand-in" > "$r/$f"; done
  cat > "$r/rehearsal_settings.sh" <<'SET'
MEMINFO=$R/meminfo; POLL_S=1; START_GAP_S=3; START_LOOKS=1; DISK_GB=1
CELLS_100M=$R/cells; CELLS_1KM=$R/cells; PUBLISHED=$R/cells
SET
  echo "MemAvailable: 83886080 kB" > "$r/meminfo"; echo cells > "$r/cells"
  for f in braunschweig/__init__.py braunschweig/analysis/__init__.py braunschweig/analysis/popsim_validation/__init__.py braunschweig/analysis/popsim_validation/run_spread.py; do
    mkdir -p "$r/seed/$(dirname "$f")"; if [ -f "$CODE/$f" ]; then cp "$CODE/$f" "$r/seed/$f"; else : > "$r/seed/$f"; fi
  done
  echo "eqasim-data/" > "$r/seed/.gitignore"
  git -C "$r/seed" init -q; git -C "$r/seed" add .gitignore braunschweig; git -C "$r/seed" -c user.name=rehearsal -c user.email=rehearsal@localhost commit -qm "stand-in"
  for a in a a2 b; do
    mkdir -p "$r/$a/cache" "$r/$a/logs"; git clone -q "$r/seed" "$r/$a/eqasim-bs"; echo "{}" > "$r/$a/run.json"; echo "run: $a" > "$r/source_$a.yml"
  done
  printf 'repository:\n  commit: %s\n' "$(git -C "$r/seed" rev-parse HEAD)" > "$r/preregistration.yml"
  cat > "$r/targets.sh" <<'SH'
#!/bin/bash
source "$(dirname "$(readlink -f "$0")")/common.sh"; X=$R/targets_$1/cache; mkdir -p "$X"; sleep 1
touch "$X"/{pipeline.json,braunschweig.data.x__1.p,braunschweig.popsim.completed_donor__1.p,data.spatial.x__1.p,eqasim_common.x__1.p}
"$P" -c 'import sys, pandas as pd; pd.DataFrame({"ZENSUS100m": ["c1"], "M_AGE_0_9_agg": [1.0]}).to_parquet(sys.argv[1])' "$R/exact_targets_$1.parquet"
SH
  cat > "$r/check_targets.py" <<'PY'
import pandas as pd
def read(path): return pd.read_parquet(path).set_index("ZENSUS100m")
def differences(first, second): return [] if first.equals(second) else ["different"]
if __name__ == "__main__": print("stand-in for the check of the targets")
PY
  cat > "$r/isolated_run.py" <<'PY'
import json, subprocess, sys, time
from pathlib import Path
command, run = sys.argv[1], Path(sys.argv[2])
if command == "gate":
    time.sleep(1); print("  STALE braunschweig.popsim.stage")
elif command == "launch":
    record = json.loads((run / "run.json").read_text()); launches = record.setdefault("launches", [])
    plan = (run / "plan").read_text().strip().split("\n"); seconds, code = plan[min(len(launches), len(plan) - 1)].split()
    script = f"""for i in $(seq 1 60); do d=eqasim-bs/eqasim-data/popsim_work_allfeat_opt/batch_$i/output; mkdir -p $d; [ -f $d/final_expanded_household_ids.csv ] || {{ sleep {float(seconds) / 60:.3f}; touch $d/final_expanded_household_ids.csv; }}; done
[ {code} != 0 ] || touch cache/braunschweig.synthesis.locations.home_cell__1.p; echo "exit={code} end=now"; exit {code}"""
    with open(run / "logs" / f"run_{len(launches)}.log", "w") as log:
        process = subprocess.Popen(["setsid", "bash", "-c", script], cwd=run, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
    launches.append({"pid": process.pid}); (run / "run.json").write_text(json.dumps(record))
else:
    print("stand-in status")
PY
  cat > "$r/measure_run.py" <<'PY'
import json, re, sys
from pathlib import Path
run, common, own, cells, published, official, out, arm = sys.argv[1:]
root, out = Path(out).parent, Path(out); sys.path.insert(0, str(root))
import judge, pandas as pd
if arm == "b" and not re.search(r"sha256 limits\.csv", (root / "queue.log").read_text()):
    sys.exit("run b was opened before the limits were fixed")
better = 0.5 if arm == "b" else 1.0
rows = [dict(measure=m, area=i, error=(20 + (i % 2 if arm == "a2" else 0)) * better, reference=100) for r in judge.AREA_MEASURES.values() for m in r for i in range(60)]
pd.DataFrame(rows).to_csv(out / f"by_area_{arm}.csv", index=False)
pd.DataFrame({"county": [f"0310{i}" for i in range(8)], "persons_65plus": 1000 + int(100 * better) - (better < 1), "official_65plus": 1000}).to_csv(out / f"older_by_county_{arm}.csv", index=False)
pd.DataFrame([dict(measure="municipality_persons", area=i, error=10.0, reference=0) for i in range(3)]).to_csv(out / f"reported_{arm}.csv", index=False)
(out / f"checks_{arm}.json").write_text(json.dumps(dict(areas_solved=60, areas_unknown=0, replacement_solutions=0, cells_with_another_number_of_households=0,
    persons=1000, persons_rounded_target=1000, households_lost_or_doubled={"x": 0}, persons_lost_or_doubled={"x": 0}, households_in_another_municipality={"x": 0},
    swap_square_sums_changed=0, swap_county_sums_changed=0, cells_with_homes_and_no_household=92, persons_at_home_in_these_cells=0 if arm == "b" else 7000)))
PY
}
queue() { local code=0; CONTROL_RUN_ROOT=$TOP/$1 bash "$TOP/$1/run_three_arms.sh" > "$TOP/$1/queue.out" 2>&1 || code=$?; echo "$1: exit $code"; }
expect() { if grep -qE "$2" "$TOP/$1/queue.log"; then echo "  ok: $3"; else echo "  MISSING in $1/queue.log: $3"; wrong=1; fi; }
# "first pattern comes before second pattern" in the log
before() { local x y; x=$(grep -nE -m1 "$2" "$TOP/$1/queue.log" | cut -d: -f1); y=$(grep -nE -m1 "$3" "$TOP/$1/queue.log" | cut -d: -f1)
  if [ -n "$x" ] && [ -n "$y" ] && [ "$x" -lt "$y" ]; then echo "  ok: $4"; else echo "  WRONG ORDER in $1/queue.log: $4"; wrong=1; fi; }
wrong=0

prepare memory; echo "40 0" > "$TOP/memory/a/plan"; echo "45 0" > "$TOP/memory/a2/plan"; echo "12 0" > "$TOP/memory/b/plan"
( until grep -q "launch b, attempt 1" "$TOP/memory/queue.log" 2>/dev/null; do sleep 0.3; done; sleep 3
  echo "MemAvailable: 5242880 kB" > "$TOP/memory/meminfo"
  until grep -q "is stopped and resumed" "$TOP/memory/queue.log"; do sleep 0.3; done; echo "MemAvailable: 62914560 kB" > "$TOP/memory/meminfo" ) &
queue memory
expect memory "run b is stopped and resumed later" "the run started last is stopped when memory is short"
expect memory "launch b, attempt 2" "it is resumed"
before memory "run b done" "run a done" "b ends first"
before memory "sha256 limits.csv" "measuring b" "b is measured after the checksum of the limits"
expect memory "VERDICT: all 16 rules hold" "the verdict is reached"

prepare failure; echo "12 0" > "$TOP/failure/a/plan"; printf '3 1\n3 0' > "$TOP/failure/a2/plan"; echo "8 0" > "$TOP/failure/b/plan"
queue failure
expect failure "FAILED: run a2" "the failure is named"
expect failure "STOP: failed: a2" "the queue stops with a clear line"
before failure "run a done" "STOP" "the other runs end first"
if grep -q "measuring" "$TOP/failure/queue.log"; then echo "  WRONG: something was measured without a2"; wrong=1; else echo "  ok: nothing is measured without a2"; fi
queue failure
expect failure "run a is done already" "the second start keeps finished runs"
expect failure "VERDICT" "and reaches the verdict"

prepare changed; for a in a a2 b; do echo "1 0" > "$TOP/changed/$a/plan"; done
CONTROL_RUN_ROOT=$TOP/changed bash "$TOP/changed/run_three_arms.sh" targets-only > "$TOP/changed/queue.out" 2>&1; echo "# changed" >> "$TOP/changed/judge.py"
queue changed
expect changed "STOP: a script or preregistration.yml changed" "a changed script is refused"
[ $wrong = 0 ] && echo "rehearsal passed" || { echo "rehearsal FAILED"; exit 1; }
