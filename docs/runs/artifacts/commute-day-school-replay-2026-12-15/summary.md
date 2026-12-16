# Initial diary composition and the resident workday replay

## How much changes with education controls alone?

The paired comparison ends at PopulationSim. Both arms contain 528,659 employed residents but they use different synthetic populations and different pseudonym maps. Only aggregates can be compared between arms. We verified each selected person's education against the attribute source and resolved the diary through that arm's map. No person-day data left the run host.

| Initial survey evidence | Without school-by-age controls | With school-by-age controls |
|---|---:|---:|
| University entrance qualification among employed residents aged 20–69 with mapped degrees | 219,419 / 476,012 (46.10%) | 219,238 / 483,367 (45.36%) |
| Paper interview, all employed | 181,198 / 528,659 | 181,110 / 528,659 |
| Monday–Friday, worked among valid work answers | 267,416 / 328,308 (81.45%) | 266,952 / 328,164 (81.35%) |
| Monday–Friday, any home mention among valid locations | 21,005 / 134,399 (15.63%) | 21,095 / 134,906 (15.64%) |
| Tuesday–Thursday, worked among valid work answers | 167,446 / 202,449 (82.71%) | 166,533 / 201,518 (82.64%) |
| Tuesday–Thursday, valid location among workers | 83,445 / 167,446 (49.83%) | 83,502 / 166,533 (50.14%) |
| Tuesday–Thursday, any home mention among valid locations | 12,348 / 83,445 (14.80%) | 12,356 / 83,502 (14.80%) |
| Tuesday–Thursday, of which mixed | 2,289 | 2,281 |

The selected diaries reproduce the December 11 initial work and place counts in the first arm. The difference in the second arm is below 0.001 percentage points for core-day home mentions. The population controls improve the joint distribution of age and qualification in the companion #709 comparison. They do little to change the missing information on the selected workdays. These rates precede chain repair, general absence, assigned workplaces and diary replacements. The earlier 16.19% is conditional on valid responses before **and after** diary selection. It cannot be used as the reference for this table.

[Counts by period](initial_diaries.csv) · [Paired measurement](diaries.py) · [Earlier archive comparison](../commute-day-attribution-2026-12-15/summary.md)

## What changed in the planned day?

**Keep the shift protection and leave [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419) open.** All 538 present residents reassigned from home because of an on-site shift have a physical journey to their own workplace. No protected shift remained at home and no replacement introduced a shift at a protected site. In the 44 observed municipalities, however, the share with a journey to their own workplace is 6.26 percentage points below the education-adjusted SrV estimate. The full-day home-office comparison remains inconclusive.

Only the population **with** the additional controls was taken through workday planning. The December 11 archive below is a historical comparison. Several inputs and parts of the pipeline differ, including the population and allocation rule. The differences in journeys cannot be attributed to either change in isolation.

| Measure | December 11 | School controls and #792 | Regional reference |
|---|---:|---:|---:|
| Any home mention, valid locations in both diaries, Tue–Thu | 16.19% | 13,853 / 76,623 (18.08%) | MiD 17% |
| Any home mention, valid locations in both diaries, Mon–Fri | 17.76% | 26,278 / 126,999 (20.69%) | MiD 20% |
| Own workplace journey, 44 municipalities | 61.71% | 133,790 / 225,961 (59.21%) | SrV 65.11% or 65.47% |
| Full day at home, 44 municipalities | 4.35–18.13% | 6.75–20.42% | SrV 14.18% or 12.73% |

### Reading the two surveys

