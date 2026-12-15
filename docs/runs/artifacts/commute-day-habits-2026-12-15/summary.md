# Home-office assignment on a fixed resident population


**The own-workplace share rises by 1.55 percentage points overall and 1.48 points in part-time employment.** The new rule reduces extrapolation and conflicting assignments. The remaining gaps to education-adjusted SrV are 4.71 and 5.02 points, respectively. Leave [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419) open. The regional data still do not identify a unique full-day home-office share.

## Experimental design

The earlier [school-age replay](../commute-day-school-replay-2026-12-15/summary.md) supplies the control. This comparison varies only the recipient ranking and the outside cap together. Both arms use the school-age controls, the #792 shift protections, the same residents, workplaces, MiD diaries, donor pool, seed 1234 and absence model. The isolated run invalidated four of 61 stages. They build the resident workday and the two portal outputs. This is a 100% resident **planning** comparison, before MATSim and without external workers.

The resident workday includes 528,659 employed people. Of those, 366,749 have a day workplace in the input to the commute decision. The other 161,910 have no such assignment. This is independent of whether survey answers reveal what they did that day. Neither a missing day workplace nor a missing arrival establishes a day spent working at home.

## Which days change?

The five national MiD targets still include 12,090 inherited home days and 6,216 replacements. No fitted target was relaxed. The former extrapolation allocated another 15,051 replacement days among workers outside the measured cohort. The new upper limit removes 8,331 of these assignments. It binds in all six bands. The table counts present replacements after matching, including residents outside the employed comparison.

| Assigned distance | Measured total in both runs | Outside before | Outside after |
|---|---:|---:|---:|
| Under 10 km | 5,472 | 4,242 | 0 |
| 10–25 km | 4,168 | 1,670 | 747 |
| 25–50 km | 3,979 | 2,124 | 1,495 |
| 50–100 km | 2,541 | 2,992 | 2,841 |
| 100–200 km | 2,146 including longer journeys | 1,717 | 1,546 |
| Above 200 km | Included above | 2,306 | 91 |

A zero in the first band means no **additional outside substitutions**. Observed home days and the measured target remain. Whole-day reports from both sources give the recipient first priority. Missing or conflicting responses are neutral. Of 206,290 eligible candidates outside the comparison group, 203,774 lack a usable response from at least one source. The cap therefore matters even with better selection. The original draw supplies the limit. The survey does not measure frequency in this group. No regional survey weight is used to set it.

Among employed residents with a replacement, 3,050 of 20,944 previously had a consistent explicit no across the attribute, original and executed pre-replacement chain sources. The corresponding count is now 0 of 12,622. Consistent whole-day responses among recipients change from 1,128 to 5,851. These are selection checks. The production ranking uses the first two sources only. A case with an explicit no remains eligible as a last resort.

## Outcomes against the regional surveys

Count one person with at least one physical arrival at their own workplace before clipping at the simulation boundary. Exclude synthetic closures. Use the same original Tuesday to Thursday cohort in 44 home municipalities. Each pair of [SrV employment estimates](srv_employment.csv) uses the same respondents, first with the original weights and then with the education-adjusted weights. Do not combine SrV with MiD. MiD asks a different question of a different population.

| Outcome | Before | After | Regional estimate |
|---|---:|---:|---:|
| Own journey, employed | 133,790 / 225,961 (59.21%) | 137,293 / 225,961 (60.76%) | SrV 65.11% / 65.47% |
| Own journey, part-time | 31,404 / 51,163 (61.38%) | 32,160 / 51,163 (62.86%) | SrV 67.58% / 67.87% |
| Own journey, full-time | 91,880 / 148,573 (61.84%) | 94,192 / 148,573 (63.40%) | SrV 65.15% / 65.68% |
| Own journey, marginal | 6,154 / 12,760 (48.23%) | 6,398 / 12,760 (50.14%) | Secondary comparison |
| Own journey, three named work groups | 129,438 / 212,496 (60.91%) | 132,750 / 212,496 (62.47%) | Different denominator |
| Own journey, university entrance qualification | 55,751 / 96,211 (57.95%) | 56,416 / 96,211 (58.64%) | Diagnostic |
| Own journey, other mapped degree | 70,055 / 115,267 (60.78%) | 72,640 / 115,267 (63.02%) | Diagnostic |
| Full home day, employed | 6.75–20.42% | 5.21–18.88% | SrV 14.18% / 12.73% |
| Full home day, part-time | 6.28–19.40% | 4.78–17.92% | SrV 11.05% / 9.94% |
| Full home day, full-time | 7.40–18.60% | 5.86–17.07% | SrV 15.67% / 13.98% |
| Paired sensitivity, any home mention, Tue–Thu | 13,853 / 76,623 (18.08%) | 13,800 / 76,577 (18.02%) | MiD P35 including F, 17% (context) |
| Paired sensitivity, any home mention, Mon–Fri | 26,278 / 126,999 (20.69%) | 26,074 / 126,996 (20.53%) | MiD P35 including F, 20% (context) |

