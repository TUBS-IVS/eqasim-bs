# ADR-0277 · 2026-12-21 · Fit district income distributions with whole MiD households after placement

- **Status** Accepted for the common MiD seed with economic status controls. Revised on
  2026-12-22 by the owner's decision to stop forcing the district mean. Related issue #108.
- **Amends** [ADR-0069](ADR-0069-placement-income-l2-of-108-donor-keeps-its-own-mid-income.md).
  The own-bracket draw stays. The refinement can change donor multiplicities. The placement
  target of ADR-0069 becomes a reported quantity.

## Context

The [December 15 treatment](../runs/popsim-school-age-100pct-2026-12-15.yml)
left nearly all slots without freedom to permute donors within their exact
signatures (the share is in that record), so L2 barely moved the district
income means. The first version of
this step therefore forced every district mean onto its placement target and
every SrV band onto its count.

The [variant comparison](../runs/income-balance-variants-2026-12-22.yml) shows
why that fails. The district controls on economic status stay exact, and status
follows from income class and household size. A donor swap can move income only
inside a status range. An exact mean is then met by moving households to the
edge of every status class, which distorts the classes inside each SrV band.

## Decision

After placement and before expanding households, reselect complete donors, one
independent problem per home district.

**Exact.** The household size and every rendered grid contribution of each slot.
The integer sum of every rendered district control. Households whose home
district differs from the solver district keep their donor.

**Not fitted.** The district mean. The stage reports the placement target next to
the expected mean before and after the step and their difference, per district in
`income_balance.json` (`target_eur`, `realized_l2_eur`, `realized_after_eur`,
`target_gap_eur`) and in `placement_income_diag.csv`.

**Goals.**

1. The five household bands of the
   [SrV 2023 table](../../eqasim-data/data/braunschweig/srv/srv2023_income5_by_kreis.csv).
   In a surveyed district the count under EUR 1500 is exact and the four other
   bands are soft goals. **Wolfsburg** reads the SrV region total under
   [ADR-0269](ADR-0269-wolfsburg-substitute-rules-follow-one-decision-order.md),
   rule 3. No own SrV row or supporting income transfer backtest exists, so all
   five of its bands are soft goals.
2. The goal under EUR 1500 is capped in every district. Every donor under
   EUR 1500 has very low status; the step checks that premise. The structural
   maximum is the number of very-low-status places left after the profiles whose
   candidates all earn at least EUR 1500, plus the fixed households under
   EUR 1500. The cap is the smaller of this maximum and a size-based count: the
   MiD share below EUR 1500 among very-low-status donors by household size,
   weighted by H_GEW and mixed with the L2 sizes of the very-low-status slots,
   plus the same fixed households, and not below the profiles forced under
   EUR 1500. Owner's decision of 2026-12-22. ASSUMPTION:
   this share transfers to the district. A district whose SrV share exceeds the
   cap misses it. The goal is also never set below the households that can only
   be under EUR 1500: the profiles whose candidates all earn less, plus the fixed
   households under EUR 1500. The stage warns when this floor binds and reports
   it as `under_1500_floor`. The difference to the SrV count, missing or surplus,
   is spread equally over the three middle bands before largest-remainder
   rounding. These are adjusted model goals.
3. Between EUR 5600 and 7000 the mix of the three MiD classes is a soft goal. The
   reference is the conditional distribution of the H_GEW-weighted MiD households
   of each RegioStaR 7 type, mixed by the district's household shares of those
   types. ASSUMPTION: this distribution transfers to homes of the same type. The
   size of the range comes from the fit without this goal and is updated at most
   twice, until it changes by less than 1%.

A soft goal g with weight w costs w (count - g)^2 / (2 g) against the entropy of
the donor weights relative to H_GEW. The weights are
`income_srv_band_strength` for the SrV bands and `income_fine_band_strength` for
the fine mix, both with the prefix `braunschweig.population.popsim.`. Their
values are in `configs/base_bs.yml`. ASSUMPTION: both values are modelling
choices. The replay below shows what they give on the archived population.

Use H_GEW as the prior within each profile, including profiles with no remaining
margin to fit. The income random stream uses SeedSequence with the run seed,
offset 277 and the numeric district code, with separate substreams for the band
fit, the fine fit and the diversity repair. Shuffle the selected donor copies
independently inside each profile. Swap repeat occupants of a 100 m cell only
with same-profile slots where neither incoming donor is already present, trying a
bounded number of slots per repeat. Keep all border slots fixed. Some repeats are
unavoidable or remain after this local search; their number is logged.

