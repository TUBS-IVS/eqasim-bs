# Figures of the README

This package draws all figures of the repository [README](../../../README.md) and of the page [How the model works](../../../docs/HOW_IT_WORKS.md).
They are based on the output of one finished simulation run and on the stage registry. The maps from the census to 2025 and the figures of the
household cars have run records of their own in `facts.json`, since the population and the cars can be drawn without a simulation. The figures present the output of the model and do not validate it.

## What is data and what is drawn

All persons, households and cars are synthetic. Thus, no figure shows a real person.

### Film of the city center

| Element | Based on data | Assumption for the drawing |
|---|---|---|
| Buildings | Outlines from the cadaster (ALKIS) and heights from the LoD2 building model | Buildings without a LoD2 height are assigned an assumed height. Roofs, walls and windows are generic. |
| Lit windows | Number of people who are inside each building during at least a part of a step of ten minutes, including in-commuters. A person who changes the building within a step counts in both. | The number of lit windows increases with the number of people according to a fixed rule (`city.people_light`). One window does not represent one person. |
| Lights on the roads | Simulated cars and trucks on their own routes. In every frame, the number of lights with at least half of their strength equals the number of vehicles driving in the picture. Lights behind a building are hidden. | A light starts at a randomly chosen vehicle that drives at this time, and follows it for up to 2.5 seconds, including the time in which it fades in and out. Therefore, a vehicle can occasionally have two lights. The lights move slower than the clock, since a car would otherwise cross the picture within one frame. |
| Clock and counters | People in the visible buildings, counted as for the lit windows, and vehicles driving in the picture, including those hidden by a building | Rounded to ten. |

Buses, trams and trains are not included in the film, because the link events of the reference run do not contain them.

### Other figures

| Figure | Reading aid |
|---|---|
| Banner | A column represents the number of residents in one square kilometer, differentiated by activity. Its height is exact at the hour that `facts.json` states for the activity. At all other hours, it follows the daily curve of the whole region. The dots on the main roads indicate direction and volume, but not single vehicles. |
| Size of the population | The trips are those of the residents on one weekday. The way beyond the border of the region is not simulated and thus not counted. |
| From the census to the population of 2025 | The maps show a section of 5 km x 5 km with the center and the east of Braunschweig in cells of 100 m, whereas the numbers refer to the whole region. A cell is consistent if its household sizes add up to its number of households, whereby a dash in the published file counts as zero. Cells without a published number of households are not counted. The harmonized cells and those of 2025 are brighter and the amber columns are higher if more residents live in the cell. The harmonized cells and those of 2025 refer to all residents, the amber columns to the synthetic residents of private households. The bright columns on the map of 2025 are the residents that a cell gains since the census, if it gains 15 or more. In the same cells of the upper map, the part above the synthetic residents of the census date has the same color. |
| Neural network in this figure | Every dot is a neuron, and the layers have the real size of the network: 57 inputs (26 of the building and 31 of its surroundings), 192 and 64 neurons and one answer, the residents of a building. cleancensus averages five networks that were trained from different starting values, and the figure shows the first one. The lines are its strongest connections by absolute weight: one to every neuron of the second layer, three to every neuron of the third layer and all to the answer. The place of a neuron within its layer has no meaning. The light in the network and between the maps, the houses, the households and the small bar charts of the official totals are illustrations without data. |
| Activities over the day | Number of residents in steps of five minutes. The areas add up to all residents away from home; activities outside the region are not differentiated. The outlines of the areas are slightly smoothed, whereas the counters and the maximum state exact numbers. |
| Departure times | Each curve is smoothed and scaled to its own maximum. Therefore, the times can be compared, but not the heights. Trips with other purposes and trips to destinations outside the region are not shown. |
| Commuters | Only the largest flows between municipalities are shown. The curved lines connect two places and do not follow a route. One moving dot represents 500 commuters, and flows below 250 commuters have no dot. The size of the white circles increases with the number of commuters who arrive. |
| Synthesis of the household cars | The eight combinations exist in the synthetic fleet, one per district. A bar shows the shares among the synthetic cars that agree with all values above it: segment and drive type among the cars of the district, model series, age and rated power among the cars of the whole region. Thus, the numbers are shares of the finished fleet and not the probabilities of the draw. Model series without a part of their own share the part "Other", and a part that is too narrow for its name has no label. The 100 lights on the horizon represent the drive types of all household cars, one light per percent. The houses, the shape of the cars, their engines and batteries, the drivers and the landmarks are illustrations without data. |
| From the registered cars to the share of battery-electric cars | The maps show a section of 50 km x 50 km, and Braunschweig, Wolfsburg and the example lie in it. The height of a block is proportional to the share of its area. One scale applies to the districts, the municipalities and the household cars, and half of it to the cells, whose shares are higher. The lower two maps and the upper one refer to battery-electric cars, the cells to all electric cars, including plug-in hybrids. A municipality without a published share has the one of its district (`facts.json` names them). Areas outside the region and areas without a municipality are dark in every map, the two cities whose homes have no factor of a cell only in the map of the cells. The factors of the cells of the example are weighted with the households of the published census, whereas the model weights them with its synthetic homes. The light between the maps is an illustration without data. |
| Battery-electric cars | The dots form a regular grid of 2 km and do not represent single cars. Their diameter increases with the share of battery-electric cars among the household cars of the municipality. Since small municipalities only have a few hundred cars, their share also contains the random variation of one draw. Areas without a municipality, such as the forests of the Harz, have no dots. |
| First run in six steps | The columns are the synthetic residents at the end of 2025 per square of 200 m in the section of the census maps, in steps of 75 residents and with at most nine steps (`CITY` in `first_run.py`). The packages are counted in the environment files and the inputs in the data registry, whereas the run times, persons and trips come from the records of the small example and of the reference run. The roads are drawn by eye. The tiles, the single persons, the layers of input data and the cards of the results are illustrations without data, and so is the missing file in the check. |
| Stages and their origin | Production graph and stage records in `docs/registry/`. |
| Run times | Measured run times of the reference run, which used its own copy of the overlay named in the command. |
| Cards of the model components | Illustrations without data. |

