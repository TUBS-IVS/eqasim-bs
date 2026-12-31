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

**Tiers of the MS2.1 selection** (ADR-0221, decisions of 2026-12-18, amending the core set of owner
decision E1): the catalogue keeps all entries and gives each one `tier`: **A** climate impact (what
milestone MS2.1 assesses; the report leads with it), **B** explanation (urban structure and behaviour,
the MOB-06 relations), **C** further impacts (noise, air, safety, cost, health), **D** check and
external reporting counterparts. The block `tiers` of `catalogue.yml` holds each tier's role and
proposal anchor, the Excel view has the column `Ebene` and the sheet `Ebenen`, and
`python -m braunschweig.indicators.catalogue` prints the count per tier. 7 of the 12 tier-A entries
have no value yet, every emission and energy entry among them (CI01, CI04, CI14, CI15 wait for the HBEFA
5.1 tables; CI02, CI07 and CI16 are not built).

Model status per indicator: `computed`, `pending_emission_factors` (implemented, needs the HBEFA
5.1 tables of issue 688), `offline_possible` (post-run computable, not implemented), `needs_external_data`,
`not_in_phase_1`, `not_modellable`.

## How to read a value

- Every value refers to ONE simulated average working day of one simulation seed; no annual value
  and no uncertainty interval is produced. How a report turns a daily total into a yearly one (factors by
  vehicle class, and what they do not cover) is in the catalogue's setting note `annualisation`.
- Person-based indicators are ratios over the residents of a cell (zone x person group); the table
  keeps numerator, denominator and the number of sampled residents. `low_sample` cells are kept and
  flagged.
- Totals (vehicle-km, densities, trips per day, fleet) are scaled by 1 / sample size of the archive.
- Network-based totals follow the territorial principle (all vehicles on the links of a zone);
  per-capita climate values exist in two named forms (CI03 territorial ratio, CI07 footprint).
- All values are MODEL OUTPUT. None is compared to an observed reference by these stages; a
  plausible value is not a validated one. US13 is the exception in kind: observed land-use
  statistics, not model output, and not computed by the stages (external data).

## Two coverages of road emissions and energy (CI01, CI14, CI15)

The climate stage holds two coverages; they are kept apart by name, by the unit text of each row
and in `climate_indicators_report.json`:

| Indicator | Source file of the emission chain | Space | Time |
|---|---|---|---|
| CI01, CI05, CI15 (total) | summary of `braunschweig.emissions.summary` | whole network | whole simulated time |
| CI15 by technology | `emissions_per_vehicle_type.csv` of `braunschweig.emissions.events` | whole network | whole simulated time |
| CI01, CI04, CI15 by vehicle class | `emissions_by_vehicle_class.csv` of `braunschweig.emissions.summary` (summed from the per-vehicle-type file) | whole network | whole simulated time |
| CI14 (per zone, and CO2 per km2) | `emissions_per_link.csv` of `braunschweig.emissions.events` | territory: links inside the municipality union | up to 24:00 |

