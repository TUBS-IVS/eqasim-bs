# ADR-0242 · 2026-12-13 · Weight engine variants by age and stock

## Status

Enabled for strict household matches in [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-24: with `fleet_powertrain_first_enabled` on (production) more types have
registered cars and a period, some of them estimated, and for gas cars and motorhomes a type
counts with only a part of its cars ([ADR-0295](ADR-0295-engine-types-for-every-model-series.md)).

Pointer 2026-12-26: with `fleet_registered_proportions_enabled` on (production) the survey lifts a
power class only up to a fixed multiple of its registered share, and a car without a type of its
years gets the types sold closest to them ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).

## Context

The previous exact draw was uniform over a model family and compatible fuel.
It could assign a Golf I GTI to a car younger than five years. Catalogue counts
also gave rare performance derivatives as much weight as common engines.
[ADR-0239](ADR-0239-condition-weak-engine-matches-on-survey-power.md) addresses
weaker matches. Neither a type key nor the model family uniquely identifies a
vehicle's build year.

## Decision

Use `fleet_variant_age_power_enabled` under strict HSN/TSN matching and power
conditioning. Keep the original random draws and change only complete engine
rows. Switching it off skips the extra input, grouping and replacement draws.

1. Join the [local aggregate](../registry/data/fleet_variant_power.yml) by HSN,
   TSN and catalogue kW. Count each key once within a strict family and fuel.
   Use [FZ 6.1](https://www.govdata.de/suche/daten/fz-6-2026-bestand-an-kraftfahrzeugen-und-kraftfahrzeuganhangern-nach-hersteller-und-typen-am-1-) national stock on 1 January 2026
   as a prior. Omit absent counts and conflicting catalogue records.
2. Prefer manufacturer dates matched to an engine, body and rating. For example,
   the [Golf VI 1.4 TSI, 118 kW](https://www.volkswagen-newsroom.com/en/vehicle-data-golf-6-profile-19485)
   ran from 2008 to 2012. Its [Variant counterpart](https://www.volkswagen-newsroom.com/en/vehicle-data-golf-6-variant-profile-19529)
   ran from 2009 to 2013. For selected Golf hatchbacks use the
   [generation](https://www.volkswagen-newsroom.com/en/50-years-of-golf-2024-17906) and narrow the start by assignment
   year when compatible. Exclude body derivatives with different production
   runs. Otherwise use the [KBA SV 4.2](https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf) type-code assignment
   year plus four years as an assumed window covering one age band. The KBA
   date is administrative. A complete German history of production ends by
   engine is unavailable in these inputs.
3. Intersect each interval with the age band in the existing emissions model's
   reference year (2024). The 30+ band stays open. Multiply stock by the
   fraction of years overlapping the band, assuming equal exposure through
   the reference year. Registration and production can differ. The vintage of
   the German stock is newer than the simulated fleet. If there is no overlap
   or usable stock with dates, preserve the original exact engine and mark
   the reason in `power_source`. The stage does not redraw the family or age.
4. Use national MiD B1 car weights for petrol and diesel by segment, propulsion
   and age (2023 minus build year, valid 1980–2023). Apply the ADR-0239 kW/PS,
   household and weight screens. Split at 65, 100, 130 and 180 kW to include
   the published A7.2 boundary. Pool ages if fine support fails. Without a
   pooled target, retain stock weights. Keep electrified drives outside the
   exact survey adjustment. Peak and system power still require a separate
   reviewed catalogue example.
5. Within each survey cell, use iterative proportional fitting on the family by
   power-class table. Preserve each family's vehicle count, structural zeros,
   mass in unsupported bins and within-bin stock ratios. Limit fitting to 30
   iterations because some margins are infeasible. A fixed class cannot change.
   Apply the existing regional odds contrast on common support with paired
   draws, accepting only a smaller absolute full-stock error by drive.
   Vehicle-specific streams use the existing seed and household/vehicle IDs.

## Consequences

The [paired diagnostic](../runs/fleet-variant-power-2026-12-13.yml) uses repeated
test households. The [full regional replay](../runs/fleet-variant-power-residents-2026-12-13.yml)
uses an archived PopulationSim export. Both measure calibration fit, including
the remaining diesel mean error. FZ counts describe stocks
of survivors. The heuristic window can exclude long-running engines. A high
proxy rate warns about limited period evidence. No model-year precision is
claimed for the selected catalogue examples. The procedure changes descriptive
attributes, leaving age, Euro class, MATSim vehicle types and HBEFA intact.
