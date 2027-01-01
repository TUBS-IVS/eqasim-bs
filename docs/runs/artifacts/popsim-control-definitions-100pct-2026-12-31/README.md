# Control run of the new control definitions (issue 927): two arms, eleven rules

Run folder on the run server: `~/runs/popsim_control_definitions_20261231`. `common.sh` holds every path; `CONTROL_RUN_ROOT=<folder>` moves the whole run.

## Order of commands

1. Local: `git bundle create branch.bundle <merge base with main>..feature/i927-popsim-control-definitions` (the commit must hold `donor_fit.py`).
2. Copy this folder and `branch.bundle` into the run folder (`isolated_run.py` is already there).
3. `bash setup_run.sh today && bash setup_run.sh new` (about 2 minutes each). Creates `today/` and `new/`, prints the commit and the three lines
   in which the arms differ. Starts nothing.
4. `sed -i "s/^  commit: .*/  commit: $(git -C today/eqasim-bs rev-parse HEAD)/" preregistration.yml`. From here on change no file of this folder.
5. Optional: `bash run_two_arms.sh targets-only` does the checks and the exact targets of both arms and ends.
6. `setsid nohup bash run_two_arms.sh > queue.out 2>&1 < /dev/null &`
7. `queue.log` shows the progress, `queue.exit` holds 0 or 1 at the end, `eval/verdict.txt` the table of the rules and the verdict.
   If only the evaluation failed: `bash evaluate.sh today new "$PWD/new/eqasim-bs"`.

The queue refuses to start if the arms have different commits, a checkout has local changes, `preregistration.yml` names another commit, `donor_fit`
is missing or `eval/` exists. It logs the checksums of all scripts, of `preregistration.yml` and of the cell files, waits for 34 GB of free memory, stops only its
own run below 8 GB (solved batches are kept) and starts no arm below 25 GB of free disk.

## Which file each rule reads (all rows for the whole region)

| Rule | File in `eval/` | Row |
|---|---|---|
| 1, 2 | `yardstick.csv` | `*_on`, `all`, `common`: `m1_years`, `m2_percent` |
| 3, 4 | `compare/metrics.csv` | `population`: `sizes_published`, `residents_published` |
| 5 | `group_errors_100m.csv` | `*_on`, exact targets of `today_off` for both arms: `tenure`, `tenure per km2` |
| 6 | `group_errors_100m.csv` | the same for `employed` and the five `employed: ...` bands |
| 7 | `control_errors.csv` | `*_off`, `KREIS`, summed per `family` (control groups of `braunschweig.popsim.control_groups`) |
| 8 | `compare/metrics.csv` | `homes`: `mean_age_years`, `mean_size_percent`, `sizes_published` |
| 9, 10, 11 | `donors_today.csv`, `donors_new.csv` | `region`; `judge.py` expects the shares as fractions (0 to 1) and shows percent |

`judge.py` writes `rules.csv` and the last line `VERDICT: ...`. A missing, doubled or empty row stops it. A missed rule is a result, not an error (exit 0).

## Where the arms have different controls

- `check_targets.py` runs before the first batch: every 100 m target both arms have must be the same (1e-6), and the four tenure columns must add up to the owner and renter
  counts. Only the building-type columns may exist in one arm.
- `control_coverage.csv` says for every control of every arm where it is compared. A control that only one arm has and that no rule explains stops the evaluation.
- Building type is in no comparison between the arms; the deviation from the arm's own targets is in `control_errors.csv`.
- Kreis controls: the names must be the same in both arms, the targets may differ (vocational degree). The households with minors are a 1 km control: own targets, in
  `control_errors.csv`, reported and not judged.

## Reported, not judged

`reported_trips.csv`, `reported_buildings.csv`, `reported_building_match.csv` (`reported_only.py`, limits of the measure in its head), all other rows of the tables above.

## After the run

`targets_today/` and `targets_new/` (about 0.4 GB each) are only needed for the exact targets and can go. Never commit `cells_*.parquet` or anything below an arm's `cache/`.
The checkouts are git worktrees of the shared repositories: remove them with `git worktree remove`, not by deleting the folder.
