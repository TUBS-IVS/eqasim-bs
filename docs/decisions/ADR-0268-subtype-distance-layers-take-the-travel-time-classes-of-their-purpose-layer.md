# ADR-0268 · 2026-12-17 · Subtype distance layers take the travel-time classes of their purpose layer

- **Status:** active
- **Who decided what:** the programme owner approved the approach (factor per own class, reuse of the existing code) in chat on
  17 December 2026 and approved the replay on the archived 100 % run. The criteria for adopting the key were fixed in the design
  before any run. The owner decided twice on the key: on 17 December 2026, on the unbounded measurement, to switch it on although
  the gain criterion and three guards were missed; and on **18 December 2026, on the bounded measurement, to switch it ON WITH THE
  BOUND, again as an explicit exception to criteria that were not met**, in the same way as the owner exception of
  [ADR-0267](ADR-0267-mixed-secondary-chains-are-repaired-on-their-motorised-legs-only.md). The second decision replaces the first
  (see "Owner exception" for the history). It is not a met criterion. The code and this record were written by Claude (issue #818).
  [ADR-0207](ADR-0207-strolls-and-dog-walks-stay-where-they-start.md) is untouched in its own matter.

## Context

The secondary-location stage draws the desired straight-line length of every leg from a distance layer: MiD 2023 legs of one
purpose or subtype and mode, split into travel-time classes of at least 200 legs (`calculate_bounds`, `BIN_SIZE`). Small subtype
layers (`shop_non_daily`, `leisure_excursion`, ...) therefore have few, wide classes; a leg with a donor travel time of a few
minutes can draw its length from legs of a class several times as long.

A probe on the archived 100 % run on 17 December 2026 (one seed; not committed, so no figure of it is recorded here) found that
bicycle and motorised legs imply a speed above what the survey's own records of the same mode and travel-time band reach
(the survey's 99 % speed) several times more often than the 1 % expected. The speed-check analysis of the same day found: the
rounding of survey travel times explains most of the walk excess, the width of the
classes explains part of the bicycle and motorised excess, and the rest could not be separated. Downstream the harm is limited
(MATSim re-routes, the initial mode choice re-chooses most modes), so the change had to be cheap, leave the MiD distance level
alone and be adopted on a measured gain.

## Decision

- **D1. A class of a subtype layer that holds a bound of its purpose layer is cut at those bounds.** For one subtype layer and
  mode, an own class `(lo, hi]` is refinable when at least one travel-time bound of the purpose layer (`shop`, `leisure`,
  `other`; the purpose is the layer name or the name it starts with plus `_`) lies strictly inside it. It is replaced by
  sub-classes ending at those inner bounds and at `hi`; a sub-class ending at `b` takes the purpose layer's band of `b`
  (values times one factor per own class, weights and cumulative distribution copied). The factor of an own class is the weighted
  metres of the subtype's own legs in the class over the metres the purpose layer gives the same legs in its own bands, so
  **for the subtype's own legs the expected length of an own class equals today's wherever no value of the class is bounded by D5**
  (pinned by a test on a fixture without a bound). The MiD distance level of such a class stays; only the resolution in travel
  time, and with it the shape inside a class, changes. For a class with a bounded value the level is slightly lower (D5).
- **D2. The key is `secondary_distance_class_refinement`, code default `False`, production `true` in `configs/base_bs.yml`.** It
  requires `secondary_distance_by_purpose`: the layer builder raises without it, and `execute` passes the configured value on
  unchanged, so nothing is dropped silently. The code default stays `False` because only `base_bs.yml` sets the purpose layers; a default of `True` would break
  every other configuration. Switched off, every layer and every draw is byte-identical to the builder before the key.
- **D3. A class that cannot be cut stays as it is, and every case is counted.** No purpose bound inside the class, a mode missing
  in the purpose layer, a purpose band without legs, or a factor that is not a finite positive number each keep the class and
  are counted with the reason in `distance_distributions_report.json` (block `class_refinement`) and in one log line
  (`[popsim.distance_distributions] class refinement: ...`); a run with the key on warns when no class was cut and when a class was kept for an empty purpose band, a missing factor or a mode the purpose layer lacks.
- **D4. The count of legs that do not fit their travel time is a standing diagnostic, always on.** The layer builder stores, per
  mode and travel-time band (5, 15, 30, 60 minutes), the weighted 95 % and 99 % implied speed of the MiD legs for cells of at least
  500 rated legs; after every plan build the secondary-location stage counts, per mode and band and per distance-layer label,
  the legs whose desired length implies a speed above the 99 % reference, next to 1 % of the rated legs, and reports legs without
  a travel time or without a reference separately (log lines `speed fit <mode>:` and the block `speed_fit` of
  `secondary_locations_report.json`). It changes no draw. The code is `braunschweig/popsim/speed_fit.py`. **Scope:** the count
  covers the legs of the bounded chains; legs of unbounded chains (no origin or no destination) get their lengths in the
  fallback placer and are outside it, so the block `speed_fit` carries their number of chains and legs
  (`unbounded_chains_left_out`, summed over the placement passes) and the log line prints it. The tables of neither replay show
  the number: the replay wrapper `refinement_replay.py` computes its own count with `speed_fit.speed_fit_counts` on the first plan
  build and does not read the `speed_fit` block of the stage, although the second measurement (tree `3a087070f`) already wrote the
  field.
- **D5. A refined value is bounded at the layers' distance limit, by the rule of the sampler.** The layer builder drops every MiD
  leg beyond `max_distance_m` (production 45,000 m straight line, issue #442), so no unrefined layer holds a value above it, and the
  sampler's region-factor scaling respects it (`_desired_distance_m` of the distance sampling). The first version of the refinement wrote
  purpose values times the class factor with no bound and could exceed the limit (found by the final review of the branch,
  17 December 2026). A refined value is now `min(value x factor, max(value, max_distance_m))`: scaling lengthens a value at most up
  to the limit and never cuts a value that lies above it already. This is the same rule as the sampler's, not a new cap. Where the
  bound bites, a class's own legs draw less than their mean distance, so **the level of an own class is kept exactly only for classes
  without a bounded value**; the report block `class_refinement.distance_bound` counts, per layer and mode and in total, the bounded
  values and their weight and, per class, the relative shortfall of the class mean (the totals carry the largest), and the builder
  logs it as a rate (`class refinement bounded at ...`). Without a limit (`max_distance_m` unset) no bound applies and the layers are
  byte-identical to the unbounded version; so they are with the key off. `bounded_weight_share` is the raw survey weight of the
  purpose-band values that were bounded over the raw weight of all refined pieces; it is not the share of the subtype's draws
  (a purpose band that two pieces copy counts twice).

## Options considered

| Approach | Mechanism | Verdict |
|---|---|---|
| A. Factor per own class | Where the purpose layer has bounds inside a subtype class, the lengths come from the purpose layer's finer classes, scaled by one factor per own class and bounded at the layers' distance limit (D5) | **chosen**: no threshold, keeps the MiD level of an own class for the survey's own legs exactly where no value is bounded (slightly lower where the bound bites, D5), changes large layers little and small layers most, and its factor is the calculation the region factors already perform |
| A'. Factor per own class without the bound | The first version of A: purpose values times the factor, no bound | rejected after the final review: it wrote values above the layers' limit, which `run()` and the sampler never allow |
| B. Threshold | Own classes above a minimum number of legs, otherwise the purpose layer times one factor per layer | rejected: an arbitrary threshold and a jump at it; one factor per layer loses the level per class |
| C. Smaller minimum class size | `BIN_SIZE` below 200 for small layers | rejected: does not resolve times under 5 minutes (survey times are rounded) and makes thin classes |

## Measurement

Two replays of the archived 100 % run, arms `off` and `on` of the key, one solve each, first placement pass, one seed, no MATSim
run, both on 17 December 2026: the **first (unbounded, tree `e329eb091`)** and the **second (bounded at the layers' limit, tree
`3a087070f`)**. All figures, with their tables, are in the [run manifest](../runs/secondary-distance-class-refinement-2026-12-18.yml)
(the tables of the first are in the subfolder `unbounded_e329eb091/` of its artifact folder); the criteria were fixed in the design
before any run.

- **Null case and arm check: passed in both.** The `off` arm reproduces the committed final arm of PR 823 in placed legs and in the
  chain-repair block, and the `off` arm of the second replay equals that of the first; both arms have the same plan-builder seed and
  the same solver seed.
- **Gain (ASSUMPTION: the 50 % line): not met in either.** The excess of legs above the survey's 99 % speed falls for every mode
  (bicycle, car, car passenger, pt, walk), but for bicycle and for the three motorised modes together by far less than the line.
- **Guards missed (three, the same in both):** W12 trip-length distance of shop (a rise above the owner's tolerance of 16 December
  2026, 0.0001), mean desired length of bicycle (falls) and of pt (rises) beyond the tolerance of 1 % (ASSUMPTION). All other guards
  hold: walk excess, W12 leisure, other and escort, clamped share of chains, no chain infeasible, walk legs beyond 5 km, mean
  desired length of car, car passenger and walk.
- **By the rule of the design the key is not adopted** (adopted only if the gain and every guard hold), in either measurement.
- **Effect of the bound (second against first):** the excess of the car, car-passenger and pt legs is a little lower with the bound,
  that of bicycle and walk is equal, no W12 value moves noticeably, and the leisure W12 gain is slightly larger with the
  bound. The worry that the leisure gain came from lengths beyond the limit is therefore not confirmed (one seed; so small a
  difference is not distinguishable from solver noise; figures in the manifest).
- **Size of the bound:** a small share of the refined cell values and of their weight is bounded (totals, weight share and the 23
  layer-modes concerned are in the manifest), concentrated in the car, car-passenger and pt layers of `leisure_excursion`,
  `leisure_visit`, `leisure_unspecified` and `shop_non_daily`; the largest shortfall of an own class mean is in the manifest
  (row "distance bound per layer and mode").

## Owner exception (decision of 18 December 2026, replacing that of 17 December)

**History.** (1) 17 December 2026: the owner switched the key on, on the unbounded measurement, as an exception to the missed
criteria; the owner did not know that refined cell values could exceed the layers' distance limit. (2) The final review of the
branch (17 December) found this: `run()` drops every MiD leg beyond `max_distance_m` and the sampler respects it, but the refinement
wrote values times the class factor with no bound. A false reason for the owner's exception and seven minor findings of that review
were fixed in an earlier commit. (3) Commit `3a087070f` bounds a refined value by the sampler's rule (D5); an independent check
(Opus, high effort) found no defect (byte-identical to the unbounded code without a limit and with the key off; each value either
unchanged or at the limit). (4) Before the second run the planning session fixed a rule that binds its recommendation (every number
an ASSUMPTION): recommend ON only if the leisure W12 distance is at least 0.001 below off, no purpose's W12 distance rises by more
than max(0.0001, twice its seed spread of PR 823), and the excess does not rise for bicycle nor for the motorised modes together.
(5) The second measurement satisfies all three conditions; the design's criteria are still missed. (6) **18 December 2026: the owner
decided ON WITH THE BOUND**, on the table of the second measurement (off, on without the bound, on with the bound), as an explicit
**exception to the design's criteria that were missed**, not as a met criterion. The rule of (4) binds the recommendation, not the
owner; it is no criterion of the design and does not replace it.

Reasons given to the owner and accepted:

- The measured excess falls for every mode, W12 leisure improves, and the one guard missed on a distance fit, W12
  shop, rises by far less than that improvement. One seed pair of the replay of PR 823 gives a shop spread for the
  `all_legs` rule, and the shop rise stays below twice that spread (figures in the [run manifest](../runs/secondary-distance-class-refinement-2026-12-18.yml)): with one seed it cannot be told apart from solver noise (not
  established).
- The mean-length guard assumed that the model's legs are spread over travel time within a class as the survey's legs are. They
  are not (the model's legs follow the donors' travel times), so a change of the mode means is expected when lengths follow
  travel time more finely. The level per own class is kept for the survey's own legs wherever no value is bounded (a local check of the unbounded implementation on the full MiD file found only rounding-level
  deviations; a local check, not a committed table; the unit test pins it on a fixture without a bound).

Not every indicator moves in the favourable direction: the excess of the walk band 5 to 15 minutes, of the bicycle band up to 5
minutes, of the car, car-passenger and pt bands over 60 minutes, and of the layer label `leisure_activity` (bicycle, pt and walk)
rises (manifest, row "where the excess rises"); the bicycle mean falls and the pt mean rises by more than the guard.

## Limits

- Top-level purpose layers (`education`, `work`, `escort`, `home`, `shop`, `leisure`, `other`) have no parent layer and are not
  refined; their coarse cells (education has one class per mode) stay. The count per distance-layer label cannot separate them:
  shop, escort and fixed-anchor legs carry no label, and most of the remaining excess of the `on` arm is in that label `unlabelled`
  (manifest).
- **The bound costs level in the bounded classes.** An own class with a bounded value draws less than its mean distance; the
  shortfall per class is reported (`class_refinement.distance_bound.class_mean_shortfall` per layer and mode). Only the maximum is in the totals; the per-class table is in the manifest.
  The level argument of D1 holds
  exactly only for the other classes.
- **Possible pile-up at the limit.** A bounded value sits exactly at `max_distance_m`; the bounded values carry a small share of the
  refined weight, but whether the drawn legs pile up at the limit was not counted (ASSUMPTION: the pile-up is of the size of that
  share).
- The shape inside a refined class is the purpose layer's, scaled by the class factor (ASSUMPTION: the purpose layer's shape
  within a band is that of the subtype). The loop-free leisure layers of issue #679 (ADR-0207) take that shape from the `leisure`
  purpose layer, which still holds the walk and bicycle strolls those layers leave out; the mean of every unbounded own class is
  kept, only the shape inside the class changes. This is a plausible reason for the rise of the `leisure_activity` excess; it was
  not tested.
- One seed, one first placement pass, one plan build per arm, no MATSim run: the figures say nothing about simulation results.
  The reference of the count is the survey's own 99 % speed (cells of at least 500 legs, ASSUMPTION), not an observed plausibility
  limit; agreement with it is not validation of the lengths. The numbers of the rule of (4) are ASSUMPTIONS from one seed pair.
- **ADR-0207 is untouched in its own matter:** strolls stay where they start, no draw is rejected or capped after it is made. The
  bound limits table values at the limit `run()` and the sampler already apply; the chain repair, the sampler and the solver are
  unchanged.

## Consequences

- The distance-distribution stage and everything downstream recompute (new key, new layers, new report blocks); no PopulationSim
  stage changes. The stage report of the layers gains `class_refinement` (with the block `distance_bound` when the layers have a
  distance limit) and `implied_speed_reference`, the secondary-location report gains `speed_fit` (always, once a plan was built).
- Every later run reports how many legs do not fit their travel time (D4); the replays show the remaining excess (every mode is
  still above the 1 % expected; manifest).
- Open points for #818: the top-level purpose layers, and the excess that remains (the manifest tables show it per mode, band
  and layer label).
- Open point of the bound: the per-class shortfalls and a possible pile-up of values at the limit (Limits).
- ASSUMPTIONS, by name: the numbers of the rule fixed before the second run (leisure gain of 0.001, the W12 limits from twice the
  seed spread); the 50 % gain line; the walk guard width (twice the square root of the off count; the wrapper reads
  "off count" as the walk legs above the 99 % reference in the off arm, and read as the excess it gives a slightly lower bound;
  the on arm holds either way; counts and bounds are in the manifest); the clamped-share tolerance of 0.10 percentage points; the long-walk-leg tolerance
  of 2 %; the mean-length tolerance of 1 %; the 500-leg minimum of a reference cell; the purpose layer's shape inside a refined
  class.
