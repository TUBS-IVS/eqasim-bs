# ADR-0240 · 2026-12-13 · Separate residential parking, charging access and charging location

## Status

Accepted for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316), part 1d.
The household stage gates this enrichment with `fleet_home_parking_charging_enabled`.

## Decision

Enrich existing cars after sampling. A car has a usual home parking type.
The household has one charging response, repeated on its real car rows.
Only BEVs and PHEVs have a predominant charging location. Leave the KBA
stock, existing random draws, vehicle assignment, destination tariffs,
search times, permits and simulation resources unchanged. A charger drawn
conditional on a plug-in cannot affect ownership of that plug-in.

### National distributions and housing

Use [MiD parking](../registry/data/mid2023_residential_parking.yml) and
[MiD access](../registry/data/mid2023_home_charging.yml) separately.

* Draw `home_parking_type` from area, holder and car count (three means
  three or more). Drop count, holder and area in sequence. An absent holder
  skips all levels that need one. Preserve garage facilities separately.
* For `home_charging_access`, distinguish any BEV, PHEV only and neither.
  Condition on whether any household car parks on private property, area
  and economic status. Drop status, area, private parking and propulsion in
  sequence. Incomplete survey detail cannot establish absence. Zero-car
  households remain outside the estimand.
* At each supported level try the housing split before its unsplit parent.
  MiD `haustyp` describes the settlement block. Map 1 to the synthetic
  one/two-family class and 2 or 3 to the multifamily class. Other or missing
  values use the unsplit parent. Transferring this proxy to a building class
  is an assumption. It identifies neither a detached property nor an
  installed charger.

### Evidence and support

Use weighted frequencies without smoothing. Publish a cell only with 30
distinct households and at least five contributing households per positive
outcome. Keep zero counts at zero. These are additional publication guards.
Require MiD weight at least 30 on the original scale. For SrV require at
least 30 effective households, computed as squared total weight divided by
the sum of squared household weight totals. For pair dependence check each
common unordered cell. Missing mandatory MiD bases stop the feature.

Use five deterministic folds by source household and for SrV also leave
each observed stratum out in turn. Compare weighted Brier loss on paired
support, resampling whole households 500 times with seed 1234. Keep a
refinement when the lower 95% percentile bound on improvement is positive
and the comparison has at least 30 effective households. Test plain levels
against the previous retained plain model, housing against the corresponding
plain estimate with parent fallback. The full housing splits reduced loss
by 0.01518 (0.01305 to 0.01736) for parking and 0.00243 (0.00128 to 0.00358)
for access. Headers record denominators, coverage and rejected refinements.
This selects a resolution within the survey. Regional validity remains open.

### Amendment of 2026-12-13 · Regional calibration before sampling

`fleet_regional_parking_charging_enabled` defaults to true with this feature.
When disabled, skip the [regional controls](../registry/data/mid2023_regional_parking_charging.yml)
and preserve the national conditional draw and SrV use model. Keep the same
random numbers in both cases. Regional rates apply to the entire ZGB-8 fleet.
They are unsuitable as targets for a single neighbourhood or an EV-only scenario.

