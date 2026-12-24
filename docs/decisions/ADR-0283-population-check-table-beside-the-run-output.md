# ADR-0283 · 2026-12-22 · Write a population check table beside the run output

- **Status:** accepted (owner decision of 2026-12-22). The checks that read the table have not yet run unattended in a complete 100 % run; that stays open until the next such run (issue #771 stays open). This ADR states no validation result.
- **Related:** [ADR-0282](ADR-0282-swap-whole-households-between-100-m-cells-after-populationsim.md) (the regional key of the table is the final PopulationSim cell, joined after the household swap), [ADR-0031](ADR-0031-mid-population-validation-reporting.md) (population validation). State: feature record `population_validation`, stage record `synthesis.output`. Code: `braunschweig.population.check_attributes`.

## Context

The PopulationSim validation compares a finished population with the targets of its controls. In the production output, `persons.csv` lacks the person attributes of several controls: household type (`hh_type5`), building type (`building_type_3class`), activity status (`P_TAET`), school and vocational degree (`bildung1`, `bildung2`) and the regional key of the PopulationSim cell (`RegionalSchlussel_ARS`). Household size and housing tenure are not in `persons.csv` either. In the launcher log of a 100 % run (5 December 2026) seven comparisons and the student fit were therefore skipped, and the report still looked like a control validation. These attributes exist only in the synthesis cache (`synthesis.population.enriched`), which is gone after a cleanup.

A 100 % population is the basis for calibrating the work and school distances against SrV 2023, and the owner must be able to show that it was built as intended. Every comparison with the targets has to be computed, and a comparison that is not computed has to be named in the report.

## Decision

1. **Separate table.** `braunschweig.synthesis.commute_day.output_day` writes `<prefix>population_check_attributes.parquet` in the output folder, from the enriched persons it already holds, right after the vendored writer: `person_id`, `household_id` and the six columns above (`braunschweig.population.check_attributes`). Switch `braunschweig.population_check_table.enabled`, default true; false writes nothing and leaves every other output byte-identical. The simulated plans do not change, and neither does `persons.csv`.
2. **Reader.** The PopulationSim validation and the student fit join the table, and the household columns of `households.csv`, onto the persons. The geo export and the other checks keep the plain persons table. Persons and households of the table must match `persons.csv`, else the reader raises.
3. **Coverage is reported.** Both validations write `control_coverage.csv`, a `control_coverage` block in `report.json` and, under the header of `summary.md`, the share of measured controls with each unmeasured control and its reason. Controls without a target are descriptive and not counted. A control that has rows but persons with an empty value in a column it reads (an empty `P_TAET` is classed as not employed) still counts as measured; it is named too, with the number and share of those persons (`persons_with_empty_values`, `empty_values` in `report.json`, one line in `summary.md`, a WARNING in the log). The count exists for controls that declare their person columns, which are all PopulationSim controls; the controls of the general validation declare none and are reported as not checked (`empty_values_not_checked`, a blank in the CSV, never a 0).
4. **The suite names gaps and never aborts.** `braunschweig.analysis.analysis_suite` adds `popsim_validation.controls` to `failed` (the PopulationSim validation is expected to measure every control of its registry) and `population_validation.controls` to `skipped` (the general validation has gaps that depend on the source), for unmeasured controls and for controls measured with empty values (a control that is not measured is named once, as not measured; "not checked" alone adds no entry). Both analyses stay in `ran`.
5. **Data protection.** The table holds MiD answer codes, as the internal persons frame does, but no `H_ID` / `P_ID` and no `source_*` column. It belongs in the run archive and is left out when a population is handed on ([POPSIM_IDS](../population/POPSIM_IDS.md), "Data-protection design").

## Why

- **Why Parquet.** `RegionalSchlussel_ARS` is a text key with a leading zero that a CSV round trip would lose, so the table is always Parquet, whatever `output_formats` says. It is also small: about 16 MB for all eight columns of a 100 % population of 1,129,537 persons (measured 2026-12-22 on a population of 19 December).
- **Why household size and tenure are not repeated.** They are household attributes and `households.csv` already holds them; the reader takes them from there. One fact, one file.
- **Why ids alone do not prove the same population.** The ids of the synthesis are row numbers (`synthesis.population.sampled`), so a table of an earlier run matches the persons of a new run by id and would attach the old attributes unnoticed. The writer stage therefore deletes a table of that name left in the output folder before any writer runs, whatever the switch says (`remove_leftover_check_table`); the folder holds the table of this run or none, also when a writer fails. The reader compares the table with `persons.csv`: the same person ids, each once, and the same household for every person. Remaining limit: a table copied into the folder by hand, or a `persons.csv` replaced without running the stage, is not detected beyond that household check, and a stale table can agree on ids and households.
- **The production writer covers this; `popsim_open` does not.** The table is written by `braunschweig.synthesis.commute_day.output_day`, the production writer of the PopulationSim route. The `popsim_open` output resolves to the upstream `synthesis.output` and does not write it, so that route keeps naming its controls as not measured.

## Rejected

1. **The columns in `persons.csv`.** Simple, but the file grows by roughly half (154 MB; about 74 bytes per person for all eight columns) and MiD answer codes enter the table that is handed on.
2. **Reading the columns from the synthesis cache.** No output change, but the checks depend on the cache, which was already gone for the run of 5 December when this was checked on 2026-12-22.

## Consequences

- A new file per run, about 16 MB at 100 % (less for six columns); no change to `persons.csv`, `households.csv` or the simulated plans.
- An archive written before this change has no table: the reader logs a warning and uses the household columns; the other controls are named as not measured.
- Anything that hands on a population (a publication or a data release) must exclude the table.

## Open points

- That the suite measures every control unattended in a complete 100 % run is unproven until the next such run.
- Shown on two existing 100 % populations with read-only sources, one without the table and one with it; the figures are in the run manifest ([`population-check-table-i771-2026-12-22`](../runs/population-check-table-i771-2026-12-22.yml)).
- What that check does not show: its files were rebuilt from the cache and not written by the output stage in a run, its diary trips are from before the reporting-day steps, so its student values are not a result, and a fit against targets that steered the synthesis is not an independent validation.
- The choice of Parquet, of the key name and of the failed/skipped split are builder decisions inside the owner's choice of a separate table.
