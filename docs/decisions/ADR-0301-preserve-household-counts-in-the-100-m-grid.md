# ADR-0301 · 2026-12-28 · Preserve household counts in the 100 m grid

- **Status:** accepted for the v8 configuration in `configs/base_bs.yml`
- **Related:** #646, #864, ADR-0201, ADR-0293, ADR-0298

## Context

The final rounding step in PopulationSim could assign more households to a cell
than its integer control allowed. On v8, six cells received 57 extra households.
Swapping households between cells keeps cell counts constant, so the swap cannot
remove that excess. The two CleanCensus files already contain the intended counts.

## Decision

Pin PopulationSim `0.10.0+bs.4` and enable
`braunschweig.population.popsim.enforce_household_margins` with controlled
rounding in the base configuration. Keep v8, the existing controls and the swap.
Require both the number of households in each cell and the number of copies of
each selected row in its parent square. A failed allocation or a count mismatch
before or after the swap stops the run.

## Rationale

The [direct release run](../runs/popsim-bs4-v8-2026-12-28.yml) reproduced the
[earlier experiment](../runs/popsim-household-margins-v8.yml) without a replay
adapter. Only four of 2,391 occupied squares needed a repair. In the 56 batches
without repairs, all three output files matched the previous release byte for byte.

## Consequences

The change gives priority to the household count. The size distribution and
the mean household size both fit the controls slightly less well. Upstream
weighting still misses its tolerance in 2,596 of 2,624 areas. Home placement
can move whole households across cell boundaries after the check.

After pulling the lock change, run `uv sync --frozen` in
`environments/populationsim`. Set the key to `false` in an overlay to restore
the previous allocation. Keep the standard batch thread limits when comparing
outputs. Use separate working directories to retain both runs.
