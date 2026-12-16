# ADR-0259 · 2026-12-15 · Use childcare buildings and service ages in both allocations

## Decision

For #709 and #203, `kita_service_areas` defaults to true. This extends
[ADR-0229](ADR-0229-education-sites-with-own-buildings-are-counted-once.md)
and [ADR-0257](ADR-0257-regular-education-memberships.md).
The December archive contained a garden weighted as two storeys of childcare
floor area. It also sent preschool children to school-age services and
four- and five-year-olds to nurseries. An attraction weight, a physical place
and a regular membership are three different quantities.

1. Preserve the source identity, service evidence and pre-centroid geometry
   of OSM education features. Continue counting sites once under ADR-0229.
   Retain the same centroid, row order and model location identifiers.
2. With building distribution on, count each positive supplier childcare
   potential once. A site polygon must contain at least half the footprint.
   A source point must intersect the building. Divide the potential equally
   between matching points and sum multiple buildings at one point.
   These overlap and sharing rules are **assumptions**. They avoid double
   weighting a building without claiming it is a single establishment.
   Potential is the existing use-specific proxy. Parcel area and an arbitrary
   number of storeys no longer determine the weight of an entire LSN unit.
3. For an unmatched site use the median of matched site weights in its unit.
   If a unit has no matches, use the median across matched sites in the region.
   This is an **assumption**. Record the basis per site, report the fallback
   rates and fail if there is no evidence anywhere. With building distribution
   disabled, keep the old area weights. Complete establishment lists still
   replace the OSM pool of their unit.
4. Preserve each LSN total in `register_capacity`. Derive the under-six
   attraction `capacity` separately. Use the reviewed service evidence
   in [the provider checks](../runs/artifacts/shift-site-matching-2026-12-15/provider_checks.md)
   and the existing [supplement table](../../eqasim-data/data/braunschweig/schools/kita_site_supplements.csv).
   Nursery means completed ages 0–2, preschool 3–5. The Inselweg share is
   25/45 for preschool, with the other 20 places for school-age care.
   Pure after-school and other ineligible services get zero attraction.
   A zero weight leaves the source row available for inspection.
5. Where no reviewed rule applies, use numeric OSM age tags, treating
   `max_age=3` on a nursery as transition at age three (**assumption**).
   In the absence of ages use a narrow set of explicit school-age or youth
   service names as **assumptions**. A name containing Krippe or Kindergarten
   alone does not establish an exclusive age band. Report unverified sites
   separately and leave them open to ages 0–5. A mixed service has no
   inferred group split. Check operator evidence again when the extract changes.
6. Apply the same age gates before the day draw, nearest eligible fallback,
   supplementary draw and quota repair. The radius is still 8 km. An
   out-of-radius nearest eligible point is available only when there is no
   eligible point in range. Retain the existing failure if the register is
   infeasible. Disabling `kita_service_areas` restores the previous feature
   columns, weighting and draws.

## Why the comparison keeps 8 km

