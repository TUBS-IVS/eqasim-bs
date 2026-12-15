# Daily shopping and the return trip, 15 December 2026

The outcome is the share of **daily shopping destinations outside the resident's home
municipality**. Each incoming shopping leg counts once regardless of where it starts. The
return to a fixed home affects the chosen shop but never counts as a second shopping trip.

## Population and reference

The archived 100% run `prod100_i748_joint_20261211b` used raw potentials (`linear`).
It assigned 241,186 daily shops in bounded problems across both passes. The comparison
uses 170,927 of those visits, by residents of the 44 SrV sample municipalities. Fallback
placements without an assigned subtype, fixed links and loops have no separate scored
daily shop in this population. The two-pass reconstruction uses the original order, seed,
unbounded fallback draws and adult anchor locations. It differs from the earlier #748
one-pass calibration rehearsal. The outcome is a synthesis choice before MATSim routing.

| Trip context | Model visits | Linear outside | SrV trips | SrV weighted outside |
|---|---:|---:|---:|---:|
| Home → daily shop → home | 81,942 | 18.78% | 2,352 | 7.20% |
| Remaining daily shops | 88,985 | 36.47% | 2,172 | 17.20% |
| All | 170,927 | 27.99% | 4,524 | 11.96% |

The survey uses the [committed target](../../../../eqasim-data/data/braunschweig/srv/srv2023_secondary_destination_shares.csv)
weights (GEWICHT_W_ZENSUS times the school correction). The direct group requires
E_START_ZWECK 19, V_ZWECK 8 and the next consecutive trip by that person ending at
home (19). The survey total reproduces the committed share within 1e-9. Direct trips
account for 52.42% of the weighted survey and 47.94% of the model. The latter uses the
chain after loop collapse, including 10,242 synthetic closing legs. The model imputes the
daily subtype whereas the survey reports purpose directly.

The linear gap of 16.03 percentage points (pp) splits into 5.55 pp from the difference
in direct rates, 10.03 pp from the remaining rates, and 0.45 pp from different group
proportions. The first two terms weight group gaps by the model's group proportions.
The last term applies the difference in proportions to the survey rates. This arithmetic
does not identify the causes of the remaining gap. Even making every direct shop local
would leave 32,456/170,927 = 18.99% outside.

## Paired contrasts

The outbound target has a median of 1,131 m and the independent `other` return
target 1,462 m. Their absolute difference exceeds 1 km in 34,555 of 81,942
direct cases (42.2%). Reusing the outbound random number for the return reduces
the median absolute discrepancy from 731 m to 154 m while keeping the two
conditional sampling rules. This preserves the marginal laws in expectation,
with no requirement that the two target distances be equal.

The code uses the original sampler throughout. Its inherited walk adjustment
(-0.5) gives locally decreasing thresholds in all 11 daily shop, 19 other and
23 home walking time bands. Counting the thresholds below a uniform draw still
gives a non-decreasing index into the sorted distances. A binary search on those
thresholds would not reproduce the run. The replay leaves this rule untouched.

All **170,927 control destination IDs match the archived placements**. The all-rate
denominator is always 170,927. The direct denominator is 81,942. Inward and outward
count switches across the home municipality boundary against the original return rule
under the same transform. Medians use placed straight-line distance on direct chains.

