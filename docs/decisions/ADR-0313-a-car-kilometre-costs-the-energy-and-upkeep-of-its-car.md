# ADR-0313 · 2027-01-01 · A car kilometre costs the energy and upkeep of its car

- **Status:** accepted (2027-01-01, design approved by the model owner). Not validated. On by default by the model owner's decision of 2027-01-01, after the measurement.
- **Related:** issue [#930](https://github.com/TUBS-IVS/eqasim-bs/issues/930), issue [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration of the mode choice), ADR-0311 (household cars are shared). State: feature record `driving_cost_per_car`, data record `driving_costs_2025`. Code: `braunschweig.costs.driving_costs`, `braunschweig.costs.attach`, `braunschweig.matsim.simulation.driving_costs`, and `DrivingCost`, `DrivingCostConfigGroup`, `DrivingCostPopulationCheck` and `HouseholdCoordinator` in eqasim-java-bs. Measurement: run manifest `docs/runs/driving-costs-2025-2027-01-01.yml`.

## Context

The mode choice priced every car kilometre with one value for all cars and all persons (`carCost_EUR_km`), whatever the drive type, the engine size or the holder of the car. The model has a drive type for every household car.

The value of 0.20 EUR per km is no measured value and not from Munich. It entered a development version of eqasim-java for Paris in September 2024 without a comment or a source. In March 2025, the first version for Bavaria copied it from Paris together with the cost coefficient, and only the constants changed. The released Paris model used a lower value before, and the development version for Paris has changed both the value and the coefficient since. Therefore, it is no yardstick for the level of the cost.

## Decision

With `driving_cost_per_car_enabled` on, every person carries the cost of a kilometre of the own or the household's car, and the two car cost models of the mode choice read it in place of the one value. With the switch off, nothing changes.

1. **Parts.** Energy plus maintenance, repair, tyres and lubricants. These costs grow with every kilometre, and the driver pays them out of pocket. The loss of value is left out. The setting `driving_cost_parts` chooses energy only or adds the loss of value, for sensitivity runs.
2. **Who counts them.** A private or `other` car costs energy and upkeep. The employer or the leasing rate pays the upkeep of a company car, so it costs its energy only. Where the employer pays the energy too, it costs nothing. Whether this is so is drawn once per company car from the random seed, with the share of a survey of company car users (data record `driving_costs_2025`).
3. **Level of the upkeep.** One mean of all cars with VAT (ASSUMPTION), in the row `upkeep_mean_eur_per_km` of `eqasim-data/data/braunschweig/costs/driving_costs_2025.csv`, whose note gives the range of the sources. It lies near a market estimate of what is really paid. The mean is split by kind of car and engine size in the proportion of the federal cost rates of transport infrastructure planning.
4. **Energy.** Price times consumption at prices of 2025, by drive type, engine size and, for cars with a plug, main charging place and holder. All inputs with source and date are rows of the same table. The setting `driving_cost_energy_factor` multiplies all energy prices and nothing else, for price scenarios.
5. **Cost of a person.** The main car of the person. Without an own car, the mean of the cars of the household. Without any, the mean of the cars of the residents, which is counted and logged. Every person has a value, also one who may not drive, because such a person can have a car trip with a fixed mode. The plans carry it as `drivingCostPerKm` and the vehicles file carries it for each car as `driving_cost_eur_per_km`. Routing cars have no cost. Cars of commuters from outside have no engine size and no charging place, so they cost the mean of their drive type.
6. **Java.** The module `braunschweigDrivingCosts` switches the car cost models to the value of the person. A check at the start of the run refuses a person without a possible value. Freight agents are skipped. The household coordinator refuses a household car without a value. A general rate `carCost_EUR_km` set by hand is refused, because it would not be used.
7. **Constant of the car.** It stays as it is; no shift is fitted (decision of the model owner on 2027-01-01, before any result of a run was known). The constants have to be calibrated afterwards anyway (issue #23), and that calibration starts from these costs. The parameter `carConstantShift_u` of the same module, set by `driving_cost_car_constant_shift_u`, is added to the constant of the car. It exists for the calibration and for trials and stays 0.0. Amended on 2027-01-02: calibration changes the constant itself, the shift is for trials only ([ADR-0318](ADR-0318-one-file-holds-the-values-of-the-mode-choice-and-the-simulation.md)).

The prices never reach the fleet stages: the cost is computed in the two writer stages from the finished vehicles.

## Rationale

- The federal cost rates of December 2024 draw the same line: tyres, repair, maintenance and lubricants depend on the distance, and the loss of value is counted as a cost of time. The national model of Denmark counts the same parts in the mode choice.
- Car owners perceive the fuel about right and the total cost too low (Andor et al., Nature, 2020). Loss of value comes late and mostly with age.
- One value per person fits the mode choice, which knows the person but not which car the household will hand over.

## Rejected

1. **Energy only (way A of the design).** It has German and British practice on its side, but leaves out money that is really spent.
2. **With the loss of value by distance (way C).** Switzerland and Sweden count it. It is hardly perceived, and it mostly depends on age. It stays a sensitivity setting.
3. **The level of 20 ct as a target.** Its origin is no evidence (Context).
4. **A cost of the car that the household hands over.** The coordinator assigns cars after the mode choice has set a price. The error is counted instead (Limits).
5. **A shift of the car constant that keeps the share of car driver trips.** This was the first intention of the design. It would hide the effect of the costs behind a provisional number that the calibration replaces.

## Assumptions

All are assumptions; none is validated. The rows of the table marked `ASSUMPTION` hold the values.

- The mean upkeep of all cars.
- Half of the petrol is E10 and half E5.
- A car with an unknown main charging place charges at home. Charging away from home has the public price.
- The middle of the ranges of consumption and electric share of plug-in hybrids.
- A plug-in hybrid uses as much electricity per electric kilometre as a battery-electric car, and the consumption of the battery-electric cars includes charging losses.
- Small diesel engines consume like the next larger class.
- Autogas: the litres that replace one litre of petrol. Every car of the drive type gas is priced as an autogas car, natural gas included.
- A plug-in hybrid burns petrol, also where its engine is a diesel.
- Charging at the employer costs the public price.
- A hybrid without a plug costs like a car of its fuel, and petrol where the fuel is unknown. Hydrogen and other cars cost like petrol cars of unknown engine size.
- An unknown engine size gives the mean of the drive type. A car without a known holder is private.
- The loss of value by distance (sensitivity runs only).
- The share of company cars whose energy the employer pays rests on a small survey.
- A cost above the bound `MAXIMUM_EUR_KM` of `braunschweig.costs.attach` is an error and stops the run.

## Limits

- **Until the calibration the share of car trips is somewhat higher.** The mean cost is lower than the one value before (estimated at about 18 against 20 ct per km), and the constant of the car is unchanged. The size is in the run manifest. Mode shares of runs with the costs per car and without a new calibration are no result to interpret.
- The choice uses the cost of the person's own car, or the mean of the household, also where the household hands over another car for the trip. The household coordinator counts the car trips whose car has a clearly different cost (`HouseholdCoordinator`; count in the run manifest).
- Without `household_vehicle_sharing_enabled` and without a marked main car, the first car of the owner counts, and MATSim may drive another one.
- The prices are national averages of 2025. The fares of public transport are those of 2026. Prices of 2026 are higher for petrol and diesel, so the costs are low beside the fares.
- The cost coefficient of the mode choice comes from a model for Paris, on data that are not named. How strongly people react to money is much less certain than the cost.
- The loss of value and fixed costs per day are not priced. The constant of the car stands for them.
- The market estimate behind the upkeep does not say whether VAT is in it.
- What drivers perceive is not settled in the literature. The parts stay switchable.
- The comparison of the response to dearer energy with published ranges tests the cost coefficient more than the costs per car. The quick choice pass changes modes only, not destinations (run manifest).

## Consequences

- Car trips of a person with a cheap car, above all battery-electric cars charged at home and company cars, become more attractive against other modes, and those with an expensive car less.
- Every calibration of the mode choice has to start from these costs.
- The population and vehicles writers read the price table, and a change of it writes their files again.
- The Java jar of the run has to know the module; the preparation stage stops otherwise.

## Evidence

- `tests/test_driving_costs.py` (the cost of each kind of car against a hand calculation), `tests/test_driving_cost_attributes.py`, `tests/test_driving_costs_prepare.py`, and `DrivingCostTest`, `ParkingInjectorTest` and `HouseholdCoordinatorTest` in eqasim-java-bs.
- Run manifest `docs/runs/driving-costs-2025-2027-01-01.yml`: the checks fixed before the run, two of which the model owner changed, one of them after its result.
- Origin of the earlier value: eqasim-java commits `8ef52520c` (30 September 2024) and `e8ebc668b` (14 March 2025).
