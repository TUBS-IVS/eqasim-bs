# ADR-0248 · 2026-12-14 · Exchange Euro labels and equal-power household car variants

## Status

Implemented and enabled by default on the eligible household path for
[issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-26: with `fleet_registered_proportions_enabled` on (production) an exchange only leads to
types that are common enough among the registered cars ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).

## Context

[ADR-0247](ADR-0247-exchange-dated-euro-labels-across-age-bands.md) exchanges
effective Euro labels while holding engine keys fixed. The paired replay
documents the conflicts that remain under that restriction. A model family
can have several catalogue variants at exactly the same rated power and
with the same fuel. A different variant can support a label in the car's
existing age band while preserving the fleet's fitted power distribution.

## Decision

1. Run the joint exchange after ADR-0247 for B29-covered petrol and diesel
   household cars. Set `fleet_euro_variant_exchange_enabled` to `true` by
   default and require the active B29 cross-age path. With the new switch
   off, the ADR-0247 result and its existing report are the baseline.
   Keep generic Euro 6 labels fixed when detailed substages are in use.
2. Keep the existing key available. Admit alternatives from the exact
   catalogue family for the car's make, model, segment and powertrain, with
   identical rated kW, identical actual fuel and positive age-specific stock
   prior. Reject incomplete catalogue PS or displacement before allocation.
   Match the B29 period source or allow an upgrade from `assignment`
   to better dated evidence. Preserve ADAC offers recorded in `power_source`
   by requiring an `_adac` suffix for the replacement whenever the original
   has it. This also protects an offer within the proxy period, where the
   B29 period source alone can still read `assignment`.
3. Use the existing grouped transport assignment within each stock
   (district, segment, powertrain and household economic status). Minimise
   the number of B29 conflicts first, the number of changed keys second and
   the number of changed effective Euro labels third. An unchanged, credited
   car keeps its B29 credit. Every car whose key or label changes must pass
   the existing `move_groups` common-year check for its final key, age band
   and effective label. This requirement also applies to previously
   compatible exchange partners. Keep the same covered vehicle IDs and
   prohibit new conflicts.
4. Where several replacement variants support the selected label, draw
   conditionally in proportion to their positive age-specific stock prior.
   Use the third variate of the seeded vehicle power draw. The fitted power
   factors cancel among variants at the same rated kW.

## Rationale

Holding each car's rated kW fixed preserves the MiD power classes and the
regional power margin. Preserving fuel and model family retains the earlier
household fleet choices. Minimising key changes limits the effect on the
catalogue assignments whenever a label exchange alone gives the same B29
result. The common-year rule from ADR-0247 keeps the evidence for the engine
and the proposed emissions label tied to the same year.

## Consequences

Vehicle and household IDs, age and age band, make and model, rated kW,
powertrain, `fuel_detail` and `kba_fuel_code` are invariant. The Euro headline,
effective label and HBEFA type inventories are conserved within each stock.
Age-by-Euro cells and counts for individual HSN/TSN keys can change. Cars
outside B29 coverage and routing placeholders keep their existing outputs.

When a key changes, HSN, TSN, displacement, catalogue PS, `catalogue_fuel`,
the dating suffix of `power_source`, `kba_fuel_source`, `kba_period_source`,
`kba_emission_stages` and `kba_emission_groups` can change with the selected
complete catalogue row and its derived B29 evidence. The final emission
status and code follow the selected key and label. With the same key, a
change is limited to the supported Euro and HBEFA type packet and its
associated emission status and code.

The `variant_exchange` section of `household_report.json` records conflicts
before and after this pass, changed keys and changed labels. B29 scoring
rules remain unchanged. The method establishes technical compatibility at
year resolution. Registration-level assignments and pollutant totals
require independent observations.

## Evidence

The [ADR-0247 paired resident replay](../runs/fleet-euro-cross-age-residents-2026-12-14.yml)
documents the fixed-engine baseline. The [ADR-0248 full resident replay](../runs/fleet-euro-variant-exchange-residents-2026-12-14.yml)
records fewer conflicts at unchanged B29 coverage, the catalogue and type
export checks, and byte identity with ADR-0247 when the new switch is off
at the measured commit. The assignment-proxy diagnostic and the wider
power ranges describe hypothetical limits on the same synthetic population.
The [feature registry](../registry/features/fleet_euro_variant_exchange.yml)
links the stage implementation and the synthetic stage case.
