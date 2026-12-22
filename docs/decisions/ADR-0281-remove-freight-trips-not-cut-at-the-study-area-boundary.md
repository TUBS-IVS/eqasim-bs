# ADR-0281 · 2026-12-22 · Remove freight trips the extraction tool did not cut at the study-area boundary

- **Status:** accepted (owner's request in the session of 2026-12-22).
- **Numbering:** drafted as ADR-0280 and renumbered in review, because another local branch took 0280 on the same day.
  ADR-0281 was free on all local and remote branches on 2026-12-22.
- **Code:** `braunschweig/freight/trips.py` (`boundary_link_midpoints`, `uncut_trips`, `execute`).

## Context

In the 100 % run `prod100_cold_20261205` some freight agents were still on a walk leg when the simulation ended. Their
planned walks were hundreds of kilometres long. MATSim plans an access and an egress walk between an activity and its link, and
one end of these trips lay far outside the simulated network.

The cause is in MATSim's `ExtractRelevantFreightTrips` (contrib build 2026.0-2026w12, read from its byte code):

- It cuts an incoming, outgoing or transit route at the links that cross the study-area boundary, i.e. have exactly one
  node inside. The cut end becomes the midpoint of the crossed link.
- MATSim's router leaves the start and the end link out of the route. If the inner end of a trip lies on a crossing
  link itself, the route has no crossing link.
- The tool then keeps the first (incoming) or last (outgoing) route link without a message, however far away it is.

The current MATSim source has the same fallback, so a version update does not fix it. It places a cut end on the inner
node of the crossed link instead of its midpoint, though. The check below therefore holds for the pinned build only and
has to be adapted with such an update. Until then the limit in decision 4 stops the run.

## Decision

1. `braunschweig.freight.trips` recognises such a trip exactly: its cut end is not the midpoint of a crossing link
   (tolerance 1 m for rounding). The crossing links come from the network and the polygon the tool used.
2. These trips are removed. Without a crossing link the route stays outside the study area, so a correct cut would
   leave only a part of the one link at the inner end.
3. The stage logs the count and share per category and writes `freight_trips_report.json` with the removed person ids.
4. It fails when more than `freight_uncut_trip_maximum_share` (default 0.01) of a category is not cut. The default is an
   ASSUMPTION, a guard at a few times the measured shares. A higher share means another CRS, network or tool version.

## Rejected alternatives

- **A distance threshold to the study area.** It needs a tuned value, and correct cut ends lie outside as well,
  because long links cross the boundary. The midpoint test separates the two groups without a parameter.
- **Moving the end to the boundary instead of removing the trip.** The start and the end would then lie on the same link.
- **Patching the MATSim tool.** The extraction deliberately runs the published tool unmodified (ADR-0030, ADR-0148).
- **Checking inside `braunschweig.freight.extraction`.** Every edit there repeats the hour-long routing.

## Consequences

- Fewer than one in a thousand trips are removed at 100 %. The other rows are unchanged.
- The cache of `freight.trips` and of everything after it (`matsim.simulation.prepare`, the simulation) is recomputed.
  The extraction itself is not.
- Below 100 % sampling the drawn freight sample changes, because `_inject_freight` draws one random number per row.
- No simulation has run with this change yet.

## Evidence

Run manifest `docs/runs/freight-uncut-trips-prod100-2026-12-22.yml`: number of removed trips, distances of the cut ends
to the midpoints and to the study area, and the walks in the simulated plans.
