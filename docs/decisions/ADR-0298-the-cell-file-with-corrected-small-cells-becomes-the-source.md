# ADR-0298 · 2026-12-25 · The cell file with corrected small cells becomes the source

- **Status:** accepted (owner decision of 2026-12-24). Production values: `configs/base_bs.yml`. The [PopulationSim control run](../runs/popsim-cell-file-v8-100pct-2026-12-26.yml) passed on 2026-12-27. The cell files are replaced by those of [ADR-0308](ADR-0308-cleancensus-2022-becomes-the-source-of-the-census-cells.md); the other points stay.
- **Numbering:** ADR-0295 and ADR-0297 are taken by open pull requests (checked on 2026-12-26).
- **Issue:** #864.
- **Related:** [ADR-0293](ADR-0293-denoised-census-cells-and-household-swap-become-the-default.md) (the former files, the household swap and the owner limit), [ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md) (moves the persons of cells without a household).

## Context

The cell file of ADR-0293 puts households into the wrong 100 m cells, for two reasons:

- **Suppressed households.** The census publishes no households for most cells with a few residents. The file gave most of these cells none, and their neighbours received the households instead. ADR-0204 therefore moves the residents to the neighbours.
- **Denoising.** It moved further households into cells with a small published number, above all into those with a published 3, which stands for fewer than 3 households on average.

CleanCensus corrected the first point in TUBS-IVS/cleancensus#17 and the second in TUBS-IVS/cleancensus#18. Rules, reasons and measurements: its method description, sections ["Inhabited cells without published households"](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/METHOD.md#inhabited-cells-without-published-households) and ["Household total"](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/METHOD.md#household-total).

## Decision

`cells_100m_path` and `cells_1km_path` point to the two files of the new build (names, commit and checksums: data record `zensus2022_grid_cells`). All other settings stay, among them:

- **Household swap on, owner limit off** (ADR-0293). The new file carries the owner correction as well.
- **Move of persons on** (ADR-0204). It only acts on cells whose households round to 0. A cell that the file now fills keeps its residents, so nothing is corrected twice.

## Why

- **Residents and households are now in the same cell.** Almost no small cell of the region has residents without a household any more, and the move of persons is needed far less often. Figures: run [`cell-file-v8-2026-12-25`](../runs/cell-file-v8-2026-12-25.yml).
- **The model accepts the file.** It holds every column the model reads, and the inputs of all PopulationSim batches pass the consistency checks (same run record).
- **All six conditions of the control run passed.** With the swap on, the estimated number of households in the wrong class of cells fell from 6,652 to 1,549 (limit 3,326). The regional error in persons per household fell from 4.64% to 4.15%. Mean age error rose from 2.464 to 2.506 years, within the 3% tolerance. The [run record](../runs/popsim-cell-file-v8-100pct-2026-12-26.yml) gives the ladder checks, limits and results for all four arms.
- **The six household sizes fit less closely at 100 m.** The regional weighted absolute percentage error against each file's own unrounded targets rose from 11.96% to 13.34%. This measure includes newly populated cells with fractional size targets. The mean household size check requires at least 15 published households. The [additional breakdown](../runs/artifacts/popsim-cell-file-v8-100pct-2026-12-26/size_groups.csv) attributes 94.3% of the extra absolute deviation to the 4,643 newly occupied cells. Against fixed v8 targets the regional error falls from 13.52% to 13.34%. The six-class error had no acceptance threshold.

## What the evidence does not show

- The comparison uses one draw per arm and ends after PopulationSim and income balancing. It does not measure effects on home placement, trips or MATSim.
- The households of a filled cell are the average for cells with as many residents. They are right for many such cells together, not for the single cell.

## Consequences

- ADR-0293 requires a control run with conditions fixed in advance for each later cell file. The [original conditions](../runs/artifacts/popsim-cell-file-v8-100pct-2026-12-26/preregistration.yml) are archived with the results.
- TUBS-IVS/cleancensus#18 was merged with its build commit `7541e8e` preserved.
- **Residents and household sizes of one cell contradict each other slightly more often** than with the former file, and still less often than without denoising. PopulationSim cannot meet both targets of such a cell. The [input comparison](../runs/cell-file-v8-2026-12-25.yml) gives the causes and figures.
- **The warning about persons without a household now compares them with all persons of the batch.** Before, it compared them with the persons in cells without a household. In the new file these are almost only the residents of large cells (mostly homes), who stay there on purpose, so the former rule warns in most batches although nothing is wrong. Bound: `HOUSEHOLD_LESS_PERSONS_WARN_SHARE`.
- PopulationSim solves all batches again, and every stage after it recomputes.
- The two new files must lie in `popsim/cells/` before a run. `scripts/verify_braunschweig_inputs.py` checks for them and names a missing one.
- A run made with the former files has to be validated with a checkout from before this change.

## Rejected

- **Switching off the move of persons.** Some cells still hold less than half a household, and their residents need one.
