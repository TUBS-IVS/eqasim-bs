# ADR-0245 · 2026-12-13 · Balance engine classes by drive and age

## Status

Enabled with age-aware model matching for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-26: with `fleet_registered_proportions_enabled` on (production) a class gets at most a
fixed multiple of its registered share ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).

## Context

The [previous resident run](../runs/fleet-adac-residents-2026-12-13.yml)
overestimated mean power for both petrol and diesel cars aged five to 19.
Segment-specific fits leave residual differences when a model offers engines
in only one class, sparse survey cells pool ages or the KBA segment mix differs
from the national survey. A catalogue date cannot resolve these differences.

## Decision

With `fleet_power_age_margins_enabled`, use the existing MiD B1 and regional
A7.2 controls. Preserve vehicle counts, ages, models, fuels, catalogue rows
and random streams. Keep the prior selection for weak matches, missing periods,
stock-only segments and electrified vehicles.

1. Add drive and age rows to [B26](../registry/data/fleet_model_age.yml) by
   pooling B1 observations across segments before applying the household and
   weight screens of ADR-0239. Use the existing cuts at 65, 100, 130 and
   180 kW. Store the A_GEW-weighted mean kW for each supported segment,
   drive and age cell across valid responses, including cars in thin classes.
   Keep the earlier class shares and B25 unchanged.
2. Start from the ADR-0242 segment fit. Apply the same bounded proportional
   fitting to exact, dated families with a survey target across segments of
   one age and drive. Weight rows by represented vehicles. Single-class
   families contribute to the totals. A zero in the new survey margin leaves
   that class's probability in place. Preserve structural zeros and KBA stock
   ratios within classes. Retain the segment fit if an age margin is missing.
3. Limit the pooled adjustment wherever the segment has a supported age
   cell. For its participating cars compute the expected means before
   and after the proposal, weighting each family by its size. Interpolate
   between the two distributions by the fraction of that change needed
   to reach the segment survey mean, clipped to [0, 1]. This prevents
   moving the expected mean away from or past that reference in this step.
   A segment with only an all-age target receives the pooled adjustment
   without a mean constraint.
4. When regional conditioning is active, fit a paired proposal over the two
   classes below and at or above 100 kW by drive. Include the other vehicles
   at their proposed power and unsupported probability mass as fixed counts.
   Use expected KBA stock counts for stock-only families whose final
   engine has yet to be drawn.
   This replaces the national-to-regional odds shift for the adjusted
   families. The existing full-stock comparison only accepts a proposal
   that moves the realised share closer to the published regional value.
5. Disabling the flag skips these adjustments and accepts earlier B26 files.
   Enabling it with an outdated file reports the rebuild command.

## Consequences

The national age margins and the rounded regional threshold can conflict.
Preserving family totals can also prevent exact agreement. The regional step
and random sampling can change realised segment means. Class shares can move
even where mean power is stable. Check both resolutions
in the [paired resident replay](../runs/fleet-power-age-margins-residents-2026-12-13.yml).
The comparison measures calibration on the same survey. Within-class power,
the existing dates and the transfer of national distributions to Braunschweig
remain sources of uncertainty.