The home-day bounds count 11,770 supported full days and up to 42,659 when all 30,889 unresolved compatible days are included. These bounds reflect missing information. They do not measure sampling uncertainty. Among supported full home days, 9,236 still have travel.

[Regional MiD P35](../commute-day-attribution-2026-12-15/summary.md) includes nonresponse (F) in the published base of reporting-day workers. The last two rows use all model municipalities and require a valid place (A–E) and an in-scope weekday in **both** the original and effective diary. Replacement can change this paired sample. The numerator counts effective home mentions (A), including 1,978 mixed days on core weekdays after the change. The 18.02% is a sensitivity estimate. Its denominator differs from the published 17%, so a direct difference would be misleading. No suppressed F-inclusive result is inferred.

## Where the part-time difference remains

Among the same 51,163 part-time residents, 34,874 have an own journey in the initial plans. General absence reduces that number to 33,251 and long-distance absence to 33,143 in both arms. Substitution then reduces it by 1,739 in the control and by 983 in the new plans. These are net effects. A replacement diary can still contain a workplace visit.

| Part-time stratum | Before | After | SrV with education adjustment |
|---|---:|---:|---:|
| Women | 25,063 / 40,935 (61.23%) | 25,674 / 40,935 (62.72%) | 68.54% |
| Other respondents | 6,341 / 10,228 (62.00%) | 6,486 / 10,228 (63.41%) | 64.47% |
| Tuesday | 10,198 / 16,695 (61.08%) | 10,466 / 16,695 (62.69%) | 68.1% |
| Wednesday | 10,913 / 17,793 (61.33%) | 11,107 / 17,793 (62.42%) | 71.5% |
| Thursday | 10,293 / 16,675 (61.73%) | 10,587 / 16,675 (63.49%) | 64.4% |

SrV covers 1,988 people in 1,883 households reporting 18–34 hours and 5,667 people in 4,444 households reporting at least 35 hours. These are subgroups of 8,016 valid answers. Use synthetic employment status for residents and keep the original diary source separate. The model has two sex categories. The SrV comparison groups respondents outside the female category together. Weekday estimates are descriptive.

In the control, 10,071 part-time residents start from a full-time source diary. Their arrival rate (62.38%) is close to the 62.33% among those starting from a part-time diary. A stricter diary match by hours alone has no demonstrated benefit here. Only a selected subset reports a usual working week. There is no basis for assigning a specific free weekday. No hours, sex or weekday adjustment was fitted.

The largest remaining part-time weekday difference is on Wednesday, with 590 survey responses. Women account for 611 of the 756 extra part-time residents with an own journey. Their remaining gap to the adjusted estimate is 5.82 points. The categorical education split also matters. Residents with a university entrance qualification gain fewer arrivals proportionately than those with another mapped degree. These contrasts do not establish a cause.

Across the whole employed population before the boundary treatment, own journeys rise from 307,826 to 315,933. After boundary processing, the counts are 286,773 and 292,510. In the 44-municipality core sample the post-boundary counts are 124,065 and 126,401. Use the pre-boundary figures for SrV because an external workplace can also be the reported destination.

## Integrity and travel

Both arms have the same population output, home and work inputs, day absence file, donor pool, respondent map, assigned distances and distance draws. The first draw can include workers already absent for another reason. Only present replacements enter the quota ledger. No matched home diary is missing. All 538 present cases moved back to an on-site shift still have an own journey. No replacement introduces a shift at a protected location.

| Resident day before portal processing | Before | After |
|---|---:|---:|
| Trips | 3,427,724 | 3,437,518 |
| Physical arrivals at own workplace | 345,542 | 354,390 |
| Of those, arrivals from 06:00 to before 10:00 | 245,592 | 251,709 |
| Departures from any work purpose from 15:00 to before 19:00 | 175,871 | 180,454 |
| Own arrivals by car as driver | 215,651 | 221,137 |
| By car as passenger | 10,386 | 11,102 |
| By bicycle | 50,696 | 51,830 |
| By public transport | 37,251 | 37,926 |
| On foot | 31,558 | 32,395 |

The trip table covers all residents and days in the plans. The regional survey comparison above has narrower coverage. Each visit counts. The mode rows show large categories only. Both arms have unique person and trip indices, finite times, no negative durations and no trip overlap within a day. Changing recipients also changes which compatible diaries are drawn. A reduction in replacements need not equal the change in visits.

The night-return rule finds no usable placement for 1,130 of 5,974 night days (18.9%), up from 1,021 of 5,844 (17.5%). Such cases can have an external, synthetic or missing work site. The return remains at the end of the day. For all 5,832 residents who need a placement check in both arms, availability is identical. The change comes from the composition of night days. The count with a place but no feasible departure falls from 196 to 195. The share of cross-boundary public transport stays retaining a gate falls slightly from 8,627 of 10,047 (85.9%) to 8,793 of 10,278 (85.6%). No gate or departure-time parameters changed.

