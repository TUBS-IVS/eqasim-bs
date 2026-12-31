# Results page (`braunschweig/analysis/atlas/`): package layout and maintainer rules

Builds one static page of a finished run: nine outward pages (German and English) and three modeller pages
(German), from one data package. Decision and rejected options: ADR-0273 (structure v2: D9 to D13). Feature record:
`results_page`.

## Layout

| Module / file | Role |
|---|---|
| `__main__.py` | CLI `python -m braunschweig.analysis.atlas build ...` (all inputs explicit, never discovered) |
| `build.py` | orchestration, output folder, `PROVENANCE.txt`, size budget, text-key check |
| `inputs.py` | readers of the stage directory and run manifests; archive identity and catalogue digest checks |
| `geometry.py` | projection EPSG:25832 -> viewBox, SVG path strings, basemap (land use, motorways), link segments |
| `classes.py` | fixed class breaks, display-precision classing, histogram legend |
| `outward.py` | data of the pages region, travel, groups, car, day, network, form; `indicator_series` (map, settlement types, whole area of one series) |
| `climate.py` | data of the page climate: fleet (compute stage) and emissions (optional climate stage, else pending) |
| `about.py` | data of the page about: Data Registry sources, comparisons counted by role, provenance |
| `pro.py` | data of the pages run (run card, synthesis metadata, runtime, convergence, termination, definitions ledger) and counts (BASt, cordon, health board) |
| `compare.py` | data of the page compare: every survey comparison, grouped by question, with its role |
| `views.py`, `views.yml` | every display setting (class breaks, decimals, volume classes, road groups, bounds) and its validation |
| `tokens.py`, `design/tokens.json` | colours, fonts, durations; computed contrast and CVD gates; CSS custom properties |
| `text.py`, `text/strings.yml` | every page text, German and English (pro keys German only); completeness check |
| `web/` | `index.html`, `atlas.js` (classic script), `atlas.css` (no literals), `fonts/` (woff2 + OFL texts) |

## Inputs (prod100_cold_20261205)

`--indicators-dir` a stage directory of `braunschweig.indicators.compute` with MB18 and `link_zones.csv.gz`;
`--archive-dir` the run's `output_path` (`matsim_output/`, `analysis/`); `--run-record` the run folder's `run.json`;
`--vg250`, `--landuse` (Data Registry `vg250_ew`, `atkis_landuse`); `--indicator-manifest`, `--count-manifest` (ids in
`docs/runs`); optional `--video` with `--video-manifest` and `--video-poster`; optional `--climate-dir` (stage dir of
`braunschweig.indicators.climate` on this run's emissions) with `--climate-manifest` and `--emissions-report` (the
emission chain's `emissions_summary_report.json`); optional `--mid-rerun-dir` (the `--analysis-out` of
`run_mid_validation` run with `--sim-cache`) with `--mid-rerun-manifest`. The station table of the count page is
the committed `eqasim-data/data/braunschweig/counts/bast_dz_2024_study_area.csv`; the about page reads the Data
Registry records listed in `views.yml about.data_sources`. The builder also reads `output_persons.csv.gz` (columns
person, subpopulation, isOutside) for the definitions ledger.

Inputs of different runs are refused (ADR-0273 D14). So before a build: write the run manifest of every input
(indicator stage, climate stage, MiD rerun, video) with the sha256 of its result files (`indicators_long.csv.gz` and
`indicators_report.json`; `climate_indicators_long.csv`, `climate_indicators_report.json` and the emission summary
report; `report.json`; video and poster), and name the indicator run in the climate manifest and the run shown in the
video manifest, by their whole ids. For a new count manifest add its entry to `views.yml count_comparisons`.

## Rules

- **The page computes nothing.** A new number is a builder change (tested), a new quantity is a catalogue entry
  first (ADR-0221), a comparison needs a committed reference and a run manifest.
- **No literal in the page.** Colours, fonts and durations come from `design/tokens.json`; texts from
  `text/strings.yml`. `tests/test_atlas.py` fails on a colour or font literal in `atlas.js`/`atlas.css`, on fetch,
  modules or network URLs, and on a script text key without its texts.
- **Text keys in the script are single-quoted literals** (`'travel.lead'`); a key built at run time uses a prefix
  literal ending in `.` or `_` (`'mode.' + m`), and the builder must enumerate that prefix (`build._check_texts`),
  else the build fails.
