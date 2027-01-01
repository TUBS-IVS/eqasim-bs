<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/hero-phone.svg">
    <img src="docs/assets/readme/hero.svg" width="100%" alt="eqasim-bs, a MATSim model for the Braunschweig region. Animated view of the region: columns show how many residents are at home, at work, in education or at another activity during one weekday, and moving dots show the traffic on the main roads.">
  </picture>
</p>

<p align="center">
  <a href="#quick-start"><kbd>&nbsp;Quick start&nbsp;</kbd></a>&nbsp;
  <a href="#data-setup"><kbd>&nbsp;Data setup&nbsp;</kbd></a>&nbsp;
  <a href="#model-structure"><kbd>&nbsp;Model structure&nbsp;</kbd></a>&nbsp;
  <a href="docs/generated/RUNS.md"><kbd>&nbsp;Simulation runs&nbsp;</kbd></a>&nbsp;
  <a href="#contributing"><kbd>&nbsp;Contributing&nbsp;</kbd></a>
</p>

eqasim-bs is an agent-based transport model of the Braunschweig region in Germany. Based on census, survey and registration
data, we generate a synthetic population of 1.1 million residents with their homes, workplaces, schools, cars and daily
plans. Subsequently, one weekday of this population is simulated with [MATSim](https://matsim.org).

> [!IMPORTANT]
> eqasim-bs is research software under active development and has not been released yet. The whole region can already be
> simulated. However, interfaces, configuration keys and parameters can still change, so that results are preliminary and
> should be stated together with the commit hash. The results shown on this page are **not validated**, and a calibrated modal
> split does not exist yet (see [Validation status](#validation-status)).

## Simulated weekday

<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: no-preference)" type="image/avif" srcset="docs/assets/readme/city-day-phone.avif">
    <source media="(max-width: 600px)" srcset="docs/assets/readme/city-day-phone.webp">
    <source media="(prefers-reduced-motion: no-preference)" type="image/avif" srcset="docs/assets/readme/city-day.avif">
    <img src="docs/assets/readme/city-day.webp" width="100%" alt="Film of the center of Braunschweig over one simulated weekday. The windows of the buildings light up amber for people at home, blue for people at work, green for education and pink for other activities, while the lights of cars and trucks move along the roads and a clock runs from 03:00 to 03:00.">
  </picture>
  <br><b>Figure 1.</b> Simulated weekday in the center of Braunschweig.
  <br><sub>Buildings: © GeoBasis-DE/LGLN 2026, data changed, CC BY 4.0</sub>
</p>

Figure 1 shows the center of Braunschweig from 03:00 to 03:00 of the following day. The windows of a building light up
according to the number of people inside, amber at home, blue at work, green in education and pink at other activities. In
addition, the lights on the roads represent the simulated cars and trucks on their routes. The outlines and heights of the
buildings are based on official geodata, whereas their windows and roofs are generic. The
[documentation of the figures](braunschweig/analysis/readme_showcase/README.md#what-is-data-and-what-is-drawn) describes in
detail which parts are data.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/numbers-phone.svg">
    <img src="docs/assets/readme/numbers.svg" width="100%" alt="The synthetic population comprises 1,129,483 residents, 558,166 households, 687,549 household cars and 3,505,068 trips on one weekday.">
  </picture>
</p>

## Census and population synthesis

For the **2025 model** use [bs_2025.yml](configs/overlays/bs_2025.yml) with the
[five regional input tables](docs/population/DATA_LAYOUT.md#optional-annual-estimates).
This full-sample configuration represents private households on 31 December 2025.
It uses CleanCensus 2022, the residents of every building on two dated maps and the change in household membership by age from 2022 to 2025.
It is the production version for the model year 2025 ([decision](docs/decisions/ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md)).
Its population up to the home passed the eight rules of the [control run](docs/runs/popsim-2025-home-100pct-2027-01-01.yml).
Trips, cars and traffic of 2025 have not been run yet.
The 1%, 25% and 100% scale overlays all use the census date.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/census-phone.svg">
    <img src="docs/assets/readme/census.svg" width="100%" alt="Three maps of the center of Braunschweig above each other. In the published census, 14 % of the cells of the region are consistent, after the preparation with cleancensus 100 %. On the upper map, columns show the residents of the synthetic population, which PopulationSim generates from these cells and the households of a travel survey.">
  </picture>
  <br><b>Figure 2.</b> From the census to the synthetic population in the center of Braunschweig. The higher a column, the more residents live in the cell of 100 m. The maps show a section of 5 km x 5 km, whereas the numbers refer to the whole region.
</p>

The census and [PopulationSim](https://github.com/TUBS-IVS/populationsim) form the basis of the model. The German census of 2022
(Zensus 2022) provides the number of residents and households in cells of 100 m. However, the published numbers are slightly
altered for data protection, and small numbers are left out. As a result, the household sizes do not add up to the published
number of households in 86 % of the cells of the region. Therefore, the cells are prepared with
[cleancensus](https://github.com/TUBS-IVS/cleancensus), which harmonizes the values within each cell and between the grid sizes
([Petre et al., 2026](https://doi.org/10.1016/j.procs.2026.04.122)). The harmonized values of a single cell are estimates and not
results of the census. In Figure 2, a cell is referred to as consistent if its household sizes add up to its number of households.

Subsequently, PopulationSim selects households of the travel survey MiD 2023 for each cell. The selected households reproduce the
harmonized values of the cell as closely as possible, including household size, age, sex, tenure and type of building. All further
steps, from the homes and workplaces to the household cars and the simulation, are based on this population. Since the census
values are the input of PopulationSim, the similarity of the maps in Figure 2 is a result of the method and must not be
interpreted as validation.

The simulation run shown here used an earlier version of the harmonized cells. The values corrected since then, such as those of
owners and buildings, are listed in the [description of cleancensus](https://github.com/TUBS-IVS/cleancensus#corrected-values).
The run has 1.13 million residents, since it also placed the residents of care homes, dormitories and other shared accommodation in
private households. Today, the population contains the residents of private households only ([decision and limits](docs/decisions/ADR-0312-population-of-private-households-behind-a-switch.md)).

### The year 2025

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/annual-growth-phone.svg">
    <img src="docs/assets/readme/annual-growth.svg" width="100%" alt="Residents of the synthetic population per cell of 100 m in the south of Braunschweig as columns. 19 cells grow by 15 or more residents from the census date to the end of 2025, together by 1,255. In the whole region the synthetic population has 1,111,423 residents at the census date and 1,114,203 at the end of 2025.">
  </picture>
</p>

The [2025 model](configs/overlays/bs_2025.yml) represents the private households on 31 December 2025. Its cells come from the
[annual CleanCensus estimate](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md): the population of every
municipality is official, and a network that learned on the census of Germany decides with two dated maps where people live in new
houses. People move and others of their age take their place, so student quarters keep their students. PopulationSim then builds the households in the same way as for the census date. The columns show the residents of both synthetic
populations at their homes in a section of 4 km x 4 km.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/annual-phone.svg">
    <img src="docs/assets/readme/annual.svg" width="100%" alt="Of 1,133,421 residents in the 2025 estimate for Greater Braunschweig, 1,114,411 live in private households and 19,010 outside them. The household model receives about 560,167 weighted households.">
  </picture>
</p>

In the regional input, 1,114,411 of 1,133,421 residents live in private households, with about 560,167 weighted households.
Only these residents enter the household targets. The importer
keeps the remaining residents in the population balance, checks the regional geography and writes
a run configuration with its own inputs, cache, working directory and output. It projects 2022 rates onto the private
population, accounts for changes in insured employment and applies the student correction once. It stops if the targets of a cell or
a square contradict each other.
The household and education controls use census proportions and dated population totals.
The runs at the census date count private households only, too. What still differs between the two years
is described in the [note on the comparison](docs/codebase/notes/comparing-the-census-date-with-2025.md).

See [preparing an annual run](docs/population/DATA_LAYOUT.md#optional-annual-estimates) for the command,
the treatment of households with children and the limits of the estimates.

## Model components

The main components of the model are summarized below. Each card refers to the documentation of the respective method.

<p align="center">
  <a href="docs/decisions/ADR-0002-three-population-synthesis-workflows-population-method.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-people-phone.svg"><img src="docs/assets/readme/card-people.svg" alt="Population: survey households fitted to census cells of 100 m."></picture></a>
  <a href="docs/decisions/ADR-0008-alkis-typed-capacity-aware-home-matching.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-homes-phone.svg"><img src="docs/assets/readme/card-homes.svg" alt="Home locations: addresses in mapped residential buildings."></picture></a>
  <a href="docs/features/gravity.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-work-phone.svg"><img src="docs/assets/readme/card-work.svg" alt="Workplaces: gravity model fitted to commuter flows."></picture></a>
  <a href="docs/features/education-gravity.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-learning-phone.svg"><img src="docs/assets/readme/card-learning.svg" alt="Education: day care centers, schools and universities."></picture></a>
  <a href="docs/features/secondary-distances.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-errands-phone.svg"><img src="docs/assets/readme/card-errands.svg" alt="Other activities: shopping and leisure based on surveyed trip distances."></picture></a>
  <a href="docs/decisions/ADR-0108-plans-start-and-end-at-home-with-an-observed-closure-dwell.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-day-phone.svg"><img src="docs/assets/readme/card-day.svg" alt="Daily plans: activity chains from the travel survey."></picture></a>
  <a href="docs/decisions/ADR-0019-household-vehicle-fleet-vs-eqasim-default-car.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-cars-phone.svg"><img src="docs/assets/readme/card-cars.svg" alt="Household cars: brand, fuel, age and power from registration data."></picture></a>
  <a href="docs/decisions/ADR-0028-cordon-external-demand-model-targeted-crossing-agents-with.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-border-phone.svg"><img src="docs/assets/readme/card-border.svg" alt="External traffic: commuters, students and trucks from outside."></picture></a>
</p>

### Activities over the day

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/activities-phone.svg">
    <img src="docs/assets/readme/activities.svg" width="100%" alt="Stacked areas over the simulated weekday with the residents at work, in education, at other activities, out of the region and traveling. The maximum of 673,163 residents away from home is reached at 11:15.">
  </picture>
  <br><b>Figure 3.</b> Residents away from home by activity over the simulated weekday.
</p>

Figure 3 shows how many residents are at work, in education, at another activity, out of the region or traveling. The maximum is
reached at 11:15, when 673,163 residents, i.e. 60 % of the population, are away from home.

### Departure times by trip purpose

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/departures-phone.svg">
    <img src="docs/assets/readme/departures.svg" width="100%" alt="One curve per trip purpose over the simulated weekday. Departures to work peak at 07:20, to education at 07:25, for escorting at 07:40, for shopping at 10:00, for leisure at 16:00 and to home at 16:00.">
  </picture>
  <br><b>Figure 4.</b> Departure times differentiated by trip purpose. Each curve is scaled to its own maximum.
</p>

The departures to work peak at 07:20 and those to education at 07:25, whereas shopping trips peak at 10:00 and leisure trips at
16:00. Since each curve has its own scale, its height does not indicate the number of trips, which is stated for each purpose.
Trips with other purposes and trips to destinations outside the region are not shown. They account for 13 % of all trips.

### Commuting between municipalities

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/commuters-phone.svg">
    <img src="docs/assets/readme/commuters.svg" width="100%" alt="Map of the Braunschweig region with curved lines from the municipality of residence, in amber, to the municipality of work, in blue. The strongest flows connect Braunschweig, Wolfsburg and Salzgitter.">
  </picture>
  <br><b>Figure 5.</b> Commuting between the municipalities of the region. Each moving dot represents 500 commuters.
</p>

On the simulated weekday, 142,213 residents commute to a workplace in a different municipality of the region. The largest flow
leads from Braunschweig to Wolfsburg with 8,113 commuters. Figure 5 shows the 150 largest flows, which cover 73 % of these
commuters.

### Synthesis of the household cars

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/household-cars-phone.svg">
    <img src="docs/assets/readme/household-cars.svg" width="100%" alt="Animation of eight household cars, one per district. For each car, five bars show one after the other its segment, drive type, model series, age and rated power, each with its share. Meanwhile, the car with its engine or battery takes shape on a road in front of a landmark of the district and finally drives off.">
  </picture>
  <br><b>Figure 6.</b> Synthesis of eight household cars, one per district. Each bar only refers to the cars that agree with the values above it.
</p>

The household cars are synthesized in successive steps. First, it is determined which cars are company cars, depending on the
employment and the workplaces of the household members, the economic status of the household and its district
([ADR-0303](docs/decisions/ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md)). Since company cars are larger
and more often battery-electric, segment, drive type and model series are drawn separately for private cars and company cars.
The segment is drawn depending on the economic status and the type of area. Subsequently, the drive type is drawn depending on
the segment, the location of the home and the economic status, and the model series is drawn from the registered cars of this
segment and drive type ([ADR-0291](docs/decisions/ADR-0291-drive-type-before-model-series.md)). For company cars of employees at
the Volkswagen sites of the region, we assumed that the model series belongs to a marque of the group. The age follows the
registered cars of the segment and of the model series, whereas the household survey only provides the differences between the
economic statuses ([ADR-0300](docs/decisions/ADR-0300-cars-near-the-registered-proportions.md)). Finally, a registered vehicle
type of this model series and age determines the rated power.

Figure 6 presents the result of these steps for eight synthetic cars. The shares of segment and drive type refer to the
district, whereas the shares of model series, age and rated power refer to the whole region. The 100 lights on the horizon
represent the drive types of all household cars.

### Battery-electric cars

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/electric-share-phone.svg">
    <img src="docs/assets/readme/electric-share.svg" width="100%" alt="Animated stack of four maps of the surroundings of Braunschweig. In each map, blocks rise according to the share of electric cars: first the registered private cars per district, then the registered private cars per municipality, then all registered cars per cell of 5 km and finally the household cars of the model per municipality. For Cremlingen, the maps show 3.0 % in its district, 4.0 % in the municipality, factors from 0.8 to 1.2 in its cells and 4.5 % of the household cars.">
  </picture>
  <br><b>Figure 7.</b> From the registered cars to the share of battery-electric cars per municipality. The higher a block, the higher the share, whereby the cells are drawn at half the scale.
</p>

The share of battery-electric cars in a municipality is derived from the registered cars. Figure 7 presents the four steps for the
surroundings of Braunschweig. As an example, the municipality of Cremlingen and its district are outlined in white:

1. **District:** The drive types of the household cars in each district are the starting point
   ([ADR-0290](docs/decisions/ADR-0290-household-fleet-margins.md)), separately for private cars and company cars
   ([ADR-0303](docs/decisions/ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md)). In the district of
   Wolfenbüttel, 3.0 % of the registered private cars are battery-electric.
2. **Municipality:** In Cremlingen, 4.0 % of the registered private cars are battery-electric. The ratio of both shares, 1.3, is
   the factor of the municipality.
3. **Cell of 5 km:** A grid of 5 km provides the share of electric cars, including plug-in hybrids, among all registered cars.
   Dividing the share in the cell of the home by the mean of all homes in the municipality yields a second factor, which ranges
   from 0.8 to 1.2 in Cremlingen. It is not used in Braunschweig and Wolfsburg, since we assumed that the registrations there
   describe company fleets ([ADR-0304](docs/decisions/ADR-0304-a-district-keeps-its-drive-types-after-the-place-factors.md)).
4. **Household cars:** Both factors only shift electric cars between the places of a district, whereas the district keeps its own
   share. Subsequently, the drive type of each car is drawn. In the model, 4.5 % of the household cars in Cremlingen are
   battery-electric. This is more than among the registered private cars, since the household cars include company cars, which
   are more often battery-electric.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/electric-cars-phone.svg">
    <img src="docs/assets/readme/electric-cars.svg" width="100%" alt="Map with the share of battery-electric cars among the household cars per municipality and bar chart of this share per district, from 4.0 % in Gifhorn to 1.8 % in Salzgitter.">
  </picture>
  <br><b>Figure 8.</b> Share of battery-electric cars among the household cars per municipality. The larger the dots, the higher the share.
</p>

Figure 8 presents the result for the whole region. Among the household cars, 3.3 % are battery-electric. Their share is highest
in Gifhorn with 4.0 % and lowest in Salzgitter with 1.8 %. The registered cars of all holders would overestimate the shares in
Wolfsburg and Braunschweig, since they include the large company fleets of both cities. In small municipalities, the share also
contains the random variation of the draw. Since the registrations are an input of the model, Figures 7 and 8 must not be
interpreted as validation.

## Model structure

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/pipeline-phone.svg">
    <img src="docs/assets/readme/pipeline.svg" width="100%" alt="Dependency graph of a production run. Every dot is a stage and every line a dependency; light runs through the stages of the population, the locations, the external traffic, the daily plans, the simulation and the evaluation in the order of their computation.">
  </picture>
  <br><b>Figure 9.</b> Stages of a production run in the order of their computation.
</p>

The model is implemented as a graph of [synpp](https://github.com/eqasim-org/synpp) stages, which leads from the raw data to the
analysis of the results. Each dot in Figure 9 represents a stage, and each line represents a dependency. As a result, only the
dependent stages have to be computed again if a single stage changes. A model run generates the following output:

1. A **synthetic population** (households, persons, daily activity chains and trips) of the Zweckverband Großraum Braunschweig
   with a sampling rate of 1 – 100 %.
2. A **MATSim scenario** (network, transit schedule, vehicles and plans), which is simulated with the project's own fork
   [`eqasim-java-bs`](#repository-ecosystem).
3. **Analysis and validation output** (MiD validation report, fit of the population controls and
   [SimWrapper](https://simwrapper.github.io/) dashboards).

The scientific approach is described in the [model overview](docs/MODEL_OVERVIEW.md). In addition, the
[status page](docs/generated/STATUS.md) lists the features that are active in the current production configuration.

## Relation to eqasim

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/origins-phone.svg">
    <img src="docs/assets/readme/origins.svg" width="100%" alt="One tile per stage of a production run, colored by its origin: stages of eqasim that are used without changes, stages that are replaced or extended for Braunschweig, and new stages.">
  </picture>
  <br><b>Figure 10.</b> Origin of the stages of a production run.
</p>

eqasim-bs is a regional fork of the [eqasim](https://github.com/eqasim-org) pipeline and is based on
[`eqasim-org/eqasim-bavaria`](https://github.com/eqasim-org/eqasim-bavaria) (forked at `b20fbe6`, 2025-10-06, ADR-0000). The
[synpp](https://github.com/eqasim-org/synpp) pipeline, the structure of the stages and the MATSim scenario builder were adopted.
However, the Bavarian data loaders were replaced by equivalents for Lower Saxony and Braunschweig, and further data-driven
components were added. The [lineage page](docs/generated/LINEAGE.md) states for each stage whether it is inherited, configured,
extended, overridden or new, and [`docs/UPSTREAM_DELTA.md`](docs/UPSTREAM_DELTA.md) documents the differences from the fork
point.

## Quick start

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/terminal-phone.svg">
    <img src="docs/assets/readme/terminal.svg" width="100%" alt="Command of a complete model run and the longest stages with their run times, from the preparation of the survey data to the analysis of the results.">
  </picture>
  <br><b>Figure 11.</b> Command of a complete model run and its longest stages.
</p>

The run times in Figure 11 refer to the [reference run](docs/runs/prod100_cold_20261205.yml), which used its own copy of the
settings for the full population. The simulation with 58 iterations took 34 h 06 min.

1. **Installation:** The environment and the Java fork are installed first (see [Requirements](#requirements) and
   [Installation](#installation)).
2. **Data:** Most of the input data are openly available. However, the production model also requires the travel survey MiD
   2023, whose access is restricted, and building and parking data, which are available from TUBS-IVS on request. [Data setup](#data-setup)
   says how to get them, and `python scripts/verify_braunschweig_inputs.py --matsim --pipeline popsim_mid` reports the
   missing files of the production model.
3. **Small example:** The population of a 1 % sample can be generated from public data only, i.e. without the travel survey and
   without files from TUBS-IVS. Of the external programs, this example only needs `git` and `osmconvert`; Java and the Java fork
   are not necessary. Its input files are listed in the [run record](docs/runs/fresh-clone-small-run-2026-12-23.yml). On the run server,
   it took 34 min:
   `python scripts/run_synpp.py configs/fixtures/config_smoke_simple_ipf.yml`
4. **Complete model:** The command in Figure 11 runs the model for the whole region. The sampling rates and settings are
   described in [Running the model](#running-the-model).

## Validation status

In the committed configurations, the eqasim key `mode_choice` is set to `false`. Instead, the production configuration assigns
the modes of each agent once before iteration 0 (`braunschweig.initial_mode_choice`, ADR-0178, which replaces the
first-replanning strategy of ADR-0155). Subsequently, the simulation replans with the discrete mode choice. However, a calibrated
modal split does not exist yet. Therefore, the simulated mode shares are **not behaviorally validated**. The convergence of the
mode shares, which is the termination criterion of eqasim, indicates stability and must not be interpreted as validation. The
validation results of the individual runs are documented in their run manifests
([`docs/generated/RUNS.md`](docs/generated/RUNS.md)).

## Data sources of the figures

All figures on this page were drawn with [code from this repository](braunschweig/analysis/readme_showcase/README.md). Their
sources are the run records [`prod100_cold_20261205`](docs/runs/prod100_cold_20261205.yml) and, for Figures 6 to 8,
[`fleet-district-shares-residents-2026-12-30`](docs/runs/fleet-district-shares-residents-2026-12-30.yml), the
[stage registry](docs/generated/STAGES.md), the published census and the registered cars. Except for the running counters, the
numbers shown are listed in [`facts.json`](docs/assets/readme/facts.json).

Buildings: © GeoBasis-DE/LGLN 2026, data changed (ALKIS, LoD2), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Roads:
[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Borders of districts and municipalities:
© [BKG](https://www.bkg.bund.de) (2026) [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), simplified,
[data sources](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf). Census:
© Statistische Ämter des Bundes und der Länder, [Zensus 2022](https://www.zensus2022.de),
[dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), harmonized with cleancensus. Registered cars:
[Kraftfahrt-Bundesamt](https://www.kba.de), [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), own calculations.

## Model scope

Region: **Zweckverband Großraum Braunschweig (ZGB-8)**, ~1.13 M inhabitants,
eight Kreise / kreisfreie Städte (ARS prefix `031`):

| AGS | Name | | AGS | Name |
|-----|------|-|-----|------|
| 03101 | SK Braunschweig | | 03153 | LK Goslar |
| 03102 | SK Salzgitter | | 03154 | LK Helmstedt |
| 03103 | SK Wolfsburg | | 03157 | LK Peine |
| 03151 | LK Gifhorn | | 03158 | LK Wolfenbüttel |

Excludes Göttingen (03159) and Northeim (03155) — outside the ZGB. Bounding box
(EPSG:25832 / UTM 32N): 542 000 – 691 000 E, 5 700 000 – 5 900 000 N. The
project-wide metric CRS is **EPSG:25832**.

## Architecture

Population generation is a **selectable workflow** behind one config switch,
`braunschweig.population.method`. All three methods fill the same synpp stage
contracts (via the config alias tables) and feed the SAME downstream
location-choice and MATSim stages:

| `population.method` | Synthesizer | Microdata seed | Activity chains | Geography |
|---|---|---|---|---|
| `popsim_mid` **(production)** | [PopulationSim](https://activitysim.github.io/populationsim/) | **MiD 2023 B1** raw microdata (restricted, local-only) | the donor's own MiD travel-day chain, validated + repaired | Zensus-2022 100 m / 1 km grid |
| `popsim_open` | PopulationSim | **open** ENTD 2008 households | ENTD diary chains | Zensus-2022 100 m / 1 km grid |
| `simple_ipf_open` | in-house IPF (4–6 margins) | none — census margins only | ENTD 2008 donor via statistical matching | Gemeinde / Kreis |

<details>
<summary><b>Data flow as a chart</b></summary>

```mermaid
flowchart LR
    I1["Zensus 2022 / cleancensus grid"] --> SYN
    I2["MiD 2023 B1 donor (restricted)"] --> SYN
    I3["BA Pendleratlas"] --> LOC
    I4["OSM / ALKIS (buildings, land use) / LoD2"] --> LOC
    I5["LSN schools / Kita / university"] --> LOC
    I6["KBA vehicle registry"] --> FLEET
    SYN["Population synthesis<br/>(popsim_mid | popsim_open | simple_ipf_open)"] --> ATTR["Attributes<br/>(donor-carried or enrichment)"]
    ATTR --> FLEET["Household fleet"]
    FLEET --> LOC["Location choice<br/>(gravity + building potentials +<br/>secondary chains + SrV location types)"]
    LOC --> BUILD["MATSim scenario build<br/>(+ cordon in-commuters, freight,<br/>urban parking, carless re-mode)"]
    BUILD --> SIM["MATSim simulation<br/>(initial mode choice, then DMC replanning)"]
    SIM --> AN["Analysis & validation<br/>(MiD / controls / SimWrapper)"]
    SYN -.->|population validation<br/>before simulation| AN
```

</details>

The authoritative technical pipeline (the actual synpp dependency graph,
extracted, not hand-drawn) is rendered in
[`docs/generated/PIPELINE.md`](docs/generated/PIPELINE.md); per-stage semantics
and Bavaria lineage live in the Stage Registry
([`docs/generated/STAGES.md`](docs/generated/STAGES.md)).

## Repository ecosystem

| Repository | Role | Where it must be |
|-----------|------|------------------|
| **[eqasim-bs](https://github.com/TUBS-IVS/eqasim-bs)** (this repo) | Python synpp pipeline: synthesis, locations, scenario export, analysis | anywhere |
| **[eqasim-java-bs](https://github.com/TUBS-IVS/eqasim-java-bs)** | own editable Java/MATSim fork (`braunschweig` module; parking, freight, SimWrapper contrib) — built by the pipeline via `eqasim_source_path` | sibling directory `../eqasim-java-bs` |
| **[cleancensus](https://github.com/TUBS-IVS/cleancensus)** | produces the prepared Zensus-2022 grid parquets (the PopulationSim control totals) | run separately; outputs copied under `eqasim-data/data/braunschweig/popsim/cells/` |
| **[populationsim](https://github.com/TUBS-IVS/populationsim)** | own fork of PopulationSim, run as a `uv` subprocess in an environment of its own ([fork note](docs/codebase/notes/populationsim-fork.md)) | no checkout necessary: the project [`environments/populationsim`](environments/populationsim/README.md) installs the pinned release and contains the settings files |
| [popsimprep](https://github.com/TUBS-IVS/popsimprep) | earlier preparation of the PopulationSim inputs; a few scripts that rebuild committed MiD tables look for the survey package in it | only for these scripts: sibling directory `../popsimprep` |
| [eqasim-org/eqasim-bavaria](https://github.com/eqasim-org/eqasim-bavaria) | upstream baseline (remote `upstream`) — read-only reference | — |
| [eqasim-org/eqasim-france](https://github.com/eqasim-org/eqasim-france) | active upstream development; fix sweeps are ported periodically (`docs/UPSTREAM_FIX_SWEEP.md`) | — |

The default OSM enrichment requires the directed pt2matsim converter and native scenario writers
from the configured `eqasim-java-bs` checkout. Keep any lane and network change files next to the
exported MATSim config when moving a scenario. [OSM road integration](docs/decisions/ADR-0235-bind-osm-road-rules-to-the-prepared-scenario.md)

## Requirements

- **Python 3.10** via miniforge/conda. Linux/WSL uses the captured
  [production-server environment](environments/server-linux-64.lock) and its
  [pip layer](environments/requirements-server-linux-64.txt); native Windows uses
  [its platform lock](environments/conda-lock.yml). The pipeline AND the test
  suite run in the `eqasim` environment. See installation below.
- **External programs:** The configurations name the external programs without a path. Therefore, `git`, `java`, `mvn`, `osmosis` and
  `osmconvert` have to be on the PATH of the terminal from which the model is started. On Debian and Ubuntu, the packages `maven`, `osmosis`
  and `osmctools` provide the last three. An installation in another folder should be added to this PATH, since the steps that have already
  been computed then remain valid. Alternatively, its path is entered in a copy of the overlay of the run (`git_binary`, `java_binary`,
  `java_home` for Maven, `maven_binary`, `osmosis_binary`, `osmconvert_binary`, `braunschweig.population.popsim.uv_path`). However, these
  settings are part of the stage hashes. Consequently, all steps that use the program and all steps that depend on them are computed again.
- **Java:** The simulation and the Maven build need **JDK 25**, which is the level set in the `pom.xml` of the Java fork (ADR-0098). Both
  `java -version` and `mvn -version` have to report it. Otherwise, the `bin` folder of the JDK is placed first on the PATH, and `JAVA_HOME`
  is set to the JDK, because Maven prefers `JAVA_HOME` to the PATH. With an older Java, the run stops before the first stage.
- **uv** for the PopulationSim workflows (`popsim_mid`, `popsim_open`): `uv` has to be on the PATH, and the PopulationSim
  environment is installed once per checkout ([instructions](environments/populationsim/README.md)).
- Memory and core budgets are machine-adaptive (see the resource note at the top of
  `configs/base_bs.yml`); measured figures live in the run manifests under
  [`docs/runs/`](docs/runs/), not here.
- Disk: ~13 GB input data + caches (tens of GB at scale).

With `mid_passenger_availability: true` (the `popsim_mid` default), the MiD
person file must contain `P_VAUTO`, and the sibling Java checkout or supplied
JAR must include `RunAdaptPassengerAvailabilityConfig` (issue #398). Update both
forks together: an older JAR fails the capability check instead of silently
ignoring the new passenger attribute. Setting the flag to `false` restores
the previous passenger rule. Driver access remains separate. See
[ADR-0121](docs/decisions/ADR-0121-mid-passenger-availability.md) for the survey
definition and child-access assumptions.

## Installation

Linux is the canonical execution environment; on Windows, use WSL2 with the
checkout and caches inside the Linux filesystem (for example `~/projects/`),
as recommended in [Microsoft's filesystem guide](https://learn.microsoft.com/en-us/windows/wsl/filesystems).
Native Windows regression tests remain supported by the Windows lock.

After installing Miniforge and initialising its shell, clone the repositories:

```bash
git clone https://github.com/TUBS-IVS/eqasim-bs.git
git clone https://github.com/TUBS-IVS/eqasim-java-bs.git   # sibling directory
cd eqasim-bs
```

On Linux/WSL2, reproduce the known server runtime instead of solving a new one:

```bash
conda create --name eqasim --file environments/server-linux-64.lock
conda activate eqasim
python -m pip install --no-deps -r environments/requirements-server-linux-64.txt
python -m pip check
python scripts/run_tests.py --check
```

For native Windows, install `uv` as well and use:

```powershell
& "$env:LOCALAPPDATA\miniforge3\shell\condabin\conda-hook.ps1"
uvx --from conda-lock==4.0.2 conda-lock install --name eqasim environments/conda-lock.yml
conda activate eqasim
python -m pip check
python scripts/run_tests.py --check
```

Install a fresh environment when comparing runtimes; an existing environment
can contain extra packages even after applying a lock. See
[environment maintenance](docs/codebase/notes/reproducible-environment.md) for
lock regeneration and the pip/VCS installation contract.

Run small-data regression tests with `python scripts/run_tests.py`; use
`python scripts/run_tests.py --pipeline` only for an explicitly requested
real-data synthesis/MATSim smoke. The command checks required data and a JDK 25 /
Maven toolchain on PATH before execution; collection alone does not require them.
See [testing](docs/codebase/TESTING.md) for focused selection and duration reports.

## Data setup

The repository holds no third-party statistical registers, only small derived aggregate tables and their provenance
documents. Restricted inputs are never committed and never redistributed. Everything else is obtained by the person who
runs the model and placed under `eqasim-data/data/`.

**The [download guide](docs/generated/DOWNLOADS.md) says where every input comes from and how to get it**, for each of the
three ways to run the model. It is generated from the data records in [`docs/registry/data/`](docs/registry/data/), which
are the source for provider, licence, path, version and restrictions. The inputs fall into these groups:

| Group | What it means |
|---|---|
| Apply | The MiD 2023 microdata need your own usage agreement; the production model reads them. |
| Request | Building and parking data that are not cleared for publication are available from TUBS-IVS on request. |
| Download | Open data that you fetch from its provider. |
| Generate | Files that you build locally with a committed script or an external pipeline. |
| Already here | Small derived tables that are committed with the repository. |

The two [small examples](#quick-start) need no application and no request.

Show what can be fetched by program and what is left to do by hand (writes nothing):

```bash
python scripts/fetch_input_data.py --pipeline popsim_mid --dry-run
```

Check which inputs of the production model are present and which are missing:

```bash
python scripts/verify_braunschweig_inputs.py --matsim --pipeline popsim_mid
```

## Verify your setup

One canonical preflight checks every expected input and prints per dataset
`[OK] / [MISSING] / [OPTIONAL] / [NOT NEEDED] / [RESTRICTED] / [GENERATED]` with its source, or the route and the steps of its data record:

```powershell
python scripts/verify_braunschweig_inputs.py --pipeline popsim_mid            # production, synthesis inputs
python scripts/verify_braunschweig_inputs.py --pipeline popsim_mid --matsim   # + MATSim-only inputs
python scripts/verify_braunschweig_inputs.py --pipeline simple_ipf_open       # a workflow with open data
python scripts/verify_braunschweig_inputs.py                                  # everything that some workflow needs
```

`[RESTRICTED]` means "obtain via the usage agreement", `[GENERATED]` means "run
the listed script". The metadata layer itself is verified with:

```powershell
python -m braunschweig.documentation check   # registries, config, DAG, docs
```

## Running the model

The default road builder is pt2matsim with directed OSM corrections. To use SUMO
roads with the same GTFS mapping, see [Selecting SUMO roads](docs/codebase/notes/sumo-road-network.md).
To build only the network and mapped timetable, run
`python scripts/run_synpp.py configs/base_bs.yml configs/overlays/network_only.yml`.
The [network overlay](configs/overlays/network_only.yml) inherits both builders' settings and
the thread count from [the base configuration](configs/base_bs.yml). For SUMO, override the
builder and local paths in a copy of the overlay as shown in the setup note.

**Canonical (composed) configuration** — a fixed feature base plus a thin
per-scale overlay; every feature flag lives exactly once in the base
(ADR-0070). The resolved config is written to
`<working_directory>/.merged_config.yml`:

```powershell
# canonical production target (100 %, all features, popsim_mid):
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/test_100pct.yml
# 25 % scale (a convergence run, not a validated one; see docs/runs/ for manifests):
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/test_25pct.yml
# 1-Kreis smoke of the composed set:
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/test.yml
```

<details>
<summary><b>Plan-structure keys</b>: how a survey day becomes a plan</summary>

**Plan-structure config keys (`popsim_mid` only).** These seven keys govern how a
MiD donor's reporting day becomes a MATSim plan — and five of them
(`diary_plan_match`, `exclude_holiday_plan_sources`, `exclude_rbw_legs`,
`drop_leading_arrive_home_leg`, `closure_dwell_model`) reach further than the
plan-source pool and the trip build: since issue #374 they steer the Phase B
home-office **donor pool** as well, so one setting decides both which diaries a
plan may come from and which diaries a home-office day may be spliced in from.
All are default ON in `configs/base_bs.yml`, which stays the single home of
every flag and its default value (the table is here because the three trip-side
keys must be turned OFF on the ENTD path, see below); the rationale is
ADR-0106 / ADR-0107 / ADR-0108 and the feature records `diary_plan_match`,
`rbw_leg_convention`, `home_closure_model`, `commute_day_state`.

| Key (prefix `braunschweig.population.popsim.`) | Effect |
|---|---|
| `diary_plan_match` | Re-draws a plan source whose MiD diary was not collected (`anzwege1` 803/804) or whose only legs are rbW legs to a matched realisable weekday diary |
| `exclude_holiday_plan_sources` | Excludes public-holiday reporting days (`feiertag == 1`) from plan sources and from the remap donor pool |
| `exclude_rbw_legs` | Drops `W_RBW == 1` legs from the day plan (the round happens inside the work activity); keeps `rbwLegsCount` / `rbwDistanceKm` as person attributes |
| `drop_leading_arrive_home_leg` | Drops a first leg that *arrives* home (`W_SO1 == 2`) instead of fabricating a home→home first trip |
| `closure_dwell_model` | Draws the dwell before the synthesised return-home trip from observed durations (purpose × arrival band); `fixed_1h` restores the previous 3600 s constant byte-identically, including no plan-time cap |
| `closure_dwell_min_obs` | Minimum observations a (purpose × arrival band) cell of that empirical model needs before it is drawn from directly; thinner cells fall back to the purpose marginal (integer, not a flag) |
| `trip_class_seed_counts_closure` | Counts the closed day in the `trip_class` PopulationSim seed (`anzwege1 + 1` for an open-ended source), so seed, plan and SrV target count the same day |
| `keep_overnight_open_ends` | Leaves the day open (no invented return-home trip) for MiD donors who report an overnight trip (`P_STREISE`); `false` restores the closed day byte-identically; MiD source only (issue #694) |
| `overnight_open_end_max_no_answer_share` | Warn threshold (share in [0, 1], default 0.20, an assumption) for open-end MiD diaries without a usable overnight answer; logs a warning only, changes no decision (issue #694) |
| `time_imputation_mode` | `keep_readable` (default) keeps every readable MiD clock time of a diary with coded times and imputes only the missing ones; `whole_chain` restores the earlier rewrite of every such chain byte-identically; read by the trip build, the PopulationSim seed and the commute-day donor days (issue #709, ADR-0219 decision 2) |
| `mid_day_placement` | `next_day_flag` (default) places every reported MiD clock time on its day by MiD's next-day flag `W_FOLGETAG`, never by the clock order; a diary the flag contradicts is replaced instead of moved by 24 h, and a missing flag raises; `clock_order` restores the earlier clock-order midnight repair byte-identically; `whole_chain` needs `clock_order`; read by every stage that builds MiD trips and by the PopulationSim seed, whose stays read the same repaired clocks (issue #709, ADR-0220) |
| `mid_day_placement_inconsistent_warn_share` | Warn threshold (share in [0, 1], default 0.01, an assumption) on the persons whose reported MiD times stay inconsistent after that placement; logs a warning only, changes no time (issue #709, ADR-0220) |
| `time_imputation_whole_chain_fallback_warn_share` | Warn threshold (share in [0, 1], default 0.20, an assumption) on the coded-time persons whose readable MiD times the trip build's time imputation cannot keep (whole chain rewritten); logs a warning only, changes no time (issue #709, ADR-0219 decision 2) |

See `configs/base_bs.yml` for each key's current default value.

`exclude_rbw_legs`, `drop_leading_arrive_home_leg` and `closure_dwell_model`
need MiD columns (`W_RBW`, `W_SO1`) and the MiD Wege table that ENTD does not
have, so the ENTD donor source **rejects** any non-default value: the two
`popsim_open` fixture configs set them to `false` / `fixed_1h` explicitly.
(`closure_dwell_min_obs` needs no such rejection — it only sizes the empirical
model's cells, which that rejection already prevents from ever being built.)

</details>

<details>
<summary><b>Participation keys</b>: which persons the trip-participation controls constrain</summary>

**Participation-universe control keys (`popsim_mid` only).** Five more keys
decide WHICH persons the trip-participation controls constrain (issue #368,
ADR-0109, feature record `participation_universe_controls`). Two of them replace
an older control by default and the two they replace are therefore OFF; the
defaults themselves live only in `configs/base_bs.yml`, as for every other flag.
Every Kreis attribute control is inert for a non-MiD donor source, so no ENTD
rejection is needed here.

| Key (prefix `braunschweig.population.popsim.`) | Effect |
|---|---|
| `work_by_employment_kreis_control` | Constrains four MECE cells over persons 14+ — employment status × whether the realised plan has a directly recorded work leg — instead of one all-persons work share. **Replaces** `work_participation_kreis_control` |
| `work_participation_kreis_control` | The replaced all-persons work-participation control; kept registered (and its target file committed) for ablation configs |
| `education_by_age_kreis_control` | One toggle for three 2-cell (`edu`/`noedu`) controls on the age ranges 0–5, 6–17 and 18+, each with a census-exact band total. **Replaces** `education_participation_kreis_control` |
| `education_participation_kreis_control` | The replaced all-persons education-participation control; likewise kept for ablation configs |
| `diary_match_hard_employment` | Forbids the diary plan match from relaxing the `employed` match key, so a person's employment attribute and their work diary cannot come from two different MiD respondents; surviving crossings are counted and logged |
| `donor_match_fine_child_age_bands` | Bands 6-13-year-olds finely (6-9 / 10-13) wherever the MiD donor build matches a person to a donor by age — member completion's mirror role matching, the weekend plan match's member alignment, and the diary plan match's re-draw — so a primary-school child cannot inherit a 13-year-old's school day; none of the three consumes a different number of random draws, and crossings are counted and logged in both arms |

Enabling a replacement together with the control it replaces — or a replacement
while `employment_status_kreis_control` is off — fails at **config time** with a
`ValueError` naming both keys, rather than double-constraining the same persons.

</details>

<details>
<summary><b>Purpose-mapping keys</b>: which purpose a survey trip gets</summary>

**MiD purpose-mapping keys (`popsim_mid` only).** Five more keys decide which eqasim
purpose a MiD leg gets and which W_ZWD detail codes the secondary subtype models
estimate from (issues #373 / #372 / #242; ADR-0111 / ADR-0112 / ADR-0113 / ADR-0115;
feature records `purpose_main_fold_code_10`, `escort_passive_from_adult`,
`w_zwd_codeplan_sentinels`, `leisure_unspecified_subtype`). They are **flat** keys — no
`braunschweig.population.popsim.` prefix, like `escort_purpose` /
`escort_passive_education` — and, as always, their defaults live only in
`configs/base_bs.yml`. All five are ON there. The four purpose-mapping keys are
byte-identical with the flag OFF; `leisure_unspecified_subtype` OFF is
output-identical (placement, distances and purposes are unchanged, but the candidate
frame carries one inert `leisure_unspecified` offer and the decider's log line gains a
suffix — ADR-0115 Consequences).
Where a key's DECLARED (stage) default differs from the value below, the table says
so; the KEYWORD defaults inside the Python builders are always the OFF value, so a
direct caller that omits a flag keeps the pre-feature behaviour.

| Key (flat, no prefix) | Value in `configs/base_bs.yml` | Effect |
|---|---|---|
| `w_zweck_10_as_leisure` | `true` | Maps MiD `W_ZWECK` 10 "anderer Zweck" to `leisure` instead of `other`, following MiD's own main-purpose derivation `hwzweck1` (which folds code 10 to 6 Freizeit for 100 % of the legs, committed `mid2023_w_zweck_by_hwzweck1.csv`). Applies to the plan, the `leisure_participation` seed, the secondary distance layers and the home-office donor pool together. |
| `escort_passive_from_adult` | `true` | Gives a passive escort leg (`W_ZWECK` 13, the escorted child's own leg) the purpose of the same-household adult leg it is paired with, instead of the flat "education" relabel; an unpaired leg keeps `escort_passive_education`. **Requires `escort_purpose`** (raises naming both keys at **configure time** — `braunschweig.popsim.trips_stage.configure()` — so a misconfigured run fails before any stage executes, not just at trip-build time inside `map_purpose`, which still raises the same check for any direct caller outside this stage's contract), which is why its DECLARED (stage) default is `false` — a configuration that does not compose this base leaves the feature off. |
| `escort_passive_pair_max_gap_minutes` | `15` (minutes, > 0) | Pairing window for the key above: an adult leg farther than this from the child's departure leaves the leg unpaired. Inert while `escort_passive_from_adult` is `false`. |
| `escort_passive_pair_adult_min_age_years` | `18` (years, > 0) | Minimum age of the household member whose leg a passive escort leg may pair with. Inert while `escort_passive_from_adult` is `false`; ADR-0112 2026-09-17 amendment (issue #409). |
| `purpose_subtype_codeplan_sentinels` | `true` | Treats the two MiD W_ZWD no-detail codes 799 (`Freizeit k.A.`) and 699 (`Erledigung k.A.`) as sentinels of the leisure / other-errand subtype models rather than as members of `leisure_activity` / `other_errand_long`, per the verified codeplan. Affects the secondary subtype deciders and their distance layers only — not the trip build. |
| `leisure_unspecified_subtype` | `true` | Gives the MiD `W_ZWECK` 10 leisure legs — 43.2 % of the labelled leisure mass on the committed weekday reference universe, and carrying no W_ZWD detail code — the fifth leisure subtype `leisure_unspecified` with its own distance layer, instead of imputing one of the four W_ZWD groups onto them (ADR-0115). **Requires `w_zweck_10_as_leisure`** (both consumer stages raise at **configure time** naming both keys, whenever `secondary_leisure_subtype_split` is on). Affects the secondary subtype decider and the distance layers only — not the trip build. |
| `secondary_mid_weekday_legs_only` | `true` | Estimates the secondary distance layers (**all** of them: mode-only, per-purpose and every subtype layer) and the three MiD-based subtype deciders on the WEEKDAY DIARY universe — the seed's own reporting-day filter and no rbW summary records, 67.9 % of the delivered MiD Wege rows — instead of every delivered row including weekends (ADR-0116). The synthetic day IS a weekday and the committed MiD reference tables measure the same universe, so this makes the estimation and its own reference describe the same day. One universe function, `braunschweig.popsim.trips.weekday_diary_leg_mask`, is shared by both stages and by the two committed reference extractions. Affects the secondary layers and deciders only — not the trip build. |
| `exclude_no_answer_purpose_legs` | `true` | Excludes MiD legs whose MAIN purpose is the no-answer code `W_ZWECK` 99 ("keine Angabe") from every secondary ESTIMATION: the purpose and subtype distance pools, and the coarse errand/rest probabilities. They are 0.58 % of the weekday legs but **2.80 % of everything the model calls `other`**, so excluding them moves the errand/rest split by 2.4 pp onto legs whose purpose is actually known (ADR-0117). The trip build is deliberately unchanged: the leg is a real trip and keeps `other`, because deleting it would remove a trip the person made and imputing a purpose would invent behaviour the survey does not report. |

`w_zweck_10_as_leisure`, `escort_passive_from_adult`,
`escort_passive_pair_max_gap_minutes` and `escort_passive_pair_adult_min_age_years` need
MiD's `W_ZWECK` vocabulary and (for the pairing) the household, age and departure-time
columns, so the ENTD donor source
**rejects** any non-default value; the two `popsim_open` fixture configs set them
explicitly. `purpose_subtype_codeplan_sentinels`, `leisure_unspecified_subtype`,
`secondary_mid_weekday_legs_only` and `exclude_no_answer_purpose_legs` need no such rejection — the trip build reads none of
them, and `popsim_open` keeps the ENTD distance CDFs instead of estimating on MiD at all. See
[`docs/codebase/notes/mid-purpose-mapping.md`](docs/codebase/notes/mid-purpose-mapping.md)
for where the MiD purpose vocabulary is produced and which consumers must read the
same flags.

</details>

<details>
<summary><b>Departure-time keys</b>: when a person's day starts</summary>

**Departure-time model keys (`popsim_mid` only).** Four more flat keys decide WHEN a
synthetic person's day starts (issues #123 / #384, ADR-0114, feature record
`departure_time_model`). They replace the inherited eqasim jitter — one uniform offset
per person in +/-min(30 min, first departure) — by a model that de-rounds the reported
first departure inside its actual reporting-precision cell and, by default, maps it onto
the committed SrV 2023 first-departure distribution of the person's (purpose × group)
cell. The whole chain moves by one offset, so trip and activity durations are unchanged.
The DECLARED (stage) default of `departure_time_model` is **`eqasim_uniform`** — the
byte-identical OFF path — so a configuration that does not compose this base keeps
today's behaviour:

| Key (flat, no prefix) | Value in `configs/base_bs.yml` | Effect |
|---|---|---|
| `departure_time_model` | `srv_mapped` (DECLARED default `eqasim_uniform`) | `eqasim_uniform` = the inherited +/-min(30 min, first departure) jitter; `derounded` = one offset drawn inside the reporting-precision cell of the first departure (+/-7.5 min on the quarter hour, +/-2.5 min on the five-minute grid, 0 for a to-the-minute report); `srv_mapped` = `derounded` plus a rank-preserving quantile mapping of the first departure onto the de-rounded SrV 2023 distribution of the person's cell. The ENTD donor source **rejects** any non-default value (no SrV cell structure); both `popsim_open` fixtures set `eqasim_uniform` explicitly. |
| `departure_time_mapping_min_reference_n` | `200` (unweighted SrV observations) | A reference cell below this count is too thin to map onto; the model climbs the coarsening ladder `(purpose, group)` → `(purpose, all)` → `(all, all)` → unmapped. Inert unless the model is `srv_mapped`. |
| `departure_time_mapping_min_model_n` | `50` (persons, clamped to ≥ 1) | The count a ladder rung's **ranking base** — the distribution a person's quantile is computed in — needs before the rung is used; below it at every rung the person stays unmapped and keeps only the de-rounding. One rule at both call sites: a rung's base is the model population of that rung's own key (the cell, then every person of that purpose, then everyone), arriving either as the mapped set itself (the trip build, whose set *is* the population) or as the population *ranking context* of every person's raw first departure per cell (the reporting-day splice, whose own set is far smaller). The realised level split and the base size per cell are logged per call site. Inert unless the model is `srv_mapped`. |
| `departure_time_keep_work_time_class` | `true` (declared default and production) | Class guard of the first-departure model (ADR-0224; acts for `derounded` and `srv_mapped`): a person keeps the work-time class (early, late, evening, other) of the diary's day; shift persons are only de-rounded, nobody changes class. One value at both call sites (trip stage and reporting-day stage). `false` = the model without the guard, byte-identical to the build before it. Inert for `eqasim_uniform` only. |
| `departure_time_mapping_max_median_shift_hours` | `2.0` (hours) | Guard: a mapping cell whose median absolute shift exceeds this WARNS, naming the cell, both medians and the level. Offsets are never clipped to it — it flags a suspect cell, it does not silently fix one. |

The SrV first-departure distribution is the model's **calibration target**, so reproducing
it proves the wiring, not the behaviour; later-trip departures and activity durations are
the hold-out, measured by the analysis stage
`braunschweig.analysis.synthesis.departure_time_vs_srv` (report under
`analysis/departure_time_vs_srv/`). See
[`docs/codebase/notes/departure-time-model.md`](docs/codebase/notes/departure-time-model.md)
for the mechanism, the two call sites and why the older `dep_hour_share_*` rows of
`plan_structure_vs_srv` are biased by construction.

</details>

**Local smokes** with a population from open data. The first two only build the population; the third also simulates the
day and needs the building potentials (on request):

```powershell
python scripts/run_synpp.py configs/fixtures/config_smoke_simple_ipf.yml       # 1 % IPF, population only
python scripts/run_synpp.py configs/fixtures/config_smoke_popsim_open_mini.yml # popsim_open mini, population only
python scripts/run_synpp.py configs/fixtures/config_local_braunschweig.yml     # 1 % IPF with MATSim
```

Always launch the pipeline through `scripts/run_synpp.py`. Besides logging, provenance and
cache priming it installs the deterministic stage-hash patch (`braunschweig/synpp_deterministic.py`,
ADR-0105) before synpp builds the stage graph; a plain `python -m synpp` run names cache
entries nondeterministically (synpp 1.6.2 propagates implicit config keys in a
`PYTHONHASHSEED`-dependent order) and therefore misses caches at random.

`configs/fixtures/config_dryrun_braunschweig.yml` is a 0.1 % dry-run fixture (used by tests such as the determinism test; no CI workflow runs it as a pipeline). The
random seed is fixed at `1234` and the gravity slope at `-0.065` across all
configs. Production runs execute on a Linux server (`scripts/
run_pipeline.sh`, `scripts/sync_data_to_server.ps1`); the preflight verifier
gates `run_pipeline.sh` (skip with `EQASIM_SKIP_VERIFY=1`).

### Reusing an existing cache

<details>
<summary><b>Migrate an existing cache once after updating</b></summary>

Since #468 (ADR-0149) the launcher computes stage hashes and `validate()` tokens from the
syntax tree of the code instead of its raw text, so a cache built by an earlier version
carries values the new version cannot match. **Migrate every existing cache once after
updating to this version, before its first launch**; otherwise every stage reads
`module_hash_changed` and recomputes (the explainer report and the launcher log then print an
ERROR line that names the migration script). The migration rewrites only `pipeline.json`
(backup: `pipeline.json.bk`); it never recomputes a stage and never changes a cached output.

```powershell
# 1. report only, writes nothing
python scripts/migrate_cache_metadata.py configs/base_bs.yml configs/overlays/test_100pct.yml --working-directory <dir> --dry-run
# 2. rewrite pipeline.json
python scripts/migrate_cache_metadata.py configs/base_bs.yml configs/overlays/test_100pct.yml --working-directory <dir>
# 3. check: only run targets may be stale; exit code 0 means nothing else is
python scripts/explain_stale_stages.py configs/base_bs.yml configs/overlays/test_100pct.yml --working-directory <dir> --expect ""
```

- Run the migration with the production interpreter (the pinned `eqasim` conda environment,
  Python 3.10): the module hash and the token's `python` field depend on the Python minor
  version, and a migration under another minor version makes every entry recompute (safe, but
  costly).
- The migration needs the git repository with the revision the old caches were built from
  (`LEGACY_SOURCE_REV` in `scripts/migrate_cache_metadata.py`, on `main`): run
  `git fetch origin main` first. Without git or that revision it stops with an error.
- It hashes the output of every cached entry in `pipeline.json`, including entries of old
  config variants that are not in the current stage graph. On a large cache this takes time:
  every output file is read once (large MATSim entries are the expensive ones). The
  migration logs file count, bytes and seconds per entry and the total hashing time; no run
  time is stated here because none has been measured on a full cache yet.
- A shared cache store (`cache_share_*`) built before this change holds md5 records. Migration
  does not reach it through `prime`: `export` writes a store entry's metadata only when the
  run-time envelope equals the current `pipeline.json` record, which a migrated record no longer
  does, so such an entry primes as a miss (recompute, never a wrong hit); how a later run and an
  explicit export make it shareable again is in `docs/features/cache-share.md`.
- An entry whose stored hashes cannot be proven to come from code equal to the current code
  is left unchanged and counted as `kept_legacy`; it recomputes if the code really changed.
  The report lists every such entry with its reason.
- Design and limits: `docs/decisions/ADR-0149-vendored-synpp-fork-and-content-addressed-stage-validity.md`,
  contributor note `docs/codebase/notes/synpp-fork.md`.

</details>

### Which stages will recompute, and early cutoff

<details>
<summary><b>How the launcher decides what to compute again</b></summary>

The launcher checks the cache before it starts synpp and logs the result with the `[explain]`
prefix; `python scripts/explain_stale_stages.py <config> [<overlay>] --working-directory <dir>`
prints the same report on demand. It never executes a stage and never writes to the cache. Per
stage it prints `HIT` (reused), `STALE [reasons]` (recomputes for its own reasons, for example
`token_changed:<module>`), `RECOMPUTE` (recomputes for certain because a stale ancestor left nothing to
compare against), `STALE-IF` (recomputes only if the output of a stale ancestor changes) or `EPHEMERAL`.

Since Phase 4 of #468 (ADR-0149) the launcher decides a stage whose parent recomputed by the parent's
output: if the re-executed parent reproduces a byte-identical output (content hash of its pickle and
cache files), the stage behind it stays cached (`early cutoff kept N stages cached` in the log). A
behaviour-neutral edit (a comment, a docstring, formatting) does not even make a stage stale, because
hashes and tokens are taken from the syntax tree. Limits: a rebuilt Java jar changes its output
digest, so its consumers recompute; a new upstream config key still renames downstream cache
files; a stage that reads files outside its parents' cache directories is not covered. The
acceptance of this mechanism on a copy of the 100 % cache on the server ran on 2026-10-22
(`docs/runs/cache-migration-100pct-2026-10-22.yml`, `docs/runs/content-addressed-cache-acceptance-100pct-2026-10-22.yml`; a smoke of the mechanics); treat the saved
recomputation as a design property, not as a measured speed-up.

`synpp_expected_stale_stages` (in the `config:` block of `configs/base_bs.yml`, default `[]`)
turns the report into a gate. An empty list means no gate (the report is only logged). With stage
names listed, any other stage that is stale for its own reasons aborts the launch with exit code 2
before the first stage executes, and the log notes how many further stages will recompute because an
ancestor is stale. `synpp_explain_before_run: false` skips the check; `dryrun: true` skips it too.
`scripts/explain_stale_stages.py --expect ""` is stricter than the launcher key: nothing may be stale
besides the run targets (exit code 2 otherwise). Details: `docs/codebase/notes/synpp-fork.md`.

</details>

### Commute-day-state model

<details>
<summary><b>Settings of the reporting-day states</b></summary>

`python scripts/run_synpp.py` remains the single entry point; the model itself is governed
by four keys in `configs/base_bs.yml` plus one analysis-stage default
(`cds_max_states_outside_employed_share`, not set in `configs/base_bs.yml` — see below;
ADR-0104, issue #244) that give every employed person with an assigned workplace a
reporting-day state in `{at_workplace, home, absent}` — a person drawn to `home` receives a
matched MiD home-office-day donor's own trip chain, and a person drawn to `absent` makes no
trip that day:

| Key | Default | Meaning |
|---|---|---|
| `commute_day_state_enabled` | `true` | Master switch. `false` leaves every worker `at_workplace` and every `.final` stage a byte-identical pass-through of the pre-assignment day. |
| `commute_day_far_threshold_km` | `200.0` (km, routed) | Assigned commute distance above which a not-kept worker may become `absent`. **ASSUMPTION**: the MiD `P_ARB_ENTF` top-code — the survey resolves nothing above it, so this is where the reference stops, not where behaviour is known to change. |
| `commute_day_absent_share_far` | `1.0` (share, `0`–`1`) | Share of not-kept far workers that become `absent` rather than `home`. **ASSUMPTION**: no observed rate exists; the pre-registered sensitivity check (ADR-0104) also runs this at `0.6`. |
| `commute_day_far_no_travel_enabled` | `true` (code default `false`) | Nobody whose workplace lies beyond `commute_day_far_threshold_km` travels there on the reporting day. Needs `day_absence_joint_far_enabled` and `commute_day_shift_home_targets_enabled`; `commute_day_absent_share_far` is then unused. |
| `commute_day_far_no_travel_absent_share` | `0.30` (share, `0`–`1`) | Share of these persons who are absent; the others have a home-office day. Calibrated so that about 1 % of the employed are absent for the distance (second home near work, Microcensus 2008); MiD 2023 states `0.397` for 100 km and more (ADR-0292). |
| `commute_day_far_no_travel_max_without_donor_share` | `0.02` (share, `0`–`1`) | Above this share of home persons without a matching home-office day the stage raises; below it they become absent and are counted. **ASSUMPTION**. |
| `commute_day_far_no_travel_max_unknown_distance_share` | `0.01` (share, `0`–`1`) | Above this share of workers without a measurable commute distance, whom the rule cannot cover, the stage raises. **ASSUMPTION**. |
| `commute_day_max_not_replaceable_share` | `0.5` (share, `0`–`1`) | Guard: above this share of the `home` cohort without any donor at any coarsening level, the model raises rather than silently reporting a home share governed by donor-pool gaps. |
| `cds_max_states_outside_employed_share` | `0.05` (share, `0`–`1`; code default of the analysis stage, not set in `configs/base_bs.yml`) | Diagnostic guard on `braunschweig.analysis.synthesis.work_participation_by_kreis`'s Check 1: raises above this share of drawn states falling outside the employed universe (an id-join defect, not a measurement). |
| `day_absence_enabled` | `true` | General day absence (issue #370, ADR-0110), independent of the commute-day-state model above: every person draws a reporting-day absence state from the committed SrV 2023 tables (household stage, then an individual residual per age band). `false` leaves every person `present` and every `.final` stage byte-identical to the pre-#370 reporting day. |
| `day_absence_household_stage_enabled` | `true` | `false` runs an individual-only draw at the SrV band rates (the pre-registered sensitivity arm); the household stage is what reproduces the observed household clustering of absent persons. |
| `day_absence_max_band_deviation_pp` | `1.0` (percentage points) | Guard: a band with `>= 1,000` persons whose realised absence share deviates from the SrV reference by more than this WARNS (a broken join or reference mismatch, not a target). |
| `day_absence_individual_stage_min_household_size` | `2` (persons, unclipped household size) | Minimum household size eligible for the individual residual stage (issue #388, ADR-0110 Amendment 1). Below it, "whole household absent" already IS "person absent", so the household stage alone realises the SrV single-person rate and a residual on top would over-absent singles. `1` restores the PR #387 behaviour byte-identically (every present person eligible). |
| `day_absence_escort_protection_enabled` | `true` | Persons with an escort leg in their pre-assignment diary are ineligible for the individual residual stage (issue #425, ADR-0110 Amendment 2): an escort leg evidences presence at home (ADR-0104 Assumption 4), so a person is never both "away all day" and "escorted someone" -- a combination the SrV cannot contain. The household stage stays unprotected (a household that leaves as a whole takes its escorter along). Declares `synthesis.population.trips` as a stage input only when `true`. `false` restores the PR #389 behaviour byte-identically. |

The drawn state is exported as the `commute_day_state` column of `persons.csv` (empty for a
person without an assigned workplace), as `day_absence_state` (`present` / `absent_household` /
`absent_individual`, always present) and, in the MATSim population, as the person attributes
`commuteDayState` (written only for persons that carry a state) and `dayAbsenceState`. See
[`docs/codebase/notes/commute-day-two-view-trips.md`](docs/codebase/notes/commute-day-two-view-trips.md)
for the two-view trips architecture this model relies on and
[`docs/codebase/notes/day-absence-state.md`](docs/codebase/notes/day-absence-state.md) for the
general day-absence draw and how it composes with the commute-day state.

</details>

## Outputs

The 2025 configuration writes to `eqasim-data/output_bs_100pct_2025_9b502313fc9a/`
and uses `eqasim-data/cache_bs_100pct_2025_9b502313fc9a/`. For a census run
the paths depend on scale. The following examples use the 100% census overlay.

- `working_directory` (per overlay, e.g. `eqasim-data/cache_bs_100pct_allfeat_popsim/`)
  — synpp stage cache incl. `.merged_config.yml`.
- `output_path` (e.g. `eqasim-data/output_bs_100pct_allfeat_popsim/`) — the
  synthetic population (CSV/parquet), MATSim scenario files, analysis reports,
  SimWrapper bundle.
- MATSim `simulation_output/` is archived into `<output_path>/matsim_output/`
  (run-named, survives cache wipes; ADR-0064).
- `<working_directory>/monitoring/` — this run's own resource time series
  (`resource_series_<timestamp>.jsonl`, one sample every 30 s) plus the
  `.summary.md` / `.summary.json` written when the run ends: peak per-worker RSS,
  per-stage wall/CPU split, the private memory of every worker pool (ADR-0135),
  disk high-water mark, kernel OOM/segfault counts
  (ADR-0100). Produced for every run, including one that fails; the markdown block
  is meant to be pasted into the run manifest. `monitoring_enabled: false` switches
  it off.
- Every significant run gets a **run manifest** under
  [`docs/runs/`](docs/runs/) — the authoritative record of what ran and what it
  was validated against.

## Documentation

Information is maintained once (machine-readable) and rendered into views —
see [`docs/DOCUMENTATION_GOVERNANCE.md`](docs/DOCUMENTATION_GOVERNANCE.md) for
the full ownership model:

| You want to know… | Read |
|---|---|
| How the model works (10 min) | [`docs/MODEL_OVERVIEW.md`](docs/MODEL_OVERVIEW.md) |
| What is active in production right now | [`docs/generated/STATUS.md`](docs/generated/STATUS.md) |
| The actual pipeline / stage semantics / Bavaria lineage | [`docs/generated/PIPELINE.md`](docs/generated/PIPELINE.md), [`docs/generated/STAGES.md`](docs/generated/STAGES.md), [`docs/generated/LINEAGE.md`](docs/generated/LINEAGE.md) |
| Feature evidence (tests, references, validation runs) | [`docs/generated/FEATURES.md`](docs/generated/FEATURES.md) + `docs/registry/features/` |
| Every dataset, its license and exact path | [`docs/generated/DATA.md`](docs/generated/DATA.md) + `docs/registry/data/` |
| Why a decision was made (incl. rejected ideas) | [`docs/generated/DECISIONS.md`](docs/generated/DECISIONS.md) + `docs/decisions/` |
| What ran and what it proved | [`docs/generated/RUNS.md`](docs/generated/RUNS.md) + `docs/runs/` |
| Scientific method details per feature | [`docs/features/`](docs/features/) |
| Codebase conventions / testing / architecture notes | [`docs/codebase/`](docs/codebase/) |

Rebuild the generated views with `python -m braunschweig.documentation build`;
never edit `docs/generated/*` by hand.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) — the canonical workflow (brainstorm →
plan → worktree → TDD → verify → review → PR → record) and the registry upkeep
duties (new stage → Stage Registry, new feature → Feature Registry, new dataset
→ Data Registry + verifier, decision → ADR, significant run →
run manifest, then `python -m braunschweig.documentation check`).

## Issues / support

Open work is tracked exclusively as **GitHub issues on the fork**:
<https://github.com/TUBS-IVS/eqasim-bs/issues> (templates: feature / bug /
decision). PRs always target `TUBS-IVS/eqasim-bs:main` — never the
`eqasim-org/eqasim-bavaria` upstream.

## Citation

If you use this code or the synthetic population it produces, please cite both
the upstream eqasim methodology and this regional fork (see
[`CITATION.cff`](CITATION.cff)):

```
Hörl, S. and Balac, M. (2021). Synthetic population and travel demand
for Paris and Île-de-France based on open and publicly available data.
Transportation Research Part C: Emerging Technologies, 130, 103291.
https://doi.org/10.1016/j.trc.2021.103291

eqasim-bs (2026). Synthetic population for the Großraum Braunschweig
region. https://github.com/TUBS-IVS/eqasim-bs
```

## License

Code: GPL-2.0, as in [`LICENSE`](LICENSE) (inherited from upstream eqasim). Generated synthetic population
data: see the individual input licences in the
[Data Registry](docs/generated/DATA.md); the most restrictive input licence
requires non-commercial use of any output that depends on it. The MiD 2023 B1
and SrV 2023 microdata are restricted scientific-use files and must never be
redistributed.
