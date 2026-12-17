# Weekday allocation for marginal employment, #419

**Keep the workplace control off.** D recovers 94% of the increase in
absolute error from A to C for marginal workers. It misses the original
adoption rule by 0.070 percentage points (pp) under the primary weights.
There is no evidence for a new home-office adjustment.

## Completed resident day

Count each person aged 14+ in the four employment statuses once, including
people without trips or away all day. Compare physical visits to the own
workplace before portal clipping for Tue–Thu in the 44 SrV home municipalities.
The sample includes people without a home-office answer. The historical #809
cohort uses a different employment indicator and survey filter.

| Status | SrV adjusted (original) | A | B | C | D |
|---|---:|---:|---:|---:|---:|
| All four | 64.92% (64.63%) | — | — | — | — |
| Full-time | 65.76% (65.25%) | — | — | — | — |
| Part-time | 68.01% (67.71%) | — | 66.69% | — | 66.92% |
| Marginal | 49.83% (51.08%) | 50.67% | 44.87% | 47.73% | 48.93% |
| Apprentice | 48.57% (48.36%) | 35.13% | — | 43.24% | 43.32% |

D has 34,555 visits among 51,637 part-time workers, 6,203 among 12,677
marginal workers and 3,828 among 8,837 apprentices. D improves the
apprentice share by 8.19 pp over A. Visits to education among apprentices
aged 18–29 are 35.27%, versus 35.12% in C and 34.76% in A. The adjusted
SrV value is 31.56%. A visit to education need not be a vocational school visit.

A dash marks an overlapping cohort with a withheld model share. Only
directional checks on the trusted host use those comparisons.

Both weights give the same rankings for D. D is closer to SrV than
B for all five comparisons. Relative to A, D is closer for the overall
group, full-time, part-time and apprenticeship. Relative to C, D is
closer overall, for part-time, marginal employment and apprenticeship.
Full-time is less accurate than C. The original decision rule requires
all five checks to pass. The single failure is marginal employment versus A.

For the initial physical plan, D has higher participation than C in every
group except apprentices. After the day rules, apprentices move just above
C and full-time moves below it. The private checks verified that changes
to physical work flags occur only through absence and diary replacement.

## Where the change survives

| Marginal workers in the fixed comparison area | C (12,685) | D (12,677) |
|---|---:|---:|
| Physical initial plan | 6,484 (51.12%) | 6,659 (52.53%) |
| After general absence | 6,184 (48.75%) | 6,322 (49.87%) |
| After long-distance absence | 6,159 (48.55%) | 6,291 (49.63%) |
| After diary changes | 6,055 (47.73%) | 6,203 (48.93%) |

The gain of 1.41 pp at the initial plan becomes 1.20 pp on the completed
day. The rows follow fixed people within each draw. Identifiers cannot
be paired across draws. D has 12,746 executed replacement diaries across
all residents. All five comparable home-office distance targets are met.
All 547 protected workplace arrivals are retained and no substitution is
unmatched.

### Sensitivity to survey weights

Against the primary SrV estimate the absolute gaps are 0.8333, 4.9670,
2.1010 and 0.9034 pp for A through D. With the original weights the gaps
are 0.4076, 6.2079, 3.3419 and 2.1443 pp. A and D would tie at 49.7995%.
The primary estimate is just 0.0350 pp above this point. Nine additional
visits at D's fixed denominator would suffice for the primary point
criterion. This is a sensitivity calculation only.

To assess sampling sensitivity, sum the weight and weighted indicator
per household in the 360-person SrV group. In each home district draw
its observed number of households with replacement 4,000 times in sorted
district and household order (NumPy default_rng, seed 1234, one array
of shape 4,000 by household count per district). Keep the school factors
and model shares fixed. The adjusted estimates have a standard deviation
of 4.16 pp, with D closer than A in 48.6% of replicates and closer than
C in 65.65%. Original weights give 3.85 pp and 36.68% and 76.98%.
Rounding is to the displayed precision. These figures describe sampling sensitivity. The calibration and comparison share survey
information and a single simulation seed cannot establish stability.

## What the weekdays can tell us

The regional SrV extraction covers 44 municipalities. The 360 respondents
aged 14+ in the marginal category reported only Tuesday, Wednesday or
Thursday. Counting each person with at least one own-workplace trip
(`V_ZWECK=1`) once, including non-travellers and all-day absentees in
the denominator, gives 49.8345% after the school adjustment and 51.0754%
with the original weights. This estimates the completed day. It gives
no Monday or Friday estimate. SrV covers less than 18 weekly hours and
MiD uses 11 to under 18, so the two groups overlap imperfectly.

