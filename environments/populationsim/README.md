# PopulationSim environment of the popsim stage

The uv project the popsim stage launches (`uv run --no-sync populationsim -w <batch folder>`, cwd =
`braunschweig.population.popsim.popsimprep_dir`). It pins the group's PopulationSim fork and the
dependency versions of the production environment. Install it once per checkout:

```bash
cd environments/populationsim
uv sync --frozen
```

This uses a Python 3.12 of the system or downloads one. On the run server, `--python /usr/bin/python3.12` selects the
interpreter of the system.

The stage checks at start that the installed environment equals `uv.lock` (`braunschweig/popsim/tool_version.py`);
after a pull that changes `uv.lock`, run the command above again. The start check needs a uv with `uv sync --check` (measured with uv 0.11.21 on the
run server: run manifest `docs/runs/popsim-env-security-update-2026-11-27.yml`). Branch model, releases, why the versions are pinned
and the rule for security updates: `docs/codebase/notes/populationsim-fork.md`.

## Settings of the runs (`configs/`)

The run configurations name these files relative to the repository root, and the stage checks before the first stage of a run that
they exist. The files are edited here, not in a copy elsewhere. Their content is pinned in `tests/test_portable_configs.py`, i.e. an
intended change is entered there as well.

| File | Used by | Content |
|---|---|---|
| `settings_tier3_mef100_intseed_numba.yaml` | production (`configs/base_bs.yml`) and the two `popsim_mid` fixtures | balancing on the levels WELT, STAAT, KREIS, ZENSUS1km and ZENSUS100m; the file of the reference run `prod100_cold_20261205` |
| `settings_four_levels_mef100_intseed_numba.yaml` | the two `popsim_open` fixtures | the same balancing without the level KREIS, because this workflow has no district controls |
| `controls_open.csv` | the two `popsim_open` fixtures (`controls_source: csv`) | the same controls per 100 m cell and per 1 km cell; from `popsim/configs/_prep3_controls.csv` of the public repository [popsimprep](https://github.com/TUBS-IVS/popsimprep). Production renders its controls from the catalog and reads no controls file |
| `logging.yaml` | all of them | log output of PopulationSim, without influence on the results |

The comment at the top of the production settings is the text of the reference run. The `settings.yaml` named there is the
former file with four levels, which is not part of this repository, and its "Tier-3 run configs" are the configurations with
district controls. The comment stays as it is, because the content is pinned to the file of that run.

Both settings files use the only balancing regime that is permitted
([ADR-0056](../../docs/decisions/ADR-0056-full-pool-populationsim-runs-use-integer-sub-balance-seeds.md),
[ADR-0070](../../docs/decisions/ADR-0070-composed-run-configs-fixed-base-per-scale-overlay-int-seed.md)).
