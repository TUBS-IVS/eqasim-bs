# ADR-0247 · 2026-12-14 · Exchange dated Euro labels across household car age bands

## Status

Implemented and enabled by default on the strict, age-aware resident path for
[issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-26: with `fleet_euro_by_registration_year_enabled` on (production) the introduction year of
the model is no floor for the exchange any more ([ADR-0299](ADR-0299-euro-class-by-registration-year.md)).

## Context

[ADR-0246](ADR-0246-reconcile-household-euro-groups-with-kba.md) uses reviewed
KBA engine and emission-code evidence (B29) to reconcile simulated Euro
labels. It exchanges Euro classes only within an age band, then permits
exchanges of detailed Euro 6 substages across bands of the same stock.
The engine and age of a synthetic car can jointly support a label held by a
car in another band, leaving conflicts after this reconciliation.

## Decision

1. Keep the ADR-0246 engine selection and reconciliation as the reference
   and first pass. Add a second exchange over effective labels, using the
   Euro headline class or the detailed substage where available. Restrict it
   to exact, dated petrol and diesel B29 matches with reviewed groups. In a
   detailed inventory, keep generic Euro 6 labels fixed and leave their
   substage unknown. Perform the exchange before building the final HBEFA
   types and appending routing defaults.
2. Admit a changed label only if a single year falls within the final age
   band's window for the 2024 register, the selected engine's B26 support or
   admitted B28 offering years, and the same reviewed B29 code's documented
   interval. Extend B26 assignment-year proxies only with actual B28 offering
   years. Keep gaps between offering years and treat cutoffs as inclusive.
   The same year must also be at or after the model's introduction year for
   the headline class minus the existing one-year allowance. For Euro 6 this
   gives 2014. Apply this model convention to individual codes before
   pooling 6c with 6ab and 6e with 6d.
3. Use the existing grouped transport solver within each stock defined by
   district (Kreis), segment, powertrain and household economic status.
   Minimise the number of conflicting labels, then the number of moves,
   retaining the seeded order by vehicle ID. Score against the original B29
   groups. An unchanged B29-compatible label keeps its credit even if it
   fails the additional year test. Conflicts without an admissible label
   stay in the comparison population. Every changed destination must clear
   the year test, including the new labels of previously compatible donors.

## Rationale

The joint age-by-Euro table within each stock comes from the model's draw.
The input tables do not observe every cell. Allowing those cells to change
addresses technical conflicts while holding individual ages and engine
ratings and the stock's separate age and Euro totals fixed. A broader engine
reselection would also change the established stock and survey power choices
and would require a separate calibration decision.

Checking a common year for each raw code prevents the engine and proposed
label from qualifying in different years of the same age band. B26 and B28
dates describe engine support at year resolution. The year rule expresses
technical plausibility within the model and does not determine legal
registration dates.

## Consequences

Preserve the vehicle IDs, households, ages, engines and power ratings and
the counts of headline Euro classes, effective labels and HBEFA types per
stock. The age-by-Euro cells can change. The existing MATSim type vocabulary
and HBEFA factor crosswalk apply to the final packet.

The stage writes `household_report.json` with B29 coverage, before and after
conflicts, conflicts with no dated group, and moved labels by age band,
drive and source and destination group. The paired replay compares the same
vehicle IDs and reports the change to the full age-by-Euro table by stock.
Technical compatibility in this synthetic inventory does not establish
observed registration assignments or measured pollutant totals.

Set `fleet_euro_cross_age_enabled` to `false` to use the ADR-0246 assignment
without an extra report. The switch applies only where B29 is active.

## Evidence

The code separates [B29 scoring and dated eligibility](../../braunschweig/synthesis/vehicles/emission_evidence.py)
and applies the [grouped exchange and invariants](../../braunschweig/synthesis/vehicles/emission_assignment.py).
The [year-rule tests](../../tests/test_fleet_emissions.py),
[exchange tests](../../tests/test_emission_assignment.py) and
[household stage tests](../../tests/test_run_fleet_stage.py) cover shared
years, retained conflicts, valid changes for every moved car and type export.
The [13 December resident replay](../runs/fleet-kba-emissions-residents-2026-12-13.yml)
documents the earlier B29 comparison.
The [14 December paired replay](../runs/fleet-euro-cross-age-residents-2026-12-14.yml)
records the three fixed comparison populations, changes to the age-by-Euro
table and checks against the reviewed B29 reference.
