# ADR-0320 · 2027-01-02 · Planned car times contain the time lost at crossings

- **Status:** accepted (2027-01-02, asked for by the model owner). Changes results: routes, the first mode choice and the departures of commuters from outside.
- **Related:** issues [#772](https://github.com/TUBS-IVS/eqasim-bs/issues/772) (the comparison that showed it) and [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration), [ADR-0178](ADR-0178-the-initial-mode-choice-runs-before-iteration-0-with-free-flow-travel-times.md) (first mode choice at free flow), [ADR-0217](ADR-0217-in-commuters-depart-by-the-free-flow-time-on-the-network.md) (times of the commuters from outside), [ADR-0318](ADR-0318-one-file-holds-the-values-of-the-mode-choice-and-the-simulation.md) (the value), [ADR-0319](ADR-0319-cars-overtake-trucks-and-the-router-reads-their-travel-times-apart.md) (times per mode).

## Context

In the simulation a car loses `crossing_penalty_s` of `configs/model_parameters.yml` on every link that ends at a crossing. MATSim hands the router the times it observed. For a link and quarter of an hour without an observed car it hands over length divided by free speed, without that loss. The same holds for every link before the first iteration. So these plans were faster than any car can drive in the simulation.

Nobody saw it, because the table that compares planned and driven times paired the wrong trips: it numbered all legs of a day, the walks to and from the car included, but looked the number up in a list of car legs only.

How large the gap is depends on the sample, since a small sample leaves most links empty. Figures: run manifest `docs/runs/planned-car-times-2027-01-02.yml`.

## Decision

1. The travel time the router reads is never below the time of the empty link in the simulation: length by the allowed speed of link and vehicle, plus the crossing penalty. An observed time already contains the penalty and stays as it is.
2. One place does this for every network mode, `EqasimTrafficModule` in eqasim-java-bs. It covers the routing of the population, the first mode choice, the loop, the scenario cut, car passengers and trucks. Recorded travel times that a mode choice outside the loop reads get the same lower bound.
3. The departure times of the commuters and students from outside use the same rule on the same value in `braunschweig/data/cordon/network_times.py`.
4. Only the value of the penalty enters the cache token of their two stages. Another value in the file, such as a constant of the calibration, does not compute the day plans again.
5. With a file in `model_parameters_path`, as in production, an older jar is refused before the preparation starts. Without a file the jar is not checked and the log warns.
6. The Berlin speed model of the SUMO roads (ADR-0258) already lowers the speed of a link for the delay at its junction. With it the penalty has to be 0, and the preparation refuses both together.

## Which links count as a crossing

The rule is the one the simulation has, and this decision does not change it: every link whose end node has more than one incoming link of any mode. `DefaultCrossingPenalty` means to exempt the major road, but compares a link with itself, so no link is exempt. A motorway loses the time at every merge, and a two-way road at a node between two sections. Whether to correct that is open. It changes the speeds of the simulation itself, and the value of the penalty was taken over together with this rule.

## Rejected

1. **Lower free speeds in the network.** The simulation would then count the loss twice, and every reader of the legal speed would need another source.
2. **Add the penalty to observed times as well.** They contain it.
3. **A switch.** A plan that no car can drive is not a variant worth keeping. Before and after can be compared with two jars.

## Consequences

- PopulationSim is not affected. The commuters and students from outside and everything after them are computed again.
- A calibration on a small sample still sees other travel times than the full scenario, because of the small capacities. It should use times from a full run.
- The QSim moves a vehicle on whole seconds, which adds about half a second per link that the plan does not have.

## Evidence

`CrossingPenaltyTravelTimeTest` and `TravelTimeComparisonListenerTest` in eqasim-java-bs, `tests/test_cordon_network_times.py`, `tests/test_model_parameters.py`, `tests/test_incommuter_stage_wiring.py`, and the run manifest named above.
