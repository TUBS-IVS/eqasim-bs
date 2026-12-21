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

## Amendment · Estimate counts before assigning building addresses

The first rule allowed one matching household per unused footprint. The
[paired check](../runs/home-residuals-2026-12-21.yml) showed that this placed
only 513 of about 8224 people. The owner prioritised person counts and asked
for the project's classified building inventory to inform address estimates.

1. Process higher targets first. Within each municipality first use the same
   1 km square, then allow moves from surplus to deficit squares. Take whole
   households in increasing EPSG:25832 distance to the cell's representative
   point, breaking ties by household ID. Round surplus and deficit to whole
   persons and leave at least one resident in every occupied origin. Check
   the source point and clip the receiving cell to the municipal polygon.
2. Use ALKIS residential buildings and the active building potentials release.
   Include explicit residential and mixed housing labels and the classified
   nursing homes. A public building or a hospital alone gives no such evidence.
   Match the source OI, never the independent numeric activity ID. Prefer the
   residential stock and subtract geometric overlaps from supplementary sites.
3. Estimate available people per building from local residents per square metre
   of modelled floor area in ordinary cells with households. Use footprint and
   LoD2 storeys, then classified floor area or one storey if height is missing.
   Subtract existing residents, apportion by intersecting footprint and round
   down. Choose the lowest resulting occupancy fraction that fits the household.
   Positive published dwelling counts cap additional ordinary households in
   the cell. Treat zero as missing evidence and keep care sites separate.
4. Use a point in the clipped footprint. A supplemental polygon without a
   residential ID keeps a null ID. When no plausible capacity remains, draw
   a reproducible point in the clipped cell outside mapped footprints, using
   a separate stream with the configured seed. If no such area remains, warn
   and draw in the clipped cell. Keep a null ID and log both cases separately.
5. Recount actual points. Require lower overall 100 m absolute error and no
   deterioration in any 100 m cell or 1 km square against adjusted population.
   Keep the solver keys and demographic attributes. Only the address and
   building ID change. Switching the correction off retains original placement.

## Limitations

The density estimate is a modelling assumption. Classified care sites do not
establish bed counts, resident status or individual travel behaviour. The final
address can differ from the donor building class and private household counts
can change within a municipality. There is no additional distance cutoff.
Rounded and redistributed age-band totals are a different reference and may
show larger local errors. These checks measure fit to the spatial controls.
