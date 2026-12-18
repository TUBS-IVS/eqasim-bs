# ADR-0270 · 2026-12-18 · Adopt #419 test state F and the employment absence cells in production

- **Status:** active
- **Who decided what:** the owner decided in chat on 2026-12-18 to switch on in production everything of the #419 work that passed its tests ("mit allen den Sachen die gefunzt haben"), accepting that PopulationSim recomputes. The configuration change and this record were written by Claude.
- **Numbering:** ADR-0270 is the next free id; checked on 2026-12-18 across all remote and local branches and the open pull requests (the highest id taken is ADR-0269).
- **Issue:** #419.
- **Numbers:** every figure is a model output or an SrV observation recorded in the run manifest named under Evidence; none is stated here.

## Context

Issue #419: on Tuesday to Thursday too few employed residents visit their own workplace in the model compared with SrV 2023. The #419 work built a chain of test states on the project server; F was the best measured one. Its code reached main with PR #839, all its switches off. A further rule, the general day absence drawn by employment status, was tested on F (PR #840).

## Decision

Switch on in `configs/base_bs.yml`:

1. `braunschweig.population.popsim.own_work_by_status_kreis_control: "on"`: the PopulationSim control of workplace visits by employment status (feature record `participation_universe_controls`).
2. `commute_day_prefer_day_profile: true` and `commute_day_deprioritise_single_no: true`: the two day preferences of the home-office replacement (feature record `commute_day_day_preferences`).
3. `day_absence_joint_far_enabled: true`: far commuters reserve their slots in the general day absence (same record).
4. `day_absence_employment_cells_enabled: true`: adults who are not students drawn into the day absence by employment status (feature record `day_absence_employment_cells`).

The VerBindungen external-destination switch is not part of this decision; it was removed from F and is measured separately.

## Evidence

- Run manifest [`docs/runs/own419-absence-by-employment-100pct-2026-12-18.yml`](../runs/own419-absence-by-employment-100pct-2026-12-18.yml): F against F plus the employment cells (100 % residents, seed 1234), all four acceptance points passed, F's guards hold; it also records F's own numbers in the comparison group.
- The measurements of the earlier test states (D, E, F) live in the protected archives on the project server; they are not committed as run manifests.

## Consequences and limits

- **Behaviour change in production:** the synthetic population, the home-office replacement and the day absence change; PopulationSim recomputes on the next production run (owner: acceptable).
- **Known limits, accepted:**
  - The four-group comparison of 2026-12-16 ([summary](../runs/artifacts/own-work-four-status-100pct-2026-12-16/summary.md)) recommended keeping the PopulationSim control off: marginal employment moved further from SrV than without the control, and the gain in own-workplace visits came almost entirely from fewer business-only days. The owner adopts the control anyway, as part of F.
  - Marginal employment and apprentices move away from SrV under the employment absence cells (run manifest, notes).
- One seed; a measurement against SrV, not a validation.

## Rejected options

- **Keep everything off until a production-scale validation run:** rejected by the owner; the model is under development, and the measured states are the best available.
- **Adopt only F without the employment absence cells:** rejected; the cells passed all four acceptance points.
