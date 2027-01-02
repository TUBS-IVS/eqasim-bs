# ADR-0318 · 2027-01-02 · One file holds the values of the mode choice and the simulation

- **Status:** accepted (2027-01-02, asked for by the model owner). It moves values and changes one: the walking speed of the connection checks (decision 7).
- **Related:** issue [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration of the mode choice), [ADR-0313](ADR-0313-a-car-kilometre-costs-the-energy-and-upkeep-of-its-car.md) (driving costs), [ADR-0315](ADR-0315-the-reference-income-of-the-cost-term-comes-from-the-region.md) (reference income). State: feature record `central_model_parameters`.

## Context

The constants, the values of time and the cost coefficient of the mode choice were written into eqasim-java-bs, like the speeds of walking and cycling, the time lost at crossings, the replanning share and the rule that ends a run. To change one, somebody had to change Java and build it again. The configuration of a run did not show the values. Nothing in this repository said where they come from.

## Decision

1. `configs/model_parameters.yml` holds these values, each with unit, status and source. The key `model_parameters_path` names the file, so a variant is a copy of it. Calibration writes this file and no Java code.
2. The preparation stage checks the file before the pipeline computes anything. Every value has to be present, because Java takes its own default for a missing one without a message.
3. Mode choice values travel as a parameter file beside the config, which eqasim-java already supports. Java now resolves its path relative to the config, so that it can move with the scenario into the archive.
4. The values of the simulation travel as `--config:` options to the Java step that adapts the MATSim config. This is before the plans are routed, because walking and cycling speeds are among them. The stage compares the final config with the file and stops when a value did not arrive. An older jar is refused before the preparation starts, by the methods it lacks: while the file holds the values built into the jar, the comparison could not tell them apart.
5. Freight agents are rerouted at the replanning share of the residents. Java had the same number twice.
6. With `model_parameters_path: null` the values built into the jar apply, as before in the mode choice and the simulation. The connection checks of decision 7 then also walk at the speed of the jar, so this does not bring back their 1.2 m/s.
7. The checks of public transport connections (border trips, outside tours and commuters from outside) walk as the simulation does, with the speed and detour factor of the file (owner's decision of 2027-01-02). They had a speed of their own, 1.2 m/s, copied from a default that our Java adapter replaces by 1.25 m/s. Only these two values, not the file as a whole, make the day plans be computed again, so a step of the calibration leaves them as they are. Effect: run manifest `docs/runs/one-walking-speed-prod100-2027-01-02.yml`.
8. The switch `mode_choice: true` is refused together with the file. That mode choice runs before the config names the file and would use the values built into the jar.

## What stays elsewhere

- **Values that already have a key:** parking, fares, driving costs, household cars, the longest tour of the mode choice, the rerouting of in-commuters. They keep their place in `configs/base_bs.yml`.
- **Values that no production run uses:** motorcycle, on-demand transport, the fares of Munich (`BraunschweigPtCostModel`), the general car rate and the hourly fee of the old parking ring.
- **Formulas, law and technique:** for example the age of 18 for driving, the upper bound that finds unit errors in the driving costs, and search distances of algorithms.
- **Defaults of MATSim that no code of ours sets,** for example the waiting time after which a stuck vehicle is moved on (`stuckTime`, issue [#117](https://github.com/TUBS-IVS/eqasim-bs/issues/117)).

## Rejected

1. **One key per value in `configs/base_bs.yml`.** The configuration compares and hashes keys, but has no place for unit, status and source, and calibration would rewrite a file with hundreds of unrelated keys.
2. **Editing the Java defaults.** See Context.
3. **Removing the Java defaults.** Other tools and tests of eqasim-java-bs build the parameters without our pipeline.

## Consequences

- The sources show that no value is estimated or calibrated for the region. Times, costs, speeds and the time lost at crossings come from a model for Paris, four constants were changed by hand for Bavaria.
- A change of the file writes the scenario again and everything after it, but no population. A change of the walking values also computes the day plans at the border again.
- The cost coefficient also weighs parking options. The key `parking_option_price_beta_u_per_eur` has to match it, which is now checked at the start instead of when MATSim starts.
- `driving_cost_car_constant_shift_u` still works. Calibration should change `car.alpha_u` instead and leave the shift at 0, otherwise the constant of the car has two places.
- Open: the number of working days by which monthly parking tickets are divided (21, ASSUMPTION) is written into Java and the Python reference of the parking costs.

## Evidence

`tests/test_model_parameters.py`, `CentralParametersTest` in eqasim-java-bs, and the run manifest `docs/runs/central-model-parameters-1pct-2027-01-02.yml`.
