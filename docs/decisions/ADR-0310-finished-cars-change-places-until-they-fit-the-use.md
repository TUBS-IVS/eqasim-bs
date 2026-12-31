# ADR-0310 · 2026-12-31 · Finished cars change places until they fit their use and household

- **Status:** accepted (2026-12-31, design approved by the model owner; the failed part of check 3 accepted on the same day). Not validated. The owner has not yet assessed the feature as a whole. Measurement: run manifest [fleet-car-matching-2026-12-31](../runs/fleet-car-matching-2026-12-31.yml).
- **Amends:** [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md) (which adult a private car goes to, and which car an owner drives) and [ADR-0306](ADR-0306-company-cars-of-in-commuters-depend-on-the-way-to-work.md) (which car an in-commuter gets). In these points they describe the switch off.
- **Related:** issue [#929](https://github.com/TUBS-IVS/eqasim-bs/issues/929). State: feature record `fleet_car_matching`. Code: `braunschweig.synthesis.vehicles.car_matching`, `braunschweig.synthesis.vehicles.day_distance`, `cars.household._match_cars`, `braunschweig.synthesis.incommuters._choose_candidates`, `scripts/build_mid_car_household_factors.py`.

## Context

The draw of the fleet fits cars to district and economic status. It does not look at the distance a car covers on the day, the kind of house or the size of the household. So a diesel was about as likely to be parked all day as to drive far (arm `before` of `archive_kinds.csv` in the run manifest).

## Decision

With `fleet_car_matching_enabled` on (default, production):

1. **Whose car.** Private and `other` cars of a household go round its licensed adults without a company car, the longest day first, then the oldest. Motorhomes come after the other cars. A company car keeps its owner. The main car of an owner is a company car, else the first car in this order.
2. **Day of a person.** Straight lines between the places of the day times the detour factor; for a trip over the border at least the reported lines (`day_distance.person_days`). Going to work means a trip to the own workplace, in the model as in the MiD factors; a day with business trips only is no working day. A car its owner does not drive counts as a car without a trip.
3. **Factors.** MiD 2023 gives how much more often a kind of car (drive type, age, size) occurs with a day distance, a kind of house, a household size and a number of cars. The method is in the docstring of the builder. The factors of the day get one exponent, the strength, fitted on MiD.
4. **Exchange.** After the last step on the cars, two cars of one stratum (district, municipality, electric share of the 5 km cell, economic status, holder, marque group) change places with probability `min(1, exp(gain))`, the gain being the change of the summed log factors. A car keeps all its attributes, so no count of any kind of car changes in a stratum. The stratum holds the value of the electric share that the draw used, not the cell: cells of one municipality with the same value are one class, so are those without a value, and so are all cells of Braunschweig and Wolfsburg, where the draw uses no cell factor. The counts the draw was fitted to stay. Motorhomes stay. Parking and charging are drawn afterwards.
5. **In-commuters** have no household to exchange with. Ten cars with the same holder are drawn, and one is taken with the weight of its kind among the cars driven to work over that distance.

With the switch off nothing changes. The setting needs `fleet_holder_first_enabled`, because the holder is a border of the exchange.

## Rationale

- An exchange keeps every count the draw was fitted to by construction. The draw and its tables stay as they are.
- **Strength 1.6** has the smallest loss on the grid fitted on MiD, at the lower end of the allowed 1.6 to 2.2 (first line of `mid2023_car_household_factors.csv`). While building, a variant that drops the first trips that only arrive home (0.3 % of the trips) had its minimum at 1.8. The model drops such trips, the kilometres of the car hold them, and the value was not changed after seeing this. This sensitivity is in no committed file.
- **The day of MiD leaves out the regular business trips** that the model drops and whose kilometres the car does not hold.

## Failed check 3

Diesel to petrol in car kilometres of a day is below the fixed limit on the archive (check 3 of the [run manifest](../runs/fleet-car-matching-2026-12-31.yml)). The model owner accepted this on 2026-12-31. Method and strength stay.

An own calculation explains it. It uses class means of the kilometres and counts all other cars as petrol. It gives 1.24 for the archive, which follows from [archive_by_day.csv](../runs/artifacts/fleet-car-matching-2026-12-31/archive_by_day.csv). The rest is not recomputable from committed files: 1.27 for MiD, and 1.36 for the diesel shares of the archive with MiD's kilometres and class shares. So the link between day and diesel is as strong as in MiD. Far days are shorter in the archive (104 km per car on far days without work, 150 in MiD), probably because trips end at the border and because cars are used much on short ways. A higher strength would overstate the link.

The limit came from a trial with strength 2.0 whose factors had a flaw: 4,224 driven cars counted as cars without a trip. The trial is in no committed file.

## Failed part of check 7

With 80 instead of 40 rounds the ratio of the battery-electric cars moved by more than the fixed limit; the other parts passed. In a first measurement it was the ratio of the vans. The repetition of the exchange with several seeds shows that this is chance: single runs differ about as much as the limit, their means hardly ([run manifest](../runs/fleet-car-matching-2026-12-31.yml), [repeat_exchange.csv](../runs/artifacts/fleet-car-matching-2026-12-31/repeat_exchange.csv)). The result of the check stays as it is.

## Assumptions

All are assumptions; none is validated.

- The national factors of MiD hold in the region.
- Gas, hydrogen and other cars go with the same places as petrol cars.
- The adult with the longest day drives the first car of the household.
- A motorhome is the last car a household takes.
- An owner without a known distance counts as having no trip (run manifest: how often).
- 40 rounds settle the exchange (section on check 7).
- Ten candidates per in-commuter are enough, and a motorhome candidate keeps its share among them.

## Rejected

1. **More factors in the draw.** Every further factor moves the margins of place and district, which the rake then repairs, and later steps blur it again. It would double the code in the largest module of the fleet for the same effect.
2. **The cars of the MiD household behind the synthetic one.** Real combinations for free, but workplaces and so day distances of the model are not those of the survey household, the file is restricted and not on the server, and the two open population workflows could not use it.

## Limits

- MiD knows the kilometres of the day for a part of the cars only, and its kind of house is that of the block, as is ours.
- **The effect depends on the size of the strata.** In a small stratum a car finds few others to change with, and a car alone in its stratum stays where it was drawn. So the effect is weaker in sampled runs, and a 1 % run shows only a part of it. `household_report.json` counts the cars alone (`alone_in_stratum`) and those in strata under 10 cars (`cars_in_small_strata`). Coarser strata would give up counts the draw was fitted to.
- **The part of the link that comes from company cars can count twice.** MiD gives the factors and the lifts over all holders, but they are applied inside a holder. That holder was already drawn, for in-commuters by the length of the way to work ([ADR-0306](ADR-0306-company-cars-of-in-commuters-depend-on-the-way-to-work.md)). Company cars are driven farther to work (ADR-0306) and are more often diesels (`kba_state_holder_fuel.csv`), so the link can be too strong for company cars and too weak for private ones, for residents and in-commuters. For in-commuters the run manifest shows both by holder; in the sum they nearly offset each other. Lifts per holder are the way to mend it, but the far company cells of MiD are thin, and the cars whose holder MiD knows have more diesels than all cars, so such lifts would carry that bias (run manifest).
- **Motorhomes.** The draw makes them more likely for some ages of the owner. The exchange gives the private cars of a household to other members afterwards, so a motorhome can end with an owner of another age (`motorhomes_with_another_owner` in the report).
- **Trips of 0 km.** A person with trips whose places all coincide counts as having no trip (17,091 persons, `persons_with_trips_at_zero_km` in `household_report_on.json`).
- Age and size of the car have no regional check. The only regional check, SrV, knows the drive type.
- For a part of the persons over the border at least one reported trip has no length, so their day is a lower bound (`persons_over_the_border_with_missing_reported_distance` in `household_report_on.json`). These are the trips that the repair of the plan invents, the closing trip home and dwell legs: they have no length by construction (`validate_trip_length_km` in `braunschweig/popsim/diary_facts.py`). The day of MiD in the factor table has no such trips either. If only the closing trip is missing, the class is at most one too low, because the straight line home is no longer than the other lines of the day together.
- No survey of the region knows the cars of the in-commuters. Diesel among them rises strongly. The run manifest compares their drive types with those of the cars driven to work in MiD, which is national and also the source of the lifts.

## Consequences

- Which household has which car changes, and with it every result that reads the fleet: car kilometres by drive type and age, emissions, parking and charging. Counts per stratum do not.
- The household stage also reads the day of each person and takes more memory (run manifest).

## Evidence

- Run manifest [fleet-car-matching-2026-12-31](../runs/fleet-car-matching-2026-12-31.yml) and its artifacts.
- `eqasim-data/data/braunschweig/kba/derived/mid2023_car_household_factors.csv` and `mid2023_cars_driven_to_work.csv`, data record `mid2023_car_household_factors`.
- Tests of the branch (feature record). They show that the exchange follows its tables, not that the tables are right.
