# ADR-0300 · 2026-12-26 · Ages, model series and vehicle types stay near the registered cars

- **Status:** accepted (2026-12-26). No validation result is stated (see Limits).
- **Amends:** [ADR-0020](ADR-0020-fleet-internal-consistency-v2-income-coupled-vehicle-age.md) (the survey now gives only the differences between the economic statuses, no longer the ages of a segment), [ADR-0242](ADR-0242-weight-engine-variants-by-age-and-stock.md) (a car without a type of its years, and a bound for the survey classes), [ADR-0243](ADR-0243-match-household-models-to-final-ages.md) (how many cars change their series), [ADR-0245](ADR-0245-balance-engine-classes-by-drive-and-age.md) (the same bound) and [ADR-0248](ADR-0248-exchange-euro-labels-and-equal-power-variants.md), [ADR-0249](ADR-0249-fit-household-age-power-and-euro-together.md) (which types and ages an exchange may use). In these points all six describe the setting `fleet_registered_proportions_enabled: false` and keep their text.
- **Related:** [ADR-0299](ADR-0299-euro-class-by-registration-year.md) (the other half of the same repair), [ADR-0295](ADR-0295-engine-types-for-every-model-series.md) (years and registered cars of the types). Issue [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869). State: feature record `fleet_registered_proportions`, data record `kba_segment_age`, run manifest [fleet-registered-proportions-residents-2026-12-26](../runs/fleet-registered-proportions-residents-2026-12-26.yml). Code: `braunschweig.synthesis.vehicles.registered_proportions`, `braunschweig.synthesis.vehicles.model_age`, `braunschweig.synthesis.vehicles.variant_power`.

## Context

The model gave some vehicle types more cars in the region than they have in all of Germany. Behind it was one pattern: a step asked for a property and took whatever type had it, however rare. It had four sources:

- **The age came without the model series.** A series got the ages of its segment. Only a car whose series had no type at all of its age changed the series. So a series could have many cars from years in which hardly any were sold, and the few types of these years got all of them.
- **The ages of a segment came from the survey.** MiD sorts the models into segments in its own way. Its off-road cars, for example, are a much smaller group than those of the KBA. It has no class for motorhomes, which got the ages of all cars. And it finds fewer cars of 30 years and more than are registered.
- **The power classes of the survey had no bound.** They could turn a type with a few cars into the main type of a series, if no other type had the class.
- **The exchange of Euro classes asked only whether a type fits.** One registered car was enough to take any number of cars. A car could also move to an age that its series hardly has.

A car for which its series had no type of its age kept a type drawn at random.

## Decision

With `fleet_registered_proportions_enabled` (default, production):

1. **The register gives the ages of a segment, the survey the differences between households.** The KBA publishes no ages per segment. They are built from the registered cars and years of the vehicle types (`kba_segment_age.csv`) and scaled to the KBA counts by segment, by age and by drive type. The survey still says how much older the cars of poor households are than those of rich ones. The statuses of a segment add up to its registered ages.
2. **A model series has the ages of its registered cars.** Within a segment and drive type, the series and the ages of the region are matched in these proportions. Every car keeps its age, and the number of cars of every series stays, except where point 3 cuts it. The series are drawn from national counts, so the districts have no mix of their own that this could blur.
3. **One bound for everything the register does not say.** `fleet_registered_proportions_max_ratio` is the bound. It holds in each of these steps:
   - No economic status gets more than this multiple of the registered share of an age band.
   - No model series gets more cars of an age than this multiple of its registered share, neither in the match of point 2 nor in the exchange that also changes ages. In the match, the other series of the segment and drive type take the rest. If all of them together may not have enough, they all get the same multiple. In the exchange, cars that a series already has beyond the bound may stay.
   - No power class gets more than this multiple of its registered share within a series and age.
   - A car may only change to types that together hold enough registered cars of its series and age: if all its cars did so, no type would exceed the multiple.
4. **A car without a type of its years** gets the types of its series that were sold closest to them, by registered cars. `power_source` calls them `stock_nearest`.
5. **In-commuters** have no engine step. For them only the ages change.

A missing table stops the run. With the switch off, none of this is read.

## Assumptions

None of these is validated.

- **ASSUMPTION: the bound is 5.** The table [rare_vehicle_types.csv](../runs/artifacts/fleet-registered-proportions-residents-2026-12-26/rare_vehicle_types.csv) compares it with 3, 10 and none. A lower bound keeps rare types rarer, but the cars then fit the power classes of the survey less closely, and more of them have a Euro class that their type cannot have.
- **ASSUMPTION: the old cars that the vehicle types miss are spread over the segments like those of the types.** The types of the segments hold less than half of the registered cars of 30 years and more. Most of the others are probably among the cars that the KBA assigns to no segment. The model spreads these over all segments (feature record `fleet_consistency_v2`).
- **ASSUMPTION: the cars of a type are spread evenly over the years in which it was sold,** as in ADR-0242.
- **ASSUMPTION: household cars are as old as all registered cars** of their segment and drive type, company cars included. The KBA table by age and drive type does not separate them.
- **ASSUMPTION: a segment that the survey lacks** has the economic statuses of all cars.

## Rejected

1. **The ages of the segment from the survey, only bounded.** This was tried first. Germany as a whole then has the KBA ages, but the cars of 30 years and more that the survey misses in the larger segments end up in all of them. Small cars of this age became several times too common, and with them their few types.
2. **The registered ages without the survey.** The register does not know the income of the households. The difference between poor and rich ones would be lost.
3. **Fitting the cars of the region to the KBA ages.** These are the ages of Germany. The region has its own mix of segments and households, so its cars may be older or younger.
4. **Drawing the series by the age of a car alone.** The number of cars per series would then follow the estimated years of the vehicle types and move away from the KBA counts.
5. **A bound on the cars of each type over all steps.** The steps would have to be solved together for the whole region. The bound on every single step removes nearly all of the pattern.

## Limits

- **The bound holds for each step, not for their sum.** Ages, series, power class and exchange can each lift the same type. The manifest counts the types that are still too common.
- **Old cars rest on few types.** The few types of 30 years and more also stand for the old cars without a segment. So some of them, mostly diesel cars, are still many times too common.
- **The register counts cars, not their use.** Many cars of 30 years and more are vintage cars that are seldom driven. The model lets their households use them like any other car.
- **The split of the region into engines below and above 100 kW** (ADR-0239) comes after the bound and can take a type slightly beyond it.
- **Hydrogen cars** are few, and a third of them are of an age for which no type has known years. The log names the gap for every drive type.

## Consequences

- The next fleet run changes the age, model series and engine of most household cars, and the age of many in-commuter cars. The number of cars per district, segment and drive type follows the same tables as before. The ages of a segment change most for motorhomes, off-road cars and sports cars.
- With the switch off the fleet is the one before this decision.
- `household_report.json` counts the source of the ages under `ages`. The log warns when many cars have no registered ages.
- The cache tokens of both fleet stages now cover every table that their draw reads. Before, some were missing, and a changed table did not start a new draw.
