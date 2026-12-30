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
data, we generate a synthetic population of 1.13 million residents with their homes, workplaces, schools, cars and daily
plans. Subsequently, one weekday of this population is simulated with [MATSim](https://matsim.org).

> [!IMPORTANT]
> eqasim-bs is research software under active development and has not been released yet. The whole region can already be
> simulated. However, interfaces, configuration keys and parameters can still change, so that results are preliminary and
> should be stated together with the commit hash. The results shown on this page originate from a single simulation run, except
> for the household cars in Figures 6 and 7. They are **not validated**, and a calibrated modal split does not exist yet (see
> [Validation status](#validation-status)).

## Simulated weekday

<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: no-preference)" type="image/avif" srcset="docs/assets/readme/city-day-phone.avif">
    <source media="(max-width: 600px)" srcset="docs/assets/readme/city-day-phone.webp">
    <source media="(prefers-reduced-motion: no-preference)" type="image/avif" srcset="docs/assets/readme/city-day.avif">
    <img src="docs/assets/readme/city-day.webp" width="100%" alt="Film of the center of Braunschweig over one simulated weekday. The windows of the buildings light up amber for people at home, blue for people at work, green for education and pink for other activities, while the lights of cars and trucks move along the roads and a clock runs from 03:00 to 03:00.">
  </picture>
  <br><b>Figure 1.</b> Simulated weekday in the center of Braunschweig.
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

The household cars are synthesized in successive steps. First, the segment of a car is drawn depending on the economic status of
the household and the type of area. Subsequently, the drive type is drawn depending on the segment, the municipality and the
economic status, and the model series is drawn from the registered cars of this segment and drive type
([ADR-0291](docs/decisions/ADR-0291-drive-type-before-model-series.md)). The age follows the registered cars of the segment and
of the model series, whereas the household survey only provides the differences between the economic statuses
([ADR-0300](docs/decisions/ADR-0300-cars-near-the-registered-proportions.md)). Finally, a registered vehicle type of this model
series and age determines the rated power.

Figure 6 presents the result of these steps for eight synthetic cars. The shares of segment and drive type refer to the
district, whereas the shares of model series, age and rated power refer to the whole region. The 100 lights on the horizon
represent the drive types of all household cars.

The reference run was computed before the latest revision of the fleet model. Therefore, Figures 6 and 7 are based on a
[separate draw of the household cars](docs/runs/fleet-registered-proportions-residents-2026-12-26.yml) for an earlier synthetic
population, whose number of household cars differs from the one stated above.

### Battery-electric cars

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/electric-cars-phone.svg">
    <img src="docs/assets/readme/electric-cars.svg" width="100%" alt="Map with the share of battery-electric cars among the household cars per municipality and bar chart of this share per district, from 4.1 % in Gifhorn to 1.9 % in Salzgitter.">
  </picture>
  <br><b>Figure 7.</b> Share of battery-electric cars among the household cars per municipality. The larger the dots, the higher the share.
</p>

Of 579,501 household cars, 18,998 are battery-electric, i.e. 3.3 %. Their share is highest in Gifhorn with 4.1 % and lowest in
Salzgitter with 1.9 %. The drive types are fitted to the private cars of each district and the company cars that households use
([ADR-0290](docs/decisions/ADR-0290-household-fleet-margins.md)). The registered cars of all holders, in contrast, include the
large company fleets in Wolfsburg and Braunschweig and would overestimate the shares in both cities. Since the registrations are
an input of the model, Figure 7 must not be interpreted as validation.

## Model structure

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/pipeline-phone.svg">
    <img src="docs/assets/readme/pipeline.svg" width="100%" alt="Dependency graph of a production run. Every dot is a stage and every line a dependency; light runs through the stages of the population, the locations, the external traffic, the daily plans, the simulation and the evaluation in the order of their computation.">
  </picture>
  <br><b>Figure 8.</b> Stages of a production run in the order of their computation.
</p>

The model is implemented as a graph of [synpp](https://github.com/eqasim-org/synpp) stages, which leads from the raw data to the
analysis of the results. Each dot in Figure 8 represents a stage, and each line represents a dependency. As a result, only the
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
  <br><b>Figure 9.</b> Origin of the stages of a production run.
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
  <br><b>Figure 10.</b> Command of a complete model run and its longest stages.
</p>

The run times in Figure 10 refer to the [reference run](docs/runs/prod100_cold_20261205.yml), which used its own copy of the
settings for the full population. The simulation with 58 iterations took 34 h 06 min.

1. **Installation:** The environment and the Java fork are installed first (see [Requirements](#requirements) and
   [Installation](#installation)).
2. **Data:** Most of the input data are openly available. However, the production model also requires the travel survey MiD
   2023, whose access is restricted, and building and parking data, which are available from TUBS-IVS on request. All files are
   listed in [Data setup](#data-setup), and `python scripts/verify_braunschweig_inputs.py --matsim --pipeline popsim_mid` reports the
   missing files of the production model.
3. **Small example:** The population of a 1 % sample can be generated from public data only, i.e. without the travel survey and
   without files from TUBS-IVS. Of the external programs, this example only needs `git` and `osmconvert`; Java and the Java fork
   are not necessary. Its input files are listed in the [run record](docs/runs/fresh-clone-small-run-2026-12-23.yml). On the run server,
   it took 34 min:
   `python scripts/run_synpp.py configs/fixtures/config_smoke_simple_ipf.yml`
4. **Complete model:** The command in Figure 10 runs the model for the whole region. The sampling rates and settings are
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

All figures on this page were drawn with [code from this repository](braunschweig/analysis/readme_showcase/README.md). They are
based on one simulation run, [`prod100_cold_20261205`](docs/runs/prod100_cold_20261205.yml), and on the
[stage registry](docs/generated/STAGES.md). In addition, Figure 2 is based on the published census, and Figures 6 and 7 are
based on the draw of the household cars
[`fleet-registered-proportions-residents-2026-12-26`](docs/runs/fleet-registered-proportions-residents-2026-12-26.yml).
Except for the running counters, the numbers shown are listed in [`facts.json`](docs/assets/readme/facts.json).

Buildings: LGLN (ALKIS, LoD2), [dl-de/zero-2-0](https://www.govdata.de/dl-de/zero-2-0). Roads:
[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. District borders:
© [BKG](https://www.bkg.bund.de) (2026) [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), simplified,
[data sources](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf). Census:
© Statistische Ämter des Bundes und der Länder, [Zensus 2022](https://www.zensus2022.de),
[dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), harmonized with cleancensus. Registered cars as input of the household
cars: [Kraftfahrt-Bundesamt](https://www.kba.de), [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0).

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
    I4["OSM / ALKIS / LoD2 / ATKIS"] --> LOC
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

> **Data-protection policy.** This repository hosts **no** third-party
> statistical registers. The only committed data are small derived **aggregate
> reference tables** (`eqasim-data/data/braunschweig/{mid,srv}/…​.csv`,
> `braunschweig/kba/derived/*.csv`, `braunschweig/buildings/bosserhof_class_to_*.csv`,
> `braunschweig/calibration/detour_circuity_params.csv`,
> `braunschweig/lsn/lsn2022_income_tax_by_kreis.csv`,
> `braunschweig/nds_bbs_share_by_age.csv`), the curated parking cost zone release tables
> (`braunschweig/parking/parking_*_2026.csv*`, see *Parking cost zones* below; its three geometry files are not
> distributed) plus their provenance docs. **Everything else is
> downloaded/obtained by you** and placed under `eqasim-data/data/` at the exact
> path below. Restricted inputs are never committed and never redistributed.

The machine-readable source of truth for every dataset (provider, license,
roles, exact path, downloader, restrictions) is the **Data Registry**:
[`docs/registry/data/*.yml`](docs/registry/data/), rendered as a table in
[`docs/generated/DATA.md`](docs/generated/DATA.md). The tables below are the
setup-oriented summary; all target paths are **relative to `eqasim-data/data/`**.

### Automatically downloadable (script)

<details>
<summary><b>Show the download scripts</b></summary>

| Dataset | Command | Destination |
|---------|---------|-------------|
| RegioStaR typology (BMV/BBSR) | `python scripts/download_regiostar.py` | `regiostar/regiostar_referenzdateien_2024.xlsx` |
| Zensus 2022 open 100 m grid | `python scripts/download_zensus_grid.py` | `zensus_grid/population_100m.parquet` |
| VerBindungen zones + commuter OD | `python scripts/download_verbindungen.py` | `verbindungen/` |
| german-wide-freight v3 (plans + DE/EU network) | `python scripts/download_german_wide_freight.py` | `braunschweig/freight/german-wide-freight-v3/` |
| Mikrozensus 2024 commuter tables (only needed to rebuild the committed margin tables) | `python scripts/download_mikrozensus_pendler.py` | `braunschweig/mikrozensus/mikrozensus2024_*.csv` |
| BA commuter flows by NACE section (optional, parked feature) | `python scripts/download_ba_pendler_detailed.py` | `braunschweig/` (per-export name) |

</details>

### Manual downloads (open sources)

<details>
<summary><b>Show the open datasets with source and target path</b></summary>

| Dataset | Where / which table | Destination (relative to `eqasim-data/data/`) |
|---------|---------------------|-----------------------------------------------|
| **VG250-EW** boundaries + population (BKG) | [gdz.bkg.bund.de](https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/verwaltungsgebiete/) — GeoPackage UTM32s | `germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip` |
| **KBA FE4** driving licences | [kba.de](https://www.kba.de) — Fahrerlaubnisbestand FE4 | `germany/fe4_2024.xlsx` |
| **ENTD 2008** French HTS (open donor) | [statistiques.developpement-durable.gouv.fr](https://www.statistiques.developpement-durable.gouv.fr/enquete-nationale-transports-et-deplacements-entd-2008) | `entd_2008/{Q_individu,Q_tcm_individu,Q_menage,Q_tcm_menage_0,K_deploc}.csv` |
| **DESTATIS 12411-0018** population Kreis×sex×age | [www-genesis.destatis.de](https://www-genesis.destatis.de/genesis/online) code `12411`, flat CSV | `braunschweig/12411-0018_de.csv` |
| **GENESIS 13111-06-02-4** SvB at residence | [regionalstatistik.de](https://www.regionalstatistik.de/genesis/online) code `13111` | `braunschweig/13111-06-02-4.xlsx` |
| **GENESIS 13111-01-03-5** SvB at workplace | regionalstatistik.de code `13111` | `braunschweig/13111-01-03-5.xlsx` |
| **Priors of the suppressed cells of 13111-01-03-5** (BA Gemeindeband counts, June 2024, plus one stated assumption) | committed with the checkout (record `svb_workplace_suppressed_cell_priors`, ADR-0215) | `braunschweig/svb/svb_workplace_suppressed_cell_priors.csv` |
| **ETR 2025 employed persons per Kreis** (Erwerbstaetigenrechnung der Laender; district totals of the 2025 work-potential release) | committed with the checkout (record `etr2025_employed_by_kreis`, ADR-0216) | `braunschweig/svb/etr2025_employed_by_kreis.csv` |
| **BASt permanent count stations 2024** (working days Monday to Friday, stations inside the study area; count reference of issue #693, read by no stage) | committed with the checkout (record `bast_permanent_counts_2024`, CC BY 4.0) | `braunschweig/counts/bast_dz_2024_study_area.csv` |
| **BISKO 2024 well-to-wheel CO2e factors** (petrol, diesel, federal grid mix; factor table of indicator CI02, read by no stage yet) | committed with the checkout (record `bisko_wtw_factors_2024`, CC BY 4.0) | `braunschweig/climate/bisko_wtw_factors_2024.csv` |
| **Pinned workplace sites** (evidenced headcounts, hand-edited; read by `scripts/prepare_workplace_potentials.py`) | committed with the checkout (record `workplace_pinned_sites`, ADR-0216) | `braunschweig/svb/workplace_pinned_sites.csv` |
| **Building-potential corrections, cumulative evidence set 2025** (evidence tables, retail format table and retail rule parameters; read by `scripts/prepare_building_potentials_2025.py`, read by no model stage) | committed with the checkout (record `building_potential_corrections_2025`, ADR-0231) | `braunschweig/buildings/corrections_2025/manifest.portable.json` |
| **Shift place types** (place type per building use class; read by the places stage of the shift days) | committed with the checkout (record `shift_place_types`, ADR-0219) | `braunschweig/svb/shift_place_types.csv` |
| **Shift place weights** (pilot fit per work-time class, method confirmed by the owner; tied to building release 2025c; read by the workplace exchange) | committed with the checkout (record `shift_place_weights`, ADR-0219) | `braunschweig/svb/shift_place_weights.csv` |
| **Mikrozensus 2023 shift and night work by WZ 2008 division** (nine divisions, of the ten the paper prints, plus the total; from Bundestag Drucksache 20/14004; read by the shift-work floor at documented sites of issue #709) | committed with the checkout (record `mikrozensus_shift_work_by_division`) | `braunschweig/svb/mikrozensus_shift_work_by_division.csv` |
| **Shift site sectors** (division of 15 pinned sites from public statements; read by the shift-work floor at documented sites of issue #709) | committed with the checkout (record `shift_site_sectors`) | `braunschweig/svb/shift_site_sectors.csv` |
| **Shift site shift shares** (own shift and night shares of three Salzgitter steel sites from documented shift-system counts, source offline; read by the shift-work floor at documented sites of issue #709) | committed with the checkout (record `shift_site_shift_shares`) | `braunschweig/svb/shift_site_shift_shares.csv` |
| **SrV 2023 morning departures from the own workplace** (departure time of the night shift day's morning return) | committed with the checkout (record `srv2023_morning_departure_from_workplace`, ADR-0219) | `braunschweig/srv/srv2023_morning_departure_from_workplace.csv` |
| **BA gemband-dlk** employees by sector | [statistik.arbeitsagentur.de](https://statistik.arbeitsagentur.de) — Gemeindeband | `braunschweig/gemband-dlk-0-202506-xlsx.xlsx` |
| **BA Pendleratlas** Ein-/Auspendler (Kreis OD) | statistik.arbeitsagentur.de — Pendleratlas (krpend), both exports for all German Kreise | `braunschweig/statistik_pendler_2026042493412.csv` + `braunschweig/statistik_pendler_2026042493430.csv` |
| **Zensus 2022 5000H-2001** households by size | [ergebnisse.zensus2022.de](https://ergebnisse.zensus2022.de) flat file | `braunschweig/5000H-2001_de_flat.csv` |
| **Zensus 2022 1000A-2081** persons by household size×type (only for the IPF workflow, incl. the small example) | ergebnisse.zensus2022.de | `braunschweig/1000A-2081_de_flat.zip` |
| **Zensus 2022 1000A-3082** persons age×sex×size (only for the IPF workflow, incl. the small example) | ergebnisse.zensus2022.de | `braunschweig/1000A-3082_de_flat.zip` |
| **Zensus 2022 2000S-2001** employed by age (previous employment-grid age shape; only with `employment_grid_age_shape_source: zensus2022_2000S_2001`) | ergebnisse.zensus2022.de | `braunschweig/popsim/zensus2022_employment_by_age_ref.csv` |
| **Zensus 2022 Regionaltabelle "Bildung und Erwerbstätigkeit"** (employed by age × sex for every Kreis) | zensus2022.de — Regionaltabelle xlsx (the cleancensus repo keeps a copy under `data/raw/regionaltabellen/`) | processed below into `braunschweig/popsim/zensus2022_employed_by_age_kreis.csv` |
| **Zensus 2022 2000S-2001** pupils and students without paid work, age 20-29, per Kreis/Land/Germany (student commuting, #140) | ergebnisse.zensus2022.de — JSON per region level (Kreis, Land, Germany) plus structure file, in `braunschweig/popsim/raw_zensus2022_2000S-2001/` | processed below into `braunschweig/popsim/zensus2022_students_20_29_kreis.csv` |
| **BBSR INKAR** household income (+ optional panel) | [inkar.de](https://www.inkar.de) | `braunschweig/E_Haushaltseinkommen.xls` (+ `braunschweig/E_*.xls`) |
| **KBA FZ 27 / FZ 12.1 / EV series / 46251** fleet sources | kba.de + regionalstatistik.de | `braunschweig/kba/{fz27_202501.xlsx,fz12_2025.xlsx,raw/}` |
| **KBA FZ 6** registered vehicles per type code, 1 January 2026 (only to rebuild the tables of vehicle types) | [data record](docs/registry/data/kba_fz_registrations.yml) with page and checksum | `braunschweig/kba/raw/kba_fz6_typen_bestand_20260101.xlsx` |
| **KBA wohnmobile stock by holder age** (Stichtag 2025-04-01, hand-transcribed) | committed with the checkout (record `kba_wohnmobile_holder_age`) | `braunschweig/kba/derived/kba_wohnmobile_holder_age.csv` |
| **ALKIS Hausumringe NI** (~1.7 GB) | [opengeodata.lgln.niedersachsen.de](https://opengeodata.lgln.niedersachsen.de) | `braunschweig/buildings/gebaeude-ni.zip` |
| **ATKIS Basis-DLM landuse NI** (~3.2 GB) | opengeodata.lgln.niedersachsen.de | `braunschweig/landuse/FS_LN_03_NI_260101.zip` |
| **LGLN LoD2** building heights (tiles) | opengeodata.lgln.niedersachsen.de | downloaded and preprocessed by `scripts/preprocess_lod2_heights.py` |
| **OSM Niedersachsen PBF** (~470 MB) | [download.geofabrik.de](https://download.geofabrik.de/europe/germany/niedersachsen-latest.osm.pbf) | `osm/niedersachsen-latest.osm.pbf` |
| **GTFS Germany (DELFI)** or ZGB feed | [opendata-oepnv.de](https://www.opendata-oepnv.de) (registration) | `gtfs_cordon/` (e.g. `gtfs_cordon/de_full_2026-06-02.zip`; config key `gtfs_path`) |
| **LSN Schulverzeichnis ABS+BBS** | [statistik.niedersachsen.de](https://www.statistik.niedersachsen.de) | processed to `braunschweig/schools/nds_schools_zgb.csv` via `scripts/extract_nds_schools.py` |
| **LSN Hochschulstatistik** (SS 2025; optional, read only with the student flow tables switched off) | statistik.niedersachsen.de | processed to `braunschweig/schools/nds_hochschulen.csv` via `scripts/seed_nds_hochschulen.py` |
| **LSN-Online K3100101** (university students per site commune) | [statistik.niedersachsen.de](https://www.statistik.niedersachsen.de) | processed to `braunschweig/schools/lsn_university_sites.csv` via `scripts/seed_lsn_university_sites.py` (local-only; #140) |
| **LSN-Online A100001K** (population by single year of age, nationality and sex, Kreis; 31 December 2022 to 2025) | [nls.niedersachsen.de](https://www1.nls.niedersachsen.de/statistik/), hand-read 2026-11-27 | committed `eqasim-data/data/braunschweig/popsim/lsn_population_20_29_by_kreis.csv` (persons aged 20 to 29 per Kreis; carries the student level to the model year, #140) |
| **Statistisches Landesamt Sachsen-Anhalt 21311-0003** (students of the three Sachsen-Anhalt institutions, WS 2022/23 and 2025/26; Magdeburg-Stendal and Harz at 2024/25 for 2025/26) | GENESIS-Online, read 2026-11-27 (Magdeburg university 2025/26: press release 186/2026) | pinned as `OUTSIDE_LSN_STUDENTS` in `scripts/seed_lsn_university_sites.py`, not a row of the site CSVs (#140) |
| **CHE DatenCHECK 2/2024** (student origins, data: Destatis) | CHE, hand-read | committed `braunschweig/schools/che_student_origins_ws2022_23.csv` via `scripts/seed_che_student_origins.py` (#140) |
| **LSN Kindertageseinrichtungen** (K2300112) | [nls.niedersachsen.de](https://www1.nls.niedersachsen.de/statistik/) | processed to `braunschweig/schools/nds_kitas_zgb.csv` via `scripts/extract_nds_kitas.py` |
| **Kita capacity evidence** | [Provider and establishment sources](docs/registry/data/kita_capacity_evidence.yml) | committed as `braunschweig/schools/kita_capacity_evidence.csv` for `kita_service_areas` with `kita_capacity_limits` |
| **Kita planning group sizes** | [City of Braunschweig service plan](docs/registry/data/kita_group_sizes.yml) | committed as `braunschweig/schools/kita_group_sizes.csv` for the same configuration |
| **Kita site supplements** (researched establishments of the LSN units Liebenburg, Hohenhameln and Schladen-Werla, issue #748) | public municipal and operator web pages, one row per page in `kita_site_supplements_sources.csv` | committed as `braunschweig/schools/kita_site_supplements.csv`; read by the kindergarten facilities stage (config key `kita_site_supplements_path`), which raises if it is missing |
| **Home-Gemeinde weights of external employees** (Pendlerrechnung der Länder 2024, Statistische Ämter der Länder, dl-de/by-2-0, with BA totals and VG250-EW; [#819](https://github.com/TUBS-IVS/eqasim-bs/issues/819)) | [pendleratlas.statistikportal.de](https://pendleratlas.statistikportal.de/data/csv/2024/) via `scripts/build_incommuter_origin_weights.py`; records [weights](docs/registry/data/incommuter_origin_weights.yml) and [flows](docs/registry/data/pendlerrechnung_2024_flows.yml) | committed as `braunschweig/pendler/incommuter_origin_weights_2024.csv`; read by the in-commuter stage (config key `braunschweig.incommuters.origin_weights_path`) while `braunschweig.incommuters.home_by_workplace_distance_enabled` is on |
| **VRB tariff zones** | [vrb-online.de](https://www.vrb-online.de/de/tickets/tarifzonen-preisstufen) | `vrb/tarifzonen.html` → `vrb/stations.json` via `scripts/build_vrb_stations_json.py` |
| **VRB tariff zone polygons** (official, Regionalverband Großraum Braunschweig ArcGIS REST; licence confirmation pending, keep local) | [webgis.regionalverband-braunschweig.de](https://webgis.regionalverband-braunschweig.de/server/rest/services/Verkehr/Tarifzonen/MapServer/0) — layer `query` with `where=1=1`, `outFields=*`, `outSR=25832`, `f=geojson` (exact `curl` in `docs/registry/data/vrb_tariff_zone_polygons.yml`) | `vrb/vrb_tarifzonen_rgb_25832.geojson` |

</details>

### Restricted / non-public inputs (never committed, never redistributed)

<details>
<summary><b>Show the restricted datasets and how to obtain them</b></summary>

| Dataset | Needed for | How to obtain | Destination |
|---------|-----------|---------------|-------------|
| **MiD 2023 B1 microdata** (7 files: Haushalte, Personen, Wege, Autos, Etappen, Reisen, Tagesreisen) | the `popsim_mid` **production** workflow (donor); the `Autos` file additionally regenerates the committed fleet cross tables; the `Haushalte`/`Personen`/`Wege` files are also read at run time by the commute-day-state home-office donor pool (ADR-0104, below) | BASt [MobilityData-Campus](https://www.bast.de/DE/Publikationen/Daten/VerhaltenundSicherheit/MDC/MobilityData-Campus_node.html) (usage agreement; infas no longer distributes it) | donor path: `braunschweig/popsim/mid2023_raw/MiD2023_{Haushalte,Personen,Wege}.csv` · fleet tables read the full package from `<popsimprep>/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV/` (or `--mid-path`) |
| **MiD 2023 regional report** (infas 7555 PDF) | regenerating the committed `braunschweig/mid/mid2023_*.csv` aggregates | delivery by ZGB / BMDV | `braunschweig/Ergebnistabellen_MiD2023_…_Braunschweig.pdf` → `scripts/extract_mid_tables.py` |
| **SrV 2023 BS+RGB trip records** | regenerating the committed `braunschweig/srv/srv2023_*.csv` aggregates (#224, #201, #262) | TU Dresden / Stadt BS / RGB scientific use | local SUF → `scripts/derive_srv_location_types.py` etc. |
| **RVB VISUM Verkehrszellen** | only the permanently-OFF TAZ feature (ADR-0067) | RVB delivery | `braunschweig/taz/rvb_verkehrszellen_epsg25832.parquet` |
| **urbistat Gemeinde age scrape** | legacy IPF Gemeinde share key only | `scripts/scrape_urbistat_bs.py` (non-redistributable) | `braunschweig/urbistat_age_gemeinden.csv` |

</details>

Without the restricted MiD B1 package, start with
`configs/fixtures/config_smoke_simple_ipf.yml` or
`configs/fixtures/config_smoke_popsim_open_mini.yml`: they read neither MiD B1 nor a
file on request. The second one runs PopulationSim for the city of Braunschweig and
additionally needs the prepared census grid of cleancensus (9.6 GB, see the next
section). The larger open-data configs need more: the building potentials or the
parking zones (on request) and, with `fleet_model_enabled` or `cordon_enabled` on, MiD B1
or tables built from it. The committed MiD/SrV aggregate tables keep all reference
comparisons working.

### Derived / preprocessed inputs (generated locally)

<details>
<summary><b>Show the derived inputs and the scripts that build them</b></summary>

| Input | Generate with | Destination |
|-------|---------------|-------------|
| ALKIS buildings parquet | `python scripts/preprocess_alkis_landuse.py` | `braunschweig/preprocessed/alkis_buildings.parquet` |
| LoD2 building heights parquet (after the ALKIS parquet, which must carry the `OI` column) | `python scripts/preprocess_lod2_heights.py` | `braunschweig/preprocessed/lod2_heights.parquet` |
| ATKIS landuse parquet | (same script) | `braunschweig/preprocessed/landuse.parquet` |
| OSM POIs parquet | `python scripts/preprocess_osm_pois.py` | `braunschweig/preprocessed/osm_pois.parquet` |
| Cordon ring network extract | `python scripts/clip_osm_to_cordon_ring.py` | `osm/germany-latest.zgb_ring.osm.pbf` + `osm/cordon/` |
| **cleancensus grid cells** (PopulationSim control totals) | [cleancensus](https://github.com/TUBS-IVS/cleancensus) pipeline (separate repo), profile `config_denoise.toml`; commit, upstream names and checksums: [data record](docs/registry/data/zensus2022_grid_cells.yml) | `braunschweig/popsim/cells/zensus2022_grid_{100m,1km}_de_v8_denoised.parquet` |
| cleancensus Kreis control tables | cleancensus pipeline | `braunschweig/popsim/kreis_controls/` |
| Employed by age × sex per Kreis (employment-grid age shape, ADR-0137) | `python scripts/extract_zensus2022_employed_by_age.py --regionaltabelle <Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx> --out eqasim-data/data/braunschweig/popsim/zensus2022_employed_by_age_kreis.csv` | `braunschweig/popsim/zensus2022_employed_by_age_kreis.csv` |
| Buildings-with-households (cell-linked) (optional, read by no stage) | popsimprep preprocessing step 5 | `braunschweig/popsim/buildings/buildings_with_households_zgb.parquet` |
| Building activity potentials (redistribution release 08, ADR-0190) | TUBS-IVS potentials pipeline delivery, copied unchanged (read directly; SHA-256 in data record `building_potentials_redistribution`) | `braunschweig/buildings/08_redistribution.gpkg` |
| Building work potentials, release 2025c (ADR-0231; production reads it since #748, config `building_potentials_path`; release 2025b of ADR-0216 is the previous one) | Written locally by `scripts/prepare_building_potentials_2025.py --as-of 2025-12-31 --release-id 2025c --manifest <local manifest> --out-dir eqasim-data/data/braunschweig/buildings/releases/2025c` (SHA-256 in the release's `release.json`; procedure in `docs/codebase/notes/building-potential-corrections.md`; data record `building_potentials_2025c`) | `braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg` |
| Census pupils and students without paid work, age 20-29, per Kreis/Land/Germany (local-only) | `python scripts/extract_zensus2022_students_by_age.py --source-dir <raw_zensus2022_2000S-2001 folder> --out eqasim-data/data/braunschweig/popsim/zensus2022_students_20_29_kreis.csv` | `braunschweig/popsim/zensus2022_students_20_29_kreis.csv` |
| University students per site commune (local-only) | `python scripts/seed_lsn_university_sites.py` | `braunschweig/schools/lsn_university_sites.csv` |
| CHE student origins (committed) | `python scripts/seed_che_student_origins.py` | `braunschweig/schools/che_student_origins_ws2022_23.csv` |
| HSN/TSN engine lookup | `python scripts/scrape_hsn_tsn.py` | `braunschweig/kba/hsn_tsn_lookup.csv` |
| MiD engine power for weak household car matches (#316) | `python scripts/build_mid_power.py --mid-path <MiD-2023-B1-CSV-directory>` | `braunschweig/kba/derived/mid2023_power.csv` (local) |
| Stock, periods, fuel codes and power distributions by drive and age (#316) | After the lookup, run `python scripts/build_fleet_variant_power.py --mid-path <MiD-2023-B1-CSV-directory> --fz6 <kba_fz6_typen_bestand_20260101.xlsx> --sv42 <kba_sv42_20250815.pdf>` with the [documented editions](docs/registry/data/fleet_model_age.yml). Rebuild older files once to include the cross-segment MiD margins. | `braunschweig/kba/derived/fleet_model_age.json` and legacy `fleet_variant_power.json` (both local) |
| Regional MiD parking and charging controls (#316) | Committed [A8, A9 and H10 aggregate](docs/registry/data/mid2023_regional_parking_charging.yml) | `braunschweig/kba/derived/mid2023_regional_parking_charging.csv` |
| Regional power threshold for compatible petrol and diesel matches (#316) | Committed [A7.2 contrast](docs/registry/data/mid2023_regional_power.yml) | `braunschweig/kba/derived/mid2023_regional_power.csv` |
| BEV maximum and PHEV system power for documented variants (#316) | Committed [catalogue examples](docs/registry/data/plug_in_power_examples.yml) | `braunschweig/kba/derived/plug_in_power_examples.csv` |
| Additional BEV and hybrid maxima with age-aware model matching (#316) | Committed [supplement with per-variant sources](docs/registry/data/plug_in_power_supplement.yml) | `braunschweig/kba/derived/plug_in_power_supplement.csv` |
| Vehicle types and displacements looked up by hand (#869) | Committed [tables with a source per type](docs/registry/data/type_catalogue_supplement.yml) | `braunschweig/kba/derived/type_{catalogue,displacement}_supplement.csv` |
| Registered vehicle types with their KBA model series (#869, committed) | `python scripts/build_kba_vehicle_types.py` ([data record](docs/registry/data/kba_vehicle_types.yml)) | `braunschweig/kba/derived/kba_vehicle_types.csv` |
| Gas and hydrogen cars per KBA model series (#869, committed) | `python scripts/build_kba_model_gas_hydrogen.py`, after the row above ([data record](docs/registry/data/kba_model_gas_hydrogen.yml)) | `braunschweig/kba/derived/kba_model_gas_hydrogen.csv` |
| ADAC model offering dates and system power for selected type codes (#316) | Run `python scripts/build_adac_catalogue.py` once locally. See [source selection and reuse](docs/registry/data/adac_catalogue.yml). Copy the resulting snapshot with other restricted inputs. Synthesis works offline. | `braunschweig/kba/derived/adac_catalogue.json` (local) |
| KBA fuel and emission codes by type and kW (#316) | Build B29 from the two [reviewed KBA PDFs](docs/registry/data/fleet_emissions.yml) with `python scripts/build_fleet_emissions.py --sv221 SV221.pdf --sv1 SV1.pdf --output eqasim-data/data/braunschweig/kba/derived/fleet_emissions.json`. Set `fleet_kba_emissions_enabled: false` for the preceding fleet without this input. | `braunschweig/kba/derived/fleet_emissions.json` (local) |
| Year and displacement by type code (#869) | Save the PDF of the [KBA list SV 4.2](docs/registry/data/fleet_type_codes.yml) as `braunschweig/kba/raw/kba_sv42_20250815.pdf`, then run `python scripts/build_fleet_type_codes.py` | `braunschweig/kba/derived/fleet_type_codes.json` (local) |
| Ages of the registered cars per segment (#869, committed) | `python scripts/build_kba_segment_age.py`, after the rows above ([data record](docs/registry/data/kba_segment_age.yml)) | `braunschweig/kba/derived/kba_segment_age.csv` |
| District parking and offline holder comparison (#316) | Committed [A8 and A6 rows](docs/registry/data/mid2023_regional_district_cars.yml) | `braunschweig/kba/derived/mid2023_regional_district_cars.csv` |
| KBA derived fleet tables (committed) | `python scripts/extract_kba_fleet.py` | `braunschweig/kba/derived/*.csv` |
| Household cars per district by drive type and Euro class (#869, committed) | `python scripts/build_household_fleet_margins.py` (committed inputs only) | `braunschweig/kba/derived/kba_kreis_{fuel,euro}_household.csv` |
| MiD fleet cross tables (committed) | `python scripts/build_mid_age_by_segment_status.py` and `python scripts/build_mid_antrieb_by_status.py` (both accept `--mid-path`) | `braunschweig/kba/derived/mid2023_{age_by_segment_status,antrieb_by_status}.csv` |
| MiD ownership cross tables (committed) | `python scripts/extract_mid_ownership_by_rs7_haustyp.py` (accepts `--raw` / `--out-dir`) | `braunschweig/mid/mid2023_cars_by_rs7_haustyp.csv`, `braunschweig/mid/mid2023_bikes_by_rs7_haustyp.csv` |
| SrV primary-distance targets (committed) | `python scripts/extract_srv_primary_distance_targets.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_commute_distance_by_kreis.csv`, `braunschweig/srv/srv2023_education_distance_by_kreis_level.csv`, `braunschweig/srv/srv2023_commute_distance_quantiles_by_kreis.csv`, `braunschweig/srv/srv2023_commute_distance_sensitivity_by_kreis.csv` (sensitivity variants, not a target) |
| SrV outbound commuting share (committed) | `python scripts/extract_srv_outbound_commute_share.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_outbound_commute_share_by_kreis.csv` -- measured survey aggregate, read by no stage; see [data record](docs/registry/data/srv2023_outbound_commute_share.yml) |
| SrV school distances by municipality type (committed) | `python scripts/extract_srv_education_distance_by_municipality_type.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_education_distance_by_municipality_type.csv` -- measured survey aggregate, read by no stage; see [data record](docs/registry/data/srv2023_education_distance_by_municipality_type.yml) |
| SrV mode shares by distance band (committed) | `python scripts/extract_srv_mode_by_distance_band.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_mode_by_distance_band.csv` -- read by the `braunschweig.synthesis.outside_tour_modes.stage` stage, which aborts if it is missing |
| SrV work-participation reference (committed) | `python scripts/extract_srv_work_participation.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_work_participation_by_kreis.csv` |
| SrV plan-structure reference (committed) | `python scripts/extract_srv_plan_structure.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` (raw SciUse microdata local-only) | `braunschweig/srv/srv2023_plan_structure_reference.csv` — read by the `plan_structure_vs_srv` analysis stage, which aborts if it is missing |
| SrV participation-universe aggregates (committed) | `python scripts/extract_srv_participation_universe.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` (raw SciUse microdata local-only); both tables come out of one run | `braunschweig/srv/srv2023_work_by_employment_by_kreis.csv`, `braunschweig/srv/srv2023_education_by_age_by_kreis.csv` — build-time inputs of the participation-universe targets below, not read at run time |
| University-student reference tables (committed, issue #140 Phase 0) | `python scripts/extract_srv_student_reference.py --raw <srv2023_raw dir> --sites <lsn_university_sites.csv, local-only> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` and `python scripts/extract_mid_student_reference.py --raw <MiD CSV dir> --out-dir eqasim-data/data/braunschweig/mid --source-commit <sha>` (raw microdata restricted, local-only); the decision tables come from `python scripts/build_student_control_evidence.py` | `braunschweig/srv/srv2023_student_*.csv`, `braunschweig/srv/srv2023_education_status_by_age.csv`, the four Phase 1 files `braunschweig/srv/srv2023_student_parameters.csv`, `srv2023_young_adult_status_by_kreis.csv`, `srv2023_student_post_matsim_reference.csv`, `srv2023_student_education_destination.csv`, the three Phase 3 files `srv2023_student_parameters_by_area.csv`, `srv2023_education_leg_by_student_status.csv`, `srv2023_student_area_rule.csv`, the role table `srv2023_education_leg_by_role.csv` (ADR-0228), `braunschweig/mid/mid2023_student_*.csv` - measurement inputs; only the `students_vs_srv` analysis stage reads three of them (parameters, student share, young-adult status) and aborts if one is missing, the PopulationSim stage reads the three SrV tables of Phase 3 (`srv2023_student_parameters.csv`, `srv2023_student_parameters_by_area.csv`, `srv2023_education_leg_by_student_status.csv`) while a student entry is on (ADR-0211) and raises if one is missing; run manifests `docs/runs/student-commuting-phase0-reference-2026-11-25.yml` (Phase 0) and `docs/runs/student-measurement-popsim100-20261120-20261126.yml` (Phase 1 measurement) |
| Student origin-destination table, balance and level table (committed, issue #140 Phase 2) | `python scripts/build_student_balance.py calibrate --sites <lsn_university_sites.csv, local-only> --vg250 <VG250 zip, local-only> --source-commit <sha> --out-dir <run artifact dir>` (weight triple and mover share against the SrV destination reference) and `python scripts/build_student_balance.py balance --weights 1,1,0.3 --mover-share 0.4 --mover-site-kreise 03158 --weights-source owner --zensus-students <csv, local-only> --zensus-employed <csv, local-only> --sites ... --sites-census-year <census-year semester copy of the site table, local-only> --vg250 ... --source-commit <sha> --artifact-dir <dir> (--label <name> | --final --out-dir eqasim-data)` | `braunschweig/schools/student_od_table.csv`, `student_balance_by_site.csv`, `student_balance_out_commuters.csv`, `student_balance_in_commuters_by_origin.csv`, `braunschweig/popsim/student_level_table.csv` - heads by home Kreis and site, derived from the committed CHE table and the local-only LSN site tables (each with ONE `semester`; model semester in `--sites`, census-year semester in `--sites-census-year`; defaults of `--mid-age-sex`, `--population`, `--population-base-date` and `--population-model-date` are the committed MiD age-sex and LSN population tables and the dates 2022-12-31 and 2025-12-31); the PopulationSim stage reads only `student_level_table.csv` (student employment concept and student entries, ADR-0211) and raises if it is missing, none of the other tables; headers name the weight triple, the mover share and their source; records `student_od_balance` and `student_level_table` |
| Adult learning venues (committed, issue #746, ADR-0227) | `python scripts/extract_adult_education_venues.py` (reduces the local review table; the headers carry the SHA-256 of both local inputs and the code commit) | `braunschweig/adult_education/adult_education_venues.csv`, `adult_education_venue_sources.csv` - the places adult education trips go to, with a teaching-place weight (ASSUMPTION, uncalibrated); map data (c) OpenStreetMap contributors, ODbL 1.0 for OSM-based points; the education stage reads the table while `education_adult_venues_enabled` is on and raises if it is missing; record `adult_education_venues` |
| Role mix of the non-students aged 18 to 29 (committed, issue #746, ADR-0228) | `python scripts/measure_education_role_mix.py` (measured on the sampled population of a recorded run; the header carries the run, commit and pickle SHA-256) | `braunschweig/calibration/education_role_mix_2026-12-07/role_mix_18_29_by_kreis.csv` - share of apprentices and pupils per Kreis, a model output held constant (ASSUMPTION, not a reference); the PopulationSim stage reads it while `braunschweig.population.popsim.student_education_role_split` is on and raises if a Kreis is missing; record `education_role_mix` |
| Weekday factors of the own-workplace targets (committed, issue #419, ADR-0272) | `python scripts/measure_own_work_target_transitions.py factors` (`--apprentices` for the second table; measured on a protected 100 % run archive and SrV 2023 aggregates, the header names the archive) | `braunschweig/targets/own_work_weekday_loss_factors.csv` and `braunschweig/targets/own_work_weekday_loss_factors_apprentices.csv` - Tue-Thu and Mon/Fri factors per split employment status, calibrated not validated, measured on the production state with both weekday-split switches off, to be re-measured that way after changes to commute distances, the home-office rule or the own-work targets (ADR-0272); the PopulationSim stage reads them while `braunschweig.population.popsim.own_work_weekday_loss_split` (and `..._apprentices`) is on and raises on a missing value or a factor outside the fixed range; records `own_work_weekday_loss_factors`, `own_work_weekday_loss_factors_apprentices` |
| Participation-universe Kreis targets (committed) | `python scripts/build_participation_universe_targets.py` (no raw data: reads the two SrV aggregates above and the committed `target2026_employment_status_by_kreis.csv`) | `braunschweig/targets/target2026_work_by_employment_by_kreis.csv`, `braunschweig/targets/target2026_education_{0_5,6_17,18plus}_by_kreis.csv` — read by the popsim stage whenever the controls of issue #368 are on (the default) |
| School-degree tables of the shift days (committed, issue #709) | `python scripts/build_srv_school_weight.py --raw <srv2023_raw dir> --census <2000S-2038_ALTGR2_GEOLK4.json, local-only> --out-dir <dir>` (raw SciUse microdata local-only); both tables come out of one run | `braunschweig/popsim/zensus2022_school_degree_by_kreis_age.csv`, `braunschweig/srv/srv2023_school_weight_factors.csv` |
| SrV work-time class tables (committed, issue #709) | `python scripts/extract_srv_work_time_classes.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv` (raw SciUse microdata local-only; reads `srv2023_school_weight_factors.csv`); all four tables come out of one run | `braunschweig/srv/srv2023_work_time_class_by_home_kreis.csv`, `braunschweig/srv/srv2023_work_time_class_by_destination.csv`, `braunschweig/srv/srv2023_work_time_class_wolfsburg_inputs.csv`, `braunschweig/srv/srv2023_morning_departure_from_workplace.csv` |
| Work-time class Kreis target (committed, issue #709) | `python scripts/build_work_time_class_target.py` (no raw data: reads the committed work-by-employment target, the SrV class tables by home district and the Wolfsburg inputs above, and the census school-degree table) | `braunschweig/targets/target2026_work_time_class_by_kreis.csv` — read by the popsim stage when `braunschweig.population.popsim.work_time_class_kreis_control` is on (the default) |
| Shift place weight tables (committed, issue #709) | `python scripts/estimate_shift_place_weight.py --buildings <workplace_potentials.gpkg of the release> --building-municipalities <building_changes.csv of that release> --building-release-label "buildings release 2025c" --out-dir <dir>` (the two release files are local-only); all three tables come out of one run | `braunschweig/svb/shift_place_weights.csv`, `braunschweig/svb/shift_place_weights_without_wolfsburg_salzgitter.csv`, `braunschweig/svb/shift_place_weights_leave_one_out.csv` |
| Regional MiD 2023 work and home-office margins (committed) | For the [offline reporting-day comparison](docs/runs/artifacts/commute-day-attribution-2026-12-15/summary.md), use the published P34.3, P35, P14.1 and P14.2 values from the regional V2 tables. No survey extract needed for this file. | `braunschweig/mid/mid2023_regional_home_office.csv` |
| MiD reporting-day work-location + home-office donor-pool references (committed) | `python scripts/extract_mid_workday_location.py --raw <mid2023_raw dir> --out-dir eqasim-data/data/braunschweig/mid --source-commit <sha>` (raw MiD microdata local-only); read at run time by the commute-day-state model (ADR-0104, below). The model's own run-time donor pool (data record `mid2023_home_office_day_donors`) has no separate file: it is rebuilt fresh from the raw MiD delivery on every run. | `braunschweig/mid/mid2023_workday_location_by_commute_distance.csv`, `braunschweig/mid/mid2023_home_office_donor_pool.csv` |
| SrV general day-absence aggregates (committed) | `python scripts/extract_srv_absence.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` (raw SciUse microdata local-only); all four tables come out of one run; the first two are read at run time by the general day-absence model (ADR-0110, below), the last two are the issue-#426 partial-household references and are not read by the pipeline: the composition table is read by `scripts/measure_absence_composition.py`, the partial-subset table by nothing yet | `braunschweig/srv/srv2023_absence_by_age_band.csv`, `braunschweig/srv/srv2023_absence_household_by_size.csv`, `braunschweig/srv/srv2023_absence_composition_by_age_band.csv`, `braunschweig/srv/srv2023_absence_partial_subset_size.csv` |
| SrV departure-time + activity-duration references (committed) | `python scripts/extract_srv_departure_times.py --raw <srv2023_raw dir> --out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>` (raw SciUse microdata local-only); both tables come out of one run. The departure-time table is read at run time by the departure-time model (ADR-0114, `departure_time_model: srv_mapped`), which aborts naming the path and the config key if it is missing; both are read by the `departure_time_vs_srv` analysis stage | `braunschweig/srv/srv2023_departure_time_reference.csv`, `braunschweig/srv/srv2023_activity_duration_reference.csv` |
| SrV escort split between primary and other schools (committed, issue #748) | `python scripts/derive_escort_location_weights.py --wege <srv2023_raw dir>/SrV2023_Wege.csv --mid-wege-path <MiD2023_Wege.csv> --out <dir>/srv2023_escort_destination_types.csv --distance-factors-output <dir>/srv2023_escort_distance_factors.csv` (raw SciUse microdata local-only); the run writes it beside `--out`, next to the two escort tables. Read at run time by `braunschweig.synthesis.locations.secondary_candidates` while the education escort comes from the facilities (`secondary_escort_education_source`, ADR-0230) | `braunschweig/srv/srv2023_escort_school_level_shares.csv` |
| SrV destination shares of secondary activities (committed, issue #748) | `python scripts/extract_srv_secondary_destinations.py --raw-dir <srv2023_raw dir> --out eqasim-data/data/braunschweig/srv/srv2023_secondary_destination_shares.csv --source-commit <sha>` (raw SciUse microdata local-only; reads `srv2023_school_weight_factors.csv`); both tables come out of one run, the district table beside `--out`. Not read by the pipeline: the calibration target of `scripts/calibrate_secondary_scorer.py` | `braunschweig/srv/srv2023_secondary_destination_shares.csv`, `braunschweig/srv/srv2023_secondary_district_shares_braunschweig.csv` |
| VRB fare tables (committed, ADR-0133) | Committed with the repository, nothing to download: the 2026 prices come from the VRB Tarifflyer 2026 and the price-stage matrix from the VRB matrix PDF of 2022 (both parsed on the parked branch `codex/regional-pt-fares`; source hashes inside the files and in their data records); the rail single fares are re-derivable with `python scripts/normalize_external_rail_single_fares.py` from the two price-list PDFs under `eqasim-data/external-tariffs/` (optional `pdfplumber`). Read by `braunschweig.matsim.simulation.prepare` because `vrb_zone_fares_enabled` is on | `docs/data/vrb-dated-price-inputs.json`, `docs/data/vrb-price-stage-matrix-2022.csv`, `docs/data/external-regional-rail-single-fares-2026.json` (repository paths, not under `eqasim-data/data`) |

</details>

Three diagnostics check the synthesised fleet against those committed references
(they read data only and write nothing):

```bash
python scripts/measure_combustion_split.py          # realised petrol/diesel vs the registered cars of 46251-02 (ZGB; not the household tables of fleet_household_margins_enabled)
python scripts/measure_gemeinde_join_coverage.py    # Gemeinde-name join coverage of the EV tilt
python scripts/measure_gemeinde_bev_composition.py  # per-Gemeinde BEV:PHEV composition vs FZ 27.17
```

<details>
<summary><b>Parking cost zones</b>: files, settings and licences</summary>

**Parking cost zones (ADR-0139, ADR-0140 and ADR-0142).** Car parking is priced per stay from the parking zones and
their tariffs (version 2 adds the resident parking districts and distance-weighted off-street garage options, priced as an
expected cost); the garage options are ON with the calibrated decay lengths `parking_garage_decay_m` (every purpose but work and
education) and `parking_garage_decay_commute_m` (work and education) (calibrated on the plans of a server run, no
validation; 0 switches them off for their purposes; recalibrated with the price term (beta 0.310998) on 2026-10-14, see the
calibration record `parking_garage_decay_calibration_2026`) and the parking search time is off. Version 3 (ADR-0142) adds three
config keys, all set in `configs/base_bs.yml` and only read when the flag is on:
`parking_option_price_beta_u_per_eur` (utility per EUR, a finite number >= 0, default 0.310998, the magnitude of the car cost
coefficient of the mode choice; the weight of a parking option falls with its own price; a release value, not a free
parameter: the Java startup check refuses a tariff model whose value differs from the mode choice, so change it only together
with the mode parameter), `parking_cost_utility_factor` (dimensionless multiplier of the parking cost in the car utility, a
finite number in [0, 10], default 1.0 = the model; a sensitivity, never calibrated) and `parking_ev_exemption_enabled`
(boolean, default true; false writes no exemption flag and leaves electric cars paying where a zone states an exemption).
Decisions and rejected options: ADR-0140 and ADR-0142; mechanism: `docs/codebase/notes/parking-cost-zones.md`,
`parking-garage-options.md` and `parking-ev-exemption.md` in the same folder. The tariff table
(`braunschweig/parking/parking_tariffs_2026.csv`), the coverage register
(`braunschweig/parking/parking_coverage_register_2026.csv`) and the SrV 2023 free-parking shares
(`braunschweig/srv/srv2023_commute_parking_by_workplace_class.csv`) ship with the repository. Three geometry files do
**not**: the zone polygons (`braunschweig/parking/parking_zones_2026.geojson`), the resident parking districts of
Braunschweig, Goslar, Wolfsburg, Peine, Helmstedt and Wolfenbuettel (29 districts), a second layer next to the zones
(`braunschweig/parking/parking_resident_districts_2026.geojson`), and the garage dataset of the ZGB towns, garages and the
large surface lots of the eight towns (`braunschweig/parking/parking_garages_2026.geojson`, the distance-weighted
garage options of a stay), because their sources are not cleared for redistribution (data records
`parking_zones_2026`, `parking_resident_districts_2026`, `parking_garages_2026`; every source stays named there). They
are **available on request: open an issue in TUBS-IVS/eqasim-bs**; place them at the paths above (the folder is ignored
by git, like the other raw data) and verify them against the SHA-256 that each record states (the garage dataset gained the
column `max_stay_min` on 2026-10-14, spec v3 B: the loader refuses a copy from before that date with the command that
regenerates it, so request the current one; rebuilding the district file is a curation step and needs `pdfplumber` (0.11.9,
pinned in `environment.yml` as a curation-time dependency) to read the Peine list). Without them the tests that
read them skip and the pipeline stops with a message that names the file and this route. All six files are read by
`braunschweig.parking.zones_stage` because `parking_zones_enabled` is on. The preflight lists them as D5 to D8, D10 and
D11 (D5, D10 and D11 as `[RESTRICTED]` when absent), and `python scripts/validate_parking_zones.py --data-path eqasim-data/data` cross-checks the parking files. The
paid-parking share per 25 m cell of the majority rule over the parking supply
(`braunschweig/parking/parking_paid_share_2026.csv.gz`, preflight D9, optional: no stage reads it yet) ships as well;
re-deriving it needs the pinned Geofabrik extract `niedersachsen-260929.osm.pbf` in
`eqasim-data/data/braunschweig/parking/raw_osm/` and `python scripts/build_parking_zones_from_osm.py --supply-share`
(the pipeline's own OSM input D1 is not used for it). The parking lots of the model region
(`braunschweig/parking/parking_lots_osm_2026.csv`, preflight D20, ODbL 1.0) ship as well; `matsim.simulation.prepare`
spreads the car access of large work and university sites over them (ADR-0169), and
`python scripts/build_parking_lots_from_osm.py` re-derives them from the same extract. The garage dataset ships with its QA table
`braunschweig/parking/parking_garages_2026_qa.csv`, and `validate_parking_zones.py` cross-checks it with the tariff
table; the config keys `parking_garage_decay_m` and `parking_garage_decay_commute_m` (the decay lengths of the garage weights,
metres) equal the `decay_length_m` and the `decay_commute_length_m` of
`braunschweig/parking/parking_garage_decay_calibration_2026.csv` (committed; a test requires both equalities), which
`python scripts/parking/calibrate_garage_decay.py --plans <the plans of the reference scenario>` writes (0 = garage
options off); re-deriving the garage
dataset needs the owner's regional evidence package and its two supplement packages
(`Parkhaus_Ergaenzungen_2026-10-07.zip`, `Parkhaus_Nachrecherche_2026-10-07.zip`) in
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-07/` (not distributed), for the surface lots the
owner's research package `Grossparkplaetze_ZGB8_2026-10-12.zip` and the folder `wob_free_lots_evidence/` (its `MANIFEST.md`
and the archived evidence pages of the free Wolfsburg car parks) in
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-13/` (not distributed; `--large-lots-zip`,
`--lot-threshold` with the default 50 spaces and `--wob-free-evidence-dir`), for the free status of four Wolfsburg lots the
owner's package `Parkdaten_Restluecken_2026-10-14.zip` in
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-14/` (not distributed; read in place, `--wob-evidence-zip`;
the same folder holds `Parkdaten_Nachrecherche_2026-10-14.zip`, which the resident districts of Wolfsburg, Peine, Helmstedt and
Wolfenbuettel are rebuilt from, `resident_districts.py --research-package`, and from which the tariff corrections of
2026-10-14 were entered), for the Wolfsburg zones and the 15 area zones the owner's package `Wolfsburg_Parkdaten.zip` in
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-01/` (not distributed; `--municipal-dir`; the three
research packages have a data record each, `parking_package_nachrecherche_2026_10_14`,
`parking_package_restluecken_2026_10_14` and `parking_package_wolfsburg_parkdaten_2026_10_01`, with their SHA-256, and the
preflight lists them as the optional curation inputs D12 to D14, `[RESTRICTED]` when absent: no stage and no run needs
them; the earlier delivery folders `municipal_2026-10-01`, `-07`, `-08` and `-13` have one data record each,
`parking_packages_municipal_2026_10_01`, `..._10_07`, `..._10_08` and `..._10_13`, listed as D16 to D19), for the documented options of Bad Harzburg and Seesen (spec v3 B7) the pinned Geofabrik extract
`niedersachsen-260929.osm.pbf` in `eqasim-data/data/braunschweig/parking/raw_osm/` (`--osm-extract`, checked against its
SHA-256; the extract the paid-share cells are derived from) and the owner's transcription folder
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-15/` (not distributed; `--owner-transcriptions-dir`; data
record `parking_owner_transcriptions_2026_10_15`, preflight D15; the HarzVenture page and the brochure text of Bad Harzburg
come from the Restluecken package above), for the monthly products of the
Braunschweig garages the owner's package `Braunschweig_Monatstarife_2026-10-08.zip` and the evidence directory
`contipark_configurator_2026-10-08/` (two Contipark captures with their `SHA256SUMS`) in
`eqasim-data/data/braunschweig/parking/raw_sources/municipal_2026-10-08/` (not distributed; `--bs-monthly-zip` and
`--contipark-evidence-dir`), for the three Braunschweig Hauptbahnhof station car parks (zones, spec Amendment G1) the same package and the
Overpass response `osm_braunschweig_hbf_station_lots_geometry_2026-10-08.json` in that folder (OpenStreetMap, ODbL 1.0;
`scripts/curation/parking_zones_2026/station_lots.py`, run after the zone assembly), and `scripts/curation/parking_zones_2026/regional_garages.py` (command in the data record
`parking_garages_2026`). Work and education stays at a garage pay the lower of the metered price and its monthly product per working day (monthly / 21); a garage without a
published one gets the median of the published products of its own municipality (ASSUMPTION P13, column
`monthly_imputed_eur`), and the config key `parking_garage_monthly_imputation` (default true; false prices published
products only) switches that off. With the
flag on, the sibling `eqasim-java-bs` checkout (the tree `eqasim_source_path` points to) must contain the package
`org.eqasim.braunschweig.parking`, and the jar must be a v3 build (it contains the class
`org.eqasim.braunschweig.parking.ParkingOptionPriceBetaCheck`; the tariff model is schema 5, which an older jar refuses):
`matsim.simulation.run` fails fast when the jar lacks the package or that class or when the run writes no parking outcome
report. Zone polygon licences: the OSM-derived polygons are under the ODbL 1.0 (keep the
attribution "(c) OpenStreetMap contributors" and the share-alike terms when you redistribute them; this includes the
OSM campus grounds that the TU campus zones keep), Braunschweig 1a/1b and the BgA car parks, the detection zones of the
TU campus zones (the TU requires explicit consent to reuse its graphics, not obtained), the Goslar car parks, the
Braunlage car parks (the town's tourism coordinates, reuse terms not verified) and the Wolfsburg zones under their own
terms, see the data record `parking_zones_2026`; the resident districts are under
their own terms per source (a Braunschweig base map under dl-de/by-2-0, the Goslar service with an open reuse licence not
verified, the Wolfsburg, Peine, Helmstedt and Wolfenbuettel districts built from the cities' street lists and maps and
OpenStreetMap street geometry under the ODbL 1.0), see the data record `parking_resident_districts_2026`; the garage dataset holds facts of public operator and city
pages (licences not verified; six OpenStreetMap-derived garage positions and the lot positions inside OpenStreetMap parking
areas under the ODbL 1.0), see the data record
`parking_garages_2026`. The two SrV parking tables (the shares above and
`braunschweig/srv/srv2023_city_center_parking.csv`, whose garage share is the calibration target of the garage decay
length and whose paid share is a comparison quantity only; the paid-only garage share of the row `bs_zentrum` of the commute table, columns
`share_garage_large_lot_paid` and `share_street_paid`, is the calibration target of the commuter decay length) are regenerated with
`python scripts/extract_srv_commute_parking.py --raw <srv2023_raw dir>
--out-dir eqasim-data/data/braunschweig/srv --source-commit <sha>`, which needs the local SrV 2023 add-on person modules
(restricted, see above). Provenance, licences and limitations: data records `parking_zones_2026`,
`parking_tariffs_2026`, `parking_coverage_register_2026`, `parking_resident_districts_2026`, `parking_paid_share_2026`,
`parking_garages_2026`, `srv2023_commute_parking_by_workplace_class` and `srv2023_city_center_parking`; acquisition
notes: the data records named above and the Data Registry.

</details>

A short signpost to these owners (preprocessing scripts, VRB zone build) is
[`eqasim-data/DOWNLOAD_CHECKLIST_BS.md`](eqasim-data/DOWNLOAD_CHECKLIST_BS.md).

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
→ Data Registry + verifier + this README, decision → ADR, significant run →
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
