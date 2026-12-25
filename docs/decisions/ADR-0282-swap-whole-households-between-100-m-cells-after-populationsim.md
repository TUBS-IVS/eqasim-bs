# ADR-0282 · 2026-12-22 · Swap whole households between 100 m cells after PopulationSim

- **Status:** accepted; on in production since 2026-12-24 by [ADR-0293](ADR-0293-denoised-census-cells-and-household-swap-become-the-default.md), together with the denoised cell file. The code default of the key stays false.
- **Numbering:** drafted as ADR-0280 and renumbered before the merge, because ADR-0280 and ADR-0281 are taken by the freight boundary-trip decision on other branches (checked across all branches and worktrees on 2026-12-22).
- **Related:** [ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md) (household universes, person move), [ADR-0277](ADR-0277-balance-household-incomes-after-placement.md) (income balance, runs after the swap), [ADR-0278](ADR-0278-improve-residual-home-cells-within-municipalities.md) (residual home placement, runs later). Mechanics: [household-swap note](../codebase/notes/household-swap.md). State: feature record `household_swap`.

## Context

The fit of PopulationSim at 100 m is loose: the households of a cell do not add up to the cell's household-size, age, employment, tenure and building-type targets as closely as the 1 km and Kreis totals are met. The cell is what the later steps (home placement) read, so a loose cell fit becomes a loose spatial picture of the population.

Fitting harder to the targets is not the same as fitting better: the published 100 m census tables carry statistical noise, so a distance to the model's own targets rewards fitting that noise. The census also publishes, per 100 m cell, a mean age and a mean household size. The cell yardstick of the population validation (`braunschweig.analysis.popsim_validation.cell_yardstick`) compares the finished population with these two values, at the home points of the households. They are perturbed census values, not the truth, and neither is fully independent of the targets (see "What the judgement can show").

## Decision

After the merge of the PopulationSim batches and before the cell attributes are joined, exchange the 100 m cells of whole households (`braunschweig.popsim.household_swap`, wired in `braunschweig.popsim.stage`). Two households of different cells trade places whenever that lowers the weighted sum of absolute deviations of their two cells from the 100 m targets.

- **Whole households stay whole.** No household is added, removed or changed, only its cell. The number of households per cell is unchanged.
- **Groups.** Households trade only inside one PopulationSim batch, one 1 km square and one Kreis. The totals PopulationSim fitted per 1 km square and per Kreis therefore stay as they are; the step checks this itself and stops the run on a violation (note).
- **Objective.** Household size (six classes), age bands with men and women added up, persons of the cell, employed persons per age band with both sexes added up, tenure and building type. What a household contributes to a column comes from the control expressions PopulationSim uses, so there is no second definition.
- **Weights.** 3 for household size, 1.4 for age, 1 for persons, 1.4 for employed, 2 for tenure, 2 for building type (`WEIGHTS` in `household_swap.py`).
- **Switch.** `braunschweig.population.popsim.household_swap`; the code default false leaves the output unchanged (production: [ADR-0293](ADR-0293-denoised-census-cells-and-household-swap-become-the-default.md)).

## Why

- **Cell fit is where the gain is.** The totals above the cell are already fitted; only the distribution inside a square is loose, and the swap changes exactly that and nothing else.
- **Households stay whole** so that MiD households and their diaries are not taken apart (see the rejected recomposition below).
- **What the judgement can show.** The step is steered towards 100 m targets for size, age, persons, employment, tenure and building type. The two published values it is compared with stand in a different relation to these targets:
  - The **mean age** of a cell is not a target, and it is the only check the model is not steered towards directly. It is not independent either: the age bands are targets, so a population that meets them comes close to the mean age as well. What is left to judge is mainly the age inside the bands and whether the fitted bands carry noise that the published mean age does not confirm.
  - The **mean household size** is no independent check. It is the ratio of persons to households from the same published tables the targets are built from, and the swap steers both the persons and the household sizes of a cell. A better value there shows that the step does what it is steered to do.
  - The yardstick also reports the distance to the household-size targets themselves. That is a fit check only.

  None of this is a behavioural validation.
