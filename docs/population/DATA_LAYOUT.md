# Population-generation data layout (three workflows)

Canonical, documented layout for the data consumed by the three population
workflows selected via `population.method`
(`simple_ipf_open` / `popsim_open` / `popsim_mid`). This file is **tracked**; the
data files it describes are **not** (they live under the gitignored
`eqasim-data/` tree). It mirrors the discipline of
the [download guide](../generated/DOWNLOADS.md).

## Optional annual estimates

For the model on 31 December 2025 select `bs_2025.yml` explicitly. The scale
overlays `test_1pct.yml`, `test_25pct.yml` and `test_100pct.yml` keep the
census date and read CleanCensus 2022 (ADR-0308). The 2025 configuration covers all
113 municipalities.
Its [regional input](../runs/bs-2025-cleancensus-2022.yml) starts from CleanCensus 2022.
The [control run](../runs/popsim-2025-home-100pct-2027-01-01.yml) covers the population up to the home (ADR-0314). Trips, cars and traffic
of 2025 have not been run with this bundle. Results of earlier bundles do not apply to it.

1. Request the [five prepared files](../registry/data/bs_2025_private_households.yml)
   via the [data request form](https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml).
   Name bundle `9b502313fc9a`. Distribution depends on source permissions.
2. Install the two grids and the `kreis_controls/` subdirectory unchanged under
   `eqasim-data/data/annual/bs-2025-9b502313fc9a/`. The [release record](../../configs/releases/bs-2025.json)
   checks exact bytes. Rewriting with another Parquet writer can change the bytes
   even when values agree. The writer used pandas 1.5.3 and pyarrow 16.1.0.
3. Check inputs and run the 2025 configuration from the repository root.
   The final command validates a completed annual run with its own output paths. Its report
   compares with all residents at the census date, so deviations hold the change of year and population too.

```bash
python scripts/verify_braunschweig_inputs.py --config configs/base_bs.yml configs/overlays/bs_2025.yml --versions
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/bs_2025.yml
python -m scripts.run_bs_validation --rate 100 --layout 2025
```

The launcher checks the bundle, the student correction and model settings
before cache reuse. It records the release and source digest. Shared reads
and writes are off for this configuration (ADR-0305). A different year or
release needs new paths and validation. The [input review](../runs/bs-2025-cleancensus-2022.yml)
records the census extracts and preparation code. Preparation uses
private residents as rate denominators and separates ages 60–67 from 68+
before projecting employment. The regional package uses `--employment-sources DIR` with
`acht_kreise_2022-06-30.csv` and `13111-06-02-4_2025-06-30.csv`. The two files supply June
counts of employees subject to social insurance at their place of residence. For each of eight counties,
two sexes and seven age groups the importer divides the 2025 count by the count expected under
the 2022 rate. This calculation uses all residents. The 65+ component holds its rate fixed and
includes ages through the open age group at 100. Combined bands weight each component by expected
employment. The resulting 60+ factor acts on the whole group.

The importer applies these factors to the projection for private households before subtracting
the student adjustment. Using this trend for all employment is an assumption. With no source
directory the preparation command reproduces the constant-rate comparison. The launcher rejects
that comparison as an annual package. It checks both the factor digest and the employment table.

The general trial procedure below depends on
the checked-out importer. An older importer cannot regenerate this bundle.

### Preparing a separate trial

