# Home-office attribution on two archived 100% populations

**Decision for [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419).** Retain the current allocation. The later archive puts full home days between 4.35% and 18.13% in the 44 observed SrV municipalities. Both SrV estimates fit within those bounds. A deficit of 3–5 percentage points is neither established nor ruled out. Own-workplace journeys deserve a separate check on the next comparable baseline. Leave the issue open for that decision.

## Why the commute field is empty

The commute field is conditional on a primary work journey. Missing values are expected for residents who never enter that assignment. The question for #419 is how much information is available for those days. No person, journey, choice probability or allocation rule was changed.

| Residents and plans | 5 December | 11 December |
|---|---:|---:|
| Employed residents | 528,646 | 528,659 |
| Empty commute field | 163,493 | 161,925 |
| General absence among these | 8,283 | 8,062 |
| Present without a commute decision | 155,210 | 153,863 |
| Earlier chain substitution among these | 508 | 528 |
| Original diary with a direct work or business leg among these | 390 | 404 |
| Explained by an earlier chain substitution | 390 | 404 |
| Executed commute-day replacements among employed residents | 8,995 | 8,782 |

The source survey and final plan answer different questions. For each present resident without a decision, the following six mutually exclusive rows use the survey's derived single location. The initial diary is the one linked through the export. The effective diary accounts for the trip builder's replacement of a whole chain. These counts retain the original employment base and exclude general absence.

| Derived location or work status | 5 Dec initial | 5 Dec effective | 11 Dec initial | 11 Dec effective |
|---|---:|---:|---:|---:|
| Did not work that day | 46,905 | 47,002 | 55,739 | 55,871 |
| Home only | 12,624 | 12,639 | 15,454 | 15,482 |
| Usual workplace | 4,442 | 4,341 | 4,949 | 4,855 |
| Other or multiple locations | 1,681 | 1,674 | 2,203 | 2,205 |
| Worked, location unknown | 19,930 | 19,772 | 22,316 | 22,147 |
| No usable answer on working that day | 69,628 | 69,782 | 53,202 | 53,303 |

