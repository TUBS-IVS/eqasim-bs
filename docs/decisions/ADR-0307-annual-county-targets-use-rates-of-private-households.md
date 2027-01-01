# ADR-0307 · 2026-12-30 · Annual county targets use census rates of private households and published age classes

- **Status:** proposed (2026-12-30), takes effect with the merge of the change. Not validated. The census-date configurations do not use this method. For the 2025 package, [ADR-0314](ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md), decision 4, scales the employment rate (decision 1) by the relative change of insured employees per resident.
- **Related:** ADR-0137 (published employment classes and the class 15-19), ADR-0211 (student deduction). Procedure: [DATA_LAYOUT.md, "Optional annual estimates"](../population/DATA_LAYOUT.md#optional-annual-estimates). Code: `braunschweig.data.census.estimation`. Measurement: run record [annual-county-rates-2026-12-30](../runs/annual-county-rates-2026-12-30.yml).

## Context

A run on annual CleanCensus estimates needs county targets for employed persons, school degrees and vocational degrees in the target year. The county tables of the model describe the census date only. The import carries them forward with the annual population by age, which holds residents of private households only.

The first version had two defects:

1. **It divided by the wrong population.** The source workbook of the employment and degree tables leaves out persons in collective living quarters (data record `cleancensus_kreis_controls`, limitations). The measured totals agree with this: in every county the totals of the three county tables (employment status at all ages, school and vocational degrees from age 15) come close to the residents of private households in the census grid and stay further below all residents (run record, metric "Population of the county tables"). The denominator was all residents. The rate was then applied to private residents, so every target came out too low. In a year without any change the import did not return the census counts. The gap is largest at old ages, where the share of residents outside private households is highest.
2. **It mixed age classes.** The employment table publishes 60-67 and 68 and over, and 15-19 and 20-29, separately. The import used one rate for each pair, although employment differs strongly within it. When the two ages of a pair change differently, one rate gives a wrong total.

## Decision

1. **The rate stays constant** (employment in the 2025 package: amended by ADR-0314). A target is the census-date count divided by the census-date residents of private households, times the annual residents of private households, in the same county and age range. Employment has one rate per sex and published age class. The age ranges of the degrees, for both sexes together, are listed in [DATA_LAYOUT.md, "County controls"](../population/DATA_LAYOUT.md#county-controls).
2. **The census-date residents of private households are estimated by age.** The census grid counts residents outside private households only as a total per cell. The county total is distributed over sex and single age like the residents outside private households of the annual grid (all minus private residents) and subtracted from all residents. Employment (county of the cell) and education (dominant county of the 1 km square) each have their own estimate.
3. **Employment is projected per published class.** The classes are then summed to the age groups of the employment grid with the mapping of ADR-0137. The student deduction still applies once per grid group, after the projection.
4. **Counts are checked against the county's own residents.** A count above the estimated private residents of the county's own cells stops the import, for every table and also where the assignment of squares adds residents to the county. For education, that assignment can leave a county fewer residents than its own cells hold. A count above the residents left, but not above those of its own cells, is limited to the residents left. The proportions of the classes stay.
5. **The number of households with minors is annual, their split comes from the census.** The import takes only the number from the export. The split into households with one adult and with several adults is taken from the configured 1 km family table of the census. Procedure, bounds and squares without a reference: [DATA_LAYOUT.md, "Households with minors"](../population/DATA_LAYOUT.md#households-with-minors).

## Assumptions

- **ASSUMPTION (constant rates):** the rate of a county, sex and age class does not change between the census date and the target year. Changes in employment or education since then are not in the targets. The 2025 package does carry the change in employment (ADR-0314).
- **ASSUMPTION (population of the tables):** the population of the county tables equals the residents of private households of the census grid. The source defines it by collective living quarters, the grid estimates the residents outside private households, and the two need not match exactly. The school table by age (2000S-2038) is a separate source, whose population note was not checked.
- **ASSUMPTION (profile):** within a county, residents outside private households have the same profile by sex and single age at the census date as in the annual grid.
- **ASSUMPTION (class 15-19):** the class is projected with the residents aged 15 to 19, the persons it was counted among. Its target joins the group 16-29 including employed persons aged 15, as in ADR-0137.
- **ASSUMPTION (family split):** the shares of lone parents and couples among families with minors also hold for households with minors in the target year.

## Fallback and checks

A county with census residents outside private households, but none in the annual grid, has no profile. It takes the profile of all its census residents. The import counts these counties, logs a warning and writes them to `population_basis.outside_private_households_2022` of `report.json`. Limited counts are logged and written to `population_basis.counts_limited_to_residents`.

The import stops when

- the census grid has no column of residents outside private households,
- the annual grid lacks an age of all residents,
- the annual ages of private and all residents contradict each other, belong to different cells or do not add up to the residents outside private households,
- the employment table by age has nobody employed for a sex in a county,
- a count exceeds the private residents of the county's own cells (decision 4).

## Rejected

1. **Keep all residents in the denominator and apply the rate to all annual residents.** The denominator would still not be the population of the county tables, and the target would count persons the annual model does not hold.
2. **Remove the same share of residents at every age.** Their share is several times higher from age 68 than below (run record), so this would leave the rates of older residents too low and raise the others too far. It remains only as the fallback for a county without a profile.
3. **Use the totals of the county tables as denominators.** They have no single ages, so they give no rate for an age class.
4. **Set negative single ages of the estimate to zero.** The county total would no longer match the census grid. Rates only use sums over age ranges, and a range without private residents stops the import. The report counts such ages.
5. **Stop the import at every excess over the reassigned residents.** On the regional export of the run record this would stop the import at one county, although its own cells hold more private residents than the table counts.

## Limits

- The measurement shows how far the targets move, not that they are right. There is no observed table of employment or degrees for the target year in the comparison.
- The profile by age at the census date was not compared with a count, because none of the inputs holds one by county and age.
- The estimated denominators are slightly larger than the totals of the county tables (run record), so the rates may still be slightly low.
- A county whose counts are limited (decision 4) does not get its census count back in a year without change. In the measured export this concerns one county and the vocational degrees, for a very small part of the count (measures `limited_count_persons` and `limited_count_percent_of_table` in [import_checks.csv](../runs/artifacts/annual-county-rates-2026-12-30/import_checks.csv)).
- The vocational table counts nearly every private resident from age 15 (run record). Another census grid with slightly fewer of them can therefore stop the import by decision 4.
- The export also carries columns on family types. The import does not use them for the split of households with minors. Whether they describe the target year was not examined.
- The remaining ages of the school degrees (15-19 with 70 and over) and the vocational degrees (all ages from 15) still use one rate each. The objection to pooled classes applies there too. The census table of the school degrees (2000S-2038) also has age groups below 20 and from 70. Whether they are published for the eight counties was not checked.

## Consequences

- The three prepared county tables change for every export, and with them every PopulationSim run on them. **A pinned checksum of prepared annual inputs must be renewed after this change.** The prepared grids do not change.
- Most targets rise. In the region, employment from age 60 rises most. A few county targets for the ages 16 to 29 fall because of the published classes (run record).
- `county_rates` in `report.json` has new fields. `residents_2022` still counts all residents. `rate_2022` is now the count divided by `private_residents_2022`.
- The configured census grid must hold the residents outside private households, and the export the ages of all residents.
- Runs on the census date do not change. No module that a pipeline stage imports was edited, so stored stages stay valid.

## Evidence

- `tests/test_census_estimation.py`: a year without change returns every census count for both county assignments and without the fallback, hand-computed denominators and targets, each check listed under "Fallback and checks", the fallback and its count, the limit of reassigned counts, and the projection by class with the student deduction.
- [Run record](../runs/annual-county-rates-2026-12-30.yml): both versions of the import on the same regional export for 2025.
