# Household swap after PopulationSim: mechanics

Owner of the mechanics of `braunschweig/popsim/household_swap.py` and its wiring in
`braunschweig/popsim/stage` (`_swap_households_between_cells`, `_household_swap_enabled`). The reasons,
the rejected alternatives and the interactions with other steps are in
[ADR-0282](../../decisions/ADR-0282-swap-whole-households-between-100-m-cells-after-populationsim.md); the
state is in the feature record `household_swap`. Key meaning: `braunschweig/popsim/stage/config_keys.py`
(`KEY_HOUSEHOLD_SWAP`), production value: `configs/base_bs.yml`.

## What the step does

It works on the merged PopulationSim output (one row per placed household, columns `ZENSUS100m`, `H_ID`,
`source_batch`), after the merge and before `_join_cell_attributes_onto_merged_output`. The ARS and
RegioStaR7 joined next, the household ids (cell plus occurrence) and the income reallocation therefore
follow the final cell. Only the column `ZENSUS100m` of the result differs from the input.

## Checking the number of households

With controlled rounding, the `braunschweig.population.popsim.enforce_household_margins`
setting asks PopulationSim to preserve both the household count of each 100 m
cell and the multiplicity of each selected row in the parent square. A row can represent several
interchangeable donors before expansion. When the original allocation already meets both margins
the fork keeps it. Otherwise a constrained assignment can undo whole units and reopen admissible
links whose weights fell to zero. An infeasible assignment stops the run.

The stage reads the targets from the batch inputs. Run info `popsim_household_repairs`
counts repaired parents, the two triggers and the units withdrawn or reopened from
each batch's `household_margins.csv`. These counts are separate from solver fallbacks.
Inspect `household_counts_before_swap.csv`
and, when swapping is enabled, `household_counts_after_swap.csv` in the stage cache. Both list
the target, actual count and signed difference for every cell. A single mismatch stops the run,
even when the errors cancel across cells. This check ends before home location choice. It does
not guarantee a particular household size distribution or resident count.

Production enables this check with the [pinned fork](populationsim-fork.md).
Set the key to `false` in an overlay to use the previous allocation. A standalone
configuration that omits the key still leaves it off. See
[ADR-0301](../../decisions/ADR-0301-preserve-household-counts-in-the-100-m-grid.md) for the v8 comparison.

## Objective

`build_objective` evaluates the `ZENSUS100m` rows of the control table of the run on the seed tables, with
the same expressions PopulationSim uses (`donor_control_matrix`). Columns, by group (keys of `WEIGHTS`):

| Group | Columns | Target |
|---|---|---|
| `size` | household-size classes | the cell column |
| `age` | age bands, men and women added up | the cell columns |
| `persons` | sum of the age bands | sum of the age targets |
| `employed` | employed persons per age band, both sexes added up | the cell columns |
| `tenure`, `building` | tenure and building-type controls | the cell columns; where tenure is controlled within the surroundings (ADR-0309), the two surroundings columns of a tenure class added up |

The household total of the cell is not a column: a swap never changes the number of households of a cell.
`employed`, `tenure` and `building` are left out, with a warning, when the run has no such 100 m controls;
`size` and `age` are required. A 100 m control that belongs to no group, a band present for one sex only,
and a family-type control refuse the run (`check_controls`, called before the PopulationSim batches run).
Missing target values count as 0; the rate is logged (`household_swap.targets`) and reported (below). The targets are the plain
cell columns of the stage; the swap does not read the CleanCensus
file itself (the key `braunschweig.population.popsim.cells_100m_path` decides which file the stage loads).

## Groups, search, random numbers

- A group is the households of one `source_batch`, one 1 km square (`ZENSUS1km`) and one Kreis (first five
  digits of the ARS). Groups with a single cell are skipped and counted.
- `swap_group`: per pass every household, in random order, makes the single best swap among at most
  `MAX_CANDIDATES` candidates of another cell, if the swap lowers the objective by more than
  `MIN_IMPROVEMENT`. At most `MAX_PASSES` passes; the search ends after a pass with fewer swaps than
  `STOP_SHARE` of the households. It is a local search, not the best possible assignment.
- Each group has its own generator, `numpy.random.default_rng` seeded with the run seed, the batch, the km
  coordinates of the square and, where a square of a batch lies in several Kreise, the Kreis. The result
  depends neither on `num_workers` nor on any other generator of the run (the step draws from none of the
  stage generators). The number and order of draws per pass are part of the contract (docstring of
  `swap_group`).

## Self-check and report

`_check_swap` compares the table before and after and raises `RuntimeError` unless: the household count of
every 100 m cell is unchanged, the per 1 km square sum of every single 100 m control (men and women
separate) is unchanged, and the household ids of every (batch, square, Kreis) occur equally often. It uses
nothing the search tracked.

The report (`swap_households`) has the keys `households`, `moved`, `groups`, `groups_with_a_single_cell`,
`objective_before`, `objective_after`, the two `objective_*_by_group` dictionaries, and for the targets that
count as 0 because the cell has no value `missing_target_values`, `target_values` (all of them, over the cells
with households) and `missing_target_values_by_column` (only the controls above `FALLBACK_WARN_THRESHOLD` of
`braunschweig/popsim/fallback_rates.py`). These counts miss the gaps in targets summed from several census
columns, such as building type (why: `_target_values`). The report is written to
`census_filtered_report.json` under `household_swap` (only while the swap is on) and to the run info
`popsim_household_swap`; the log line starts with `[household_swap]`.

## Where the effect is measured

The cell yardstick (`braunschweig/analysis/popsim_validation/cell_yardstick.py`, output `cell_yardstick.csv`
and a section of `summary.md` of the PopulationSim control validation) compares the finished population with the
published mean age and mean household size per 100 m cell and with the model's own household-size targets.
What each of them can show is in ADR-0282 ("What the judgement can show"). It takes the cell of
a household from its home point, not from PopulationSim, so it sees the swap and every later relocation. It
needs a full population (`sampling_rate` 1). The
batch folders of the PopulationSim work directory keep the cells from before the swap. The definitions and
caveats of the yardstick are its module docstring; the comparison run and its manifest own the figures.

## Cache

The switch is not part of the batch signature (the swap works on the merged output), so switching it does
not run PopulationSim again. The module is in the validate token of the stage.
