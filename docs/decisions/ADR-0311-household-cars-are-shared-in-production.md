# ADR-0311 · 2026-12-31 · Household cars are shared in production

- **Status:** proposed, takes effect with the merge of the change and of its Java counterpart. It does not validate the mode shares.
- **Related:** ADR-0241 (real resident vehicles in the household; this record completes its open points), ADR-0141 (portal gates), ADR-0145 and ADR-0159 (modes of tours over the border), ADR-0206 (which trips the mode choice can change). Issue #846. Code: `braunschweig/synthesis/outside_tour_modes/household_cars.py`, `braunschweig/matsim/simulation/household_vehicles.py`, `braunschweig/indicators/vehicle_events.py`, and `HouseholdCoordinator`, `HouseholdSchedule`, `CarLocation`, `HouseholdVehicleChain` and `HouseholdVehicleDepartures` in eqasim-java-bs. Measurement: run record [household-cars-shared-2026-12-31](../runs/household-cars-shared-2026-12-31.yml). The final code on a new population: [household-cars-new-population-2027-01-01](../runs/household-cars-new-population-2027-01-01.yml).

## Context

Without sharing, a resident without an own car who chooses the car drives a routing car (`default_car`). Such a car belongs to nobody, has no drive type and is always there. The coordinator of ADR-0241 gives the real cars of a household to its drivers, but it could not run on the whole region:

1. **Tours with fixed modes.** The mode choice keeps the modes of tours over the border and of tours with more trips than `max_tour_length`. The cut also fixes a tour whose places all lie in the area when its route leaves it. A household had no lawful day when it had more drivers on such tours at one time than cars, when such a driver may not drive, or when a drive started where the car was not. The first such household stopped the run.
2. **The car at the border.** The scenario cut replaces the part of a tour beyond the border by a way of mode `outside`. The driver often comes back in on another link than the one of the exit. The coordinator, the hand-over in the simulation and the check of the events required the car where it was left.
3. **Links with lanes.** MATSim builds these links without the vehicle handlers from which the hand-over learned who took a car. A car that started on one of them stopped the run at its arrival.
4. **Persons whom MATSim gives up.** Somebody who drives to work and misses the last bus there leaves the car behind. The check of the events took this for a failed hand-over.
5. **Time.** The households were worked on one after the other.

## Decision

1. **The synthesis gives out the cars of tours with fixed modes**, where the modes of the tours over the border are set, and only with sharing on:
   - The tour of a person who may not drive becomes a lift. A person may drive with a licence, car availability and an age of at least 18, as in the coordinator.
   - The car stays with its driver. It stands at home before a tour from home, then where the last drive ended, and is home again after a tour that ends there. The mode choice requires the same of every tour it chooses. Where a diary day breaks this with the places of the model, the trips since the last drive become car trips. If one of them is a trip at a rail gate, the tour becomes a lift.
   - A household has at most as many drivers on such tours at one time as cars, in the order of departure, then `person_id`. Every further tour becomes a lift. The times are those at which the population is written, so a day that ends too late counts as moved (ADR-0154).
   - The first two rules also hold for tours with a place between the municipalities and the border. Their route may leave the area, which is known only after the routing. Where it does not, the mode choice decides on the tour again. Such a tour takes no car from the others.
