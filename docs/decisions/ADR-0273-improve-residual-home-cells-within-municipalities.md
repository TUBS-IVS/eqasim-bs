# ADR-0273 · 2026-12-21 · Improve residual home cells within municipalities

- **Status:** accepted for typed full-population placement.
- **Decision:** the owner permits a whole household to move within its municipality only when spatial population fit improves.

## Context

ADR-0204 keeps large household-less cells and small cells lacking a recipient in
their square in the person controls. A cell with zero households cannot receive
a household from PopulationSim. Raising the redistribution threshold still
leaves these addresses empty.

## Decision

With the ADR-0204 move enabled and sampling at 100%, apply
`braunschweig.home_residuals` (default true) after typed home assignment.
Use adjusted 100 m population before rounding. Compare the number of people
at actual home points with each cell target and the sum of those targets
in each 1 km square. A receiving cell has zero adjusted households, no
original synthetic household and either reaches the configured ADR-0204
threshold or has no original household in its square.

For each unused residential footprint in stable cell and building order,
choose the nearest eligible household in EPSG:25832, breaking ties by household ID.
Require the same municipality, compatible building class and enough surplus
and deficit for every member, on both grids when crossing squares. Keep
PopulationSim keys for provenance. Only the address and building ID change.
Setting the switch to false retains the original placement.

## Limitations

One household per previously unused real footprint is a conservative assumption.
Use the existing height rule for type, with the low-rise fallback when height
is missing. Never infer beds or institutional behaviour. Actual household totals
at individual addresses can diverge from private household controls.
Rounded age-band targets differ from the adjusted population and can have
larger errors in individual cells. The [paired check](../runs/home-residuals-2026-12-21.yml)
records both comparisons. This is a placement correction, without independent
validation of travel behaviour.
