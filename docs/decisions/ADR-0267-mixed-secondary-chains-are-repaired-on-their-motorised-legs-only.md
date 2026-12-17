# ADR-0267 · 2026-12-17 · Mixed secondary chains are repaired on their motorised legs only

- **Status:** active
- **Who decided what:** the programme owner decided on 17 December 2026 to build the variant "strict" after seeing the
  table of the four measured arms. The measurement plan, with its guards and its gain rule, was fixed before the prototype
  ran. The code and this record were written by Claude (issue #818). It amends [ADR-0263](ADR-0263-secondary-chains-are-repaired-until-their-ends-connect.md)
  for one chain class. On the same day, after the replay of the simple form (tree 0527041b9), the owner decided that the
  phase two of D4 replaces the one-leg phase two of the first version of this rule (the simple form) in the same pull request. Later on 17 December 2026 the owner dropped the walk and
  bicycle fallback of a first version of D4 and kept the final phase two as an explicit exception to the speed criterion that
  had been fixed before its replay (see "Owner exception" below).

## Context

[ADR-0263](ADR-0263-secondary-chains-are-repaired-until-their-ends-connect.md) repairs every bounded chain that is infeasible
at its first draw: phase one redraws all legs, phase two sets the longest leg of the kept draw. A **mixed** chain has motorised
legs (car, car passenger, pt) next to walk or bicycle legs. For these chains both phases favour long walk and bicycle legs:

- A redraw of all legs keeps the draw that comes closest to closing the chain, and a draw with a long walk leg closes a gap
  more easily than one with a short walk leg.
- Phase two then takes the longest leg of the kept draw, which is such a walk leg in about a quarter of these chains (619 of 2,403 phase-two legs of mixed chains, summed over all leg modes of the control arm in `prototype/phase_two_legs_all.csv`), and sets it to an admissible value or
  to the nearest bound. The measurement shows walk legs of mixed chains stretched to tens of kilometres by this step
  ([run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml), row "Phase two today").

A person who walks that far is not what the chain's modes say; the gap between the fixed ends is carried by the legs that can
carry it.

## Decision

- **D1. In a mixed chain only the motorised legs are repaired.** Walk and bicycle legs keep their first draw in both phases.
  Phase one redraws the motorised legs only, with the chain's own generator as in ADR-0263 D4; phase two follows D4. A chain
  that is feasible at the first draw is not touched, and a chain of any other class (walk, non-motorised, motorised) is
  repaired on all its legs as before, phase two included. Implemented by `adjustable_legs_of` and `repair_chain_in_blocks` in
  `braunschweig/synthesis/locations/secondary_chainsolvers/chain_repair.py`; `plans.py` passes the rule from the config.
- **D2. The key is `secondary_chain_repair_mixed_chains`, values `motorised_legs` (default) and `all_legs`.** `all_legs` is the
  rule of ADR-0263 before this record and reproduces the committed hybrid arm bit for bit (reference check of the run
  manifest). The key is declared in `configure()` of the stage, so changing it recomputes the secondary location stage. It is not used with
  `secondary_chain_repair` set to `off`.
- **D3. The OFF value is `all_legs`.** The `chain_repair` block of the stage report (absent with `off`) names the rule in force and counts the chains repaired on their
  motorised legs only (`chains_repaired_on_motorised_legs`, `mixed_chains` in the `chain_repair` block). A mixed chain without a motorised leg (a mode outside the known sets) is repaired on all its legs and counted in `mixed_chains_without_motorised_leg`; the stage warns when that count is above 0. A chain with a mode outside the known sets next to a motorised leg (for example car and taxi) holds that leg fixed like a walk leg under `motorised_legs`; every chain with such a mode is counted under both rules in `chains_with_unknown_mode`, and the stage warns when that count is above 0.
- **D4. Phase two of a mixed chain under `motorised_legs` searches the motorised legs' cells before it clamps.** The first rule (fit the
  longest motorised leg, clamp it to the nearest bound when its cell holds no admissible length; the "simple form") put the
  whole remaining gap on one motorised leg, often one with a donor travel time of a few minutes; its replay (tree 0527041b9)
  showed desired lengths and implied speeds of those clamped legs far beyond any plausible trip ([run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml)). Phase two therefore:
  1. asks the motorised legs one after another, each once, by decreasing kept length (leg order on equal lengths), for a
     value of the leg's own layer cell inside its admissible interval (from the other kept legs and the gap). The first value
     sets that leg and ends phase two (outcome `longest_leg`). A cell without a value takes no random number, so the chain's
     generator stays deterministic;
  2. if no motorised leg's cell holds a value, clamps the one motorised leg with the longest donor travel time (ties: the
     longer kept leg, then leg order) to the nearest bound of its interval (outcome `clamped`): the same added length gives
     the lowest implied speed on the leg with the most travel time.

  **Limit of the clamp priority: it ignores the direction of the change.** When a motorised leg is itself longer than the
  other legs plus the gap, the leg with the longest donor travel time is still the one clamped, so it is lengthened instead
  of the over-long leg being shortened; "the same added length gives the lowest implied speed" holds only where length is
  added. Example (a probe of the final reviewer, not a table of the manifest): walk 300 m held, car A 50 km with 300 s, car B
  2 km with 1800 s, gap 0 gives `[300, 50000, 49700]` m under `motorised_legs`, against `[300, 2300, 2000]` m under
  `all_legs`. The priority changes the clamped leg in at most 18 chains of the replay (143 chains differ between the simple
  form and the final rule, minus the 125 that moved from clamped to fitted; an inference from the committed counts, not a
  table). A guard needs a new replay and an owner decision; it is an open point (manifest, row "Limits of the measurement").
  `tests/test_secondary_chain_repair.py` pins the behaviour as a known limit.

  Walk and bicycle legs are never asked and never changed, in phase two as in phase one (D1). `all_legs` and the chains of
  the other classes keep the one-leg phase two of ADR-0263 bit for bit. Implemented in `repair_chain`, `_fit_longest_leg` and
  `repair_chain_in_blocks` (`clamp_priority`, the legs' travel times passed by `plans._repaired_distances`). The stage report
  of a run under `motorised_legs` has no key for a walk or bicycle leg set by phase two, because there is none.

## Options measured

Four arms on the archived 100 % run, plan and guards fixed beforehand (prototype, the tree before the key existed); every arm
handles chains of the other classes and mixed chains that are feasible at the first draw exactly as today:

- `control`: today's rule (all legs redrawn, phase two on the longest leg).
- `minimal`: phase one as today, phase two on the longest motorised leg of the kept draw.
- `tiered`: first only the motorised legs redrawn; if no such draw closes the chain, today's phase one, then phase two on the
  longest motorised leg.
- `strict`: only the motorised legs redrawn, phase two on the longest motorised leg.

All three variants meet every guard of the plan (the rows of the design spec section 6.1) and show a gain on the desired
walk lengths by the rule fixed beforehand; `minimal` meets that rule through the walk kilometres only. The gain is largest
for `strict` on both measures, and `strict` has the most cells of the SrV 2023 comparison (share leaving the home municipality)
that move closer than `control`. The owner chose `strict`.
The figures are in the [run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml).

## Costs

Measured on the replay of the final code (tree 2728d1f11, with D4), against `all_legs` (run manifest, rows "Costs of the
rule").

- **Leisure W12 trip-length fit gets worse** (shop, other and escort improve). The rise is a regression and lies outside the
  solver-seed spread of one seed pair. The rule moves leisure legs into the shortest distance bands; eight of the nine band
  shares move closer to MiD, one moves away, and the cumulative excess above MiD still grows. Why leisure is the only
  purpose that loses is not established.
- **More chains are clamped**, mixed chains most: only the motorised legs can close the gap, so more chains reach the bound
  of their admissible interval. The overall share stays below the 5 % line of the plan.
- **Motorised legs get slightly longer** on average; the gap between placed and desired length does not grow for any mode.

## Rejected options

- `minimal` and `tiered`: their gain on the walk legs is smaller than that of `strict`, on both measures of the gain rule (manifest).
- **Phase two falls back to the walk and bicycle legs (superseded first version of D4, tree fe1645d73).** It asked the
  walk and bicycle legs' own cells after the motorised ones before it clamped. It met both criteria, but it fitted
  chains on a walk or bicycle leg, brought walk legs beyond the plan-check limit back and moved more cells of the SrV 2023
  comparison away than the final rule ([run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml)); it contradicts D1, and the owner dropped it on 17 December 2026.
- **Phase two on the longest motorised leg (the "simple form", tree 0527041b9; superseded by D4).** It fitted or clamped one
  motorised leg and put the remaining gap on it. D4 replaces it; the final rule differs from it in a
  few chains only and, measured against the criterion fixed beforehand, did not lower the speed tail (see "Owner exception";
  figures in the [run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml)).
- **No rule (keep `all_legs`).** It stays available as the OFF value, but the measured walk legs of mixed chains are the reason
  for this record.

## Owner exception (17 December 2026)

The speed criterion fixed before the replay of the first change required a changed phase two to lower both the clamped count
and the 99th percentile of the implied speed of the motorised legs of infeasible mixed chains, each below the simple form. The
final rule lowers the clamped count and does **not** lower that percentile (manifest, row "Outcome against the criteria"). The
owner kept the final rule as an explicit **exception to that criterion**, not as a met criterion. Reasons given to the owner: no
measurable harm against the simple form, fewer clamped chains, the rule is measured in full; the price is more code (the
candidate search and the clamp priority).

## Consequences

- The secondary location stage recomputes (new config key, new code path). No PopulationSim stage changes.
- **Limit.** Walk-only chains between far ends have no motorised leg; the rule cannot change them. Their distant fixed
  ends come from the primary-location models (commute and education distances, #359 and #279); neither issue names these
  walk legs yet. The walk legs beyond the plan-check limit fall but do not vanish (manifest).
- **Open limit: fast motorised legs remain.** Inside the repair they cannot be removed while walk and bicycle legs stay fixed;
  both attempts are measured (manifest, row "Fast motorised legs of mixed chains remain"). A plausibility check of the desired
  length against the donor travel time is an open point of issue #818 (analysis started 17 December 2026; nothing decided).
  It changes drawn distances, so it needs a new owner decision next to ADR-0207. It is not part of #359 or #279.
- One seed, one first placement pass, no MATSim run: the replay compares desired and placed lengths with committed references
  and does not validate the repaired lengths against observed chains.
- ASSUMPTION: the materiality line of 10 % for the gain rule was chosen before the run and is not a measured noise bound.
