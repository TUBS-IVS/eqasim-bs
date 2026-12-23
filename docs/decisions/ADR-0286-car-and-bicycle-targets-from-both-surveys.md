# ADR-0286 · 2026-12-23 · Car and bicycle targets per district come from both surveys

- **Status:** accepted (owner decision of 2026-12-23). No validation result is stated. In three districts the car register is now an input of the target and no longer an independent check of it.
- **Related:** [ADR-0089](ADR-0089-pt-subscription-per-kreis-control-three-groups-mid-x-srv.md) (the ticket groups keep the 5-point rule). Issue [#868](https://github.com/TUBS-IVS/eqasim-bs/issues/868); the earlier issue #99 (registrations as a car control). State: data record `blended_kreis_targets`, data record `kba_private_cars_per_household`, feature text [regional-control-targets](../features/regional-control-targets.md). Code: `braunschweig.popsim.blended_targets` (`BlendConfig.always_blend`, `tilt_to_mean`), `scripts/build_blended_kreis_targets.py`, `scripts/build_private_cars_per_household.py`.

## Context

The district targets for cars and bicycles per household blend two surveys, MiD 2023 and SrV 2023. Until now a district was mixed by sample size only if the surveys differed by at most 5 points in every category. Where they differed more, the SrV was dropped and the MiD row was moved 30 % toward the regional mean. A district could therefore get a target outside both surveys. Braunschweig was the clearest case; Salzgitter, Helmstedt and Wolfenbüttel were slightly outside. Compare the old and new tables in the git history of `target2026_number_of_cars_by_kreis.csv`.

Both tables are inputs of the population step. The car table is a hard control of PopulationSim, the bicycle table a soft one. A target outside both surveys moves the synthetic population away from every data source.

In three rural districts (`03153`, `03154`, `03158`) the surveys differ by more than 5 points in a car category. There the KBA register of private cars gives a direct reading of the car level.

## Decision

1. **Cars and bicycles: always mix.** For the districts with both surveys, MiD and SrV are mixed by sample size whatever their difference (`BlendConfig.always_blend`, source `blend`). Wolfsburg has no SrV and keeps its MiD row; the Gesamt row is MiD.
2. **Cars in three districts: half way to the register.** In the districts listed in `REGISTER_DISTRICTS` the mean number of cars is set to
   `(1 - w) * mix + w * register`, with `w = 0.5` (`REGISTER_WEIGHT`). `mix` is the mean of the mixed shares, `register` is column `cars_per_household` of [`kba_private_cars_per_household.csv`](../../eqasim-data/data/braunschweig/kba/derived/kba_private_cars_per_household.csv): private cars registered in the district, divided by census households, times one state-wide conversion factor. The factor and its derivation are in the header and columns of that file. The shares of 0, 1, 2 and 3+ cars are shifted to the new mean by an exponential tilt (`tilt_to_mean`), which keeps the odds ratios between categories. The source column reads `blend_register`; `n_effective` stays the sum of both samples.
3. **Other districts get no register step.** Braunschweig and Salzgitter are not moved: the converted register lies far below both surveys there, so the state-wide factor does not hold in the cities (an uncommitted check of 2026-12-23). Gifhorn and Peine were already mixed. The register table has a row for every district for transparency; only the three districts above use it.
4. **A missing register row raises.** A register district without a row in the table stops the build; there is no fallback to the mix.
5. **Other blended tables keep the 5-point rule:** employment status, ticket groups and economic status. Their files are byte-identical to before. A change of that rule for ticket groups is a separate decision.

## Assumptions

- **ASSUMPTION: one state-wide conversion factor for every district.** Private registrations are not households' cars (leasing, second addresses, company cars registered privately). The factor is the ratio of the state's private registrations to the cars implied by MiD for Lower Saxony. It is not estimated per district.
- **ASSUMPTION: weight 0.5.** Half way is a judgement, not an estimate. The result depends on it linearly: the new mean is `(1 - w) * mix + w * register`; both terms are in committed files (the target table and the register table).
- **ASSUMPTION: "3 or more" counts as 3 cars** in the mix mean, the register ratio and the tilt. This understates the mean where households have more cars.

## Rejected

1. **Only mix, no register step.** Simplest. It leaves the three rural districts at the surveys' level, although a direct comparison with the register (uncommitted check) puts them differently. Not picked for that reason; the cost is that the register is no longer independent there.
2. **Registrations as a hard target** (issue #99). Registrations count company cars and leased cars, not household cars.
3. **The register as arbiter by rank** (as for economic status). The arbiter picks the survey whose district rank matches the register's rank. A registration is a count by holder and gives no household level that could rank districts reliably; the old rule also leaves a target outside the surveys when no arbiter exists, which is the defect here.
4. **The conversion factor from Gifhorn and Peine,** where the surveys agree. It would give higher car levels in the three districts than the state-wide factor (uncommitted check). It rests on two districts, the state-wide factor on all private registrations of the state; the owner picked the state-wide factor.

## Consequences

- The two target tables change; the population step takes them as inputs. PopulationSim solves again with the next run and all results after it change.
- Cars are a hard control, bicycles a soft control. The car change therefore binds the synthetic population more than the bicycle change.
- In Goslar, Helmstedt and Wolfenbüttel the car register is an input. A comparison of the model with the register there is no independent check any more. Nothing here is validated.
- Salzgitter stays the largest open point: the two surveys agree on the mean, a direct comparison with the register points lower (uncommitted check), and two agreeing surveys are not overruled.
- The register step relies on the sample sizes behind the mix only through the mix mean. A changed factor or weight changes the three districts by the formula in decision 2.
- The tables are rebuilt with `scripts/build_blended_kreis_targets.py`; the register table with `scripts/build_private_cars_per_household.py` from the KBA workbook (gitignored, hash in the table header).
