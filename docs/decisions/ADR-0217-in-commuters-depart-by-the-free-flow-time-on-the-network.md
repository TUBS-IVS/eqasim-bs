# ADR-0217 · 2026-12-03 · Commuters from outside depart by the free-flow time on the network

- **Status:** active (branch `feature/i709-incommuter-network-time`, default ON). Replaces the rule of thumb of the in-commuter home departure in `braunschweig.synthesis.incommuters.home_departure_s` for the agents who drive.
- **Numbering:** ADR-0217 is the id assigned for this task by the shift-days plan of issue #709.
- **Issue:** #709 (shift days; this is the in-commuter departure part).
- **Numbers:** none. No probe or smoke number is stated here; the tolerance values below are parameters set before any comparison.

## Context

A worker in-commuter (`braunschweig.synthesis.incommuters`) enters the simulated region at a road gate and drives to a workplace inside it. Its home departure is the donor's work arrival minus the travel time. Until now the part of that travel time inside the region was a rule of thumb: the straight-line distance gate -> workplace times `ROUTED_DETOUR_FACTOR` at the speed `cordon_gate_speed_kmh` (`home_departure_s`). One speed and one detour factor for every pair ignore the road that is actually driven: a gate on a motorway reaches a plant beside the next exit at motorway speed, so the rule makes that commuter leave far too early, while a site behind a long detour (a river, a rail line without a crossing) can take longer than the rule allows. The error is systematic by gate and site, not noise, and it shifts the departure curve of the in-commuters that the shift-days work (#709) examines.

## Decision

1. **The rule.** Switch `braunschweig.incommuters.gate_time_model` (default **`network_free_flow`**): the in-region part of the travel time of a driving in-commuter is the free-flow shortest-path time on the car network (link length over free speed, the faster of parallel links, Dijkstra) from the gate to the workplace, times `braunschweig.incommuters.gate_time_factor`. The part outside the region (a real home in the ring to its gate) keeps the rule of thumb. `straight_line_speed` reproduces the former frames exactly. Code: `braunschweig/data/cordon/network_times.py` (`GateTimeLookup`), wired in `build_incommuter_frames`.
2. **Where it acts in the builder.** Gate and workplace are drawn inside `build_incommuter_frames`; the lookup is asked once, right after the workplace draw, for every agent. It draws no random number, so the first draw of gates and workplaces is unchanged; what follows may differ (another departure can trigger another donor re-draw, day shift or timetable outcome). The time applies by the agent's **final entry mode**: every home departure of an agent who drives uses it (the first timing, the donor re-draws, the switch from pt to car of the timetable check); an agent who ends on public transport keeps the present rule, including a car agent promoted to pt by the re-balancing.
3. **The network.** The enlarged, pre-cut network of `matsim.scenario.supply.processed`. The network the simulation finally drives on is cut by the preparation stage with the finished population, which contains these agents; requesting it would close a cycle. The stage report names the network file and its content digest.
4. **The start at the gate.** The gate's representative link is not necessarily the link a vehicle enters on. The pure selection of ADR-0167 (`gate_facility_links.select_gate_facility_links`, same extent and the same two parameters as the facilities stage, whose stage is not requested: it requests these agents) gives the inward entry link. For a gate it resolves (status `linked`) the search starts at the end node of that entry link (`entry_end`). For a gate it does not resolve the search starts at both nodes of the gate's own link and the smaller time counts (`both_ends`): a flagged shortcut that ignores the driving direction on that one link. The report counts gates and agents per rule.
5. **The end at the workplace.** The workplace snaps to the nearest car link (segment distance, ties by link id), not to the nearest node, so a site beside a long link is on the network; its time is the time to the end node of that link nearer to the workplace. A workplace farther than `braunschweig.incommuters.gate_time_max_snap_distance_m` from every car link, or a node not reachable from the gate, keeps the rule of thumb.
6. **Fallback transparency.** Among the driving in-commuters the stage logs `network n of N, rule of thumb m: a too far from a car link, b not reachable`, writes the counts to `incommuters_report.json`, and raises above `braunschweig.incommuters.gate_time_max_fallback_share`. No driving agent: no rate, no error.
7. **The check against the simulation's network.** The stage keeps every pair in `incommuter_gate_times.csv` (gate, entry link, start rule, entry kind, requested and realised district, workplace, snapped link, final entry mode, time, reason, gate point). `scripts/check_gate_times_against_final_network.py` searches the same pairs on the network the preparation stage wrote and classifies each pair as same, remapped, lost or gained, per gate and realised district. Tolerance, set here before any comparison was read (parameters, not literature values): of the driving agents with a time upstream at most 1 % (`MAX_SHARE_LOST`) have none on the final network, and at least 95 % (`MIN_SHARE_WITHIN`) differ by at most 2 minutes (`WITHIN_MINUTES`). The check covers the gate-to-site part only; for agents with a real origin in the ring the simulation is not bound to the sampled gate, so the summary shows the two entry kinds apart. A miss goes to the owner with the table.
8. **Parameters** (`configs/base_bs.yml`; all ASSUMPTIONs, not calibrated): factor 1.0 (free flow, no congestion; the departure curves of the shift-days plan will measure the travel-time part), snap distance 500 m, fallback limit 5 %.
9. **Public transport unchanged.** Pt in-commuters keep the station-access rule; their days are checked against the timetable as before (ADR-0153, ADR-0172).

## Rejected options

- **Time the agents again after the cut, on the simulation's network.** Exact for the network that is driven, but it changes the plans after the timetable check and the pt re-balancing have run on them, so those checks would have to run again on the cut scenario. Kept as the owner's choice if the check of decision 7 misses its tolerance.
- **Travel times of a finished simulation (congested).** Needs a run of the very population being built (a cycle across runs) and ties the synthesis to one simulation's state; the factor of decision 8 is the place for a congestion allowance once the departure curves measure it.
- **Keep the rule of thumb with a speed per road class of the gate.** Still blind to the site's position relative to the network (the detour behind a river, the plant beside an exit).

## Consequences

- **Results change by decision** (default ON): the home departures of the driving in-commuters change; through the donor re-draw, the day-bound shift and the timetable check other agents' outcomes can change as well. The stage cache recomputes once; the student in-commuter stage's cache token changes too (its import closure now includes the new helper modules), without an output change.
- The stage now always requests `matsim.scenario.supply.processed` and `data.spatial.municipalities` with the network model, also with the pt connection check off.
- The network file is parsed twice (once for the times, once for the gate selection).
- `both_ends` gates carry a known direction error on their own link; their number is in the report.
- Evidence: none yet. The check of decision 7 runs after the preparation of the next full run; its result belongs in that run's manifest, not here.

## Evidence

- Tests: `tests/test_cordon_network_times.py`, `tests/test_check_gate_times.py`, the gate time tests in `tests/test_incommuters.py`.
- Stage record: `docs/registry/stages/braunschweig.synthesis.incommuters.yml`.
