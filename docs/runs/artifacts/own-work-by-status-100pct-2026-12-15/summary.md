# Own workplace by employment status in the 100% resident population

**Keep the control off by default.** On the completed day, the part-time gap
falls from 4.91 to 1.12 percentage points against education-adjusted SrV.
Full-time and overall gaps also fall. Fewer marginally employed residents and
apprentices visit their workplace. This shift fails the safeguard against
moving the error into other groups. Leave #419 open. The comparison can be
reproduced with `braunschweig.population.popsim.own_work_by_status_kreis_control`
set explicitly to `"off"` or `"on"`. Both arms leave the home-office rules unchanged.

## Own workplace on the completed day

The model columns count people with at least one physical workplace arrival,
then give their share of the indicated group. Differences are percentage points
from unrounded rates. SrV percentages use education-adjusted and original survey
weights respectively. A dash means insufficient support for release.

| Employment | OFF | ON | ON minus OFF | SrV adjusted | SrV original |
|---|---:|---:|---:|---:|---:|
| All | 137,280 / 225,819 (60.79%) | 138,691 / 226,147 (61.33%) | +0.54 | 65.47% | 65.11% |
| Full-time | 94,262 / 148,522 (63.47%) | 94,456 / 148,379 (63.66%) | +0.19 | 65.68% | 65.15% |
| Part-time | 32,210 / 51,156 (62.96%) | 34,401 / 51,532 (66.76%) | +3.79 | 67.87% | 67.58% |
| Marginal | 6,449 / 12,728 (50.67%) | 5,739 / 12,791 (44.87%) | −5.80 | — | — |
| Apprentice | 3,155 / 8,981 (35.13%) | 2,872 / 8,990 (31.95%) | −3.18 | — | — |
| Other employed | 1,204 / 4,432 (27.17%) | 1,223 / 4,455 (27.45%) | +0.29 | — | — |

The three primary final gaps shrink with either weighting. Against adjusted SrV
the overall absolute gap is 4.68 → 4.14 points and full-time is 2.22 → 2.02.
The primary pre-day comparison also improves for part-time and the mean of the
two absolute gaps. With original weights the part-time improvement remains but
the mean does not improve. These checks use unrounded rates, with the original
weights as a sensitivity. Overlapping groups prevent release of some pre-day rates.

The part-time numerator grows by 2,191 while marginal employment and apprenticeship
lose 993 together, despite slightly larger populations in both. The part-time
population share changes from 22.65% to 22.79%, full-time from 65.77% to 65.61%.
Holding the five OFF group weights fixed, sum each OFF share times the change
in that group's arrival rate. The gain is 0.537 points vs 0.536 observed.
Part-time contributes +0.859, marginal employment and apprenticeship together
−0.454. Changes in group size explain little of the overall change.
On the matching pre-day status base the absolute gaps for marginal employment
and apprenticeship both increase under **each** weighting. This additional
private check reports only the direction to protect overlapping samples.
The completed-day SrV comparison for these smaller groups remains withheld.

Business trips without an own visit fall from 7,864 (3.48%) to 6,134 (2.71%).
The share with **either** kind of work trip falls from 64.27% to 64.04%.
Gains in own visits therefore coexist with fewer participants under the broader
definition. The actual all-district broad count barely moves (363,414 to 363,454
among 984,717 and 984,752 residents aged 14+). Fixed broad targets and a residual
that pools smaller groups with non-visitors permit this trade-off. The comparison cannot identify individual reclassifications.

## Where the part-time gain survives

The following stages use the #809 cohort throughout, with 51,156 people OFF
and 51,532 ON. The original diary and the physical plan differ slightly.

| Stage | OFF | ON | Difference in points |
|---|---:|---:|---:|
| Original diary | 34,963 (68.35%) | 37,385 (72.55%) | +4.20 |
| Physical plan before day rules | 34,967 (68.35%) | 37,377 (72.53%) | +4.18 |
| General absence applied | 33,318 (65.13%) | 35,663 (69.21%) | +4.08 |
| Both absence rules applied | 33,226 (64.95%) | 35,517 (68.92%) | +3.97 |
| Completed day after diary changes | 32,210 (62.96%) | 34,401 (66.76%) | +3.79 |
| After portal clipping | 30,931 (60.46%) | 33,037 (64.11%) | +3.65 |

About 91% of the pre-day part-time gain survives. Diary changes alone reduce
the gain by 0.18 points. In each arm their effect on the level is larger
(−1.99 and −2.17 points). The private full-time check also finds a positive gain
before and after absence and after substitution. Each step reduces the gain.
No exact full-time intermediate rates are released.
After clipping the full-time shares are 57.33% and 57.51%. Clipping removes
out-of-area destinations, so those rates do not measure the SrV outcome.

For every employed resident in each arm, neither own nor business participation
changed outside absence and executed diary changes. No absent resident received
a replacement. This rules out double removal by these mechanisms. It does not
resolve whether the MiD distance shares should include absentees in their base.
Treat that as a separate question. The plausible full-home ranges (5.17–18.86%
and 5.20–19.02%) both include adjusted SrV (12.73%) and original SrV (14.18%).

## Other checks

* All 536 shared cells, including 320 hard cells, meet tolerance in both arms.
  All 24 additional soft cells pass. Their mean absolute error is 0.0225 points,
  maximum 0.076. For example, district 03101 has 8.804% part-time own arrivals
  vs 8.808% requested among people aged 14 and over. Control fit is in-sample.
