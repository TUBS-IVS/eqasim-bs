# ADR-0278 · 2026-12-21 · Improve residual home cells within municipalities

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

## Amendment · Keep each square within its original error

The owner selected a third pass for residual demand. With
`braunschweig.home_residuals_allow_1km_overshoot` enabled (default), first run
both existing passes unchanged. The final pass can move a whole household
across a 1 km boundary within its municipality even when the move crosses
the target of a square. Keep the 100 m budgets and never empty an origin.

For each square, let `e` be actual residents minus the unrounded target before
any correction and `d` the net change across all passes. At both ends require
`abs(e + d) <= abs(e)`. For example, a square initially two people above its
target can give four in total if the receiving square and both 100 m cells
allow it. A square initially on target cannot give or receive a net transfer.
This can use some of the improvement from the second pass to fill more
100 m deficits. Recount against the original points after address assignment.

Turning just this flag off reproduces the earlier two-pass placement, including
the coordinates. Turning off `braunschweig.home_residuals` bypasses all passes.

## Limitations

The density estimate is a modelling assumption. Classified care sites do not
establish bed counts, resident status or individual travel behaviour. The final
address can differ from the donor building class and private household counts
can change within a municipality. There is no additional distance cutoff.
Rounded and redistributed age-band totals are a different reference and may
show larger local errors. These checks measure fit to the spatial controls.

## Grid lines and diagnostics

A clamped point can cross a grid line on projection. In EPSG:3035 use the
assigned census cell if the point lies inside or within 0.01 m of its closed
box. Recount moved households against their destination and other households
against the original cell with the same tolerance. Otherwise use the cell
containing the actual point. A point outside the destination fails the run.

Store displacement in metres in `home_cell_report.json` after verification.
Distances are straight lines between the original and final UTM points, one
per moved household. Count the moves above `braunschweig.home_residuals_long_move_m`
without a warning, because long moves are accepted. Warn when the share of moved
people with only an estimated cell point exceeds
`braunschweig.home_residuals_cell_only_warn_share`. Both bounds are monitoring
assumptions and limit no move. Their values and basis are in `configs/base_bs.yml`.

If the correction does not run, the log and the report name every reason. At
full sampling a run without any residual cell warns.

## Note (2026-12-31, updated 2027-01-01, issue #938)

The residual cells on the census-date cell file were mostly homes. With the setting of [ADR-0312](ADR-0312-population-of-private-households-behind-a-switch.md) on (production since 2027-01-01), the correction counts private residents only and few residual cells are left.
