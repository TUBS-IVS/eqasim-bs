# Post-run road-traffic emissions (HBEFA)

Method of the feature `post_run_emissions` (issue #688). Why it is built this way and what was
rejected: [ADR-0209](../decisions/ADR-0209-post-run-emissions-are-read-only-stages-on-the-run-archive.md).
Per-stage contracts and config keys: the stage records `braunschweig.data.hbefa`,
`braunschweig.emissions.inputs`, `.events`, `.summary` under `docs/registry/stages/`.
Rules for maintainers: [`docs/codebase/notes/post-run-emissions.md`](../codebase/notes/post-run-emissions.md).

## What it computes

Emissions of the simulated road traffic of one finished MATSim run, per pollutant and per vehicle
group, from the run's events. The pollutants are the components the HBEFA tables hold; in the
HBEFA 4.1 layout these are 23 warm components (CO2, NOx, PM, fuel consumption and others, with
three non-exhaust components: `PM_non_exhaust`, `PM2_5_non_exhaust`, `BC_non_exhaust`) and 18 of
them for cold starts. The emission factors come from HBEFA (Handbook Emission
Factors for Road Transport); the calculation is done by MATSim's emissions contrib through its
tool `org.matsim.application.analysis.emissions.AirPollutionAnalysis`. The pipeline adds what the
tool needs and does not have: HBEFA keys on the vehicle types, an HBEFA road type on every link,
a check of every lookup before the hours-long run, and a summary that says how much of the
driving was answered by which table level.

Every output is **model output**. Nothing is compared to an observed or published emission
figure, because none is in the repository.

## Chain

```
braunschweig.data.hbefa -> braunschweig.emissions.inputs -> braunschweig.emissions.events -> braunschweig.emissions.summary
```

The stages read the run archive `<output_path>/matsim_output` and write only into their own stage
directories. They are in no run list; request `braunschweig.emissions.summary` with the
configuration of the archived run plus the four table paths and the computation method.

## Vehicle types

Committed tables decide, per vehicle type of the archive, what the tool gets
(`braunschweig/emissions/vehicle_type_rules.csv`, `technology_names.csv`):

| Vehicle type | Treatment | Basis |
|---|---|---|
| fleet types `car_*` | own technology, size class and emission concept; three technology names translated to the contrib's ids | fleet synthesis (ADR-0019, ADR-0021) |
| `default_car` | HBEFA passenger-car average | as written by the vehicle stage |
| `heavy_truck` | HBEFA heavy-goods-vehicle average, with the cold-start factors of HBEFA 5.1 | ASSUMPTION, owner decisions 2026-11-26 and 2026-12-17 |
| `default_car_passenger` | emits nothing | ASSUMPTION, owner decision 2026-11-26 |
| transit types (Bus, Rail, Tram, ...) | emit nothing | ASSUMPTION, owner decision 2026-11-26; public transport is not simulated on the network |

Any other type raises. One translation is unverified: `petrol (hybrid)` -> `petrol (4S)`
(the contrib has no hybrid technology id; status `ASSUMPTION_unverified` in the table).

## Road types

HBEFA factors depend on a road type per link (for example `URB/Local/50`). The method is a
faithful port of MATSim's `OsmHbefaMapping`: OSM highway class plus speed give the HBEFA class and
speed band (`braunschweig/emissions/osm_hbefa_road_classes.csv`). Known properties of that
mapping, kept on purpose and documented in `braunschweig/emissions/road_types.py`: every link is
urban (`URB/`), every motorway is `MW-Nat.`, and the speed is clamped into the class range.

The port was compared with the original link by link on the network of a 100 % run and gives the
same road type on every link a car or truck may use (run manifest
`emissions-road-type-parity-2026-11-26`). That holds for one version of the original, so the
calculation stage refuses a pipeline jar whose mapping classes differ from the proven ones
(`braunschweig/emissions/road_type_proof.py`). Equal to the original does not mean right for the
road: the properties above remain.

LIMITATION: the model network's free speeds are not legal speed limits everywhere, so the speed
band comes from the clamp on many links. How this interacts with the computation method
`StopAndGoFraction` is untested.

## Speeds of the run

A run may lower the free speed of a link for part of the day (30 km/h at night) and may give links turn
lanes. The emissions contrib compares the average speed of a drive with one free speed per link and knows
no time of day. The view therefore holds such a link once more for every other speed (a twin link), and a
drive is priced on the twin when the vehicle entered the link in that period. Results are reported on the
links of the run. For a run with speed changes or turn lanes every drive is compared with its free speed
before the calculation starts; an unexplained excess stops the chain.

LIMITATION: how much a twin corrects depends on the computation method. `StopAndGoFraction` uses its free
speed; `AverageSpeed` knows only the road type, which often stays that of the faster road. The input stage
counts these cases and warns (ADR-0209 E2).

ASSUMPTION: a vehicle that parks on a link with turn lanes is priced at free flow on the whole link,
because the simulation ends its drive at the end of the link's first lane. Reasons and rejected
alternatives: ADR-0209 E1 to E3.

## Pre-check and fallback

The tool has no lookup counter and stops at the first key it cannot find. The input stage
therefore replays the tool's lookup order on the key columns of the tables, per vehicle type, road
type and pollutant component: detailed table, technology average, average table. It records which
level answers each type and stops before the Java run when

- a lookup has no answer at all,
- under `AverageSpeed`, a vehicle category has no free-flow speed for a drivable road type in the
  table the tool builds its speed table from (the detailed warm table whenever it is loaded;
  ADR-0209 B8),
- more drivable link length than allowed has no HBEFA road class, or
- more fleet types than allowed are answered below the detailed table.

Both bounds default to 0: a fallback has to be accepted on purpose. After the run the summary
reports the same fallback weighted by vehicle-km.

## Outputs and units

| File (summary stage) | Content |
|---|---|
| `emissions_by_pollutant.csv` | `total_kg` over the whole simulated time, `before_24h_kg`, `after_24h_share`, `gram_per_vehicle_km`, `unit_total`, `unit_per_vehicle_km` |
| `emissions_by_vehicle_group.csv` | `total_kg` per pollutant and vehicle group, `unit_total`, with the group's scaled vehicle-km |
| `emissions_by_vehicle_class.csv` | `total_kg` per pollutant and vehicle class (`car`, `heavy_truck`, `unclassified`), `unit_total`, the class's own scaled vehicle-km, `gram_per_vehicle_km` over them, `unit_per_vehicle_km` (issue 837) |
| `emissions_vehicle_km_by_type.csv` | whole-network vehicle-km per vehicle type (sample and scaled), with its group, HBEFA category and class (issue 837) |
| `emissions_summary_report.json` | both tables, archive, sha256 and `Case` of each HBEFA table, settings, sample size, fallback share, excluded types; for a run with speed changes or turn lanes `run_speeds`: the counts of the speed comparison and the cap the tool used |
| `emissions_per_link_cordon_corrected.csv`, `emissions_per_vehicle_type_cordon_corrected.csv` | the tool's per-link and per-vehicle-type files without the cordon cold starts (only with the correction on; the indicators read these) |
| `cordon_cold_starts_report.json` | cordon departures by class, lookup levels, subtracted amount per pollutant and group with units, route and 24:00 counts, negative link values |

- **Units per pollutant:** `total_kg`, `before_24h_kg` and `gram_per_vehicle_km` are kg and g
  per vehicle-km only for mass pollutants. `FC_MJ` is in GJ and MJ per vehicle-km, `PN` in
  thousand particles and particles per vehicle-km; each row names its unit in `unit_total` and
  `unit_per_vehicle_km` (ADR-0209 B6).
- **Scaling:** the tool multiplies by `1 / sample size`; nothing is scaled again. The events
  stage refuses a `sampling_rate` that differs from the rate the archive was simulated with.
- **After 24:00:** the tool's total, per-link and grid files drop every emission from 24:00 on;
  its per-vehicle-type file does not. Totals are taken from the per-vehicle-type file and the
  difference is reported as the after-24:00 share.
- **Vehicle-km:** full link length per `entered link` event, per vehicle type; sample values,
  scaled only for grams per vehicle-km.
- **Vehicle classes:** a class is the HBEFA vehicle category the chain gives the type
  (`PASSENGER_CAR` -> `car`, `HEAVY_GOODS_VEHICLE` -> `heavy_truck`; the rules table for named
  types, the archive's engine attributes for `car_*`). The quality groups above mix both classes
  (`average_table_by_choice` holds `default_car` and `heavy_truck`), so the classes are a second,
  independent split. An emitting type of another category is `unclassified`: counted, warned about,
  never dropped, so the classes add up to the total. The value per vehicle-km of a class divides
  by that class's own vehicle-km. With the cordon correction on, the classes are priced on the
  corrected per-type values, like the totals.
- **Cordon cold starts (ADR-0209 B9):** with `emissions_cordon_cold_start_correction` on (the
  default) the totals of both tables are corrected; `emissions_by_pollutant.csv` keeps the tool's
  own values in `total_kg_uncorrected` and `before_24h_kg_uncorrected`. Off, every output is as
  before. The events stage's other files (per network mode, per-link per metre, the grids) stay
  uncorrected: a reader that mixes them with the corrected totals mixes two bases.
- **Negative link values:** HBEFA's negative NOx/NO2 cold-start excess leaves a few links slightly
  negative. They are kept, counted and reported; the summary and the climate stage raise only above
  a share of the per-link total (default 1e-6).

## What is not covered

Public transport, trips within one link, any traffic that is not in the simulation, and road
gradient (the tool ignores the tables' `Gradient` column).

LIMITATION, cold start: the tool counts the cold-start excess only up to a trip length of 2 km
(HBEFA distance classes 0-1 and 1-2 km). Against HBEFA 5.1's longer trip classes, at average
parking time, it keeps for cars most of the excess of CO and HC, 82 % of NOx and about half of CO2;
for heavy goods vehicles 27-63 %. After more than 12 h of parking (+10 °C) it keeps a little less
(car NOx 79 %, heavy goods vehicle NOx 29 %). This cut is stated, not corrected (ADR-0209 B5, B9).
A vehicle's first departure counts as a start after more than 12 h of parking, also where it
enters the model at the cordon already warm; the summary takes exactly these cold starts out
again (ADR-0209 B9). ASSUMPTION: every vehicle entering at the cordon is warm; a car that leaves
the area and comes back keeps the cold start the tool computed from its stay outside.
