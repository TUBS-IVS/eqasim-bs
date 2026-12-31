# ADR-0310 · 2026-12-31 · Finished cars change places until they fit their use and household

- **Status:** accepted (2026-12-31, design approved by the model owner; the failed part of check 3 accepted on the same day). Not validated. The owner has not yet assessed the feature as a whole. Measurement: run manifest [fleet-car-matching-2026-12-31](../runs/fleet-car-matching-2026-12-31.yml).
- **Amends:** [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md) (which adult a private car goes to, and which car an owner drives) and [ADR-0306](ADR-0306-company-cars-of-in-commuters-depend-on-the-way-to-work.md) (which car an in-commuter gets). In these points they describe the switch off.
- **Related:** issue [#929](https://github.com/TUBS-IVS/eqasim-bs/issues/929). State: feature record `fleet_car_matching`. Code: `braunschweig.synthesis.vehicles.car_matching`, `braunschweig.synthesis.vehicles.day_distance`, `cars.household._match_cars`, `braunschweig.synthesis.incommuters._choose_candidates`, `scripts/build_mid_car_household_factors.py`.

## Context

The draw of the fleet fits cars to district and economic status. It does not look at the distance a car covers on the day, the kind of house or the size of the household. So a diesel was about as likely to be parked all day as to drive far (arm `before` of `archive_kinds.csv` in the run manifest).

## Decision

With `fleet_car_matching_enabled` on (default, production):

1. **Whose car.** Private and `other` cars of a household go round its licensed adults without a company car, the longest day first, then the oldest. Motorhomes come after the other cars. A company car keeps its owner. The main car of an owner is a company car, else the first car in this order.
2. **Day of a person.** Straight lines between the places of the day times the detour factor; for a trip over the border at least the reported lines (`day_distance.person_days`). A car its owner does not drive counts as a car without a trip.
3. **Factors.** MiD 2023 gives how much more often a kind of car (drive type, age, size) occurs with a day distance, a kind of house, a household size and a number of cars. The method is in the docstring of the builder. The factors of the day get one exponent, the strength, fitted on MiD.
4. **Exchange.** After the last step on the cars, two cars of one stratum (district, municipality, 5 km electric cell, economic status, holder, marque group) change places with probability `min(1, exp(gain))`, the gain being the change of the summed log factors. A car keeps all its attributes, so no count of any kind of car changes in a stratum. Motorhomes stay. Parking and charging are drawn afterwards.
5. **In-commuters** have no household to exchange with. Ten cars with the same holder are drawn, and one is taken with the weight of its kind among the cars driven to work over that distance.

With the switch off nothing changes. The setting needs `fleet_holder_first_enabled`, because the holder is a border of the exchange.

## Rationale

- An exchange keeps every count the draw was fitted to by construction. The draw and its tables stay as they are.
- **Strength 1.6** has the smallest loss on the grid fitted on MiD, at the lower end of the allowed 1.6 to 2.2 (first line of `mid2023_car_household_factors.csv`). While building, a variant that drops the first trips that only arrive home (0.3 % of the trips) had its minimum at 1.8. The model drops such trips, the kilometres of the car hold them, and the value was not changed after seeing this. This sensitivity is in no committed file.
- **The day of MiD leaves out the regular business trips** that the model drops and whose kilometres the car does not hold.

## Failed check 3

Diesel to petrol in car kilometres of a day is 1.321 on the archive, below the fixed limit of 1.35 (run manifest). The model owner accepted this on 2026-12-31. Method and strength stay.

An own calculation, not recomputable from committed files, explains it. It uses class means of the kilometres and counts all other cars as petrol. It gives 1.24 for the archive and 1.27 for MiD; the diesel shares of the archive with MiD's kilometres and class shares give 1.36. So the link between day and diesel is as strong as in MiD. Far days are shorter in the archive (104 km per car on far days without work, 150 in MiD), probably because trips end at the border and because cars are used much on short ways. A higher strength would overstate the link.

The limit came from a trial with strength 2.0 whose factors had a flaw: 4,224 driven cars counted as cars without a trip. The trial is in no committed file.

## Assumptions

All are assumptions; none is validated.

- The national factors of MiD hold in the region.
- Gas, hydrogen and other cars go with the same places as petrol cars.
- The adult with the longest day drives the first car of the household.
- A motorhome is the last car a household takes.
- An owner without a known distance counts as having no trip (run manifest: how often).
- 40 rounds settle the exchange. A local test with cars drawn from MiD in 4,800 artificial strata gave the same mean at 40 and 80 rounds (2.189 and 2.191) and a standard deviation between seeds of 0.3 and 0.9 %; it is in no committed file.
- Ten candidates per in-commuter are enough, and a motorhome candidate keeps its share among them.

## Rejected

1. **More factors in the draw.** Every further factor moves the margins of place and district, which the rake then repairs, and later steps blur it again. It would double the code in the largest module of the fleet for the same effect.
2. **The cars of the MiD household behind the synthetic one.** Real combinations for free, but workplaces and so day distances of the model are not those of the survey household, the file is restricted and not on the server, and the two open population workflows could not use it.

## Limits

- MiD knows the kilometres of the day for a part of the cars only, and its kind of house is that of the block, as is ours.
- The strata of the estimate do not hold the holder, those of the exchange do. For company cars the link may be a little too strong.
- Age and size of the car have no regional check. The only regional check, SrV, knows the drive type.
- For 10,558 of 50,197 persons over the border at least one reported trip has no length, so their day is a lower bound (`household_report_on.json`). The cause was not examined. Synthetic return trips have no length.
- No survey knows the cars of the in-commuters.
- Diesel among the cars of in-commuters rises strongly (run manifest); no regional figure says how much it should.

## Consequences

- Which household has which car changes, and with it every result that reads the fleet: car kilometres by drive type and age, emissions, parking and charging. Counts per stratum do not.
- The household stage also reads the day of each person and takes more memory (run manifest).

## Evidence

- Run manifest [fleet-car-matching-2026-12-31](../runs/fleet-car-matching-2026-12-31.yml) and its artifacts.
- `eqasim-data/data/braunschweig/kba/derived/mid2023_car_household_factors.csv` and `mid2023_cars_driven_to_work.csv`, data record `mid2023_car_household_factors`.
- Tests of the branch (feature record). They show that the exchange follows its tables, not that the tables are right.
