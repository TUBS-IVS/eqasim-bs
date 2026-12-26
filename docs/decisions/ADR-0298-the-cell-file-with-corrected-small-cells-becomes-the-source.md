# ADR-0298 · 2026-12-25 · The cell file with corrected small cells becomes the source

- **Status:** accepted (owner decision of 2026-12-24). Production values: `configs/base_bs.yml`. **Condition of the merge: a passed control run of PopulationSim** (see Consequences).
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

## What the evidence does not show

- The run record compares files and solver inputs. How well the finished population meets its targets, and how the home placement reacts to the changed households and dwellings, is not measured.
- The households of a filled cell are the average for cells with as many residents. They are right for many such cells together, not for the single cell.

## Consequences

- **This change is merged only after a passed control run of PopulationSim**, with its conditions fixed beforehand. ADR-0293 asks for it with every later file. The run record of the control run is linked here before the merge.
- **TUBS-IVS/cleancensus#18 is merged before this change**, with a merge commit, so that the build commit named in the data record stays reachable from `main` there.
- **Residents and household sizes of one cell contradict each other slightly more often** than with the former file, and still less often than without denoising. PopulationSim cannot meet both targets of such a cell. Causes and figures: same run record.
- **The warning about persons without a household now compares them with all persons of the batch.** Before, it compared them with the persons in cells without a household. In the new file these are almost only the residents of large cells (mostly homes), who stay there on purpose, so the former rule warns in most batches although nothing is wrong. Bound: `HOUSEHOLD_LESS_PERSONS_WARN_SHARE`.
- PopulationSim solves all batches again, and every stage after it recomputes.
- The two new files must lie in `popsim/cells/` before a run. `scripts/verify_braunschweig_inputs.py` checks for them and names a missing one.
- A run made with the former files has to be validated with a checkout from before this change.

## Rejected

- **Switching off the move of persons.** Some cells still hold less than half a household, and their residents need one.
