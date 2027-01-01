# Comparing the 2025 run with the census date

What a full run of 2025 is compared with, which differences between the two runs are wanted, and what to settle before it is judged. The input of 2025 is decided in [ADR-0305](../../decisions/ADR-0305-regional-private-household-input-for-2025.md), who is counted in [ADR-0312](../../decisions/ADR-0312-population-of-private-households-behind-a-switch.md). This page holds no figures, only where they are.

## The same in both years

- **People:** residents of private households. Residents of care homes, dormitories and other shared accommodation are in neither population.
- **Method:** code, controls, weights, random seed and household swap. `configs/overlays/bs_2025.yml` may differ from the census run only in its input. The test `test_the_2025_overlay_differs_from_the_census_run_only_in_its_input` holds the full list.

## Different on purpose

| | Census date | 2025 |
|---|---|---|
| Cell file | CleanCensus 2022: all residents, and a column with those outside private households | prepared grid: private residents only |
| `private_households_only` | `true`: the stage takes the others out and aligns the household sizes | `false`: done while the input was prepared. With `true` the stage stops at this grid |
| Alignment of the household sizes | per municipality, six and more counts as six persons | while the input was prepared, with its own rule ([ADR-0312](../../decisions/ADR-0312-population-of-private-households-behind-a-switch.md), section "Decision") |
| Cells | cells of the census | also sites built since |

Below the municipality, the change between the two years was checked against registers in the districts of Braunschweig, Salzgitter, Wolfsburg,
Peine and Cremlingen. [ADR-0314](../../decisions/ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md), section "Rejected", has the errors. Elsewhere the change within a
municipality rests on buildings and ages alone.

## The twin of the 2025 run

Compare with run b of the [record of the three runs](../../runs/popsim-private-households-100pct-2027-01-01.yml). It has the production settings of the census date and the random seed of production, and ends at the home. Run a of that record still counts all residents, so it is no twin.

## Before the run is opened

0. **Rounding.** 2025 has more cells with few people, so rounding to whole households and persons alone makes a larger error per cell. Report the error of the rounded targets of both years beside the error of the run. Do not widen the limit for it: the [control run](../../runs/popsim-2025-home-100pct-2027-01-01.yml) had such an allowance in rule 5 and did not need it ([ADR-0314](../../decisions/ADR-0314-the-population-of-2025-is-production-for-the-model-year-2025.md), section "How it was judged").
1. **Limits from chance.** Two equal runs already differ. Take the limits from the [spread between equal runs](spread-between-equal-runs.md), not from a guess, and write them down first. A difference above the spread has a cause, but is no error by itself: 2025 has other targets and more cells.
2. **Persons of the region.** Compare with the private residents before rounding and report both. Every square kilometer is rounded on its own, so the rounded target is lower. A rule on the rounded target was missed for this reason (record, entry "Why rule 2 was missed").
3. **Large households.** Compare their number and the persons in them. At the census date the two go in opposite directions (record, entry "Large households against the census").
4. **Checks against all residents.** The general population validation and `scripts/run_bs_validation.py` compare with official tables of all residents. Both years have fewer persons there by construction, above all among the oldest. The report says so. It judges the total of a census-date run against the private residents of its own cells. For 2025 it does not judge the total.

## What the twin cannot show

It ends at the home, and so does the [control run of 2025](../../runs/popsim-2025-home-100pct-2027-01-01.yml), which was judged against it. Trips, cars and traffic have not been compared for either population.
