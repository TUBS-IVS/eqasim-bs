# ADR-0291 · 2026-12-23 · The drive type of a car is drawn before its model series

- **Status:** accepted (2026-12-23). No validation result is stated (see Limits).
- **Amends:** [ADR-0020](ADR-0020-fleet-internal-consistency-v2-income-coupled-vehicle-age.md) (the type catalogue no longer decides which drive types a model series has), [ADR-0085](ADR-0085-rake-every-powertrain-per-kreis-not-only-the-electric-mass.md) (the model series no longer restricts the drive type, so the amendment of 2026-12-13 on battery-electric-only series has no effect; the district rake stays, on other rows), [ADR-0290](ADR-0290-household-fleet-margins.md) (its limit on these series). All three describe the setting `fleet_powertrain_first_enabled: false` in these points and keep their text.
- **Amendment 2026-12-30:** the district rake no longer aims at the mean of the shares of the places, but at the district's own shares, without the factors of the municipality and of the 5 km grid cell. With `fleet_district_shares_after_place_factors_enabled` off it does what decision 3 below says, see [ADR-0304](ADR-0304-a-district-keeps-its-drive-types-after-the-place-factors.md).
- **Related:** [ADR-0295](ADR-0295-engine-types-for-every-model-series.md) (the vehicle types of every series for the engine step), [ADR-0243](ADR-0243-match-household-models-to-final-ages.md) (series are exchanged between cars of one district, segment and drive type afterwards; unchanged). Issue [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869). State: feature record `fleet_powertrain_first`, data records `kba_fleet_derived` and `kba_model_gas_hydrogen`, run manifest [fleet-powertrain-first-residents-2026-12-23](../runs/fleet-powertrain-first-residents-2026-12-23.yml). Code: `braunschweig.synthesis.vehicles.model_given_powertrain`, `braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet`.

## Context

The fleet step drew the segment of a car, then its model series, then its drive type. The series came from the national stock of its segment, which knows no district, municipality, grid cell or income. The series then restricted the drive type to the ones registered for it.

Some series exist only as battery-electric cars. They hold about 2 % of the cars of the KBA stock and half of the battery-electric ones. So about 2 % of the cars were battery-electric everywhere, before the place of the car was asked. The district rake can only scale the battery-electric cars of the other series. This had three consequences:

- A district whose table lies below about 2 % could not reach it. In the region this was Salzgitter.
- Differences between municipalities, grid cells and incomes reached the fleet only in part. The rake corrects the level of a district, not the differences within it.
- The drive type shares of a segment followed the series that happened to exist only as battery-electric cars, not the segment table.

The scraped type catalogue (`hsn_tsn_lookup.csv`) added a second error. It decided which drive types a series can have, but it files many types under another name than the KBA: the petrol Ford Ecosport as "Eco Sport", the electric Mercedes GLA as "EQA". Every Ford Ecosport was therefore a diesel car, while 3 % of the registered ones are.

The run manifest holds the sizes.

## Decision

With `fleet_powertrain_first_enabled` on (default, production):

1. **Order.** The segment is drawn as before. Then the drive type is drawn from the shares of the place (district, municipality, grid cell) and the income factor. Then the series is drawn from the national stock of its segment **and** drive type. A series that exists only as a battery-electric car can only be drawn for a battery-electric car, so its share follows the battery-electric share of the place. The segment shares are of 1 January 2025, the series of 1 January 2026. Three series that the KBA moved to another segment in between, above all the Dacia Sandero, count in their old one (`SEGMENT_OF_THE_SHARES`). This rule has to go once both tables have the same date.
2. **Petrol and diesel depend on the segment.** KBA FZ 27.10 publishes only the sum of petrol and diesel per segment, so the shares of a place split the two alike in every segment. The series know the split: the odds of diesel against petrol of the place are multiplied by the odds of the segment over the national odds. The sum of both stays.
3. **The district rake counts expected cars.** As before it brings every drive type to the mean of the shares of the places over the cars of the district. But a row is no longer a car in the segment it drew. It is a home (place and household status) in one of the segments its cars can draw, with the shares of the place for that segment, and it counts as many cars as are expected there. With the drawn segments alone, a district with few cars would undo point 2. This matters for in-commuters, who come from many districts, and most of all in small samples. Where the municipal split of electric cars into battery-electric cars and plug-in hybrids applies ([ADR-0125](ADR-0125-gemeinde-bev-phev-composition-from-fz2717-level-from-the-2026-share.md)), it stays out of that mean, so it still leaves the split of the district alone.
4. **The registrations decide which drive types a series has.** Diesel, hybrid, plug-in hybrid and battery-electric cars per series are the ones the KBA counts. The type catalogue no longer rules any of them out.
5. **Gas and hydrogen cars have their own table.** The KBA counts them as petrol cars of their series. `kba_model_gas_hydrogen.csv` splits them off. The registered cars of the vehicle types built for gas show which series left the factory with gas. ASSUMPTION: the other gas cars of a marque were converted later and are spread over its series like its petrol cars. The result is then scaled to the gas cars of every segment (KBA FZ 27.10) and marque (KBA FZ 27.11). Hydrogen cars are in the collective entry of their segment, because no hydrogen series has enough cars for a row of its own. ASSUMPTION: the few other cars, mostly on ethanol, are spread like all cars counted as petrol.
6. **The engine step needs vehicle types for every series and drive type.** They are the subject of [ADR-0295](ADR-0295-engine-types-for-every-model-series.md).
7. **A missing table raises.** There is no fallback to the order before. The switch off is the way back and draws the same cars as before.
8. **Household cars and in-commuters** use the same order. `fleet_kba_bev_only_enabled` has no effect while the switch is on, because point 1 already keeps its rule.