Solve for continuous household weights, round inside each profile and repair the
residual with integer switches. Every exact margin is an integer count and is met
without tolerance. A missing switch for a rare control can require targeted
candidates. If the integer repair proves that the offered switches are
incompatible, use the marginal costs of a minimum absolute shortfall problem to
identify a missing combination of controls, offer the best available donor in
each affected profile and attempt one more repair with the original constraints.
The integer search is limited by `income_node_limit` and the linear relaxation
by `income_lp_iterations` (values in `configs/base_bs.yml`). The stage checks the
switch, both weights and both limits by key before the first batch is written.
Log the solver status, gap and switch count. A
limited incumbent still has to pass every count check. Reject any failure to meet
an exact margin. Never relax a control to improve income.

Two checks report instead of stopping the stage, because every exact margin
holds in both cases:

- The fine mix can end farther from its reference than the fit without that
  goal when both lie within rounding of it. The stage warns and records both
  distances.
- The donor diversity guard compares the number of distinct donors and the
  maximum copies with the fit without the fine goal. It replaces one copy per
  missing donor or surplus copy and restores every district and income class
  count with the cheapest compensating moves found. The total is not proven
  minimal. If the offers or the solver limits give no solution, the stage keeps
  the fit, warns and reports the missing donors and surplus copies.

Switching off `braunschweig.population.popsim.income_balance` retains L2 unchanged.

## Rejected

The rows named here are in the tables of the
[variant comparison](../runs/income-balance-variants-2026-12-22.yml).

- **An exact district mean**, the first version of this step (`forced_mean`). It
  distorts the classes inside the bands, most where the target lies far from the
  input mean (Braunschweig and Wolfsburg).
- **A soft SrV band from EUR 5600 with the exact mean** (`a_top_band_soft_*`),
  proposed against the visible peak between EUR 5600 and 6000. It removes that
  peak only and misses two SrV bands.
- **A stronger fine reference with the exact mean** (`b_fine_weight_*`). It
  changes almost nothing, and the strongest weight has no solution.
- **An exact mean part of the way to the target** (`mean_*_percent`). It still
  thins the open class from EUR 7000.
- **Exact SrV bands without the mean** (`no_mean_exact_srv`). The table itself
  calls its district rows outside Braunschweig and Salzgitter extrapolations, and
  exact counts distort the classes inside the bands more than soft goals do.
- **Pinned counts under EUR 900 and from EUR 7000 and a guard on EUR 3600 to
  4000** (`soft_16_cap_always_pinned` against `soft_16_cap_always_unpinned`).
  They contained side effects of the exact mean and change nothing without it.
- **Removing higher-income very-low-status donors, or a soft count under
  EUR 1500**, for the cap. Owner's decision of 2026-12-22.
- **Maximising the number of broken-up copies once a diversity limit is missed.**
  One surplus copy then replaced thousands of households without regard to their
  survey weights in a synthetic district.

## Consequences and evidence

The [replay of this rule](../runs/income-balance-soft-bands-100pct-2026-12-22.yml)
compares it with the archived L2 assignment and with the forced mean on the same
seeds and solver geography. It changes no control count, and it records the SrV
deviations, the distribution inside the bands, the donor variety and the
distance of every district mean from its placement target.

District means are no longer equal to the placement targets. Whether the two
surveys (MiD status per district, SrV bands) or the INKAR relativity describe a
district's income level better is not decided here: `district_sources.csv` of
the variant comparison sets the sources side by side. Reconciling them belongs
before the PopulationSim solve, in the district status control. The owner passed
that question on separately on 2026-12-22.

Donor IDs, household IDs, fine spatial distributions of district-only
attributes, joint distributions, imputed attributes and downstream diaries can
change. L2's lambda and free-slot diagnostics describe the preceding permutation
only. The two replays of 2026-12-21
([137](../runs/income-balance-100pct-2026-12-21.yml) and
[154 controls](../runs/income-balance-154-controls-2026-12-21.yml)) record the
forced mean and are superseded. The SrV and MiD comparisons use calibration
inputs and cannot validate travel behaviour.
