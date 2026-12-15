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
   columns, weighting and draws. The replay compares all original facility
   fields and each of the 43,519 day assignments.

## Why the comparison keeps 8 km

[Commit 78afb47b9](https://github.com/TUBS-IVS/eqasim-bs/commit/78afb47b97e5e2cfd8d00fb81cc2caf931778b35)
introduced the 8 km default on 3 June 2026 when capacity gravity replaced
the 2 km OSM sampler. The original change documents no empirical derivation
of exactly 8 km. Treat the value as an **assumption**. Keeping the same
cutoff here isolates the effects of premises and service eligibility.

The corrected 11 December replay uses straight-line distance from home,
in EPSG:25832. A nearest-neighbour check by age finds at least one eligible
facility within 8 km for 43,516 of 43,519 children. The other three (0.0069%)
use the nearest eligible site at 8.058, 9.611 and 9.723 km. The median is
0.731 km and the 95th percentile is 4.437 km. The cutoff itself truncates
the choice set. The small excess count documents geographic coverage under
the rule. It cannot establish the fraction of longer trips in the real world.

Eligibility within range differs from residual capacity. None of the 11,419
supplement applicants needs the nearest exception at 8 km, yet 1,157 cannot
fit together. A wider search for supplements alone changes that deficit
to 567 at 10 km, 127 at 12 km, 44 at 15 km and zero at 20 km. The day draw,
35,663 retained places and site quotas stay fixed in this comparison.
These are bounds on feasibility. No change to the production radius follows.

## Limits

The [paired replay](../runs/childcare-2026-12-15.yml) improves the placement
of the audited sites and leaves a smaller register deficit. It also increases
the distance error against the existing calibration reference. Keep the
distance settings unchanged pending a separate calibration decision. No
full register or simulation success is implied.

An establishment may span buildings, and several age groups may share a site.
A physical limit needs an establishment identifier and a dated count for the
relevant service. Count a child retained from the day only once. The limit
experiments are diagnostic, including the stress test on rounded model weights.
There is no production hard cap in this decision. No missing destinations were
inserted, no OSM points merged and no student flows changed.

OSM data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