## Drawing the figures again

**After a change of the production graph or of the inputs** (the check `D8-readme-pictures` of `python -m braunschweig.documentation check` warns).
This takes a few seconds and does not require a simulation run:

```bash
python -m braunschweig.analysis.readme_showcase registry
```

**For a new reference run:**

1. The tables are collected on the machine that holds the run. The scripts in `extract/` only read the output of the run and, for
   the maps, census cells and the network. Each script writes one `.npz` file to the standard output and describes its arguments in
   its docstring.

   ```bash
   cd braunschweig/analysis/readme_showcase/extract
   python -I - <matsim_output> <x> <y> <half width>                    < events.py    > events.npz
   python -I - <pipeline output> <file prefix> <VG250 zip>             < region.py    > region.npz
   python -I - <matsim_output> <building data> <x> <y> <half width>    < city.py      > city.npz
   python -I - <log of the first launch> [<log of the next launch>]    < durations.py > durations.npz
   ```

   The film covers the box `604000 5791500 3200` (EPSG:25832, meters).

2. The figures are drawn and the film is rendered:

   ```bash
   python -m braunschweig.analysis.readme_showcase run --manifest docs/runs/<run id>.yml --iterations <n> --tables <directory>
   python -m braunschweig.analysis.readme_showcase film --tables <directory> --frames <empty directory>
   python -m braunschweig.analysis.readme_showcase registry     # the first run in six steps names the times of this run
   ```

   The film requires a Pillow build that writes AVIF, which the locked `eqasim` environment does not include. Therefore, this
   command needs a separate environment.

3. The maps from the census to 2025 and the figures of the household cars are drawn as described below.

4. The sentences of the README are updated. `tests/test_readme_showcase.py` lists all sentences that do not match
   `docs/assets/readme/facts.json` anymore.

**For a new population or a new census grid,** the maps are drawn from two runs that end at the home, one at the census date and one for
2025. The inputs of `census.py` are the census cells of the model and the published table of household sizes, those of `estimate.py` the export
of the annual estimate and the network, both from cleancensus:

```bash
cd braunschweig/analysis/readme_showcase/extract
python -I - <cells of cleancensus> <published household sizes>                 < census.py   > <directory>/census.npz
python -I - <run folder of the census date> <run folder of 2025>               < annual.py   > <directory>/annual.npz
python -I - <export>/clean/cells_100m.parquet <models/buildings_2022.npz>      < estimate.py > <directory>/estimate.npz
cd -
python -m braunschweig.analysis.readme_showcase population --manifest docs/runs/<run id of 2025>.yml --tables <directory>
```

**For a new draw of the household cars,** a simulation is not required. The car table is either `<file prefix>_vehicles.csv` of a
pipeline run or the table of a replay of the fleet model with the same columns. Tables of single cars remain on the local
machine, since `fleet.py` only writes counts. `places.py` writes the outlines of the municipalities and their households per cell
of the grid. It does not depend on a run. The shares of the registered cars are read from the committed tables of the model:

```bash
cd braunschweig/analysis/readme_showcase/extract
python -I - <car table> <VG250 zip>                   < fleet.py  > <directory>/fleet.npz
python -I - <VG250 zip> <published household sizes>   < places.py > <directory>/places.npz
cd -
python -m braunschweig.analysis.readme_showcase fleet --manifest docs/runs/<run id>.yml --tables <directory>
```