MiD P35 includes mixed days among people who worked. The paired sensitivity check requires a valid place in both the initial and effective diary. The regional Tuesday–Thursday figure is rounded and based on 499 respondents. The effective responses contain 2,044 mixed days in this paired group. On Monday–Friday, including all effective P35 responses with the nonresponse category F gives 40,721 / 141,827 (28.71%). Replacement selects diaries for working at home, so this wider result is sensitive to who gains an answer. The unrestricted Tuesday–Thursday cell remains withheld under the disclosure rule. Among usable work-status answers on those days, 162,470 / 195,606 (83.06%) worked, against 78% in P34.3. See [the survey definitions and limitations](../commute-day-attribution-2026-12-15/summary.md#mid-work-and-place-of-work).

SrV uses all employed residents on the selected footprint. We keep the original Tuesday–Thursday stratum fixed in the model. The two references use the same 8,016 respondents, first with the original weights and then with education-adjusted weights. No estimates are averaged. A journey to one's own workplace requires a physical arrival in the complete plan, excluding business trips and synthetic closures. A full home day needs explicit evidence of work only at home and no conflicting work or absence evidence. The upper bound counts every unresolved day that could still qualify. These are identification bounds, not confidence intervals.

| Model footprint | Employed | Own journey | Confirmed full home | Unresolved | Neither | Full home bounds |
|---|---:|---:|---:|---:|---:|---:|
| 44 municipalities | 225,961 | 133,790 | 15,252 | 30,888 | 46,031 | 6.75–20.42% |
| Seven districts excluding Wolfsburg city | 289,210 | 170,677 | 19,667 | 40,378 | 58,488 | 6.80–20.76% |

Own journeys fall below the diagnostic ±3 percentage-point band with both sets of weights in both geographies. The gaps are −5.90 and −6.26 points for the municipalities, −6.10 and −6.46 for the districts. Both sets of full-day bounds include both SrV values and extend beyond the band. The archived broad work-purpose check uses a different purpose, geography and weekday definition. Its historical verdict cannot be carried forward to this comparison.

### Where the additional home days come from

The state stage records the initial draw and the adjusted counts in `home_office_by_distance.csv` in the **same run**. [ADR-0255](../../../decisions/ADR-0255-shift-protection-and-home-office-by-distance.md) uses national MiD shares for those distance targets. Regional MiD and SrV serve as separate comparisons. Comparable residents have a usable reporting-day state and distance. Their initial column includes 12,090 inherited home days. The stage fills the remainder of each distance target with eligible replacements. For other assigned workers it applies the fraction selected among eligible comparable workers in the corresponding distance band. All six outside rows use that transfer. Distances over 200 km use the pooled 100 km and above rate.

| Allocation scope | People in stage report | Initial home incl. inherited | Inherited | Matched replacements | Final home | Net change |
|---|---:|---:|---:|---:|---:|---:|
| MiD comparable | 151,773 | 14,571 | 12,090 | 6,216 | 18,306 | +3,735 |
| Outside that comparison | 277,611 | 6,720 | 0 | 15,051 | 15,051 | +8,331 |

All five comparable bands reach their integer targets, with the largest absolute difference from the survey share below 0.005 percentage points. The resulting replacement counts total 21,267 against 9,201 in the initial draw. **8,331 of the 12,066 net additions (69.05%) arise outside the comparison group.** The two largest increases there occur below 10 km (0 to 4,242) and above 200 km (91 to 2,306). The stage report includes workers outside the employment flag. Of the 21,267 replacements, 20,944 concern employed residents, including 14,728 outside the comparable group. All replacements found a donor, including 5,081 diaries without trips.

The initial draw has no separately executed set of final journeys. Subtracting these counts cannot establish how many workplace trips the transfer displaced. The next comparison should hold the population, observed distance targets, shift rules and seed fixed and vary only the transfer outside the comparable group. Evaluate actual own journeys and full-day bounds again before deciding whether to change that transfer. The present measurement changes no allocation parameter.

### Why the commute field is still empty

Of 1,129,479 residents, 528,659 are employed and 366,749 of them have a commute decision. That leaves 161,910 empty fields (30.63%), including 8,028 people absent for the day. For the other 153,882 the effective diary gives the following single-code evidence. The categories describe the source and do not replace the stricter full-day test above.

| Effective evidence for present residents without a decision | People |
|---|---:|
| Did not work | 56,267 |
| Home only in the derived location field | 15,558 |
| Usual workplace | 4,727 |
| Other workplace | 2,374 |
| Worked, place unknown | 22,154 |
| No usable answer on work | 52,802 |

Of these present residents, 537 had an earlier whole-chain repair. This explains all 392 cases where the original diary contained a direct work or business leg. Among all employed residents, 181,110 initial paper interviews lack the work response. The absence of that response cannot establish work at home.

Across the entire employed population the stricter classification confirms 35,844 full home days and leaves 74,971 more possible. Of the confirmed days, 27,886 (77.80%) still have travel. The audit flags 3,504 conflicting records, which can overlap other categories. Complete journeys identify 307,826 people with a visit to their own workplace, compared with 286,773 after limiting trips to the simulated area. Separately, 1,021 of 5,844 overnight returns had no suitable morning slot and remained at the end of the day. This timing limitation is distinct from the shift protection check.

## What this run controls

The measured population is the treatment of the separate 60-batch #709 comparison at `806c9bf63`, with seed 1234. A first preflight using the later combined branch at `b621e6c41` marked the population stale. That branch changes four SrV student and education files and three derived district targets for work by employment status, adult education and work time. All seven enter the PopulationSim input fingerprint. No stale population was used. We selected the original treatment code and its own inputs. The paired regional SrV estimates, computed on the same respondents with two weight series, are used as external comparators. They do not reweight the model.

The resident workday modules and tests are byte-identical in Git to the resident part of [#792](https://github.com/TUBS-IVS/eqasim-bs/pull/792) at `894053477`. These seven paths also match main at `431c4ec83` after the merge of #792. The run excludes the later #709 Peine workplace changes and the downstream reference refresh. The incoming-worker pipeline is outside this resident run. The temporary combined revision is `2ef40fbe277ba973bd24c13fa0d35f60b5fa8cc4`. Its complete source can be reconstructed from the two input revisions with the following paths.

```bash
# In an isolated checkout of 806c9bf63, obtain the resident code from 894053477.
git restore --source=894053477 --worktree -- \
  braunschweig/synthesis/commute_day/{home_targets,matching,state_stage,trips_day_stage}.py \
  tests/{test_shift_home_office,test_commute_day_matching,test_commute_day_stages}.py
```

The resident run ends at `braunschweig.synthesis.portal_trips.trips_final`. General absence, work and education locations, assigned commute distance, replacement, complete day journeys and journeys with portals are included. No external workers, secondary activity locations, regular workplace export or MATSim events were generated. Use `--resident-stages` only for complete trusted stage caches. On the December 11 export all seven consumed fields matched the projection for all 1,129,499 residents. The usual audit retains its independent export check.

## Reproduction on a trusted host

Use the locked environment. The two #709 folders under `$PAIR` must be the archived off/on arms. The reference `$DEC` is the December 11 production archive. Run the measurement commands from the #419 audit checkout. Keep respondent identifiers, raw surveys and caches on the authorised host. The audit emits aggregates only. The cache helper works entirely inside the authorised environment.

```bash
A=docs/runs/artifacts/commute-day-school-replay-2026-12-15
python -B - "$PAIR" < "$A/diaries.py"
```

Prepare an isolated server run using [the project launcher](../../../codebase/notes/isolated-server-runs.md) at the combined revision with Java source `8f0d5d75d6cff51204a2c4c6e1a8ba665648e955`. Start from a physical copy of `$PAIR/on/cache`. Take the treatment run overlay with the same working directory, output path, prefix, population work directory, seed and 100% sample. Set the sole target to the final resident trips stage above and set `commute_day_shift_home_targets_enabled` to true. Keep shared cache use and export disabled. The helper adds only physically copied, checksum-verified stages independent of the old donor cache and population. It also copies the treatment map to the isolated work directory. Existing data in the source folders must stay untouched.

```bash
python -B - "$DEC" "$PAIR/on" "$RUN" < "$A/reuse_inputs.py"
python scripts/isolated_run.py gate "$RUN" --write
# Verify PopulationSim and completed donors are hits before launching.
python scripts/isolated_run.py launch "$RUN"
python scripts/isolated_run.py status "$RUN"
# After successful completion, use the regional package prepared for the December comparison.
python -m scripts.audit_home_office --resident-stages --srv-reference "$REGIONAL_JSON" \
  --run-root "$RUN" --output logs/ho419/school-results
```
