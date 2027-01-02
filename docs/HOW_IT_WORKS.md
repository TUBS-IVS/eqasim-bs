# How the model works

This page describes the parts of the model in more detail than the [README](../README.md#how-it-works). The [model overview](MODEL_OVERVIEW.md)
summarizes the scientific approach in ten minutes, and the [status page](generated/STATUS.md) lists the features that are active in the current
production configuration.

- [Region](#region)
- [Census and population synthesis](#census-and-population-synthesis)
  - [The year 2025](#the-year-2025)
  - [Three ways to generate the population](#three-ways-to-generate-the-population)
- [Daily plans](#daily-plans)
- [Household cars](#household-cars)
  - [Battery-electric cars](#battery-electric-cars)
- [Stages and outputs](#stages-and-outputs)
  - [Relation to eqasim](#relation-to-eqasim)

## Region

The region is the **Zweckverband Großraum Braunschweig (ZGB-8)** with about 1.13 million inhabitants in eight
districts and independent cities (ARS prefix `031`):

| AGS | Name | | AGS | Name |
|-----|------|-|-----|------|
| 03101 | SK Braunschweig | | 03153 | LK Goslar |
| 03102 | SK Salzgitter | | 03154 | LK Helmstedt |
| 03103 | SK Wolfsburg | | 03157 | LK Peine |
| 03151 | LK Gifhorn | | 03158 | LK Wolfenbüttel |

Göttingen (03159) and Northeim (03155) are not included, since they lie outside the ZGB. The bounding box in EPSG:25832 (UTM 32N) is
542 000 – 691 000 E and 5 700 000 – 5 900 000 N. The project-wide metric CRS is **EPSG:25832**.

## Census and population synthesis

The census and [PopulationSim](https://github.com/TUBS-IVS/populationsim) form the basis of the model. [Figure 2 of the
README](../README.md#census-and-population-synthesis) shows the way from the published census to the synthetic population at the end of 2025.

The German census of 2022 (Zensus 2022) provides the number of residents and households in cells of 100 m. However, the published numbers are
slightly altered for data protection, and small numbers are left out. As a result, the household sizes do not add up to the published number of
households in 86 % of the cells of the region. Therefore, the cells are prepared with [cleancensus](https://github.com/TUBS-IVS/cleancensus), which
harmonizes the values within each cell and between the grid sizes ([Petre et al., 2026](https://doi.org/10.1016/j.procs.2026.04.122)). In the
figure, a cell is referred to as consistent if its household sizes add up to its number of households.

Subsequently, PopulationSim selects households of the travel survey MiD 2023 for each cell. All further steps, from the homes and workplaces to the
household cars and the simulation, are based on this population.

The [reference run](runs/prod100_cold_20261205.yml) of the README used an earlier version of the harmonized cells. The values corrected since then,
such as those of owners and buildings, are listed in the [description of cleancensus](https://github.com/TUBS-IVS/cleancensus#corrected-values).
The run has 1.13 million residents, since it also placed the residents of care homes, dormitories and other shared accommodation in private
households. Today, the population contains the residents of private households only ([decision and
limits](decisions/ADR-0312-population-of-private-households-behind-a-switch.md)).

### The year 2025

For the model of 31 December 2025, [bs_2025.yml](../configs/overlays/bs_2025.yml) is used with the
[five regional input tables](population/DATA_LAYOUT.md#optional-annual-estimates). It is the production version for the model year 2025
([decision](decisions/ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md)), whereas the 1 %, 25 % and 100 % scale overlays use
the census date.

- **New homes.** The [annual estimate of cleancensus](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md) uses a neural
  network that has learned on the census of Germany how many residents a building has. It reads the buildings on two dated maps, and their difference
  decides where people live in new homes. New housing is tied to the officially completed dwellings.
- **People.** The population of every municipality is official. Residents grow older, move, and others of their age take their place, so that
  student quarters keep their students.
- **Households.** The shares of the household sizes follow the census and the change in household membership by age from 2022 to 2025.
- **Private households.** In the estimate, 1,114,411 of 1,133,421 residents live in private households, and only these residents enter the targets of
  PopulationSim. The synthetic population has 1,114,203 residents at the end of 2025.
- **Import.** The importer keeps the remaining residents in the population balance, checks the regional geography and writes a run
  configuration with its own inputs, cache, working directory and output. It projects the rates of 2022 onto the private population, accounts for
  changes in insured employment and applies the student correction once. The education controls use the proportions of the census and the
  population totals of 2025. The importer stops if the targets of a cell or a square contradict each other.

PopulationSim then builds the households in the same way as for the census date. The population up to the homes passed the eight rules of the
[control run](runs/popsim-2025-home-100pct-2027-01-01.yml). Trips, cars and traffic of 2025 have not been run yet. What still differs between the two
years is described in the [note on the comparison](codebase/notes/comparing-the-census-date-with-2025.md). The
[data layout](population/DATA_LAYOUT.md#optional-annual-estimates) contains the commands for an annual run, the treatment of households with children
and the limits of the estimates.

### Three ways to generate the population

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
[`docs/generated/PIPELINE.md`](generated/PIPELINE.md); per-stage semantics
and Bavaria lineage live in the Stage Registry
([`docs/generated/STAGES.md`](generated/STAGES.md)).

## Daily plans

Every person of the synthetic population follows the daily plan of a person of the travel survey. The purposes and the order of the trips
originate from the survey, whereas the destinations are assigned by the model. How a survey day becomes a plan is set with the
[plan-structure keys](USAGE.md#running-the-model), and the [note on the departure times](codebase/notes/departure-time-model.md) describes
how the first departure of the day is adjusted.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="assets/readme/departures-phone.svg">
    <img src="assets/readme/departures.svg" width="100%" alt="One curve per trip purpose over the simulated weekday. Departures to work peak at 07:20, to education at 07:25, for escorting at 07:40, for shopping at 10:00, for leisure at 16:00 and to home at 16:00.">
  </picture>
  <br><b>Figure 1.</b> Departure times differentiated by trip purpose. Each curve is scaled to its own maximum.
</p>

Figure 1 shows the departure times differentiated by trip purpose. The departures to work peak at 07:20 and those to education at
07:25, whereas shopping trips peak at 10:00 and leisure trips at 16:00. Since each curve has its own scale, its height does not
indicate the number of trips, which is stated for each purpose.
Trips with other purposes and trips to destinations outside the region are not shown. They account for 13 % of all trips.

## Household cars

The household cars are synthesized in successive steps. First, it is determined which cars are company cars, depending on the
employment and the workplaces of the household members, the economic status of the household and its district
([ADR-0303](decisions/ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md)). Since company cars are larger
and more often battery-electric, segment, drive type and model series are drawn separately for private cars and company cars.
The segment is drawn depending on the economic status and the type of area. Subsequently, the drive type is drawn depending on
the segment, the location of the home and the economic status, and the model series is drawn from the registered cars of this
segment and drive type ([ADR-0291](decisions/ADR-0291-drive-type-before-model-series.md)). For company cars of employees at
the Volkswagen sites of the region, we assumed that the model series belongs to a marque of the group. The age follows the
registered cars of the segment and of the model series, whereas the household survey only provides the differences between the
economic statuses ([ADR-0300](decisions/ADR-0300-cars-near-the-registered-proportions.md)). Finally, a registered vehicle
type of this model series and age determines the rated power.

[Figure 3 of the README](../README.md#household-cars-as-an-example) presents the result of these steps for
eight synthetic cars. The shares of segment and drive type refer to the district, whereas the shares of model series, age and rated power
refer to the whole region. The 100 lights on the horizon represent the drive types of all household cars.

### Battery-electric cars

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="assets/readme/electric-share-phone.svg">
    <img src="assets/readme/electric-share.svg" width="100%" alt="Animated stack of four maps of the surroundings of Braunschweig. In each map, blocks rise according to the share of electric cars: first the registered private cars per district, then the registered private cars per municipality, then all registered cars per cell of 5 km and finally the household cars of the model per municipality. For Cremlingen, the maps show 3.0 % in its district, 4.0 % in the municipality, factors from 0.8 to 1.2 in its cells and 4.5 % of the household cars.">
  </picture>
  <br><b>Figure 2.</b> From the registered cars to the share of battery-electric cars per municipality. The higher a block, the higher the share, whereby the cells are drawn at half the scale.
</p>

The share of battery-electric cars in a municipality is derived from the registered cars. Figure 2 presents the four steps for the
surroundings of Braunschweig. As an example, the municipality of Cremlingen and its district are outlined in white:

1. **District:** The drive types of the household cars in each district are the starting point
   ([ADR-0290](decisions/ADR-0290-household-fleet-margins.md)), separately for private cars and company cars
   ([ADR-0303](decisions/ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md)). In the district of
   Wolfenbüttel, 3.0 % of the registered private cars are battery-electric.
2. **Municipality:** In Cremlingen, 4.0 % of the registered private cars are battery-electric. The ratio of both shares, 1.3, is
   the factor of the municipality.
3. **Cell of 5 km:** A grid of 5 km provides the share of electric cars, including plug-in hybrids, among all registered cars.
   Dividing the share in the cell of the home by the mean of all homes in the municipality yields a second factor, which ranges
   from 0.8 to 1.2 in Cremlingen. It is not used in Braunschweig and Wolfsburg, since we assumed that the registrations there
   describe company fleets ([ADR-0304](decisions/ADR-0304-a-district-keeps-its-drive-types-after-the-place-factors.md)).
4. **Household cars:** Both factors only shift electric cars between the places of a district, whereas the district keeps its own
   share. Subsequently, the drive type of each car is drawn. In the model, 4.5 % of the household cars in Cremlingen are
   battery-electric. This is more than among the registered private cars, since the household cars include company cars, which
   are more often battery-electric.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="assets/readme/electric-cars-phone.svg">
    <img src="assets/readme/electric-cars.svg" width="100%" alt="Map with the share of battery-electric cars among the household cars per municipality and bar chart of this share per district, from 4.0 % in Gifhorn to 1.8 % in Salzgitter.">
  </picture>
  <br><b>Figure 3.</b> Share of battery-electric cars among the household cars per municipality. The larger the dots, the higher the share.
</p>

Figure 3 presents the result for the whole region. Among the household cars, 3.3 % are battery-electric. Their share is highest
in Gifhorn with 4.0 % and lowest in Salzgitter with 1.8 %. The registered cars of all holders would overestimate the shares in
Wolfsburg and Braunschweig, since they include the large company fleets of both cities. In small municipalities, the share also
contains the random variation of the draw. Since the registrations are an input of the model, Figures 2 and 3 must not be
interpreted as validation.

## Stages and outputs

[Figure 4 of the README](../README.md#model-structure) shows all stages of a production run. A model run generates the following output:

1. A **synthetic population** (households, persons, daily activity chains and trips) of the Zweckverband Großraum Braunschweig
   with a sampling rate of 1 – 100 %.
2. A **MATSim scenario** (network, transit schedule, vehicles and plans), which is simulated with the project's own fork
   [`eqasim-java-bs`](https://github.com/TUBS-IVS/eqasim-java-bs).
3. **Analysis and validation output** (MiD validation report, fit of the population controls and
   [SimWrapper](https://simwrapper.github.io/) dashboards).

### Relation to eqasim

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="assets/readme/origins-phone.svg">
    <img src="assets/readme/origins.svg" width="100%" alt="One tile per stage of a production run, colored by its origin: stages of eqasim that are used without changes, stages that are replaced or extended for Braunschweig, and new stages.">
  </picture>
  <br><b>Figure 4.</b> Origin of the stages of a production run.
</p>

eqasim-bs is a regional fork of the [eqasim](https://github.com/eqasim-org) pipeline and is based on
[`eqasim-org/eqasim-bavaria`](https://github.com/eqasim-org/eqasim-bavaria) (forked at `b20fbe6`, 2025-10-06, ADR-0000). The
[synpp](https://github.com/eqasim-org/synpp) pipeline, the structure of the stages and the MATSim scenario builder were adopted.
However, the Bavarian data loaders were replaced by equivalents for Lower Saxony and Braunschweig, and further data-driven
components were added. The [lineage page](generated/LINEAGE.md) states for each stage whether it is inherited, configured,
extended, overridden or new, and [`docs/UPSTREAM_DELTA.md`](UPSTREAM_DELTA.md) documents the differences from the fork
point. Corrections from the actively developed [`eqasim-france`](https://github.com/eqasim-org/eqasim-france) are ported periodically
([list](UPSTREAM_FIX_SWEEP.md)).
