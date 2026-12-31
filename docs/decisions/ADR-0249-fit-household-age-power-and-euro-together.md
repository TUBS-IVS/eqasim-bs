# ADR-0249 · 2026-12-14 · Fit household engine variants, age and Euro class together

## Status

Implemented and enabled by default on the eligible household path for
[issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-26: with `fleet_registered_proportions_enabled` on (production) an exchange only leads to
types and ages that are common enough among the registered cars ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).

## Context

[ADR-0248](ADR-0248-exchange-euro-labels-and-equal-power-variants.md)
holds each car's age and rated kW fixed. A family may only support a
needed Euro class in another age band or with a different engine. The
MiD controls describe counts by age and power class. Several assignments
of cars to these cells can therefore meet the same controls.

## Decision

Apply `fleet_joint_age_power_euro_enabled` after the active ADR-0248
exchange and before the final B29 audit. Switching it off retains the
ADR-0248 inventory and report. Use the existing B29 scoring rules and
vehicle coverage in both arms. Restrict changes to covered petrol and
diesel cars. Keep generic Euro 6 fixed when detailed substages are in use.

Solve a small integer allocation for each stock defined by district,
segment, powertrain and household economic status. Each allocation uses
three inventories.

- Each car keeps its household, make, model, segment, powertrain and actual
  fuel. Keep the date evidence restrictions of ADR-0248, including offers
  recorded by ADAC within an assignment period.
- Within each stock, area type and holder type, conserve the realised joint
  counts of age band and MiD power class. The class boundaries are 65, 100,
  130 and 180 kW. This also fixes the regional share at or above 100 kW.
- Within each stock, conserve effective Euro labels including substages.
  Transfer each label with its complete HBEFA vehicle type.

The original allocation remains feasible. An alternative requires an
exact catalogue family, positive stock weight for the destination age
band and one year consistent with the engine, code and introduction
rules. Only a retained assignment may be in conflict. Minimise the
number of conflicts first and the number of cars changed second.
Weight each retained conflict by one more than the stock size so that
no reduction in moves can outweigh one conflict. Verify integer counts
and all three margins before applying the solution.

Use seeded vehicle order to allocate moves. Within a selected combination,
draw a complete engine record in proportion to its age-specific stock
weight, using the fourth variate of the vehicle power draw. Use the
existing age midpoint for the new band. Rebuild the B29 evidence for the
resulting inventory. Record conflicts, changes of age band, rated kW and
label, and the number of affected cars in `joint_age_power_euro` in
`household_report.json`.

## Consequences

The [paired household replay](../runs/fleet-joint-age-power-euro-residents-2026-12-14.yml)
measures technical consistency, MiD power errors and export compatibility.
Counts by individual HSN/TSN, exact rated kW, model by age and age by Euro
can change. Report both regional and city errors because the mean within
a power class can move in either direction.

A zero count would require stronger source evidence or changes to the
conserved populations or labels. In particular the reviewed B29 mapping
cannot credit Euro 1, Euro 2 or the residual category. Keep these cases
visible. Keep cars outside B29 coverage, including the oldest age bands in
this replay, separate from both conflicts and successful matches. Avoid
inferring a registration year from the assigned Euro class. Individual
registrations and pollutant totals require independent validation.
