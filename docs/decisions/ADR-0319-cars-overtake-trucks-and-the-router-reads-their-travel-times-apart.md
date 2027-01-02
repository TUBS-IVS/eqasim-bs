# ADR-0319 · 2027-01-02 · Cars overtake trucks and the router reads their travel times apart

- **Status:** accepted (2027-01-02, asked for by the model owner). Not validated. On by default.
- **Related:** issue [#829](https://github.com/TUBS-IVS/eqasim-bs/issues/829), issue [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration of the mode choice), ADR-0030 (long-haul trucks), ADR-0235 (lanes at signed exits). State: feature record `truck_overtaking`. Code: `braunschweig.matsim.simulation.road_dynamics`, and `SeparateTravelTimesModule` in eqasim-java-bs. Evidence: run manifests `docs/runs/a2-peine-ramp-detour-prod100-2027-01-02.yml` (cause) and `docs/runs/truck-overtaking-1pct-2027-01-02.yml` (small run).

## Context

MATSim moves vehicles through a link in the order in which they entered, unless told otherwise. This did no harm while all vehicles had the speed of the link. The long-haul trucks (ADR-0030) drive at most 80 km/h, so every car behind a truck drove 80 km/h too, also on three lanes. The router then preferred any parallel road without trucks. The run manifest of the cause names the detour at Peine-Ost and the effect on the A2.

No decision stood behind this: neither this repository nor eqasim sets the value.

## Decision

Three settings of the prepared config, each with its own key:

1. **Overtaking** (`matsim_qsim_link_dynamics: PassingQ`). A faster vehicle may leave a link before a slower one. Flow and storage capacity stay binding: no more vehicles leave or fit on a link than before.
2. **Travel times per mode** (`matsim_separate_travel_times: true`). The router reads the link travel times of cars and trucks apart. With one common mean a car would still avoid roads with many trucks.
3. **Queue growth** (`matsim_qsim_traffic_dynamics: kinematicWaves`). The space of a leaving vehicle reaches the end of the queue with a delay, as in a real traffic jam. This does not allow overtaking and does not cure the detour. It is set because it is the setting MATSim recommends and because models with the same kind of trucks use it together with the other two.

MATSim answers with free flow where no vehicle of a mode was measured. `SeparateTravelTimesModule` closes the two gaps this leaves. Car passengers have no vehicle on the road and get the travel times of the car. Trucks get the larger of their own time and the time of the car, otherwise a jam of cars without a truck in it would look free to them. The preparation refuses a jar without this class before it starts.

The settings are written into the final config, before the initial mode choice copies it.

## Limits

- **Capacity under `kinematicWaves`.** MATSim limits the inflow of a lane from its speed and a queue speed of 15 km/h. At 130 km/h this is about 1,790 vehicles per hour and lane, below the nominal 2,000 of the network. All motorway and trunk links fall under this limit. No count of the region was used to choose it. In a 1 % sample the MATSim version of the model does not scale the limit, so a small run does not show its effect.
- **Overtaking inside a jam.** MATSim releases vehicles in the order of their free-flow exit times, also when the link is congested. A car that enters shortly after a truck leaves before it, even if both stand in a queue. In jams, truck times therefore come out somewhat too long and car times somewhat too short.
- **Links with modelled lanes.** MATSim sets a first-in-first-out queue for each lane whatever the setting says. Within a lane cars do not overtake there. This concerns short approaches only; the run manifest of the small run holds the lengths.
- **Overtaking is free.** MATSim needs no free second lane for it, so cars also overtake on roads with one lane per direction. On these roads trucks are seldom slower than the cars, because the speed limit is near 80 km/h.
- **Calibration.** Car travel times on motorways fall. Constants of the mode choice have to be calibrated after this change, not before.

## Rejected

1. **Only overtaking.** About 2 % of the through traffic still left the carriageway in the corridor test, because the router read the mean of cars and trucks.
2. **Only a speed limit for ramps.** The detour disappears, but the cars stay behind the trucks.
3. **The SUMO roads as a cure.** They keep the detour: the rule belongs to the simulation, not to the network.
4. **`SeepageQ`.** It lets two-wheelers pass standing traffic. The model moves no two-wheelers on the road.
