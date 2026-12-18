# Results page (`braunschweig/analysis/atlas/`): package layout and maintainer rules

Builds one static page of a finished run: six outward pages (German and English) and two modeller pages
(German), from one data package. Decision and rejected options: ADR-0271. Feature record: `results_page`.

## Layout

| Module / file | Role |
|---|---|
| `__main__.py` | CLI `python -m braunschweig.analysis.atlas build ...` (all inputs explicit, never discovered) |
| `build.py` | orchestration, output folder, `PROVENANCE.txt`, size budget, text-key check |
| `inputs.py` | readers of the stage directory and run manifests; archive identity and catalogue digest checks |
| `geometry.py` | projection EPSG:25832 -> viewBox, SVG path strings, basemap (land use, motorways), link segments |
| `classes.py` | fixed class breaks, display-precision classing, histogram legend |
| `outward.py` | data of the pages region, travel, car, day, network, form |
| `pro.py` | data of the pages run (run card, convergence, comparisons, definitions ledger) and counts (BASt, health board, population fit) |
| `views.py`, `views.yml` | every display setting (class breaks, decimals, volume classes, road groups, bounds) and its validation |
| `tokens.py`, `design/tokens.json` | colours, fonts, durations; computed contrast and CVD gates; CSS custom properties |
| `text.py`, `text/strings.yml` | every page text, German and English (pro keys German only); completeness check |
| `web/` | `index.html`, `atlas.js` (classic script), `atlas.css` (no literals), `fonts/` (woff2 + OFL texts) |

## Inputs (prod100_cold_20261205)

`--indicators-dir` a stage directory of `braunschweig.indicators.compute` with MB18 and `link_zones.csv.gz`;
`--archive-dir` the run's `output_path` (`matsim_output/`, `analysis/`); `--run-record` the run folder's `run.json`;
`--vg250`, `--landuse` (Data Registry `vg250_ew`, `atkis_landuse`); `--indicator-manifest`, `--count-manifest` (ids in
`docs/runs`); optional `--video` with `--video-manifest` and `--video-poster`. The station table of the count page is
the committed `eqasim-data/data/braunschweig/counts/bast_dz_2024_study_area.csv`.

## Rules

- **The page computes nothing.** A new number is a builder change (tested), a new quantity is a catalogue entry
  first (ADR-0221), a comparison needs a committed reference and a run manifest.
- **No literal in the page.** Colours, fonts and durations come from `design/tokens.json`; texts from
  `text/strings.yml`. `tests/test_atlas.py` fails on a colour or font literal in `atlas.js`/`atlas.css`, on fetch,
  modules or network URLs, and on a script text key without its texts.
- **Text keys in the script are single-quoted literals** (`'travel.lead'`); a key built at run time uses a prefix
  literal ending in `.` or `_` (`'mode.' + m`), and the builder must enumerate that prefix (`build._check_texts`),
  else the build fails.
- **Every exclusion is counted on the page**: municipalities without value (no residents or `low_sample`), links
  below the first volume class, stations without a count, road classes summed into "other"; a departure outside the drawn hours stops the build.
- **Roles of comparisons** come from the output or the Data Registry; when unclear, label "Kalibrierziel".
- **Status stamp** on every page and on the field picture while no run is accepted as the status quo; outward
  pages name no reference value.
- **Animation only for a change of state** (class colours cross-fade, bars grow, first view builds basemap, data,
  labels in order, the day profile draws along the clock); `prefers-reduced-motion` shows end states at once.
- Tests: `tests/test_atlas.py` (number decisions, fail-fast checks, page policy). The end-to-end build runs on the
  server against the archive and is recorded in a run manifest.
