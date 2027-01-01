# ADR-0314 · 2027-01-01 · The population of 2025 is the production version for the model year 2025

- **Status:** active for `configs/overlays/bs_2025.yml`. The census date stays the standard of the scale overlays (ADR-0308).
- **Related:** [ADR-0305](ADR-0305-regional-private-household-input-for-2025.md) (the input and its review), [ADR-0307](ADR-0307-annual-county-targets-use-rates-of-private-households.md) (county targets, amended here for the 2025 package), [ADR-0312](ADR-0312-population-of-private-households-behind-a-switch.md) (private households in both years).

## Context

The input of 2025 exists since ADR-0305. Its package `8354ed9ae5e3` was synthesized up to the home on 2026-12-30 ([record](../runs/bs-2025-popsim-100pct-2026-12-30.yml)) on a census grid that did not become production. A first package on CleanCensus 2022 (`3497c2c72c92`) existed on the branch of this change only. A check of it found three problems:

- Its families contradicted the households. The share of lone parents rose from 21.7 to 24.2 percent, because families were limited in every 100 m cell on its own.
- The residents of new housing followed one network that had never seen the region, and a third of the apparent new housing had already been counted by the census.
- Everybody only grew older in place, so the student quarters of Braunschweig lost young residents. In a population with these ages, 15.2 percent of the residents of the Altes Hochschulviertel were 18 to 24 years old. At the census date it was 18.8 percent, in the register of the end of 2025 it is 19.2.

## Decision

1. The package `9b502313fc9a` replaces `8354ed9ae5e3` and is production for 31 December 2025. Its grid uses the residents per building of cleancensus, tested in all of Germany, ties new housing to the official completions, and lets people move and be replaced by others of their age ([method and test](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md)). In Braunschweig, Salzgitter and Wolfsburg, the registers by district and age up to the end of 2024 are part of it. One command of cleancensus computes it from listed inputs.
2. Families are limited per square kilometer, not per cell (`family_grid` in `braunschweig/data/census/estimation.py`). The share of lone parents is then 22.0 percent.
3. The import stops when the targets of a cell or a square contradict each other, or when the share of lone parents moves by more than one point against the census (`check_consistency`). ASSUMPTION: the true share moves by less than that within four years. No official series was looked up.
4. Employment follows the change of insured employment. The county targets use the census rates times the relative change of the rate of insured employees, that is insured employees per resident, at the place of residence from June 2022 to June 2025, by county, sex and age (table 13111-06-02-4, `braunschweig/data/census/employment_change.py`). For this package it replaces the constant rate of ADR-0307, decision 1. With constant rates, 535,784 people would be employed, 1.3 percent fewer than at the census date, because the population grows older. Insured employment rose by 0.8 percent in the same time. The target is now 546,158, after the student correction 530,857. ASSUMPTION: civil servants, the self-employed and people in marginal employment develop like insured employees of their county, sex and age. From 65 on, insured employment says little about all employed people, so the factor of the group 60 and over counts these ages with a constant rate. One factor then applies to the whole group ([details](../population/DATA_LAYOUT.md#optional-annual-estimates)).
5. The control validation refuses a run of another year unless it gets the released targets of that year (`check_target_year`). It knows them by their digests. Without the check it compared 2025 with the census.

## How it was judged

A run up to the home, compared with run b of the [private-household runs](../runs/popsim-private-households-100pct-2027-01-01.yml), same seed and settings. Eight rules were fixed before the start, and their limits were written as numbers from the targets alone. All eight rules hold. Figures: [run record](../runs/popsim-2025-home-100pct-2027-01-01.yml).

**Two runs.** In the first one (`6c55035969aa`) everybody only grew older in place. It missed one rule: no home may lie more than 100 m outside its municipality, and 25 of 560,114 did. All 25 lie in cells whose municipality in 2025 is not the one of the census. Most of them belong to areas without a municipality (gemeindefreie Gebiete), for which the input has no official population of 2025, so it counts them with their neighbour. The owner then changed the rule on 2027-01-01, knowing this result: in the 106 reviewed cells of this kind the home counts against its own cell, everywhere else against the municipality as before. Measured like this, the first run holds all eight rules. The second run, with the final ages, started under the changed rule.

**A clause that was not followed.** The rules also say that a missed rule blocks 2025 and that no second variant is reported (`on_any_rule_failure`). The second run is no answer to the miss. Its ages had been decided for their own reason, its package was bound at 18:36 and its targets were in preparation from 18:37, while the first run ended at 18:46. The owner knew of the second run when approving the changed rule at 18:53. It started at 18:57.

**An allowance that was not needed.** The limit of rule 5 adds the larger rounding error of 2025, which has more cells with few people, to 1.05 times the error of the census date. It was written in the belief that no population of 2025 could stay within 1.05 times the error alone. Both runs do, in all five groups. The closest is tenure, with 5.06 percent in the first run and 4.98 in the second, of 5.12.

**Ages.** In the population of the second run, the share of residents aged 18 to 24 is off by 0.86 percentage points per district of Braunschweig, against the register of the end of 2025. In the first run it was 1.46. The population of the census date, whose ages nobody changed, is off by 1.04. Over all ten age groups the three values are 0.78, 1.06 and 0.97. The register of 2024 by district and age took part in the calculation, the one of 2025 did not.

## Rejected

1. **The first grid with corrected families.** It was the fallback if the new one had been worse. The change of 170 districts is as good in both (34.5 and 34.5 residents of error, 60.6 if every district kept its share), but the new one does not count houses again that the census had counted, and it keeps the students.
2. **New housing in full, on top of the population that grows older.** The change of the districts would fit worse, by 3.6 residents on average (95 % interval 0.6 to 7.4).
3. **The same grid with everybody growing older in place.** It was the grid of the first run. Its ages fit worse than those of the census date.
4. **The network with the smallest error per square kilometer.** It saw the other buildings of its cell and gave residents to garages. A new garage would have counted as new housing.
5. **Constant employment rates of 2022.** They would turn an observed rise of insured employment into a fall (decision 4).

## Consequences

- Both years can be compared by cell, district and county up to the home. They are separate draws with different cells, so a household id of one year says nothing about the other. What may be compared, and how, is in the [note on the comparison](../codebase/notes/comparing-the-census-date-with-2025.md).
- Trips, cars and traffic of 2025 have not been run. Until then, do not report them.
- A new grid needs a new package, a new control run and a new record.

## Evidence

[Run record of the control run](../runs/popsim-2025-home-100pct-2027-01-01.yml), [input record](../runs/bs-2025-cleancensus-2022.yml), `configs/releases/bs-2025.json`. `tests/test_popsim_2025_verdict.py` derives the verdict again from the archived measures.
