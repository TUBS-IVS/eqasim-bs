# ADR-0220 · 2026-12-05 · MiD trip times are placed on their day by MiD's next-day flag, not by the clock order

- **Status:** active (PR #722, default ON). Owner's decision of 2026-12-05: fix the day placement of the MiD trip build here, once for all diaries, without a separate issue.
- **Numbering:** ADR-0220 was checked free across all local and remote branches on 2026-12-05.
- **Issue:** #709 (cleanup of the shift-days work).
- **Amends:** [ADR-0219](ADR-0219-shift-days-come-from-a-work-time-class-control-and-a-workplace-exchange.md), amendment "Day evidence" of decision 2: the next-day rule it introduced for stage A and the seed now places the fully reported diaries of the trip build too.
- **Numbers:** none from a probe. The only value set here is the warn bound, an assumption.

## Context

The MiD Wege file reports each trip's departure and arrival as clock times and, per trip, the flag `W_FOLGETAG`. The MiD 2023 B1 codeplan (`MiD2023_Codepläne_B1_Standard_v1.1.xlsx`, sheet `Wege`, variable 41) labels it "Ankunftszeit am Folgetag": 0 no, 1 yes, 701 not collected for the summaries of regular occupational trips (rbW). It flags the ARRIVAL. The MiD 2023 user handbook (`MiD2023_HandbuchZurDatennutzung.pdf`) has no further text on it.

The trip build (`braunschweig.popsim.trips.build_trip_table`) placed the times on a day by the generic eqasim repair `data.hts.hts.fix_trip_times`, which guesses from the clock order: a trip with a negative duration is swapped or its arrival moved by 24 h, and a trip that ends before the previous one starts is moved by 24 h together with every later trip of the person. It never read the flag. Since the second review of PR #722, stage A and the PopulationSim seed's stays place every readable clock by the flag (ADR-0219, "Day evidence"); the fully reported diaries were still placed by the clock order. One diary could so get two day readings. Example: both trips flagged on the same day, the second ending five minutes before the first starts; the clock-order rule moved the rest of that day by 24 h although the flag says it is the same day.

## Decision

1. **One day rule for every reported MiD clock.** The trip build places each readable clock on its day by the rule `braunschweig.calibration.work_time_classes.mid_next_day_offsets` (its wording, unchanged: that module's docstring), the rule stage A and the seed's stays already use: absolute time = clock + 24 h × the clock's day offset. A trip's arrival is on the next day when the trip or an earlier trip of the person carries 1 (a later trip's 0 does not undo the day change; never a second day); its departure is on the next day when an earlier trip carries 1, or when its own flagged trip does not cross midnight by its clocks. The placement runs in step 6 of `build_trip_table`, before any repair, so every later repair sees placed times.
2. **No 24 h shift without the flag.** After the placement the times are repaired by `braunschweig.popsim.mid_day_placement.repair_placed_trip_times` (the steps and the counted outcomes: that module's docstring), case by case:

   | After the placement | Decision |
   |---|---|
   | A trip ends before it starts on the same day, and the swapped times fit between its neighbours | swapped back (a clear data-entry swap; eqasim's step 1.1 and its helper) |
   | A trip still ends before it starts, or ends before the previous trip starts | not moved; the person is inconsistent |
   | A trip departs before the previous trip arrives (no reversal), or lies inside the next trip | eqasim's sub-day overlap repairs, unchanged |
   | Anything still out of diary order after those | the person is inconsistent |
   | The flag column or a flag value is missing | raises, naming the column and the rows (the policy of the seed and stage A); the column is required at load (`mid.MID_WEGE_REQUIRED_COLS`) |
   | A flag value outside the codeplan | raises (`work_time_classes.mid_next_day_flags`) |
   | A trip without both clock times | placed only; stage A owns the chain (it reads the same clocks and flags) |

   An inconsistent person keeps its placed times and is marked in the trip-table column `day_placement_inconsistent`; `PlanValidator` reports the mark as the issue `day_placement_inconsistent`, so the person is unfixable and goes the existing route: the attribute-matched chain replacement of stage B in `trips.build_validated_trip_table`. Every repair pass of that build (the first repair and the stage-A re-repair) repairs without a day shift and adds marks; a mark is never cleared, so a re-sort cannot hide a diary-order conflict. Where no stage B follows the trip build (the in-commuter MiD donor pool of `braunschweig.data.hts.mid_donor`, the closure-dwell pools of the trips stage and the home-office donor stage), a marked person is dropped from the pool, counted and warned about above the same bound (`mid_day_placement.drop_inconsistent_persons`).
3. **Design: the eqasim repair is reused, never edited or copied.** The two conditions under which `fix_trip_times` guesses a day (its steps 1.2/1.3 and 2) are evaluated first; the chains that meet one are inconsistent, and `fix_trip_times` runs unchanged on the others, where by that selection only its overlap repairs can act. A day shift slipping through raises. `data/hts/hts.py` stays the upstream file.
4. **Counted, with a warn bound.** Every person gets one outcome (placed as reported, swap repaired, overlap repaired, inconsistent, unreadable left to stage A); the rates are logged, and a warning is logged when the inconsistent persons exceed the share set in `braunschweig.population.popsim.mid_day_placement_inconsistent_warn_share` (ASSUMPTION 0.01, a parameter, volatile; meaning: `braunschweig.popsim.stage.config_keys`).
5. **Switch and its combination with the stage-A mode.** `braunschweig.population.popsim.mid_day_placement` selects `next_day_flag` (default) or `clock_order`, the clock-order repair of `fix_trip_times` for every diary. `clock_order` with `time_imputation_mode: keep_readable` reproduces the trip build of commit d5a71328 byte-identically (frozen fixture `tests/fixtures/mid_day_placement_clock_order_base_d5a71328.csv`), the OFF path of this decision. `time_imputation_mode: whole_chain` is the base build of commit 8a13c796, which re-repairs the rewritten chains in the trip order of the first repair and relies on the clock-order repair there; it therefore requires `clock_order` (`trips.require_consistent_modes` raises otherwise), and the pair still reproduces 8a13c796. Every stage that builds MiD trips declares and reads the key: the trips stage (its closure-dwell donor build included), the home-office donor stage and the in-commuter MiD donor stage (`braunschweig.data.hts.mid_donor`).
6. **One rule for the seed and the trip build.** The seed's stays place every readable clock by the same rule and repair the placed clocks with the trip build's own function, so a swapped or overlap-cut time gives the same stay on both sides; every stay of a donor the repair calls inconsistent (the trip build replaces that chain) is censored and counted (`work_time_classes.stays_from_mid_legs`). The PopulationSim stage therefore reads the key as well. The imputed-time marker is unchanged; the test that the seed marks exactly the legs the trip build imputes and gives the same class now also covers fully reported diaries across midnight and an overlap-cut chain (`tests/test_work_time_class_control.py`).
7. **Sources without the flag.** ENTD trips never pass through this build; their days come from the clock-order repair of `data.hts.entd.cleaned`, and the ENTD plan source logs that, over its donor diaries, whenever `next_day_flag` is configured.

## Rejected options

- **A mask argument in `fix_trip_times` that switches its day steps off.** Equal result, but edits the upstream eqasim file; the selection in decision 3 reaches the same without touching it.
- **A MiD-specific copy of the repair.** Would duplicate eqasim's overlap repairs.
- **Sorting a trip that ends before the previous one starts into time order and keeping the chain.** The purposes follow the diary order (`W_ID`); re-sorting would rewrite them (the repair of [ADR-0174](ADR-0174-purpose-chains-are-repaired-and-asserted-after-the-last-reordering-step.md)) and so invent a diary the respondent did not report.
- **Swapping a trip's times despite a conflict with its neighbours (eqasim's step 1.2).** Not a clear data-entry swap; the chain is inconsistent instead.

## Consequences

- **What changes in the outputs.** The trip times of every MiD diary the clock-order rule placed differently: a trip that ends before the previous one starts on the same flagged day was moved by 24 h with the rest of the day (and kept when that stayed inside the 30 h plan bound); it is now replaced in stage B. A flagged trip whose clocks follow the previous trip's was kept on the same day; it is now on the next day, which can put it past the plan bound (also stage B). The delivery contains flagged trips with a 23:55 departure and a 23:55 arrival (seen in the raw MiD 2023 Wege file on 2026-12-05; no count is stated here); they are placed at 47:55 and replaced. Through the donor pools of stage A (the valid persons) and of stage B, other persons' imputed and replacement times can change too. The closure-dwell pools, the commute-day donor days and the in-commuter donor frames read the same days.
- **PopulationSim.** Its seed changes for the donors whose placed clocks the repair changes or calls inconsistent (decision 6), so PopulationSim is re-solved on the next server run.
- **Known limit.** A fully reported chain that the trip build replaces in stage B because it ends past the plan bound (not because it is inconsistent) keeps its stays in the seed; the seed's markers cover stage-A rewrites and inconsistent chains only. This was already so before this decision.
- **No committed table changes.** The shift-days tables are built from SrV; `tests/test_shift_days_table_regeneration.py` regenerates them unchanged from the raw data.

## Evidence

`tests/test_mid_day_placement.py` (the case table through `build_validated_trip_table(resample=True)`, the frozen OFF path, the mode combination), `tests/test_work_time_class_control.py` (seed and trip build on fully reported diaries across midnight), `tests/test_popsim_time_imputation.py` (8a13c796 with `clock_order`). The rates on the full delivery are measured in the next server run (open; a run manifest records them).
