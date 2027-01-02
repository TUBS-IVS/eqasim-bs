<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/hero-phone.svg">
    <img src="docs/assets/readme/hero.svg" width="100%" alt="eqasim-bs, a MATSim model for the Braunschweig region. Animated view of the region: columns show how many residents are at home, at work, in education or at another activity during one weekday, and moving dots show the traffic on the main roads.">
  </picture>
</p>

<h3 align="center">A synthetic population of 1.1 million residents and their simulated weekday</h3>

<p align="center">
  <a href="#model"><kbd>&nbsp;What the model is&nbsp;</kbd></a>&nbsp;
  <a href="#how-it-works"><kbd>&nbsp;How it works&nbsp;</kbd></a>&nbsp;
  <a href="#results"><kbd>&nbsp;Results&nbsp;</kbd></a>&nbsp;
  <a href="#quick-start"><kbd>&nbsp;Run it&nbsp;</kbd></a>&nbsp;
  <a href="#repositories"><kbd>&nbsp;Repositories&nbsp;</kbd></a>&nbsp;
  <a href="#learn-more"><kbd>&nbsp;Learn more&nbsp;</kbd></a>&nbsp;
  <a href="#citation"><kbd>&nbsp;Cite&nbsp;</kbd></a>
</p>

<p align="center">
  <a href="https://github.com/TUBS-IVS/cleancensus"><img src="https://img.shields.io/badge/census%20grid-CleanCensus%202022-22ebff" alt="Census grid: CleanCensus 2022"></a>
  <a href="docs/USAGE.md#requirements"><img src="https://img.shields.io/badge/python-3.10-blue" alt="Required: Python 3.10"></a>
  <a href="docs/USAGE.md#requirements"><img src="https://img.shields.io/badge/java-25-blue" alt="Required: Java 25"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--2.0-blue" alt="License: GPL-2.0"></a>
</p>

