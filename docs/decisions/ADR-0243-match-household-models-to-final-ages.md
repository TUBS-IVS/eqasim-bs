# ADR-0243 · 2026-12-13 · Match household models to final ages

## Status

Enabled in [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-23: with `fleet_powertrain_first_enabled` on (production) the drive type is
allocated before the model series ([ADR-0291](ADR-0291-drive-type-before-model-series.md));
the matching below is the same in both orders, but more types have a period then
([ADR-0295](ADR-0295-engine-types-for-every-model-series.md)).

Pointer 2026-12-26: with `fleet_registered_proportions_enabled` on (production) every series takes the
ages of its registered cars. The rule below, which moves as few cars as possible, describes the switch
off ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).

## Context

The fleet samples a model before allocating drive and age. The household stage
then redistributes age and emission records by holder and area. In the archived
resident replay, 521 of 894 diesel cars aged at least 30 years had no compatible
stock and period. A later engine choice within the model could not resolve
these conflicts. Generic hybrid descriptions also admit plug-ins that have
no explicit plug-in token in the model name.

## Decision

With `fleet_model_age_matching_enabled` and the prerequisites of ADR-0242,
use B26 in place of B25. Keep upstream sampling and the district powertrain
rake. Once ages are final, assign model records to vehicles before selecting
engines. Use the same strict family and fuel pool and the same positive
stock-overlap criterion for both decisions.

Solve a transportation problem within each district, segment and drive.
Aggregate donors with identical initial ages and compatible age bands. Keep
the number in each age band fixed. A model may stay or move to a supported
band. Charge a remaining conflict one more than the maximum number of moves,
then minimise moves. Check integral margins and capacity and break ties
within groups by seeded vehicle order. Transfer brand, model and their
provenance together. Keep household, age, holder and emissions in place.
Weak matches and models without usable periods stay fixed. Report these
limits separately from age-matched choices.

The builder reads both assignment year and fuel code from KBA SV 4.2.
Use an exact HSN, TSN and kW join before constructing engine pools. SV 1
identifies 0008 and 0010 as hybrids, 0025 and 0026 as externally rechargeable
hybrids and 0015 as hydrogen fuel cell. The correction affects engine
eligibility only. It leaves the previously assigned vehicle drive intact.
Additional VW Golf VII engine windows and VW Passat, Polo, Opel Astra and
Corsa generation envelopes come from the manufacturer links in the builder.
Keep the later of a generation start and the assignment year. The five-year
assignment proxy remains an assumption wherever evidence is absent.

Keep rated BEV and combustion PHEV catalogue kW separate from documented
maximum or combined system kW. Only exact, rating-specific examples in B24
and B27 receive a maximum. Ordinary hybrids keep a generic catalogue label
unless B27 documents both combustion and system ratings. Exclude all three electrified
drives from weak-match MiD power weighting. Never sum motor ratings.

## Consequences

The model assigned to a specific household may change. The within-district
model totals and age distribution remain fixed. Scarcity of old models,
unobserved production dates and broad catalogue families leave some conflicts
unresolved. A compatible generation does not establish a precise build year.
Coverage of maximum output is selective. MiD responses do not establish which
power basis respondents used. Assess petrol and diesel separately in the
[paired resident replay](../runs/fleet-model-age-residents-2026-12-13.yml).

Switch the flag off to recover the prior ADR-0242 path, original catalogue
fuels and B24 only. Both local tables are built together.