| Transform | Return rule | Outside, direct | Outside, all | All rate | Change (pp) | Inward | Outward | Median placed (m) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| linear | Original other, independent | 15387 | 47843 | 27.990% | 0.000 | 0 | 0 | 1656 |
| linear | Other, shared random number | 14804 | 47260 | 27.649% | -0.341 | 3842 | 3259 | 1604 |
| linear | Home, independent | 15808 | 48264 | 28.237% | 0.246 | 430 | 851 | 1664 |
| linear | Daily shop, independent | 14200 | 46656 | 27.296% | -0.694 | 1812 | 625 | 1580 |
| linear | Outbound distribution, independent | 14036 | 46492 | 27.200% | -0.790 | 2396 | 1045 | 1565 |
| linear | Copy outbound distance | 13560 | 46016 | 26.921% | -1.069 | 4788 | 2961 | 1521 |
| log | Original other, independent | 14759 | 45869 | 26.835% | 0.000 | 0 | 0 | 1473 |
| log | Other, shared random number | 14518 | 45628 | 26.694% | -0.141 | 3763 | 3522 | 1440 |
| log | Home, independent | 15187 | 46297 | 27.086% | 0.250 | 586 | 1014 | 1473 |
| log | Daily shop, independent | 13611 | 44721 | 26.164% | -0.672 | 1969 | 821 | 1391 |
| log | Outbound distribution, independent | 13546 | 44656 | 26.126% | -0.710 | 2490 | 1277 | 1372 |
| log | Copy outbound distance | 13310 | 44420 | 25.988% | -0.848 | 4814 | 3365 | 1317 |

The first four rules use the return's mode and travel time. The last two use the
outbound daily shop distribution, mode and travel time. All independent alternatives
use the original second uniform. Sharing the random number with the original
`other` rule removes 0.341 pp (2.13% of the linear gap) or 0.141 pp (0.95% of the
log gap). Many individual switches offset one another. Copying the distance combines
several changes and removes 1.069 pp (6.67%) or 0.848 pp (5.70%), respectively.
These contrasts are alternatives and cannot be summed.

A second way to isolate independence compares the last two rows within each
transform. Giving both draws the same conditional distribution and then sharing
the distance removes 476 outside visits (0.278 pp) under linear and 236 (0.138 pp)
under log. In the log arm the remaining 88,985 visits are 34.96% outside.
The largest remaining group starts away from home, shops and then goes home
(47,441 visits, 34.46% outside under log versus 15.86% in 1,270 SrV observations).

The effect survives two restrictions. On the 71,700 direct chains without a
synthetic closing trip the shared random number reduces outside visits by 412
under linear and 120 under log, copying the distance by 1,318 and 1,007. Among
the 49,305 with neither leg walking the reductions are 611 and 280 for sharing
the random number, 1,849 and 1,452 for copying the distance.

## Method and reproduction

On a direct round trip, a candidate at straight-line distance r has the same physical
distance in each direction. With desired distances a and b its distance cost is
`abs(r - a) + abs(r - b)`. Every candidate between a and b has the same minimum
distance cost. A shared distance removes this interval. Candidate search and scoring
are both repeated, so the results include any changes in the candidate set.

Only the return target of a direct round trip varies within a transform. The other
88,985 visits retain their outcome for that transform. All comparisons use the same
random state at the start of each problem. After evaluating the alternatives, the
replay continues from the linear control's state. Solving intervening problems in
order matters because the solver can select all candidates without consuming a draw.
The adult anchors for linked children stay as recorded, so this is a controlled comparison
and does not propagate changes to other household members. The one-seed effects are
model sensitivities. The SrV overall share has a reported standard error of 0.65 pp.
No survey confidence interval or W12 acceptance test is inferred from this replay.

Run [survey.py](survey.py) from a project checkout containing the committed reference
tables, passing the private SrV raw directory as the sole argument. For [replay.py](replay.py)
use the archived project checkout at ba218477f1af2600a2e4137a7f233a1bf0c7961d, the matching
trusted sibling `../cache` and the archived inputs. Use the pinned Linux eqasim environment
with chainsolvers f3301926. Point SCRIPT to this replay script. Use a fresh private directory
outside the checkout. The intermediates include restricted microdata and must remain private.

```bash
set -eu
umask 077
export REPLAY_SCRATCH="$(mktemp -d)"
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
for step in project collapse prepare solve summarize; do
    python "$SCRIPT" "$step" --workers 13
done
```

The projection and preparation steps are separate to limit peak memory. A stopped solve
can resume with the same scratch directory and identical inputs. The summary checks the
archive by destination identifier for every included visit before computing contrasts.
