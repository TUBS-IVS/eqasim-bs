# PopulationSim fallback-rate logging

The popsim stage family (`braunschweig/popsim/`) logs every fallback site through ONE helper,
`braunschweig/popsim/fallback_rates.py :: log_fallback_rate`, so the format and the warn threshold
live in one place (CLAUDE.md "Fallback transparency"; audit package D, 2026-11-12).

## The rule

- A popsim site with a fallback counts PRIMARY vs FALLBACK items and calls `log_fallback_rate`
  with its own `[stage]` tag. The line reads `"[stage] primary P/N (p%), fallback F (f%)"`.
- Above `FALLBACK_WARN_THRESHOLD` the line is a WARNING. The threshold is one module constant,
  not a config key (owner decision 2026-11-12). It is an ASSUMPTION: a review trigger, not a
  measured tolerance.
- Items to which the method does not apply are counted as neither primary nor fallback
  ([fallback-counter-states.md](fallback-counter-states.md)).
- Raise instead of warn only where a sibling site already raises or the state is impossible
  (owner decision 2026-11-12), e.g. a cell without an ARS in
  `braunschweig/popsim/stage/cell_attributes.py :: derive_geo_kreis_from_ars`.

## Cache consequence

`fallback_rates.py` declares a `_SYNPP_TOKEN_EXEMPTION` (it never changes a stage result), which
`scripts/audit_synpp_helper_hash.py` honours. The own-package gate in
`tests/test_synpp_helper_hash_invariant.py` does not read exemptions, so a popsim STAGE module
(one with `configure` and `execute`) that imports the helper needs an `ALLOWED_VIOLATIONS` entry
there. Adding a log line still edits the calling module and re-executes every stage that hashes it.

The solver PATH of each batch (primary vs fallback integerizer, per geography) is gated by `braunschweig/popsim/stage/solver_path_gate.py`: see [populationsim-fork.md](populationsim-fork.md).

## Sub-balancing that does not converge

`braunschweig/popsim/stage/balancing_convergence.py` counts the parent zones whose balancing stopped
without converging (tag `[popsim.sub_balancing]`, stage info `popsim_sub_balancing_convergence`).
PopulationSim itself says so only at DEBUG in the batch log. Expect a WARNING on every full run with
the production controls: almost no zone converges
([numbers of the run of 19 December 2026](../../runs/prod100-sumo-20261219.yml)), and doubling the
iteration limit did not improve the fit of three batches (record
`docs/runs/mid-lod2-balance-2026-12-21.yml`, which comes with PR 855). The rate therefore does not judge a run on
its own. Compare it with the previous run, and read the size of the misfit in `control_fit.csv`
([popsim-batch-diagnostics.md](popsim-batch-diagnostics.md)).
