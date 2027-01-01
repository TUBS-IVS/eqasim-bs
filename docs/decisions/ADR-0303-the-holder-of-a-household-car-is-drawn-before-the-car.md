# ADR-0303 · 2026-12-30 · The holder of a household car is drawn before the car

- **Status:** accepted (2026-12-30, design approved by the model owner). Not validated. Measurement on a full population: run manifest [fleet-holder-first-residents-2026-12-30](../runs/fleet-holder-first-residents-2026-12-30.yml).
- **Amends:** [ADR-0250](ADR-0250-household-car-holder-and-registration-exposure.md) (holder after the car, from drive type, size, economic status and area), [ADR-0300](ADR-0300-cars-near-the-registered-proportions.md) (the matching of model series to ages gets a further key, `marque_group`), [ADR-0223](ADR-0223-regular-work-locations-are-a-sink-register-beside-the-day-assignment.md) (the register is no longer a pure sink) and [ADR-0290](ADR-0290-household-fleet-margins.md) (one draw from the household tables for all household cars). All keep their text and describe the switch off.
- **Amendment 2026-12-30:** the assumption below that company cars follow the 5 km grid factor no longer applies in Braunschweig and Wolfsburg, where no household car gets it, see [ADR-0304](ADR-0304-a-district-keeps-its-drive-types-after-the-place-factors.md).
- **Amendment 2026-12-30:** the limit below that in-commuters keep their former draw describes the switch `fleet_holder_first_incommuters_enabled` off. With it on (production) the holder of their cars is drawn first, too, see [ADR-0306](ADR-0306-company-cars-of-in-commuters-depend-on-the-way-to-work.md).
- **Amendment 2026-12-31:** point 4 (the other cars go to the adults without a company car in the order of the former owner rule, oldest first) and point 7 (the car an owner drives) describe the switch `fleet_car_matching_enabled` off. With it on (production) private cars go to the longest day first, see [ADR-0310](ADR-0310-finished-cars-change-places-until-they-fit-the-use.md).
- **Related:** Issue [#910](https://github.com/TUBS-IVS/eqasim-bs/issues/910). State: feature records `fleet_holder_first` and `fleet_site_marques`. Code: `braunschweig.synthesis.vehicles.holder_first`, `braunschweig.synthesis.vehicles.cars.household`, `scripts/build_srv_company_car_rule.py`, `scripts/build_mid_segment_by_holder.py`, `scripts/build_household_fleet_margins.py`.

## Context

The household stage drew every car first and labelled it private, company or other afterwards (ADR-0250). The label looked neither at employment nor at the workplace, and the car went to the oldest licensed adult. So households without anybody employed got company cars about as often as households with a job, which SrV does not show (shares per group: `margins` in `srv2023_company_car_rule.json`), and a company car reached a workplace in the simulation only if the oldest adult happened to be the worker.

## Decision

With `fleet_holder_first_enabled` on (default, production) the order is holder, owner, car.

1. **Workplace group of a household** from the register of regular work locations: a trip of the diary day to the own workplace, by town, else employed without such a trip, else nobody employed. The work trip is that of the diary day because SrV measured that day; a worker whom the model day sets to home or absent keeps the town. `holder_first.work_classes` owns the rule.
2. **Company car** per household car slot: a logit of economic status, workplace group and home district, estimated from SrV 2023 (terms, support and holdout in `srv2023_company_car_rule.json`). One common shift of the log odds, fitted at run time, brings the expected company share of the covered cars to the survey's share. Because the shift is common, a further household inside the survey's coverage can move the holder of another household's car; the random number of a car never depends on other households.
3. **`other` cars** are drawn first with one national share (national row of `mid2023_holder.csv`), because drive type and size are not known yet when the holder is drawn. Before, the share came from the cell of drive type, size, status and area.
4. **Owner.** Company cars go to the licensed employed adults of the household, one each, weighted by the term of their work town. A company car without such a candidate left keeps the owner it had, unless that person already holds a company car while another licensed adult has none. The other cars go to the adults without a company car. Fallbacks are counted and logged.
5. **Car of the holder.** Private and `other` cars are one draw of the sampler and company cars a second one. Private cars use the private registrations of the district (`kba_kreis_fuel_private.csv`, `kba_kreis_euro_private.csv`), company cars the household tables minus these. Sizes follow `mid2023_segment_by_holder.csv`. For company cars the ratios of `gelaendewagen` and `mini_vans` are 1: they rest on 24 and 17 effective households in MiD, below the bound of 30. The size shares reach the segment model and the district rake of the drive types; with the segment model alone, company cars got too many plug-in hybrids in a test draw.
6. **Marques.** With `fleet_site_marques_enabled` a company car of an owner at a site of `fleet_site_marques.csv` takes its model series from the listed marques; segment and drive type are drawn before and stay. The draw knows no age, and these cars are young. The matching of series to ages (ADR-0300) therefore gives them the series of the listed marques in proportion to the registered cars of their segment, drive type and age, without the bound of ADR-0300. At an age at which the marques have no registered car, a car is matched with the cars without a marque group, to any marque; the stage report counts these cars (`to_all_marques`). The key `marque_group` names the marques, not the site, so that the three Volkswagen sites are one pool.
7. **Driven car.** The plans hold one car per person. A person who owns several cars drives the company car (column `owner_main_car`, read by the population writer). The parking exemption for electric cars still looks at any owned car.
8. **The register is read before the simulation.** The household vehicle stage now requests it, so it is no longer read by `synthesis.output` alone and no longer a pure sink.

With the switch off the stage requests the same stages and returns the same cars.

## Evidence

- SrV 2023 figures: the committed rule file (`terms`, `margins`, `level_target`) and its `holdout` block. The holdout repeats 5 folds by household 10 times with 1,000 bootstrap draws; it shares only the criterion with ADR-0250, not the split.
- **Only employment passes the holdout** (besides the status term). The work town does not: change of the Brier score -0.96e-4, 95 % interval [-3.60, 2.14]e-4. It is in by the model owner's decision. The home district does not either: -1.87e-4, [-4.23, 0.64]e-4. It is in for the fit by district: in the design evaluation of 30 December 2026 (local scripts, not recomputable from committed files) the districts missed the survey by 1.0 point on average without it and by 0.02 with it.
- Tests of the branch (feature records). They show that the draw follows its tables, not that the tables are right.

## Assumptions

All are assumptions; none is validated.

- Homes in Wolfsburg, which SrV does not cover, use the mean district effect (0); a municipality without survey coverage has its district's effect.
- The survey does not say which member of a household holds the company car.
- The `other` share is one national value, and `other` cars are drawn from the private tables.
- Company cars follow the same municipal electric pattern and the same 5 km grid factor as private cars.
- Private and company cars of a district have the same Euro mix per fuel group.
- Company cars of persons who work at a listed site are of that maker's marques, with share `fleet_site_marque_share`. No survey knows employer or marque.

## Rejected

1. **Keep the cars as drawn and only move the company label to another car (approach A).** The holder would still follow the car, so company cars could not get their own sizes, drive types or marques without a second rebuild.
2. **Only move the existing company cars between households (approach C).** The number per district and the drive types would stay wrong where the rule says otherwise.
3. **A rule by employer or plant (approach D).** The survey knows neither; the postcode of the Volkswagen main plant shows no effect of its own. It is used for the marque only.
4. **More electric company cars for particular workplaces.** The design evaluation did not support it.

## Limits

- **Wolfsburg residents are an open conflict.** SrV does not cover them, and the model does not try to meet MiD 2023 there. The [run manifest](../runs/fleet-holder-first-residents-2026-12-30.yml) compares the company share of homes in Wolfsburg with MiD (metric "Company cars by district, Wolfsburg residents").
- **The margins of Wolfsburg keep the company shares of MiD.** The household tables of ADR-0290 take the company share per drive type for Wolfsburg from MiD 2023, because SrV does not cover the city. The holder step no longer uses that share there: it follows the rule of the regional survey without a home-district term. So the number of company cars of Wolfsburg comes from the rule, and only their mix of drive types, as the household table minus the private table, still rests on the MiD shares. The two sources differ, and nothing reconciles them.
- **The numbers per series of the marque draw do not survive the matching to ages**: the ages decide the mix. An earlier rule kept these numbers and exchanged series only among the cars of a marque group; its cost, which led to the present rule, and the measurement of the present one are in the [run manifest](../runs/fleet-holder-first-residents-2026-12-30.yml).
- **The matching knows only series present in the fleet of the run.** A small sample has fewer series of the listed marques, so it sends more cars to all marques.
- **Mode choice does not learn the holder**, works, pool and rental cars without a household are not modelled, and private cars of Volkswagen employees get no marque.
- **Volkswagen Financial Services** in Braunschweig is no pinned site, so its staff is not recognised.
- **In-commuters** keep their former draw; they are a separate, later step.
- **A company car of a household with more company cars than employed adults**, or without one, has no worker as owner (counted in the stage report).

## Consequences

- Company cars, their drive types, sizes, marques and owners change, and with them every result that reads the fleet. The number of cars per household does not.
- The setting needs the register of regular work locations, `taz_work_location_choice: false` and the fleet settings listed in `HOLDER_FIRST_NEEDS`; configurations without them switch both new settings off.
- The thresholds of the measurement are fixed in the design before any run; a failed check stops the work.
