# ADR-0228 · 2026-12-10 · Secondary destinations are scored per activity, with a size term and their own distance sensitivity

- **Status:** active (mechanism only; the weight values are not decided here)
- **Who decided what:** the mechanism was designed in the umbrella issue #748 and implemented by the session that
  wrote this ADR (Claude, Task 8 of the plan for #748). The owner has not yet decided any weight value; those come from
  the calibration task of the same plan and are linked from the feature record once recorded. To reverse it, drop the
  config key `secondary_scorer_weights_by_potential` (default `{}`) and the chainsolvers pin to the commit before it.

## Context

- The secondary-location stage scores every candidate building with one global pair of weights (potential weight and
  distance-deviation weight, config keys `secondary_scorer_pot_weight`, `secondary_scorer_dist_dev_weight`) for shopping,
  leisure, visits, errands and escort alike. The potentials of the purposes are built differently per purpose
  (ADR-0048 gave the `other` potential its own cap and shares, and added the `attr_transform` lever to the scorer), so
  nothing says one pair fits them all; none of the pairs per purpose has been measured yet.
- chainsolvers now accepts weights per activity type (`Scorer(activity_weights=...)`): both keys per type, no other keys,
  no negative values; only the CARLA family (the production solver `carla_sample` included) supports them, the
  dynamic-programming solvers refuse a non-empty map. The upstream change is chainsolvers commit `fb958bd`.

## Decision

- **D1.** A new config key `secondary_scorer_weights_by_potential` maps a potential column to its own
  `{pot_weight, dist_dev_weight}`. The accepted columns are the seven potential columns that
  `candidate_columns._ACTIVITY_POTENTIAL_COLUMN` assigns to the activity types; the key's meaning, units and default are in the comment at its place in `configs/base_bs.yml`.
- **D2.** `_build_scorer_spec` expands each column to every internal activity type scored on it (`leisure_visit` moves
  to `pot_visit` when `leisure_visit_building_potential` is on, exactly as in `_build_locations_df`), and only to types
  the current flags can produce. An unknown column or a malformed pair raises; a known column with no active type is
  logged and adds nothing. The resolved weights are logged once at stage start.
- **D3.** `build_scorer` forwards the expanded map as `activity_weights`; an empty map is not forwarded, so the default
  scorer and its output are unchanged. The default is `{}`; no existing value is changed by this ADR.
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

- With the default `{}` the stage's output is unchanged, but the chainsolvers pin moves, so the stage's source changes, so it recomputes once.
  Nothing is validated by this change: values, a run and a comparison with a committed reference are the later task.
- The commit `fb958bd` was on a local branch of the chainsolvers clone only when this ADR was written; the pin is usable only
  once it is pushed to `TUBS-IVS/chainsolvers`.
- The lock files carry the new commit, but their `content_hash` is the old one until `conda-lock` is re-run.