2. **A car leaves the area with its driver and comes back where the driver does.** It goes along only if the way outside starts at the place where the car stands. What happens to it outside is not simulated.
3. **The hand-over does not depend on the link.** The departure handler gives the car to the next driver as soon as it is parked at the pickup, and keeps the drivers who wait for one.
4. **The households are coordinated on all threads.** The checks across households stay on one thread and run once, before the first pass. The result does not depend on the number of threads. The alternative days of a household share their routes and fares, the mode choice does not build combinations of modes that its vehicle rule rejects, and households with long tours come first. All of this only saves time (run record).
5. **A counted remainder may stay unresolved.** The members of such a household keep their days and drive routing cars. The household carries the attribute `householdCarsUnresolved`. The run stops when their share of the resident households with a driver exceeds `household_vehicle_max_unresolved_share` (0.001). The message counts the causes.
6. **Failed hand-overs are counted in every run, and the exact check refuses them.** The analysis suite, which every run has, counts the drives that never got their car or never parked it. It warns when they concern more drivers than `analysis_household_car_warn_share` (0.001, block `household_cars` of `stuck_summary.json`). The exact check of the events belongs to the indicators (`braunschweig.indicators.compute`), which have to be requested. It counts what follows from persons whom MATSim gave up: their cars, the drivers who waited for one of these in vain, and drives given up in traffic. It refuses the run when they are more than `indicators_max_lost_driver_share` (0.001) of the resident drivers, and at once for every other hand-over that did not happen.
7. **Sharing is on in `configs/base_bs.yml`.** `household_driver_preference_enabled` stays off.

## Assumptions

- **ASSUMPTION (lift):** a surplus driver on a fixed tour is driven by somebody else. The lift adds no car of its own to the traffic.
- **ASSUMPTION (car stays with the driver):** the driver takes the car along instead of leaving it. The diary cannot say which, because the places are those of the model.
- **ASSUMPTION (limits):** the limits of 0.1 % are bounds for errors, not measured shares of real households or drivers.

## Rejected

1. **Allow every unresolved household.** It would hide an error of the synthesis.
2. **Stop at the first one.** The known cases stopped every full run.
3. **Raise the limit until the run passes.** The first measurement had 7.4 % unresolved households, 297 in the 1 % run. Nearly all came from the car at the border (context 2), an error and no remainder: with this correction alone the same population has 20 (run record).
4. **Make every day with a car elsewhere a lift.** It is simpler, but takes a driver off the road because of a short walk between two drives.
5. **Move the car to its driver everywhere, as the simulation does without sharing.** Inside the area a car would then be at two places on one day.
6. **Use the first two rules on every tour.** Nothing would be missed, but 5.7 % of the diary trips would change instead of 0.4 % (1 % run), although the mode choice decides on nearly all of these tours again.
7. **Longer tours in the mode choice instead of rules for them.** Their computing time was the reason for the limit of 11 trips (ADR-0206). It no longer is: a tour of 13 trips takes 24 seconds instead of 30 minutes (run record). A higher limit changes which trips the mode choice decides on, so it is a decision of its own. The tours over the border would keep their rules.

## Limits

- The car outside the area is not simulated, so another member of the household cannot use it there.
- A tour that becomes a lift needs a driver, whom the model does not name.
- A tour that is cut by its route far from the border is not prepared (3 of 12 in the 1 % run). If its day does not work out, the household stays unresolved and counts towards the limit.
- Two fixed drivers who use one car back to back can come into conflict when congestion delays the first. In the last full run this could concern 46 of 384,960 households with a car trip (run record). The same can happen when a day is moved once more after the routing (ADR-0160). These households count towards the limit, too.
- A car is not followed on a way outside that starts or ends directly at home. The cut writes one when the home lies in the area but the whole route runs outside. No car tour of a resident in the last full run has one (run record).
- The check of the events cannot see that a day was changed in the synthesis. The report of the stage counts these changes (block `household_cars`).

## Consequences

- Car trips of residents fall, because a car can serve only one driver at a time (run record). Every calibration of the mode choice made without sharing has to be repeated.
- The residents' kilometers on cars without a drive type nearly disappear, so emissions can count the car that was driven.
- In the first full run, read the line `Resident households=` of the pass before iteration 0. Its `unresolved` must be well below 0.1 % of `driverHouseholds`, because the limit holds in every iteration.

## Evidence

- `tests/test_outside_tour_household_cars.py`, `tests/test_outside_tour_modes_stage.py`, `tests/test_indicators.py`, `tests/test_household_car_use.py`, and `HouseholdScheduleTest`, `HouseholdCoordinatorTest` and `HouseholdVehicleQSimModuleTest` in eqasim-java-bs.
- The run records: the six checks fixed before the run, and the final code on a new population.
