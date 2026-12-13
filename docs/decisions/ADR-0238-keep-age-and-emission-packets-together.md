# ADR-0238 · 2026-12-13 · Keep household car age and emission records together

## Status

Accepted for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316), part 1b.
The household stage controls the operation with `fleet_area_age_enabled`.

## Context

The sampler already conditions age on income and draws Euro jointly with age.
It sometimes draws an additional Euro 6 substage. Intervening during that sequence
could change subsequent fuel draws. The MiD build year identifies neither the
registration date nor the Euro 6 substage. The existing income table and its
historical screening remain unchanged.

## Decision

Use the [MiD age contrasts](../registry/data/mid2023_age_by_area_holder.yml)
only as multiplicative changes to the realised age mix. Within each common
response universe divide the conditional age distribution by its parent.

* For geography compare segment × status × RegioStaR7 with segment × status.
* For holders compare fuel × segment × holder with fuel × segment. The parent
  correction drops segment from both distributions. Use the existing fine
  MiD propulsion mapping. The optional holder column distinguishes private,
  company and other. A missing column disables this correction.

Use the existing minimum of 30 units of vehicle weight per conditioning cell.
As an additional modelling and disclosure precaution require at least five
distinct responding households in **each** of the seven age bands for the
whole ratio. This is a conservative design choice. Unsupported corrections
fall back as a whole to their parent, then to a factor of one. No pseudocounts
or regional adjustments enter. Effective household support uses the sum of
vehicle weights within each source household before squaring.

### Resolution selected for the B1 extract

Hold out one fifth of sorted source households by seeded permutation before
filtering. For each nested comparison use only common support. Score the
ordered age distribution by the sum of squared cumulative probability errors
over six boundaries. Positive gain means the refinement reduces this ranked
probability score. Retain it when the lower endpoint of the paired 95% interval
exceeds zero. The interval uses 500 bootstrap resamples of holdout households,
with vehicle weights, conditional on the fitted training tables. Split and
resampling each start at seed 1234. Refit supported ratios on all responses.

| Refinement | Eligible holdout cars scored | Weight coverage | Effective households | Gain | 95% interval |
|---|---:|---:|---:|---:|---:|
| RegioStaR7 | 46,846 / 57,503 | 78.67% | 8,446 | −0.001157 | −0.002150 to 0.000015 |
| Holder within fuel | 16,548 / 18,766 | 90.86% | 2,572 | 0.025902 | 0.020404 to 0.030842 |
| Additional segment detail for holders | 14,890 / 18,704 | 82.77% | 2,406 | 0.000406 | −0.000336 to 0.001175 |

The builder retains **holder within fuel**. RegioStaR7 and additional segment
detail stay neutral in this release. Without holder information there is no
informative contrast. The comparison selects a resolution for a national
survey table. Transfer to synthetic households in the region remains an
assumption.

### Assignment

Between fleet sampling and HSN/TSN matching, fix Kreis, segment, powertrain
and economic status. Cross area and holder rows with the observed age bands.
Start from the independent count table multiplied by the supported ratios.
Scale the weighted matrix to the realised margins, using the existing IPF
loop with an absolute tolerance of 1e-10 cars and 1,000 iterations. Apply
Cox controlled rounding once. Refuse an empty, infeasible or unconverged fit
and any change to either integer margin.

Use BLAKE2b-128 on fields encoded individually as a four-byte big-endian
length followed by UTF-8 bytes. Prefix every key with `fleet_area_age`, schema
version 1 and the scenario seed. Key rounding by `round` and the four stock
keys above. Key the two 64-bit shuffle priorities by `shuffle`, synthetic
household ID and vehicle ID (including owner and slot). Sort by priority
within recipient rows and donor age bands, breaking ties by vehicle ID.
Keep the incoming order and the existing random stream.

## Consequences

Move the age band, its midpoint in years, Euro, any substage, type ID and
all four HBEFA attributes together. Recheck the effective concept against
the sampled size class. Vehicle identity, model, holder and fuel stay put.
Single cars, groups without variation and groups without an informative
contrast keep their original assignments. The log reports these shares.
The realised joint stock stays exact, while household exposure to particular
vintages can change. No regional validation or emission reduction is inferred.
