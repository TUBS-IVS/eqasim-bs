# Purpose-resolved secondary activity distances (Tier 1 + Tier 2)


Secondary activity trip-distance distributions are refined by sourcing the
desired leg distance per **eqasim secondary purpose** (shop / leisure / other)
instead of per mode only, and — for shopping — by distinguishing **daily-needs
vs non-daily** trips both in distance sampling and in which building type they
are placed at. The eqasim activity taxonomy is **unchanged**: the pipeline output
purpose stays `shop` / `leisure` / `other`; the resolution is internal to the
distance sampler and the location placement.

**Root cause.** `_sample_leg_distance` in
`braunschweig/synthesis/locations/secondary_chainsolvers/` (a single-file stage
module at the time; a stage package with the same synpp module path since the
#266 split — the function now lives in its `distance_sampling` submodule)
previously drew the
desired distance from `distance_distributions[mode][travel_time_band]` — purpose
was ignored (except a leisure scaling factor). So a shop-by-car and a
leisure-by-car leg drew the **same** distribution, diluting shop distances by the
longer leisure tail. MiD 2023 W_GEW-weighted mean distances by coarse purpose
confirm a ~3× shop subtype range (daily 3.9 km vs non-daily 8.6 km) and a ~5×
leisure subtype range (dog-walk 3.9 km vs visit-friends 21.3 km). The OFF
baseline measures shop EMD 0.053, leisure EMD 0.064, other EMD 0.018 against MiD
W12 — all below the 0.08 quality threshold, so this is a **realism refinement**,
not a broken model.

**Tier 1 — per-(purpose x mode) distributions (`secondary_distance_by_purpose`).** 
`braunschweig/popsim/distance_distributions.py` (`run`) builds CDFs grouped by
(destination purpose x mode x travel-time band) instead of (mode x band),
W_GEW-weighted, using `wegkm_imp / DETOUR_FACTOR` (1.3 — documented ASSUMPTION;
see below) for the euclidean conversion. The output structure gains a purpose
layer: `distributions[purpose][mode]{bounds, distributions:[{values,cdf}]}`.
`_sample_leg_distance` indexes `[purpose][mode][band]` for purpose-resolved
distributions and `[mode][band]` for the legacy mode-only input. The default
ENTD stage is unchanged.

**Small samples.** Tier 1 builds each observed (purpose, mode) distribution
from its own MiD legs, even when few observations are available. It neither
pools across purposes nor counts draws from sparse cells. This also applies
to fixed destinations such as home, work and education. The
`fixed anchor distances` log reports the share of bounded ends using a portal
proxy, so it cannot tell us how often the solver draws from small samples.

`secondary_distance_min_obs` governs subtype probabilities. When a (mode,
travel-time band) cell has too few labelled legs, the sampler uses the
marginal subtype shares for that purpose. The threshold does not affect how
the distance distributions are built.

**Fixed endpoints (`secondary_fixed_anchor_distances`, default true).** With
purpose-resolved sampling, the splitter keeps the fixed destination purpose
separate from the variable stops. The solver still sees its existing `home`
marker and the fixed coordinates. Only the desired distance of the last leg
changes. The production stage and calibration use the same plan builder.

| Bounded chain | Final desired Euclidean distance |
|---|---|
| Exactly one stop and identical start and end coordinates | Reuse the outbound distance, including any subtype choice. Consume the reserved return draw to keep subsequent random numbers aligned. |
| Other chains ending at home, work or education | Sample the corresponding MiD purpose, mode and travel-time band. |
| Linked escort or jointly placed child | Use the aggregate escort layer or the child's original activity purpose, respectively. No second placement decision. |
| Portal gate | Keep the former `other` proxy because a network gate has no survey purpose. Count and report this approximation. |

The first row takes precedence. Missing required purpose or mode data stops
the run. Setting the switch to false restores the old `other` lookup for all
fixed endpoints. Mode-only configurations, unbounded fallback placement and
the independent stroll handling retain their existing rules. See [ADR-0026](../decisions/ADR-0026-purpose-resolved-secondary-distances-tier-1-tier-2-daily-non.md).

**Level of the layers ([ADR-0260](../decisions/ADR-0260-survey-distances-keep-their-level-and-follow-the-home-region.md)).**
Purpose-resolved layers hold the survey distances as observed, without the mode factors inherited from
upstream eqasim. Each draw for a motorised mode is scaled to the RegioStaR-7 type of the person's home
municipality. The stage report lists the factor and the MiD legs of every cell, the `home region factors`
log line the share of draws that kept the pooled layer.

**Tier 2 — daily / non-daily shopping split (`secondary_shop_daily_split`).** 
Tier 1 already incorporates the shop aggregate distribution (~80% daily mix).
Tier 2 additionally makes the **joint (distance, building type)** realistic.

- **Subtype imputation.** Each synthetic shop leg is imputed a subtype (`daily` /
  `non_daily`) by a seeded draw from `P(daily | mode, travel-time band)` learned
  from the labelled CATI/CAWI MiD legs (MiD W_ZWD 501 = daily; 502/503/504/505 =
  non-daily; PAPI/children sentinels 2202/4402/... excluded from estimation). The
  conditional model is *estimated* on the 60% of shop legs that carry W_ZWD, then
  *imputed onto 100%* of synthetic shop legs from their observed covariates — so a
  PAPI-donor leg still receives a subtype draw, nothing is dropped. The labelled
  fraction, per-cell counts, and any covariate cell that fell back to the marginal
  share are **logged** (no silent fallback). Implemented in
  `braunschweig/popsim/shop_subtype.py`. The seeded RNG uses `random_seed` plus
  an offset.
- **Distance.** Tier 1's shop distribution is further split into `shop_daily` /
  `shop_non_daily` (W_ZWD 501 vs 502-505), and `_sample_leg_distance` uses the
  subtype key.
- **Building placement.** The chainsolver's `_build_locations_df` maps internal
  activity `shop_daily` to the `potential_retail_daily` column and `shop_non_daily`
  to `potential_retail_non_daily`, splitting the `pot_shop` sum that was previously
  undifferentiated. After solving, both internal names map back to eqasim purpose
  `shop` — the location output schema (`[person_id, commune_id, location_id,
  geometry]`) is unchanged. The carla solver accepts the internal activity names
  directly (verified by a smoke test in `tests/test_secondary_chainsolvers.py`).

**Tier 2 — leisure (4-group) and other/errand subtype split (`secondary_leisure_subtype_split`,
`secondary_other_subtype_split`, issue [#127](https://github.com/TUBS-IVS/eqasim-bs/issues/127)).**
Generalises the shop daily/non-daily mechanism (distance + placement, conditioned on a
subtype) from a single binary purpose to two multinomial purposes, using the same
estimate-on-labelled / impute-onto-100% / log-the-rate pattern.

- **Motivation.** The single `leisure` distance layer blurred a real three-tiered
  structure: a 2026-07-09 W_GEW-weighted measurement on raw MiD Wege (`wegkm_imp`
  clipped at 200 km) found a ~25x spread inside `leisure` (dog-walk-class legs ~4 km
  vs a 45-100 km excursion tail) and a ~3x spread inside the errand share of `other`
  (W_ZWECK=5, 5-9 km vs 11-16 km).
- **Taxonomy (grouping criterion was the measured W_ZWD distance clustering; the
  semantic labels are now VERIFIED against the codeplan).** The MiD 2023 codeplan xlsx
  was not available during implementation, so every per-code label originally carried a
  `label to verify (codeplan)` marker. Issue #242 / ADR-0113 read the codeplan
  (`MiD2023_Codeplaene_B1_Standard_v1.1.xlsx`, sheet Wege, `W_ZWD`): every group
  member's label is now written into `braunschweig/popsim/purpose_subtype.py`, no
  marker is left, and the grouping is confirmed plausible under those labels. The two
  provisional boundary codes are resolved: **W_ZWD 799** ("Freizeit k.A.") is a
  NO-DETAIL code and moves to the leisure sentinel set under
  `purpose_subtype_codeplan_sentinels` (as does 699 "Erledigung k.A." in
  `other_errand_long`), while **W_ZWD 601** ("Arztbesuch/medizinisch") STAYS in
  `other_errand_short` with 602 -- which is also how the SrV crosswalk pairs it (SrV
  `V_ZWECK` 10 "Behoerdengang, Arztbesuch"). Code 999 has no label in the verified
  excerpt and remains a sentinel on that basis, stated as such in the module. The
  group tables below show the DEFAULT (flag-off) membership; feature record
  `w_zwd_codeplan_sentinels` carries the production state and ADR-0113 the reasoning
  and the committed SrV comparison.

  | leisure group | W_ZWD codes | measured mean | placement |
  |---|---|---|---|
  | `leisure_local` | 706, 710, 711, 713, 716 | ~4-7 km | `potential_leisure` |
  | `leisure_visit` | 701 | 19.1 km | `potential_visit` (residential, NEW) |
  | `leisure_activity` | 702, 703, 704, 707, 720, 721, 799 | ~10-18 km | `potential_leisure` |
  | `leisure_excursion` | 708, 709, 722 | 45-100 km | `potential_leisure` (boundary-clip share logged) |
  | `leisure_unspecified` | none -- raw `W_ZWECK` 10 | 12.7 km (ad-hoc, in-sample, on the layer's own donor frame) | `potential_leisure` |

  The FIFTH leisure group is not a `W_ZWD` grouping at all
  ([ADR-0115](../decisions/ADR-0115-leisure-unspecified-subtype.md), flag
  `leisure_unspecified_subtype`, feature record `leisure_unspecified_subtype`): MiD `W_ZWECK` 10
  "anderer Zweck" legs are leisure only through `w_zweck_10_as_leisure` (ADR-0111) and never carry
  a leisure `W_ZWD` detail code, so no `W_ZWD` clustering can reach them and the four groups above
  would have to be IMPUTED onto them. They are instead labelled by the raw `W_ZWECK` code
  (`purpose_subtype.SubtypeSpec.zweck_groups`, applied by the shared helper
  `purpose_subtype.label_legs`, which lets a `W_ZWECK` group win over a detail code and counts how
  often that happens), get their own distance layer (Step 8b, built outside the `W_ZWD` branch),
  and are placed on the generic `pot_leisure` -- never on the residential `pot_visit` pool. They
  are 43.24 % of the labelled leisure mass on the committed reference's WEEKDAY non-rbW universe,
  with `wegkm_imp` p25/p50/p75 = 1.27 / 3.26 / 9.50 km (committed
  `mid2023_w_zwd_group_reference.csv`, spec variant `codeplan_unspecified`). Note the two leg
  universes that ADR-0116 closed: the decider and the layers USED to estimate on every delivered
  MiD Wege row, where the same share is about 0.387 and the clipped donor mean about 12.7 km rather
  than 12.0 km (pre-existing since #127; ADR-0115 Consequences "Two universes"). Since
  `secondary_mid_weekday_legs_only` (production true, ADR-0116) both stages estimate on the SAME
  weekday non-rbW universe this reference measures -- one shared function,
  `braunschweig.popsim.trips.weekday_diary_leg_mask` -- so the only remaining differences are
  `run()`'s own validity filters (a usable travel time, and the two leg ends not both primary
  activities). With the flag off the old mismatch is back.

  | other group | definition | measured mean | placement |
  |---|---|---|---|
  | `other_errand_short` | W_ZWECK=5 & W_ZWD in {601, 602} | ~5-9 km | errand potential (ADR-0190) |
  | `other_errand_long` | W_ZWECK=5 & W_ZWD in {603, 604, 605, 699} | ~11-16 km | errand potential (ADR-0190) |
  | `other_escort` | W_ZWECK=6 (Bringen/Holen; no W_ZWD detail exists) | ~4.5-8.5 km | errand potential (ADR-0190) |
  | `other_rest` | remaining `other` W_ZWECK values | not separately estimated | errand potential (ADR-0190) |

  Sentinels (2202/4402 PAPI/child, 599/999, and cross-purpose stray codes) are
  excluded from estimation and imputed like the unlabelled leisure/other legs, mirroring
  the shop pattern. `other_escort` needs no W_ZWD label because `W_ZWECK` itself is
  always present; the errand short/long split is estimated only within `other_errand`
  legs. Placement of all four `other` groups is deliberately left on the existing
  other potential (since ADR-0190 the delivered `potential_errands`; see
  docs/features/building-potentials.md) -- no placement change for `other` in this
  wave (avoids a double intervention).
- **Generic estimator (`braunschweig/popsim/purpose_subtype.py`).** Generalises the
  shop pattern (previously `shop_subtype.py`-only) to multinomial groups:
  `estimate_group_probabilities` learns `P(group | mode, travel-time band)` W_GEW-weighted
  on labelled legs (`min_obs=30` per cell, marginal fallback), `impute_groups` draws a
  group per synthetic leg with a seeded RNG, `code_coverage_guard` raises if a labelled
  code is not mapped to any group or sentinel (no silent NaN bucket). `shop_subtype.py`
  is untouched (byte-identical shop goldens); migrating it into the generic module is
  explicitly out of scope for this wave (follow-up, avoids golden churn).
- **Distance layer (`braunschweig/popsim/distance_distributions.py`).** Two new steps
  (Step 8 leisure, Step 9 other) mirror the existing shop-split step: build CDFs per
  group x mode x travel-time band from the raw `W_ZWECK`/`W_ZWD` columns (the raw
  `W_ZWECK` code is now kept through the optional-column selection specifically because
  `other_escort` (W_ZWECK=6) and `other_errand` (W_ZWECK=5) both map to the same
  `following_purpose == "other"` and would otherwise be indistinguishable), warn and
  skip if the required column is absent, keep the aggregate `leisure` / `other` key
  either way. Both flags require `secondary_distance_by_purpose=True`.
- **Imputation + leg rewrite (`secondary_chainsolvers/deciders.py` + `plans.py`).** `_build_leisure_subtype_decider`
  / `_build_other_subtype_decider` estimate once at decider-build time (logging the
  labelled-share and fallback rate there, not per leg, to avoid log spam at population
  scale) and impute a group onto every synthetic leg via dedicated seeded RNG streams:
  `LEISURE_SUBTYPE_SEED_OFFSET = 90212`, `OTHER_SUBTYPE_SEED_OFFSET = 90213` (next to
  the existing `SHOP_SUBTYPE_SEED_OFFSET = 90211`), each fully independent so any
  subset of {shop, leisure, other} splits being ON/OFF leaves the others' draws and the
  OFF path byte-identical. `other_rest` legs are deliberately left at their default
  `to_act_type == "other"` placement/distance behaviour (no group-specific treatment).
- **`pot_visit` residential placement (`leisure_visit_building_potential`, requires
  `secondary_leisure_subtype_split`).** `leisure_visit` legs (measured mean 19.1 km,
  MiD W_ZWD=701) are placed at residential buildings instead of the generic leisure
  potential, reusing `braunschweig.data.buildings` -- the SAME ALKIS-derived,
  area-weighted residential frame `synthesis/locations/home_cell.py` already consumes
  for home placement (`weight = area_m2` as the dwelling-capacity proxy; no new data
  source). `append_residential_visit_candidates` appends one candidate row per
  residential building carrying `offers_visit=True` / `pot_visit=weight`; logs the
  before/after candidate-frame row count and warns if growth exceeds a
  `VISIT_CANDIDATE_WARN_FACTOR = 3.0`. `_build_locations_df` fails fast (`ValueError`,
  naming the flag) if the flag is ON without the leisure split, or if `pot_visit` is
  absent from the candidate frame -- no silent fallback to the generic leisure pot.
  The other three leisure groups are unaffected. `configure()` declares the
  `braunschweig.data.buildings` stage only when this flag is ON.
- **Boundary-clip transparency (`leisure_excursion`).** Because the 45-100 km
  excursion tail can exceed the region's candidate radius, `secondary_chainsolvers.execute()`
  computes, for every `leisure_excursion` leg, the per-anchor maximum reachable distance
  to any `pot_leisure`-offering candidate (buildings plus the external Gemeinde
  centroids used for long-distance secondary trips) and logs the share of excursion
  legs whose desired distance exceeds that ceiling (i.e. clip to the region edge) --
  always printed, including the 0/0 case, with a `WARNING:` prefix at or above 50%
  clipped. This is expected behaviour for a genuinely long-tail purpose, not a bug, but
  must stay visible per CLAUDE.md's no-silent-fallback rule.

**Configuration keys and code defaults**

| Key | Default | Effect |
|---|---|---|
| `secondary_distance_by_purpose` | `false` | Tier 1 purpose x mode distributions (popsim_mid) |
| `secondary_fixed_anchor_distances` | `true` | Apply the fixed-end rules above when purpose-resolved sampling is enabled |
| `secondary_distance_region_factors` | `true` | Scale draws to the home region type (ADR-0260); needs `secondary_distance_by_purpose` |
| `secondary_distance_region_factor_modes` | `[car, car_passenger, pt]` | Modes that are scaled |
| `secondary_distance_region_factor_min_legs` | `100` | Minimum MiD legs per purpose, mode and region type; smaller cells keep the pool |
| `secondary_distance_region_factor_warn_share` | `0.10` | Share of draws on the pool above which the stage warns; it raises when no draw is scaled |
| `secondary_distance_legacy_mode_factors` | `false` | Apply the inherited mode factors to purpose-resolved layers as before ADR-0260 |
| `secondary_distance_class_refinement` | `false` (code); `true` in `configs/base_bs.yml` | Cut the travel-time classes of subtype distance layers at the bounds of their purpose layer (ADR-0268); needs `secondary_distance_by_purpose` and raises without it |
| `secondary_chain_repair` | `redraw_then_longest_leg` | Repair bounded chains whose desired lengths cannot connect their fixed ends: `off`, `redraw` (comparison only), or the two-phase default (ADR-0263) |
| `secondary_chain_repair_max_draws` | `1000` | Redraws of the first phase per chain (at least 1) |
| `secondary_chain_repair_mixed_chains` | `motorised_legs` | Legs of a mixed chain (motorised and walk or bicycle legs) that the repair may change: `motorised_legs` or `all_legs`, the rule before ADR-0267 |
| `secondary_chain_repair_warn_share` | `0.05` | Share of clamped or left chains above which the stage warns, overall and per mode class of at least 100 chains |
| `secondary_shop_daily_split` | `false` | Tier 2 shop daily/non-daily split + placement |
| `secondary_shop_daily_share` | `null` | Pin the daily share; `null` = derive from MiD W_GEW |
| `secondary_leisure_subtype_split` | `false` | Tier 2 leisure split (distance only): the four W_ZWD leisure groups (plus the W_ZWECK-defined fifth when `leisure_unspecified_subtype` is on) |
| `secondary_other_subtype_split` | `false` | Tier 2 other/errand 4-group split (distance only) |
| `leisure_visit_building_potential` | `false` | Places `leisure_visit` legs on residential `pot_visit`; requires `secondary_leisure_subtype_split` |
| `secondary_distance_min_obs` | `30` | Minimum labelled legs per mode and travel-time band for estimating subtype probabilities |

**Chain repair (ADR-0263).** A bounded chain between two fixed ends needs desired leg lengths that can close it. When the first draw cannot, the stage redraws all legs of the chain on its own generator, up to `secondary_chain_repair_max_draws` times (phase one, as upstream eqasim). For a chain that stays infeasible, the longest leg is drawn once from the values of its own layer cell that make the chain feasible; a cell without such a value sets it to the nearest bound and the chain counts as clamped (phase two). Direct round trips and chains that are feasible at the first draw are not changed, and `off` reproduces the former result byte for byte. The five outcomes are logged and written to `secondary_locations_report.json`. Figures and the replay are in the [run manifest](../runs/secondary-chain-repair-2026-12-16.yml); legs that the repair makes feasible can still be longer than the plan-check limit for walking, which stays open (ADR-0263). In a mixed chain, walk and bicycle legs keep their first draw and only the motorised legs are repaired (`secondary_chain_repair_mixed_chains`, ADR-0267; [run manifest](../runs/secondary-chain-repair-mixed-chains-2026-12-17.yml)): phase one redraws the motorised legs, and phase two asks the motorised legs one after another by decreasing kept length, each once from its own cell, the first hit wins; with no hit it clamps the motorised leg with the longest donor travel time to the nearest bound. A walk or bicycle leg is never asked and never changed. The report counts the chains repaired on their motorised legs only (`chains_repaired_on_motorised_legs`), the mixed chains without a motorised leg (`mixed_chains_without_motorised_leg`) and the chains with a mode outside the known sets (`chains_with_unknown_mode`); the stage warns when either of the last two is above 0. Fast motorised legs of mixed chains remain an open limit (ADR-0267).

**Class refinement of subtype layers (ADR-0268, issue #818).** A subtype layer with few MiD legs has few, wide travel-time classes, so a leg with a donor travel time of a few minutes can draw its length from legs of a much longer class. With `secondary_distance_class_refinement` on, an own class that holds a bound of its purpose layer (`shop`, `leisure`, `other`) is cut at those bounds; each piece draws from the purpose layer's band of its end, scaled by one factor per own class, so the subtype's own legs keep the mean distance of an own class wherever no value of the class is bounded, and only the resolution in travel time, and with it the shape inside a class, changes. A refined value is bounded at the layers' distance limit `max_distance_m` (issue #442) by the rule of the sampler, `min(value x factor, max(value, max_distance_m))`; where the bound bites, the class mean falls slightly short, and the report block `class_refinement.distance_bound` counts the bounded values and weight and the shortfall per class (log line `class refinement bounded at ...`). A class that cannot be cut stays as it is and is counted with its reason (`class_refinement` in `distance_distributions_report.json`). Top-level purpose layers are not refined, and no draw is rejected after it is made (ADR-0207 is untouched). On the second replay of the archived 100 % run (bounded) the excess of legs above the survey's 99 % speed fell by 23 % for bicycle and 16 % for the motorised modes; the gain criterion fixed beforehand (50 %) and three guards were missed, and the owner switched the key on with the bound on 18 December 2026 as an explicit exception ([run manifest](../runs/secondary-distance-class-refinement-2026-12-18.yml)). The code default stays `false` because the key raises without the purpose layers.

**Count of legs that do not fit their travel time (ADR-0268).** Always on, no switch. The layer builder stores the weighted 95 % and 99 % implied speed of the MiD legs per mode and travel-time band (bands at 5, 15, 30 and 60 minutes; cells of at least 500 rated legs); after every plan build the secondary location stage counts the legs whose desired length implies a speed above the 99 % reference, next to the 1 % expected, per mode and band and per distance-layer label. It is logged (`speed fit <mode>:`) and written to the block `speed_fit` of `secondary_locations_report.json`; it changes no draw. Legs without a travel time or in a cell without a reference are counted separately. The count covers the legs of the bounded chains; legs of unbounded chains (no origin or no destination) get their lengths in the fallback placer and are outside it, and the block `speed_fit` states their number of chains and legs (`unbounded_chains_left_out`, summed over the placement passes) and the log prints it.

The composed base `configs/base_bs.yml` enables all six flags for the
1%, 25% and 100% scale overlays. The fixed-end rule takes effect only when
`secondary_distance_by_purpose` is enabled.

**Validation.** `scripts/validate_secondary_distances.py` compares realised
secondary trip band shares (detour-adjusted via `metrics.apply_detour`) to MiD W12
(Einkauf / Freizeit / Erledigung) using `braunschweig.calibration.targets.load_w12_band_shares`.
Outputs land under `eqasim-data/data/braunschweig/calibration/secondary/`. The
W12 EMD before Tier 1 (OFF baseline: shop 0.053, leisure 0.064, other 0.018) is
the honest before-state; the after-state requires a full 25% ON synpp run (the
`cache_bs_25pct_allfeat` re-run is the next step and has not been completed at the
time of this commit). The Tier 2 placement check (daily trips at
`retail_daily` buildings vs non-daily at `retail_non_daily`, plus mean distances)
is a **structural realism** check only: MiD W12 is a distance distribution, not a
placement target, so Tier 2 has **no committed W12 target** — do not interpret a
convergence of placement ratios as a validated fit (see CLAUDE.md
"convergence != validation").

For the leisure/other subtype split, `braunschweig/calibration/secondary_measurement.py`
adds `per_group_distance_summary` (per-group leg count + weighted mean distance) and
`placement_share_at_positive_potential` (share of legs placed at a positive-potential
candidate, e.g. `leisure_visit` at `pot_visit`), wired into
`scripts/validate_secondary_distances.py::build_subtype_report()`. `SUBTYPE_DONOR_MEAN_KM_RANGE`
holds the measured donor mean/range values from the taxonomy table above, explicitly
labelled in the code as "NOT a validated external target — in-sample sanity check only"
per CLAUDE.md's "no invented reference values" rule. **Known gap:** the internal
per-leg subtype label (`leisure_local`/.../`other_escort`) is discarded (mapped back to
the aggregate eqasim purpose `leisure`/`other`) before `secondary_chainsolvers` returns
`df_locations`; the cached `activities`/`locations` synpp stages therefore carry no
subtype column today, so `build_subtype_report()` logs an explicit "not available in
this cache" line rather than fabricating a number. Persisting the subtype label onto
the cached output is a follow-up (tracked qualitatively here, not yet filed as a
separate issue).

**Verification status (2026-07-09).**

- OFF path (all three new flags `False`, code default): byte-identical to
  pre-feature output, confirmed by dedicated golden tests at every touched layer
  (`purpose_subtype`, `distance_distributions`, `secondary_chainsolvers`) plus the
  full existing regression suite.
- Unit-tested: generic multinomial estimation + weighted min_obs fallback,
  deterministic imputation, code-coverage guard (raises on an unmapped labelled
  code), distance-layer wiring, `pot_visit` candidate appending + fail-fast guards,
  and the boundary-clip/placement-share/per-group-mean helpers — all against
  synthetic frames (project convention: no real MiD/ALKIS data in unit tests).
- **Server 1% smoke flag-ON: OPEN, deferred.** The plan's Step 2 (an isolated-worktree
  1% e2e run on `felix` verifying the new log lines — labelled shares, per-cell
  fallback rates, boundary-clip share — the W12 aggregate EMD not regressing vs the
  OFF baselines shop 0.053 / leisure 0.064 / other 0.018, and per-group realised
  means plausible vs the taxonomy table) has **not** been run: the server is
  currently occupied by the user's production run. This is an explicit follow-up
  before relying on this feature in a larger run, not a silent gap — the config
  flags are enabled in the run configs ahead of that smoke per project convention
  ("new features default ON in run configs"), so the smoke is the next required
  step, not a blocker to committing this wiring.
- Per-group realised means and the `leisure_visit` placement share are **not yet
  observable** on any cache (see "Known gap" above) — the server smoke can only
  confirm the boundary-clip and fallback/labelled-share log lines until that gap is
  closed.

**Assumptions and limits.**

- `DETOUR_FACTOR = 1.3` (constant, **ASSUMPTION**): the model output is euclidean
  distance, the MiD W12 reference is routed. Short trips empirically have higher
  circuity; a distance-dependent `f(d)` is Tier 3-C backlog (see below).
- The CATI/CAWI-only detail (60% coverage) is sufficient for estimation; the
  unlabelled 40% are imputed from the conditional model on observed covariates —
  this is statistical imputation, not an invented per-leg label.
- popsim_mid only; the default ENTD distance stage is untouched.

**Tier 3 — backlog (not built; separate specs if warranted).**

- *(A) Residual scorer tuning.* Tier 1+2 fix the desired distance; the combined
  scorer's `pot_weight` pull toward large buildings may add a residual. Tune
  `secondary_scorer_dist_dev_weight` / `secondary_scorer_pot_weight` only after the 25%
  ON run confirms a residual attributable to the scorer.
- *(C) Distance-dependent detour `f(d)`.* Circuity decays with distance (Ballou
  et al.; Giacomin & Levinson 2015, *Road network circuity in metropolitan areas*).
  Derive `f(d)` empirically from the ZGB MATSim network; this is cross-cutting
  (commute, education, secondary all use `DETOUR_FACTOR`) and belongs in its own
  spec with re-validation of all three.

Tests: `tests/test_distance_distributions_by_purpose.py`,
`tests/test_sample_leg_distance_purpose.py`,
`tests/test_shop_subtype.py`,
`tests/test_calibration_targets.py` (W12 additions),
`tests/test_secondary_chainsolvers.py` (Tier 2 + carla smoke).

**Leisure/other subtype split tests (#127):** `tests/test_purpose_subtype.py` (generic
estimator + imputation + code-coverage guard, both taxonomies), 
`tests/test_distance_distributions_subtypes.py` (leisure/other distance-layer steps,
OFF-path key-set identity), `tests/test_secondary_chainsolvers_subtypes.py`
(imputation deciders, leg rewrite, `pot_visit` candidate appending + placement, carla
smoke for `leisure_excursion`/`other_escort`), `tests/test_secondary_subtype_validation.py`
(per-group distance summary, placement share, boundary-clip share, `build_subtype_report`
honest-skip vs real-computation branches).

### External secondary candidates (long-distance trips)

`secondary_external_candidates` (default true; on only where `cordon_enabled` is true)
appends German Gemeinde centroids OUTSIDE ZGB (vg250, population-weighted,
`braunschweig.data.external_secondary_points`, `commune_id = "EXT<gem_ags8>"`) to
the secondary candidate set, so carla matches MiD long desired distances (~6% of
leisure / ~3% of other exceed the ~50 km area, measured on the 1% all-features
cache) to a far external centroid instead of truncating to the area edge. MATSim
routability is handled by eqasim's `RunScenarioCutter` (cordon_enabled), which
converts the boundary-crossing secondary trip into a fixed "outside" activity —
the same mechanism used for work out-commuters (`braunschweig.data.external_workplaces`).
A warning is logged if the flag is on without cordon. Direction is a distance-only
proxy (no secondary OD data; ASSUMPTION, as in external_workplaces); the realised
MATSim network distance ends at the cordon while the synthesis distance is the full
value. OFF path byte-identical.

Tests: `tests/test_external_secondary_points.py`, `tests/test_secondary_chainsolvers.py`,
`tests/test_secondary_external_wiring.py`.
