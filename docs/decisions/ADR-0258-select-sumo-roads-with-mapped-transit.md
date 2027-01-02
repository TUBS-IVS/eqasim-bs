# ADR-0258 · 2026-12-15 · Select SUMO roads and map transit with pt2matsim

Since 2 January 2027 production uses the SUMO roads ([ADR-0321](ADR-0321-production-builds-its-roads-with-sumo-and-the-berlin-models.md)). The rest of this record stands.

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

Braunschweig routes bicycle trips using a distance factor and a fixed speed. Keep cycling
links through the SUMO import, junction feature calculation, parameter prediction and transit
composition. By default omit links serving only `bike` at export and remove the nodes they
orphan. Set `sumo_drop_bike_only_links: false` to retain the complete graph. This preserves
mixed-use links and the model inputs used for speed and capacity.

Use the import-local `sumo_fast_network_cleaner` by default. MATSim still constructs
the graph encoding turn restrictions. On that graph, compute strongly connected
components once per pass and preserve MATSim's link-count and tie-breaking rules.
The stock cleaner can repeat a full traversal for each one-way link between components.
Keep the original JAR path available for comparison. Restrict the replacement to the
SUMO conversion JVM and recheck equivalence when upgrading MATSim.

The SUMO builder can run netconvert alongside the independent pt2matsim OSM
conversion. Wait for both before starting the next JVM. Share the parsed OSM
snapshot only within one stage execution and use faster compression for
temporary files. Keep this choice under `sumo_optimize_io` so serial operation
remains available independently of the turn-aware cleaner.

Use the same configurable directed bus reachability precheck for both road
builders. Skip only searches where a path would contradict reachability from
or to the selected hub. Keep the original mapper main class and a single JAR.
The [regional mapper replay](../runs/pt2matsim-bus-precheck-2026-12-16.yml)
records the input and output hashes and the route changes with alternative
launchers. Repeat the comparison when changing the mapper or runtime.
Set `pt2matsim_bus_precheck` to false for an unmodified mapper or a frozen
JAR without the original router source.

Retain the native features as evidence. For an undefined curvature caused by
roundoff at the boundary of the inverse cosine, recover the model input from
the same edge shape and length using the extractor's formula. Report each
affected row in aggregate. The optional correction leaves predictor code and
HBS eligibility unchanged. Unexplained non-finite model inputs remain errors.

## Model assumptions

The Berlin variant uses the original [Berlin road predictors](https://github.com/matsim-scenarios/matsim-berlin/tree/a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2/src/main/java/org/matsim/prepare/network)
without retraining or local count adjustments. Regional transfer bias is explicitly accepted
for this option. Road class, speed, usable lanes and junction evidence must refer to the
same directed link. Do not apply a second class-based capacity or speed factor after model
application. The optional [HBS pass](https://github.com/matsim-scenarios/matsim-berlin/blob/a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2/Makefile#L207-L218)
can only reduce capacity on `residential` and `living_street`. Apply the existing car speed
cap once (ADR-0218). Restore the selected static speed after a supported temporary reduction.

On SUMO roads an explicit static limit below 51 km/h gives a native free speed
of 0.9 times the posted speed before prediction. A timed limit is an absolute
ceiling on the final model speed. Do not apply the converter factor a second
time to a temporary ceiling. A 36 km/h clause limits a faster road to 10 m/s.
If the static free speed is already 9 m/s, the clause leaves it at 9 m/s and
the audit reports `unsupported_above_router_speed_bound`. Keep the pt2matsim
class factor for both static and timed limits on the pt2matsim branch.

## Evaluation

Compare the existing default, its enrichment-off control, native SUMO, and SUMO with Berlin
and HBS using identical inputs. Compare geography and directed source segments, since link
IDs differ across builders. Measure connectivity, permissions, transit routes, artificial
links, travel times, changes in lane queues and protected freight movements after cutting.
Report ambiguous or absent matches. Archived hotspots and observations are evaluation
inputs only. A successful import, schedule check or QSim run establishes technical behaviour.
Regional accuracy requires independent observations.
