# ADR-0269 · 2026-12-18 · Wolfsburg's substitute rules for the SrV-anchored targets follow one decision order, and the trip-count control takes the plain SrV region value

- **Status:** active
- **Amends:** [ADR-0205](ADR-0205-one-wolfsburg-rule-for-the-srv-anchored-kreis-targets.md) decisions 2 and 3: decision 2 (the Wolfsburg row of the trip-count control moved by the MiD odds ratio) is replaced by the plain SrV region value; decision 3 (one common formula) is replaced by the decision order below. Decision 1 (`has_ebike`) and decision 4 stand.
- **Who decided what:** the owner approved the plan in chat on 2026-12-18 after a planning session had laid out the places that substitute for Wolfsburg and a necessary-versus-skip list. The code and this record were written by Claude.
- **Numbering:** ADR-0269 is the next free id; checked on 2026-12-18 across all remote branches, local branches and worktrees, the open pull requests and the open issues (the highest id taken is ADR-0268).
- **Issue:** none; owner decision of 2026-12-18 to make this change without an issue.
- **Numbers:** all figures named here are rows of the committed backtest bundle named under Evidence; nothing is from a probe or a model run.

## Context

SrV 2023 surveys seven of the eight Kreise; Wolfsburg (03103) is not surveyed, so every target anchored on SrV needs a substitute rule for it. ADR-0205 (2026-11-20/21) set one formula for all of them: the SrV region value moved by the MiD odds ratio of Wolfsburg to the region without Wolfsburg, wherever the MiD regional report prints the same quantity. Its own Rationale already recorded that for the trip-count control the backtest did not favour the transfer, and decision 2 kept it with the words "one rule for both rows is worth more than the small backtest advantage of the plain region total for `trip_class`" (owner decision of 2026-11-21).

Since then the repository has grown several kinds of Wolfsburg substitutes (the inventory with owning symbols: [`docs/codebase/notes/wolfsburg-substitute-rules.md`](../codebase/notes/wolfsburg-substitute-rules.md)). One formula does not describe them. What they share is a way to choose, and that way is what this record fixes.

## Decision

1. **Decision order for every quantity whose anchor is SrV and for which Wolfsburg has no SrV value.** Rules 1 to 3 apply in this order and the first that applies wins; rule 4 is an exception that stands ahead of rules 2 and 3 for the quantities named there:
   1. **Wolfsburg's own data** where it measures the quantity on the anchor's own basis: census, registers, and, for the blended targets, whose blend falls back to MiD for Wolfsburg (ADR-0205 decision 3), the MiD Wolfsburg row. For an SrV-anchored quantity the MiD Wolfsburg row is not own data in this sense: MiD enters only through rule 2 (for `has_ebike` the MiD value of Wolfsburg itself had a larger backtest error than the transfer; ADR-0205 Rejected options).
   2. **The SrV region value moved by the MiD odds ratio**, only where the leave-one-Kreis-out backtest of the quantity beats copying the region value. The odds ratio uses the MiD region without Wolfsburg, because the SrV region never holds Wolfsburg (the construction of ADR-0205 decision 1).
   3. **Otherwise the plain SrV region value**. A quantity without a backtest and without a stand-in area (rule 4) takes this rule: a transfer needs evidence, a copy does not.
   4. **A stand-in area stays what it is** (exception: a quantity that has one never falls to rule 3) where Wolfsburg's own situation has no counterpart in the SrV region: the Braunschweig plus Salzgitter pool of the commute-distance reference, the Braunschweig-centre class of free workplace parking, the Wolfsburg-workplace rule of the shift classes (ADR-0219 decision 6). Each is an ASSUMPTION recorded under its own ADR and is not touched here.
2. **One value changes: the Wolfsburg row of the hard trip-count control** (share of persons by trips on the reporting day) now takes the SrV region total for all four classes. `source` = `srv_region_total`, the label the participation targets use for the same rule; `n_effective` = the number of SrV respondents of the region total row. Builder: `scripts/build_trip_class_target.py`. Under the order this is rule 3, because rule 2 does not hold for this quantity (Evidence).
3. **`has_ebike` keeps its odds transfer** (rule 2): its backtest favours the transfer (Evidence). Every other target keeps its current substitute; the order only names which rule each one falls under (note above).

## Evidence

Committed bundle [`eqasim-data/data/braunschweig/calibration/wolfsburg_transfer_backtest_2026-11-20/`](../../eqasim-data/data/braunschweig/calibration/wolfsburg_transfer_backtest_2026-11-20/), file `backtest_summary.csv`, written by `scripts/backtest_wolfsburg_kreis_transfer.py` (each SrV Kreis predicted as if it were not surveyed, anchor = the region without that Kreis, mean absolute error in percentage points; `mae_copy_pp` against `mae_transfer_pp`). Rows read on 2026-12-18:

| Row (`attribute`, `quantity_set`, `anchor`) | Copy the region | Transfer by MiD odds ratio |
|---|---|---|
| `trip_class_p36_1`, `trips_0`, `region_without_k`, all 7 Kreise | 1.09 | 1.81 |
| the same row, Braunschweig only (`bs_*` columns) | 1.82 | 1.09 |
| the same row, Salzgitter only (`sz_*` columns) | 0.90 | 0.80 |
| `has_ebike`, `all`, `region_without_k`, all 7 Kreise | 5.10 | 3.70 |

- **Trip-count control:** over all seven Kreise copying the region is closer than the transfer, and `trips_0` is the class the transfer moves directly (the mobile classes are rescaled). **Limit, stated plainly:** the two kreisfreie Staedte, the only Kreise of Wolfsburg's kind, favour the transfer (Braunschweig clearly, Salzgitter slightly). Two cities are too few to overrule seven Kreise, and the committed backtest has no test of this quantity for Wolfsburg's kind of Kreis other than these two rows, so the decision rests on the all-Kreise result; it is not proof that the region value is right for Wolfsburg.
- **`has_ebike`:** the transfer is closer than the copy, so rule 2 holds and the row stays.

## Rejected options

- **Keeping the transfer for the trip-count control for the sake of one formula** (the decision of 2026-11-21): one formula is no longer the aim, and for this quantity the transfer is the worse predictor over all Kreise.
- **A partly shrunk transfer** (a damped odds ratio): a third variant that the backtest did not test; there is no evidence for the damping factor.

## Consequences

- Wolfsburg's hard trip-count target moves toward more mobile persons: `trips_0` of row 03103 falls by about 1.7 percentage points to the region value, each of the three mobile classes rises (row 03103 of `target2026_trip_class_by_kreis.csv`). The seven SrV rows and the `Gesamt` row are unchanged; header text and this one row are the whole diff.
- A hard PopulationSim control changes, so PopulationSim solves again at the next full run (the stage token covers the target file; [ADR-0205](ADR-0205-one-wolfsburg-rule-for-the-srv-anchored-kreis-targets.md) Consequences). The same row is the mobility reference of the participation check (`braunschweig.analysis.population_validation.participation_fit`, 1 - `trips_0`), so that check's Wolfsburg target moves with it.
- No run exists with this target. This record makes no claim about the resulting population; it changes a target.
- Comparison runs that must not see a changed Wolfsburg target midway (the workplace-visit work of issue #419) are not touched by this record; the owner decides the merge timing.
