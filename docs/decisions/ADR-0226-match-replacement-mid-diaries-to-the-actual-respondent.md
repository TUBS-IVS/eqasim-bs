# ADR-0226 · 2026-12-07 · Match replacement MiD diaries to the actual respondent

- **Status:** implemented on the diary-compatibility branch. Production-scale comparison evidence belongs to the run manifest.
- **Amends:** [ADR-0211](ADR-0211-students-lower-the-employed-target-and-get-their-own-education-entries.md) A1 for MiD diary eligibility. The selection rule runs before the existing student preference.
- **Relates to:** [ADR-0157](ADR-0157-adults-choose-their-education-location-among-all-education-facilities-by-distance.md) for education destination choice.

## Context

Weekend-to-weekday matching, ordinary diary correction and late chain repair can each substitute a travel day. A matched household member or a synthetic resident can already carry trips reported by another person. Matching on the intermediate person's profile can therefore attach a pupil's, apprentice's or student's education day to a resident whose profile routes education trips to adult provision. It can also transfer the observed driving of a private car to a resident who reported no licence.

## Decision

Require compatible educational role, age band and MiD employment class between the recipient's attributes and the original respondent who supplied the day. Keep pupil, apprentice, university student, other known main status and unknown status as distinct classes. Use age bands 0–5, 6–9, 10–13, 14–17, 18–19 and 20+. Use MiD licence answers 2 and 403 and the age floor of 16 to require a driver-free day. Only retained observed legs with `hvm_imp == 4` and `pkw_fmf` 1 or 3 establish private-car driving. A generated return carries no survey evidence. Keep originals, including their reported contradictions.

Apply the rule before the existing weighted draws. A weekend household needs distinct slots compatible with all members. Pair members who require driver-free diaries first within their compatibility class. If there is no feasible matched household, widen the individual search through the RegioStaR-7 settlement levels at the first nonempty step, within the broad region before crossing into the other broad region. Use the existing mobile or any-day pool for ordinary correction as its reason dictates. Stop donor preparation if a required compatible pool is exhausted.

Late repair takes eligible valid chains from actual observed MiD legs and retains the complete matched chain. Keep the existing first-key minimum, applied per class pool; a class pool smaller than twice the legacy minimum gets the pool-capped lower minimum, and the number of class pools and recipients this affects is logged as a rate. Log unmatched recipients by empty eligible pool, first-key shortfall or matcher failure. A recipient left unmatched has no trip rows.

The MiD production switch is `braunschweig.population.popsim.donor_match_education_role`, which controls all three paths. Explicit OFF restores legacy eligibility. The switch is cache-relevant in both executing stages. The education facility model continues to use the recipient's profile and can assign a genuine adult education day.

## Alternatives considered

- A one-way preference for student recipients leaves the reverse transfer possible and does not address the observed mismatch.
- Exact agreement on every MiD main status would divide donor pools using distinctions unrelated to the education roles in scope.
- Screening the final education-purpose rows cannot recover the whole-day travel, participation controls and household relationships that the replacement changed.

## Evidence

See the [plan-source documentation](../codebase/notes/popsim-plan-source-resolution.md#diary-compatibility-across-stages) for provenance and the [comparison manifest](../runs/mid-diary-compatibility-2026-12-07.yml) for the paired resident results and the independent review.
