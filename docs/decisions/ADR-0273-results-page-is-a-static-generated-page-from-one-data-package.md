# ADR-0273 · 2026-12-18 · The results page is a static generated page from one data package

- **Status:** active
- **Issue:** #842. **Feature record:** `results_page`. **Code:** `braunschweig/analysis/atlas/`
  (layout and rules: `docs/codebase/notes/results-page.md`).
- **Who decided what:** Felix decided the surface, the style and the content (2026-12-18, chat: one HTML page
  with click navigation like SimWrapper tabs, outward pages in the style "Feld und Papier" in German and English,
  one or two compact modeller pages in German, interaction visible on the picture, animations that carry meaning,
  no source line on outward pages but a status stamp on every page, no unverified reference number, the renderer
  video in the overview slot). The implementing session (Claude) set the data package contract, the token and text
  checks, the class-break rule and the comparison roles listed below; each names how to reverse it.

## Context

- After a run there was no view of its results that can be shown outside the team; the modellers' view was spread
  over the Chart.js dashboard, two SimWrapper layers (several tables empty, #772, #773) and markdown summaries.
- Project task MOB-29 promises maps, time courses and comparison tables of the indicators.
- The indicator stage (ADR-0221) writes every catalogue value to one long table in its stage directory; the run
  archive holds the per-link volumes, the convergence tables and the analysis suite's validation outputs; the BASt
  comparison has a committed run manifest with its artifacts.

## Decision

- **D1. One static page, generated.** `python -m braunschweig.analysis.atlas build` writes a folder with
  `index.html`, one classic script, one style sheet, the fonts, `data/package.js` (`window.ATLAS = {...}`), one CSV
  per page and `PROVENANCE.txt`. It opens by double-click: no server, no fetch, no ES modules, no network (Chromium
  blocks fetch and modules on `file://`). Rejected: SimWrapper outward (tool look, limited typography and captions;
  it stays the modellers' quick view), the PT-analysis web app (login-only, H3 zones only, a moving target of
  another session), a React or MapLibre app of our own (a second application to maintain), Kepler.gl or deck.gl
  (network tiles, WebGL look). Reverse: the data package is plain JSON; another renderer can draw it.
- **D2. Python makes every number decision; the page computes nothing.** Class breaks, rounding, the "other" sum
  of modes and its bound, exclusions and their counts, the circle scale of the day page and the archive identity
  check are made in Python; every shown value is rounded once there, to the precision the page shows, so one
  quantity shows the same number on every page (the scatter alone places its dots one decimal finer, its labels
  use the once-rounded values). The per-page CSVs hold the shown, rounded values, and `data/summary.csv` the single
  numbers that are no row of a page table (D14); full precision stays in the
  indicator stage tables they come from. The script selects, draws and formats. Every value is a catalogue
  value of the indicator stage, a run output of the archive (per-link volumes with scaling and time window stated;
  the convergence tables; the analysis suite's outputs) or a validation artifact with a run manifest (BASt). The
  builder fails instead of showing a wrong or missing number: unknown mode qualifier, modes outside the shown five
  above `other_mode_bound_pp` (1 pp), a settlement type without a value, a missing plan metric or EMD row, a district
  outside the study area, a link without a volume, a departure outside the drawn hours, a road-class sum that differs
  from TS01, an archive the indicator stage did not read, a relation whose municipalities differ from the stored n, a
  missing text key or unenumerated text prefix. What is left out is counted on the page, per indicator:
  municipalities without a value (no residents, low sample, no row), links below the first class, stations without a
  count, road classes summed into "other", header-only tables apart from missing folders. The municipality and
  link counts are logged too (`[atlas] ...` lines of the build), not only drawn.
  **Tested** (`tests/test_atlas.py`, synthetic run of `tests/atlas_fixture.py` plus one end-to-end `build()`): class
  breaks and the histogram (integer bins, bins never straddling a break), the "other" bound and the uncounted-zone
  rule, the archive identity check, one display rounding across pages and in the scatter labels, the per-indicator
  no-value hatch and its log line, the region
  trip scaling and transit sum, the day profile, circle scale and hour window, the network classes, counts and TS01
  sum check, the relation n check, the travel and car values, the comparison roles, deviations and district check,
  the count page and health board, the text-key and prefix checks, the overwrite and poster guards, the token gates
  and the page policy (no fetch, no modules, no literals). Not tested: the drawing itself, checked by eye and a
  scripted click-through in a browser of the build recorded in run manifest
  `results-page-prod100-cold-20261205-2026-12-18` (that manifest names the builder commit of the checked build).
- **D3. Fixed round class breaks with a histogram legend** (outside review of the pattern sheet, applied by
  owner decision): breaks per indicator in `views.yml`, at most five classes (the field ramp has five steps); a value
  is classed after rounding to its display precision, so label and colour agree. Rejected: quantiles (the
  pattern-sheet prototype), which change with every run and hide the distribution. Reverse: edit `views.yml`.
- **D4. Design tokens in one file, checked by computation.** `design/tokens.json` in the format of PT-analysis
  (`$comment`, `$rationale`, groups); the builder refuses tokens that fail WCAG text contrast on paper, the
  lightness step of the field ramp, or the CVD separation of adjacent mode colours (dataviz method: OKLab x 100,
  Machado 2009). The CSS custom properties and font faces are generated from it; a test forbids colour and font
  literals in the hand-written CSS and script. Mode colours: car driver #8E2C22, car passenger #C46A35, public
  transport #2E5DA8, bicycle #4E8A3E, walk #8A5FA8 (fixed on every page).
- **D5. One strings file, German and English; modeller pages German only.** A key the page uses (literal in the
  script, `key` field of the package, or an enumerated prefix) without its texts stops the build; no fallback to the
  other language.
- **D6. Comparison roles from the outputs themselves, conservative where unclear.** Each modeller chart is
  labelled "nur Modell", "Kalibrierziel", "teils unabhängig" or "unabhängige Validierung". MiD P13 is registered as both calibration
  target and validation reference and the 15-minute departure comparison mixes a calibrated first departure with
  holdout departures: both are labelled "Kalibrierziel". So is the SrV plan-structure comparison: no stage reads
  its table, but the synthesis' day-absence draw targets SrV absence rates, which shape the mobility rate, trips
  per person and participation it reports (found by the branch review). Employment against MiD P9 is
  "teils unabhängig": the synthesis steers employment per district to a blended MiD P9 x SrV target
  (`braunschweig/popsim` district attribute control), and the population validation records it so. No OK/FAIL mark from uncommitted thresholds (the
  population validation's "grade" and the dashboard's 0.08 are not shown); the BASt rule (SQV >= 0.85) is shown
  because its run manifest pre-registered it.
- **D7. MB18 enters through the catalogue.** The day page needs departures per hour by mode; it became catalogue
  indicator MB18 of the indicator stage (residents, home zone, hours after 24:00 kept) and was computed on the
  archive in run `indicators-mb18-prod100-cold-20261205-2026-12-18`, not in the page builder.
- **D8. The video is an optional input, not a repository file.** `--video` with `--video-manifest` (required) and
  `--video-poster`; copied to `media/`, outside the size budget of the page (15 MB for page and data). The render of
  2026-12-18 is recorded in run `renderer-morning-prod100-cold-20261205-2026-12-18`.

- **D9 (added 2026-12-18, v2). Structure v2: nine outward pages, three modeller pages, one question each.** Owner
  request of 2026-12-18 (chat): put in what the data-needs study, the dashboard and SimWrapper hold, at least at the
  quality of v1, with a consistent structure. Outward (German and English): Region (+ TS05 access and frequent
  nodes), Unterwegs (+ MB07, MB09, MB13/MB14 per mode, MB16 EU SU.1), Wer wie unterwegs ist (new: study-area group
  cells of MB01/MB03/MB05/MB17 for every group dimension of the long table), Pkw im Alltag (+ MB11, MB12), Ein Tag,
  Netz (+ TS03 with its single road type, catalogue G04), Siedlung und Verkehr (+ maps of US02, US03, US05, US08,
  US10), Klima und Luft (new), Über das Modell (new). Modeller (German): Lauf (run card, synthesis metadata, runtime
  per iteration, convergence with mean trip distance, termination indicator per mode against its threshold as
  stability, definitions ledger), Vergleiche (new: every comparison grouped by question, each with its role; the
  v1 comparisons moved here), Netz und Daten (BASt as v1, cordon gates, health board extended). All 17 catalogue
  indicators computed in v1 but not shown are on the page where their question is; outward values stay catalogue
  values (ADR-0221). The same components and checks as v1 apply (D2 to D6). Decided by the implementing session
  without the owner: the split of the modeller pages into three (reverse: merge Vergleiche back into Lauf); one
  rerun of `braunschweig.analysis.run_mid_validation` with the simulated trips as a new analysis output with its
  own run manifest (D12); V08 (mode share by distance band against SrV) and V10 (trip length by purpose against
  MiD W12) deferred because they need new comparison code (reverse: add them as analysis outputs with manifests).
- **D10 (added 2026-12-18). Climate page from two stages, the emission block optional and pending without it.**
  The residents' fleet (CI11 to CI13) comes from the compute stage and is always shown; the emissions (CI01, CI03,
  CI04, CI05, CI06, CI14, CI15) come from a stage directory of `braunschweig.indicators.climate` (`--climate-dir`,
  with `--climate-manifest` and the emission chain's `emissions_summary_report.json` as `--emissions-report`, both
  required with it). Without it the block says pending and shows no emission number. The emission input stays a
  command-line input so a corrected per-link file can be plugged in. The builder checks that the climate stage
  divided by the residents of the same compute stage and names the computation method from the summary report;
  the page states the known false cold starts at the cordon (a correction is being built by the emissions lane),
  the coverage of each value (whole network and day against territory up to 24:00) and that the values are compared
  to nothing. Air pollutants shown: the CI05 components of the catalogue (NOx, PM2.5, PM10) as HBEFA columns
  (`views.yml climate.expected_air`); a component the climate stage did not report is named as "not yet reported".
  On prod100_cold_20261205 the climate stage refuses NOx because 8 links carry tiny negative values (HBEFA
  cold-start excess, ADR-0209 B7); the emissions lane changes that guard on its branch, and NOx follows once that
  change is on main. Decided without the owner: which air pollutants (the catalogue's CI05 list; reverse: edit
  `expected_air` and the climate stage's `indicators_air_pollutants`). The fleet is labelled as computed: CI11 is
  the share of car drivers WITH an assigned fleet vehicle (`indicators/traffic.fleet_ratios`: denominator
  `car_drivers_fleet_vehicle`; drivers of `default_car` are CI12), and the headline without emissions is the size
  of the residents' fleet (sum of the CI13 rows), not CI11 (end review 2026-12-18). The cold-start cut-off at 2 km
  is ADR-0209 B5. **Done since 2026-12-21** (PR 850 on main; climate run
  `climate-stopandgo-cordon-nox-prod100-cold-20261205-2026-12-21`): the climate stage bounds tiny negative link values
  (`indicators_max_negative_link_share`) instead of refusing the column, so NOx is reported, and it reads the emission
  files with the false cold starts at the cordon subtracted, so the page shows the corrected note instead of the
  warning. Both follow the input: an emission output without the correction keeps the warning, and a component the
  climate stage does not hold is named as not reported.
- **D11 (added 2026-12-18). The definitions ledger says how each definition is known.** One word, several numbers,
  each with what it counts and a mark: "recomputed by the build" (the build stops when the statement no longer
  holds) or "read in the code on 2026-12-18". Checks made by hand for one run (the termination indicator recounted from
  the events, the PopulationCutter and StuckAgentAnalysis bytecode of the run jar) are listed per run in `views.yml
  ledger_evidence` with the run manifest that records them, and the page names them only when the build is of that
  run (prod100_cold_20261205: run manifest results-page-prod100-cold-20261205-2026-12-18); for any other run the
  ledger says only what the build checks (second review round, 2026-12-18). Person counts of the ledger are those
  of the files (sample); the outward note scales them to the full population. Recomputed: residents (persons without a subpopulation in `output_persons`, as `stuck_summary.json`
  counts them, against the indicator stage's residents with `isOutside` false as well); stuck agents (the
  stuckAndAbort events against the MATSim application's "Stuck Agents" row, which counts distinct links: checked in
  the StuckAgentAnalysis bytecode of the run jar); car shares (MB03, modestats, the SimWrapper export recomputed as
  modestats without "outside", the eqasim termination indicator = departures including access and egress legs by
  routing mode over all agents, checked in `ModeShareTracker` and by counting the departures of the events, and the
  MiD rerun); of the car shares only the SimWrapper row is recomputed, MB03, modestats and the MiD rerun are read in
  the code, the termination indicator in the code and recounted from the events. Two of these are defects and are
  shown as such: the indicator stage reads `isOutside` as "lives outside" (`indicators/groups.resident_mask`), but
  eqasim's PopulationCutter sets it for every person whose plan holds an `outside` activity (read in the bytecode of
  `org/eqasim/core/scenario/cutter/population/PopulationCutter$Worker.class` in the run's jar
  `braunschweig_100pct_allfeat_popsim_run.jar`: the activity type is compared with "outside", then `isOutside` is
  put), so the residents with a trip across the area border (86,117 of 1,129,483 on prod100_cold_20261205) are left
  out of US01, US03, US05, US07 to US10, US12, MB01 to MB18 (MB16, the EU indicator SU.1, included: `eu_umi.su1_rows`
  reads the residents' person frame), CI11 to CI13 and the per-resident CI03 and CI05 (all of
  them use the resident set of `indicators/compute`; checked in the code). Every outward page that shows such a
  quantity carries a note, the about page and the run page the full list, until the indicator stage is corrected.
  **Corrected 2026-12-23** (ADR-0221, "Decisions of 2026-12-23"): the stage counts these residents, the ledger holds one
  resident number and the build stops when stage, `output_persons` and `stuck_summary.json` differ. The pages with
  distances or times per resident now name the remaining limit: they end at the area border. The
  MATSim "Stuck Agents" label is an upstream defect (StuckAgentAnalysis writes `allStuckLinks.keySet().size()`).
- **D12 (added 2026-12-18). Comparison roles of v2** (D6 rules, the more conservative role when unclear): SrV work
  participation by district "Kalibrierziel" (a synthesis stage, the in-commuters, reads the table); SrV commute
  distance and education distance "Kalibrierziel" (SrV distances are the calibration target, ADR-0102; the
  classification shown is the analysis' own pre-registered rule, parameters from its provenance); MiD T43
  "Kalibrierziel"; VerBindungen "Kalibrierziel" (the role its own file header states); students against SrV
  "Kalibrierziel" (Data Registry `srv2023_student_reference`); integerizer and population fit "Kalibrierziel" as a
  block (rows keep the role the validation writes); mode by distance class "nur Modell"; the commute main mode
  against MiD P12_1 "unabhängige Validierung" (no stage reads P12_1, only the analysis; the caption names that a trip
  is compared with a person's usual mode). VerBindungen takes its role from the `reference_role` row of its summary
  (an unknown value stops the build). The cordon block shows the entries of the in-commuter agents per ROAD gate only
  (`gates.csv`, kind `road_gate`, one point per gate, scaled by 1 / sample size): the file groups agents by entry point
  and keeps the first agent's gate per point (`cordon/validation.gate_flows`), so entries at rail stations, at real
  origins outside and rows without a gate id cannot be put on a gate and are counted apart, by kind. The BA gravity
  expectation per gate (`gate_volumes.csv`) distributes all in-commuters and is therefore not set against the road-
  gate entries (honest reduction after two review rounds on the cordon). The agents per origin are set against the
  BA target at full scale, labelled "Kalibrierziel" because the agents are generated from it; when the file carries
  `workplace_visitors` (reporting days on), `n` is the registered stock and is labelled so, with the day's visitors
  beside it (prod100_cold_20261205 has no such column: n are the agents). The about page counts the comparisons per role from the data of the
  modeller pages; model-only figures are listed beside them, not counted, and the cordon counts only with origins.
- **D13 (added 2026-12-18). Tested in v2** (`tests/test_atlas.py`, the fixture extended): the ledger's three
  recomputations and their refusals, runtime, termination labels and the synthesis metadata, the per-mode figures
  with the fixed teleported speeds and the count of other main modes, MB16 order and refusal of an unknown class, the
  group cells with rounding, a low-sample cell and the refusal of an unlisted group value, TS05/TS03 and the urban-form
  maps, the climate page pending and computed (rounding, coverage, method, the residents check, the not-reported
  pollutants), every comparison with its role and values and the district check, the MiD rerun and its refusal for
  another archive or a run without simulated trips, the about page's registry rows and role counts, the cordon and
  the extended health board, and one end-to-end build with every optional input (text check of those branches).
- **D14 (added 2026-12-25, after the outside reviews). What the builder takes on trust, and what stands on a page.**
  Set by the implementing session (Claude).
  *One run.* The archive has to lie in the run folder `run.json` was written for (`run_dir`); the MiD rerun has to have
  read the archive's own `matsim_output`; the run manifests of the indicator stage, the climate stage, the rerun and the
  video have to record the sha256 of the files given beside them; the climate manifest has to name the indicator
  run (an equal number of residents ties nothing: two runs of one population have it too) and the video manifest the run
  shown. So a manifest is written
  before the page is built. Reverse: drop the calls of `inputs.check_manifest_digests`, `check_manifest_names`
  and `check_run_folder` in `build`. The count manifest stays tied by its verdict file for this run.
  *Every shown number is in a CSV* (D2, completed): the page tables hold the municipality rows a click can show and the
  shown labels, never dot positions; `data/summary.csv` holds every other number of a page (headlines, class and
  exclusion counts, captions, run card, ledger, cordon, health board) and, as `page` = `settings`, the settings that texts
  of several pages name (the proximity radius, the number of residents in the note under the figures). Left out: the
  histogram bins (a tally of the municipality rows).
  *Statements about one run or manifest* are bound to it in `views.yml`: `known_defects` (run), `video_texts` (render
  run; another video gets a neutral caption), `count_comparisons` (count manifest: station table, year, rule, method; the
  build checks the rule against the verdicts, and an unlisted count manifest stops the build).
  *Incomplete tables stop the build:* the MB18 hour grid has to be complete up to the last hour the stage report states,
  the convergence tables have to name the same iterations and are joined by iteration, and every counted station needs
  its SQV and verdict.
  *Files:* PROVENANCE.txt lists the digest of every archive table and committed count file the pages read; `--overwrite`
  builds beside the old page and swaps the two when the new one is complete.
  **Tested** in `tests/test_atlas.py`; the script by `tests/atlas_browser_check.py` (Chrome or Edge, run by hand after a
  change to the script or the style, one scenario per defect found).

## Consequences

- A run needs an indicator stage directory written by a compute stage that has MB18 and `link_zones.csv.gz`
  (this branch on); older stage directories are refused with that message.
- The RegioStaR type of a municipality on the page is the one the indicator stage assigned (from its
  `link_zones.csv.gz`), so page and long table cannot disagree.
- Every page carries the status stamp (run not accepted as the status quo) in the panel and on the field picture.
- Publication figures from the same data and tokens, the flows page (O7) and a print layout are follow-ups. The
  climate page (O8) with NOx and the corrected cold starts at the cordon (D10) and the commute mode against MiD P12_1
  are built (D9, D12); still open: V08, V10, CI02/CI07/CI08/CI16, PT boardings (#773), seed
  spread (#831), hourly link volumes, an overall modal-split reference.
- The indicator stage's resident definition (D11) is a defect of the post-simulation evaluation: fixing it changes
  every per-resident indicator and needs a new indicator run and page build.
