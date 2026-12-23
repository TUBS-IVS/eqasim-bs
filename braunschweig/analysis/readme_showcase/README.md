# README showcase

This package draws every picture of the repository [README](../../../README.md) from the output of one finished run. The
pictures are presentation graphics: they show what the model computed, they validate nothing.

## What is data and what is drawn

All people, households and cars are synthetic. No picture shows a real person.

### The city film

| In the picture | From data | Drawn for the eye |
|---|---|---|
| Buildings | Outlines from the cadastre (ALKIS), heights from the LoD2 building model | A building without a LoD2 height gets an assumed one. Roofs, walls and windows are generic. |
| Lit windows | The people inside each building, every ten minutes, in-commuters included | More people light more windows by a fixed rule (`city.people_light`). One window is not one person. |
| Lights in the streets | Simulated cars and trucks on their own routes; there are as many lights as vehicles driving in the picture | A light lives for 2.5 seconds and drives slower than the clock runs. At the speed of the clock a car would cross the picture within one frame. |
| Clock and counters | People in the visible buildings and vehicles driving in the picture | Rounded to ten. |

Buses, trams and trains are missing in the film, because the link events of the reference run contain none.

### The other pictures

| Picture | How to read it |
|---|---|
| Banner | A column is the number of people in one square kilometre, split by what they do. Its height is exact at the hour that `facts.json` names for the group; at other hours it follows the daily curve of the whole region. The dots on the main roads show direction and volume, not single vehicles. |
| Pulse of the day | Exact counts of residents, every five minutes. |
| Departures | Every curve has its own vertical scale. Compare the hours, not the heights. |
| Commuters | Only the largest flows between municipalities. The curved lines connect places, they are not routes. |
| Electric cars | One dot per square kilometre, at the homes of the owners. The bigger the dot, the more battery-electric cars. |
| Pipeline and origins | The production graph and the stage records in `docs/registry/`. |
| Terminal | Real run times. The run used its own copy of the overlay that the command names. |
| Overview cards | Illustrations without data. |

## Draw the pictures again

**When the production graph changed** (check `D8-readme-pictures` of `python -m braunschweig.documentation check` warns; no run
needed, a few seconds):

```bash
python -m braunschweig.analysis.readme_showcase registry
```

**When a newer run becomes the reference:**

1. Collect the tables on the machine that holds the run. The scripts in `extract/` only read; each writes one `.npz` file to
   standard output and explains its arguments in its docstring.

   ```bash
   cd braunschweig/analysis/readme_showcase/extract
   python -I - <matsim_output> <x> <y> <half width>                    < events.py    > events.npz
   python -I - <pipeline output> <file prefix> <VG250 zip>             < region.py    > region.npz
   python -I - <matsim_output> <building data> <x> <y> <half width>    < city.py      > city.npz
   python -I - <log of the first launch> [<log of the next launch>]    < durations.py > durations.npz
   ```

   The film is cut for the box `604000 5791500 3200` (EPSG:25832, metres).

2. Draw the figures and render the film:

   ```bash
   python -m braunschweig.analysis.readme_showcase run --manifest docs/runs/<run id>.yml --iterations <n> --tables <directory>
   python -m braunschweig.analysis.readme_showcase film --tables <directory> --frames <empty directory>
   ```

   The film needs a Pillow build that writes AVIF. The locked `eqasim` environment has none, so use a separate environment for
   this one command.

3. Update the sentences of the README. `tests/test_readme_showcase.py` lists every sentence that no longer matches
   `docs/assets/readme/facts.json`.

Render the film only for a new reference run or a visible improvement: every version stays in the git history.

## Files

| File | What it does |
|---|---|
| `__main__.py`, `build.py` | The command line; writes the pictures and `facts.json`. |
| `svgkit.py` | Text as outlines, colours, motion and the two layouts of every figure. |
| `hero.py`, `network.py` | The banner; joins the links of the road network to long strokes for the moving dots. |
| `day_figures.py` | Pulse of the day and departures. |
| `map_figures.py` | Commuters and electric cars. |
| `registry_figures.py` | Pipeline and origins. |
| `strips.py`, `cards.py` | Number strip and terminal; overview cards. |
| `extract/events.py`, `extract/region.py`, `extract/city.py`, `extract/durations.py` | Condense the run, one `.npz` file each. |
| `film/scene.py`, `film/light.py` | Draw the geometry once per camera; add the light of every frame. |
| `film/city.py`, `film/traffic.py` | Buildings with their people and windows; vehicles on their routes. |
| `film/compose.py`, `film/encode.py` | Put a frame together with clock and counters; write the animation and the still. |

## Rules for the figures

- **GitHub shows an SVG as a locked image.** Scripts, web fonts, linked files and embedded photos do not work there. Text is
  therefore stored as outlines (`svgkit.text`), and all motion is CSS.
- **Every figure has two layouts:** `<name>.svg` for a wide column and `<name>-phone.svg` for a phone. The README switches at
  600 px.
- **Every figure stands still on request.** With `prefers-reduced-motion` it shows one complete picture.
- **One meaning per colour**, in all figures and in the film: `HOME`, `WORK`, `EDUCATION`, `OUT` and `DRIVING` in `svgkit.py`.
- **Numbers come from code.** Each figure returns the numbers it shows, and `build.py` writes them to `facts.json`.

## Sources and licences

| Source | Licence | Used for |
|---|---|---|
| LGLN, ALKIS and LoD2 | [dl-de/zero-2-0](https://www.govdata.de/dl-de/zero-2-0) | buildings |
| [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) | ODbL 1.0 | roads |
| [BKG](https://www.bkg.bund.de) (2026), VG250-EW, borders simplified | [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0) | district borders |
| Barlow typeface, `fonts/` | SIL Open Font License 1.1 | text |
