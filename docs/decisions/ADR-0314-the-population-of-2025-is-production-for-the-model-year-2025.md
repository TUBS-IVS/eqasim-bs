# ADR-0314 · 2027-01-01 · The population of 2025 is the production version for the model year 2025

- **Status:** active for `configs/overlays/bs_2025.yml`. The census date stays the standard of the scale overlays (ADR-0308).
- **Related:** [ADR-0305](ADR-0305-regional-private-household-input-for-2025.md) (the input and its review), [ADR-0307](ADR-0307-annual-county-targets-use-rates-of-private-households.md) (county targets), [ADR-0312](ADR-0312-population-of-private-households-behind-a-switch.md) (private households in both years).

## Context

The input of 2025 existed since ADR-0305, but no population had been synthesized with it. A check of the first package (`3497c2c72c92`) found four problems. Its families contradicted the households: the share of lone parents rose from 21.7 to 24.2 percent, because families were limited in every 100 m cell on its own. The residents of new housing followed one network that had never seen the region, and a third of the apparent new housing had already been counted by the census. Everybody only grew older in place, so the student quarters of Braunschweig had lost half of their students. And one of the rules for the control run could not be met by any population of 2025, because it counted the rounding of cells with few people as an error.

## Decision

1. The package `9b502313fc9a` replaces `3497c2c72c92` and is production for 31 December 2025. Its grid uses the residents per building of cleancensus, tested in all of Germany, ties new housing to the official completions, and lets people move and be replaced by others of their age ([method and test](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md)). One command of cleancensus computes it from listed inputs.
2. Families are limited per square kilometer, not per cell (`family_grid` in `braunschweig/data/census/estimation.py`). The share of lone parents is then 22.0 percent.
3. The import stops when the targets of a cell or a square contradict each other, or when the share of lone parents moves by more than one point against the census (`check_consistency`).
4. The control validation refuses a run of another year unless it gets the targets of that year (`check_target_year`). Without them it compared 2025 with the census.

## How it was judged

A run up to the home, compared with run b of the [private-household runs](../runs/popsim-private-households-100pct-2027-01-01.yml), same seed and settings. Eight rules were fixed before the start, and their limits were written as numbers from the targets alone. All eight rules hold.

The judgement took two runs. In the first one everybody only grew older in place. It missed one rule: no home may lie more than 100 m outside its municipality, and 25 of 560,114 did. All 25 lie in cells whose municipality in 2025 is not the one of the census. Most of them belong to areas without a municipality (gemeindefreie Gebiete), for which the input has no official population of 2025, so it counts them with their neighbour. The owner then changed the rule on 2027-01-01, knowing this result: in the 106 reviewed cells of this kind the home counts against its own cell, everywhere else against the municipality as before. Measured like this, the first run holds all eight rules. The second run, with the final ages, started under the changed rule. In its population, the share of residents aged 18 to 24 is off by 0.86 percentage points per district of Braunschweig, in the first run by 1.46. Figures: [run record](../runs/popsim-2025-home-100pct-2027-01-01.yml).

## Rejected

1. **The first grid with corrected families.** It was the fallback if the new one had been worse. The change of 170 districts is as good in both (34.5 and 34.5 residents of error, 60.6 if every district kept its share), but the new one does not count houses again that the census had counted, and it keeps the students.
2. **New housing in full, on top of the population that grows older.** The change of the districts would fit worse, by 3.6 residents on average (95 % interval 0.6 to 7.4).
3. **The same grid with everybody growing older in place.** It was the grid of the first run (`6c55035969aa`). In the Altes Hochschulviertel 10 percent of its residents were 18 to 24 years old, in the register of 2025 19.
4. **The network with the smallest error per square kilometer.** It saw the other buildings of its cell and gave residents to garages. A new garage would have counted as new housing.

## Consequences

- Both years can be compared household by household up to the home. What may be compared, and how, is in the [note on the comparison](../codebase/notes/comparing-the-census-date-with-2025.md).
- Trips, cars and traffic of 2025 have not been run. Until then, do not report them.
- A new grid needs a new package, a new control run and a new record.

## Evidence

[Run record of the control run](../runs/popsim-2025-home-100pct-2027-01-01.yml), [input record](../runs/bs-2025-cleancensus-2022.yml), `configs/releases/bs-2025.json`.
