# ADR-0218 · 2026-12-03 · Cap the car free speed of the road network

- **Status:** active (branch `feature/i709-incommuter-network-time`, default ON). Owner's decision of 2026-12-03.
- **Numbering:** ADR-0218 is the id assigned for this task by the shift-days plan of issue #709.
- **Issue:** #709 (shift days; follow-up of the in-commuter gate time, ADR-0217).
- **Numbers:** none besides the assumed cap value. No probe or smoke number is stated here.

## Context

`matsim.scenario.supply.osm` builds the road network with pt2matsim's `Osm2MultimodalNetwork`. pt2matsim gives every
OSM way type a default free speed, but an OSM `maxspeed` tag overrides it, and motorway sections without a speed
limit come out with a free speed far above the speed that is actually driven. pt2matsim's converter has no upper
bound for the free speed: its per-way-type defaults are overridden by the tag, and `scaleMaxSpeed` scales the
speed, it does not cap it.

Two parts of the model read this network: the simulation drives on it (after `matsim.scenario.supply.processed` and
the cut of the preparation stage), and the in-commuter gate time of ADR-0217 searches free-flow times on the network
of `matsim.scenario.supply.processed`, which pt2matsim's `PublicTransitMapper` derives from the network of this stage.
Too high free speeds make both the routed car times and the drivers' home departures too short.

## Decision

1. **Cap at network build time.** Right after `Osm2MultimodalNetwork`, `matsim.scenario.supply.osm` lowers the free
   speed of every road link to the cap: `freespeed = min(freespeed, cap / 3.6)` (m/s) for every link whose modes
   contain `car`, `car_passenger` or `truck`. Links without a road mode (rail, pt only) are not changed. Code:
   `braunschweig/matsim/scenario/network_speed_cap.py` (`cap_car_freespeed`), called from
   `matsim/scenario/supply/osm.py` (`execute`). Because the cap acts on the network both readers derive from, the
   simulation and the gate time of ADR-0217 share one cap.
2. **The rewrite.** pt2matsim writes an intermediate file; the capped file is `network.xml.gz`, the name downstream
   stages read. Only the `freespeed` values of the capped links change; every other byte stays as pt2matsim wrote
   it. A `<link` line the rewrite cannot read, a network without any road link or a cap that is not > 0 fails the
   stage.
3. **The key.** `car_max_freespeed_kmh` (km/h; `configs/base_bs.yml` holds the value, code default 130.0); `null`
   switches the cap off and leaves the network byte-identical to pt2matsim's output.
4. **The value is an ASSUMPTION.** 130 km/h is the German advisory speed on motorways (Richtgeschwindigkeit of the
   Autobahn-Richtgeschwindigkeits-Verordnung of 1978). That the free-flow car speed equals it is an assumption, not a
   measured value, and the cap is not calibrated.
5. **Transparency.** The stage logs the car links seen and capped (count and share), the capped length and the
   maximum free speed before and after, and writes the same counts to `supply_osm_report.json`.

## Rejected options

- **pt2matsim's per-way-type defaults.** A `maxspeed` tag overrides them, so they cannot bound the tagged sections.
- **Cap only inside the gate time.** The simulation would then drive faster than the plans assume: the drivers
  would arrive early, and the gate time would no longer describe the network that is driven.
- **A cap per road class.** Needs a value per class without a source for each; the one advisory speed has a legal
  source and covers the sections that matter (the unlimited motorways).

## Consequences

- **Results change by decision** (default ON): every car travel time on a capped link rises, in the simulation and
  in the in-commuter gate time of ADR-0217.
- Emissions change too: the road-type assignment of `braunschweig/emissions/road_types.py` (`osm_hbefa_road_type`)
  takes the link free speed as the HBEFA speed when the link has no `allowed_speed` attribute.
- Every cached stage downstream of `matsim.scenario.supply.osm` recomputes once: the stage's cache token now covers
  the helper module (ADR-0194) and the new config key.
- Trucks keep their own lower maximum velocity in the simulation (`freight_truck_max_velocity_kmh` of the
  preparation stage); the cap does not change their speed while that limit is below the cap.
- Evidence: none yet; the capped share and length of a full run belong in that run's manifest.

## Evidence

- Tests: `tests/test_network_speed_cap.py`.
- Stage record: `docs/registry/stages/matsim.scenario.supply.osm.yml`.
