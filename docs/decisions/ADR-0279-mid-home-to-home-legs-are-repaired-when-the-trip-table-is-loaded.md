# ADR-0279 · 2026-12-22 · MiD legs that invent home-to-home trips are repaired when the trip table is loaded

- **Status:** active
- **Extended by [ADR-0316](ADR-0316-business-trips-between-stays-at-work-are-commercial-traffic.md)** (2027-01-02): three more rules for trips between two stays at the place of work or school.
- **Who decided what:** the owner asked in chat on 2026-12-22 to find the cause of the home-to-home trips of issue #375 and to fix it, and on the same day to treat the remaining groups as well. The five rules, their limits and this record were written by Claude; the owner has not assessed the result yet.
- **Numbering:** ADR-0279 is the next free id; checked on 2026-12-22 across all remote and local branches and worktrees.
- **Issue:** #375. This record answers the question ADR-0108 left open: whether MiD purpose 9 should return to the previous origin.
- **Numbers:** the measured values are in the run manifest [`mid-home-to-home-legs-2026-12-22`](../runs/mid-home-to-home-legs-2026-12-22.yml) and its tables.

## Context

The model contains trips that start and end at home. They have no length on the network, so their reported kilometres vanish. The causes lie in the MiD 2023 trip table and in how it is read, not in the plan build:

1. **The day did not start at home.** Among the days reported as started at home, more than half of the first legs that depart before 02:00 lead home; later in the day it is about one in a hundred. These people were still out at midnight. People whose trips began abroad answer a separate question on the start (`W_SO2`), which the model did not read.
2. **Purpose 9 read as "home".** The MiD answer "Rueckweg vom vorherigen Weg" (`W_ZWECK` 9) says that the person went back to where the previous trip had started. The model mapped it to home. A business errand from work (work, business, back, home) became work, business, home, home. The survey itself shows the literal reading is right: no such leg is ever the last of a day, and the way home that follows is far more often as long as the leg that had reached the previous origin than as long as the leg directly before the return. A return leg straight after an arrival at home is twice as often as long as that way home as an ordinary way out is, so it leads back to the place just left.
3. **Return-home legs inserted by the survey institute.** The MiD handbook describes ("Ergaenzen von Wegen") that return-home trips were inserted into the paper questionnaires. Some stand next to a way home the respondent had already written down. Either the inserted leg copies that one, or it copies the way out and the respondent's own row has no clock times.
4. **One way home reported in stages.** Two legs home with at most five minutes between them mostly differ in mode: a change of vehicle, which MiD defines as part of one trip.
5. **The way out is missing.** In the rest, a single leg leads home although the person is at home. Its median duration is within two minutes of that of an ordinary way out in every mode except public transport, and its length is close to one or shorter in all modes but walking and public transport. A whole round trip in one row would be about twice as long in both.

## Decision

All repairs are one function, `repair_reported_legs` in `braunschweig/popsim/mid/leg_repairs.py`; its module docstring holds the exact rules and their order. `mid.donor.load_mid_wege` applies it, and so does the home-office donor stage, which reads the table itself. The PopulationSim seed, the donor match, the trip build, the in-commuter donors, the home-office donors, the distance layers and the subtype and loop estimates therefore read the same diary. Each rule has its own switch, on in `configs/base_bs.yml` and off in the code default:

1. `infer_day_start_away`: the start of such a day is set to "elsewhere". ADR-0108 then drops the leading arrival at home.
   *Amended 2026-12-24 (see the end):* a second switch, `infer_day_start_from_night_shift`, does the same for the morning way home of a night worker.
2. `return_legs_to_previous_origin`: a leg with code 9 takes the `W_ZWECK` code of the leg that had reached the place it returns to. Straight after an arrival at home that is the place the way home had started from (ASSUMPTION for the paper diaries, where some of these legs may be doubled ways home). Where that place is the start of a day that began elsewhere, which the diary does not name, the leg stays "home" and the arrival at home directly after it is dropped, as ADR-0108 does for a leading one. Straight after a leading arrival at home the leg goes from the real home to that unrecorded place, so it gets the purpose "no answer" and the arrival after it stays.
3. `drop_inserted_home_copies`: one of two doubled paper legs is dropped, the one without clock times or the exact copy.
4. `merge_home_stages`: stages become one trip with the summed length and the mode of the longest stage.
5. `insert_missing_outbound_legs`: the missing way out is inserted with the length, mode and duration of the way home, without a purpose and without clock times, and only where the existing time imputation can place it without moving a reported time.

Taking over the purpose CODE in rule 2, not only the activity type, is deliberate: a return to work then counts as presence at the own workplace, so stays at work and the shift classes see the afternoon after a business errand.

The trip-count seed follows the repaired diary, because the reported count `anzwege1` does not know the repairs.

