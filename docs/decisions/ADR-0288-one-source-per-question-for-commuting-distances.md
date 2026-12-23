# ADR-0288 · 2026-12-23 · One source per question for commuting: register, MiD and SrV

- **Status:** accepted (owner's decision of 2026-12-23, issues #357 and #359). It sets references only: no parameter, no switch and
  no model result changes with it.
- **Amends:** [ADR-0102](ADR-0102-srv-2023-as-regional-distance-reference-for-primary-activities.md): the SrV work targets
  stand for commuting inside the region only in scope `intra` and variant `inter_zgb`; `all` and `inter` also contain commuters who
  leave the region. [ADR-0103](ADR-0103-decision-per-layer-after-srv-distance-baseline.md): the "build" verdict of layer 1. [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md),
  section "Decision 2026-09-06 on check 2": it narrows the reference of the long band to table W12; P13 is shown beside the register and
  decides nothing.
- **Numbering:** ADR-0288 was free on 2026-12-23 on all local and remote branches and in all open pull requests.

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
| How many of them travel to work on a working day? | regional MiD 2023 table volume (infas 7555) | SrV 2023 is the cross-check |
| How far do people commute inside the region? | SrV 2023 | none |

1. The second question is judged with one value for the whole region, for trips of 50 km and more and of 100 km and more. The MiD
   sample is too small for single districts.
2. Nothing is calibrated before the far commuters are measured on the next population. If a gap remains, the candidate lever is how
   often far commuters travel on the day, `keep_probability` in `braunschweig/synthesis/commute_day/state.py`. ADR-0104, section
   "Sensitivity 2026-09-06", found that the far threshold and the absent share do not move this band.

## Which MiD table answers the second question

- `mid2023_W12_triplength_by_purpose.csv`, row `Arbeit`: work trips of the reporting day. It is the yardstick. It counts trips, the model
  comparison counts persons; the way home carries the purpose of the trip before it (table volume, definition of
  "Hauptwegezweck"), so a commuter normally enters with both directions.
- `mid2023_P13.csv`, row `Gesamt`: persons by usual distance to the workplace. It describes the first question and is shown beside
  the register, it does not replace it.
- P38 is not a commuting reference: [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md), section
  "Resolution 2026-12-23".

## Rejected alternatives

- **The register for all three questions.** It has the largest count and the finest geography, but no commuting frequency: every
  employee would travel every day.
- **SrV for all three questions.** It is consistent with the targets inside the region, but it misses the trips above 100 km and
  under-observes far commuters (ADR-0102, Assumption 2).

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
- Limits of the MiD values: whole percents, reported or imputed distances, and no published confidence interval. The rule that calls a
  difference a gap is added to this record as a section of its own before the first measurement; until then no measured difference of
  the far commuters counts as a gap.
