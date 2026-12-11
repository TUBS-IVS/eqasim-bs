# ADR-0232 · 2026-12-11 · Commuters from outside get night days that start at the workplace

- **Status:** active (switch `braunschweig.incommuters.night_days_enabled`, default ON; it needs `braunschweig.incommuters.shift_days_enabled`). Owner's decision of 10 December 2026 (round two of issue #709).
- **Numbering:** ADR-0232 is the id reserved for this part (checked free across all branches).
- **Issue:** #709 (umbrella: workplaces 2025 and shift days).
- **Amends:** [ADR-0219](ADR-0219-shift-days-come-from-a-work-time-class-control-and-a-workplace-exchange.md) decision 14 ("no night shift for them") and the amendment 2026-12-05 for the donors closed after midnight; builds on decision 13 (the residents' night shift day) and on [ADR-0225](ADR-0225-documented-shift-sites-get-a-floor-per-class-from-public-sector-statistics.md) (the night floor of a site).
- **Numbers:** none. Values named here are keys and parameters set by this decision or reused from the residents' rule. The evidence is a 1 % run through the MATSim scenario preparation (see "Evidence").

## Context

ADR-0219 decision 14 gave the commuters from outside (in-commuters) early and late days but no night shift, so every night donor was left out of the pools. A resident with a night shift has a day that starts at the workplace (decision 13); a commuter from outside at the same kind of place had none. That leaves the night shift workers of the commuters from outside missing, although the residents' evening share is known.

## Decision

1. **A fourth class.** The residents' share table of `braunschweig.synthesis.shift_days.resident_class_shares_stage` gains `share_evening` (same pull towards the region row of the place type as early and late). With the switch on, the in-commuter allocation is one whole-number table per workplace district with four columns (evening, early, late, other), built by the same minimum-cost flow as before. The rules are owned by the module docstring of `braunschweig.synthesis.shift_days.incommuter_classes`.
2. **Floor at documented shift sites.** At a documented shift site the evening share is the higher of the residents' share and the night floor share of the site (ADR-0225, `site_floors.site_floor_shares`), as for early and late.
3. **A donor pool `evening`.** Night donors entered from home (the last stay at the own workplace makes the person rule call the day `evening`; open at the end of the diary or closed by a readable departure after midnight) form the pool; before they were left out as `unclosed_stay` or `evening_stay_closed_after_midnight`. The pool takes the evening arrival of the donor only. The pool rules are the module docstring of `incommuter_classes`; the evening pool uses `braunschweig.incommuters.shift_donor_min_effective_pool`.
4. **The night day.** Work -> home -> work, the residents' form of ADR-0219 decision 13 (builder `braunschweig.data.cordon.plans.build_incommuter_night_frames`; the docstring of `braunschweig.synthesis.incommuters.build_incommuter_frames` owns the steps). The evening arrival is the donor's; the evening departure from home is that arrival minus the travel time of the four-time days.
5. **Morning departure.** Drawn from the SrV table `srv2023_morning_departure_from_workplace`, the same table and the same draw (`night_return.draw_departure`) as for the residents (decision 13), one generator per agent keyed by the person id, cut so that the morning arrival plus `braunschweig.shift_days.morning_return_min_home_stay_s` lies at or before the evening departure. The limits are the residents' keys (`morning_return_min_home_stay_s`, `morning_return_max_unplaced_share`); the stay must be above 0 s here.
6. **Counted fallback.** Where no second of the table fits, the morning departure is the latest second that keeps the minimum stay. The rate is logged (a warning from the first case), reported under `night_days`, and the stage stops above `morning_return_max_unplaced_share`. A night day that cannot fit the simulated day raises.
7. **What night days do not take part in.** No re-draw to another station and no promotion to pt in the pt re-balancing (a station would change both trips and the stay at home). A night day switched to car is re-timed: the evening departure follows the car time and the morning departure is drawn again.
8. **The timetable check.** It may move a whole night day (it keeps its durations). Days moved out of the evening window or out of the SrV departure range are counted and logged as rates (`n_moved_out_of_evening_window`, `n_moved_out_of_morning_departure_range`), not undone.
9. **Readers take home and work by purpose.** A night day has its home at activity 1, not 0: `braunschweig.matsim.scenario.facilities.incommuter_facility_rows` and the other readers of the frames select by the activity purpose, never by position.
10. **Report and validation frame.** The validation frame gains `day_kind` (`day` or `night`), the report `shift_classes` gains `night_days`.
11. **Switch.** `braunschweig.incommuters.night_days_enabled` false gives the in-commuter frames of before the change, checked against the frozen digests `tests/fixtures/incommuter_night_switch_off_digests.json` (generator `tests/fixtures/make_incommuter_night_off_digests.py`).
12. **Students and Java.** Student in-commuters are unchanged. No Java change: the scenario cutter converts by location, and in-commuters are excluded from mode choice (`braunschweig.matsim.simulation.cordon_subpopulation`, `prepare._add_incommuter_strategies`).

## Assumptions

- ASSUMPTION (owner's design): a commuter from outside has a night day as often as the residents at the same kind of place in the same town, at a documented shift site at least the site's night floor share; SrV does not survey people who live outside the region.
- ASSUMPTION (owner's design): their morning departure after a night follows the residents' SrV distribution (the table is regional; ADR-0219 decision 13).
- The defaults of the reused keys (`morning_return_min_home_stay_s`, `morning_return_max_unplaced_share`, `shift_donor_min_effective_pool`) are parameters set by the design, not measured.

## Rejected

- **Home -> work -> home with an evening work stay:** it gives a reversed night duty and is not the residents' form of decision 13.
- **A night day without the morning return:** the day would not repeat; it would start at home and end at work, so the coming day could not follow it.

## Consequences

- Outputs of the in-commuter stage change with the switch on: a share of the agents gets a night day, so the plans, the validation frame and the report differ; the donor draws after the allocation differ, as with decision 14 when it was added.
- The in-commuter stage, the resident-share stage (new column `share_evening`) and the student in-commuter stage (it hashes the in-commuter import closure) get new cache tokens. `braunschweig/synthesis/shift_days/night_return.py` was edited (two helpers made public: `person_generator`, `bin_seconds`), so the stages that hash it re-run with unchanged output. `braunschweig/synthesis/incommuter_pt_connections.py` changed (the timetable check reads the first departure and the last arrival of a night day), so the outside-tour-mode stage, which hashes it, re-runs with unchanged output. The facilities stage `braunschweig.matsim.scenario.facilities` changed: it takes the home and the work location of every in-commuter by the activity purpose (`incommuter_facility_rows`); day agents and students get the same facilities as before. PopulationSim is not touched: no file under `braunschweig/popsim/` and no input of the PopulationSim stage changed.
- The distribution of the evening class of commuters from outside rests on the residents' shares and the assumptions above; no observation of the commuters themselves exists.

## Evidence

Tests: `tests/test_shift_incommuter_classes.py` (`test_evening_share_enters_the_whole_number_table`, `test_evening_donor_pool_holds_the_night_donors_entered_from_home`, `test_night_switch_off_gives_todays_frames`, `test_the_incommuter_stage_runs_the_night_days_on_the_residents_keys`), `tests/test_incommuters.py` (`test_night_day_starts_and_ends_at_the_workplace`, `test_a_night_day_without_a_fitting_morning_departure_is_counted_and_stops_above_the_limit`, `test_night_days_moved_out_of_their_windows_by_the_timetable_check_are_counted`, `test_readers_take_home_and_work_by_purpose`), `tests/test_incommuter_pt_connections.py` (`test_a_night_day_is_probed_trip_by_trip_and_shifted_within_its_own_first_departure`) and `tests/test_cordon_gate_facility_links.py`. The 1 % run through the MATSim scenario preparation (switch on, off and the base commit) is recorded in the [run manifest](../runs/incommuter-night-days-1pct-2026-12-11.yml); its figures live there.
