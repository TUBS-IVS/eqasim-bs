# ADR-0268 · 2026-12-17 · Subtype distance layers take the travel-time classes of their purpose layer

- **Status:** active
- **Who decided what:** the programme owner approved the approach (factor per own class, reuse of the existing code) in chat on
  17 December 2026 and approved the replay on the archived 100 % run. The criteria for adopting the key were fixed in the design
  before any run. After the replay the owner decided on 17 December 2026 to **switch the key ON in production although the gain
  criterion and three guards were missed**: an explicit exception to criteria that were not met, in the same way as the owner
  exception of [ADR-0267](ADR-0267-mixed-secondary-chains-are-repaired-on-their-motorised-legs-only.md). It is not a met criterion
  (see "Owner exception"). The code and this record were written by Claude (issue #818). [ADR-0207](ADR-0207-strolls-and-dog-walks-stay-where-they-start.md)
  is untouched.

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
  **for the subtype's own legs the expected length of every own class equals today's** (pinned by a test). The MiD distance level
  of every own class stays; only the resolution in travel time, and with it the shape inside a class, changes.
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
  (`unbounded_chains_left_out`, summed over the placement passes) and the log line prints it. The replay of this record ran
  before that field existed, so its tables do not show the number.

## Options considered

| Approach | Mechanism | Verdict |
|---|---|---|
| A. Factor per own class | Where the purpose layer has bounds inside a subtype class, the lengths come from the purpose layer's finer classes, scaled by one factor per own class | **chosen**: no threshold, keeps the MiD level of every own class exactly for the survey's own legs, changes large layers little and small layers most, and its factor is the calculation the region factors already perform |
| B. Threshold | Own classes above a minimum number of legs, otherwise the purpose layer times one factor per layer | rejected: an arbitrary threshold and a jump at it; one factor per layer loses the level per class |
| C. Smaller minimum class size | `BIN_SIZE` below 200 for small layers | rejected: does not resolve times under 5 minutes (survey times are rounded) and makes thin classes |

## Measurement

Replay of the archived 100 % run, arms `off` and `on` of the key, one solve each, first placement pass, one seed, no MATSim run;
tree `e329eb091`, 17 December 2026, 19:28 to 19:59 CET. All figures, with their tables, are in the
[run manifest](../runs/secondary-distance-class-refinement-2026-12-18.yml); the criteria below were fixed in the design before any run.

- **Null case and arm check: passed.** The `off` arm reproduces the committed final arm of PR 823 in placed legs and in the
  chain-repair block; both arms have the same plan-builder seed and the same solver seed.
- **Gain (ASSUMPTION: the 50 % line): not met.** The excess of legs above the survey's 99 % speed fell for bicycle from
  7,864.85 to 6,046.85 (-23.1 %) and for car, car passenger and pt together from 29,558.54 to 25,190.54 (-14.8 %); the line was
  -50 %.
- **Guards missed (three):** W12 trip-length distance of shop (0.012846 to 0.013014, +0.000168; the owner's tolerance of
  16 December 2026 is +0.0001), mean desired length of bicycle (3.087 to 3.004 km, -2.7 %) and of pt (8.104 to 8.211 km,
  +1.3 %), against a tolerance of 1 % (ASSUMPTION).
- **Guards held:** walk excess (12,909.47 to 12,245.47), W12 leisure (0.021795 to 0.019880), other and escort, clamped share of
  chains (3.33 % to 3.25 %), no chain infeasible, walk legs with a desired length beyond 5 km (23,648 to 23,220), mean desired
  length of car, car passenger and walk.
- **By the rule fixed beforehand the key is not adopted** (design: adopted only if the gain and every guard hold).

## Owner exception (17 December 2026)

The owner switched the key on in production, as an explicit **exception to the criteria that were missed**, not as a met
criterion. Reasons given to the owner and accepted:

- The measured excess fell for every mode (bicycle -23.1 %, car -10.1 %, car passenger -32.5 %, pt -8.6 %, walk -5.1 %), W12
  leisure improved by 0.0019, and the one guard missed on a distance fit, W12 shop (+0.00017), is about a tenth of that
  improvement (0.088 of it). One seed pair of the replay of PR 823 gave a shop spread of 0.000093 for the `all_legs` rule, so
  the shop difference is 1.8 times that one-pair spread: with one seed it cannot be told apart from solver noise (not established).
- The mean-length guard assumed that the model's legs are spread over travel time within a class as the survey's legs are. They
  are not (the model's legs follow the donors' travel times), so a change of the mode means is expected when lengths follow
  travel time more finely. The level per own class is exact for the survey's own legs (worst deviation 1e-14 in the local
  check of the implementation on the full MiD file, 211 of 275 subtype classes refined into 860; a local check, not a committed
  table).

Not every indicator moves in the favourable direction: the excess of the walk band 5 to 15 minutes, of the bicycle band up to 5 minutes, of the car, car-passenger
and pt bands over 60 minutes, and of the layer label `leisure_activity` (bicycle, pt and walk) rises (manifest, row "Where the
excess rises"); the bicycle mean falls and the pt mean rises by more than the guard.

## Limits

- Top-level purpose layers (`education`, `work`, `escort`, `home`, `shop`, `leisure`, `other`) have no parent layer and are not
  refined; their coarse cells (education has one class per mode) stay. The count per distance-layer label cannot separate them:
  shop, escort and fixed-anchor legs carry no label, and 33,042 of the 43,483 excess legs of the `on` arm (sum over the five
  modes, manifest) are in that label `unlabelled`.
- The shape inside a refined class is the purpose layer's, scaled by the class factor (ASSUMPTION: the purpose layer's shape
  within a band is that of the subtype). The loop-free leisure layers of issue #679 (ADR-0207) take that shape from the `leisure`
  purpose layer, which still holds the walk and bicycle strolls those layers leave out; the mean of every own class is kept, only
  the shape inside the class changes. This is a plausible reason for the rise of the `leisure_activity` excess; it was not tested.
- One seed, one first placement pass, one plan build per arm, no MATSim run: the figures say nothing about simulation results.
  The reference of the count is the survey's own 99 % speed (cells of at least 500 legs, ASSUMPTION), not an observed plausibility
  limit; agreement with it is not validation of the lengths.
- **ADR-0207 is untouched:** no cap, no band and no rejection of a drawn distance, no correction after the draw. The chain repair,
  the sampler and the solver are unchanged.

## Consequences

- The distance-distribution stage and everything downstream recompute (new key, new layers, new report blocks); no PopulationSim
  stage changes. The stage report of the layers gains `class_refinement` and `implied_speed_reference`, the secondary-location
  report gains `speed_fit` (always, once a plan was built).
- Every later run reports how many legs do not fit their travel time (D4); the replay shows the remaining excess (in the `on` arm
  2.6 % to 3.4 % of the rated legs of a mode, against the 1 % expected; walk 3.2 %).
- Open points for #818: the top-level purpose layers, and the excess that remains (the manifest tables show it per mode, band
  and layer label).
- ASSUMPTIONS, by name: the 50 % gain line; the walk guard width (twice the square root of the off count; the wrapper reads
  "off count" as the walk legs above the 99 % reference in the off arm, 18,370, which gives the bound 13,180.54; read as the
  excess 12,909.47 it gives 13,136.7; the on arm, 12,245.47, holds either way); the clamped-share tolerance of 0.10 percentage points; the long-walk-leg tolerance
  of 2 %; the mean-length tolerance of 1 %; the 500-leg minimum of a reference cell; the purpose layer's shape inside a refined
  class.