For a separate annual MiD experiment, start with a census-date overlay and use
the **regional** export from [CleanCensus](https://github.com/TUBS-IVS/cleancensus/blob/main/docs/regional-estimates.md).
Pass the directory containing its manifest, both grids, household controls, control keys
and minor targets. The import needs the same eight county codes as the selected run.
Use the project environment and run the preparation command on the machine that will run
the scenario. The prepared input paths in the generated configuration are absolute.

```bash
python -m braunschweig.data.census.estimation --year 2025 --source /data/estimates/2025/region --reference /data/census/region_100m.parquet --overlay configs/overlays/test_25pct.yml --output eqasim-data/annual/trial
python scripts/run_synpp.py eqasim-data/annual/trial/run.yml
```

The first command verifies the source checksums and prepares a **new** directory.
The second runs the selected scenario and requires the normal MiD and model inputs.
Use a census-date overlay without preparation to keep the original inputs.
The prepared configuration disables shared stage reuse and export. Use a fresh directory
for every new input or overlay. Keep the report and the original manifest together.

### Population and housing

The annual household model uses only residents of private households, as the runs at the census
date do ([ADR-0312](../decisions/ADR-0312-population-of-private-households-behind-a-switch.md)).
With `braunschweig.population.popsim.private_households_only` off, a census-date run assigns
all census residents to households. For example, the regional 2025 estimate places about
1,114,411 of 1,133,421 residents in the private grid. The other 19,010 remain in the
balance. A comparison with the default combines year, population definition and grid
version if the census-date run is from before ADR-0312; since then the definition is the same
([what still differs](../codebase/notes/comparing-the-census-date-with-2025.md)).
To isolate time effects, use the same grid version and household definition
in both runs. The source remains a national draft with modelled geography and
external preprocessing. Only the exact regional bundle has a separate eqasim
receipt. Preparing a new trial cannot grant it this clearance.
Missing status fields mean that release has not been demonstrated.

- `private_100m.parquet` supplies annual private ages by sex and weighted households.
  Pass the harmonized census baseline of the annual export as `--reference`. The loader
  matches IDs against `has_reference_2022` and restores historical home signals, including
  the raw dwelling count needed at 100% sampling with home residuals enabled. New sites
  retain missing historical values. The ownership and income controls require a valid
  `RegioStaR7` code even there.
- The configured census grid can differ from this baseline. In the first 2025 pilot,
  43,597 IDs matched among 43,598 production cells. The sum of absolute differences
  in two-person households between the production grid of that time (v8) and the v9 baseline was
  about 19,149 across shared cells. The importer recomputes these comparisons by ID
  for each input pair under `population_basis`.
- Dwellings by building type retain their census values. In the study these total
  about 609,938, whereas the annual stock in `dwellings` is 617,926. Building counts,
  floor areas, occupancy and rent signals restored from the reference are historical.

### County controls

Preparation reads both original grids, all three county tables and the age references
from the selected base and overlay. It writes separate `kreis_controls/` tables. For
each group it divides the 2022 count by the eligible residents of private households in the
complete configured 100 m census grid, then multiplies by the corresponding annual private
population. A census cell missing from the annual file still contributes to the denominator.
[ADR-0307](../decisions/ADR-0307-annual-county-targets-use-rates-of-private-households.md)
holds the reasons, the assumptions and the checks that stop preparation. The configured census
grid needs the column `Pers_ausserhalb_HH_100m-Gitter`, the export the ages of all residents
next to the private ages.

Missing groups, invalid rates, jointly impossible classes and negative targets after the
student adjustment also stop preparation. Inspect in `report.json`:

- `county_rates`: populations, rates and counts. `residents_2022` counts all residents,
  `private_residents_2022` is the denominator of `rate_2022`.
- `population_basis.outside_private_households_2022`: the counties whose denominator uses the
  fallback of ADR-0307 (`fallback_counties`) and the estimates below zero.
- `population_basis.counts_limited_to_residents`: census counts that were lowered.

The controls differ in geography and age ranges:

- Employment uses cell county, sex and the seven published age classes. The county totals
  by sex are split using `zensus2022_employed_by_age_kreis.csv`. Every county requires
  a complete distribution for both sexes. The rows of `county_rates` hold the five age bands
  of the grid with their classes under `published_classes` (ages of the class 15-19:
  ADR-0307). The existing student correction follows projection once, for 16-39 only.
  The prepared age shares use the gross counts and the validation total uses the net grid.
- Education uses the population-dominant county of each 1 km square, resolved separately
  for each grid by the same crosswalk as the batch controls. Zensus 2000S-2038 pools both
  sexes. The high and other completed school degrees share one population limit per
  ten-year band from 20 to 69. The balance of the 15+ counts uses ages 15-19 and 70+
  together. The original proportions within other completed degrees split that group
  across the remaining school categories. The three vocational education classes
  (none, vocational, tertiary) are checked together and projected over ages 15 and up.
  School and vocational qualifications can refer to the same person.

### Households with minors

Each control contributes its size-compatible households with minors once to
`families_1km.parquet`. The split uses the **configured 2022** family table, matched
to annual square IDs. Among families with minors, lone parents provide the one-adult
weight and couples the multi-adult weight. Families and households are different units.
Only these relative weights carry over. Household sizes and private minors bound
the split per square kilometer, not per cell (decision and assumption: ADR-0307, the area: ADR-0314). Both classes sum to the
annual household target, which the reader distributes over cells using annual household weights. Joint checks of pooled cells do not
establish integer feasibility in each cell.

Preparation then holds the targets against each other (`check_consistency`). It stops when the household sizes do not add up to the
households or the ages to the residents, when the households of a cell need more residents or adults than live there, when a square has
more families than minors, or when the share of lone parents among families with minors moves too far from the census (limit:
`LONE_PARENT_SHIFT`, ADR-0314). `consistency` in `report.json` holds the measures.

Squares with no reference or zero families with minors use the regional composition
over matched squares. The report distinguishes absent squares, regional splits,
regional proportions within a class and bounded squares. The warning uses the existing
5% threshold on the share of affected households with minors. Automatic validation
reads the prepared grids and county tables. It measures agreement with model targets,
not independent predictive accuracy.

## Data-protection policy (unchanged, restated)

`eqasim-data/*` is gitignored; only small **derived MiD aggregate tables**
(`mid/mid2023_*.csv`) and the project's own calibration outputs are whitelisted.
**Raw MiD 2023 microdata and the large Zensus cell parquets are NEVER committed.**
The `popsim_open` workflow must run without any raw-MiD path; only `popsim_mid`
reads raw MiD, and only when explicitly selected.

## Canonical locations

All paths are relative to `eqasim-data/data/braunschweig/`. The PopulationSim
workflows get a dedicated `popsim/` home so the data tree stays übersichtlich:

```
eqasim-data/data/braunschweig/
  popsim/                         <-- all NEW PopulationSim-workflow inputs (local-only)
    cells/                        <-- preprocessed Zensus 2022 INSPIRE grid (open data, but large)
      cleancensus_2022_1km.parquet
      cleancensus_2022_100m.parquet   <-- complete: control columns + _agg age bands + RegioStaR
    mid2023_raw/                  <-- RESTRICTED MiD 2023 scientific-use microdata (popsim_mid only)
      MiD2023_Haushalte.csv
      MiD2023_Personen.csv
      MiD2023_Wege.csv
      (other MiD2023_*.csv as needed)
    buildings/                    <-- building stock tagged with 100 m cell + has_home (handoff)
      buildings_with_households_zgb.gpkg
    seed_open/                    <-- open seed for popsim_open (e.g. ENTD-derived); see below
  mid/                            <-- EXISTING committed derived MiD aggregates (unchanged)
    mid2023_*.csv
```

`popsim_open` reuses the existing open **ENTD 2008** donor already in the repo
(`eqasim-data/data/entd_2008/…`, checklist A3) as its PopulationSim seed +
activity source; `popsim/seed_open/` holds only any derived/adapted seed artefacts
built from it (documented + reproducible, never restricted).

## Naming convention

- Clean `snake_case`, source + content + scope encoded in the name; no ad-hoc
  suffix chains.
- Keep **original MiD filenames** (`MiD2023_Haushalte.csv` …) for traceability to
  the BMDV scientific-use package — the cleanliness comes from the dedicated,
  clearly-named restricted `mid2023_raw/` directory, not from renaming MiD files.
- One rename mapping table (below) records every imported file's original name.

## Rename mapping (original → canonical)

| Original (cleancensus output) | Canonical (eqasim-bs) | Notes |
|---|---|---|
| `zensus2022_grid_1km_de_v12_midctrl_dn.parquet` | `popsim/cells/cleancensus_2022_1km.parquet` | current 1 km file (ADR-0308); CleanCensus commit, profile and checksum: data record [`zensus2022_grid_cells`](../registry/data/zensus2022_grid_cells.yml) |
| `zensus2022_grid_100m_de_v12_midctrl_dn.parquet` | `popsim/cells/cleancensus_2022_100m.parquet` | current 100 m file (ADR-0308), from the same build. It carries the owner correction itself, so `tenure_owner_limited_to_dwellings` must be off |
| `zensus2022_grid_{1km,100m}_de_v8_midctrl_dn.parquet` | `popsim/cells/zensus2022_grid_{1km,100m}_de_v8_denoised.parquet` | *(superseded by ADR-0308)* previous files (ADR-0298), kept under their old names; owner limit off as well |
| `zensus2022_grid_{1km,100m}_de_v6_midctrl_dn.parquet` | `popsim/cells/zensus2022_grid_{1km,100m}_de_v6_denoised.parquet` | *(superseded by ADR-0298)* previous files (ADR-0293), no longer on the run server (data record [`zensus2022_grid_cells`](../registry/data/zensus2022_grid_cells.yml)); owner limit off as well |
| `zensus2022_grid_1km_de_v3_midctrl.parquet` | `popsim/cells/zensus2022_grid_1km_de_binned.parquet` | *(superseded 2026-12-24)* 1 km file before ADR-0293 (imported 2026-06-14), kept under its old name |
| `zensus2022_grid_100m_de_v3_midctrl.parquet` | `popsim/cells/zensus2022_grid_100m_de_prepared.parquet` | *(superseded 2026-12-24)* 100 m file before ADR-0293 (imported 2026-06-14), kept under its old name; needs `tenure_owner_limited_to_dwellings` on |
| `cells_100m_with_gender_backf_binneds_happyorphans_with_aggs_regiostar.parquet` | *(superseded)* | canonical 100m file before that (570 cols); replaced 2026-06-14 by v3_midctrl import above. |
| `inputs/MiD2023/.../CSV/MiD2023_Haushalte.csv` | `popsim/mid2023_raw/MiD2023_Haushalte.csv` | RESTRICTED; PopulationSim seed (households) |
| `inputs/MiD2023/.../CSV/MiD2023_Personen.csv` | `popsim/mid2023_raw/MiD2023_Personen.csv` | RESTRICTED; PopulationSim seed (persons) |
| `inputs/MiD2023/.../CSV/MiD2023_Wege.csv` | `popsim/mid2023_raw/MiD2023_Wege.csv` | RESTRICTED; trip/activity source (popsim_mid) |
| `inputs/buildings_with_households.gpkg` | `popsim/buildings/buildings_with_households_zgb.gpkg` | 7.58 M MultiPolygons, EPSG:25832; fields incl. `cell_id` (=ZENSUS100m), `has_home`, `hh_count`; the cell->building handoff target |

## Controls are the prepared cell columns (popsim_mid)

The 100 m cell parquet is already prepared with the binned control marginals. As in
the popsimprep notebook (Step 2), the PopulationSim control **targets are the cell
parquet columns themselves** (cleaned + suffixed `_ZENSUS100m` / `_ZENSUS1km`), with
the 1 km totals aggregated from the 100 m values. The per-control **seed expression**
(how to count that quantity on the MiD seed) lives in the hand-edited PopulationSim
controls CSV. So the cell-column -> control-target binding is: target column name ==
a prepared cell column; no synthetic renaming. (A speculative typed control-spec
module, `braunschweig.popsim.control_spec`, was removed 2026-06-11 as dead code --
the real controls always came from the CSV; resurrect from git history if the
declarative-controls wave wants it.)

## Provenance

- **Cell parquets:** produced by the **cleancensus** pipeline
  ([TUBS-IVS/cleancensus](https://github.com/TUBS-IVS/cleancensus)), a
  config-driven, sanity-gated preprocessing pipeline for German Zensus 2022 INSPIRE
  grids. The outputs are config-reproducible. The current files need two runs, first the
  base grids and then the finished grids (topics Whg_Gebaeudetyp, Geb_Gebaeudetyp,
  HH_Seniorenstatus and HH_Familientyp; ages and households denoised, household sizes
  reconciled with the residents). Commit, profiles and commands: steps of the data record
  [`zensus2022_grid_cells`](../registry/data/zensus2022_grid_cells.yml). The profile
  `config_mid_controls.toml` fits the same topics without these corrections and is not
  used. The large parquets are
  gitignored; **cleancensus is the source of record**. A new build gets its own
  file name and replaces no previous file (ADR-0293). Which previous files are still in
  `popsim/cells/` is in the data record.
- **MiD 2023 raw:** BMDV / infas MiD 2023 B1 scientific-use file (Datensatzpaket),
  CSV variants. Licence: BMDV scientific-use — non-redistributable; local-only.

## Configuration

The locations above are the **defaults** for the `population.input.*` /
`population.popsim.*` config keys (see the config design in the refactor plan).
Restricted paths are supplied via config / environment / a local ignored config
file — never hard-coded, never in a committed default config. A missing
`mid2023_raw/` path is an error **only** when `population.method = popsim_mid`.
