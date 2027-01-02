# ADR-0322 · 2027-01-02 · The gate of long trips is the fastest one on the nationwide network

- **Status:** accepted (2027-01-02, asked for by the model owner). Not validated. On by default.
- **Related:** issue [#829](https://github.com/TUBS-IVS/eqasim-bs/issues/829), issue [#966](https://github.com/TUBS-IVS/eqasim-bs/issues/966) (car through traffic, fit to the counts). Replaces two rules: the gate of a commuter without a Gemeinde in the ring (last sentence of decision 3 in ADR-0261) and the road gate by minimum detour (decision 3 of ADR-0141). The rest of both records stands. State: feature record `gate_choice_by_travel_time`. Code: `braunschweig.data.cordon.gate_times`, `braunschweig.data.cordon_gate_times`. Evidence: run manifests `docs/runs/a39-south-cordon-gates-prod100-2027-01-02.yml` (cause) and `docs/runs/gates-by-travel-time-2027-01-02.yml` (effect).

## Context

The simulated road network ends at the border of the region. Everybody from farther away enters at one of the road gates, and the gate decides which motorway the car uses inside the region. Two groups got their gate from straight lines:

- Commuters whose home Kreis has no Gemeinde in the 45 km ring drew it from the Kreis, by capacity and straight-line distance.
- Residents' trips beyond the ring took the gate with the smallest straight-line detour.

A straight line does not know that a motorway is faster than a primary road. Long trips therefore left the region on primary roads, and commuters from the west came in from the south. The manifest of the cause holds the figures.

## Decision

1. Both groups take the gate with the shortest free-flow car time there and back. The time runs from the home (or the destination) outside over the gate to the place inside.
2. The times come from the main-road network of Germany and its neighbours that the long-haul trucks use (data record `german_wide_freight_v3`). Speeds are capped like those of the simulated network (`car_max_freespeed_kmh`).
3. A commuter from beyond the ring has only a home Kreis. A Gemeinde of this Kreis is drawn by population, with a generator of its own. The mode of a commuter is drawn with the distance from the gate, as before. With other gates other commuters drive, also among those with a home in the ring, but about as many as before.
4. Commuters with a home in the ring keep ADR-0261: they start at their real home, and the simulation finds their way itself.
5. Some ways cross the border of the region more than once, for example on the A7 near Hildesheim. All gates on such a way have the same time. The last crossing before the place inside is taken, because from there on the way lies in the simulated network. The stretch inside the region before it is not simulated. Of the two carriageways of one road the larger capacity decides.
6. The former rules stay for a place without a main road near it (`cordon_gate_time_max_snap_distance_m`) or without a way, and for a commuter whose home Kreis has no Gemeinde in the table. All of them are counted in one rate. Above `cordon_gate_time_max_fallback_share` the stage stops. `cordon_gate_choice: straight_line` brings the former rules back for everybody.

## Limits

- **Free flow.** Jams do not influence the gate. A commuter always takes the same gate on the way there and back.
- **One gate per pair of places.** All persons of one Gemeinde with the same workplace area take the same gate. Real drivers spread over more roads.
- **Two places for one home.** The Gemeinde drawn for the gate is used for nothing else. The length of the commute, which decides who comes on a day and which survey person is copied, still starts at the centre of the home Kreis.
- **Main roads only.** The network has motorways, trunk and primary roads. Places are joined to the nearest node of a trunk or primary road with both directions. The way to this node is not counted.
- **Students from outside** who live beyond the ring still take the nearest gate by straight line. The group is small.
- **No through traffic.** Cars that only cross the region are still missing (#966).
- **Not validated.** Travel times on the nationwide network are a model quantity. The effect on the count stations needs a full run.

## Rejected

1. **A steeper distance term or a higher weight of capacity in the former draw.** It spreads the trips over all gates of a direction and still ignores the speed of the roads.
2. **The regional network plus a straight line beyond it.** The choice between two motorways is made far outside the region, where this network has no roads.
3. **Gates from the traffic counts alone.** In the trial in the manifest of the cause the fit turned missing through traffic into commuters. The counts come second, with the commuters held fixed (#966).
4. **The simulation on the nationwide network.** It would make the gates unnecessary, but every car of the region would need this network in the router.
