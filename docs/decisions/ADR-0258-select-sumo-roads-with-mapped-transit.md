# ADR-0258 · 2026-12-15 · Select SUMO roads and map transit with pt2matsim

## Decision

Keep the directed pt2matsim import with OSM enrichment as the production default (ADR-0234,
ADR-0235). Select the optional road builder with `road_network_builder: sumo`. Both builders
use the same cleaned OSM input, GTFS service day and public transport mapper. Neither the
input data nor the transit engine changes because the road builder changed. SUMO builds
roads. MATSim simulates the resulting scenario.

Keep the SUMO road identifiers, geometry and native junction features together. Use ordered,
directed OSM source evidence for road permissions, lane movements and timed speeds. Retain
bus-only links and the required rail infrastructure. Ordinary buses on mixed traffic roads
share the road link. Check the mapped routes themselves because artificial links can conceal
a missing permission or missing track. A mapped route alone does not model queue delays in
the schedule-based transit engine.

## Model assumptions

The Berlin variant uses the original [Berlin road predictors](https://github.com/matsim-scenarios/matsim-berlin/tree/a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2/src/main/java/org/matsim/prepare/network)
without retraining or local count adjustments. Regional transfer bias is explicitly accepted
for this option. Road class, speed, usable lanes and junction evidence must refer to the
same directed link. Do not apply a second class-based capacity or speed factor after model
application. The optional [HBS pass](https://github.com/matsim-scenarios/matsim-berlin/blob/a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2/Makefile#L207-L218)
can only reduce capacity on `residential` and `living_street`. Apply the existing car speed
cap once (ADR-0218). Restore the selected static speed after a supported temporary reduction.

## Evaluation

Compare the existing default, its enrichment-off control, native SUMO, and SUMO with Berlin
and HBS using identical inputs. Compare geography and directed source segments, since link
IDs differ across builders. Measure connectivity, permissions, transit routes, artificial
links, travel times, changes in lane queues and protected freight movements after cutting.
Report ambiguous or absent matches. Archived hotspots and observations are evaluation
inputs only. A successful import, schedule check or QSim run establishes technical behaviour.
Regional accuracy requires independent observations.

