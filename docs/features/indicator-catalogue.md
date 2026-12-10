# Indicator catalogue (UCFL MOB-03 to MOB-07)

Method of the feature `indicator_catalogue`. Why it is built this way and what was rejected:
[ADR-0221](../decisions/ADR-0221-indicator-catalogue-is-one-yaml-computed-post-run-from-the-archive.md).
The indicators themselves (definition, unit, sources, model link, assumptions) live in ONE file,
[`braunschweig/indicators/catalogue.yml`](../../braunschweig/indicators/catalogue.yml); this page
explains how to read and run it and does not repeat it. Maintainer rules:
[`docs/codebase/notes/indicator-catalogue.md`](../codebase/notes/indicator-catalogue.md).

## What it is

A literature-based catalogue of indicators of urban structure (MOB-03), travel behaviour (MOB-04),
transport climate impact (MOB-05) and transport-system performance, with the hypotheses of MOB-06
and the confounders that bound them (ADR-0221 D13), and two stages that compute every computable indicator after a run:

| Stage | Reads | Writes (own stage directory) |
|---|---|---|
| `braunschweig.indicators.compute` | run archive, `data.spatial.municipalities`, `braunschweig.data.bbsr.regiostar` | `indicators_long.csv.gz`, `indicator_relations_gemeinde.csv`, `indicators_report.json`, `link_zones.csv.gz` (zone of every link per zone system), `zone_areas.csv` |
| `braunschweig.indicators.climate` | `braunschweig.indicators.compute` (incl. `indicators_long.csv.gz`, `link_zones.csv.gz`, `zone_areas.csv`), `braunschweig.emissions.summary`, `emissions_per_link.csv` and `emissions_per_vehicle_type.csv` of `braunschweig.emissions.events`, the vehicle-type lookups of `braunschweig.emissions.inputs` | `climate_indicators_long.csv`, `climate_indicator_relations_gemeinde.csv` (gradient check of the hypotheses with a climate indicator), `climate_indicators_report.json` |

Model status per indicator: `computed`, `pending_emission_factors` (implemented, needs the HBEFA
5.1 tables of issue 688), `offline_possible` (post-run computable, not implemented), `needs_external_data`,
`not_in_phase_1`, `not_modellable`.

## How to read a value

- Every value refers to ONE simulated average working day of one simulation seed; no annual value
  and no uncertainty interval is produced yet.
- Person-based indicators are ratios over the residents of a cell (zone x person group); the table
  keeps numerator, denominator and the number of sampled residents. `low_sample` cells are kept and
  flagged.
- Totals (vehicle-km, densities, trips per day, fleet) are scaled by 1 / sample size of the archive.
- Network-based totals follow the territorial principle (all vehicles on the links of a zone);
  per-capita climate values exist in two named forms (CI03 territorial ratio, CI07 footprint).
- All values are MODEL OUTPUT. None is compared to an observed reference by these stages; a
  plausible value is not a validated one.

## How to run

Request the stage explicitly (it is in no run list), with `output_path` pointing to the run:
`braunschweig.indicators.compute`. Settings and their reasons: section `settings` of the
catalogue; keys `indicators_*` with defaults in `braunschweig/indicators/compute.py` (`DEFAULTS`).
The climate stage needs `indicators_co2_pollutant`, `indicators_energy_pollutant` and
`indicators_air_pollutants` (no defaults) and the emission chain of ADR-0209.

Excel view for the project partners: `python -m braunschweig.indicators.catalogue --xlsx <path>`.

## Limitations that bound every reading

Straight-line access distances; facilities counted without size; the car network is not the street
network; synthetic car fleet (not the register); trips truncated at the model border; one working
day; one seed. Each indicator names its own limits in the catalogue.