- **CI14 summed over the study area is below CI01** by the emissions on links outside the
  municipality union and by those after 24:00 (the tool's per-link file stops there). The report
  sets the study-area sum against the sum over all links of the file and the summary's
  before-24:00 value, so the size of each gap is visible.
- **A link belongs to the zone of its first vertex** (as for TS01); the key is the compute stage's
  `link_zones.csv.gz`. A long link crossing a border counts wholly to one zone. A link of the
  emission file that the network does not know stops the stage (broken join key); a link outside
  the territory is counted, not moved.
- **The density** (qualifier `<CO2 pollutant>/per_km2`) divides by the VG250 land area of the zone
  (`zone_areas.csv`; a grid cell is 1 km2). Emission per area is not concentration or exposure.
- **CI15 by technology** is the HBEFA technology of the vehicle type from the lookup pre-check of
  `braunschweig.emissions.inputs`, not the delivered energy carrier of an energy balance. A missing
  pre-check or a vehicle type with energy that the pre-check does not know raises; the emission
  summary refuses both already, so these are guards, not reachable outcomes. The report sets the
  sum over technologies against the summary total.
- **CI01, CI04 and CI15 by vehicle class** (issue 837; qualifier `<pollutant>/car` and
  `<pollutant>/heavy_truck`, next to the unchanged total rows): the class is the HBEFA vehicle
  category of the type (`braunschweig.emissions.totals`). CI04 of a class divides by that class's
  own whole-network vehicle-km, never by the territorial TS01, so the value no longer moves with the
  truck share. An emitting type of another category is `unclassified`: no row, its share of the
  emitting vehicle-km, the CO2 quantity and the energy is in the report, and above
  `indicators_max_unclassified_vehicle_share` (default 0) the stage stops. The crosswalk rows DNS
  11.2.a (freight) and 11.2.b (passenger transport) point to the classes `heavy_truck` and `car` of
  CI15.
- **CI03** is territorial: the CI14 study-area sum of the CO2 quantity (links inside the municipality
  union, up to 24:00) over the residents of the same municipalities. The report (block `ci03`) writes the
  whole-network total of CI01 beside it. CI01, CI05 and CI15 cover the whole network; their zone id
  `study_area` names the model network there.
- **CI16** (hourly profile), **CI07** (residents' footprint) and the territorial energy by carrier of
  **CI02** are not computed: the time-stamped per-vehicle emission events exist (optional stage
  `braunschweig.emissions.vehicle_link_events`, off by default), but no indicator stage reads them yet
  and no run on real HBEFA 5.1 tables exists. **TS06** splits the road vehicle-km, not yet the CO2
  (issue 833).

## Event-based indicators (TS06, TS04)

`braunschweig.indicators.traffic_events` reads `output_events` once more (the C1 car audit of
`vehicle_events` keeps its own pass) when `indicators_ts06_enabled` or `indicators_ts04_enabled` is on
(both default on; off, the long table keeps the content it had without them).

- **TS06** classes every road vehicle trip (one traffic interval of a car or truck, transit vehicles
  left out) per zone as `internal`, `start_end` or `through`, by where its two ends lie. A trip end
  next to the cordon activity `outside`, and a freight end the extraction tool trimmed, lies outside
  every zone; every other end lies in the zone of its link. The report block `ts06` counts trip ends,
  trips and vehicles per rule, so it shows how much of the split rests on each rule.
- **Conservation check, not a classification check.** Per zone the three relations add up to the
  vehicle-km from the events, which the report sets against TS01 (from `output_links`); above
  `indicators_ts06_max_conservation_difference_share` on the study-area sum the stage raises. A
  misclassified trip keeps its kilometres, so the check cannot catch it; the classification is tested
  on a hand-computed toy network (`tests/test_indicators_traffic_events.py`).
- **TS04** divides passenger-km by the capacity-km offered, per transit mode. Public transport runs in
  eqasim's schedule-based engine, not as vehicles in the QSim, so the passengers come from its
  `pt_transit` events (one per ride, with its in-vehicle distance; scaled by 1 / sample size) and the
  capacity-km from the schedule (route length x seats plus standing room of each departure's vehicle
  type in `output_transitVehicles`; not scaled: the schedule is complete). TS02 and TS04 leave out the
  next-day copies of the early departures (id suffix `_d2`): they serve late riders of the 30 h
  simulation and are no supply of the working day; the rides on them count. The engine has no capacity
  limit, so a value above 100 % is demand above the places offered. Transit vehicles moving in the
  QSim stop the stage (that source is not read); without `output_transitVehicles` TS04 is skipped with
  a warning.

## Where the MOB-06 gradient check runs

`relations.gemeinde_correlations` runs twice with the same rules (ADR-0221 D12):

- in `braunschweig.indicators.compute` on its own long table, writing
  `indicator_relations_gemeinde.csv`; a hypothesis naming a climate indicator is
  `indicator_missing` there, because the compute stage does not depend on the emission chain;
- in `braunschweig.indicators.climate` for exactly those hypotheses (`relations.hypotheses_beyond`),
  on the municipality rows of both long tables, writing `climate_indicator_relations_gemeinde.csv`.
  A hypothesis whose indicator exists in neither table (H09 and H10 until CI07 exists) stays
  `indicator_missing`.

## Unit guard of the climate stage

CI01, CI03, CI05 and CI14 label the CO2 quantity and the air pollutants as masses; CI06, CI14 and
CI15 convert the energy column to MWh. The stage checks the `unit_total` the emission summary
writes for every pollutant (since PR 744): `kg` for the CO2 quantity and each air pollutant, `GJ`
for the energy column (tool MJ / 1000). A missing `unit_total`, another unit (e.g. a particle
number) and an energy pollutant listed among the air pollutants all raise (`climate.check_mass_units`,
`climate.read_settings`); the report lists the checked units under `units.checked`. The per-link
file is the one the events stage names in its result (`files.per_link`, since PR 759).

## Overarching frame and export contract

Two blocks of `catalogue.yml` besides the indicators (ADR-0221 D14), each rendered as a sheet of
the Excel view:

- **`overarching_frame`**: per catalogue group, and for the headline indicators CI02 and CI07, the
  role in the Avoid / Shift / Improve framing of IPCC AR6 WGIII (plus `outcome` for emission
  totals) and the SDG, German-SDG and EU-SDG targets it relates to. The links to individual
  indicators of those sets are rows of `framework_crosswalk` with a relation word: `same` (the
  official definition at city-region scale), `counterpart` (same phenomenon, different definition,
  scope or unit; reported next to, never as, the official value) or `related` (thematic only). IPCC
  percentages are global literature statements; neither they nor any SDG or policy value is a
  target or reference for the region.
- **`export_contract`**: the format in which this work package delivers the long table to the
  project knowledge graph (one row = one observation; dataset metadata in a sidecar), each column
  with the standard that motivates it and what the present output holds (`present`, `partial`,
  `dataset_level`, `missing`). Owner decision of 2026-12-11 (ADR-0221): it is OUR delivery format;
  the partner work packages work with these data, and the format neither waits for an agreement
  nor adapts to a partner schema. Nothing is exported yet: no stage writes the `partial` and
  `missing` columns or checks the contract.

## Read status of the sources

Every entry of `sources` in the catalogue carries a `checked` field that says what was actually
read: metadata only, the abstract, the full text (and which version, e.g. a working paper instead
of the published article), a page or table number, or values extracted by a fetch tool that must
be spot-checked before quoting. A statement in the catalogue is only as strong as that reading. A
source marked "not re-read" was not opened again when the catalogue text was written from the
research notes; the notes themselves are per-feature working material outside the repository.

## How to run

Request the stage explicitly (it is in no run list), with `output_path` pointing to the run:
`braunschweig.indicators.compute`. Settings and their reasons: section `settings` of the
catalogue; keys `indicators_*` with defaults in `braunschweig/indicators/compute.py` (`DEFAULTS`).
The climate stage needs `indicators_air_pollutants` (no default) and the emission chain of ADR-0209;
`indicators_co2_pollutant` defaults to `CO2_rep` (owner decision E2, ADR-0221) and
`indicators_energy_pollutant` to `FC_MJ`.

The optional zone system `settlement_type` aggregates by the settlement types of the TOPOI method.
It is off by default and needs a polygon layer of settlement units that the stage does not ship:
`indicators_settlement_units_path`, `indicators_settlement_units_type_column` and
`indicators_settlement_units_version` (both required with a path), `indicators_settlement_units_layer_name`
for a source with several layers. A home, link or facility inside a unit gets the unit's type id;
inside the municipality union but inside no unit it gets the explicit class
`outside_settlement_units` (never dropped, never moved to the nearest unit); outside the union it is
`unassigned`. A type's area is the summed area of its units clipped to the municipality union; the
outside class has no area and so no density row. The report block `settlement_units` records the
layer (path, sha256, version, units, types) and, for resident homes and links, how many lie inside a
unit, outside every unit and unassigned; above `indicators_settlement_units_max_home_outside_share`
(default and reason in the catalogue settings) of homes outside every unit the stage stops, since that
points to a wrong layer or CRS. Link-based indicators by settlement type (TS01, CI14, US06, US10) describe
only the traffic on links whose first vertex lies inside a unit; units are building footprints and often
hold no road space, so the report gives the inside share of links by count and by car vehicle-km and the
stage warns below `indicators_settlement_units_min_link_inside_share`. The system applies to every indicator with the municipality level; the climate stage's
CI14 follows it through `link_zones.csv.gz`. Which layer and version to use is open (ADR-0221 D14).

The optional US07 qualifier `network` measures the walk to the nearest stop along an OSM walk network
instead of the straight line (`braunschweig/indicators/walk_network.py`, issue 834). It is off by default
(`indicators_pt_walk_network_enabled`): it reads the OSM extract with pyrosm, which on the 100 % archive
takes about 13 minutes and 26 GB peak memory (run manifest
`indicators-us07-network-prod100-cold-20261205-2026-12-18`). The extract is `indicators_pt_walk_network_osm_path` or, unset,
`<data_path>/<osm_network_path>`, the pipeline's road-network source (Data Registry `osm_cordon_ring` in
production). Homes and stops are snapped to the nearest walk-network node and the snap legs are walked; a
home counts within 500 m of a non-rail stop or 1 km of a rail stop. No home is dropped: homes farther than
`indicators_pt_walk_network_max_snap_meters` from every node are counted (the stage stops above
`indicators_pt_walk_network_max_far_snap_share`), and the report block `walk_network` holds the extract's
identity and data date, the snap distances and the three US07 qualifiers side by side per zone system.
The straight line and the detour variant stay for comparison; what still separates the network value from
SDG 11.2.1 is listed in the US07 limitations of the catalogue.

Excel view for the project partners: `python -m braunschweig.indicators.catalogue --xlsx <path>`.

## Limitations that bound every reading

Straight-line access distances (US07 network qualifier optional); facilities counted without size; the car network is not the street
network; synthetic car fleet (not the register); trips truncated at the model border; one working
day; one seed. Each indicator names its own limits in the catalogue.
