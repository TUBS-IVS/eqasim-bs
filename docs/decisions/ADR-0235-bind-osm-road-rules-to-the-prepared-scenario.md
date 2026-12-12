# ADR-0235 · 2026-12-12 · Bind OSM road rules to the prepared scenario

With `osm_road_enrichment` enabled, the pinned pt2matsim mapper uses bus access for bus routing
and carries OSM provenance on the physical links. The mapper keeps its artificial PT links and
the GTFS timetable. Ordered OSM way positions and directed endpoints identify physical links
through the import, mapping and cutting steps.

Apply the MATSim connectivity rule before facility assignment and again for the truck network
after the cut.
For each routed road mode, links outside the largest strongly connected component lose that mode.
The MATSim router requires that links in a mode's network can reach one another in both directions.
Other modes retain their access, and freight endpoint snapping and routing use the same truck
network. The native tools log retained and excluded access by mode. A static HGV prohibition cannot
be reversed by injecting demand.

Derive timed speeds against the pinned GTFS day or the exact date reported by pt2matsim when
selecting the busiest service or trip day. Use the QSim horizon and configured router time bin. A single day is required for dated
conditions. The time-variant replay covers aligned speed reductions and restoration of the static
speed. The static upper speed bound remains in force for routing. Timed access and lane reservations
are audited because the native change events cannot alter mode-specific access. A temporary config
for population routing and the cutter carries speed changes on the uncut graph. The final config
uses the changes bound to the cut network.

The final native lanes describe queue separation on supported approaches. They preserve total link
discharge capacity and require a common split position with evidence for the storage length. Preparation
drops removed successors from shared lane movements and validates outgoing links at the actual node.
If a branch becomes empty or the lane union would omit a scheduled PT or routable road movement, the
approach keeps its original queue. The road router does not infer a turn restriction from a QSim lane.
The prepared-scenario report records each lane decision and the surviving speed changes.

On a one-way motorway fork, repeated lane-specific destination signs can resolve unmarked through
lanes or distinguish a shallow ramp from the mainline when both point nearly straight ahead.
Use the motorway reference on the through lanes, the destinations on the exit lanes and ramp,
the outward arrows, the geometry of the two branches and their directional lane counts. An exit
without a signed route number still needs a matching destination name and arrow. If OSM omits the
per-lane route-number tag entirely, each lane must carry destination names that match its outgoing
branch and are absent from the other branch. A change of motorway reference remains ambiguous.

The model assumes separate queues over the final signed segment when the preceding way has the
same signs and cross-section. An explicitly mapped widening also supports this length when the
preceding motorway has the continuing branch's lane count, the same reference and no lane signs.
The preceding way must end exactly where the signed way begins with all the exit lanes added.
Bound storage by both the mapped geometry and the model link. Group adjacent lanes serving the same branch
and allocate the approach capacity in proportion to the represented lanes. Conflicting evidence,
restrictions or unconfirmed storage leave the queue unresolved.

The export carries MATSim's native lane and change-event files next to the scenario config under local
relative paths. Each runtime switch is enabled when its corresponding artifact exists. The production
eqasim transit engine represents passenger travel from the timetable. The physical bus test exercises
the same exported routes and stop links with the native MATSim transit engine. The legacy OFF fixture
compares reconstructed network and timetable hashes and the relative scenario inputs.
