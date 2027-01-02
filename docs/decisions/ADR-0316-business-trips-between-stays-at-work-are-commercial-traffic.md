# ADR-0316 · 2027-01-02 · Business trips between two stays at work are commercial traffic and leave the day plans

- **Status:** active
- **Who decided what:** on 2027-01-02 the owner decided in chat that these trips are commercial traffic, which is no part of the person model, and go to its own module, not to a destination of their own. The owner had first agreed to a destination at the reported distance and changed that after seeing ADR-0107 and the SrV figures. The three rules, their bounds and this record were written by Claude; the owner has not assessed them yet. The owner also approved the new target of the trips per day (see the consequences).
- **Numbering:** checked on 2027-01-02 across all local and remote branches and worktrees; 0315 and 0317 are reserved by parallel sessions.
- **Issue:** #901. Extends ADR-0107 (regular professional rounds) and ADR-0279 (repairs of the MiD trip table).
- **Numbers:** the measured values are in the run manifest [`business-trips-as-commercial-traffic-2027-01-02`](../runs/business-trips-as-commercial-traffic-2027-01-02.yml) and its tables.

## Context

The model has one place of work and one place of education per person. A trip from work to work or from education to education therefore starts and ends at the same point: its reported kilometres vanish, and the mode choice, which sees no time and no cost, makes most of these trips walks. The constants of the mode choice calibration (#23) would absorb that.

Three causes lie in the MiD diaries:

1. **Business trips.** MiD asks for the way to the workplace (`W_ZWECK` 1) and for business trips (2); the model maps both to `work`. This is most of the cases.
2. **Stages.** One way to work or school is reported in two legs, such as the walk to the station and the train.
3. **Ways home reported as ways to work or school.** After a working or school day a second leg with the same purpose is as long as the way there. The trip build then adds another way home.

ADR-0107 had already taken the regular professional rounds (`W_RBW` 1) out of the day plans as movement inside the work activity, because the owner wants business traffic as a separate module (#371). It named the individually reported business trips as part of the same follow-up but left them in the plans.

## Decision

Three rules in `braunschweig/popsim/mid/leg_repairs.py` (rules 6 to 8 of its module docstring, which holds the exact conditions), each with its own switch, on in `configs/base_bs.yml` and off in the code default. They act where the MiD trip table is loaded, so the PopulationSim seed, the donor match, the trip build and the distance layers read the same day.

1. `merge_work_and_school_stages`: two legs to work or to the same kind of school with a short gap become one way, with the summed length and the mode of the longest stage. Two business legs count as stages only when the mode changes: with the same vehicle the short gap is a stop at a customer.
2. `recode_way_home_reported_as_work_or_school`: the second leg becomes the way home when it follows a long stay, has the length and the mode of the way there, which had started at home, and is not itself followed by a way home.
3. `drop_business_legs_between_work_stays`: a trip between two stays at work with a business trip at either end leaves the day. The stay at work lasts until the next trip that remains. Number and kilometres stay on the person as `business_legs_count` and `business_distance_km` (MATSim: `businessLegsCount`, `businessDistanceKm`), next to the two attributes of ADR-0107 and for the same module.

**What stays in the plans:** a business trip from home, or from a shop or another stop, still leads to the person's own workplace. So a day with business trips only remains a working day. If such a day reaches the own workplace later, the trip that opened the stay counts as the way there, so the day keeps its presence at the own workplace.

**Days that end with a dropped trip:** the way home that the trip build adds starts after the last reported arrival. The length of the stay is drawn from the observed stays at work that began in the same part of the day and lasted longer; where there are too few, the way home starts one hour after that arrival. The log gives both counts.

`mid_leg_repairs_report.json` of every stage that loads the table gives the counts of each rule and the trips between the same place of work or school that are left, with and without clock times.

## Consequences and limits

- **Behaviour change in production.** The seed, the donor diaries and the trips change; PopulationSim recomputes. No population has been solved with the rules and no MATSim run exists.
- **These kilometres are missing on the network** until the module of #371 exists. They were missing before too, because the trips had 0 m; now they no longer appear as walks. The manifest gives their number and length for the module.
- **The commute distances rise a little,** more for education than for work: the first stage of a joined way had counted as the whole way.
- **Comparisons with SrV need the same rule.** SrV reports such trips too, less often than MiD. A modal split that serves as calibration target must be given without them; the SrV modal split table of #23 has a variant for that.
- **The SrV target of the number of trips per day follows the rule.** The PopulationSim control `trip_class` counts the repaired diary, so `scripts/extract_srv_trip_classes_kreis.py` leaves the same trips out (one rule for both surveys: `braunschweig.calibration.business_trips`). In total, persons move mainly from five and more trips to one or two; `trip_class_target_shift.csv` of the run manifest gives the change per district. The owner approved the new target on 2027-01-02. Without it PopulationSim would fill the gap with other trips. One difference stays: SrV names the start of every trip, so a first trip of the day that starts at work is left out there (12 of 496), while MiD does not name it and the model keeps the first trip.
- **Two more SrV references still count these trips:**
  - `srv2023_plan_structure_reference` (trips per person, purpose shares): without these trips the SrV has 0.9 % fewer trips, and the share of trips to work falls by 0.8 percentage points (`srv_business_trips.csv` of the run manifest). A gap of this size between model and SrV comes from the definition, not from the model.
  - `srv2023_mode_by_distance_band` steers the modes of the tours out of the region: implausible diary modes are replaced by a draw from it. It is not changed here, and the size of the difference is not recorded.
- **Work-time classes:** in the seed a stay at work no longer ends with a business trip. The SrV table of the classes still does; the manifest gives the size of that difference in SrV.
- **ASSUMPTION:** a business trip from home goes to the own workplace. The real destination is unknown to the model, and the length of that trip enters the commute distance, as before this record.
- **ASSUMPTION:** in a day that begins with a business trip and then reaches the own workplace, the presence there begins with the arrival at the first business stop.
- **Annual factors:** `mid2023_annual_person_factors` was computed before these rules and still counts these trips. It serves reporting only.
- **The bounds are cuts in gradual changes** (`popsim.stage.config_keys`; the evidence table shows the shares by gap). Some short gaps are real stops, and some second ways of the same length are not ways home. For school both bounds are tight: longer gaps still often change the mode, and ways home after two to four hours keep their purpose.
- **A rest keeps zero length:** second legs to work or school without clock times, after a middle-long stay, or with another length. Their cause is not known; the report counts them.

## Rejected options

- **A real destination at the reported distance** (new secondary activity, workplaces as weight): rejected by the owner. It would bring commercial traffic into the person model, needs an activity type and a destination choice that MiD and SrV offer no target for, and the module of #371 would have to take the trips out again.
- **Keep them at 0 m and leave them out of the mode shares:** rejected. They would stay in the simulation as walks and distort every count of trips.
- **Drop every business trip:** rejected. People whose only trip to work is a business trip would stay at home, against the participation controls, which count both purposes.
- **Join every pair of legs to work with a short gap:** rejected for business trips with the same mode; between customers a stop of a few minutes is normal.
- **Repair the trip build only:** rejected for the reason given in ADR-0279; seed and plan would count different days.
