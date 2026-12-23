# ADR-0288 · 2026-12-23 · One source per question for commuting: register, MiD and SrV

- **Status:** accepted (owner's decision of 2026-12-23, issues #357 and #359). It sets references only: no parameter, no switch and
  no model result changes with it.
- **Amends:** [ADR-0102](ADR-0102-srv-2023-as-regional-distance-reference-for-primary-activities.md): the SrV work targets
  stand for commuting inside the region only in scope `intra` and variant `inter_zgb`; `all` and `inter` also contain commuters who
  leave the region. [ADR-0103](ADR-0103-decision-per-layer-after-srv-distance-baseline.md): the "build" verdict of layer 1. [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md),
  section "Decision 2026-09-06 on check 2": it narrows the reference of the long band to table W12; P13 is shown beside the register and
  decides nothing.
- **Numbering:** ADR-0288 was free on 2026-12-23 on all local and remote branches and in all open pull requests.
- **Amended on 2026-12-23** (owner's decision, #357): the yardstick for 50 to 100 km is SrV, not MiD. See the section "Yardstick and gap
  rule for far commuters"; the text below is adapted to it.

## Context

Three sources describe commuting out of the region and give different shares
([comparison](../runs/srv-distance-reference-prep-2026-12-22.yml)). They answer different questions. The BA register counts where
employees work, not whether they travel on a given day. The two surveys observe a day, and SrV holds no valid trip above 100 km
(data record [srv2023_outbound_commute_share](../registry/data/srv2023_outbound_commute_share.yml)). Taking one of them for every
question builds the error of that source into the model.

## Decision

| Question | Governing source | Role of the others |
|---|---|---|
| How many residents work outside the region, and where? | BA commuter register, with the destination municipality from VerBindungen (as today) | none |
| How many of them travel to work on a working day? | from 50 to 100 km SrV 2023; from 100 km the regional MiD 2023 table volume (infas 7555) | the other survey is the cross-check |
| How far do people commute inside the region? | SrV 2023 | none |

1. The second question is judged with one value for the whole region, for commutes of 50 to 100 km and of 100 km and more. The
   samples are too small for single districts.
2. Nothing is calibrated before the far commuters are measured on the next population. Which lever comes first if a gap remains is stated in the
   section "Yardstick and gap rule for far commuters".

## Which MiD table is used for the second question

- `mid2023_W12_triplength_by_purpose.csv`, row `Arbeit`: work trips of the reporting day. It is the yardstick from
  100 km. It counts trips, the model comparison counts persons; the way home carries the purpose of the trip before it, in a chain the
  purpose of highest rank (table volume, definition of "Hauptwegezweck"), so a commuter normally enters with both directions.
- `mid2023_P13.csv`, row `Gesamt`: persons by usual distance to the workplace. It describes the first question and is shown beside
  the register, it does not replace it.
- P38 is not a commuting reference: [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md), section
  "Resolution 2026-12-23".

## Yardstick and gap rule for far commuters

Owner's decision of 2026-12-23, fixed before the measurement on the final population. It is not blind: the value of the December
population was known ([run](../runs/far-commuter-day-rule-2026-12-23.yml), above every range below for 50 to 100 km).

Compared is the share among the persons who commute on the simulated day: `commute_by_kreis.csv`, row `zgb`, scope `all`.

| Commute | Yardstick | No gap | Undecidable | Gap |
|---|---|---|---|---|
| 50 to 100 km | SrV 2023, person, home to work: 4.3 % | 3.5 % to 5.2 % | 2.0 % to below 3.5 % | below 2.0 % or above 5.2 % |
| 100 km and more | MiD W12, row `Arbeit`: 1 % | 0.1 % to 2.3 % | none | below 0.1 % or above 2.3 % |

- **Source of the ranges:** [run manifest](../runs/commute-band-yardstick-2026-12-23.yml) with the method, the counts and the assumptions.
  The SrV range is a 95 % interval over households. The W12 range adds rounding to a 95 % interval and rests on two ASSUMPTIONS (trips per
  commuter, design effect).
- **Why SrV from 50 to 100 km:** it measures what the model comparison measures, the routed way from home to work per person, on more
  persons of the region than the MiD tables.
- **Why not W12 there:** it counts single trips, and a stop splits a commute. The effect is small, though: in the national MiD file the
  stops explain only a minor part of the difference between the two surveys (same manifest). Rounding, sampling or a real difference
  between the surveys explain the rest.
- **Why an undecidable zone:** W12 prints 2 % for this band. A model value between the two surveys contradicts neither of them clearly.
- **Limits of SrV:** Wolfsburg is not surveyed, the days are Tuesday to Thursday, and no trip above 100 km has a valid routed length.
  ADR-0102, Assumption 2, expects that SrV misses long trips; the true share can lie above the SrV value.
- **If there is a gap from 50 to 100 km:** examine the number of commuters in the register flows first, then the placement of the
  workplaces, then the conversion from straight-line to routed distance. `keep_probability`
  (`braunschweig/synthesis/commute_day/state.py`) comes last: the December run shows that workers of this band already travel about as
  much less often than the others as MiD reports ([model](../runs/artifacts/far-commuter-day-rule-2026-12-23/day_by_distance.csv),
  [MiD](../../eqasim-data/data/braunschweig/mid/mid2023_workday_location_by_commute_distance.csv)). The far threshold and the absent share do not
  move this band (ADR-0104, "Sensitivity 2026-09-06").

## Rejected alternatives

- **W12 for both bands** (this record until its amendment): see "Why not W12 there".

- **The register for all three questions.** It has the largest count and the finest geography, but no commuting frequency: every
  employee would travel every day.
- **SrV for all three questions.** It is consistent with the targets inside the region, but it has no valid length above 100 km.

## Consequences

- Commuting inside the region has two parts in `braunschweig.analysis.synthesis.commute_distance_by_kreis`: scope `intra` (work in the
  home municipality) and the variant `inter_zgb` (work in another municipality of the region). Both are judged with the existing rule of
  [ADR-0103](ADR-0103-decision-per-layer-after-srv-distance-baseline.md). For `inter_zgb` this is new: until now it was a diagnostic
  that entered no decision. The rule and its threshold stay as they are. The stage writes its result to the sensitivity section, not to
  the `work` decisions, so it has to be read there. This is not a pre-registration: the results of this variant for
  [September](../runs/srv-primary-distance-baseline-2026-09-04.yml) and
  [November](../runs/artifacts/popsim-full-rerun-20261120/srv/new/srv_distance_summary.md) were known, no gap in either.
- The scopes `all` and `inter` also contain commuters who leave the region. The stage still computes their verdicts, but they no longer
  trigger a calibration. This replaces the "build" verdict of ADR-0103 for layer 1 (#359), which rests on `inter` and `all`, until the next
  measurement.
- The measurement waits for the next population, built with the shared-out register flows
  ([ADR-0287](ADR-0287-pooled-commuter-flows-are-shared-out.md)). Both change the number of far commuters.
- Limits of the MiD values: whole percents, reported or imputed distances, and no published confidence interval.
