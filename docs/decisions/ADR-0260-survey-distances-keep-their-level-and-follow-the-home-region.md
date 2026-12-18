# ADR-0260 · 2026-12-16 · Survey distances of secondary legs keep their level and follow the home region type

- **Status:** active
- **Who decided what:** the owner asked for both corrections on 2026-12-16 after the review of PR #811. The choice of
  the regional method and its parameters was made by the session that wrote this ADR (Claude) from the measurements below.

## Context

The secondary location stage draws a desired distance for every leg from MiD 2023 layers per purpose, mode and travel-time
band (ADR-0026). Two things distorted these draws.

- **Inherited mode factors.** Upstream eqasim tilts the cumulative distribution of each mode by a fixed factor: walking
  towards short, public transport and car passengers towards long distances. The factors came with the first public
  Ile-de-France pipeline (2f5680ca5, 2020) and were fitted to mode-only layers of another survey. They stayed on when the
  layers became purpose-resolved MiD distances. The leisure factor had the same history and was removed in ADR-0034.
- **One national pool.** The layers hold MiD legs from all of Germany. At equal purpose, mode and travel time, motorised
  legs are shorter in regiopolises and longer in rural areas. The deviations cancel in the regional mean, so comparisons
  of regional totals did not show them.

## Decision

- **D1.** Purpose-resolved layers are used as observed. Mode-only layers keep the factors they were fitted to.
  `secondary_distance_legacy_mode_factors: true` restores the former behaviour.
- **D2.** A drawn distance is multiplied by a factor for the RegioStaR-7 type of the person's home municipality, for car,
  car passenger and public transport. The factor compares the region's MiD legs with the pooled layer inside the same
  travel-time bands (`_region_factors_by_layer`). Subtype layers take the factor of their purpose. A cell with fewer MiD
  legs than `secondary_distance_region_factor_min_legs` keeps the pool; cells are written to the stage report and draws
  to the log. Scaling lengthens a draw at most up to the routable distance limit of the pools. A draw that lies above
  that limit already (the escort-type layers multiply the escort layer) is scaled down or kept, never cut to the limit.
  A home without a region type stops the run, and so do region codes of homes and layers that never meet, before any
  chain is solved. `secondary_distance_region_factors: false` switches D2 off.

The random stream, the reuse of the outbound distance (ADR-0026) and the fallback's sampling rule are unchanged. The
fallback samples from the same adjusted layers.

## Evidence

All figures are in the [run manifest](../runs/secondary-distance-layers-2026-12-16.yml).

- For D2, the regional factor predicts held-out MiD households better than the pool, and better than separate layers per
  region type, which are too small to keep the travel-time bands. It does not help for walking and cycling, so these modes
  stay pooled.
- Destinations of city residents move towards SrV 2023. In the rural districts most shares move slightly away.
- **The fit to MiD W12 gets slightly worse, because of D1.** Placed walking trips are longer than desired, and the former
  factor hid part of that by asking for less. Keeping an unrelated correction to offset this error was rejected.

## Rejected options

- **Separate layers per region type** and **region factors for walking and cycling**: worse on held-out households.
- **Refitting the mode factors to W12**: it would hide the placement error above inside the survey layers.
- **Home-bound layers by origin activity**: measured as arm `origin`; hardly any effect on destinations or W12.

## Consequences

- The distance-distribution stage and everything after it recompute. The secondary location stage now depends on
  `braunschweig.data.bbsr.regiostar`.
- ASSUMPTION: the national ratio between region types at equal travel time holds for the region's own municipalities.
- Open: chains between two fixed places whose desired distances cannot reach from one to the other (manifest), and the
  distance weight of the scorer, under which shop size has no effect (ADR-0230, issue #78).
