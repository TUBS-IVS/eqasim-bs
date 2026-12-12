# SrV 2023 workday participation and usual commute distance

## Result

The Braunschweig and RGB SrV 2023 delivery supports a three-way split by reporting day for residents of surveyed municipalities. The delivery contains no person-level usual home-to-work distance or regular workplace location that can be joined independently of the reporting-day travel diary. The three-way split by usual distance and its standardization to the external worker stock are therefore unidentified.

| Usual commute band (km) | External registered employees | SrV persons with identified band |
| --- | ---: | ---: |
| <10 | 49 | 0 |
| 10–<25 | 1,093 | 0 |
| 25–<50 | 11,083 | 0 |
| 50–<100 | 35,278 | 0 |
| 100+ | 21,127 | 0 |
| Unassignable | | 8,016 |

The zeros describe data availability. Band-specific work-trip, full-home-office and neither rates are undefined. The stock weights would give 82.19% of the standardized result to the two bands at or above 50 km, including 30.78% to the 100+ km band. The external stock is the full archived `prod100_i748_joint_20261211b` candidate population with estimated regular workplace distances. [Archived quota counts](../external-worker-days-2026-12-12/external_worker_quota_check.csv)

## Evidence from the regional delivery

- The 174 named fields in the persons file include weekly hours or employment groups and day-specific home office. `V_ARBEIT_HO` concerns suitability for home office. `V_AT_NORM` and `V_AT_NORM_HO` record counts of workdays and home-office days per week for those with suitable jobs. `V_AP1_ZWECK` records a purpose at the first daily starting point. The persons table supplies neither a usual distance nor a fixed workplace location. The households file has residence geography. The 68 and 100 named fields in `P2_BRAU` and `P2_RGB` cover additional transport topics, including usual parking type at work or education (`V_BRAU_PARKENAPL` and `V_RGB_PARKENAPL`). Those questions supply no workplace coordinates, municipality or distance. Checked against the original `SrV2023_Datenkodierung_SciUse.xlsx` and CSV headers. [TU Dresden methods report, sections 4.2–4.5 and questionnaire in annex II](https://tu-dresden.de/bu/verkehr/ivs/srv/ressourcen/dateien/SrV2023_Methodenbericht.pdf?lang=de#page=29)
- `V_ZWECK=1` identifies legs ending at the person's own workplace. `V_ZWECK=2` identifies business trips or other work locations. The `V_START_*`/`V_ZIEL_*` fields, reported `V_LAENGE` and calculated `GIS_LAENGE` describe observed legs, with distances in km. Of the 5,181 people with a work trip, 4,714 recorded a direct home-to-own-workplace leg (`V_START_LAGE=1`, `V_ZWECK=1`), with 4,822 legs in total. Among those legs there are 224 calculated lengths from 50 to <100 km and 19 at 100+ km in `GIS_LAENGE`. The reported `V_LAENGE` counts are 227 and 25. `GIS_LAENGE_GUELTIG` gives 190 and zero, consistent with the codebook's <100 km rule for valid trips. These counts describe the diary tail only. Even a perfectly measured diary distance would be available selectively by the work-trip outcome, leaving the rate denominators for usual-distance bands unknown. A larger sample of the same fields would leave this identification problem in place. [TU Dresden methods report, sections 2.2.3, 2.2.6 and 4.4](https://tu-dresden.de/bu/verkehr/ivs/srv/ressourcen/dateien/SrV2023_Methodenbericht.pdf?lang=de#page=29)

## Reproduced regional workday shares

The replay agrees with all nine data rows of the [committed work-participation table](../../../../eqasim-data/data/braunschweig/srv/srv2023_work_participation_by_kreis.csv) at its published precision. The raw sample has 18,223 persons, 58,148 legs and 8,106 households. All persons have `MITTL_WERKTAG=1`. The 6,578 Tuesday, 5,178 Wednesday and 6,467 Thursday diaries cover standard SrV working days, which exclude holidays, school holidays and days adjacent to them under the survey definition. The MiD reference uses the Monday-to-Friday home-office module (`arbwo=1`, `M_HOFF=1`), a known main place of work or a reported day without work, and a known usual distance (`P_ARB_ENTF`, in km). [TU Dresden methods report, section 3.2 and questionnaire C.14](https://tu-dresden.de/bu/verkehr/ivs/srv/ressourcen/dateien/SrV2023_Methodenbericht.pdf?lang=de#page=28) [MiD rules](../../../decisions/ADR-0234-external-worker-reporting-days.md)

The historical denominator takes `V_WOHNUNG_HO` in (1, 2), with 10,176 coded −8 and 31 coded −10 excluded before using weights. All 8,016 complete cases are employed by the official `E_ERW_2=1` group and report full-time, part-time or under 18 hours per week (`V_ERW` 9, 10 or 11). The official employed group has 8,352 people, including 286 temporarily released or on leave (`V_ERW=12`, all coded −8 for the home-office answer). Among the other 8,066 employed people, 19 have −8 and 31 have −10. No complete case drops for weights, household linkage or the geographic filter. The sample covers participating municipalities in seven ZGB Kreise. The Wolfsburg row in the canonical table has zero observations. The SrV samples resident households. A model stock of jobs whose holders live outside the region has a different sampling frame. [TU Dresden methods report, section 2.1](https://tu-dresden.de/bu/verkehr/ivs/srv/ressourcen/dateien/SrV2023_Methodenbericht.pdf?lang=de#page=16)

The person expansion weight is `GEWICHT_P_ZENSUS`, designed for cross-area analysis. All complete-case weights are finite and nonnegative. Combined Kish effective sample size is 3,565 based on weight dispersion alone, before household clustering and other survey design effects. Full-day home office comes from `V_WOHNUNG_HO=1`. A recorded trip ending at one's own workplace gives the work-trip state after accounting for home office. No case meets both definitions. The remainder is classified as neither. Some people in that category may have worked somewhere else, including outside diary coverage.

| Scope | Persons | Work trip | Full-day home office | Neither |
| --- | ---: | ---: | ---: | ---: |
| Average weekday | 8,016 | 65.11% | 14.18% | 20.71% |
| Tuesday | 2,868 | 66.81% | 13.38% | 19.81% |
| Wednesday | 2,221 | 65.90% | 12.98% | 21.11% |
| Thursday | 2,927 | 62.79% | 15.90% | 21.31% |
| Present in home municipality | 7,633 | 68.33% | 14.51% | 17.17% |
| Full-time only | 5,667 | 65.15% | 15.67% | 19.18% |

There are 5,181 work-trip, 1,175 full-home-office and 1,660 neither records before weighting. Of 383 people absent from their home municipality all day, 356 are classified as neither and 27 as full-day home office. Sixteen of the 383 report weekly commuting as their reason for absence. A total of 936 complete cases have no diary leg, including 639 in neither and 297 in full-day home office. The municipality sensitivity shows the effect of this scope choice, with the work-trip share rising by 3.21 percentage points when restricted to those present in the municipality. [Aggregate counts and shares](srv_workday.csv)

## Reproduction

From the eqasim environment, pass the licensed original `Braunschweig und RGB/CSV` delivery directory containing the five SciUse v4 CSVs and `SrV2023_Datenkodierung_SciUse.xlsx`. The three standard files match the raw inputs in the main project checkout byte for byte. The audit prints input SHA-256 digests, reproduces the committed reference, checks population and share reconciliation, and writes the aggregate. Base revision `b1d1ca4c`.

```text
python docs/runs/artifacts/srv-usual-commute-distance-2026-12-12/audit.py <delivery-csv-dir> docs/runs/artifacts/srv-usual-commute-distance-2026-12-12/srv_workday.csv
```
