# ADR-0215 · 2026-12-02 · Suppressed municipal workplace cells are estimated from the district residual

- **Status:** active (branch `feature/i709-workplaces-2025`, default ON). Part A of umbrella issue #709; [ADR-0216](ADR-0216-the-2025-work-potentials-are-written-by-a-standalone-release-script.md) (the release script) builds on it.
- **Numbering:** ADR-0215 is the next free id; checked on 2026-12-02 in `docs/decisions`, all local and remote branches, the history of `docs/decisions` on all refs and the files of the open pull requests (highest id taken: ADR-0214).
- **Issue:** #709.
- **Numbers:** none are copied here. Priors: `docs/registry/data/svb_workplace_suppressed_cell_priors.yml`. The per-run estimates are in the ledger `suppressed_cells_ledger.csv` of the employees stage; the residuals of the 2025 workbook are pinned by `tests/test_employees_suppressed_cells.py::test_real_2025_workbook_residuals`.

## Context

The stage `braunschweig.data.census.employees` reads GENESIS 13111-01-03-5 (employees at the workplace per municipality) and hands the work gravity model its destination attraction. GENESIS withholds a few small-municipality cells (marker `.`). The reader coerced them to zero, so an active employer in such a municipality received no resident workers. The workbook does publish the Landkreis total, so the withheld cells of one Landkreis add up to a known number: the district total minus the disclosed municipal values (the residual).

## Decision

Switch `braunschweig.employees_suppressed_cells` (default **`district_residual`**; `zero` reproduces the previous reader byte-identically and does not read or check the Landkreis rows, so it raises nowhere the previous reader did not).

1. **Which cells.** A cell is suppressed when its `all_total` is exactly `.` in an in-scope 8-digit row. `-` stays a disclosed zero. A cell that is empty or not a number (neither a count nor one of the two markers) has no known count: in this mode it raises and the message names its Landkreis and AGS, because read as 0 it would move its count into the residual of the suppressed cells; mode `zero` keeps reading it as 0. A municipality listed twice after the 5-digit kreisfreie Staedte are normalised to 8 digits raises too (its rows would be summed into the disclosed sum). Both checks sit in `estimate_suppressed_cells`, so the stage and the release script of ADR-0216 apply them alike.
2. **District total.** The `all_total` of the 5-digit Landkreis row of the same workbook. Kreisfreie Staedte have no district total row and are never estimated; a `.` in one raises (no district total to take a residual from) and the message names the AGS and the way out (mode `zero` or a corrected input); pinned by `test_execute_raises_for_a_dot_cell_in_a_kreisfreie_stadt_and_names_the_way_out`.
3. **Residual.** `district total - sum of the numeric municipal values of that Landkreis`. A negative residual raises. A positive residual in a Landkreis without a suppressed cell is a warning and raises above `braunschweig.employees_max_unexplained_residual_share` (default 0.01, an ASSUMPTION: a bound, not a literature value) of the district total.
4. **Split.** The residual is split over the suppressed cells of the Landkreis in proportion to a prior count per cell, as integers by largest remainder (exact rational arithmetic); ties go to the lower AGS. A suppressed cell without a prior raises.
5. **Priors** (`eqasim-data/data/braunschweig/svb/svb_workplace_suppressed_cell_priors.csv`): the most recent published BA Gemeindeband workplace count of the cell (`prior_basis = published`). Where no value is published, an explicit assumption row (`prior_basis = assumption`): for Wagenhoff, the work-potential units of its zone times the Gifhorn ratio of employees to potential units (derivation in the `source` column of the table).
6. **Observability and bound.** Every run writes the ledger (one row per suppressed cell: district total, disclosed sum, residual, prior, share, estimate), logs `suppressed municipal cells: <n>/<rows> rows estimated, estimated weight ... (<share>%)`, writes the stage report `employees_report.json` in both modes (rows read and dropped by each step, `-` rows kept as zero, `.` cells found, cells estimated with their weight and share, coercions, the AGS merge), and raises when the estimated weight exceeds `braunschweig.employees_max_estimated_weight_share` (default 0.02, an ASSUMPTION: a bound on how much of the attraction vector may rest on estimates, not a literature value) of the in-scope total.

## ASSUMPTION

The relative size of the suppressed cells within a Landkreis equals the relative size of their last published workplace counts. The level is not assumed: the district residual fixes it exactly. The estimates are **model inputs, not published statistics**; they must never be quoted as BA or GENESIS figures. The priors are older than the workbook (the published rows are from June 2024, the workbook from June 2025), and the Wagenhoff prior is an assumption. The reason the priors are of June 2024: the June 2025 release of the BA Gemeindeband (dataset record `docs/registry/data/ba_gemband.yml`, local file only; the record names the file that was read, its hash and the reading date) withholds the workplace count (sheet `Gemeindedaten`, column `Arbeitsort`, marker `*`) of the same five municipalities that the GENESIS workbook suppresses (Tappenbeck, Wagenhoff, Danndorf, Mariental, Querenhorst), so June 2024 is the newest release with a published count for four of them, and none of the two releases read has one for Wagenhoff. The Wagenhoff prior is therefore derived from the building work potential of its zone (times the Gifhorn ratio of employees to potential units), the quantity the rejected option below calls circular for setting the zone mass: here it sets only the share of one small cell inside the Gifhorn residual, whose level the district total fixes, so the circularity is confined to that share and stated as an assumption. The search for a published Wagenhoff value stopped at the June 2024 release, where its cell is suppressed as well: earlier releases would need further downloads that the owner has not approved (details in the priors record).

## Rejected options

- **Keep zero.** Leaves the municipality without resident workers although the Landkreis total proves it holds jobs; this is the defect that opened #709.
- **Equal split over the suppressed cells.** The priors table itself shows that the cells differ by orders of magnitude within one Landkreis (values: the priors table, record `svb_workplace_suppressed_cell_priors`), so an equal share would badly over-weight the small cells. This is a reading of the priors table, not a backtest.
- **Split by the building work potential.** The work potentials are the quantity part B of #709 distributes inside the zone mass; using them to set that mass would make the later check against the workbook circular. Not measured; a reasoning-based choice.
- **Carry the June 2024 BA values forward unchanged.** Ignores the exact information in the 2025 district total: the estimate would not add up to the published Landkreis.

## Consequences

- **Results change by decision** (default ON): the destination attraction of the affected municipalities rises from zero; the stage caches recompute once (the new config keys and the new validation token enter its hash; the token covers the estimator source and the content of the workbook and, in mode `district_residual`, of the priors table, see `employees.validate`). OFF (`zero`) is byte-identical to the previous reader (`test_execute_zero_mode_is_byte_identical_to_the_previous_reader`).
- The priors table is a committed data file; its source workbook (with hash), the reading and the Wagenhoff assumption are stated in its record.
- Not covered: suppressed cells of the Landkreise outside the two Landkreise that currently have them are handled by the same rule but need a prior row first (the stage raises and names the AGS).

## Evidence

Tests `tests/test_employees_suppressed_cells.py`, `tests/test_employees_ags_merge.py`. No run manifest: this is an input-reader change; the effect on the gravity model is not measured here.