**Different questions.** MiD asks about access at home **or nearby**.
The station category of `home_charging_access` therefore cannot establish
a private charger. SrV asks for the predominant location of a particular
car's charging and distinguishes an own station from public charging nearby.
Keep the existing conservative eligibility restriction. A stated station
is necessary for simulated own-station use but does not demonstrate it.
See the [MiD questionnaire, A_LADEN](https://www.mobilitaet-in-deutschland.de/pdf/infas_Erg%C3%A4nzendeStudienunterlagen_MiD2023_7555.pdf#page=7)
and the [SrV questionnaire, A.7](https://tu-dresden.de/bu/verkehr/ivs/srv/ressourcen/dateien/SrV2023_Methodenbericht.pdf#page=115).

**Method.** Shift the log odds by a common intercept on the eligible cells
for each margin. This preserves within-group odds ratios for that split.
Work on the distinct probability rows weighted by synthetic exposure, before
the existing draws. Preserve structural zeros. If a target is infeasible
after earlier constraints, keep the remaining probabilities and log the
target, support and expected share. Actual draws vary around the expectations.

* Regional MiD A8 targets private parking for plug-ins at about 91.2% using
  the printed weights of 63 at 92% for BEVs and 23 at 89% for PHEVs.
  With district targets disabled, fit the 76% all-car margin on the remaining
  cars. Apply the existing SrV pair scaling to the adjusted probabilities
  in both cases. Among active SrV cars with
  private or street parking, the weighted private share is 89.0% for plug-ins
  and 78.1% otherwise. The two-group split improved held-out Brier loss
  both by household and by area. Further splitting by holder did not give a
  clear improvement. The different garage categories preclude stacking these
  SrV shares on top of A8.
* Regional MiD A9 gives station and ordinary socket access of 92% and 6%
  for BEVs, 59% and 27% for PHEVs. Count vehicles for these constraints.
  Fit BEV households first. Retain the same answer for mixed households
  and let PHEV-only homes absorb the remaining PHEV margin. H10 gives 19%
  station and 18% socket for all 1,545 responding car households. Adjust
  households without plug-ins for this residual, counting each home once.
  Preserve the conditional balance between planned and absent access.
  Draw once per home, regardless of car count. No feedback into the KBA stock.
* The published survey bases are an explicit exception to the support checks
  for new fitted microdata cells. Effective household counts cannot be verified.
  In particular, 57 PHEVs have printed weight 23. A9 names a restricted
  parking base, yet A8 and A9 report the same 2,524 cars, including the same
  183 BEVs and 57 PHEVs. The [national tables](https://www.mobilitaet-in-deutschland.de/pdf/infas_Tabellen_MiD2023_7555_Bund.pdf#page=319)
  have the same ambiguity. Their A9 results match our national B1 reconstruction
  for all responding BEVs (5,756, 75%) and PHEVs (2,859, 46%). We interpret
  the regional rows as all responding vehicles of each drive. This remains
  an assumption. Do not equate agreement with these inputs to validation.

### District parking within the regional calibration

With `fleet_district_parking_enabled` (default true), use the eight published
[MiD A8 district shares](../registry/data/mid2023_regional_district_cars.yml)
for private parking. A6 in the same file serves only for holder comparisons.
Group vehicles by national prior row, district and plug-in status, weighting
each group by its vehicle count. Preserve structural zeros and the relative
probabilities of the four other parking classes.

Fit the represented districts first. Cars without a known ZGB district keep
their national prior. Only when all cars are located and all eight districts
are present, alternate the pooled plug-in and district odds shifts. Require
both absolute share errors below 1e-8 within 100 passes. If the constraints
conflict or the fit fails to converge, report the residuals and use the
district-only fit. A district outside the feasible range uses its nearest
attainable share, retaining fixed mass. Report 76% only as a full-area
diagnostic because the synthetic district mix and rounding can change the
aggregate. A9 and H10 retain their existing bases and fitting rules.

### Regional dependence and use

Use the [SrV extract](../registry/data/srv2023_residential_parking.yml).
Symmetrise first-pair frequencies by averaging both orders and divide by
the product of marginals. Apply only the private and street factors (both
street subtypes). SrV variable parking remains in the observed matrix.
MiD garage facilities and other places get neutral factors. Restore both
cars' conditional MiD margins by iterative row and column scaling. Randomise
slot order, draw the first pair and condition a third on one uniformly
selected partner. This approximates dependence in three-car households.
Use independence if support fails. Transfer the pooled relationship across
the region, including unsampled Wolfsburg, without a local coefficient.

Estimate home versus away and the conditional non-home destination
separately, trying holder and propulsion, holder, then all plug-ins.
Home use retains holder only. The non-home distribution is pooled.
If h is the observed home share and s the simulated station share within
an applied group, only station households qualify, with probability
min(1, h/s) when s is positive. Report max(0, h − s) and the denominator.
Sockets, absent and planned access never qualify. Leave unsupported use
unknown. Do not infer access from public infrastructure.

Use SHA-256 over seed, v1, fleet_home_parking, operation, household and
zero-based slot (empty for household draws). Prefix each UTF-8 field with
its four-byte unsigned big-endian byte length. Divide the first 53 bits by
2^53. The caller bypasses the function when disabled.

### Socket access and uncertain predominant location

With `fleet_socket_location_unknown_enabled` (default true), BEVs and PHEVs
in households with an ordinary socket response retain that access response
and receive `unknown` as their predominant charging location. They skip
the non-home draw. With the flag disabled, they remain eligible for that
draw. The station probability, SrV support and household access draw
stay the same in both settings.

For each actual holder type and powertrain, log the number of plug-ins
(N), modeled home-station users (H), socket-only plug-ins (S), and how
many of S were assigned private parking on that vehicle. Report additional
use from 0 to S/N and a scenario range from H/N to (H+S)/N. The bounds
represent treating none or all of the socket-only vehicles as predominant
home users, conditional on the modeled H. Missing SrV support remains
explicit. The socket response provides no evidence of an installed wallbox
or of actual charging at the socket.
