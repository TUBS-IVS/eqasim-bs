# ADR-0279 · 2026-12-22 · MiD return legs lead to the previous origin, and inserted home copies are dropped

- **Status:** active
- **Who decided what:** the owner asked in chat on 2026-12-22 to find the cause of the home-to-home trips of issue #375 and to fix it. The two rules, their limits and this record were written by Claude; the owner has not assessed the result yet.
- **Numbering:** ADR-0279 is the next free id; checked on 2026-12-22 across all remote and local branches and worktrees.
- **Issue:** #375. This record answers the question ADR-0108 left open: whether MiD purpose 9 should return to the previous origin.
- **Numbers:** the measured values are in the run manifest [`mid-home-to-home-legs-2026-12-22`](../runs/mid-home-to-home-legs-2026-12-22.yml) and its tables.

## Context

The model contains trips that start and end at home. They have no length on the network, so their reported kilometres vanish. Two causes lie in how the MiD 2023 trip table is read, not in the plan build:

1. **Purpose 9 read as "home".** The MiD answer "Rueckweg vom vorherigen Weg" (`W_ZWECK` 9) says that the person went back to where the previous trip had started. The model mapped it to home. A business errand from work (work, business, back, home) became work, business, home, home. The survey itself shows the literal reading is right: no such leg is ever the last of a day, and the way home that follows is far more often as long as the leg that had reached the previous origin than as long as the leg directly before the return.
2. **Return-home legs inserted by the survey institute.** The MiD handbook describes ("Ergaenzen von Wegen") that return-home trips were inserted into the paper questionnaires. Some follow a leg that had already arrived home and repeat its length and mode. Such copies are far more frequent in paper than in online diaries (run manifest).

## Decision

Both repairs are one function, `repair_reported_legs` in `braunschweig/popsim/mid/leg_repairs.py`. `mid.donor.load_mid_wege` applies it, and so does the home-office donor stage, which reads the table itself. The PopulationSim seed, the donor match, the trip build, the in-commuter donors, the home-office donors, the distance layers and the subtype and loop estimates therefore read the same diary. Both switches are on in `configs/base_bs.yml` and off in the code default.

1. `return_legs_to_previous_origin`: a leg with code 9 takes the `W_ZWECK` code of the leg that had reached the place it returns to. Home empties the list of places; a second 9 in a row goes back one place further. Code 9 stays as reported (home) when the origin was home, or when the day started elsewhere and the diary does not name the place.
2. `drop_inserted_home_copies`: a paper leg with purpose home is dropped when the person is already home and its length and mode equal those of the leg before. The trip-count seed subtracts the dropped legs, because the reported count `anzwege1` still contains them.

Taking over the purpose CODE, not only the activity type, is deliberate: a return to work then counts as presence at the own workplace, so stays at work and the shift classes see the afternoon after a business errand.

## Consequences and limits

- **Behaviour change in production:** the PopulationSim seed, the donor diaries, the trips and the secondary distance layers change. PopulationSim recomputes. No model run exists yet; the evidence is measured on the survey diaries only.
- **About half of the cases remain.** Issue #375 stays open for them: double home legs that are no exact copy, a way home reported in stages, round trips that start the day at home, and return legs without a recorded origin.
- **A return to a secondary place gets the right purpose but a newly drawn location.** Work and education places are fixed per person, so returns there are exact. Returns to a shop or a leisure place can land at another one.
- **A return to an escort destination counts as a further escort activity.**
- **Some dropped copies can be real trips.** ASSUMPTION: the online rate of the same pattern is the rate of coincidences; the paper rate is then mostly insertion.
- **Not re-derived:** the committed MiD aggregates that read the raw table themselves (escort split, student reference, purpose folds) still describe the delivery as is.

## Rejected options

- **Map code 9 to "home" but merge the double home arrival afterwards:** rejected. It hides the symptom and still sends the person home in the middle of the working day.
- **Drop every home leg that starts at home:** rejected. The remaining cases include real round trips and stages of one way home; deleting them would remove observed travel.
- **Drop the last of the double home legs regardless of survey mode:** rejected. The handbook describes the insertion for the paper diaries only.
- **Repair the trip build only:** rejected. Seed and plan would then count different days, the mismatch ADR-0108 closed.