eqasim-bs is an agent-based transport model of the Braunschweig region in Germany. Based on census, survey and registration data, it
generates a synthetic population of 1.1 million residents, in which every person has a household, a home and a plan for the day.
Subsequently, one weekday of this population is simulated with [MATSim](https://matsim.org).

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/numbers-phone.svg">
    <img src="docs/assets/readme/numbers.svg" width="100%" alt="The synthetic population comprises 1,129,483 residents, 558,166 households, 687,549 household cars and 3,505,068 trips on one weekday.">
  </picture>
</p>

> [!IMPORTANT]
> eqasim-bs is research software under active development and has not been released yet. The whole region can already be
> simulated. However, interfaces, configuration keys and parameters can still change, so that results are preliminary and
> should be stated together with the commit hash. The results shown on this page are **not validated**, and a calibrated modal
> split does not exist yet (see [Limits](#validation-status)).

<a id="model"></a>

## What the model is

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

Figure 1 shows the center of Braunschweig from 03:00 to 03:00 of the following day. The windows of a building light up according to the
number of people inside, and the lights on the roads represent the simulated cars and trucks on their routes. The
[documentation of the figures](braunschweig/analysis/readme_showcase/README.md#what-is-data-and-what-is-drawn) describes which parts are data.

<table>
  <tr><td><b>Region</b></td><td>Braunschweig, Salzgitter, Wolfsburg and the districts of Gifhorn, Goslar, Helmstedt, Peine and Wolfenbüttel</td></tr>
  <tr><td><b>Input</b></td><td>Census cells of 100 m, the travel survey MiD 2023, buildings, commuter flows, schools, registered cars, roads and timetables</td></tr>
  <tr><td><b>Output</b></td><td>Synthetic population with households, persons and daily plans, MATSim scenario, and evaluation with dashboards</td></tr>
  <tr><td><b>Date</b></td><td>Census of 15 May 2022 or 31 December 2025</td></tr>
  <tr><td><b>Sampling rate</b></td><td>1 – 100 % of the population</td></tr>
</table>

<a id="how-it-works"></a>

## How it works

The model is built in five steps, and each step is based on the results of the previous ones:

1. **Population.** For every census cell, households of a travel survey are selected that fit the residents of the cell.
2. **Places.** The households are assigned homes in residential buildings, and their members workplaces, schools and other destinations.
3. **Cars and daily plans.** The household cars follow the registered cars of the region, and the daily plans originate from the survey.
4. **External traffic.** Commuters, students and trucks from outside the region are added.
5. **Simulation.** MATSim repeats the weekday until the mode shares are stable.

<a id="census-and-population-synthesis"></a>

### Population from the census to the end of 2025

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/census-phone.svg">
    <img src="docs/assets/readme/census.svg" width="100%" alt="Four maps of Braunschweig above each other, connected by rising light. In the published census, 14 % of the cells of the region are consistent, after the preparation with cleancensus 100 %. Between the second and the third map, a neural network reads houses from two building maps and estimates the residents per building. The third map shows 1,133,421 residents at the end of 2025, with bright columns in new quarters such as Rautheim. On the upper map, columns show the 1,114,203 residents of the synthetic population, which PopulationSim generates from these cells and the households of a travel survey.">
  </picture>
  <br><b>Figure 2.</b> From the census to the synthetic population at the end of 2025.
  <br><sub>Section of 5 km x 5 km in Braunschweig, numbers for the whole region. Every dot of the network is a neuron, and the lines are its strongest connections.</sub>
</p>

Figure 2 presents the four states of the census cells from the bottom to the top:

1. **Census 2022.** The census provides the residents and households in cells of 100 m. For data protection, its numbers are slightly
   altered, and small numbers are left out. As a result, the household sizes do not add up to the published number of households in 86 %
   of the cells of the region.
2. **Harmonized census.** [cleancensus](https://github.com/TUBS-IVS/cleancensus#method) corrects the values, so that all tables of a cell
   agree.
3. **Estimate for 2025.** A [neural network](https://github.com/TUBS-IVS/cleancensus#annual-estimates) of cleancensus has learned from 31.7
   million buildings how many residents a building has. It reads two maps of the buildings from the beginning of 2023 and 2026, and their
   difference shows where people live in new homes. The number of residents of every municipality is official.
4. **Synthetic population.** [PopulationSim](https://github.com/TUBS-IVS/populationsim) selects households of the travel survey for each
   cell, so that household size, age, sex, tenure and type of building agree as closely as possible.

The bright columns are the 24 cells of the section that gain 15 or more residents until the end of 2025, in total 1,436. The population for
2025 passed the eight rules of its [control run](docs/runs/popsim-2025-home-100pct-2027-01-01.yml), which ends at the homes. However, its trips,
cars and traffic have not been run yet. Therefore, all other figures refer to the census date. The values of a single cell are estimates, and
the similarity of the maps is a result of the method and must not be interpreted as validation
([details](docs/HOW_IT_WORKS.md#census-and-population-synthesis)).

### Places, daily plans and external traffic

Each card refers to the documentation of the respective method.

<p align="center">
  <a href="docs/decisions/ADR-0002-three-population-synthesis-workflows-population-method.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-people-phone.svg"><img src="docs/assets/readme/card-people.svg" alt="Population: survey households fitted to census cells of 100 m."></picture></a>
  <a href="docs/decisions/ADR-0008-alkis-typed-capacity-aware-home-matching.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-homes-phone.svg"><img src="docs/assets/readme/card-homes.svg" alt="Home locations: addresses in mapped residential buildings."></picture></a>
  <a href="docs/features/gravity.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-work-phone.svg"><img src="docs/assets/readme/card-work.svg" alt="Workplaces: gravity model fitted to commuter flows."></picture></a>
  <a href="docs/features/education-gravity.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-learning-phone.svg"><img src="docs/assets/readme/card-learning.svg" alt="Education: day care centers, schools and universities."></picture></a>
  <a href="docs/features/secondary-distances.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-errands-phone.svg"><img src="docs/assets/readme/card-errands.svg" alt="Other activities: shopping and leisure based on surveyed trip distances."></picture></a>
  <a href="docs/decisions/ADR-0108-plans-start-and-end-at-home-with-an-observed-closure-dwell.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-day-phone.svg"><img src="docs/assets/readme/card-day.svg" alt="Daily plans: activity chains from the travel survey."></picture></a>
  <a href="docs/HOW_IT_WORKS.md#household-cars"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-cars-phone.svg"><img src="docs/assets/readme/card-cars.svg" alt="Household cars: brand, fuel, age and power from registration data."></picture></a>
  <a href="docs/decisions/ADR-0028-cordon-external-demand-model-targeted-crossing-agents-with.md"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-border-phone.svg"><img src="docs/assets/readme/card-border.svg" alt="External traffic: commuters, students and trucks from outside."></picture></a>
</p>

### Household cars as an example

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/household-cars-phone.svg">
    <img src="docs/assets/readme/household-cars.svg" width="100%" alt="Animation of eight household cars, one per district. For each car, five bars show one after the other its segment, drive type, model series, age and rated power, each with its share. Meanwhile, the car with its engine or battery takes shape on a road in front of a landmark of the district and finally drives off.">
  </picture>
  <br><b>Figure 3.</b> Synthesis of eight household cars, one per district. Each bar only refers to the cars that agree with the values above it.
</p>

Every car is synthesized in successive steps. First, its segment is drawn depending on the economic status of the household and the type of
area. Drive type, model series, age and rated power follow, and each of them depends on the previous values. Company cars are drawn
separately, since they are larger and more often battery-electric. Among all household cars, 3.3 % are battery-electric
([details](docs/HOW_IT_WORKS.md#household-cars)).

<a id="model-structure"></a>

### All steps as one chain

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/pipeline-phone.svg">
    <img src="docs/assets/readme/pipeline.svg" width="100%" alt="Dependency graph of a production run. Every dot is a stage and every line a dependency; light runs through the stages of the population, the locations, the external traffic, the daily plans, the simulation and the evaluation in the order of their computation.">
  </picture>
  <br><b>Figure 4.</b> Stages of a production run in the order of their computation.
</p>

The model is implemented as a graph of [synpp](https://github.com/eqasim-org/synpp) stages, from the raw data to the analysis of the results.
Each dot in Figure 4 represents a stage, and each line represents a dependency. If a stage changes, only the dependent stages are computed again.

<a id="results"></a>

## Results

The results refer to the [reference run](docs/runs/prod100_cold_20261205.yml) of all 1.13 million residents.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/activities-phone.svg">
    <img src="docs/assets/readme/activities.svg" width="100%" alt="Stacked areas over the simulated weekday with the residents at work, in education, at other activities, out of the region and traveling. The maximum of 673,163 residents away from home is reached at 11:15.">
  </picture>
  <br><b>Figure 5.</b> Residents away from home by activity over the simulated weekday.
</p>

The maximum in Figure 5 is reached at 11:15, when 673,163 residents, i.e. 60 % of the population, are away from home. The
[departure times](docs/HOW_IT_WORKS.md#daily-plans) differ by trip purpose, and the trips to work peak at 07:20.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/commuters-phone.svg">
    <img src="docs/assets/readme/commuters.svg" width="100%" alt="Map of the Braunschweig region with curved lines from the municipality of residence, in amber, to the municipality of work, in blue. The strongest flows connect Braunschweig, Wolfsburg and Salzgitter.">
  </picture>
  <br><b>Figure 6.</b> Commuting between the municipalities of the region. Each moving dot represents 500 commuters.
</p>

On the simulated weekday, 142,213 residents commute to a workplace in a different municipality of the region. The largest flow
leads from Braunschweig to Wolfsburg with 8,113 commuters. Figure 6 shows the 150 largest flows, which cover 73 % of these
commuters.

<a id="validation-status"></a>

### Limits

- **Modal split.** In the committed configurations, the eqasim key `mode_choice` is set to `false`. Instead, the production configuration
  assigns the modes of each agent once before iteration 0 ([ADR-0178](docs/decisions/ADR-0178-the-initial-mode-choice-runs-before-iteration-0-with-free-flow-travel-times.md)).
  Subsequently, the simulation replans with the discrete mode choice. However, a calibrated modal split does not exist yet. Therefore, the
  simulated mode shares are **not behaviorally validated**.
- **Convergence.** Stable mode shares, which are the termination criterion of eqasim, indicate stability and must not be interpreted as
  validation. The validation results of the individual runs are documented in their [run manifests](docs/generated/RUNS.md).
- **Residents.** The reference run also placed the residents of care homes, dormitories and other shared accommodation in private
  households. Today, the population contains the residents of private households only
  ([decision and limits](docs/decisions/ADR-0312-population-of-private-households-behind-a-switch.md)).
- **Year 2025.** The estimate describes areas of several cells better than single cells. Its [results and weak
  points](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md) are documented in cleancensus.

<a id="quick-start"></a>
<a id="data-setup"></a>
<a id="requirements"></a>
<a id="installation"></a>
<a id="running-the-model"></a>

## Run the model

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/first-run-phone.svg">
    <img src="docs/assets/readme/first-run.svg" width="100%" alt="Animated guide in six steps, with a terminal that types the command of each step. 1: the installation with 327 packages in fixed versions builds an empty plate. 2: the small example places the first persons on it, 11,448 in 34 min. 3: the input data slide below the plate in five layers: 20 open downloads, 1 application, 6 requests, 9 own builds and 81 data sets of the repository. 4: a check marks every layer as complete. 5: the model run lets the whole city grow, with 34 h for the simulation of all residents. 6: the results are a population, a MATSim scenario and dashboards.">
  </picture>
  <br><b>Figure 7.</b> First run of the model in six steps.
</p>

Figure 7 shows the way from an empty folder to the results. There are two goals: The small example (steps 1 and 2) generates a population from
public data only and shows that the installation works. The whole model (steps 3 to 6) additionally simulates the weekday and requires the travel
survey.

| | Small example | Whole model |
|---|---|---|
| **Result** | 1 % of the residents with their homes, destinations and trips | All residents with their cars and daily plans, simulated weekday and dashboards |
| **Input data** | 25 public files with 1.2 GB | 36 data sets, one of them on application and six on request (one of these only for 2025) |
| **Programs** | Python environment, `git`, `osmconvert` | Additionally JDK 25, Maven, `osmosis`, `uv`, SUMO 1.25.0 or newer and eqasim-java-bs |
| **Run time** | 34 min | 34 h for the simulation alone |

Both run times were measured on the run server with 64 cores and 94 GB of memory.

### 1. Installation

The model runs on Linux. On Windows, we recommend WSL2 with all folders inside the Linux file system. After the installation of
[Miniforge](https://conda-forge.org/download/), these commands reproduce the environment of the run server:

```bash
git clone https://github.com/TUBS-IVS/eqasim-java-bs.git      # simulates the weekday
git clone https://github.com/TUBS-IVS/eqasim-bs.git && cd eqasim-bs
conda create --name eqasim --file environments/server-linux-64.lock && conda activate eqasim
python -m pip install --no-deps -r environments/requirements-server-linux-64.txt
python scripts/run_tests.py --check                           # "errors": [] means that the environment is complete
```

The whole model additionally requires JDK 25, Maven, `osmosis`, `osmconvert` and `uv` on the PATH (details:
[Requirements](docs/USAGE.md#requirements)).
The roads are built with SUMO, whose files a run finds through a local overlay
([set-up](docs/codebase/notes/sumo-road-network.md#prepare-the-tools)).
PopulationSim has an environment of its own, which is installed once:

```bash
(cd environments/populationsim && uv sync --frozen)
```

### 2. Small example

The example generates 11,448 persons in 5,679 households with 36,203 trips. Its 25 input files come from 18 public sources. A script obtains ten of
these sources, whereas the tables of the other eight are saved by hand in the browser. The
[download guide](docs/generated/DOWNLOADS.md) names the page, the settings and the folder of each table, and it marks the steps that have not been tested yet.

```bash
# ten sources; without --dry-run, they are downloaded and prepared (the building heights alone have about 5,200 tiles)
python scripts/fetch_input_data.py --dry-run --prepare --only vg250_ew entd_2008 kba_fe4_licences osm_niedersachsen \
    alkis_buildings atkis_landuse lod2_heights regiostar verbindungen zensus2022_grid_open

python scripts/verify_braunschweig_inputs.py --config configs/fixtures/config_smoke_simple_ipf.yml     # which files are missing?
python scripts/run_synpp.py configs/fixtures/config_smoke_simple_ipf.yml                               # the run
```

The results are written to `eqasim-data/output_smoke_ipf`. The files `*_homes.gpkg` and `*_trips.gpkg` can be opened as a map in a GIS. The
[run record](docs/runs/fresh-clone-small-run-2026-12-23.yml) lists all input files and the expected numbers.

### 3. Input data of the whole model

Including the year 2025, the whole model reads 117 data sets. Of these, 81 are part of the repository, and the other 36 are obtained in four
ways:

| Way | Data sets | Procedure |
|---|---:|---|
| Download | 20 | Open data such as roads, timetables and registered cars, partly by script and partly by hand |
| Application | 1 | Travel survey MiD 2023, with a usage agreement of its own |
| Request | 6 | Two data sets on buildings, three on parking and the package for the end of 2025, via the [data request form](https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml) |
| Own build | 9 | Files that are computed with a script or another repository, e.g. the census cells with [cleancensus](https://github.com/TUBS-IVS/cleancensus#use-it) |

```bash
# all steps of the guide as a list; without --dry-run, the open files are downloaded
python scripts/fetch_input_data.py --pipeline popsim_mid --dry-run
```

### 4. Check of the input data

```bash
python scripts/verify_braunschweig_inputs.py --matsim --pipeline popsim_mid
```

The check lists every file with its status and its expected place. At the end, a checklist names the source of every file that the run still
needs, marked with `[ ]`. Entries with `[?]` below the line `--- optional ---` are not needed. Once nothing is missing for the run, the output
ends with `All required Braunschweig inputs are present.`

| Status | Meaning |
|---|---|
| `[OK]` | The file is at its place. |
| `[MISSING]` | The file is needed for the run and has to be obtained. |
| `[GENERATED]` | The file is missing. It is built with the script or the repository that the checklist names. |
| `[RESTRICTED]` | The file is missing and not openly available. For the files that the run needs, step 3 names the way. |
| `[OPTIONAL]`, `[NOT NEEDED]` | The run does not depend on the file. |

### 5. Model run

The settings consist of a [base file](configs/base_bs.yml) with all parameters and an overlay with the sampling rate, the folders and the number of
iterations. The overlays for 1 %, 25 % and 100 % of the residents and the one for 2025 end with iteration 0, i.e. they compute the whole chain
once without repeating the simulated weekday. Therefore, an overlay of its own is used for a simulation:

```bash
cp configs/overlays/test_1pct.yml my_run.yml
```

The following lines are changed or added in `my_run.yml`, whereas all others remain:

```yaml
working_directory: eqasim-data/cache_my_run               # finished stages, from which an interrupted run continues
config:
  sampling_rate: 0.01                                     # share of the residents, 1.0 = all
  output_path: eqasim-data/output_my_run
  analysis_working_directory: eqasim-data/cache_my_run    # the same folder as working_directory
  matsim_last_iteration: 150                              # upper limit, the run ends earlier if the mode shares are stable
  sumo_type_files: [...]                                  # two files of the SUMO installation
  sumo_matsim_classpath: [...]                            # five JAR files that build the roads
```

The set-up note shows [both lists with their paths](docs/codebase/notes/sumo-road-network.md#select-the-builder). They belong into this one
overlay, because a run takes only one.

```bash
python scripts/run_synpp.py configs/base_bs.yml my_run.yml
```

We recommend 1 % of the residents for the first run, since it covers the chain from the raw data to the dashboards. For the end of 2025, the overlay
[bs_2025.yml](configs/overlays/bs_2025.yml) is copied instead and gets the same lines. It reads the
[package of five tables](docs/population/DATA_LAYOUT.md#optional-annual-estimates) that is requested in step 3.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/terminal-phone.svg">
    <img src="docs/assets/readme/terminal.svg" width="100%" alt="Command of a complete model run and the longest stages with their run times, from the preparation of the survey data to the analysis of the results.">
  </picture>
  <br><b>Figure 8.</b> Longest stages of a run with all residents.
</p>

Figure 8 shows where the time is spent. The run times refer to the [reference run](docs/runs/prod100_cold_20261205.yml), which used its own
overlay as described above. The simulation with 58 iterations took 34 h 06 min. If a run is interrupted, the same command continues with the
first unfinished stage, and only the simulation itself starts again with iteration 0.

For all residents on a machine with 94 GB of memory, we recommend a limit, which is set before the start with `export EQASIM_MEM_BUDGET=72G`.
In the first attempt without it, Java was allowed to use 80 GiB, and the operating system stopped the simulation because the memory was used
up. With the limit, the run reduced the share of Java to 68 GiB and finished.

### 6. Results

| Place in `eqasim-data/output_my_run` | Content |
|---|---|
| `*_households.csv`, `*_persons.csv`, `*_activities.csv`, `*_trips.csv` | Synthetic population with its daily plans |
| `*_homes.gpkg`, `*_activities.gpkg`, `*_trips.gpkg` | The same places and trips for a GIS |
| `matsim_output/` | Simulated weekday with its network, plans and events |
| `simwrapper/` | Dashboards, which are opened at [simwrapper.app](https://simwrapper.app) with "View local files" |

<details>
<summary><b>Frequent obstacles</b></summary>

- **The run stops before the first stage and names a Java version.** The JDK 25 has to be the first one on the PATH, and `JAVA_HOME` has to point
  to it, since Maven prefers this variable.
- **The run asks for `uv sync --frozen`.** The environment of PopulationSim is missing or older than its lock file. The command of step 1
  installs it again.
- **The run stops before the first stage and names `netconvert`, `sumo_type_files` or `sumo_matsim_classpath`.** SUMO is missing, older than
  1.25.0, or its files are not in the overlay of step 5.
- **More stages than expected are computed again.** `python scripts/explain_stale_stages.py configs/base_bs.yml my_run.yml --working-directory
  eqasim-data/cache_my_run` names the reason for every stage and computes nothing.
- **Other programs share the machine.** The variables `EQASIM_CPU_BUDGET` and `EQASIM_MEM_BUDGET`, e.g. `60G`, limit the cores and the memory of
  the run.
- **A file is present, but marked as missing.** The check shows the expected path behind the arrow. Names and folders have to agree exactly.

</details>

All settings, the cache and the outputs are described on the page [Install and run the model](docs/USAGE.md).

<a id="repositories"></a>
<a id="repository-ecosystem"></a>

## Repositories

Four repositories of TUBS-IVS build on each other, from the census cell to the simulated weekday:

<p align="center">
  <a href="https://github.com/TUBS-IVS/cleancensus"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-repo-cleancensus-phone.svg"><img src="docs/assets/readme/card-repo-cleancensus.svg" alt="cleancensus: census cells that agree, and where people live in 2025."></picture></a>
  <a href="https://github.com/TUBS-IVS/populationsim"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-repo-populationsim-phone.svg"><img src="docs/assets/readme/card-repo-populationsim.svg" alt="PopulationSim: survey households that fit the residents of a cell."></picture></a>
  <a href="https://github.com/TUBS-IVS/eqasim-bs"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-repo-eqasim-bs-phone.svg"><img src="docs/assets/readme/card-repo-eqasim-bs.svg" alt="eqasim-bs: homes, workplaces, cars and plans of all residents."></picture></a>
  <a href="https://github.com/TUBS-IVS/eqasim-java-bs"><picture><source media="(max-width: 600px)" srcset="docs/assets/readme/card-repo-eqasim-java-bs-phone.svg"><img src="docs/assets/readme/card-repo-eqasim-java-bs.svg" alt="eqasim-java-bs: weekday of the region, simulated with MATSim."></picture></a>
</p>

The README of cleancensus describes the [method](https://github.com/TUBS-IVS/cleancensus#method), the
[checks](https://github.com/TUBS-IVS/cleancensus#result) and the [neural network](https://github.com/TUBS-IVS/cleancensus#annual-estimates) behind
the census cells. The fork of PopulationSim rounds to whole households with a controlled procedure
([differences](docs/codebase/notes/populationsim-fork.md)), and eqasim-java-bs is built by the pipeline of this repository.

eqasim-bs is a regional fork of the [eqasim](https://github.com/eqasim-org) pipeline and is based on
[`eqasim-org/eqasim-bavaria`](https://github.com/eqasim-org/eqasim-bavaria). Its structure and its scenario builder were adopted, whereas the
data loaders were replaced and further components were added ([origin of every stage](docs/HOW_IT_WORKS.md#relation-to-eqasim)).

<a id="learn-more"></a>
<a id="documentation"></a>

## Learn more

| Page | Content |
|---|---|
| [How the model works](docs/HOW_IT_WORKS.md) | Population, daily plans, household cars and stages in detail, with further figures |
| [Install and run the model](docs/USAGE.md) | Requirements, installation, data, all settings, cache and outputs |
| [Download guide](docs/generated/DOWNLOADS.md) | Source of every input file and the way to obtain it |
| [Model overview](docs/MODEL_OVERVIEW.md) · [Methods](docs/features/) | Scientific approach in ten minutes, and the method of each component |
| [Status](docs/generated/STATUS.md) · [Features](docs/generated/FEATURES.md) · [Pipeline](docs/generated/PIPELINE.md) · [Stages](docs/generated/STAGES.md) · [Data](docs/generated/DATA.md) | Active features with their evidence, all stages and all data sets, generated from the records |
| [Runs](docs/generated/RUNS.md) · [Decisions](docs/generated/DECISIONS.md) | What was run and compared, and why the model is built this way |
| [Figures](braunschweig/analysis/readme_showcase/README.md) | How the figures are drawn and which parts are data |
| [Notes for contributors](docs/codebase/) · [Rules of the documentation](docs/DOCUMENTATION_GOVERNANCE.md) | Architecture, conventions and tests, and where each fact is maintained |

<a id="contributing"></a>

## Contributing

[`CONTRIBUTING.md`](CONTRIBUTING.md) describes the workflow from the idea to the merged change. Open work, questions and errors are tracked as
[GitHub issues](https://github.com/TUBS-IVS/eqasim-bs/issues). Pull requests always target `TUBS-IVS/eqasim-bs:main` and never the upstream
`eqasim-org/eqasim-bavaria`.

<a id="citation"></a>

## Citation and license

If this code or the synthetic population is used, both the methodology of eqasim and this regional fork should be cited (see
[`CITATION.cff`](CITATION.cff)). The census grid has its [own reference](https://github.com/TUBS-IVS/cleancensus#citation).

```
Hörl, S. and Balac, M. (2021). Synthetic population and travel demand
for Paris and Île-de-France based on open and publicly available data.
Transportation Research Part C: Emerging Technologies, 130, 103291.
https://doi.org/10.1016/j.trc.2021.103291

eqasim-bs (2026). Synthetic population for the Großraum Braunschweig
region. https://github.com/TUBS-IVS/eqasim-bs
```

The code is licensed under the GPL-2.0, as in [`LICENSE`](LICENSE) (inherited from upstream eqasim). For generated synthetic population data, the
individual input licenses in the [Data Registry](docs/generated/DATA.md) apply. The most restrictive one requires non-commercial use of any
output that depends on it. The MiD 2023 B1 and SrV 2023 microdata are restricted scientific-use files and must never be redistributed.

### Data sources of the figures

All figures on this page were drawn with [code from this repository](braunschweig/analysis/readme_showcase/README.md). Their sources are the run
records [`prod100_cold_20261205`](docs/runs/prod100_cold_20261205.yml), for the maps from the census to 2025
[`popsim-2025-home-100pct-2027-01-01`](docs/runs/popsim-2025-home-100pct-2027-01-01.yml) and for the household cars
[`fleet-district-shares-residents-2026-12-30`](docs/runs/fleet-district-shares-residents-2026-12-30.yml), the
[stage registry](docs/generated/STAGES.md), the published census, the network of cleancensus and the registered cars. Except for the running
counters, the numbers shown are listed in [`facts.json`](docs/assets/readme/facts.json).

Buildings: © GeoBasis-DE/LGLN 2026, data changed (ALKIS, LoD2), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Roads:
[© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Borders of districts and municipalities:
© [BKG](https://www.bkg.bund.de) (2026) [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), simplified,
[data sources](https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg_nuts.pdf). Census:
© Statistische Ämter des Bundes und der Länder, [Zensus 2022](https://www.zensus2022.de),
[dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), harmonized and estimated for 2025 with cleancensus. Registered cars:
[Kraftfahrt-Bundesamt](https://www.kba.de), [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0), own calculations.
