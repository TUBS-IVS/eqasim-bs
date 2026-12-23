# ADR-0286 · 2026-12-23 · Car and bicycle targets per district come from both surveys

- **Status:** accepted (owner decision of 2026-12-23). No validation result is stated.
- **Related:** [ADR-0092](ADR-0092-1km-ownership-shape-controls-raked-to-blended-kreis-anchors.md) (the 1 km ownership controls take their level from the same two tables), [ADR-0089](ADR-0089-pt-subscription-per-kreis-control-three-groups-mid-x-srv.md) (the ticket groups keep the 5-point rule). Issue [#868](https://github.com/TUBS-IVS/eqasim-bs/issues/868); the earlier issue #99 (registrations as a car control). State: data records `blended_kreis_targets` and `kba_private_cars_per_household`, feature text [regional-control-targets](../features/regional-control-targets.md). Code: `braunschweig.popsim.blended_targets` (`BlendConfig.always_blend`, `tilt_to_mean`), `scripts/build_blended_kreis_targets.py`, `scripts/build_private_cars_per_household.py`.

## Context

The district targets for cars and bicycles per household blend two surveys, MiD 2023 and SrV 2023. Until now a district was mixed by sample size only if the surveys differed by at most 5 points in every category. Where they differed more, SrV was dropped and the MiD row was moved 30 % toward the regional mean. The result could lie outside both surveys: clearly in Braunschweig, slightly in Salzgitter, Helmstedt and Wolfenbüttel (mean number of cars; the old table is in the git history of `target2026_number_of_cars_by_kreis.csv`).

Both tables are inputs of the population step. A target outside both surveys moves the synthetic population away from every source.

In five districts the surveys differ by more than 5 points in a car category: Braunschweig (5.4 points), Salzgitter (11 points) and the three rural districts Goslar (`03153`), Helmstedt (`03154`) and Wolfenbüttel (`03158`). In the three rural districts the KBA count of private cars is a third source for the level. In the two cities it is not used (decision 3).

## Decision

1. **Cars and bicycles: always mix.** In the seven districts with both surveys, MiD and SrV are mixed by sample size whatever their difference (`BlendConfig.always_blend`, source `blend`). Wolfsburg has no SrV and keeps its MiD row; the Gesamt row is MiD.
2. **Cars in three districts: half way to the register.** In the districts of `REGISTER_DISTRICTS` the mean number of cars becomes `(1 - w) * mix + w * register` with `w = 0.5` (`REGISTER_WEIGHT`). `mix` is the mean of the mixed shares. `register` is the column `cars_per_household` of [`kba_private_cars_per_household.csv`](../../eqasim-data/data/braunschweig/kba/derived/kba_private_cars_per_household.csv): private cars per census household, divided by one state-wide factor (first assumption below). The shares of 0, 1, 2 and 3+ cars move to the new mean by an exponential tilt (`tilt_to_mean`), which keeps the odds ratios between the categories. The source reads `blend_register`; `n_effective` stays the sum of both samples.
3. **No register step elsewhere.** In Gifhorn and Peine the surveys agree within 5 points. In Braunschweig and Salzgitter the converted register lies 13 to 19 % below both surveys (register table against the two survey tables), so the state-wide factor does not hold in the cities. For Braunschweig company cars explain a part: 77 % of its registered cars are private, against 92 to 95 % in the rural districts. In Salzgitter 93 % are private, so company cars do not explain its gap; that stays open. Both shares can be recomputed: `private_total` of `kba_gemeinde_private_bev.csv`, summed per district, over `total` of `kba_kreis_fuel.csv`. Wolfsburg is a city too and keeps its MiD row. The register table still lists all eight districts, so that this can be checked.
4. **A missing register row raises.** There is no fallback to the mix.
5. **The other blended tables keep the 5-point rule** and their files are unchanged: economic status, employment status and ticket groups. A change for the ticket groups is a decision of its own.

## Assumptions

- **ASSUMPTION: one factor for the whole state.** Private registrations are not the same as cars of households: households also use company cars, which are registered as commercial. The factor is the state's private registrations divided by the household cars that MiD implies for Lower Saxony (cars per household times census households). It is applied to every district alike. 5 % more or less in the factor moves the three means by about 2.5 %, because the register has half the weight.
- **ASSUMPTION: weight 0.5.** A judgement, not an estimate. The new mean is linear in it (formula above), and both terms can be recomputed from committed tables.
- **ASSUMPTION: "3 or more" counts as 3 cars** in the mix, in the factor and in the tilt.
- **ASSUMPTION: the sample size of the MiD tables.** The MiD car and bicycle tables carry no sample size. It is taken from the household status table (H4) of the same district, and it now sets the weight in all seven districts with both surveys.
- **ASSUMPTION: the conversion factor absorbs the reference dates.** Registrations are from 1 January 2025, the census households from 15 May 2022 and MiD from 2023. The factor does not separate this from the company cars.

## Rejected

1. **Only mix, no register step.** Simplest, and the register would stay an independent check. It leaves out the only source that is not a survey in the districts where the surveys contradict each other. The step moves the mean by -0.03 (Goslar), -0.05 (Helmstedt) and +0.01 cars per household (Wolfenbüttel); the builder logs both values.
2. **Registrations as a hard target** (issue #99). Registrations are not cars of households: company cars that households use are missing.
3. **The register as arbiter by rank,** as for economic status. It compares the order of the districts, not their level, and then keeps one survey and drops the other. Here the level is in question, and both surveys have usable samples.
4. **The factor of Gifhorn and Peine,** where the surveys agree. Computed from the register table and the car target it is 0.92 instead of 0.98 and gives 0.03 to 0.04 more cars per household in the three districts. It rests on two districts only.

## Consequences

- PopulationSim solves again with the next run, and all results after it change. Cars are a hard control at district level, bicycles a soft one; the 1 km ownership controls follow the new levels by themselves.
- In Goslar, Helmstedt and Wolfenbüttel the register is now an input. Comparing the model with private registrations there is no independent check any more.
- Salzgitter stays the largest open point: both surveys give nearly the same mean, and the converted register lies 13 to 15 % lower. Two agreeing surveys are not overruled here.
- **The register step can leave the range of the two surveys.** The tilt keeps the odds ratios and the third source pulls the mean. Wolfenbüttel: mean 1.300 cars per household against 1.270 (MiD) and 1.294 (SrV). One-car households: Wolfenbüttel at least 0.3 points below both surveys, Helmstedt 1.0 point above both, Goslar 0.04 above. Households with three or more cars: Helmstedt 0.2 points below both. All other shares stay between the surveys. The defect this decision removes was a target outside both surveys without any source for it; here the third source is the reason.
- **The selection looks at categories, not at the mean.** In Wolfenbüttel the two survey means are as close as in Salzgitter (1.270 and 1.294 against 1.240 and 1.273), yet the step moves it by +0.015 cars per household, about 840 cars. A rule on the means would leave Goslar and Helmstedt only.
- **The population check scores against MiD alone.** `cars_per_hh` and `bicycles_per_hh` in `braunschweig/analysis/population_validation/controls.py` compare the synthetic population with MiD, while the control follows the mix. The mean absolute distance between target and MiD over the eight districts and all categories goes from 0.99 to 1.73 points (cars) and from 0.98 to 1.59 points (bicycles). A perfect fit to the control therefore grades "good" instead of "very good" (`quality_assessment.DEFAULT_GRADE_BOUNDS_PP`, bound 1.0 point). This is no regression of the model; the cause hints of both controls say so.
- Rebuild: `scripts/build_private_cars_per_household.py` (needs the KBA workbook, the census table and the MiD records, all local; hashes in the table header), then `scripts/build_blended_kreis_targets.py` (committed files only).
