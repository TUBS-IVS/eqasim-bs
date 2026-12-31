# ADR-0306 · 2026-12-30 · Whether an in-commuter has a company car depends on status, workplace and a far way to work

- **Status:** accepted (2026-12-30). The model owner approved the design with the rule of the residents; the term for the length was added while building and reported to the owner before the measurement. Not validated. Measurement on a full population: run manifest [fleet-holder-first-incommuters-2026-12-30](../runs/fleet-holder-first-incommuters-2026-12-30.yml).
- **Amends:** [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md) (its limit that in-commuters keep their former draw) and [ADR-0290](ADR-0290-household-fleet-margins.md) (one draw from the household tables for all cars of in-commuters). In these points they describe the switch off.
- **Related:** issue [#917](https://github.com/TUBS-IVS/eqasim-bs/issues/917), [ADR-0238](ADR-0238-keep-age-and-emission-packets-together.md) (the age step). State: feature record `fleet_holder_first_incommuters`. Code: `braunschweig.synthesis.incommuters.build_incommuter_fleet`, `braunschweig.synthesis.vehicles.holder_first` (`draw_commuter_holders`, `sample_per_holder`), `scripts/build_mid_commute_company_car_terms.py`.
- **Amendment 2026-12-31:** the draw of one car per in-commuter (step 4) describes the switch `fleet_car_matching_enabled` off. With it on (production) ten cars are drawn and one is taken by the length of the way to work, see [ADR-0310](ADR-0310-finished-cars-change-places-until-they-fit-the-use.md).

## Context

Household cars of residents get their holder before the car (ADR-0303). The cars of commuters from outside the region had none: one draw from the mix of all household cars of the origin district. Many of these commuters work at the listed Volkswagen sites, and about half of them drive 75 km or more to work (run manifest).

The rule of the residents does not fit them as it is. In MiD 2023 the cars driven that far to work are company cars far more often than the others (`margins` in `mid2023_company_car_commute_terms.json`). The rule comes from SrV 2023, a survey of the region, where few people drive that far, so it has no term for the length.

## Decision

With `fleet_holder_first_incommuters_enabled` on (default, production):

1. **Holder.** `other` cars are drawn first with the national share, as for residents. Whether another car is a company car follows the logit of ADR-0303 with its intercept and its terms for the economic status and the town of the workplace, plus one term for a way to work of 75 km or more. The status is that of the survey donor's household. The length is the one by which the stage already matches the survey donor ([ADR-0191](ADR-0191-incommuter-income-and-status-come-from-the-mid-donor-household-and-inkar-is-relative-to-the-national-mean.md), `_agent_commute_km`): the straight line from the home to the workplace times a detour factor.
2. **The term comes from MiD 2023**: household cars driven from home to the own workplace on a weekday, at the same status. Terms, standard errors, support, holdout and variants are in the committed file, the reasons for its form in the docstring of its builder.
3. **No term for the home and no fit of the level at run time.** No survey covers these homes, and nothing measures how many company cars these commuters have.
4. **Car.** Private and company cars are two draws from their own tables of the origin district, with the sizes of their holder, by the same function as for residents.
5. **Marques.** A company car of a person who works at a site of `fleet_site_marques.csv` takes its model series from the listed marques, with the switches of the residents.
6. **Ages.** The age step of ADR-0238 exchanges age, Euro class and vehicle type between cars of the same origin district, size, drive type and status, so that company cars become younger. The registered mix of every origin district stays.
7. **Nothing else changes.** The draw takes the same numbers from the generator of the stage as before, so persons, activities and trips stay the same.

With the switch off the stage requests the same stages and returns the same frames as before.

## Evidence

- **The size of the term is uncertain.** Its standard error is about a third of it. Few households drive that far, and their weights differ much (`terms`, `standard_errors` and `sensitivity` in the file). The holdout by households supports the term without the survey weights, not with them (`holdout`).
- **Both surveys agree where they can be compared.** For all cars of a household SrV and MiD give nearly the same term from 75 km (`region.length` against `sensitivity.all_household_cars`). SrV does not say which car was driven to work.
- **What it means for the in-commuters** of a stored full run: the expected company share with this term, without it and with the other variants is in the run manifest (`report_company_share_by_length_term.csv`).
- The tests and the run show that the draw follows its tables, not that the tables are right.

## Assumptions

All are assumptions; none is validated.

- The term of the national survey holds in the region and adds to the rule of the region.
- A term for the car driven to work fits a rule for all cars of a household. In MiD both have about the same odds on nearer ways.
- One limit at 75 km, chosen with the data in view. It stands for all longer ways.
- The effects of the workplace towns, estimated on residents, hold for commuters from outside.
- Homes outside the region have the mean home effect of the surveyed districts (0).
- Every in-commuter counts as a person with a trip to the own workplace, also one whom the simulated day keeps at home.

## Rejected

1. **The rule of the residents alone.** It ignores the length, although these commuters differ from residents in just that. Its share is in the run manifest.
2. **A lower limit, too (30 or 40 km).** MiD rises from 40 km on, but the share of the region does not before 75 km (`shape` and `region.shape`). The term would have brought a rise into the region that its own survey does not show, and the ways up to 75 km, which the rule of the region already holds, would have counted twice.
3. **A rule from MiD alone, with town effects added to it.** It needs a second intercept and second status terms, and both agree with those of the region within their errors.
4. **The holder of the survey donor.** It needs survey records at run time and knows nothing of the workplace.
5. **The age step over all origin districts together.** Company cars would become younger, but the registered mix of the origin districts would be lost.

## Limits

- **MiD knows the car of a trip only for a part of the drives to work** (selection by step: `audit`). The term rests on the drives with a known household car and a known private or company holder.
- **The ages of company cars stay above those of residents.** Many origin districts have few cars per cell of the exchange (ages per holder: run manifest).
- **The series of an in-commuter car are not matched to its age**, as before (ADR-0300). A car can have a series that was not on sale at its age.
- **Agents without a real home** have their way to work from the population center of their district.
- **Pool cars** and other vehicles outside the household stay out, and the mode of an in-commuter does not depend on the holder.
- **Students from outside** keep the default car.

## Consequences

- The cars of in-commuters change in holder, drive type, size, age and series, and with them every result that reads the fleet. The number of cars does not change.
- The setting needs `fleet_household_margins_enabled` and `fleet_powertrain_first_enabled`; a configuration that switches one of them off must switch it off, too.
- The checks of the measurement and their limits were fixed in the design before the run.