Every stage that loads the table writes the counts of each rule to `mid_leg_repairs_report.json` in its directory. Rule 5 refuses `time_imputation_mode: whole_chain`, which would redraw the reported times of every diary with an inserted leg.

## Consequences and limits

- **Behaviour change in production:** the PopulationSim seed, the donor diaries, the trips and the secondary distance layers change. PopulationSim recomputes. No model run exists yet; the evidence is measured on the survey diaries only.
- **A small rest stays as reported, with zero length:** diaries whose reported times leave no room for a way out, are out of order or are missing. The report file counts them. Guessing there would overwrite reported times.
- **The inserted way out is an assumption about a trip nobody reported.** ASSUMPTION: it was as long as the way home and used the same mode. Its purpose becomes "other"; the distance layers leave legs without a purpose out (ADR-0117).
- **The bounds of rules 1 and 4 are cuts in gradual declines** (`popsim.stage.config_keys`). Some early arrivals and some short stops at home are misread; some longer waits for a connection stay two trips.
- **Not every resolved return leg gets a length.** Business trips and trips to work share one purpose, which is one fixed place per person. In work, business, back, home both the errand and the way back start and end at that place. The number of work-to-work and education-to-education trips therefore rises (run manifest), so the drop of the home-to-home trips is not the drop of all trips without length. Business trip chains are issue #371.
- **A return to a secondary place gets the right purpose but a newly drawn location.** Work and education places are fixed per person, so a return there reaches the same place. Returns to a shop or a leisure place can land at another one.
- **A return to an escort destination counts as a further escort activity.**
- **Some dropped copies can be real trips.** ASSUMPTION: the online rate of the same pattern is the rate of coincidences; the paper rate is then mostly insertion.
- **Not re-derived:** the committed MiD aggregates that read the raw table themselves (escort split, student reference, purpose folds) still describe the delivery as is.

## Rejected options

- **Map code 9 to "home" but merge the double home arrival afterwards:** rejected. It hides the symptom and still sends the person home in the middle of the working day.
- **Drop every home leg that starts at home:** rejected. Most of the legs left after rules 1 to 4 are reported trips whose way out is missing; deleting them would remove observed travel.
- **Split such a leg into a way out and a way back of half the length:** rejected. It assumes the row holds the whole round trip, which the lengths and durations do not support.
- **Drop the last of the double home legs regardless of survey mode:** rejected. The handbook describes the insertion for the paper diaries only.
- **Repair the trip build only:** rejected. Seed and plan would then count different days, the mismatch ADR-0108 closed.

## Amendment 2026-12-24: the morning way home of a night worker

- **Who decided what:** the first full population run with the repairs stopped at the check of the night shift days (ADR-0219, decision 13). The owner asked on 2026-12-24 to fix the cause. The rule was written by Claude; the owner has not assessed it yet.
- **The fault.** A night worker's diary begins with the way home from the shift of the night before, usually between 05:00 and 08:00, and ends with the way to the next shift. Rule 1 reads only departures before its hour as a day that started elsewhere. Rule 5 therefore put an invented way out before the way home, so the person was at home during the shift, and the morning return of ADR-0219 found no time before that invented trip.
- **The rule.** A day whose first leg leads home and whose last leg reaches the own workplace in the arrival window of an evening day (`work_time_classes.EVENING_ARRIVAL`) did not start at home, at whatever hour the way home departs. ADR-0108 then drops the leading arrival at home, and ADR-0219 sets the morning return from work where its conditions hold (see the limits). Switch `braunschweig.population.popsim.infer_day_start_from_night_shift`, on in `configs/base_bs.yml`, off in the code default.
- **Evidence** (run manifest [`mid-night-shift-day-start-2026-12-24`](../runs/mid-night-shift-day-start-2026-12-24.yml)): the way home is as long as the evening way to work about as often as for the night workers who reported a start elsewhere, and four times as often as another first leg.
- **Limits.** ASSUMPTION: the way home comes from the own workplace; the diary does not name the place it started from. The reported time of the morning way home is not used: ADR-0219 draws the return from the regional distribution. A night shift closed after midnight in the diary, or one whose last leg has no arrival time, is not covered. PopulationSim recomputes; no population run has used the rule yet.
- **The dropped way home is not always replaced.** ADR-0219 sets a morning return only for an evening day that the trip build closed and whose workplace has a place in the model. Without such a place, with a day kept open, with a last stay that is not counted (followed by a business-round record, or a last leg without a readable departure), or with `braunschweig.shift_days.morning_return_enabled` off, the person starts the day at home and the reported morning trip is gone, as for every reported start elsewhere under ADR-0108. The replay counts the residents concerned (`morning_return_replay.csv` of the run manifest).
- **Rejected: a later hour for rule 1.** The hour would have to rise to about 08:00, and between the two hours most first legs home belong to days without an evening arrival at work.
- **Rejected: raise the limit of the night shift check.** It found a real fault; a higher limit would hide it.
