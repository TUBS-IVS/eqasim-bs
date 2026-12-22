# ADR-0277 · 2026-12-21 · Fit district income distributions with whole MiD households after placement

- **Status** Accepted for the common MiD seed with economic status controls. Related issue #108.
- **Amends** [ADR-0069](ADR-0069-placement-income-l2-of-108-donor-keeps-its-own-mid-income.md).
  The own-bracket draw stays. The new refinement can change donor multiplicities.

## Context

The [December 15 treatment](../runs/popsim-school-age-100pct-2026-12-15.yml)
left 96.3% of slots without freedom to permute donors within their exact
signatures. The district income means still differed from their placement
targets. Fitting the means alone can also move the upper income share away
from the household survey. Fitting only broad bands can pile up households
just inside a threshold, as happened in Braunschweig.

## Decision

After placement and before expanding households, reselect complete donors.
Keep household size and **every** rendered grid contribution per slot. Freeze
households whose home district differs from the solver district. This leaves
one independent problem per district. Preserve the integer sums of all
rendered district controls. Reuse the pre-existing district targets and the
expected income of each donor's own MiD bracket. The tolerance on the mean
applies before the seeded within-bracket draw.

1. Fit the mean with the controls above. Preserve this solution's two lowest
   bracket counts (under EUR 900) and open bracket count (EUR 7000 and over).
   This prevents trading a threshold effect for extra households at either end.
2. Use the [SrV 2023 household table](../../eqasim-data/data/braunschweig/srv/srv2023_income5_by_kreis.csv).
   Set the count from EUR 5600 to the nearest whole household. In surveyed
   districts cap the under-EUR-1500 target at the number of very-low-status
   places left after profiles forced to earn at least EUR 1500. This bound
   requires every donor under EUR 1500 to have status 1. Check that premise.
   Always take the smaller of this maximum and a size-based count: the MiD
   share below EUR 1500 among status-1 donors by household size, weighted by
   H_GEW and mixed using the L2 size distribution of status-1 households, plus
   frozen low-income households. Unavoidable low incomes and pinned under-900
   counts are its lower limit. This estimate is an assumption about the
   district mix. It avoids excluding higher-income donors solely because of
   their very low status. An SrV target below the cap is met.
   Owner's decision of 2026-12-22: the cap follows the MiD share below EUR 1500
   given very low status and household size, also for a target just below the
   structural maximum. The price is that a district whose SrV target exceeds
   the cap misses that target. Rejected: removing donors, and a soft lowest
   band.
   Report the realised size mix since it is not itself a hard margin.
   Divide the remaining count discrepancy equally among the three middle
   bands before largest-remainder rounding. These are adjusted model targets.
3. **Wolfsburg** uses the published SrV region total under
   [ADR-0269](ADR-0269-wolfsburg-substitute-rules-follow-one-decision-order.md),
   rule 3. No own SrV row or supporting income transfer backtest exists.
   Keep the city's own income mean and the regional upper share. Treat the
   four lower regional shares as soft goals. A trial imposing all five adjusted
   counts failed to find a fit, which does not establish mathematical infeasibility.
   The choice of hard and soft margins is a decision here, separate from the
   source order of ADR-0269.
4. Between EUR 5600 and 7000 use the conditional distribution of H_GEW-weighted
   MiD households of each RegioStaR 7 type, mixed by the district's household
   shares of those types. ASSUMPTION: this conditional distribution transfers
   to homes of the same type. The penalty weight relative to entropy is 4
   for the surveyed districts. Use 16 in Wolfsburg for both the regional
   proxy and the finer mix. These modelling choices were assessed on the
   same replay. The stronger Wolfsburg weight brings the average error
   across its five shares below that of the archived assignment while
   respecting the copy limits. For the seven surveyed districts,
   hold the count from EUR 3600 to below 4000 at its five-band fit to avoid
   increasing the peak there. Check the fine-band distance. Guard the number
   of distinct donors and the maximum copies of the preceding fit (below).
   For Wolfsburg the preceding fit is the mean-only solution.

Use H_GEW as the prior within each profile, including profiles with no
remaining margin to fit. Donor probabilities can still change with the
constraints. The income random stream uses SeedSequence with the run seed,
offset 277 and the numeric district code. Use separate substreams for the
mean, broad bands, fine bands and diversity. Shuffle the selected donor
copies independently inside each profile. Swap repeat occupants of a cell
only with same-profile slots where neither incoming donor is already present.
Keep all border slots fixed. Some repeats are unavoidable or may remain
after this local search.

The integer search uses `income_node_limit` (20000 by default) and the
linear relaxation uses `income_lp_iterations` (100000). Both keys have the
`braunschweig.population.popsim.` prefix. Log the solver status, gap and
switch count. A limited incumbent still has to pass every count check.
Compare donor counts and maximum copies to L2 in `income_balance.json`.

The diversity guard compares to the preceding fit. Replace one copy per
missing donor or surplus copy, one replacement serving both where possible.
Then restore every district and fine income count with the cheapest
compensating moves found. The total is not proven minimal. Offer each repeated
slot the closest donors of its own profile, measured by these counts. At equal
distance prefer removals from the most copied donors and additions with a high
H_GEW. The guard is no control: if the offers or the solver limits give no
solution, keep the preceding fit, warn, and report the missing donors and
surplus copies. Its margins are verified and still have to pass every check.
Rejected: maximising the number of broken-up copies once a limit is missed.
One surplus copy then replaced thousands of households without regard to
their survey weights in a synthetic district.

Solve for continuous household weights, round inside each profile and repair
the residual with integer switches. A missing switch for a rare control can
require targeted candidates. If the full integer repair proves that the
offered switches are incompatible, use the marginal costs of a minimum
absolute shortfall problem to identify a missing combination of controls.
Offer the best available donor in each affected profile and attempt one
more integer repair with the original constraints. Discard all fractional
diagnostic counts. A restricted search can fail even if another
feasible allocation exists. Reject any failure to meet protected margins.
Never relax a control to improve income. Switching off
`braunschweig.population.popsim.income_balance` retains L2 unchanged.

## Consequences and evidence

The historical Braunschweig fit left 7421 of 18705 households in the
EUR 5600 to 7000 range in its lowest EUR 400 band (39.7%, versus a 17.1%
reference share). L2 had 1981 households in that narrow band. The fitted
mean and five broad bands alone cannot validate this distribution. See the
review replay for how the weighted prior changes the remaining peak.

The [100% replay](../runs/income-balance-100pct-2026-12-21.yml) compares the
refinement against the archived L2 assignments, using the same seeds and
solver geography. The check concerns the margins actually fitted. Donor IDs,
household IDs, fine spatial distributions of district-only attributes, joint
distributions, imputed attributes and downstream diaries can change. L2's
lambda and free-slot diagnostics describe the preceding permutation only.
The stage records the subsequent fit under `income_balance` and reports the
final expected district means in `placement_income_diag.csv`. The SrV and
MiD comparisons use calibration inputs and cannot validate travel behaviour.
