# ADR-0239 · 2026-12-13 · Condition weak engine matches on survey power

## Status

Implemented as an optional fleet enrichment for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316), pending household-stage wiring.

## Context

KBA supplies the model-family, propulsion and emissions composition of the household
fleet. Weak HSN/TSN matches currently sample variants uniformly from a broad brand,
segment or national catalogue pool. Catalogue frequencies describe available variants.
The MiD 2023 B1 Autos table provides a weighted survey distribution of reported engine
power that can refine weak matches where the two sources overlap.

## Decision

Build common 15, 65, 95, 130, 180 and 600 kW bin edges from the screening range and
fixed intermediate cut points. Bins are left-closed, and the final bin includes 600 kW.
Use MiD `A_KW` and the car weight `A_GEW`. Screen `A_PS` in metric horsepower and allow
a difference of up to 1 kW after conversion to account for rounding both inputs.
Release a bin locally only with at least 30 different households and weighted mass
of at least 30. Require a minimum of two such bins and 30 effective households for
a cell, using the sum of each household's car weights for its effective sample size.
These are modelling and local disclosure safeguards. Redistribution follows the MiD
usage agreement.

Fit power by segment. Use the segment-and-propulsion refinement where it improves the
ranked probability score in a fixed household holdout on common supported bins, with
the paired 95% household-bootstrap interval below zero. Refit retained cells on all
eligible cars. Keep the segment estimate for the remaining cells. Quantiles use
weighted inverse cumulative frequencies over supported observations at 5 kW precision.
The [data registry](../registry/data/mid2023_power.yml) records regeneration and provenance.

After fleet sampling, pass the aggregate to `attach_hsn_tsn(..., power_targets=...)`
when `fleet_power_conditioning_enabled`, the HSN/TSN attach and model brands are active.
Keep exact and model draws verbatim. For the other match tiers, require a compatible
fuel-specific pool and at least two bins shared with an informative target. Within
these bins, multiply the original uniform variant weights by the ratio of target bin
mass to available candidate mass, normalized on their shared bins. Valid candidates
outside the comparison keep their original share of the viable pool. Apply the same
check to the segment parent when a propulsion refinement is absent or unusable. When
neither applies, keep the legacy engine draw and record the reason in `power_source`.

The selected row provides kW, metric horsepower, displacement and both type keys.
The sample's propulsion, stock, age, Euro classification and HBEFA attributes are
preserved. Existing energy or emissions models need no change. The input row order
and the original HSN/TSN draw stream are preserved. The replacement draw hashes the
fleet seed, schema version, module, household ID and the existing vehicle ID using
length-prefixed UTF-8 fields and SHA-256. With the option off, omit the input and keep
the existing frame schema and draw sequence.

## Evidence and limits

The aggregate audit records the source fingerprint, eligible response base, excluded
observations and weighted holdout comparisons. Only 31.5% of the national Autos
records have usable paired power responses in the inspected release. MiD conditions
the compatible catalogue sample on this response base. Agreement with the regional
stock, simulation behaviour or emitted pollution requires separate evidence.

A local mechanics check used the real HSN/TSN catalogue, the regenerated MiD targets
and 3,200 synthetic cars from the eight districts. It found 394 weak matches, with
targets applied to 369 and 367 engine records changed. The 379 weak matches with a
comparable target had 5.2% mean uncovered target mass and 99.7% mean candidate
coverage. The 180–600 kW bin was the most frequently uncovered target bin
(65 vehicles). Every changed row belonged to the compatible catalogue pool. With
conditioning off, the complete vehicle CSV matched the baseline byte-for-byte.
The check used district-level input. Production-stage wiring is pending.
