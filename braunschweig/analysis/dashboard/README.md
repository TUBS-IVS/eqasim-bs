# Braunschweig Simulation Dashboard

Self-contained HTML dashboard that compares eqasim/MATSim outputs against the
MiD 2023 Braunschweig reference values, with built-in version comparison.

## Build / refresh

After every simulation run, register it:

```powershell
& "$env:LOCALAPPDATA\miniforge3\shell\condabin\conda-hook.ps1"; conda activate eqasim
python -m braunschweig.analysis.dashboard.build_dashboard `
    --output-dir eqasim-data/output_bs_25pct `
    --sim-cache  eqasim-data/cache_bs_25pct `
    --label "25pct_baseline"
```

Then open [`braunschweig/analysis/dashboard/index.html`](index.html) directly
in a browser — no web-server needed.

## Compare versions

* Click any run in the sidebar to focus it.
* `Shift`-click (or `Cmd`/`Ctrl`-click) a second/third run to overlay them.
* Each run has a stable color across all charts and KPI cards.

## What is computed?

| Section | Source | Reference |
| --- | --- | --- |
| Persons / Households / Trips | `output_bs_*/braunschweig_*_persons.csv`, `..._trips.csv` | — |
| Beschäftigt / Führerschein / ÖV-Abo | `..._persons.csv` | MiD P9 / P17 / P24.1 |
| Mode share (final + evolution) | `simulation_output/modestats.csv` | MiD P12_1 (work) |
| Trip distance bands | `simulation_output/eqasim_trips.csv` (all trips) | MiD P13 ZGB |
| Cross-boundary trips (`cross_boundary`: `n_trips`, `share_pct`, `mode_share_pct`, `mean_km`) | `eqasim_trips.csv` trips with an `outside` purpose at either end: portal stays of residents and in-commuter trips (eqasim-bs#442) | — (measurement only) |
| In-region view (`in_region`: `n_trips`, `mode_share_pct`, `mean_trip_km`, `median_trip_km`, `commute`) | `eqasim_trips.csv` trips touching no `outside` activity | — (measurement only) |
| Stuck agents of the final iteration (`stuck`: `n_stuck`, `by_subpopulation` with `n_persons`, `share_stuck`, `at_end` / `during_day` x `frozen` / `in_region`, `by_mode`; `warn_share`, `warning`) | `output_events.xml.gz` (`stuckAndAbort`), `output_plans.xml.gz` (frozen = selected plan has an `outside` activity), `output_persons.csv.gz` (eqasim-bs#443, ADR-0146) | — (measurement only; `warn_share` is an ASSUMPTION) |
| Pendelweg ⌀ (km) | `eqasim_trips` `following_purpose=='work'` | MiD P13 = 20.7 km |
| Distanz-EMD vs MiD | computed | MiD P13 ZGB; no committed threshold, value only (no OK/FAIL) |
| Score / Distanz-Verlauf | `scorestats.csv`, `traveldistancestats.csv` | — |
| Per-Kreis MiD-Referenz-Tabelle | `mid2023_P12_1.csv`, `mid2023_P13.csv` | — |

All pre-existing `eqasim_trips` keys (`all_trip_dist_pct`, `mean_trip_km`, `median_trip_km`, `sim_trip_mode_share_pct`, `mean_km_by_mode`, `dist_pct_by_mode`, `commute`, `mean_km_by_purpose`, ...) are unchanged: they are computed over all trips after dropping the cordon pseudo-mode `outside`, so the MiD comparisons built on `commute` do not change. `cross_boundary` and `in_region` are additive blocks; both are skipped with a warning if `eqasim_trips.csv` lacks `preceding_purpose` or `following_purpose`. `stuck` is an additive block independent of those files; when one of the three simulation outputs it reads is missing it reads `{"available": false, "reason": ...}`.

## Run storage

Each run is stored under `runs/<timestamp>_<label>/metrics.json`. The
`index.html` is regenerated with **all** runs embedded, so you can ship it as
a single file or commit it.

## Re-render only

If you edit `metrics.json` files manually or want to re-build the HTML without
adding a new run:

```powershell
python -m braunschweig.analysis.dashboard.build_dashboard --rebuild-only
```
