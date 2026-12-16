# ADR-0252 · 2026-12-15 · Control completed school degrees by age in PopulationSim

## Decision

For [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) retain the existing
district school marginals. Add two person counts per decade from ages 20 through 69
in the production MiD Tier-3 catalogue. The switch is
`braunschweig.population.popsim.school_age_kreis_control`. Standalone configurations
without this switch keep their previous catalogue. Turning it off removes the ten
additional columns and the file dependency.

Use the published Zensus 2022 table 2000S-2038 counts in each district and age band.

| Count | Census cell | MiD bildung1 |
| --- | --- | --- |
| University or university of applied sciences entrance qualification | ABSCH-FHRABI | 4 |
| Other completed general school degree (Haupt-/Volksschule, Realschule or POS) | ABSCH-ALLG minus ABSCH-FHRABI | 2 or 3 |

## Reasons and consequences

Only 17 of 40 detailed POS cells are published. Both counts used here are available
in all 40 cells. A missing degree, current pupil status or unknown answer contributes
to neither group. Using counts also constrains how many people have completed school.
Publisher rounding and the distinct census and grid populations can prevent exact fit.
The additional margins share the school importance profile. Each district target
is divided across batches by its own age population. Placement swaps preserve the
extra controls. A missing or inconsistent source cell fails the run.

Assess the realised shares among completed degrees and the change in fit of all shared
controls on the same input population. The census margins used for fitting are
in-sample diagnostics. They cannot validate the constructed shift classes or the
transfer of SrV behaviour to Wolfsburg.