A replay writes the cars of each arm as a pickle file. The figures show the arm with the production settings, which the run
manifest names. Its file is converted beforehand. The size of `vehicles.csv` in `facts.json` refers to these columns:

```bash
python - <<'EOF'
import pandas as pd
columns = ["household_id", "type_id", "mode", "segment", "powertrain", "model", "age_band", "engine_power_kw",
           "kreis_ags5", "gemeinde"]
pd.read_pickle("vehicles.pkl")[columns].to_csv("vehicles.csv", sep=";", index=False)
EOF
```

Since every version of the film remains in the git history, it should only be rendered for a new reference run or a visible
improvement.

## Files

| File | Content |
|---|---|
| `__main__.py`, `build.py` | Command line; output of the figures and of `facts.json` |
| `svgkit.py` | Text as outlines, colors, motion and the two layouts of each figure |
| `hero.py`, `network.py` | Banner; links of the road network joined to long lines for the moving dots |
| `census_figure.py`, `neural_net.py` | From the census to the synthetic population of 2025; the neural network between two of its maps |
| `day_figures.py` | Activities over the day and departure times |
| `map_figures.py` | Commuters and battery-electric cars |
| `fleet_figure.py`, `fleet_drawings.py` | Synthesis of the household cars; drawings of the cars, their engines and batteries, and the landmarks |
| `share_figure.py`, `relief.py` | From the registered cars to the share of battery-electric cars; areas as blocks on an inclined map |
| `registry_figures.py`, `first_run.py` | Stages of a production run and their origin; the first run in six steps |
| `strips.py`, `cards.py` | Size of the population and run times; cards of the model components and of the repositories, which the README of cleancensus shows as well |
| `extract/events.py`, `extract/region.py`, `extract/city.py`, `extract/durations.py` | Tables of the simulation run, one `.npz` file each |
| `extract/census.py`, `extract/annual.py`, `extract/estimate.py` | Tables of the census cells before and after the harmonization, of the synthetic residents of both years, and of the estimate for 2025 with its network |
| `extract/fleet.py`, `extract/places.py` | Table with counts of the household cars; outlines of the municipalities with their households per cell of the grid |
| `film/scene.py`, `film/light.py` | Geometry per camera; light per frame |
| `film/city.py`, `film/traffic.py` | Buildings with their people and windows; vehicles on their routes |
| `film/compose.py`, `film/encode.py` | Frames with clock and counters; animation and still image |

## Rules for the figures

- **Static images:** GitHub displays an SVG without scripts, web fonts, linked files and embedded photos. Therefore, text is
  stored as outlines (`svgkit.text`), and all motion is based on CSS.
- **Two layouts:** Each figure exists as `<name>.svg` for a wide column and as `<name>-phone.svg` for a phone. The README
  switches at 600 px.
- **Reduced motion:** With `prefers-reduced-motion`, each figure shows one complete still image.
- **Colors:** Each color has the same meaning in all figures and in the film (`HOME`, `WORK`, `EDUCATION`, `OUT`,
  `OUTSIDE`, `DRIVING` and `CENSUS` in `svgkit.py`). In the figures of the household cars, the same colors denote the drive
  types instead (`DRIVE_TYPES` in `fleet_figure.py`). In the maps from the census to 2025, violet denotes the neural network and its estimate
  (`NETWORK`), as in the figures of cleancensus. In the first run, the colors of the layers denote the ways to obtain an input (`ROUTES` in
  `first_run.py`).
- **Labels:** Titles and labels are short noun phrases, units are given in brackets, and maps have a scale bar and a north
  arrow.
- **Numbers:** Each figure returns the numbers it shows, and `build.py` writes them to `facts.json`. Of the running counters,
  only the still image of the film is included.

## Sources and licenses

| Source | License | Used for |
|---|---|---|
| © GeoBasis-DE/LGLN 2026, data changed (ALKIS and LoD2) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | buildings |
| [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) | ODbL 1.0 | roads |
| [BKG](https://www.bkg.bund.de) (2026), VG250-EW, borders simplified | [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0) | borders of districts and municipalities |
| Statistische Ämter des Bundes und der Länder, [Zensus 2022](https://www.zensus2022.de), harmonized and estimated for 2025 with [cleancensus](https://github.com/TUBS-IVS/cleancensus) | [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0) | census cells, households per cell of 5 km |
| [Kraftfahrt-Bundesamt](https://www.kba.de), registered cars | [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0) | input of the synthetic household cars, shares per district, municipality and cell |
| Barlow typeface, `fonts/` | SIL Open Font License 1.1 | text |

The figures were revised according to the design guide [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky
(CC BY 4.0). No part of the guide is included in this repository.
