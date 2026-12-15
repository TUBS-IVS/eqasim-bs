# ADR-0255 — Keep scheduled shifts on site and fit home office by commute distance

Accepted on 12 December 2026. Amends ADR-0104 in production. The shift class comes from the original day's work stays and the place flag from the final assigned work location after exchange (ADR-0219). Both must indicate a shift. Industry, whole-site membership or an early departure alone would also exclude ordinary office days.

The commute-day state stage preserves its absence draw. With `commute_day_shift_home_targets_enabled`, active in the production configuration, it chooses whole compatible home-office diaries for other workers within the assigned distance band, without a per-site quota. Reporting-day general absence takes precedence. Candidate eligibility uses an own-workplace leg and employment, or an existing home-state draw, plus the same hard donor criteria as the matcher. Selection favours existing home assignments and uses seeded random selection among ties.

The comparable denominator is employed residents whose executed diary donor is in the weekday home-office module with a known workday state and usual distance. Each model resident counts once. Use assigned work distance for residents with a day workplace and the reported usual distance for others. A diary reporting work at home without a day workplace contributes one existing home day unless the person is absent. The national weighted home share times the denominator, rounded to the nearest person, gives the target. For comparison with the top-coded survey band, include model distances above 200 km. Outside the comparable group apply the same fitted substitution probability among eligible workers in each distance band. If the sample supplies no eligible draw pool, retain the previous count for that band and label it explicitly. An infeasible target fails with the band, eligible count and fixed home-day count.

An infeasible target includes a small sample whose preserved home diaries already exceed the rounded band target, even with zero new assignments. The same exact-quota rule applies at every sampling rate.

Some survey respondents who mainly worked at home also visited their own workplace. Classify their replacement diaries with the same work-stay rules. At a shift workplace, exclude a donor diary that would introduce a scheduled shift at every level of donor matching. Other observed mixed days remain eligible.

The stage recounts matched diaries after absence precedence and writes `home_office_by_distance.csv`. The fitted national shares do not measure actual home-office rates at individual plants. Diaries without a usable survey answer cannot provide an independent region-wide home-office denominator. The legacy distance-ratio draw remains available with the option off.

## Amendment of 15 December 2026 — Who receives a replacement day (#419)

The fitted probability above was estimated for a specific survey cohort. Applying it to every eligible worker outside that cohort added home days even in bands with no home draws. The [paired resident run](../runs/artifacts/commute-day-habits-2026-12-15/summary.md) holds the population, workplace assignment and absences fixed.

With `commute_day_home_habits_enabled` (default true under the shift targets), replace the previous ordering and extrapolation as follows.

1. Use the MiD B1 `hoff1_diff` item from the attribute donor and the initial diary donor of the **recipient**. Prefer agreement on whole days (1 or 3). Rank agreement on no home work (5) last. Keep other responses (2 or 4), missing keys or answers, unasked items and disagreement at neutral priority. Within each tier prefer the original home draw, then apply the same seeded tie-breaker. This ranks already eligible people. It cannot admit an incompatible diary or veto a required assignment.
2. Keep the five measured totals and inherited days. For each outside band use the smaller of the rounded fitted count and the original home count among workers present after general absence. Pool the top distance bands only for the measured probability. Count each outside band separately, including zero. With no comparable pool keep the original present count. Retain the infeasibility error.
3. Recount matched replacements. Record the uncapped count, binding and zero caps, and eligible and selected counts by response group in the restricted stage ledger. When disabled, preserve the earlier allocation, random stream and ledger layout.

The limit is a conservative modelling assumption. It does not estimate an outside rate from the survey. A home-office habit describes usual practice, whereas the destination of a specific day's trips and the answers about that day can differ. Keep mixed days, unobserved work and general absence distinct. Neither regional survey is used a second time to fit this rule.
