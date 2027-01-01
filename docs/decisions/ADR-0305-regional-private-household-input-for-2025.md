# ADR-0305 · 2026-12-30 · Use a reviewed regional private-household input for 2025

## Status

Active for the separate 2025 configuration. The three census scale configurations remain unchanged.
The package was replaced and became production for the model year 2025 with [ADR-0314](ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md).

## Context

The annual estimates cover 113 municipalities. Their residual geographic uncertainty
prevents an unrestricted national release. The scenario needs a dated private population
and matching household, age and county controls.

## Decision

Use the five prepared files in [the release record](../../configs/releases/bs-2025.json)
together in `configs/overlays/bs_2025.yml` at 100%. The operator selects this
year explicitly. The scale overlays keep the same population definition at
1%, 25% and 100% (ADR-0070). ADR-0293 and ADR-0298 still apply to the census
runs. For 2025 use the CleanCensus 2022 extracts, private population and corrected
private rates described in the input review. Verify all five files, the
student adjustment and settings before starting synpp. A later year or a revised grid requires another
review. Retain the source status in the original import report.

## Rationale

The 35 revised internal assignments share a residential signal in cadastral data and
two OSM observations. The model preserves municipal totals. A sub-square-metre contact
and ten less certain cases retain their assignments. Three cells already assigned
in Saxony-Anhalt stay outside the region. The previous year's district shares predict
population more closely but do not supply joint age and household controls.

## Consequences

The private grid excludes about 19,010 residents outside private households.
A comparison against the census also changes year, reference grid and rates.
In the original experiment, switching the rate denominator and age split
raised employment targets from 527,162 to 535,755 before student adjustment.
Since [ADR-0314](ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md), the employment rate follows the change of
insured employees per resident since 2022, the degrees keep the rates of the census. Neither can validate commuting in 2025.

The digest of the review record identifies the input directory, batch work
directory and cache. Changing the digest changes the declared stage input
paths. This prevents a warm cache from serving results for the previous bundle.
For this first separate run disable all shared reads and writes. This lets
us attribute results to one complete cache with no unverified shared upstream
outputs. It deliberately gives up ADR-0036 reuse even for unrelated stages
such as freight routing (about three hours cold), OSM and GTFS. Restricting
isolation to the population stages would need a separate equivalence check.
Census runs retain normal sharing. Select `test_100pct.yml` to repeat them.

## Interim basis

The package `8354ed9ae5e3` of 2026-12-30 used the v10 census grid, whose control run missed three of ten conditions
([run record](../runs/popsim-cell-file-v10-100pct-2026-12-30.yml)). It tested the procedure. ADR-0314 replaced it, so do not
report its population as the 2025 result.

## Census basis

The [rebuilt input](../runs/bs-2025-cleancensus-2022.yml) uses the same national grids as
the census runs. Membership probabilities first reproduce municipal census household totals.
Only the relative change in national survey shares within age groups is then applied.
Fitting to the census households reduces the district household errors. Population errors increased slightly.
The trend itself is no proven gain: the change of the one-person share is off by 1.41 points with it and by 1.38 at
constant rates (115 districts). It stays because it is small and can be explained. Residents, ages and dwellings of a cell then
differ slightly from a calculation without the trend (108 residents in total). The owner accepted this exception on 2026-12-31.
The population up to the home was tested on 2027-01-01 (ADR-0314). Model outcomes beyond it still need a run.

## Evidence

For the earlier input, see [the original review](../runs/bs-2025-regional-input.yml) and
[its synthesis run](../runs/bs-2025-popsim-100pct-2026-12-30.yml). For the new input, see
[the preparation procedure](../population/DATA_LAYOUT.md#optional-annual-estimates).

## Note (2026-12-31, updated 2027-01-01, issue #938)

The census-date run applies the same resident rule since 2027-01-01, so that both years count private households only: [ADR-0312](ADR-0312-population-of-private-households-behind-a-switch.md).
