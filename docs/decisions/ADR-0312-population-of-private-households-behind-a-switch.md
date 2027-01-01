# ADR-0312 · 2026-12-31 · A population of private households, behind a switch

- **Status:** accepted 2027-01-01. On in production for the census date by the owner's decision, with one of the 16 rules fixed beforehand not met ([Outcome](#outcome)). Off for 2025, whose grid already holds private residents only.
- **Issue:** #938.
- **Related:** [ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md) (persons of household-less cells), [ADR-0278](ADR-0278-improve-residual-home-cells-within-municipalities.md) (residual home cells), [ADR-0305](ADR-0305-regional-private-household-input-for-2025.md) (2025 input), [ADR-0059](ADR-0059-large-hh-6-validation-gap-is-donor-bound-not-weight-fixable.md) (six-member cap). Rule and valid values: `braunschweig.popsim.private_households` and `KEY_PRIVATE_HOUSEHOLDS_ONLY` in `braunschweig.popsim.stage.config_keys`.

## Context

The 100 m census cells count every resident, including those of care homes, dormitories and other accommodation outside private households. The household tables count private households only. The model builds its persons to the resident columns, so it puts the residents of homes into private households, with the travel behaviour and the cars of households that the survey does sample. The 2025 input holds private residents only (ADR-0305), so the two years do not describe the same population.

## Decision

One switch, `braunschweig.population.popsim.private_households_only`. The code default is `false`. `configs/base_bs.yml` sets `true` for every run at the census date, and `configs/overlays/bs_2025.yml` sets `false`. With `true` the stage changes the cells before any target is derived. The switch has two parts:

1. **Residents.** The share of residents outside private households leaves every resident column of a cell, the same share at every age and for both sexes. This is the resident rule of the 2025 input, chosen so that both years are built alike. The census publishes no sex per cell for these residents. [ADR-0307](ADR-0307-annual-county-targets-use-rates-of-private-households.md) rejects an equal share at every age for the rates of a whole county; here the share applies inside a 100 m cell, so the age structure of the cells with residents of homes stays in.
2. **Household sizes.** The households of a cell stay and shift between the size classes, so that the households of a municipality need exactly its private residents (`braunschweig.popsim.private_households.to_private_households`). Part 1 alone is not enough: the published household sizes need more persons than live in private households, so size and person targets would contradict each other.

The size alignment differs from the base year of the 2025 input in two points, both on purpose. It reweights the classes of every cell directly, instead of aligning the municipal sums and passing them to the cells through household membership by age. And the class "6 and more" counts as 6 persons, instead of a municipal mean above 6, because no donor household holds more (ADR-0059).

The home placement (`braunschweig.synthesis.locations.home_residuals.read_grid`) and the control validation (`braunschweig.analysis.popsim_validation.controls.keep_private_households`) read the same key, so they compare with the same residents. Without that, the residual correction of ADR-0278 would move households into the cells of homes again.

## What the model leaves out with the switch on

- The residents outside private households are not in the population, so their trips are missing. This includes residents of shelters. The stage writes `residents_outside_households_by_municipality.csv`, with which population sums can be completed.
- The general population validation against DESTATIS compares with all residents. It then shows too few of the oldest persons, on purpose.

## Known limitation: large households

Counted from five persons on, the number of large households in the region is closer to the census than before, but the persons in them are farther away. Counted from six persons on, both are farther away. A household of the largest class holds exactly six persons in the model and more in the census, and the size alignment moves households to smaller sizes. Figures and reasons are in the [run record](../runs/popsim-private-households-100pct-2027-01-01.yml), entry "Large households against the census".

## Assumptions

- **ASSUMPTION (structure):** the persons inside and outside private households of a cell have the same age and sex structure. It is known to be wrong in detail, because the residents of care homes are older and more often women than their neighbours.
- **ASSUMPTION (gap):** the gap between household sizes and private residents is spread evenly within a municipality.
- **ASSUMPTION (cause of the gap):** the household tables count household members whose main residence is elsewhere. The gap is observed; this cause is not shown.
- **ASSUMPTION (largest class):** a household of the class "6 and more" counts as 6 persons.
- **ASSUMPTION (limits of the decision rules):** the factor and floors of the limits are set, not measured (preregistration file).

## How it is judged

Three full runs up to the home placement: the switch off, the switch off with another random seed, and the switch on. The first two give the spread between equal runs and from it the limits, before any result of the third is read ([method](../codebase/notes/spread-between-equal-runs.md)). 16 rules judge the third run. They, the measures and the limits are fixed in [preregistration.yml](../runs/artifacts/popsim-private-households-100pct-2027-01-01/preregistration.yml).

## Rejected

1. **Only take the residents out.** An earlier attempt did this and was stopped before any run, because the household sizes need more persons than remain. Part 2 solves this.
2. **A group of its own for the residents of homes.** The sum of residents would stay complete, but there are no data on their addresses and behaviour, and part of them would be counted twice.
3. **A separate cell file with private residents only.** Little code, but a second file with its own checksum and upkeep, and no switch.
4. **Remove the residents of homes by age according to the official municipal table.** It would fit age and sex better per county, but the 2025 input would have to change too, and the table would no longer be an independent check.
5. **Estimate the number of residents of homes from municipal tables** instead of the column of the cell file. It comes closer to the official number, but widens the gap to the household sizes.
6. **Round household sizes and ages together.** The gain was too small for the added step.

## Consequences

- Off, the control tables, the batch signature and the population are those of before; the step report gains a section. On, PopulationSim and everything downstream recompute.
- On, the stage stops at a cell file without the column of the persons outside private households, or with nobody in it. This also refuses the 2025 grid, which already holds private residents only.
- Both years describe the same population. What still differs, and what to settle before a 2025 run is judged, is in the [note on the comparison](../codebase/notes/comparing-the-census-date-with-2025.md).
- The report of the step is the section `private_households` of `census_filtered_report.json`; `enabled` says whether the switch was on. The home placement writes the residents it leaves out into the section `residuals` of `home_cell_report.json`.

## Outcome

All three runs finished and are recorded in the [run record](../runs/popsim-private-households-100pct-2027-01-01.yml). With the switch on, the solver, the homes and the swap stayed sound, no judged measure per cell or per county group got worse beyond its limit, and both aims, the persons from 65 and the persons at their home cell, were reached. The rule on the persons of the region against their rounded target was missed; the record holds an exploratory explanation found after the verdict, which does not change it. By the fixed rule this left the decision to the owner.

On 2027-01-01 the owner accepted the missed rule on professional grounds and switched the population of private households on for the census date. The verdict of 15 of 16 stays as judged. What speaks for the switch: both years then count the same people, the persons from 65 come much closer to the only reference that enters no target, and no judged measure per cell or per county group is worse beyond chance. What stays open: the limitation on large households above, and everything beyond the home, such as trips, cars and traffic, which these runs do not measure.