[Commit 78afb47b9](https://github.com/TUBS-IVS/eqasim-bs/commit/78afb47b97e5e2cfd8d00fb81cc2caf931778b35)
introduced the 8 km default on 3 June 2026 when capacity gravity replaced
the 2 km OSM sampler. The original change documents no empirical derivation
of exactly 8 km. Treat the value as an **assumption**. Keeping the same
cutoff here isolates the effects of premises and service eligibility.

The [radius comparison](../runs/childcare-2026-12-15.yml) found that almost
all children have an age-eligible site within range. A wider search for
supplementary memberships can conceal shortages caused by fixed site quotas.
Keep the cutoff and address the quota assumption directly. The observed
tail under this rule cannot establish real trip lengths.

## Limits of the initial replay with only premises and service ages

The [paired replay](../runs/childcare-2026-12-15.yml) improves the placement
of the audited sites and leaves a smaller register deficit. It also increases
the distance error against the existing calibration reference. That replay held the distance settings constant. No
full register or simulation success is implied.

An establishment may span buildings, and several age groups may share a site.
A physical limit needs an establishment identifier and a dated count for the
relevant service. Count a child retained from the day only once. The limit
experiments are diagnostic, including the stress test on rounded model weights.
That version imposed no physical ceiling. No missing destinations were
inserted, no OSM points merged and no student flows changed.

## Follow-up decision on vacancies, capacity and travel distances

The [capacity comparison](../runs/childcare-capacity-2026-12-15.yml) supersedes
the initial treatment of quotas for childcare only. The composed base enables
`kita_capacity_limits` with `kita_service_areas`. Turning off the new switch
preserves the premises-only path. Earlier configurations without the new
key retain their legacy behaviour. Turning off service areas bypasses both.

1. Preserve all places in the all-age register in `register_capacity`. Protect
   reviewed totals before distributing the rest. Complete supplement lists
   retain the ADR-0229 accounting. Their provider-published totals may include
   other ages. The under-six `capacity` is separate. Exclude identified Horte
   and keep the unlinked remainder visible as uncertain.
2. Keep an establishment identity distinct from location and from building.
   Only pool the two confirmed Schuntersiedlung points. Dated published limits
   and explicitly itemised age offers bind, including an empty age band.
   Counts are assumptions about availability at model time. Known occupancy,
   conflicting totals and sums across shifts alone do not set ceilings.
   Count a retained member once in the register. A visitor without a role
   is counted in the day only. Neither allocation reserves a minimum.
3. For uniquely linked services, derive nursery and preschool places per
   group from the [city planning table](../../eqasim-data/data/braunschweig/schools/kita_group_sizes.csv).
   These are local estimates including fractional groups. Avoid scaling them
   back to all-age totals. Preserve building estimates elsewhere. State class
   averages describe a different population and do not determine individual
   limits. Childminding is outside the establishment catalogue.
4. Sample ceilings once per LSN unit by rounding the sum of supported places
   and distributing the result by largest remainder across sorted establishments,
   then across known age bands. Seeded ties have a separate stream. Preserve
   unscaled accounting. Attraction remains fractional.
5. The old balanced draw imposed column totals in expectation, even when
   all households lived closer to one of two equal facilities. Let children
   choose by age, size and distance. Starting with size as the weight, only
   reduce a weight if its expected demand exceeds size, using the ratio of
   size to demand, until tolerance or the existing iteration limit. These
   weights are soft. Check the realised counts separately.
6. Prefer residual supply after retaining memberships. Keep feasible draws,
   then try the nearest available eligible place for overflow. If blocked,
   augment through movable children, age bands and common establishment
   ceilings using SciPy maximum flow. Preserve the same distance edges.
   An actual deficit still raises. Rounded proportional membership targets
   remain diagnostics. A free place can stay free, and an estimate can be
   exceeded on the soft path. Neither an aggregate all-age ratio nor the
   union of day visits and memberships is an occupancy target.
7. Apply `kita_day_slope_factor` only to day destinations under capacity
   limits. Keep the 8 km rule, original supplement slopes and other levels.
   The [paired calibration](../runs/childcare-capacity-2026-12-15.yml)
   favoured halving the day coefficient on both MiD and SrV. Log the share
   affected by capacity repair separately from the nearest-site fallback.
8. Trollwald was absent in the archived destination data. Reserve 13 places
   from the Peine total only in the historical counterfactual. No evidence
   of 2025 occupancy or an active present-day location follows. Existing
   hospital exclusions and employment counts remain unchanged.

## Full-population decision on estimated limits

The [limits replay](../runs/childcare-limits-2026-12-15.yml) supersedes
the soft treatment of estimated places in the full-population path above.
With both previous Kita flags enabled, the base configuration now enables
`kita_estimated_limits`. Round each positive unverified under-six estimate
once across the establishment (half up). Keep its fractional attraction
and all-age accounting intact. Set `limit_estimated` to distinguish a model
ceiling from a documented limit. A ceiling creates no minimum occupancy.

Only apply this at sampling rate 1. Small tests retain sampled provider
limits and fractional estimates. Proportional rounding can remove every
reachable place for a child in a small sample. Rounding each site up instead
would inflate supply. The switch can be disabled to reproduce the earlier
full-scale behaviour.

Before publishing day destinations, check whether supplemental memberships
can be assigned alongside the retained children. Group identical eligible
sets, pool shared points and use separate age slots only for exhaustive
published age splits. Each available slot can carry one membership per
place. The existing 8 km rule and nearest exception apply to each child.

On a shortfall, search the residual graph for an augmenting path through
day locations. A retained child can move to a vacancy or displace another
movable child. Day-only visitors occupy day places and remain fixed. Prefer
fewer moves and then less additional distance. Verify the resulting flow,
repeat only while the deficit falls and raise on infeasibility. No register
correction rewrites an already published visit. Escorts and memberships
consume the same final locations. This check uses no random numbers.

The [full-scale replay](../runs/childcare-limits-2026-12-15.yml) documents
the Brome shortfall and the effect of coordinating the two assignments.
Survey comparisons measure calibration fit. They do not establish true
capacity or real occupancy at each site.

OSM data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
