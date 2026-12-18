# ADR-0271 · 2026-12-18 · The results page is a static generated page from one data package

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
  use the once-rounded values). The per-page CSVs hold the shown, rounded values; full precision stays in the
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

## Consequences

- A run needs an indicator stage directory written by a compute stage that has MB18 and `link_zones.csv.gz`
  (this branch on); older stage directories are refused with that message.
- The RegioStaR type of a municipality on the page is the one the indicator stage assigned (from its
  `link_zones.csv.gz`), so page and long table cannot disagree.
- Every page carries the status stamp (run not accepted as the status quo) in the panel and on the field picture.
- Publication figures from the same data and tokens, the flows page (O7), the climate page (O8) and a print layout
  are follow-ups; the run of `run_mid_validation` with `--sim-cache` (commute mode vs MiD P12_1) is a named gap on
  the modeller page.
