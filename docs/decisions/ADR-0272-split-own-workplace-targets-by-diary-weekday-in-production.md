# ADR-0272 · 2026-12-18 · Split the own-workplace targets by diary weekday in production

- **Status:** active
- **Who decided what:** the owner chose rule b on 2026-12-18 after the measurement on test state F, asked to test the apprentice extension, and then decided in chat to switch on in production everything that works ("alles auf an stellen was wirkt"). The rule, the runs and this record were written by Claude.
- **Numbering:** ADR-0272 is the next free id; checked on 2026-12-18 across all remote and local branches and the open pull requests (the highest id taken is ADR-0271).
- **Issue:** #419.
- **Numbers:** every figure is a model output or an SrV observation recorded in the run manifests named under Evidence; none is stated here.

## Context

The PopulationSim targets for a visit to the own workplace are SrV rates of the finished Tuesday-to-Thursday day among present persons (ADR-0270 put the control on). PopulationSim applies them to the assigned diaries of Monday to Friday, before the day rules. Measured on the same persons of test state F, two things then act at once:

- the home-office replacement days (ADR-0255) remove a part of the own-workplace visits (only executed replacements count, so a home day the diary already held is not corrected twice);
- the Tuesday-to-Thursday diaries start above the Monday-to-Friday mean, because work visits are more frequent mid-week, so a Tuesday-to-Thursday rate applied to all weekdays gives them a head start.

For full-time workers the replacement loss is larger than the head start, and the finished day stayed below SrV. Apprentices fall short for a different reason: their Tuesday-to-Thursday diaries hold more vocational-school days and fewer workplace days than SrV, already before any absence.

## Decision

Switch on in `configs/base_bs.yml`:

1. `braunschweig.population.popsim.own_work_weekday_loss_split: true`: full-time and part-time visitors and non-visitors get Tuesday-to-Thursday and Monday/Friday cells, as marginal workers already do. The Tuesday-to-Thursday visits are the SrV rate grossed up by the measured replacement loss; the Monday/Friday visits keep their measured level (ASSUMPTION: there is no regional Monday/Friday reference). `employed_work` moves with the change, so the common reconciliation of the four own targets cannot undo it, and the shift classes follow the work level (ADR-0219).
2. `braunschweig.population.popsim.own_work_weekday_loss_split_apprentices: true`: the same cells for apprentices. Their Tuesday-to-Thursday target is the pooled SrV rate of marginal workers and apprentices (ASSUMPTION: SrV releases no rate among the present for apprentices alone, and the unsplit target already uses the pooled rate).

The factors live in two committed tables, `eqasim-data/data/braunschweig/targets/own_work_weekday_loss_factors.csv` and `..._apprentices.csv`. Each header names the measurement script, the archive and the universe. A missing value or a factor outside a range fixed before the measurement raises. Method: Feature Registry `participation_universe_controls`.

## Evidence

- [`docs/runs/own419-rule-b-100pct-2026-12-18.yml`](../runs/own419-rule-b-100pct-2026-12-18.yml): F plus rule b, against pre-registered bounds and F.
- [`docs/runs/own419-rule-b-apprentices-100pct-2026-12-18.yml`](../runs/own419-rule-b-apprentices-100pct-2026-12-18.yml): F plus rule b plus the apprentice extension, against the rule-b run.
- Measurement script `scripts/measure_own_work_target_transitions.py` (sub-commands `srv`, `model`, `rules`, `factors`).
- [`docs/runs/artifacts/own419-rule-b-100pct-2026-12-18/rules.json`](../runs/artifacts/own419-rule-b-100pct-2026-12-18/rules.json): output of the `rules` sub-command on F, per employment group and both SrV weightings. It holds the decomposition of the gap and, for rules a, b and c, the new target and the predicted finished-day share on Tuesday to Thursday (`d_tt_a`, `d_tt_b`, `d_tt_c`) and on all weekdays (`d_mf44_a`, `d_mf44_b`, `d_mf44_c`).

## Consequences and limits

- **Behaviour change in production:** the own-workplace targets, `employed_work` and the shift classes of PopulationSim change; it recomputes on the next production run.
- **Calibrated, not validated:** the finished-day shares are set against the SrV value they are compared with. Agreement within the SrV sampling error is therefore no independent evidence.
- **Three pre-registered bounds missed, accepted by the owner** (details in the manifests):
  - one marginal Monday/Friday PopulationSim cell in one district, a cell the rule does not change; F's own solve also missed that bound in a marginal cell;
  - the part-time gap including the absent, through the absence draw while the share among the present rose;
  - one apprentice PopulationSim cell in one district, in a group with few donor diaries.
- **The factors were measured on test state F, not on production.** Main has since moved part of the out-commuters to nearer workplaces (PR 841), and the replacement loss grows with commute distance (ADR-0255). So the measured loss is probably slightly too large for production, and full-time may land a little above SrV there. The absence cells of ADR-0270 change the number of present persons, not the rates among them. **Condition for keeping the factors:** re-measure them with `scripts/measure_own_work_target_transitions.py` on the first production-state run with both weekday-split switches **off**, and update the two tables if they move. The factors are defined against the unsplit target. On a run solved with the split, the Monday-to-Friday diary share is the mean of the split targets, so factors measured there would drift with every re-measurement. The script therefore refuses such a run, using the switches it records from the PopulationSim configuration. Both table headers repeated this condition.
- **Condition met (update of 2026-12-19):** the factors were re-measured on a production-state run of the merged code with both split switches off (run manifest [`own419-remeasure-prod-split-off-100pct-2026-12-18`](../runs/own419-remeasure-prod-split-off-100pct-2026-12-18.yml)). The full-time replacement loss fell, the part-time loss stayed within noise and the apprentice loss rose; the factors moved slightly, and the two tables now carry the production-state values. That the full-time drop comes from the shorter out-commutes of PR 841 is an expectation, not a finding: the two states differ by more than PR 841, with one seed each. Re-measure the same way after a change to commute distances, the home-office rule or the own-work targets.
- **Measured again on 2026-12-26** with the far commuter rule of [ADR-0292](ADR-0292-nobody-travels-to-a-workplace-beyond-200-km.md) on (run manifest [`far-commuter-factors-100pct-2026-12-26`](../runs/far-commuter-factors-100pct-2026-12-26.yml)); the two tables carry these values. The losses and the Tuesday-to-Thursday factors rise, because far commuters who stay at home no longer visit their workplace. The SrV rate covers such persons too, so the mean is the right target, but the correction spreads their missing visits over all persons of the group. The full-time factor nears the fixed upper limit. Where the transition cells of a group are withheld for disclosure, the loss is the net drop of its own-visit share, as for apprentices.
- One seed per run.

## Rejected options

- **(a) Gross up for the replacement loss only, unsplit:** rejected. It ignores the weekday head start and overshoots SrV on Tuesday to Thursday (`d_tt_a` above the SrV share in `rules.json`).
- **(c) One empirical calibration factor per group, unsplit:** rejected. It closes the Tuesday-to-Thursday gap by construction like b (`d_tt_c` equals the SrV share), but it also raises the Monday/Friday diaries (`d_mf44_c` above `d_mf44_b`), for which no reference exists, and it hides the two mechanisms behind one number.
- **Leave the targets as they are:** defensible, because the full-time gap lay within the SrV sampling error. Rejected by the owner in favour of rule b.
- **Apprentices: split both the work and the vocational-school targets by weekday:** not built. The apprentice work split alone met its main bound and moved the vocational-school days towards SrV.
