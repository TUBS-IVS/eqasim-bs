# Population-generation data layout (three workflows)

Canonical, documented layout for the data consumed by the three population
workflows selected via `population.method`
(`simple_ipf_open` / `popsim_open` / `popsim_mid`). This file is **tracked**; the
data files it describes are **not** (they live under the gitignored
`eqasim-data/` tree). It mirrors the discipline of
[`eqasim-data/DOWNLOAD_CHECKLIST_BS.md`](../../eqasim-data/DOWNLOAD_CHECKLIST_BS.md).

## Optional annual estimates

The default configurations read the original census grids. For an annual MiD run, use
the **regional** export from [CleanCensus](https://github.com/TUBS-IVS/cleancensus/pull/27).
Pass the directory containing its manifest, both grids, household controls, control keys
and minor targets. The import needs the same eight county codes as the selected run.
Use the project environment and run the preparation command on the machine that will run
the scenario. The two paths in the generated configuration are absolute.

```bash
python -m braunschweig.data.census.estimation --year 2025 --source /data/estimates/2025/region --reference /data/census/region_100m.parquet --overlay configs/overlays/test_100pct.yml --output eqasim-data/annual/bs-2025
python scripts/run_synpp.py eqasim-data/annual/bs-2025/run.yml
```

The first command verifies the source checksums and prepares a **new** directory.
The second runs the selected scenario and requires the normal MiD and model inputs.
Omit preparation and run the regular base and overlay to keep the census-date inputs.
The prepared configuration disables shared stage reuse and export. Use a fresh directory
for every new input or overlay. Keep the report and the original manifest together.

- `private_100m.parquet` supplies private residents, age by sex, household counts,
  tenure and building attributes to the existing cell reader and home assignment.
  The annual source keeps residents outside households in a separate balance. The
  household pipeline does not generate them. Pass the harmonized 100 m census extract
  for the same geography in `--reference`. The importer checks cell coverage and restores
  missing building counts, floor area, occupancy and rent signals by ID. These retain
  their census date. All 43,597 original cells match. The 1,762 new cells have no
  historical observations and keep missing reference signals. The ownership and income
  models need a valid municipal `RegioStaR7` code even for a newly built site. Check
  municipalities after boundary changes. Building totals for diagnostics and optional
  income signals such as rent can be absent. The 38 home assignment signals are required.
- `families_1km.parquet` is a projection for the existing child controls. Each control
  contributes its size-compatible households with minors once to its parent square.
  The family table provides relative weights for the one-adult and multi-adult targets.
  Where it has no counts, the importer uses the regional distribution. These weights
  are estimates. In the 2025 run 828 squares had no family counts at all (about 1,735
  weighted households with minors). Another 558 needed regional proportions within
  the one-adult class (2,264 households) and five within the multi-adult class (2.49).
  Only the totals of these classes enter the child controls. Inspect `regional_within_type`
  in `report.json` for the breakdown. The automatic control validation uses both configured
  grids. It measures agreement with the model targets, not independent predictive accuracy.
  Household size and private minor counts bound the split before it reaches the 1 km reader.
  The two adult classes together retain the full size-compatible child-household total.
- Ten groups covering 296 cells in the 2025 input were checked jointly for household
  feasibility. The 100 m file retains individual cell weights for homes. The group checks
  do not prove integer feasibility for each cell. The adapter leaves donor selection
  and integerization unchanged. County-level inputs keep their configured vintages.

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
      zensus2022_grid_1km_de_v8_denoised.parquet
      zensus2022_grid_100m_de_v8_denoised.parquet   <-- complete: control columns + _agg age bands + RegioStaR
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
| `zensus2022_grid_1km_de_v8_midctrl_dn.parquet` | `popsim/cells/zensus2022_grid_1km_de_v8_denoised.parquet` | current 1 km file (ADR-0298); CleanCensus commit, profile and checksum: data record [`zensus2022_grid_cells`](../registry/data/zensus2022_grid_cells.yml) |
| `zensus2022_grid_100m_de_v8_midctrl_dn.parquet` | `popsim/cells/zensus2022_grid_100m_de_v8_denoised.parquet` | current 100 m file (ADR-0298), from the same build. It carries the owner correction itself, so `tenure_owner_limited_to_dwellings` must be off |
| `zensus2022_grid_{1km,100m}_de_v6_midctrl_dn.parquet` | `popsim/cells/zensus2022_grid_{1km,100m}_de_v6_denoised.parquet` | *(superseded by ADR-0298)* previous files (ADR-0293), kept under their old names; owner limit off as well |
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
  grids. The outputs are config-reproducible: `config_denoise.toml` builds the
  current files (topics Whg_Gebaeudetyp, Geb_Gebaeudetyp, HH_Seniorenstatus and
  HH_Familientyp; ages and households denoised). `config_mid_controls.toml` builds
  the same content without denoising and is not used. The large parquets are
  gitignored; **cleancensus is the source of record**. A new build gets its own
  file name, the previous files stay in `popsim/cells/` (ADR-0293).
- **MiD 2023 raw:** BMDV / infas MiD 2023 B1 scientific-use file (Datensatzpaket),
  CSV variants. Licence: BMDV scientific-use — non-redistributable; local-only.

## Configuration

The locations above are the **defaults** for the `population.input.*` /
`population.popsim.*` config keys (see the config design in the refactor plan).
Restricted paths are supplied via config / environment / a local ignored config
file — never hard-coded, never in a committed default config. A missing
`mid2023_raw/` path is an error **only** when `population.method = popsim_mid`.
