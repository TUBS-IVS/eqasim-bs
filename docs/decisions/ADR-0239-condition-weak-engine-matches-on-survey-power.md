# ADR-0239 · 2026-12-13 · Condition weak engine matches on survey power

## Status

Enabled for household cars with HSN/TSN matching in [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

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

### Regional contrast at 100 kW

With `fleet_regional_power_enabled` under national power conditioning, use
MiD 2023 A7.2 for petrol and diesel. Retain the BEV and PHEV values for
comparison only under strict matching. The
[aggregate](../../eqasim-data/data/braunschweig/kba/derived/mid2023_regional_power.csv)
records the regional V2 source (PDF p. 287) and the
[Bund table](https://www.mobilitaet-in-deutschland.de/pdf/infas_Tabellen_MiD2023_7555_Bund.pdf#page=315).
Divide the sum of the last four printed percentages by the sum of all ten valid
classes. Rounding and nonresponse make the denominator vary by row. These M5
CATI/CAWI aggregates cannot establish effective household counts.

Use the ratio of regional to national odds of at least 100 kW once, on actual
variant kW within the national common support. Require informative national
weights and candidates on both sides. Preserve total supported mass. Keep
unsupported draws fixed and reuse the vehicle's draw on the supported mass.
This keeps the national bin spanning 100 kW intact as a source of weights.

Compare the proposed share with the national draw across all cars of that
drive with finite positive kW, including unchanged exact and model matches.
Accept the complete set of proposed records for that drive only if its absolute
percentage-point error falls. Otherwise keep the national draw. Log both shares,
the target and the eligible and changed counts. Preserve each national
`power_source` and match tier. The regional target can remain out of reach.
Disabling the regional switch skips the aggregate and preserves national draws.

### Plug-in power and matching

The [MiD question](https://www.mobilitaet-in-deutschland.de/pdf/infas_Erg%C3%A4nzendeStudienunterlagen_MiD2023_7555.pdf#page=8)
accepts PS or kW without asking which rating the respondent used. The same
[ID.3 GTX](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/vw/id3/1generation-facelift/335652/)
can have 89 kW rated and 210 kW maximum. For an
[E 300 e](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/mercedes-benz/e-klasse/214/352376/)
the combustion engine delivers 150 kW and the system 230 kW.

With `fleet_strict_engine_matching_enabled` (default), refine the technical
model-family key after the stock draw and require compatible catalogue fuels
for classified drives. Apply the same fuel mapping to the evaluation chart
and summary. When the catalogue uses a generic hybrid fuel for a variant
explicitly named PHEV or plug-in, exclude it from ordinary hybrid draws at
every tier. Do not silently relabel it as a verified plug-in. Keep broad
matches identifiable by tier. Exclude BEV
and PHEV from both MiD adjustments, including the pooled segment fallback.
The survey comparison describes reported power only.

Preserve `engine_power_kw` and PS. On exact family and fuel matches, join
[documented examples](../registry/data/plug_in_power_examples.yml) by HSN,
TSN, propulsion and catalogue kW. Attach `engine_power_basis` (rated for BEV,
combustion for PHEV), `peak_power_kw` (BEV maximum or PHEV combined system
power) and `peak_power_source` together. Never add the component peaks.
Leave the three attributes out of XML for every unsupported vehicle, including
routing placeholders. These descriptive fields leave MATSim vehicle types
and HBEFA attributes unchanged. The switch is independent of survey fitting.
Disabling it restores the prior matching, survey behaviour and output schema.

Log coverage and unknown counts separately by drive. The 100 kW count among
covered examples describes only those examples. The catalogue sample is
selective, and a type key alone does not establish model year or trim.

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
This check used district-level input and predates the regional contrast.
