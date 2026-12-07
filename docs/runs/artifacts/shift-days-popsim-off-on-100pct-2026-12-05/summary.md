# Work-time class control: the two PopulationSim runs

Verdict: PASSED.

## Run identification

District geography: solve district (KREIS of the placed 100 m cell in the run's geo_cross_walk.csv) for the margins compared with the solve's targets (points 1 and 4, the solve_* columns of point 2); home district (departement_id of the placed 100 m cell) for the census verdict of point 2 and the diaries of point 3 (column district_basis).

- stage cache file, run without the control: braunschweig.popsim.stage__1f34af2909668d522c186272c06a84d3.p (sha256 413557d4d5c133044dddc0f4f90929104c88933eaca1fb3502ed77b009eb496d; synpp stage hash 1f34af2909668d522c186272c06a84d3)
- batch outputs of the work directory, run without the control: sha256 57dd17e15657e8644635a1de974d9b8d0b7ba88ff5682ba653c6c8530b054e27
- stage cache file, run with the control: braunschweig.popsim.stage__d250c40c49f55810bcf910fc43bdddc7.p (sha256 4f93fc6bd7a0ac28a81e33568019312c29a268e7082ff387f1db03a176263fe5; synpp stage hash d250c40c49f55810bcf910fc43bdddc7)
- batch outputs of the work directory, run with the control: sha256 73db6ea50b2d771bb3465641bf06e55a9525645bead3a45ab636bdef1e2e0be5
- commit of the evaluation code: 32c9e4c7826a1c51d22503f6ca8b535a1f1d922a

Failed rows: 0 of 333.

## Failed rows

(none)

## Points

| point | passed | rows |
|---|---|---|
| 0 | 5 | 5 |
| 1 | 32 | 32 |
| 2 | 24 | 24 |
| 3 | 16 | 16 |
| 4 | 256 | 256 |

## Hard controls that miss already without the control (listed beside point 4)

(none)

## Margins without a usable target or a realised value

Run without the control: 0 of 504 margins.

(none)

Run with the control: 0 of 504 margins.

(none)

## Expected absence: work-time class margins of the run without the control (the control is off in that run)

Run without the control: 32 margins, expected to carry no target.

## Scope of point 4

Point 4 covers the registry controls of tier `hard` only. The other census controls (`employed`, `beruflabschluss_*`) are not covered by it. The school-degree controls are judged by point 2 (the school mix is measured against the census share, ADR-0219 decision 8; its comparison with the solve's share is in the solve_* columns of the acceptance table).
Margins that were no control of the solve of the run with the control: 0.

## Resolved configuration

- config file: configs/base_bs.yml
- --set overrides: none
- control_tiers: tier0,tier1,tier2,tier3
- controls_source: catalog
- census (tier3) controls active: True
- exclude_rbw_legs (class derivation): True
- drop_leading_arrive_home_leg (class derivation): True
- time_imputation_mode (class derivation): keep_readable
- mid_day_placement (class derivation): next_day_flag
- configured registry controls (run with the control): economic_status, number_of_cars, number_of_bicycles, has_ebike, trip_class, employment_status, pt_ticket_group4, leisure_participation, escort_participation, work_by_employment, education_0_5, education_6_17, student_education_18_29, student_education_30plus, student_work_leg, student_season_ticket, work_time_class
- solved registry controls, run without the control: economic_status, number_of_cars, number_of_bicycles, has_ebike, trip_class, employment_status, pt_ticket_group4, leisure_participation, escort_participation, work_by_employment, education_0_5, education_6_17, student_education_18_29, student_education_30plus, student_work_leg, student_season_ticket
- solved registry controls, run with the control: economic_status, number_of_cars, number_of_bicycles, has_ebike, trip_class, employment_status, pt_ticket_group4, leisure_participation, escort_participation, work_by_employment, education_0_5, education_6_17, student_education_18_29, student_education_30plus, student_work_leg, student_season_ticket, work_time_class

## Method and caveat

Rule: |realised - target| <= min(1.0 pp, max(0.3 pp, 10% of the target)), per district and category, on the placed population. 504 margins, 20 controls. Points 1 and 4 judge each run on the shares its own solve used (target_share: the KREIS totals of its batch folders, summed per district), counted on the solve's district geography (realised_share: the KREIS of the placed 100 m cell in the run's geo_cross_walk.csv, where all children of a border-crossing 1 km parent sit in its dominant district); file_share is the committed target file's share, and point 2 judges the school mix on it (the census share), counted on the actual home district (realised_share_home). The targets steer the raking: a met target is convergence, not agreement with reality.
