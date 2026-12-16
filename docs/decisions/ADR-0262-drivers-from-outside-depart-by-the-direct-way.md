# ADR-0262 · 2026-12-16 · Drivers from outside with a real home depart by the direct way home to workplace

- **Status:** Active, local implementation; owner decision of 2026-12-16; replay done, merge review open. Amends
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
   Beside the share on the direct way the stage logs and reports (under `gate_time.direct`) the mean minutes of both
   ways and the drivers whose direct way is longer than the way over the gate by more than 1 s (ASSUMPTION: above the
   rounding of two sums of link times). A share of direct times alone stays at 100 % when a search runs in the wrong
   direction; this comparison can show it. At a gate with a known entry direction (start rule `entry_end`) the direct
   way cannot be longer, so from the first such driver the log is a warning. At a gate started on both ends of its link
   (`both_ends`) the two parts each take the nearer end of the link and together skip it, so the direct way over the same
   road comes out longer by its travel time; these drivers are only counted, because they say nothing about the search.
4. **Switch:** `braunschweig.incommuters.direct_home_work_time_enabled`, on by default in code and in
   `configs/base_bs.yml`. It acts only with `gate_time_model: network_free_flow` and real homes, is declared only then
   and does not depend on `home_by_workplace_distance_enabled`. It acts in `build_incommuter_frames` right after the
   outside part (step 3f), draws no random number and changes neither the gate draw nor the modes.
5. **Pairs file:** with the switch on, `incommuter_gate_times.csv` and the `gate_times` frame carry four more columns at
   the end, `direct_time_s`, `direct_reason`, `direct_home_gap_m` and `direct_work_gap_m` (the two access gaps timed on
   the direct way, empty without a direct time); the existing columns keep their meaning (the parts over the gate).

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
- The check against the final network (`scripts/check_gate_times_against_final_network.py`, ADR-0217 decision 7)
  covers the way gate - workplace only. A pass says nothing about drivers on the direct way.
- The limit on the two parts over the gate still counts all drivers, also those timed on the direct way, because the
  parts are still computed for every driver; the log label of those counts says so.

## Consequences

- Results change: the departures of the drivers with a real home, and with them the stage output. Off equals the frames
  before this change (the code path of ADR-0217 is the unchanged one).
- The cache token of `braunschweig.synthesis.incommuters` changes (new key, changed helper `network_times`). That of
  `braunschweig.synthesis.student_incommuters` changes too, without an output change: it lists `network_times` among its
  deferred helper modules.
- Evidence of the effect: the last result entry of the [run manifest](../runs/incommuter-homes-2026-12-16.yml) (third
  replay, six criteria written down before it ran, all pass). No validation: the travel times are free flow plus the flat
  surcharge, no observed departure or arrival times are compared, no MATSim run.
- Feature record: [incommuter_gate_time_network](../registry/features/incommuter_gate_time_network.yml).