The Regionalverband Großraum Braunschweig MiD 2023 tables (infas 7555,
version 2) show day-of-week differences in reported work among employees
(P34.3 B, PDF page 192) and place of work among respondents asked that
question (P35 B, page 194). The first includes work at home and the
second permits multiple answers. P9 (pages 65–66) distinguishes employment
extent. None provides marginal employment by weekday by physical workplace
visit. Multiplying percentages across these bases would change the estimand.

As a sensitivity check, national MiD diaries with `P_BKAT=3`, age 14+,
positive household ID and person weight, 0–50 trips, valid mobility and
`kernwo` 1–3 give 5,700 people. Count own-workplace trips excluding regular
business legs, weight by `P_GEW` and subtract the Monday–Friday mean from
the Tuesday–Thursday mean. The contrast is −0.44 pp. Its delete-one-household
jackknife standard error with fixed weights is approximately 1.13 pp.
Excluding holidays gives −0.53 pp. These national results are compatible
with a small difference of either sign. No regional multiplier was estimated.

## What changed in D

The previous [four-status comparison](../own-work-four-status-100pct-2026-12-16/summary.md)
defines A (production default), B (two explicit workplace groups) and C
(four explicit groups). D keeps the same education-adjusted regional
pooled input for marginal workers and apprentices, the same separate
district totals, rounding and employment reconciliation. D tests equal
initial visit rates for Tue–Thu and Mon/Fri among marginal workers only.
This is a working assumption. The end-of-day SrV value never enters the split.

For each eligible marginal worker use the recipient's employment status and
the weekday of the actual source diary, including weekend replacements and
imputed household members. In the actual seed pool 6,186 of 9,966 eligible
records belong to Tue–Thu. This unweighted fraction preserves the available
mix of records. It is not a survey estimate of the prevalence of work.

For a reconciled district part with M marginal workers, V own visits and
core fraction q, use qV and (1−q)V for visitors, q(M−V) and (1−q)(M−V)
for non-visitors. This fixes both target denominators. Business-only
diaries count as non-visits. Full-time, part-time and apprentice visits
plus the remaining people aged 14+ complete the eight disjoint cells.
No change to trip generation, absence rules or home-office substitutions.

## Evidence from the solve

- D contains 1,129,451 residents. All 44 upstream outputs match C.
  The same 485,709 donor rows reproduce every C label after regrouping.
  All 60 batches and 173 district parts retain the original targets.
- All 600 district checks pass, including 320 hard checks and the 64
  workplace cells. The largest workplace deviation is 0.0705 pp or less.
  The audit uses all eight solved cells in the denominator. The five
  source shares cannot be directly compared with the split cells.
- In the eight districts before day rules, 9,708 of 18,549 Tue–Thu
  marginal diaries and 5,936 of 11,343 Mon/Fri diaries contain an own
  visit (52.34% and 52.33%). The realised Tue–Thu share is 62.05%.
  These are donor diary indicators, before physical plan preparation.

## Reproduction on a trusted host

Use the same inputs and isolated 100% overlay as C. D ran from
`a62f61d1233f50840f5f083c32492d6c3143f691` at seed 1234 from 15:58:33 to
18:39:12 CET on 16 December. This run ends at the resident portal stage,
before MATSim. The quality checks at `7bfc2aa84b930a056c775e1998d205472e9a2bd8`
include a reporting fix to evaluate eight solved cells against five file
shares. The intervening model configuration change at #811 concerns two
later secondary location settings. Neither was used by the measured stages.

OLD is the A/B pair root. C and D are the measured run roots. Keep
the previous study's protected reports in `$C/../report/` and the input
cache in `$C/../upstream/`. Use the same protected SrV v3 file (REFERENCE),
a new private output directory (REPORT) and absolute paths throughout.
In the analysis checkout with the district data available, run the
[control evidence procedure](../own-work-four-status-100pct-2026-12-16/summary.md)
using D as the root argument. Pass the absolute root instead of its
basename to `ck["fit"]` so the result goes to D's quality directory.
Check the measured checkout separately when working in the analysis
checkout. Then run the following command.

```bash
TOOLS="$PWD/docs/runs/artifacts/own-work-weekday-100pct-2026-12-16"
cd "$D/eqasim-bs"
python -B - "$OLD" "$C" "$D" "$REFERENCE" "$REPORT" < "$TOOLS/verify.py"
```

All intermediate records, diagnostics and protected comparisons stay on
the trusted host. The released percentages are rounded after the decisions.
The integration branch later absorbed #813, which affects downstream
secondary destinations. The measured result belongs to the revision above.
