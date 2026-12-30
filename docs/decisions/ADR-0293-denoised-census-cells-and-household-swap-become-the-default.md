# ADR-0293 · 2026-12-24 · Denoised census cells and the household swap become the default together

- **Status:** accepted (owner decision of 2026-12-23, confirmed on 2026-12-24 after the control run). Production values: `configs/base_bs.yml`. The cell files of point 1 are replaced by those of [ADR-0298](ADR-0298-the-cell-file-with-corrected-small-cells-becomes-the-source.md); the other points stay.
- **Numbering:** ADR-0290 and ADR-0291 are taken by a fleet branch, ADR-0292 by main (checked across all branches and worktrees on 2026-12-24).
- **Issue:** #864.
- **Related:** [ADR-0282](ADR-0282-swap-whole-households-between-100-m-cells-after-populationsim.md) (the swap itself), [ADR-0202](ADR-0202-owner-targets-are-limited-to-the-dwellings-the-owner-quote-covers.md) (owner limit, now off), [ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md) (person move, unchanged).

## Context

The 100 m targets of PopulationSim come from the cell file that CleanCensus prepares. The published counts of small cells carry the noise of the census disclosure control, and the file used so far passes this noise on as targets. CleanCensus can now estimate the ages and households of a cell from all published tables of that cell (its optional denoising), and it corrected several tables on the way, among them owners and renters. Separately, the household swap of ADR-0282 was built but left off until a comparison run had shown what it does and with which targets.

## Decision

Three settings change in one step:

1. **Cell files:** `cells_100m_path` and `cells_1km_path` point to the denoised files of one CleanCensus build. Names, commit and checksums: data record `zensus2022_grid_cells`.
2. **Household swap on:** `braunschweig.population.popsim.household_swap: true`.
3. **Owner limit off:** `braunschweig.population.popsim.tenure_owner_limited_to_dwellings: false`.

The previous files stay where they are under their old names.

## Why

- **The two parts help each other.** Against a run with the new CleanCensus corrections but without denoising and swap, both together met all five conditions fixed before the comparison. Denoising alone missed the condition on the mean age; the swap alone met them on the four judged batches, but stayed below the 20 % bound in the whole region. Figures and rule: run [`popsim-swap-denoise-100pct-2026-12-22`](../runs/popsim-swap-denoise-100pct-2026-12-22.yml).
- **The gain holds with the final file.** The control run with the delivered file met the same conditions and the bound set for it beforehand: run [`popsim-swap-denoise-final-file-100pct-2026-12-23`](../runs/popsim-swap-denoise-final-file-100pct-2026-12-23.yml).
- **The owner limit has to go off at the same moment.** CleanCensus applies the rule of ADR-0202 itself since TUBS-IVS/cleancensus#7. Applied again in the stage, the rule would lower the owners a second time. The opposite combination, the previous file with the limit off, brings back the targets ADR-0202 repaired. A test on the composed production config holds file and switch together. It cannot see a local overlay: one that sets `cells_100m_path` to a previous file must also set the owner limit to true, and the stage does not check this.
- **Both files from one build.** The control run read the new 100 m file with the previous 1 km file. The model reads only the household total and the families with children under 18 from the 1 km file (`minor_child_targets.SQUARE_COLUMNS`), and these columns are identical in both 1 km files (`one_km_file_comparison.csv` of the control run), so the change of the 1 km file does not leave the tested state.

## What the evidence does not show

- The check compares with published census values that are perturbed themselves, and the age bands derived from the same census are targets. It is not a validation of behaviour (ADR-0282, "What the judgement can show").
- One random draw per arm. The control run used the model state of the comparison; targets changed on main since then (for example cars and bicycles, #868) are not in it. **No production run with the new defaults exists yet.**
- The output was judged after the PopulationSim stage. The home placement, the residual home placement of ADR-0278, trips and MATSim were not part of these runs. The home steps read the same key and therefore the same file as the swap.
- **The home placement gets changed inputs.** It reads buildings by type, dwellings by type and occupied dwellings of a cell (`cell_building_signals.HOME_SIGNAL_COLUMNS`), and the dwelling slots built from them also weight private visits. The new file changes these columns, and its buildings by type are estimates completed from the dwellings of the cell (limitations in the data record `zensus2022_grid_cells`), so a better match between building and dwelling types is no evidence of agreement with the census. For buildings by type and occupied dwellings against the file of the comparison see `cell_file_comparison.csv` of the control run. Replays of the home placement alone, among them two with the populations of the control run, are in run [`home-building-table-2026-12-23`](../runs/home-building-table-2026-12-23.yml); they are no full run. A shift of building types, home addresses or visit weights in the first production run can therefore come from the file and not only from the swap.
- Some fits get worse: building type on the judged batches, and employed persons against the rounded targets of the solver (both in the run records).

## Consequences

- PopulationSim solves all batches again, and every stage after it recomputes.
- The two new files must lie in `popsim/cells/` before a run. `scripts/verify_braunschweig_inputs.py` checks for them and names a missing one.
- The control-fit validation (`braunschweig.analysis.popsim_validation`) reads the new files and expects the owner limit off. A run made with the previous files has to be validated with a checkout from before this change.
- In the first production run, compare `home_cell_report.json` and the fallback rates of the home placement with the previous run. **Done on 2026-12-26** on a full population without MATSim: none of the compared rates got worse (run [`far-commuter-factors-100pct-2026-12-26`](../runs/far-commuter-factors-100pct-2026-12-26.yml)).
- The rule of ADR-0202 stays in the code for a cell file without the correction.
- CleanCensus is being extended further. A later file gets its own version name, its own control run and a new entry in the data record.

## Rejected

- **Only one of the two parts.** See "Why".
- **Overwriting the previous file under its old name.** Two different target sets would share one name, and no config would show which one a run had used.
- **Waiting for the next CleanCensus steps.** They need their own control run in any case. The owner chose to use the checked gain now.
