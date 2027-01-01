# Three full runs: residents of homes out of the private households (issue 938)

Run a is the state before the switch, run a2 is run a with another random seed, run b has `braunschweig.population.popsim.private_households_only: true`.
Runs a and a2 show how much chance alone changes. From them come the limits, and run b is judged with the 16 rules of
[preregistration.yml](preregistration.yml), which also holds the formula of the limit and the definition of every measure.

Run folder on the run server: `~/runs/popsim_private_households_20270101`. `common.sh` holds every path and setting; `CONTROL_RUN_ROOT=<folder>` moves the whole run.

## Order of commands

1. Local, on the branch that holds the switch and this folder:
   `git bundle create branch.bundle $(git merge-base origin/main HEAD)..feature/i938-popsim-private-households`
2. Copy this folder, `branch.bundle` and `scripts/isolated_run.py` of the same commit into the run folder.
3. `for a in a a2 b; do bash setup_run.sh $a || break; done`. Creates `a/`, `a2/` and `b/` and starts nothing. Copies the two scripts that are used
   unchanged out of the commit: `export_exact_targets.py` (folder `popsim-swap-denoise-100pct-2026-12-22`) and `surroundings_columns.py`
   (folder `popsim-control-definitions-100pct-2026-12-31`).
4. `sed -i "s/^  commit: .*/  commit: $(git -C a/eqasim-bs rev-parse HEAD)/" preregistration.yml`. From here on change no file of this folder.
5. Optional: `bash run_three_arms.sh targets-only` does the checks and the exact targets of all runs and ends.
6. `setsid nohup bash run_three_arms.sh > queue.out 2>&1 < /dev/null &`
7. `queue.log` shows the progress, `queue.exit` holds 0 or 1 at the end, `eval/verdict.txt` the table of the rules and the verdict. After a
   stop the command of step 6 goes on where the queue ended.

The queue refuses to start if a run has another commit or local changes, `preregistration.yml` names another commit, or a script has changed since the
first start. It waits, stops and resumes as described in the head of `run_three_arms.sh`.

## Files

| File | Content |
|---|---|
| `measure_run.py` | measures one run, writes `by_area_ARM.csv`, `older_by_county_ARM.csv`, `checks_ARM.json`, `reported_ARM.csv`, `donors_ARM.csv` |
| `check_targets.py` | before the first batch: targets of a and a2 identical, those of b with other ages and the same households |
| `limits.py` | `limits.csv` (what b is judged with) and `spread.csv` (sums and spread of all measures, also the reported ones) |
| `judge.py` | the 16 rules; refuses without a `limits.csv` whose checksum is in `queue.log` |
| `official_65plus.py`, `official_65plus_by_county.csv` | persons from 65 in private households, census table 1000A-3082 (data record `zensus2022_age_sex_size`) |
| `common.sh`, `setup_run.sh`, `targets.sh`, `run_three_arms.sh` | settings, setup, exact targets, queue |
| `rehearse_queue.sh` | rehearsal of the queue with stand-ins: `bash rehearse_queue.sh NEW_FOLDER CHECKOUT` |
| `verdict.txt`, `rules.csv`, `limits.csv`, `spread.csv` | result: the 16 rules and the verdict, limits of run b, sums and spread of all measures |
| `by_area_ARM.csv`, `older_by_county_ARM.csv`, `checks_ARM.json`, `donors_ARM.csv` | result per run |
| `stage_reports.json`, `queue.txt`, `cells_sha256.txt`, `scripts_sha256.txt`, `source_ARM.yml` | stage reports, queue log, checksums of cell files and scripts, server overlays |
| `persons_total.py`, `persons_total.csv` | exploratory, written after the verdict: why the persons differ from their rounded target |
| `reported_region.py`, `reported_region.csv` | reported, not judged: region sums of `reported_ARM.csv` |
| `household_sizes.py`, `household_sizes_by_county.csv` | reported, written after the verdict: households and persons by household size against two census tables |
| `compare_inputs.py`, `compare_off_on.txt` | inputs of PopulationSim with the switch on against off |
| `input_files_base_and_off.txt` | one hash list of the inputs built by the base commit and with the switch off (byte-identical) |
| `lead_checks.txt` | checks of the cell files and inputs around the queue |

What the runs showed is in the [run record](../../popsim-private-households-100pct-2027-01-01.yml). `reported_ARM.csv` and the table per
municipality stay on the run server, because three municipalities have fewer than four households.

The spread and the limit are computed in `braunschweig/analysis/popsim_validation/run_spread.py`, tested with `judge.py` and `limits.py` in `tests/test_popsim_run_spread.py`.

## How to read spread.csv

`first` is run a, `second` run a2, everything in the unit of the measure (households, persons; mean age: years times residents). `spread` is s. A
difference between two runs below 3 s is chance. `effective_donors` is one number for the region and has a difference but no spread. The two columns per municipality
are the median and the 95th percentile of the absolute difference between a and a2.

## After the runs

Keep `a/`, `a2/`, `b/`, `targets_*/`, `exact_targets_*.parquet` and `eval/`: run b is the census-date twin of the 2025 run
([note](../../../codebase/notes/comparing-the-census-date-with-2025.md)). The folders with the assembled inputs (`inputs_*`) can go, their hash list is
`input_files_base_and_off.txt`. Never commit anything below the `cache/` of a run. The checkouts are git worktrees of the shared
repositories: remove them with `git worktree remove`, not by deleting the folder.