- **Every exclusion is counted on the page, per indicator**: municipalities without a value of the indicator on
  show (no residents, low sample, no row; only those are hatched), links below the first volume class, stations
  without a count, road classes summed into "other", header-only tables apart from missing folders. A settlement
  type without a value, a link without a volume or a departure outside the drawn hours stops the build.
- **Round once, in Python, to what is shown**; the script only formats, so one quantity shows one number everywhere.
- **Roles of comparisons** come from the output or the Data Registry ("nur Modell", "Kalibrierziel", "teils
  unabhängig", "unabhängige Validierung"); when unclear, the more conservative one.
- **Status stamp** on every page and on the field picture while no run is accepted as the status quo; outward
  pages name no reference value.
- **View controls change how, never what.** Every map zooms and pans (mouse wheel at the pointer, drag, buttons
  +/−/reset; `attachZoom` in `atlas.js`), kept per page across re-renders; line widths and labels are divided by
  the zoom factor (CSS `--k`) so they keep their screen size, and the scale bar picks the longest of `SCALE_KM`
  that fits. The network page has a line-width slider (factor on the `views.yml` class widths, CSS `--lw`) and a
  tick that colours the volume classes with the field ramp (off at first: the two lowest ramp steps are faint as thin
  lines). In the one-column layout the mouse wheel scrolls the page and the buttons zoom. None of these moves a link to another class or adds a
  number: a continuous per-link width would need per-link volumes in the package (a builder change).
- **Animation only for a change of state** (class colours cross-fade, bars grow, first view builds basemap, data,
  labels in order, the day profile draws along the clock); `prefers-reduced-motion` shows end states at once.
- **The definitions ledger marks how each definition is known.** A row names what a number counts and whether the
  builder recomputes it (`pro.residents_ledger`, `stuck_ledger`, the SimWrapper row of `car_share_ledger`: the build
  stops when it no longer holds) or it was read in the code on a stated date ("checked" field). A new row needs one of
  the two, never an unmarked claim. Hand checks of one run (bytecode, event recounts) go into `views.yml
  ledger_evidence` with their run manifest and are shown only for that run. A row whose source file is missing
  carries no "checked" mark (nothing was checked).
- **Outward counts are at full-population scale.** Every person, trip or entry count an outward page shows is the
  sampled count times 1 / sample size (`scale` in `build`); a modeller page names the scale of each count it shows.
- **Every shown value is in a CSV, equal to the screen.** The table a page builder returns holds the values the page
  can show, municipality rows included; numbers that are no row of it (headlines, counts in captions, run card, ledger,
  cordon, health board) go to `data/summary.csv` by themselves (`build.summary_rows`), unless their entry is listed there
  as part of the page table. `data/compare.csv` is a long table (`comparison, role, key, field, value`):
  one row per value of the comparisons page, table rows by their identity, summaries with an empty key.
- **A statement about one run or one manifest is bound to it in `views.yml`** (`known_defects`, `video_texts`,
  `count_comparisons`, `ledger_evidence`), never written into a text that every build shows.
- **Distances and times that end at the area border are named under every such figure** (`crossBorderNote` in the
  script, the number of residents concerned in the package settings; ADR-0221). A stage with another resident
  definition stops the build (`pro.residents_ledger`).
- **Optional inputs never fill in silently.** Without a climate stage the emission block says pending; without the
  MiD rerun the commute-mode comparison is a named gap; a CI05 component the climate stage did not report is named as
  not reported. Keep the emission input a command-line input. The border warning
  (false cold starts at the cordon) turns into a "corrected" note only when `--emissions-report` carries the
  emissions lane's `cordon_cold_start_correction` block, i.e. the climate stage read the corrected emission files.
- Tests: `tests/test_atlas.py` on the synthetic run of `tests/atlas_fixture.py` (page data, fail-fast checks, one
  end-to-end build, page policy); what is tested is listed in ADR-0273 D2, D13 and D14. The build on a real archive runs
  on the server and is recorded in a run manifest.
- After a change to `web/atlas.js` or `web/atlas.css`: `python -m tests.atlas_browser_check` uses the page of the
  synthetic run in Chrome or Edge (keys, clicks, language, unusual data) and exits with 1 when a scenario fails. A new
  defect of the script gets a scenario there, because the test environment has no browser.
