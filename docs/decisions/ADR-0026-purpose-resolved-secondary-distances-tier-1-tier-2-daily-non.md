# ADR-0026 · 2026-06-25 · Purpose-resolved secondary distances (Tier 1 + Tier 2 daily/non-daily)
- **Status:** active
- **Context:** `_sample_leg_distance` drew the desired distance per mode only, so a shop-by-car and
  a leisure-by-car leg drew the same distribution, diluting shop distances by the longer leisure tail.
- **Decision:** Tier 1 — build per-(purpose×mode×band) distributions (`secondary_distance_by_purpose`).
  Tier 2 — split shopping into daily/non-daily (`secondary_shop_daily_split`) via a seeded subtype
  imputation from MiD W_ZWD, with daily/non-daily distances and `retail_daily`/`retail_non_daily`
  building placement. Both flags ON in the all-features popsim configs.
- **Rationale:** MiD W_GEW means show ~3× shop and ~5× leisure subtype distance ranges; OFF baseline
  EMD (shop 0.053/leisure 0.064/other 0.018) is below the 0.08 threshold, so this is a realism
  *refinement*.
- **Sampling limits:** Tier 1 estimates each purpose and mode from its own MiD legs, even
  for small samples. It does not pool sparse cells or report their share of draws.
  The [minimum observation threshold](../features/secondary-distances.md) applies to
  subtype probabilities.
- **Consequences:** The eqasim output purpose stays shop/leisure/other; resolution is internal.
  A later leisure W12 fix (ADR-0033) corrected a double-counting interaction.
- **Evidence:** `docs/features/secondary-distances.md`; commits `c68c8df`, `706b87a`, `8e98e3d`;
  PROJECT_STATUS.md §2.4 (MiD W12 per-purpose).

## Fixed endpoints (2026-12-16)

The original mode-only sampler used `other` for the last leg of a bounded
chain (f31bedcd3). The purpose split (a627fcaba) turned that placeholder
into an actual choice of distance distribution. The splitter already knew
the endpoint purpose but removed it from the list of activities to place.

Retain the purpose separately. Use the actual destination's MiD layer,
return mode and travel-time band. With exactly one intermediate activity
and identical endpoint coordinates, reuse the outbound Euclidean distance.
There is only one possible radius for that pair of points. Independently
sampling two radii makes every radius between them equally good under
the sum of absolute errors. Travel times and modes remain independent inputs.
Longer chains can visit different first and last stops, so keep separate draws.

The implementation and rollback are described in [secondary distances](../features/secondary-distances.md).
The [shopping comparison](../runs/secondary-shopping-returns-2026-12-15.yml)
motivates distinguishing the two geometries. It cannot establish the behavioural
fit of the full correction. The [input replay](../runs/secondary-fixed-anchors-2026-12-16.yml)
checks which legs changed.

