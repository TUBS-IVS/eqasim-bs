# Onboarding — eqasim-bs

> A durable entry point for a new contributor (human or a fresh Claude session) to pick up
> the work with full context. For the *live* feature state see
> [generated/STATUS.md](generated/STATUS.md) (generated; retired dashboard stubs:
> PROJECT_STATUS.md/PROJECT_BACKLOG.md); for the *why* behind each decision see
> [decisions/](decisions/); for binding rules + deep feature detail see
> [../CLAUDE.md](../CLAUDE.md) and [features/](features/).

## 1. What this project is

**eqasim-bs** is a scientific transport-simulation pipeline for the **Zweckverband
Großraum Braunschweig (ZGB)** region (8 Kreise, Niedersachsen), built on **MATSim** +
**eqasim**. A Python **synpp** pipeline synthesises a population, assigns
activities/locations, exports a MATSim scenario; the Java **MATSim** layer runs mode
choice + traffic; analysis validates against real reference data (**MiD 2023**, **Zensus
2022**, **KBA**, **INKAR**, **BA Pendleratlas**, **Destatis**).

It is a fork of `eqasim-org/eqasim-bavaria` — see [UPSTREAM_DELTA.md](UPSTREAM_DELTA.md)
for exactly what eqasim-bs adds.

Core principle (from `CLAUDE.md`): **research software** — correctness, reproducibility,
traceability, no silent fallbacks, no invented reference values, everything flag-gated
and configurable. Chat with the maintainer is in **German**; all code/comments/docs are
**English**.

## 2. Pipeline shape

```
config_*.yml → scripts/run_synpp.py → synthesis.output → matsim.output → RunSimulation (Java) → analysis/ + simwrapper/
```

- **Data layer** (`braunschweig/data/...`): reference tables (CSV under
  `eqasim-data/data/braunschweig/mid/` — numeric references are CSV files, never Python
  literals), census, BBSR RegioStaR-7, schools/kitas/unis, cordon, freight inputs.
- **Synthesis** (`braunschweig/{synthesis,ipf,popsim}/...`): IPF / PopulationSim household
  + person synthesis, attribute enrichment, location assignment (home, work via gravity,
  education via gravity).
- **MATSim** (`braunschweig/matsim/...` + Java in `../eqasim-java-bs`): scenario prep,
  cordon cut, freight injection, simulation, mode choice.
- **Analysis** (`braunschweig/analysis/...`): dashboards, MiD validation, population
  validation, SimWrapper export.

## 3. Environment facts (easy to get wrong)

- **Conda env `eqasim`** runs the pipeline (NOT `.venv`/base); set `PYTHONUTF8=1` when piping.
- **Run server**: a Linux box (64c/128GB) for 100% runs; conda env + ~13 GB data synced.
  Connection details and bootstrap/run/monitor scripts live in the Claude memory
  (`server-deployment.md`) — not hard-committed here.
- **`eqasim-data/` is gitignored / local-only** (~13 GB: MiD SUF, ALKIS, freight + Germany
  network, GTFS). The committed exception is the small MiD reference CSVs under
  `eqasim-data/data/braunschweig/mid/`. The tree is NOT in any repo — copy it separately
  when moving machines.
- **Java**: the pipeline builds our own `braunschweig` module in `../eqasim-java-bs` via
  `eqasim_source_path` (not the upstream bavaria clone). MATSim version `2025.0-PR3568`.
- **CRS**: project-wide metric CRS is **EPSG:25832**. Never compute metric distances in WGS84.
- Use the captured server environment on Linux/WSL2 and the committed Windows
  lock for native portability checks. Start with `python scripts/run_tests.py --check`
  to catch interpreter, dependency and `matsim` import problems. Follow the
  [required verification gate](codebase/TESTING.md#required-agent-verification-gate)
  before handing off work or opening a PR: the shared runner locally for the affected
  tests, CI for the full suite on both platforms (ADR-0150).

## 4. How to run

```powershell
# local (Windows, conda env eqasim), 1 % standalone fixture
python scripts/run_synpp.py configs/fixtures/config_local_braunschweig.yml

# server (Linux), composed all-features 100 % run (config-composition cleanup,
# #230): fixed base + per-scale overlay, deep-merged and persisted as
# <working_directory>/.merged_config.yml -- see configs/base_bs.yml header.
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/test_100pct.yml
```

`run_pipeline.sh` first runs `scripts/verify_braunschweig_inputs.py --matsim --config <your configs>` as a
preflight gate (fail-fast checklist of the input data this workflow reads, with download sources
for anything missing); set `EQASIM_SKIP_VERIFY=1` to skip it when missing inputs are
known to be served from cached stages. How to get each input:
[generated/DOWNLOADS.md](generated/DOWNLOADS.md).

A **1% smoke** is the intended fast end-to-end test vehicle before claiming a stage works
(mocked unit tests miss real wiring bugs). Run analysis with
`python -m braunschweig.analysis.run_full_analysis --output-dir ... --sim-cache ...`.

## 5. Where everything lives (doc map)

| Doc | Purpose |
|---|---|
| `CLAUDE.md` | Binding rules + working discipline (authoritative) |
| `docs/DOCUMENTATION_GOVERNANCE.md` | Who owns which fact (registry system) |
| `docs/MODEL_OVERVIEW.md` | The 10-minute scientific model overview |
| `docs/generated/STATUS.md` | What is active NOW (generated — never edit) |
| `docs/registry/{features,stages,data}/` | Feature / Stage / Data registries (maintained sources) |
| `docs/decisions/` | One ADR file per decision — the *why*, back to the bavaria baseline |
| `docs/runs/` | One manifest per significant run (validation evidence) |
| `docs/features/*` | Deep per-feature scientific detail (no live state) |
| GitHub issues (fork) | The only backlog (`PROJECT_STATUS.md`/`PROJECT_BACKLOG.md` are retired stubs) |
| `docs/UPSTREAM_DELTA.md` | What eqasim-bs adds vs. eqasim-bavaria |
| `CONTRIBUTING.md` | The canonical feature workflow + human contract |
| `docs/codebase/` | Architecture, structure, stack, conventions, integrations, testing, concerns |
| `SESSION_LOG.md` | Chronological work log (gitignored / local) |
| Claude memory (`~/.claude/.../memory/`) | Curated long-term facts (travels with `~/.claude`, not the repo) |

## 6. Moving to a new machine / account

1. Clone `TUBS-IVS/eqasim-bs` **and** `TUBS-IVS/eqasim-java-bs` (wired via `eqasim_source_path`).
2. Copy `eqasim-data/` separately (gitignored, ~13 GB).
3. Copy the Claude memory `~/.claude/projects/<project-dir>/memory/`; rename the project
   dir to match the new path if needed. Do NOT copy `~/.claude/.credentials.json` — log in fresh.
4. Recreate the conda env `eqasim`.
