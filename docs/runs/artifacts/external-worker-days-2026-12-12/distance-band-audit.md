# External employee reporting days in the 100% replay

The denominator for each band is its full registered external workforce. The [quota audit](external_worker_quota_check.csv) gives these denominators, the [regional comparison](external_worker_days_vs_srv.csv) gives total day outcomes, and the [run manifest](../../external-worker-days-2026-12-12.yml) identifies the archive, seed and implementation.

- **Usual workplace visit** counts `onsite`, `home_visit` and `elsewhere_visit`. Each person is counted once, including visits on mixed days.
- **Full home office** counts `home`, a home-working day without a visit to the usual workplace.
- **Neither** counts `free` and `elsewhere`. It includes a non-working day or work elsewhere without a visit to the usual workplace.
- **Shift protection** covers an allocated or activity-derived early, late or evening/night shift. Both `home` and `home_visit` are barred for protected workers. The run manifest records zero overlaps for the full stock, which implies zero in each subset. Free days remain possible for protected workers.
- The model uses the estimated full home-to-work distance. The model's ≥100 km band uses the MiD reference `100_200`, which includes the survey value 200 km encoding 200 km or more. The run manifest reports zero distance fallbacks to the gate.

## Applied MiD 2023 quotas and reconciliation

The quota audit weights each origin's MiD rate by its registered employees within the band. It records both the fractional expectation and the rounded target, alongside the assigned count. Aggregating the home counts includes 284 mixed home days with a workplace visit. Among employees with neither a visit nor full home office, 3,115 worked elsewhere without visiting the usual site. In the shortest band, applying even the largest eligible mixed fraction (12.01%) to all the assigned home days gives less than half a person. The assigned home days in that band are therefore all full home office.

The [MiD input](../../../../eqasim-data/data/braunschweig/mid/mid2023_external_worker_days.csv) is a weighted weekday extract. The table below groups its national outcomes to match the reporting-day measures. The [run manifest](../../external-worker-days-2026-12-12.yml) records how many external workers use direct, blended and national-only rates.

| Distance | MiD DE sample (effective sample) | Usual workplace visit | Full home office | Neither | Any home office | Free |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| <10 km | 19,082 (3,424) | 62.97% | 7.87% | 29.16% | 8.16% | 26.15% |
| 10 to <25 km | 14,260 (2,382) | 59.55% | 10.48% | 29.96% | 10.62% | 26.71% |
| 25 to <50 km | 8,012 (1,370) | 57.49% | 13.91% | 28.61% | 14.14% | 26.06% |
| 50 to <100 km | 2,724 (521) | 49.55% | 22.98% | 27.47% | 23.42% | 22.96% |
| ≥100 km | 781 (176) | 33.26% | 33.11% | 33.63% | 33.12% | 27.19% |

For ≥100 km the four possible reference rows, the registered stock and the two unrounded quota expectations admit a unique integer mix at the precision of the stored data. The counts using reference rows `05`, `06`, `09` and `DE` are 2,790, 978, 1,080 and 16,279. This was checked by enumerating the possible `DE` count from 0 to 21,127 and solving the three audit equations for the remaining counts. The reconstructed MiD shares for that stock before assignment are 33.58% workplace visit, 32.86% full home office and 33.56% neither. The `DE` group pools multiple origin Länder, and assignments and rounding operate on the actual Länder with shift eligibility constraints.

## Evidence and remaining gap

Recovering the other exact band outcomes requires the per-band breakdown of mixed home days and work elsewhere without a visit. The archived local tables give each quota by band and the realized three-way split for the whole region. The MiD shares in this audit are input rates subject to integer allocation by origin and shift eligibility.

The verified stage output schema groups `external_worker_days.csv` by `land`, `distance_class`, `reference_land`, `regional_weight`, `day_state`, `protected_shift` and `workplace_visit`, with a `persons` count. The requested full band check can sum `persons` by `distance_class` and the three outcome definitions above, recount the two audited quotas and count the protection/home overlap directly. The expected saved file is the production replay aggregate `external_days/external_worker_days.csv`. SSH timed out on port 22, including an attempt outside the sandbox. The targeted local file search found the committed summaries and MiD input. All results here use existing aggregates and the [documented model rules](../../../../docs/decisions/ADR-0234-external-worker-reporting-days.md).
