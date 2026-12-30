# ADR-0304 · 2026-12-30 · A district keeps its own drive type shares after the factors of its places

- **Status:** accepted (2026-12-30). Not validated. Measurement on a full population: run manifest [fleet-district-shares-residents-2026-12-30](../runs/fleet-district-shares-residents-2026-12-30.yml).
- **Amends:** [ADR-0081](ADR-0081-fleet-data-regionalization-ceiling-and-multi-vintage-provenance.md) (point 5, the 5 km grid factor, which was said to keep the electric share of a municipality), [ADR-0085](ADR-0085-rake-every-powertrain-per-kreis-not-only-the-electric-mass.md) (what the district rake aims at. Its alternative (c) rejects a target without the place factors because that would undo them. It does not: the rake multiplies a drive type by the same number for every home of a district, so the differences between the homes stay), [ADR-0290](ADR-0290-household-fleet-margins.md) (its limit on the 5 km grid, which says the same of a municipality and a district), [ADR-0291](ADR-0291-drive-type-before-model-series.md) (what the district rake aims at) and [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md) (its assumption that company cars follow the grid factor, which no longer applies in Braunschweig and Wolfsburg). In these points they describe the two switches below off.
- **Related:** issue [#913](https://github.com/TUBS-IVS/eqasim-bs/issues/913). State: feature records `fleet_district_shares_after_place_factors` and `fleet_grid_tilt_skips_company_fleet_cities`. Code: `braunschweig.synthesis.vehicles.fleet_sampling_de`, `braunschweig.synthesis.vehicles.cars.household`, `braunschweig.data.kba.fleet_tables`.

## Context

A home gets the drive type shares of its district, multiplied for electric cars by two factors: private electric share of the municipality over that of the district, and electric share of the 5 km cell over the mean of its municipality. The shares are then scaled to 1 again. Both factors have a mean of about 1, and the code claimed that they therefore keep the total.

They do not. With the share `p` and the factor `f`, the scaled share is `f p / (1 - p + f p)`. This curve flattens as `f` grows, so a home with a high factor gains less than the homes with a low factor lose. The mean falls below `p`, and the more so the further the factors lie apart.

Nothing brought the district back to its table. The rake of the draw (ADR-0085) corrects the drive types of a district, but with the drive type drawn first (ADR-0291) it aimed at the mean of these scaled shares.

A replay of the household vehicle stage on a stored full population showed it. Its figures are in issue #913 and, as arm `base`, in the [run manifest](../runs/fleet-district-shares-residents-2026-12-30.yml):

- The company cars of Wolfsburg got fewer battery-electric cars than the district's own share, by more than the sampling error. Without the holder drawn first the household cars of the city fell short of their table in the same way.
- One cell of Wolfsburg, the one with the commercial registrations of the car plant, has several times the electric share of the eight others. The mean factor over the cars is 1 and no factor is clipped, so neither the weighting nor the clip is the cause.
- Residents of that cell were electric almost four times as often as their neighbours.

## Decision

1. **The rake aims at the district's own shares** (`fleet_district_shares_after_place_factors_enabled`, default and production on). They are the shares of the district for every segment, without both factors and, as before, without the income factor and the split of electric cars between battery-electric and plug-in cars by municipality. The shares a car is drawn from keep both factors, so the factors only move electric cars between the places of a district. This needs the drive type to be drawn first; otherwise the switch has no effect, which is logged.
2. **No grid factor for homes in Braunschweig and Wolfsburg** (`fleet_grid_tilt_skips_company_fleet_cities_enabled`, default and production on). `fleet_tables.COMPANY_FLEET_CITIES` names the two cities, for this step and for the household tables of ADR-0290. These cars are counted per district in `household_report.json` (`grid_factor_not_applied`), and neither as cars with the factor nor as a fallback of it.

The grid data, the formula of both factors and their clip stay. In-commuters have no place factors here, so their stage has neither switch.

## Assumption

**ASSUMPTION:** the registrations of Braunschweig and Wolfsburg describe company fleets, as in ADR-0290 for their Euro classes. The grid counts all registrations and has no split by holder, so its pattern in these cities is taken to be that of the company sites and not of the homes. No source with private registrations per cell is known, so this is not tested.

## Rejected

1. **Scale the grid factor so that every municipality keeps its share.** This needs a fit of its own per municipality, drive type and segment. The rake already does this for the district, and Braunschweig, Salzgitter and Wolfsburg, where the factors lie furthest apart (issue #913), are the only municipality of their district.
2. **Keep the pattern in the two cities and only restore their total.** The total would be right, but the residents of the plant's cell would still be electric several times as often as their neighbours.
3. **A threshold on the commercial share of the registrations instead of two named cities.** It adds a parameter without a source, and the same cities could be treated differently here and in the household tables.

## Evidence

- `tests/test_fleet_district_shares.py`: company cars in Wolfsburg with grid factors of 2.7 and 0.5 (mean 1). The rake aimed at 19.2 % electric cars where the district's own share is 22.0 %; with the switch it aims at the own share, and the homes with the high factor stay electric far more often.
- `tests/test_fleet_holder_first_stage.py`: no grid value of the two cities reaches the draw, the other district keeps its values and its mean, and the fallback count of the factor holds only cars of the other district.
- [Run manifest](../runs/fleet-district-shares-residents-2026-12-30.yml), a replay of the stage on a stored full population with no switch, the first one and both on: the electric shares per district against the own shares and the tables, and the electric cars by cell. One of its checks, fixed before the run, failed: it compared the cars of two arms one by one (see Limits). Its replacement, on the probabilities, passed.

The tests and the run show that the draw follows its tables, not that the tables are right.

## Limits

- **The own shares of a district are not exactly its table.** They are fitted per segment for the national size mix of the holder, and the company cars of the model have another mix. The rake aims at the own shares, so the difference stays ([run manifest](../runs/fleet-district-shares-residents-2026-12-30.yml), metric "Own shares of the districts against the register"). The former loss had partly hidden it: company plug-in cars now lie further above the register than before and company diesel cars further below it, while battery-electric cars come closer to it (same manifest, check 3).
- **Two arms of this stage cannot be compared car by car**, only by shares and by probabilities. The cars of a draw share one sequence of random numbers, so a car with another result changes the numbers of the cars after it, also in other districts ([run manifest](../runs/fleet-district-shares-residents-2026-12-30.yml), check 5).
- **Salzgitter** keeps one cell with a factor of about 4 (replay of issue #913), probably an industrial one. Only the total of the city is restored; its residents there stay electric too often if the pattern is that of company cars.
- **A municipality is not brought to a table of its own.** Its electric share follows from its factor and the rake of the district.
- **Braunschweig and Wolfsburg have no pattern inside the city** any more, except the one of the income factor. ADR-0081 counted much of the variation of the grid in the three large cities; how much of it is private is not known.
- **A population that covers a part of a district only** gets the shares of the whole district, whatever the factors of its municipalities.

## Consequences

- The drive types of household cars change in every district, and with them every result that reads the fleet. More electric cars are expected where the factors lie far apart, above all in Wolfsburg. The number of cars does not change.
- With both switches off the stage returns the former fleet (feature records).
