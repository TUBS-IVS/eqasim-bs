# ADR-0223 · 2026-12-10 · Regular work locations are a sink register beside the day assignment

- **Status:** active (work half of issue #203; the education half follows in a separate change).
- **Amendment 2026-12-30:** the register as a pure sink, read by `synthesis.output` alone, describes the switch `fleet_holder_first_enabled` off. With it on (production) the household vehicle stage also reads the register before the simulation, see [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md).
- **Numbering:** ADR-0223 was reserved for this feature on 2026-12-10.
- **Issue:** #203. **Feature record:** `regular_work_locations`. **Stage record:** `braunschweig.synthesis.regular_locations.stage`.
- **Who decided what:** the owner decided the rules below in chat on 2026-12-10 (answers 1 to 6 of the plan
  `docs/superpowers/plans/2026-12-10-regular-work-locations.md`, which is gitignored). Every number named here is a
  parameter set by this decision or a code constant; no figure of a run or a probe is quoted.
- **Numbers:** none. Evidence: run manifest `docs/runs/regular-work-locations-prod100-20261210.yml` (the figures live there).

## Context

The model assigns a work location only to what a person does on the model day. A resident with a home-office day, an
absence or no work trip on the surveyed day shows no workplace, although they have one. The commuter validation and
every later question about "who works where" (for example the size of one site) therefore see the persons who
travel on the day, not the persons who belong to the site. The work half of #203 asks for a regular work location per
person, kept apart from the day.

## Decision

- **D1. A register beside the day.** One row per resident (role holder or not) and per modelled in-commuter,
  holding ONE regular work location where the person has one (`work_role`, `fixed_workplace_state` and
  `work_resolution` say why a row has none). It is a sink: only `synthesis.output` requests the stage, no
  existing frame, trip, plan or random stream changes, and the switch `braunschweig.regular_locations.enabled`
  (default true) turns it off byte-identically.
- **D2. The physical site counts, not the legal employer.** The register carries the building, the pinned site, the
  zone and how precise the location is (building, municipality, district). A home-office or absent day leaves the
  regular location in place.
- **D3. The own-workplace trip fixes the day location.** A resident with a trip to the own workplace
  (MiD `W_ZWECK` 1) keeps the final day location (read only through the alias
  `synthesis.population.spatial.primary.locations`) as the regular location. Business-only visitors (`W_ZWECK` 2) and
  residents without a work trip enter the supplement.
- **D4. The supplement draws from the gravity OD residual of the whole cohort.** Per home zone the expected
  destination counts of all eligible persons, minus the fixed members, give residual weights; the supplement persons
  draw from them. Over-filled cells are not corrected and stay visible in the balance report. Inside the destination
  municipality the building weights minus the persons already present give residual building weights.
- **D5. In-commuters as modelled, never extrapolated.** The modelled in-commuters are taken over with their modelled
  workplace and count as already present in the building residual. They are not extrapolated to all external
  employees.
- **D6. Rates never mix residence groups.** Residents are synthesised and drawn; in-commuters are modelled. Reports
  take rates only inside one residence group (and Kreis); one sum of modelled persons per site is counts only.
- **D7. Parental leave and voluntary service get a site.** `P_TAET` 5 and 7 hold a post at a physical site they
  return to; they are role holders with their own role sources. A person flagged employed with a readable `P_TAET`
  outside the employed codes keeps the role and is counted as a status conflict.
- **D8. The fixed-workplace state comes from the MiD, by the attribute donor.** The source is `P_ARB_ENTF` code 996
  ("keine feste Arbeitsstaette"). The donor is the ATTRIBUTE donor (the person whose answers the resident's
  attributes were copied from, with the mirror donor for member-completion fillers), not the plan donor:
  `weekend_plan_match.reassign_weekend_plan_sources` and `diary_plan_match.reassign_diaryless_plan_sources`
  overwrite the plan donor after the attributes were fixed, so its answer would be paired with another person's
  `P_TAET`. A resident whose donor was not asked or gave no answer is imputed by a Bernoulli draw with the
  `P_GEW`-weighted share of "no fixed workplace" among the answering donors of the same cell, the cell being
  `P_TAET` crossed with the own-workplace day (donor: a MiD leg with `W_ZWECK` 1 in the trip table; resident: a
  trip with the own-workplace marker). Only donors with a weekday reporting day count (the model's weekday diary
  universe, because the residents' trips come from weekday diaries). Fallback chain, each level counted: a cell
  with fewer than `min_group_respondents` answering donors takes the share of its `P_TAET` code, a code with fewer
  or outside the employed codes (and a missing code) the overall share. The stratification by the own-workplace day
  is an owner decision of 2026-12-10: the 100 % run showed that among role holders whose donor answered, "no
  fixed workplace" depends strongly on whether the person has an own-workplace trip, and a share per `P_TAET`
  alone would give the imputed persons without such a trip a share between the two (figures: the run manifest).
  This is a deliberate deviation, decided by the owner on 2026-12-10, from the rule that variables of the
  home-office module are not transferred population-wide. The own-workplace trip wins over a no-fixed-workplace state (counted).
  "Works only at home" is not derived: no MiD code states it.

## ASSUMPTIONS

- **Imputation is missing at random within `P_TAET` x own-workplace day:** a resident whose donor was not asked or
  gave no answer has the no-fixed-workplace share of the answering weekday donors of the same cell. The
  own-workplace day is handled by the stratification (the 100 % run showed that it matters, run manifest
  `docs/runs/regular-work-locations-prod100-20261210.yml`); what remains is the assumption that, inside a cell, the
  persons outside the home-office module answer like those inside it, and that weekday donors describe the
  residents' weekday trips. No data in the repo tests that. Where the cell or the code has too few donors the
  fallback chain (cell, `P_TAET`, overall share) applies and every level is counted. The register marks every state
  `reported` or `imputed`, so the effect can be separated.
- `min_group_respondents` = 30: a cell with fewer answering weekday donors takes the share of its `P_TAET` code, a
  code with fewer the share over all answering employed weekday donors (fallbacks, each level counted). A parameter
  set here, not calibrated.
- `max_unresolved_share` = 0.01: warn from a third of it, raise above it. A bound set here, not a measured share.
- The thresholds of the guard against fixed persons off the OD cells (`MAX_FIXED_OFF_OD_SHARE`,
  `FIXED_OFF_OD_RAISE_SHARE` in `braunschweig.synthesis.regular_locations.work_allocation`) are parameters set here.
- No distance ranking in the supplement: the model day holds no commute trip for these persons, so destinations
  and buildings go to them in random order.
- `fixed_workplace_source: none` (a MiD-producer run without the P_ARB_ENTF answer) assumes every employed person has a fixed workplace. It does not serve non-MiD producers: the role classification needs `P_TAET` and the own-workplace marker, so those set `braunschweig.regular_locations.enabled: false`, as the ENTD fixture configs do.

## Rejected

- **Widening the candidate filter of `synthesis.population.spatial.primary.candidates`:** it moves the day draws and
  every random stream after it.
- **The two-pass random draw of the issue comment:** it still edits the day stage.
- **A hard building capacity:** building potentials are modelled, not observed; the residual makes buildings fill
  towards their weight without a cap.
- **Extrapolating in-commuters to all external employees:** decision D5.
- **The mode item `P_ARB_VM2_G` as the source:** a multiple-choice mode tick that a person with changing places can
  leave empty, so it under-reports; it is used only for one consistency count.
- **A PopulationSim re-run to carry the attribute:** the donor keys are already on the persons.
- **A second VerBindungen population on the register:** the supplement draws from the same anchored OD, so it would
  add a fit metric, not evidence; the allocation balance report covers the OD consistency.

## Consequences

- The register adds files and changes no existing output. The cache token of the register stage includes the digests
  of the MiD person file and of the MiD trip file (the trip file decides the donors' own-workplace day and so the
  imputation shares).
- Education is not covered. The register is built from per-purpose column blocks, so an education block is an
  addition of columns.
- Run evidence: run manifest `docs/runs/regular-work-locations-prod100-20261210.yml`. The feature stays `unvalidated`; the rule parameters
  are assumptions, and convergence of the allocation is not validation.