The last row concerns an unavailable survey answer. A person may have reported travel. In the effective diaries on 11 December, 53,303 lack a usable work answer and a further 22,147 worked without a resolved location. For these 75,450 people, the two questions alone cannot identify a full home day. Applying the respondent rate to everybody would assume that answering is unrelated to work. Survey skips can arise from interview design, proxy responses and module routing ([MiD 2023 handbook, section 6.3](https://www.bmv.de/SharedDocs/DE/Anlage/G/mid-2023-handbuch-datennutzung.pdf?__blob=publicationFile#page=34)). Even the initial fraction without a work answer among *all* employed people aged 20–69 is 29.47% with a university entrance qualification and 43.53% with another mapped completed school degree.

The archive contains both an attribute donor and a diary source. Preserve the resident's age and qualification, look up the initial diary in that run's map, then verify the trip builder's actual chain donor on all non-synthetic legs. A generated journey home has no survey identity. For present days the executed home-office exchange supersedes any previous repair. General absence takes precedence. An immobile replacement still counts once. On 11 December 9,060 exchanges were executed among all assigned residents, including 2,165 immobile exchanges. Restricting the population to employed residents leaves 8,782 exchanges.

The 404 discrepancies trace to replacement before work assignment. The original source reports a qualifying direct leg after excluding professional-round summaries. For 116 of these the original location is the usual workplace. In the complete trip table the chain belongs to a different source and contains no work activity. The audit verifies the chain switch. It does not establish that each original chain was irreparable. In the later archive 139,524 of 153,863 present residents without an assignment have a supplementary regular workplace. This file was unavailable on 5 December. A regular address alone cannot establish attendance.

## Comparable evidence

### Archived work-participation check

The existing broad regional work-trip check is within its ±3 percentage-point band. The archived tables count the work purpose, including business travel, on the full matched district footprint. They use the original SrV weights. The December change in input population and pipeline version prevents attribution to any single feature.

| Existing regional measure | 5 December | 11 December |
|---|---:|---:|
| Regional share | 63.45% | 63.79% |
| Difference from archived SrV 65.11% | −1.66 pp | −1.33 pp |

The original three-state test remains outside the band. On 11 December the assigned home label represents 1.66% of employed residents. It covers only the assignment stage. The unassigned group contains additional home work. Reporting the label as total home work would undercount it.

### Full days at home and own-workplace journeys

SrV 2023 has 8,016 eligible residents from 5,155 households across 44 observed home municipalities. Both weight series use the same persons, valid full-day answers and average weekdays. The school correction preserves sex totals and aligns the education mix to Zensus 2022 within district and decade. It assumes selection by qualification among employed respondents resembles selection among all adults. Kish measures unequal person weights only.

| SrV weight | Full day at home | Own work trip | Neither | Kish persons |
|---|---:|---:|---:|---:|
| Original | 14.18% | 65.11% | 20.71% | 3,564.78 |
| Corrected for school qualification | 12.73% | 65.47% | 21.80% | 3,140.38 |

For 20–69 year olds with mapped degrees the corrected full-day shares are 18.24% with a university entrance qualification and 8.41% with another completed school degree. Treat these differences as descriptive. They cannot establish an individual effect of education. The paired regional values reproduce the original table and the parallel #709 reference revision `f89def0dc`. Neither series is applied to synthetic residents.

The model uses the initial Tuesday–Thursday stratum and all employed residents on the selected footprint. Seven districts exclude Wolfsburg city. All 44 municipal codes represented by eligible SrV respondents are found in both populations. They identify a subset within those districts. The two geographies keep the same regional survey reference. Neither weighting variant corrects the difference in municipal composition.

| Model scope | Employed | Confirmed full days | Further possible days | Full-day range | Own journeys | Own share |
|---|---:|---:|---:|---:|---:|---:|
| 5 Dec, 44 municipalities | 224,463 | 8,611 | 36,670 | 3.84–20.17% | 137,029 | 61.05% |
| 11 Dec, 44 municipalities | 226,093 | 9,834 | 31,160 | 4.35–18.13% | 139,516 | 61.71% |
| 5 Dec, seven districts | 288,036 | 11,596 | 47,750 | 4.03–20.60% | 175,059 | 60.78% |
| 11 Dec, seven districts | 289,730 | 13,129 | 40,941 | 4.53–18.66% | 177,671 | 61.32% |

These are feasible bounds under the classification rules. They describe missing information, not sampling precision. The lower limit requires work at home as the only explicitly reported place and no contradictory evidence. The upper limit adds unresolved days that could still qualify. A real own-workplace visit, business travel, work already in progress, work elsewhere, explicit non-work or absence rules out a full day at home. A contradictory source journey alone removes a case from the confirmed group without creating a visit in the final plan. For example, on 11 December the four disjoint municipal counts are 9,834 confirmed, 139,516 own journeys, 45,593 neither and 31,160 unresolved. The same unresolved residents cannot be allocated twice.

Under the diagnostic ±3 pp screen a range must lie entirely inside the band to pass, or entirely outside to fail. The full-day comparison is inconclusive on both dates with both weight variants. The own-journey comparison falls below the band on both dates. For 11 December the municipal differences are −3.40 pp with original weights and −3.76 pp with corrected weights. This screen does not establish significance or explain the gap. It uses different geography, weekday selection and journey rules from the archived check.

Across all 528,659 employed residents the later archive has 24,071 confirmed full days, of which 19,078 (79.26%) involve some travel. Removing entire chains would eliminate legitimate travel on home days. The complete journeys show 319,980 people arriving at their own workplace. The count falls to 295,515 after conversion to the simulated area. Use complete journeys for the survey comparison. Trips that cross the model boundary are a separate simulation concern. The audit flags 3,101 conflicting work records, including contradictions between answers and journeys. Conflicts can overlap other categories.

### Coverage and education

The 11 December initial employment item is missing for 200,351 of 528,659 employed residents. Of the 267,416 reporting work, 133,017 have no usable place. For the 44 municipalities on the original core days the corresponding counts are 83,574 of 226,093, and 59,018 of 118,098. The 48,356 original donor households contribute multiple times. A replicated diary adds no independent interview.

| Original MiD interview code | Missing work answer / employed, 5 Dec | Missing work answer / employed, 11 Dec | Missing place / worked, 11 Dec |
|---|---:|---:|---:|
| 2 | 3,085 / 12,615 | 1,514 / 10,866 | 3,774 / 7,200 |
| 3 (paper) | 183,982 / 183,982 | 181,198 / 181,198 | No work answers |
| 4 | 30,439 / 332,049 | 17,639 / 336,595 | 129,243 / 260,216 |

The main loss is structural. In each original employed-resident join, `MODE == 3` and `P_STARB1 == 202` identify exactly the same rows. The [MiD handbook, section 6.3, table 7](https://www.bmv.de/SharedDocs/DE/Anlage/G/mid-2023-handbuch-datennutzung.pdf?__blob=publicationFile#page=35) identifies 202 as a question omitted on paper. This accounts for 90.44% of the missing work answers on 11 December. Restricting that check to the initial diaries of present residents with a blank commute field gives 49,974 of 69,628 on 5 December and 46,548 of 53,202 (87.49%) on 11 December. To reproduce the cross-check, use the initial source lookup in the archive reader before chain replacement, filter to that group and count mode 3 among responses outside codes 1 and 2. Neither a skipped question nor zero journeys establish a home day.

Education results for the municipality subset are withheld to protect small residual groups. The following sensitivity uses all seven districts on core days in the 11 December archive. Cells show confirmed to possible full days divided by the employed population. All endpoints are counts.

| Age | University entrance qualification | Other mapped completed degree |
|---|---:|---:|
| 20–29 | 926–3,888 / 21,538 | 741–3,938 / 18,819 |
| 30–39 | 1,916–6,317 / 32,008 | 1,138–4,066 / 24,417 |
| 40–49 | 1,560–4,754 / 25,415 | 1,063–3,964 / 28,834 |
| 50–59 | 1,421–4,961 / 27,905 | 1,874–8,504 / 48,934 |
| 60–69 | 585–2,168 / 11,570 | 764–4,360 / 22,259 |
| 20–69 | 6,408–22,088 / 118,436 | 5,580–24,832 / 143,263 |

The remaining 20,777 residents aged 20–69 with other or unclassified education and 7,254 outside this age range stay in the total. The mapped groups span 5.41–18.65% and 3.89–17.33%. Both include the respective corrected survey share. An education-specific change would therefore also be premature.

### MiD work and place of work

Use the [regional reference table](../../../../eqasim-data/data/braunschweig/mid/mid2023_regional_home_office.csv) for the full region including Wolfsburg. Table P34.3 describes work among employed respondents with a usable answer. P35 counts home mentions among those working and permits more than one place. A home mention can therefore describe a mixed day. The location checkboxes A–E cover places. F is nonresponse ([MiD 2023 P35, questionnaire categories](https://www.mobilitaet-in-deutschland.de/pdf/infas_MiD2023_7555_Bund.pdf#page=212)). A home-only answer needs explicit negatives for B–E. Keep P35 denominators with F separate from valid-place denominators.

| 11 December, original weekday selection | Mon–Fri | Tue–Thu |
|---|---:|---:|
| Regional P34.3, published share and raw n | 74% (2,252) | 78% (1,340) |
| Initial worked / valid work response | 267,416 / 328,308 | 167,446 / 202,449 |
| Effective worked / valid work response | 255,517 / 313,225 | 160,078 / 193,234 |
| Regional P35 any home, published share and raw n | 20% (828) | 17% (499) |
| Initial any home / valid place | 21,005 / 134,399 | 12,348 / 83,445 |
| Mixed among initial home mentions | 3,496 | 2,289 |
| Effective any home / valid place | 28,581 / 132,904 | Withheld |
| Effective any home / valid in both diaries and both weekday scopes | 22,462 / 126,447 | 12,570 / 77,640 |
| Mixed among those paired effective home mentions | 3,233 | 2,109 |

On Mon–Fri the comparison including F is 21,005 / 134,472 (15.62%) initially and 28,581 / 132,969 (21.49%) after replacement and absence. Requiring a valid location in both diaries gives 17.76% on Mon–Fri and 16.19% on Tue–Thu for the effective diary. The corresponding 5 December paired core-day share is 10,382 / 73,156 (14.19%). Selection changes the result. The paired core-day value is a sensitivity check, not an estimate of all employed residents. The unrestricted effective core-day comparison and some F-inclusive splits are withheld because a small group could be identified by subtraction.

Among usable core-day responses work participation at 82.84% (160,078 / 193,234) exceeds the published 78%. The available tables cannot establish identical holiday and response filters. The habit questions P14.1 and P14.2 have different age and user populations. The 2.7 days per week among users do not imply a reporting-day target. No survey estimates are combined. Raw regional sample sizes do not supply a common precision measure. Both SrV series use the same interviews and P35 measures a different event.

### Allocation and next comparison

In the later archive 151,011 residents meet the original distance and reporting-day criteria. The five rows below are an accounting check on that cohort before any proposed change. An inherited home indication uses the initial single-code response for a present person without a commute decision. Each executed exchange counts once. Neither is an additional contribution to the full-day table.

| Distance (km) | Comparable residents | Inherited | Exchanged |
|---|---:|---:|---:|
| Under 10 | 66,934 | 3,633 | 0 |
| 10 to under 25 | 39,144 | 3,528 | 300 |
| 25 to under 50 | 27,870 | 3,127 | 541 |
| 50 to under 100 | 10,616 | 1,344 | 997 |
| 100 and above | 6,447 | 505 | 648 |

The comparable cohort accounts for 2,486 exchanges. Another 6,296 occurred outside that cohort. Of the latter population 116,631 lack a usable distance and have no exchange. This is a reconstruction of archived decisions. The new shift protections in [#792](https://github.com/TUBS-IVS/eqasim-bs/pull/792) and the population controls in [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) are absent from this comparison. The weighting and the population controls use common census information.

Keep the current daily allocation. Compare own journeys and work participation again once a complete population and the new workday plans exist together. Check the same scopes and survey weights, and verify scheduled shifts on that baseline. A lower share of workplace journeys can reflect work elsewhere or a missed trip. It cannot by itself justify adding home days. No new target, behavioural experiment or closure of #419 follows from these archives.

## Reproduce the comparison

Use the locked project environment. On the host with the authorised SrV delivery, prepare the regional reference once. Only the regional projection, input hashes and municipality codes are required on the archive host. Never copy a pseudonym map or raw interview records.

```bash
python scripts/run_tests.py --check
python -m scripts.audit_home_office --prepare-srv --srv-raw "$SRV_RAW" --output logs/ho419/srv_regional.json
```

On the server with the trusted runs, use the same code and school-factor table. Never load a third-party pickle. Cache checksums detect file mismatches, they do not establish authenticity.

```bash
python -m scripts.audit_home_office --srv-reference logs/ho419/srv_regional.json \
  --run-root "$HOME/prod100_cold_20261205" --run-root "$HOME/prod100_i748_joint_20261211b" \
  --output logs/ho419/results
```

The run-named subdirectories contain coverage, survey comparisons, conflicts, behaviour and provenance. Retain the detailed files on the authorised host. Counts and complements with fewer than ten residents or ten source households are protected, including paired location bases. Suppression can also hide related breakdowns. Review aggregates before any further release. This record includes only reviewed regional aggregates. For the historical check read the ZGB rows in the archived `analysis/commute_day_state_phase_a/work_participation_by_kreis.csv` and `commute_day_state_shares.csv`. The two dates are distinct populations. Never align their synthetic person keys.
