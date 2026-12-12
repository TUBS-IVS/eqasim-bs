# External employee reporting days in the 100% replay

This analysis covers the 68,630 registered external employees in the isolated reporting-day replay of `prod100_i748_joint_20261211b` documented in the [run manifest](../../../../docs/runs/external-worker-days-2026-12-12.yml). The replay used seed 1234 and rule commit `0419db93`. This audit uses the archived results at `b1d1ca4c`. All shares of employees in a distance band use the full registered stock in that band as their denominator.

| Usual commute distance | Registered | Usual workplace visit | Full home office | Neither | Protected shift with any home office |
| --- | ---: | ---: | ---: | ---: | ---: |
| <10 km | 49 | — | 4 (8.16%) | — | 0 |
| 10 to <25 km | 1,093 | — | — | — | 0 |
| 25 to <50 km | 11,083 | — | — | — | 0 |
| 50 to <100 km | 35,278 | — | — | — | 0 |
| ≥100 km | 21,127 | — | — | — | 0 |
| **Total** | **68,630** | **32,469 (47.31%)** | **16,218 (23.63%)** | **19,943 (29.06%)** | **0** |

- **Usual workplace visit** counts `onsite`, `home_visit` and `elsewhere_visit`. Each person is counted once, including visits on mixed days.
- **Full home office** counts `home`, a home-working day without a visit to the usual workplace.
- **Neither** counts `free` and `elsewhere`. It includes a non-working day or work elsewhere without a visit to the usual workplace.
- **Shift protection** covers an allocated or activity-derived early, late or evening/night shift. Both `home` and `home_visit` are barred for protected workers. The run manifest records zero overlaps for the full stock, which implies zero in each subset. Free days remain possible for protected workers.
- The model uses the estimated full home-to-work distance. The model's ≥100 km band uses the MiD reference `100_200`, which includes the survey value 200 km encoding 200 km or more. The run manifest reports zero distance fallbacks to the gate.

## Applied MiD 2023 quotas and reconciliation

The audit's unrounded rates are weighted by the number of registered employees using each residence reference within the band. The two quotas are rounded and applied independently by band. The shares in parentheses below are calculated from the assigned counts.

| Distance | Any home office, unrounded rate | Target = assigned (share) | Free, unrounded rate | Target = assigned (share) |
| --- | ---: | ---: | ---: | ---: |
| <10 km | 7.21% | 4 (8.16%) | 23.52% | 12 (24.49%) |
| 10 to <25 km | 9.80% | 107 (9.79%) | 27.06% | 296 (27.08%) |
| 25 to <50 km | 13.39% | 1,484 (13.39%) | 27.36% | 3,032 (27.36%) |
| 50 to <100 km | 22.57% | 7,962 (22.57%) | 22.11% | 7,800 (22.11%) |
| ≥100 km | 32.87% | 6,945 (32.87%) | 26.92% | 5,688 (26.92%) |
| **Total** | **24.04%** | **16,502 (24.04%)** | **24.52%** | **16,828 (24.52%)** |

Each of the ten stored targets equals both the rounded expected count and the assigned count. The band denominators sum to 68,630 and the three regional outcomes sum to the same value. The stored regional rates agree with the counts. The difference between all home days and full home office is 284 `home_visit` days. The difference between neither and free is 3,115 `elsewhere` days without a visit. The <10 km band necessarily has zero `home_visit` assignments. All applicable MiD cells have `home_visit / (home + home_visit)` ≤12.01%, so even applying the largest fraction to all four home days yields less than half a person before rounding. Splitting the four over different origin cells preserves the zero result.

The [MiD input](../../../../eqasim-data/data/braunschweig/mid/mid2023_external_worker_days.csv) is a person-weighted MiD 2023 weekday home-office-module extract with known commute distance and work status/location. Mixed visits use usable trip diaries among the relevant home or other-workplace group. The national rows give the following reference shares. The model uses the residence Land estimate at Kish effective sample size ≥100, a blend between 25 and 100 and the national rate below 25 or when the cell is missing. In the complete replay 6,620 workers (9.65%) used direct Land estimates, 22,850 (33.29%) used blended estimates and 39,160 (57.06%) used national rates alone.

| Distance | MiD DE sample (effective sample) | Usual workplace visit | Full home office | Neither | Any home office | Free |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| <10 km | 19,082 (3,424) | 62.97% | 7.87% | 29.16% | 8.16% | 26.15% |
| 10 to <25 km | 14,260 (2,382) | 59.55% | 10.48% | 29.96% | 10.62% | 26.71% |
| 25 to <50 km | 8,012 (1,370) | 57.49% | 13.91% | 28.61% | 14.14% | 26.06% |
| 50 to <100 km | 2,724 (521) | 49.55% | 22.98% | 27.47% | 23.42% | 22.96% |
| ≥100 km | 781 (176) | 33.26% | 33.11% | 33.63% | 33.12% | 27.19% |

For ≥100 km the four possible reference rows, the registered stock and the two unrounded quota expectations admit a unique integer mix at the precision of the stored data. The counts using reference rows `05`, `06`, `09` and `DE` are 2,790, 978, 1,080 and 16,279. This was checked by enumerating the possible `DE` count from 0 to 21,127 and solving the three audit equations for the remaining counts. The reconstructed MiD shares for that stock before assignment are 33.58% workplace visit, 32.86% full home office and 33.56% neither. The `DE` group pools multiple origin Länder, and assignments and rounding operate on the actual Länder with shift eligibility constraints.

## Evidence and remaining gap

The dashes mark missing exact counts and shares in the accessible artifacts. The [quota audit](../../../../docs/runs/artifacts/external-worker-days-2026-12-12/external_worker_quota_check.csv) contains band counts for `home + home_visit` and `free`. The [regional comparison](../../../../docs/runs/artifacts/external-worker-days-2026-12-12/external_worker_days_vs_srv.csv) supplies the three mutually exclusive outcomes for the whole region. These summaries omit the band breakdowns of `home_visit` and `elsewhere` needed to recover the remaining cells. MiD reference rates describe the input to the allocation. Fractions drawn from those rates would give expectations subject to separate integer allocation by origin Land and shift eligibility.

The verified stage output schema groups `external_worker_days.csv` by `land`, `distance_class`, `reference_land`, `regional_weight`, `day_state`, `protected_shift` and `workplace_visit`, with a `persons` count. The requested full band check can sum `persons` by `distance_class` and the three outcome definitions above, recount the two audited quotas and count the protection/home overlap directly. The expected saved file is the production replay aggregate `external_days/external_worker_days.csv`. SSH timed out on port 22, including an attempt outside the sandbox. The targeted local file search found the committed summaries and MiD input. All results here use existing aggregates and the [documented model rules](../../../../docs/decisions/ADR-0234-external-worker-reporting-days.md).