* Mean absolute error in points changes from 0.037 to 0.039 for employment,
  0.048 to 0.051 for broad work, 0.006 to 0.004 for shift classes and 0.005
  to 0.004 for trip classes. The 40 school-by-age checks deteriorate slightly
  (0.039 to 0.060, maximum 0.119 to 0.193). The 24 overall school checks improve
  from 0.027 to 0.024. Early and late work days change from 38,153 to 38,132
  and 13,121 to 13,129 respectively.
* All five MiD distance targets match in each arm. Every protected present
  worker arrives (515 and 521). No replacement fails. Distinct replacement
  diaries increase from 4,165 to 4,199. Assigned straight-line commute distance
  averages 32.58 and 32.59 km.
* Across 1,129,493 and 1,129,562 residents, there are 3,245,255 and 3,247,173
  physical day trips excluding artificial closures and portal legs. Mobile
  shares are 83.72% and 83.70%. Car driver share falls from 40.05% to 39.94%,
  walking rises from 24.60% to 24.62%, bicycle from 12.85% to 12.92% and public
  transport from 10.08% to 10.11%. Car passenger share is 12.42% and 12.41%.
  Sex and education shares each change by less than 0.03 points. District and
  weekday tables do not support a complete comparison after disclosure checks.

## Population, time and attribution

* PopulationSim uses a single additional soft partition within the existing work totals.
  The controls cover ages 14 and over by employment status (MiD P_BKAT).
  The broad category includes an own workplace or a business trip. The new partition
  separates full-time and part-time own arrivals from everyone else. It neither creates
  visits nor changes home-office probabilities. ADR-0253 adjusts the empirical rates once.
* The private pre-day test compares those status groups on original Tuesday to Thursday
  diaries in the 44 covered home municipalities to SrV participants without all-day
  absence. The final comparison keeps the #809 definition of employment (P_TAET),
  the same original weekdays and the same home municipalities. Its reference includes
  absences and requires a valid V_WOHNUNG_HO answer (8,016 respondents). Do not
  subtract the two gaps to infer a causal effect. Even the employment definitions differ.
* Follow a fixed cohort **within** each arm through the initial physical plan, general
  absence, additional long-distance absence, replacement and portal clipping. Compare
  rates **across** arms. The resident draws differ, so matching people by synthetic
  identifier across arms would be invalid. The outcome counts people at least once
  before portal clipping. It is neither a count of trips nor a MATSim measurement.
* The historical #809 figure of 60.76% used an earlier draw. The earlier separation
  between broad participation and business-only days describes the *same* gap from
  another angle. Do not add it to losses along the plan stages. Use the paired OFF
  result here. No blanket reduction in home working follows from a workplace gap.

## Reproduction on a trusted host

The initial solves used `0ef7cf6942c15ffba82143c9753200f747d577fd`, seed 1234,
100% and the same school controls. OFF also produced shared transport supply. ON
stopped at home cells and initial diaries. Solver times were 53 min 39 s (7 workers)
and 81 min 23 s (5 workers). Different resources preclude a speed comparison.
Both used 60 batches, 173 parts, 218,097 seed households and 485,709 seed persons.
The control audit compares resolved settings, common seed columns, fields, targets
and solve geographies. It checks the realized household and person rosters.

Both daily replays used `82fa43f4e73fe6e89f972989ec7f3124e5acdbec`, with #809 and
#810 integrated, and Java `c158eb0cfcfe78aa7c567f9f7210c30e89a4acee`.
The solver inputs and logic were unchanged. Reuse the matching initial draw,
home cells, initial diaries and pseudonym map from each arm. Keep shared network
supply. Rebuild changed school/childcare and workplace assignment stages and
their dependants. OFF reused 53 stages and ran 8, ON reused 47 and ran 14.
Both ended at `braunschweig.synthesis.portal_trips.trips_final` on 16 December.
The first OFF run's downstream outputs do not enter the comparison.

If the temporary solve files have been packed, first restore them in the private
run root with `tar --zstd -xf solve-intermediates.tar.zst` after checking
`sha256sum -c solve-intermediates.sha256`. The completed daily replays are separate.

Use absolute paths for the source checkout ($SRC), private root ($ROOT) and local
licensed SrV directory ($RAW). Prepare the reference in the licensed environment.
Only the protected aggregate travels to the run host. Its SHA-256 here was
`a9972c507b5c6765ead81359902eb8dfbcfb768a2f5cfb04ac19b58b80688c61`.

```bash
cd "$SRC"
python scripts/audit_home_office.py --prepare-srv --srv-raw "$RAW" \
  --own-work-by-status --output "$ROOT/srv2.json"

A="$SRC/docs/runs/artifacts/own-work-by-status-100pct-2026-12-15"
SCHOOL="$SRC/docs/runs/artifacts/popsim-school-age-100pct-2026-12-15"
for arm in off on; do
  (cd "$ROOT/pair/$arm/eqasim-bs" && python -B - "$arm" < "$SCHOOL/audit.py")
done
(cd "$ROOT/pair/on/eqasim-bs" && python -B - < "$A/compare_controls.py")
python -B - "$ROOT/combined" "$ROOT/srv2.json" < "$A/check_outcomes.py"
python scripts/audit_home_office.py --resident-stages --own-work-by-status \
  --run-root "$ROOT/combined/off" --run-root "$ROOT/combined/on" \
  --srv-reference "$ROOT/srv2.json" --output "$ROOT/days"
```

Keep the batch extracts, household support checks and unrounded diagnostics private.
Only report supported aggregates. A protected intermediate value is unknown to
the reader, never zero. No external commuters, MATSim simulation or independent
validation of travelled journeys are included.
