# ADR-0262 · 2026-12-16 · Drivers from outside with a real home depart by the direct way home to workplace

- **Status:** Active, local implementation; owner decision of 2026-12-16. Amends
  [ADR-0217](ADR-0217-in-commuters-depart-by-the-free-flow-time-on-the-network.md), decision 1 (decision 1b
  and the use of the way over the gate). Follows [ADR-0261](ADR-0261-homes-of-external-employees-follow-their-workplace.md).
- **Scope:** Worker in-commuters who drive and have a real home in the ring (`cordon_incommuter_real_origin`), with
  `gate_time_model: network_free_flow`. Transit users, students from outside, return trips and the gate draw are not
  touched.

## Context

ADR-0217 timed the home departure of a driving in-commuter over the way home - gate - workplace. The simulation does not
route a person with a real home over the gate: `braunschweig.synthesis.incommuters.build_incommuter_frames` hands the real
home point to the trips and activities (`assemble_incommuter_core_frames`), and the gate is no location of the plan. The
person drives from its home to the workplace. Timed over the gate, these drivers leave too early, most of all those who
live inside the cordon and cross no gate at all. The size of the error and its change with the gate slope of ADR-0261 are
in the [run manifest](../runs/incommuter-homes-2026-12-16.yml) (source `slope_fitted/direct_time.csv`).

## Decision

1. **Who:** a driving external employee with a real home in the ring. Every other agent keeps the departure of ADR-0217.
2. **The time:** the free-flow shortest-path time of the direct way home - workplace on the pre-cut car network
   (`braunschweig.data.cordon.network_times.GateTimeLookup.evaluate_direct`), scaled as in ADR-0217: the factor
   `gate_time_factor`, the hourly factor of the hour of the work arrival (`gate_time_hourly_factors`, decision 11 there),
   plus the access gap of the home (timed at the ring speed) and of the workplace (region speed), each added without the
   factor and the surcharge. The snap rule is that of ADR-0217 decision 5 (homes and workplaces within their own snap
   distance, the end node nearer to the point). The whole way takes the place of the inside part and the outside part is 0 s,
   so `home_departure_s` and both of its call sites (the first timing, and the switch from public transport to car after
   the timetable check) work unchanged.
3. **Fallback over the gate:** a driver without a direct time (a point too far from a car link, or not reachable) keeps
   the two parts over the gate of ADR-0217. The share among the driving agents with a real home is logged
   (`direct way n of N, over the gate m: a too far from a car link, b not reachable`), written to
   `incommuters_report.json` under `gate_time.direct` and stops the stage above the existing
   `braunschweig.incommuters.gate_time_max_fallback_share`. No driving agent with a real home: no rate, no error.
4. **Switch:** `braunschweig.incommuters.direct_home_work_time_enabled`, on by default in code and in
   `configs/base_bs.yml`. It acts only with `gate_time_model: network_free_flow` and real homes, is declared only then
   and does not depend on `home_by_workplace_distance_enabled`. It acts in `build_incommuter_frames` right after the
   outside part (step 3f), draws no random number and changes neither the gate draw nor the modes.
5. **Pairs file:** with the switch on, `incommuter_gate_times.csv` and the `gate_times` frame carry two more columns at
   the end, `direct_time_s` and `direct_reason`; the existing columns keep their meaning (the parts over the gate).

## Rejected options

- **Keep the gate and steepen its slope:** the departure over the gate stays wrong for homes inside the cordon, which
  cross no gate, and their share of the drivers rises with ADR-0261 (manifest, `slope_fitted/direct_time.csv`: mean minutes
  too early by home inside and outside the cordon).
- **Drop the gate altogether:** persons without a ring home still need it, and for the drivers the mode band (the distance
  gate - workplace) and the fallback above still read it.

## Limits

- Free flow plus the old flat hourly surcharge (ADR-0217 decision 11); no congestion. The measured travel-time part of
  the departure curves (#710) stays a separate task.
- The mode band still reads the distance gate - workplace.
- Transit users keep the straight-line rule over the gate (ADR-0217, decision 9).
- Night days: the morning trip home has the travel time of the evening trip, so it takes the direct time too.
- The limit on the two parts over the gate still counts all drivers, also those timed on the direct way, because the
  parts are still computed for every driver; the log label of those counts says so.

## Consequences

- Results change: the departures of the drivers with a real home, and with them the stage output. Off equals the frames
  before this change (the code path of ADR-0217 is the unchanged one).
- The cache token of `braunschweig.synthesis.incommuters` changes (new key, changed helper `network_times`).
- Evidence of the effect: replay running, result in the [run manifest](../runs/incommuter-homes-2026-12-16.yml). No
  validation: free-flow times are model quantities, no observed departure times are compared.
- Feature record: [incommuter_gate_time_network](../registry/features/incommuter_gate_time_network.yml).