## Reproduction on the trusted host

Use the [school-age replay](../commute-day-school-replay-2026-12-15/summary.md) as `$BASE` (synthesis revision `2ef40fbe2`). To reproduce `531971b46`, apply only `home_targets.py` and `state_stage.py` from `74a87e287` under `braunschweig/synthesis/commute_day`. This revision predates the cohort coverage warnings. Use the same Java checkout, original single resident target, cache copy, matching population map and overlay. Enable `commute_day_home_habits_enabled` explicitly. Gate and launch with the [isolated runner](../../../codebase/notes/isolated-server-runs.md). Require a population cache hit and exactly the four workday and portal stages. Wait for successful completion of `$RUN`.

Run the following from the audit checkout in the locked environment. The script selects the four executed stage keys by the isolated log, verifies the unchanged dependencies and creates a restricted view. This matters because the copied cache still contains old variants. Never pick an entry by timestamp. Supply the regional file from the [attribution study](../commute-day-attribution-2026-12-15/summary.md). Keep links, source maps and local diagnostics on the server. Use the same frozen synthesis sources with the two current modules and the audit readers to perform the optional disabled-path replay against the control cache.

```bash
umask 077
D=docs/runs/artifacts/commute-day-habits-2026-12-15
V=$(mktemp -d)
python -B - "$BASE" "$RUN" "$V" < "$D/project.py"
for arm in "$BASE" "$V/$(basename "$RUN")"; do
    python -B - "$arm" "$REGIONAL_JSON" < "$D/compare.py"
    python -B - "$arm" < "$D/timing.py"
done
python -B - "$BASE" < "$D/verify_off.py"
```

### Reproducing the employment breakdowns

The regional JSON supplies only the 44 municipality codes to `compare.py`. On the licensed host, use the same restricted delivery as the attribution study. Run the [extractor](srv_employment.py) from the repository root and compare the result with the [committed aggregates](srv_employment.csv). Shares are fractions. The header records the input SHA-256 hashes. The absence indicator uses `E_ANZ_WEGE == -7` separately from the workday categories.

```bash
D=docs/runs/artifacts/commute-day-habits-2026-12-15
python -B - "$SRV_RAW" < "$D/srv_employment.py" | diff -u "$D/srv_employment.csv" -
```

1. Use `braunschweig.calibration.srv_school_weight.read_srv_persons(srv2023_raw, factors_path)` with `srv2023_school_weight_factors.csv`. Join `V_WOHNUNG_HO` and `STICHTAG_WTAG` from `SrV2023_Personen.csv` one to one on `(HHNR, PNR)`. Read the raw files with the module's `CSV_READ_KWARGS`.
2. Keep persons in `ZGB_KREISE` with `MITTL_WERKTAG == 1`, `STICHTAG_WTAG` in 2–4, `V_WOHNUNG_HO` in {1, 2} and finite, nonnegative values for both weights. Check 8,016 people overall, 1,988 with `V_ERW == 10` (part-time) and 5,667 with `V_ERW == 9` (full-time). Split part-time respondents separately by `sex == "f"` versus all others and by `STICHTAG_WTAG` (2, 3, 4).
3. Count a full home day for `V_WOHNUNG_HO == 1`. Count an own journey for answer 2 if the person key occurs at least once with `V_ZWECK == 1` in `SrV2023_Wege.csv`. Retain people with no trips in the denominator. For each group compute `100 * sum(weight * indicator) / sum(weight)` first with `weight_plain`, then with `weight`. Use the latter for the sex and weekday rows.

For the model, use the same `core` selection as `compare.py` in each arm. Select `recipients.employment_status == "teilzeit"` once (51,163 people). Keep this denominator throughout.

1. Apply `home_office_archive.trip_flags(trips, days.person_id)` to the cached `braunschweig.popsim.trips_stage`. Match by `person_id` and count `own_arrival` (34,874). Retain arrivals with `day_absence_state == "present"` (33,251), then exclude `commute_day_state == "absent"` (33,143), keeping blank states. For the final count use `days.own_arrival` for the whole cohort on the executed `trips_day_stage` before portal processing. This includes visits in replacement diaries.
2. For the control's source comparison join `days.hts_id` to `original.source_person_id` in the archive, then look up `P_BKAT` by `(H_ID, P_ID)` in `MiD2023_Personen.csv`. Group the same residents by that original diary code (1 full-time, 2 part-time, 3 marginal). Divide each group's final own-arrival count by its resident count. For the separate habit check, count `hoff1_diff` only where `M_HOFF == 1` in each of the three sources.

Keep all person keys local. Require at least ten people and ten distinct source households in each nonempty event and complement, including differences recoverable from nested groups. Use `HHNR` for SrV and the household sources in `compare.py` for the model.