## Assumptions

None of these is validated.

- **ASSUMPTION: within a segment and drive type, every district has the national mix of model series.** No open source publishes series per district. This was assumed before as well, but without the drive type.
- **ASSUMPTION: the odds between segments hold everywhere.** Diesel is as much more frequent among utilities than among superminis in every district as in Germany.
- **ASSUMPTION: the income factor.** It is the Germany-wide gradient of MiD 2023 (`mid2023_antrieb_by_status.csv`), applied within each district ([ADR-0082](ADR-0082-fleet-realism-round-2-review-fixes-and-three-data-enhancements.md)). It is not new, but it now reaches the fleet in full, except in districts with few cars (see Limits).

## Rejected

1. **Only turning the order, without point 2.** The shares of a place then give every segment the same diesel share, about a third. In the national stock diesel is 1.5 % of the petrol and diesel cars among minis and 98 % among motorhomes.
2. **Scaling the battery-electric-only series per district.** It repairs the level of a district, not the differences between municipalities and incomes.
3. **Letting the type catalogue rule out drive types** and moving these cars to the other drive types of their series. A type that is missing under the name of the series is nearly always there under another one, so this moves cars that the KBA has counted.
4. **Ruling a drive type out without moving its cars.** Series whose main drive type is missing in the catalogue would nearly vanish from the fleet, for example the Ford Ecosport.
5. **Dropping the type catalogue without the types of ADR-0295.** The drive types are right then, but more cars get an engine of another series of their brand.
6. **Drawing the series of a gas car like that of a petrol car.** Gas is not spread like petrol: 10.5 % of the registered Dacia run on gas and 0.6 % of the VW (`kba_brand_powertrain.csv`).

## Limits

- **Gas cars per series are an estimate.** Their number per marque and segment is of 1 January 2025, the series are of 1 January 2026. The marques of the gas cars among motorhomes are unknown.
- **Two KBA tables disagree on battery-electric cars** of the upper middle class: 2.2 % in the segment table, 5.2 % in the series tables. The drive type follows the segment table, so electric series of this segment are rarer than registered.
- **The income factor is neutral for a district, not for a municipality.** The shares of a municipality come from its registrations, which already carry the income of its households. A municipality with richer households than its district therefore gets slightly more battery-electric cars than it asks for, a poorer one slightly fewer.
- **The income factor fades in districts with few cars.** The rake holds the level of a district with the cars that are there, so a single car gets the level of its district whatever the status of its household. This concerns in-commuters from districts that send few of them, and small samples. It was so before.
- **Consistency check, no validation.** The surveys behind the income factor and the household tables are the ones the fleet is compared with.

## Consequences

- The next fleet run draws battery-electric cars where the tables put them: districts reach their share, and the differences between municipalities and incomes arrive. Model series, engines, power and ages change for many cars. Every result that reads the fleet changes; population and routing inputs do not.
- With the switch off the fleet is the one before this decision.
- With the switch on, the column `powertrain_feasibility` says `model_constrained` for every car with a model series. The log says how many of the cars counted as petrol run on gas and hydrogen (`[model_given_powertrain]`) and how many cars of a draw have no series (`drive type before model series`). The second count is also in the report files of both stages (`model_series`).