- **No sex in the objective.** The census does not publish sex at 100 m; the split of an age band by sex in a cell is itself an assumption. Steering by it would fit an assumption. The sexes stay as PopulationSim fitted them per 1 km square.
- **Weights.** ASSUMPTION: chosen, not estimated. The values were approved in the design of the step; they are not derived from data, carry no uncertainty estimate, and no derivation is recorded. The comparison run is where their effect is seen.
- **Same batch, same 1 km square, same Kreis.** A batch is one PopulationSim solve and its households stay in it; inside it, the square keeps every 1 km total and the Kreis keeps the Kreis totals, which differ from the square at a Kreis border where one square can lie in two Kreise.

## Why the default was off at first

Answered since then: the comparison run is recorded and [ADR-0293](ADR-0293-denoised-census-cells-and-household-swap-become-the-default.md) switched the key on. The reasoning of 2026-12-22 stays below.

Whether the swap pays off in the finished population, and together with which targets, is the question of the comparison run on the server (arms with and without the swap, on the targets of today and on denoised targets). That decision is not taken here. The run is judged by a rule fixed before it: the yardstick measures (mean age, persons per household, slope; each with the weight "What the judgement can show" gives it), the 1 km and Kreis sums, tenure and building type against their targets, and employed persons per age band, each compared with the arm without the swap. Its thresholds are proposals until the run plan fixes them. After the run the key may become the production default; its manifest owns every figure. This ADR states no measured result.

## Interactions

- **Income balance ([ADR-0277](ADR-0277-balance-household-incomes-after-placement.md)).** It runs after the swap, on the swapped cells. It replaces the donor of a slot (a placed household with its cell) only by a donor of the same household size and with the same 100 m and 1 km contributions; district-only contributions may change (`braunschweig.popsim.income_balance`, module docstring). The income placement before it (`braunschweig.popsim.placement_income.reallocate_slots`) is stricter: it moves only donors with the same control signature. Every column of the swap objective is a sum of those contributions, so the cell totals the swap reached stay the same and the balance does not undo it.
- **Residual home placement ([ADR-0278](ADR-0278-improve-residual-home-cells-within-municipalities.md)).** It runs later and moves whole households between cells of a municipality. It counts persons at the actual home points against the adjusted 100 m population and the 1 km sums of the same prepared cell file (`braunschweig.synthesis.locations.home_residuals`, `read_grid`). The swap and this step should use the same cell file, the key `braunschweig.population.popsim.cells_100m_path`; with two files the two steps steer towards different targets.
- **Person move of household-less cells ([ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md)).** With `move_persons_of_household_less_cells`, the person targets PopulationSim receives include the persons moved out of household-less cells. The swap reads the plain cell targets, without that move. A cell that received persons therefore has a lower age and person target in the swap than in PopulationSim. This is a known simplification (open point).
- **Refused early.** `family_controls` `zensus_family5` (its 100 m family-type controls belong to no group of the objective, so `check_controls` refuses them) and a source other than `mid`. Both stop before PopulationSim runs.
- **Batch folders.** They keep the cells from before the swap. Tools that read the batch folders at 100 m do not see the swap; the cells of the finished population are those of the merged output and the home points.

## Rejected

- **Age x sex controls at 1 km instead of 100 m.** The measured alternative of [ADR-0204](ADR-0204-household-targets-use-the-universes-and-definitions-the-seed-can-match.md) ("Considered afterwards and rejected"): it did not meet the pre-registered recommendation rule of its run record and was not adopted by the owner decision of 2026-11-19. The age x sex bands stay at 100 m ([ADR-0088](ADR-0088-fine-teen-age-bands-in-the-tier0-backbone.md)); the swap works on those bands.
- **Larger swap groups** (across squares, Kreise or batches). Trading across squares or Kreise changes the 1 km or Kreis totals PopulationSim fitted, which the self-check forbids; across batches the households of one solve would be mixed with those of another.
- **Recomposing households from single persons.** It takes MiD households and their diaries apart.

## Open points

- The weights are an assumption. The comparison run tested one set of weights only.
- The simplification of the person move above (receiving cells have lower swap targets than PopulationSim had).
- The swap is a local search: the result depends on the random generator and is not the best possible assignment. Its random draws are seeded from the run seed, the batch and the square, so a run reproduces independently of the number of workers.
- Whether the swap and the residual home placement use the same cell file is a convention (the same key), not enforced by a check.
