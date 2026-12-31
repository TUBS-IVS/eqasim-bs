# ADR-0250 · 2026-12-13 · Assign a holder to each household car and report registration exposure

## Status

Accepted for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316), part 1a.
This refines the household interpretation of the registration stock in ADR-0081.

**Amendment 2026-12-30:** the holder drawn after the car describes the switch `fleet_holder_first_enabled` off. With it on (production) the holder is drawn before the car, see [ADR-0303](ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md).

## Context

KBA places cars by registration. A car available at home can be registered elsewhere.
In the [SrV aggregate](../../eqasim-data/data/braunschweig/kba/derived/srv2023_holder.json),
67.68% of 997 active company cars and 5.52% of 10,665 active private cars report
registration elsewhere, weighted by household expansion factors. The question
does not identify a different district. A company car in the household survey
gives no evidence about the identity or exclusive access rights of a driver.

## Decision

When `fleet_holder_enabled` is enabled, call `apply_holder` after the existing
fleet draw and before age reassignment. Preserve every stock attribute, including
the original fuel and district. Keep `private`, `company` and `other` separate.
Do not infer a registration district, employment, a parking entitlement or a
driver restriction. The caller bypasses the operation entirely when disabled.

The [builder](../../scripts/build_mid_holder.py) reads restricted inputs offline.
It records survey versions, SHA-256 digests, exclusions, household comparisons
and model selection in the two aggregates. See the [MiD](../registry/data/mid2023_holder.yml)
and [SrV](../registry/data/srv2023_holder.yml) definitions for universes and weights.

1. Estimate the three national probabilities by propulsion, segment, economic
   status and RegioStaR7. Back off in reverse order to the national distribution.
   Require the existing MiD weight floor of 30. As additional modelling and
   disclosure safeguards use at least 30 distinct households and at least five
   contributing households per outcome. These are assumptions. Never fill
   sampling zeros with invented counts. Missing predictors can contribute only
   to parents that omit those predictors.
2. In SrV require at least 30 effective households after summing car weights
   within households. Reuse the raw household safeguards. Match exact home AGS
   to verified survey coverage. For each propulsion, consider stratum, then
   covered area type, then the pool of covered places. Remove accepted children
   before fitting each residual target. Boundary or thin contrasts go to the
   next parent. Retain the national odds if no supported regional cell remains.
3. Choose refinements on a deterministic one-in-five household holdout.
   Compare weighted multicategory Brier losses on common supported rows,
   against the last retained coarser estimate. Keep a refinement only when
   the 95% paired percentile interval from 500 household resamples lies below
   zero and effective holdout support reaches 30 households. The split,
   resample count and criterion are design choices. Refit on all eligible
   households after selection. The recorded comparisons support MiD propulsion,
   segment and status. Neither finer SrV geography nor an area term for
   registration showed a robust gain. Leaving each SrV stratum out in turn
   also failed to support transfer. Use pooled rates within coverage only.
4. For each disjoint regional group take MiD other probability `o` and
   `q = company / (private + company)`. By bisection shift all log odds of
   `q` by one intercept until the mean company probability weighted by
   `1 - o` matches the active SrV two-way share. Use one uniform variate per
   household slot. Assign other first, then company with mass `(1 - o) q'`,
   then private. This keeps even the sampled other assignments invariant
   under regional adjustment.
5. Encode the seed, `v1`, `fleet_holder`, household ID and stable household slot
   as UTF-8 strings, each preceded by a four-byte unsigned big-endian byte
   length. Use the first 53 SHA-256 bits divided by 2^53. The holdout uses
   the same encoding with `holdout` and survey household ID, reducing the first
   64 bits modulo five. The builder seed is 1234. No global or fleet random
   state is consumed.

## Consequences and checks

The offline builder logs a company-car comparison by five-digit residence AGS
using the [published regional MiD A6 rows](../registry/data/mid2023_regional_district_cars.yml).
Both shares use company divided by private plus company. SrV uses the first
three detailed vehicles with registration codes 1 or 2 and a known holder.
Each of these vehicles carries its household expansion weight. The Kish
effective sample size uses the sum of those vehicle weights within each
household. MiD reports rounded shares and all-holder vehicle bases, which are
shown separately from the SrV two-holder bases. MiD effective household counts
are unavailable. Each SrV row describes the surveyed municipalities in that
district. A district without eligible SrV cars, such as Wolfsburg, has a
missing SrV share and a missing gap. The comparison reports SrV minus MiD in
percentage points and does not enter the runtime aggregates or trigger a
second adjustment.

The output reports source levels, expected and sampled shares, unsupported
cells and company counts in one-car and multi-car households. Independent
draws can miss dependence among cars. The household counts are diagnostics.
Registration exposure sums SrV probabilities for sampled private and company
cars in covered places. The sum of cell standard errors times exposed car counts
bounds the standard error from the survey rates under household clustering.
It excludes simulation variation and broader survey design uncertainty.
Other holders and uncovered cars have no estimate. A warning above 10% national
fallback or unsupported regional coverage is a diagnostic assumption.

[Tests](../../tests/test_fleet_holder.py) check the weighted intercept, residual
support, survey denominators, unchanged stock and order-independent assignment.
This establishes mechanics. The enrichments have no behavioural validation.
