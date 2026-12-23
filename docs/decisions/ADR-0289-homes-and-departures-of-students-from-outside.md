# ADR-0289 · 2026-12-23 · Students from outside live where the table expects them and drivers depart by the direct way

- **Status:** Active; owner released the plan on 2026-12-23 (issue #875). Replay done, merge review open. Amends
  [ADR-0213](ADR-0213-students-are-placed-by-the-enrollment-balance.md), decision 4, for students with a home in the
  ring (home and commute length), and
  [ADR-0217](ADR-0217-in-commuters-depart-by-the-free-flow-time-on-the-network.md), decision 10, for driving students with
  a home in the ring (they no longer depart by the rule of thumb). Extends [ADR-0261](ADR-0261-homes-of-external-employees-follow-their-workplace.md)
  and [ADR-0262](ADR-0262-drivers-from-outside-depart-by-the-direct-way.md), whose text stays as it is.
- **Scope:** `braunschweig.synthesis.student_incommuters` with `braunschweig.students.flows_enabled` on (the default).
  The older path of the stage, the worker in-commuters, counts, origins and the mode table are not touched.
- **Numbering:** 0289 because two other branches had taken 0287 on 2026-12-23; 0288 stays free for the second of them.

## Context

1. **The home ignored the site.** `incommuter_origin_homes` drew the Gemeinde of the origin Kreis inside the ring by
   population alone.
2. **Home and commute length were two separate draws.** The length (`_flows_commute_lengths`) came from a second Gemeinde
   drawn by population times the weight curve of the table. The length decided the donor window and the mode, the home
   decided the route, so one person could live at one distance and get the donor and mode of another.
3. **Every student departed at a flat speed** (`cordon_gate_speed_kmh`), drivers too. ADR-0217 and ADR-0262 had replaced
   this for the employees.

## Decision

1. **Home (D1).** A student whose origin Kreis reaches into the ring draws the Gemeinde inside the ring by population
   times the weight curve of the table (`od_weights`: short, middle, long, `max_commute_km`), with the distance from the
   Gemeinde's representative point to the site point. The draw is `incommuter_home_choice.draw_homes_by_distance`, with its
   own generator. Counts per origin Kreis and site stay those of the table. The fitted rule of the employees is not used.
2. **One draw (D2).** For a student with a home in the ring the commute length is the distance of that home to the site
   point times `ROUTED_DETOUR_FACTOR`. A student without a Gemeinde in the ring keeps the nearest gate and the separately
   drawn length (ADR-0213, decision 4).
3. **Departure (D3).** A driver with a home in the ring departs by the free-flow network time of the direct way home to
   campus, with the factor, hourly factors, access gaps and limits of the employees (`incommuters.configure_gate_time`).
   Everyone else departs as before. Public transport days keep the flat speed, with the timetable check on top; a day the
   check switches to the car departs by the direct way like any driver.
4. **Two switches (D4),** both on by default in code and in `configs/base_bs.yml`:
   `braunschweig.student_incommuters.home_by_site_distance_enabled` and
   `braunschweig.student_incommuters.direct_home_education_time_enabled`. They act only with flows on; the second only with
   `gate_time_model: network_free_flow` and `cordon_incommuter_real_origin`, otherwise the flat speed stays with one log
   line. Both off: the student frames equal those of `origin/main`.
5. **Fallbacks are counted** and written to `student_incommuters_report.json`: `home_choice` for the home draw,
   `direct_time` for the direct time, and the counts of the timetable check, the day bound, the donor draw, the home branch
   and the source of the commute length. Imputed donor times and excluded donors are only logged. Above `braunschweig.incommuters.gate_time_max_fallback_share` the stage stops, but only
   from 100 drivers with a home in the ring on (`incommuters.FALLBACK_RAISE_MIN_AGENTS`). ASSUMPTION: the stage's
   existing minimum for stopping on a fallback share is reused, so that a small sample does not stop because of a few homes.
   Below it even a broken network search only gives a WARNING: compare `fallback_share` with `max_fallback_share` in the
   report (`limit_applies` is false there). The employees' check has no such minimum.

## Rejected options

- **The fitted home rule of the employees:** it is fitted to employees; the student table was built with its own curve.
- **Keep the length as a separate draw:** leaves the mismatch of home, donor and mode.
- **Homes outside the ring:** the simulation has no network there; those students keep the nearest gate.
- **A gate draw for students with a home in the ring:** they have no gate in their plan.
- **New departure keys:** the employees' keys already carry factor, hourly factors and limits.

## ASSUMPTIONS and limits

- ASSUMPTION: the weight curve of the table is the owner's weight, not an observed distribution of student homes.
- ASSUMPTION: free flow with the employees' factors also holds for students.
- Within a Kreis no student data exist; the Gemeinde is drawn.
- Where the ring cuts a Kreis, the home and now also the commute length come from the Gemeinden inside the ring only. The
  length is then shorter than the table implies, and with it the donor window and the mode band; before, the length was
  drawn over the whole Kreis. The share of the weight cut off per Kreis is in the run manifest.
- Return trips keep the donor's time; the timetable-checked public transport days keep the flat speed.

## Consequences

- Results change for students from outside: homes, commute lengths (donor window, mode) and driver departures.
- The student stage gets a new stage id (new keys), and so do the stages after it up to `matsim.simulation.run`, the
  analysis stage `student_flows` and the exports. The worker stage keeps its id and recomputes once, because it imports the
  edited helper `incommuter_home_choice` (ADR-0136); its homes stay identical
  (`tests/test_incommuter_home_choice.py::test_the_worker_homes_are_those_before_the_shared_draw`). No PopulationSim
  stage changes its id or imports an edited module.
- Inputs and keys the stage declares for the direct time:
  [stage record](../registry/stages/braunschweig.synthesis.student_incommuters.yml).
- Evidence: [run manifest](../runs/student-incommuter-homes-2026-12-23.yml), with criteria fixed before the run.
  A model-internal comparison of one stage, not a validation: no MATSim run, no observed homes or departure times.
- Feature record: [student_incommuter_homes](../registry/features/student_incommuter_homes.yml).
