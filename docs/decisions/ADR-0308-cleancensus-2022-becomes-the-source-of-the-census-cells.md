# ADR-0308 · 2026-12-31 · CleanCensus 2022 becomes the source of the census cells

- **Status:** accepted (owner decision of 2026-12-31: the new version replaces v8 if it passes the control run). Production values: `configs/base_bs.yml`. The [control run](../runs/popsim-cell-file-2022-100pct-2026-12-31.yml) passed on 2026-12-31.
- **Numbering:** next free id after ADR-0307 (checked across all branches and worktrees on 2026-12-31).
- **Issue:** #864.
- **Related:** [ADR-0298](ADR-0298-the-cell-file-with-corrected-small-cells-becomes-the-source.md) (the former files), [ADR-0293](ADR-0293-denoised-census-cells-and-household-swap-become-the-default.md) (denoised files, household swap, owner limit), [ADR-0301](ADR-0301-preserve-household-counts-in-the-100-m-grid.md) (household counts per cell).

## Context

In many 100 m cells of the v8 files, the household sizes need more residents than the cell has. PopulationSim cannot meet both targets of such a cell. CleanCensus v10 removed most of these contradictions, but it moved the household sizes and the ages of the finished population too far from the census. It missed its [control run](../runs/popsim-cell-file-v10-100pct-2026-12-30.yml), and production stayed on v8.

CleanCensus 2022 is the last version for the census date. It is built from v8 and differs from it in two points:

- **Household sizes:** the same reconciliation as in v10, but every published size holds the result near itself, gaps that the census noise alone can explain stay, and the step goes three quarters of the way.
- **Ages of the cells:** the census table of eleven age groups, unused at 100 m so far, enters as a second measurement.

Rules, reasons and measurements: its [design note](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/superpowers/specs/2026-12-31-cleancensus-2022-design.md).

## Decision

`cells_100m_path` and `cells_1km_path` point to `cleancensus_2022_100m.parquet` and `cleancensus_2022_1km.parquet` (commit, upstream names and checksums: data record `zensus2022_grid_cells`). All other settings stay, among them the household swap, the preserved household counts, the move of persons and the owner limit, which stays off.

**The name carries no version number**, because this is the finished version for the census date. A build with other values gets another name, as before.

## Why

- **All ten conditions of the control run hold.** They are those of the v10 run and were fixed in writing before the start. Figures: run record.
- **The benefit has no such price as in v10.** The residents per cell and the persons per household come closer to the census with both versions, with v10 even more. With v10, however, the ages and the published household sizes moved away. With the new file, the ages come closer, and the sizes keep their distance as a whole (see below for what this does not show).
- **The choice does not rest on the region alone.** The strength of the household step was chosen after seeing regional figures. The national file was then judged outside the region against the published mean age, which is no input of any step ([CleanCensus release notes](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/RELEASES.md)).

## What the evidence does not show

- One draw per arm, up to the home placement. Effects on trips and MATSim are not measured.
- Closer to the published counts is not the same as closer to the truth, since the census alters them.
- The household sizes themselves are not shown to be closer. The gain against the published table rests on the classes that it leaves blank; where it states a number, the deviation grows slightly (run record).
- The household statistics of the city, the only reference from outside the grid, show no difference between the files in either direction.
- A few measures get slightly worse within their limits: building types, employed persons, two-person households and, after the home placement, the households per cell (run record).

## Consequences

- PopulationSim solves all batches again, and every stage after it recomputes. The two new files must lie in `popsim/cells/` before a run; `scripts/verify_braunschweig_inputs.py` names a missing one.
- The 1 km file is unchanged (data record). It gets the new name so that both paths name one release.
- A run made with the v8 files has to be validated with a checkout from before this change.
- Further changes of the cell file for the census date are not planned.
- **The configuration for 2025 does not change.** `configs/overlays/bs_2025.yml` reads its own files. Their basis is still v10 ([ADR-0305](ADR-0305-regional-private-household-input-for-2025.md#interim-basis)).

## Rejected

- **v10**, see Context.
- **Keeping the names of v8.** Two sets of targets would share one name (ADR-0293).
- **Age in five-year groups at 100 m** and the **2011 census grid** as further inputs: hardly any gain (design note).
