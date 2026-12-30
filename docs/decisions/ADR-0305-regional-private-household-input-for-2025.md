# ADR-0305 · 2026-12-30 · Use a reviewed regional private-household input for 2025

## Status

Proposed for the full-region 100% configuration. Activation requires the input package on the run server and the reviewed change on main.

## Context

The annual estimates cover 113 municipalities. Their residual geographic uncertainty
prevents an unrestricted national release. The scenario needs a dated private population
and matching household, age and county controls.

## Decision

Use the five prepared files in [the release record](../../configs/releases/bs-2025.json)
together. Verify the input set before running synpp, isolate its caches and keep the
census-date inputs at smaller scales. A later year or a revised grid requires another
review. Retain the source status in the original import report.

## Rationale

The 35 revised internal assignments share a residential signal in cadastral data and
two OSM observations. The model preserves municipal totals. A sub-square-metre contact
and ten less certain cases retain their assignments. Three cells already assigned
in Saxony-Anhalt stay outside the region. The previous year's district shares predict
population more closely but do not supply joint age and household controls.

## Consequences

The private grid excludes about 19,043 residents outside private households. Comparisons
with smaller runs also reflect the different population definition and year. The receipt
and cache settings must accompany the input paths. To return to the census configuration,
restore the complete previous 100% overlay with its original cache and work paths.

## Evidence

See [the input review](../runs/bs-2025-regional-input.yml) and
[the preparation procedure](../population/DATA_LAYOUT.md#optional-annual-estimates).
