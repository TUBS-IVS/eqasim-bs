# ADR-0230 · 2026-12-10 · Secondary destinations are scored per activity, with a size term and their own distance sensitivity

- **Status:** active (mechanism and default transform, no fitted weights)
- **Who decided what:** the mechanism was designed in the umbrella issue #748 and implemented by the session that
  wrote this ADR (Claude, Task 8 of the plan for #748). The owner has not yet decided any weight value; those come from
  the calibration task of the same plan and are linked from the feature record once recorded. To reverse it, drop the
  config key `secondary_scorer_weights_by_potential` (default `null`, no map) and the chainsolvers pin to the commit before it.

## Context

- The secondary-location stage scores every candidate building with one global pair of weights (potential weight and
  distance-deviation weight, config keys `secondary_scorer_pot_weight`, `secondary_scorer_dist_dev_weight`) for shopping,
  leisure, visits, errands and escort alike. The potentials of the purposes are built differently per purpose
  (ADR-0048 gave the `other` potential its own cap and shares, and added the `attr_transform` lever to the scorer), so
  nothing says one pair fits them all; none of the pairs per purpose has been measured yet.
- chainsolvers now accepts weights per activity type (`Scorer(activity_weights=...)`): both keys per type, no other keys,
  no negative values; only the CARLA family (the production solver `carla_sample` included) supports them, the
  dynamic-programming solvers refuse a non-empty map. The upstream change is pinned at chainsolvers commit `f330192`,
  whose `setup` also rejects a weight for a type that is not a location type and a non-string key.
- The distance weight belongs to a leg, independent of the order in which CARLA places a chain (chainsolvers
  README "Scoring"): a leg is charged with the weight of its destination activity when the solver places that
  activity, with the weight of its origin activity when it ends at the fixed end of the chain (for example the
  way home), and with the global weight between two fixed locations. The size term of a placed activity uses that
  activity's own weight. A purpose's distance weight therefore prices the legs that lead to that purpose (and the
  last leg away from it), which is the quantity the calibration of D12 sets against SrV.

## Decision

- **D1.** A new config key `secondary_scorer_weights_by_potential` maps a potential column to its own
  `{pot_weight, dist_dev_weight}`. The accepted columns are the seven potential columns that
  `candidate_columns._ACTIVITY_POTENTIAL_COLUMN` assigns to the activity types and, since D10, the own columns of the
  SrV placement categories (`SCORER_WEIGHT_POTENTIAL_COLUMNS`); the key's meaning, units and default are in the comment at its place in `configs/base_bs.yml`.
- **D2.** `_build_scorer_spec` expands each column to every internal activity type scored on it
  (`candidates.potential_column_by_activity`, the mapping `_build_locations_df` places with), and only to the types the
  candidates offer under the current flags (`candidates.placement_activity_types`, D11). An unknown column or a
  malformed pair raises; a known column with no offered type is logged and adds nothing. The resolved weights are
  logged once at stage start.
- **D3.** `build_scorer` forwards the expanded map as `activity_weights`; an empty map is not forwarded, so the default
  scorer and its output are unchanged. The default is `null` (no map), never `{}`: synpp's config flattening drops an
  empty map from the stage's required config and the stage then stops at execute
  (`tests/test_secondary_stage_options_survive_flatten.py`). No existing value is changed by this ADR.
- **D4.** `secondary_scorer_attr_transform` accepts `linear`, `log1p`, `log`; anything else raises instead of reaching
  the workers.
- **D5.** The config key is a declared stage option, so it is part of the stage's cache hash; the chainsolvers commit is
  pinned in `environment.yml` and the lock files.

## Why per potential, with a log size term

With `attr_transform` `log`, the score of a candidate is `pot_weight * log(potential) - dist_dev_weight * deviation`.
Scaling a potential by a constant adds one constant to every candidate of that activity type, so the unit of the
potential cancels inside its own choice set. What remains per purpose is one number for the size elasticity and one for
the distance sensitivity, which is what a purpose-specific calibration can fit. Weights per potential column rather than
per activity type keep the number of parameters equal to the number of units: the subtypes of one purpose share one
column.

## Rejected options

- **One global pair, rescale each potential before scoring**: the unit of each potential would sit in a constant
  outside the scorer, where the calibration cannot reach it.
- **Weights per activity type in the config**: more parameters than units; the subtypes of one purpose would be fitted
  separately without a reason.
- **Support in the dynamic-programming solvers**: upstream refuses it; production uses CARLA.

## Consequences

- With no map (the default) the stage's output is unchanged. The stage recomputes once all the same: its source changes,
  and its `validate()` token now carries the installed chainsolvers version and VCS commit (`_chainsolvers_identity`,
  from the install record `direct_url.json`; the version alone, logged, where there is none), so this and every later
  pin move recompute it. synpp does not hash an installed package by itself.
  Nothing is validated by this change: values, a run and a comparison with a committed reference are the later task.
- Merge precondition: the pinned chainsolvers commit `f330192` must be pushed to `TUBS-IVS/chainsolvers` before this
  branch merges; until then CI cannot install the pin. The lock files carry the commit and are consistent
  (`tests/test_environment_lock_consistency.py`).
- Units change with D6 to D9 (issue #748): `pot_visit` of the residential visit and residential escort candidates
  goes from footprint m^2 to dwellings, and `pot_escort_edu` from OSM area x floors (m^2) to persons (places,
  pupils, students); both are much smaller numbers than before. Under the original production scorer (`linear`, one
  global pair of weights) the distance term therefore weighs far more for private visits, residential escorts
  and education escorts than before, until the weights per potential of D1 are calibrated (issue #78).

## The visit potential is the dwelling count (issue #748, added by Task 6c)

- **D6.** `pot_visit`, the potential of the residential visit and residential escort candidates, is the building's
  number of dwellings at full census scale, not its footprint area. The new stage
  `braunschweig.synthesis.locations.dwelling_slots` counts them with the home placement's own building typing and slot
  building, over every cell and without the thinning to the sample. A building without a dwelling is no candidate; no
  building class is excluded. The config key `secondary_visit_weight` switches back to the footprint area (its meaning
  at its place in `configs/base_bs.yml`); the counting rule, and where it differs from the home placement, is in the
  module docstring of `dwelling_slots.py`.
- **Why.** A private visit and a residential escort go to people's homes. By footprint area the large single-storey
  retail boxes with a few flats above (issue #748: Berliner Straße 53, Dieselstraße 13) were among the strongest
  visit destinations of their area. The `log` transform of D4 cancels a constant rescaling of a potential, but area
  and dwellings are not proportional, so the unit changes the choice.
- **D7. Cells without a census row get no dwellings, not an area estimate.** The prepared grid lists the populated
  cells and the population is drawn in them, so the home placement never seats a household of its own in a cell
  without a row; its buildings get dwellings only from a populated neighbouring cell their footprint reaches into,
  as in the home placement. The area estimate (footprint area times the regional dwellings per footprint m^2) is
  kept for a populated cell whose census row gives no whole dwelling (the slot apportionment rounds its total to
  0), where the home placement takes the slot total from the households instead of the census. Its share of the
  dwellings is logged and warns above
  `VISIT_DWELLING_AREA_FALLBACK_WARN_SHARE` (`secondary_chainsolvers/candidate_columns.py`).

Rejected for D6 and D7:

- **Excluding buildings by the class the potentials delivery gives them**: a shop with flats above is real; the
  dwelling count already gives a retail box with three flats the weight of three flats.
- **The home placement's own slots**: it builds them only for the cells of sampled households and keeps only the
  thinned subset, so the weight would change with the sampling rate.
- **The area estimate for every building cell without a census row** (the first reading of the plan): it gives
  exactly the retail boxes in non-residential cells a large weight again.
- **Zero instead of the area estimate in a populated cell without a dwelling count**: it follows the households the
  home placement seats there more closely, but the data record `zensus2022_grid_cells` states that the household
  counts of populated cells can be suppressed and read as 0; whether the dwelling counts share this is not recorded,
  so a zero there is not necessarily an observed zero. The switch between the two is one condition in
  `dwelling_slots_by_building` if a run shows otherwise.

Consequences of D6 and D7: the stages `dwelling_slots` (new), `secondary_candidates` and the secondary-location stage
recompute; the residential candidate set shrinks by the buildings without a dwelling. Nothing is validated by this:
a run and a comparison of the realised visit destinations with a committed reference are the later calibration task.

## The education escort goes to the primary facilities (issue #748, added by Task 6d)

- **D8.** An education escort that the escort draw places (not the one anchored at a child of the household,
  `escort_household_link`, which is unchanged) chooses among the facilities the primary education placement
  uses: Kitas of `braunschweig.data.schools.kita_facilities`, schools of `braunschweig.data.schools.facilities`
  and the university sites of `braunschweig.data.schools.university_facilities`. Their `pot_escort_edu`
  is what they hold: places, pupils, students. A facility outside every municipality of
  `data.spatial.municipalities`, the region the in-area candidates cover (on the university stage's flows path
  these are the surrounding institutions), is no candidate; every candidate carries the municipality it lies in
  as its `commune_id`, by the point-in-municipality join the landuse candidates use, because the share of legs
  that leave the home municipality is read from it. A facility without capacity is no candidate; facilities
  at one point (the levels of one school, two university sites sharing a building) are one candidate with
  their capacities summed. The stage log counts each of these. The stage reads the facility stages only of the
  education types the escort draw can ask for and raises when one of them has no candidate. The config key
  `secondary_escort_education_source` (meaning at its place in `configs/base_bs.yml`) switches back to the
  OSM features weighted by area x floors.
- **D9.** Schools: SrV separates an escort to a Grundschule from one to another school; the split is the
  committed table of the data record `srv2023_escort_school_level_shares`, which also states its assumption on
  vocational schools. A school's weight is its pupils x the share of its group x the pupils of all schools /
  the pupils of its group: inside a group the pupils decide, each group gets its SrV share of the school
  escorts, and the weights sum to the pupils (a pupil-equivalent scale). The plan wrote capacity x share /
  group pupils; the factor of all pupils is one constant for every school candidate, so it cancels under the
  `log` transform of D4, and it keeps the three types of `pot_escort_edu` in persons under the original production
  transform `linear`, where the plan's form would make every school weight a fraction of one and leave the
  school escort almost to distance alone.
- **Why.** By OSM area x floors with default floors, a nursery mapped as its grounds weighs many times one
  mapped as a building, whatever the children it holds (issue #748; the Codex review asked to align the
  primary and the escort facility identities and weights). The primary placement already gives every facility
  its places, pupils or students.

Rejected for D8 and D9:

- **Pupils without the SrV split**: the primary schools hold fewer pupils than the other schools together,
  while most SrV escorts to a school go to a Grundschule; the plain pupil count would send most school
  escorts to the other schools.
- **The surrounding universities as candidates**: they are one point per institution outside the region (as
  far as Magdeburg and Lueneburg, `student_destination_points.csv`), and their capacity counts the region's
  students who study there, not what draws an escort; the OSM candidates before #748 lay in the region too.
- **One candidate per school level**: two candidates at one point split one school's weight, and the
  combined score ranks each part below a single candidate of the same total.

Consequences of D8 and D9: `secondary_candidates` and the secondary-location stage recompute; the three
facility stages, which the primary placement computes anyway, become inputs of the candidate stage; the
escort candidate ids change from `sec_edu_<n>` of the OSM features to `sec_edu_<facility id>`. Nothing is
validated by this: a run and a comparison of the realised escort destinations with a committed reference
are the later calibration task.

## Weights for the SrV categories, and the calibration (issue #748, added by Task 9)

- **D10.** With `secondary_srv_location_types` on (production), leisure and errand legs are placed as SrV categories,
  each on its own column (`pot_leisure_culture`, `pot_errand_service`, ...); only the drawn `leisure_misc` and
  `other_misc` stay on `pot_leisure` and `pot_other`. A weight on `pot_leisure` alone would therefore leave most leisure
  legs on the global pair, so the map also accepts the category columns.
- **D11.** Only the activity types the candidates offer get an entry. Before, D2 also expanded to types the flags name
  but `_build_locations_df` does not emit (the MiD subtypes while the SrV categories place, the aggregate `leisure` under
  the leisure split), and chainsolvers' `setup` rejects a weight for a type no candidate offers: any non-empty map would
  have stopped the production stage. The calibration's smoke test found it. A type the flags allow but no candidate of
  the run's candidate set offers (a small region without a university, for example) is dropped as well, with a warning
  naming it (`restrict_activity_weights_to_candidates`); it has no location the solver could score.
- **D12.** `scripts/calibrate_secondary_scorer.py` sets the values (owner decisions 1 and 2 of the plan of #748): a log
  size term with `pot_weight` 1.0 for every purpose, and one distance weight per group, the group's potential columns
  together (the SrV category columns with their purpose), chosen against the SrV 2023 share of trips that leave the home
  municipality inside a bound on how far size may move legs (an ASSUMPTION the owner may change). The groups, the
  measures, the selection and the acceptance rule are in the docstring of `braunschweig.calibration.secondary`; the
  tool's differences to a stage run in the tool's docstring. Escort to a shop stays on the summed retail potential
  `pot_shop`, which no group calibrates (no SrV group of its own). ASSUMPTION (review ruling): the output gives
  `pot_shop` the selected pair of the non-daily shop group; the global pair would place these legs by distance
  alone under the log size term. The tool's report names it.

Consequences of D10 and D11: the stage's output with no map (the default) is unchanged; the stage source changes, so it
recomputes once. Nothing is validated by the tool itself: its run, the values and the comparison are Part 4 of #748.

## Default transform (owner decision, 2026-12-15)

- **D13.** Use `secondary_scorer_attr_transform: log` for all secondary purposes, including
  when the option is omitted. The pinned scorer computes `ln(max(P, 1e-9))`. The global
  potential and per-metre distance weights both remain 1.0, with no overrides by potential.
  At equal distance error, doubling a positive potential doubles the relative MNL choice
  weight above the floor, independently of the unit of the potential. Set `linear` explicitly
  to reproduce the previous raw-potential score. The declared option invalidates cached placements.
- This is a choice of scale. The #748 calibration rehearsal still failed the W12
  non-degradation criterion for errands. Its selected weight map is not adopted. The
  [paired replay](../runs/secondary-shopping-returns-2026-12-15.yml) measures the effects of
  the transform and the separate distance draws on daily shopping only. D13 changes scoring.
  [ADR-0026](ADR-0026-purpose-resolved-secondary-distances-tier-1-tier-2-daily-non.md#fixed-endpoints-2026-12-16)
  separately changes how the solver obtains the final distance target. To reproduce both
  defaults from the archived run, use `secondary_scorer_attr_transform: linear` and
  `secondary_fixed_anchor_distances: false`.
