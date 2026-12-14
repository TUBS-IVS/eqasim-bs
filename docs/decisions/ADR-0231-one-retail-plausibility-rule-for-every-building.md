# ADR-0231 · 2026-12-10 · One retail plausibility rule for every retail building

- **Status:** active (merged in PR #757; production reads the release built with it since the switch of issue #748, see "Production
  switch"). A rule of the offline correction build `scripts/prepare_building_potentials_2025.py`, not a model stage:
  model results change only when `building_potentials_path` points at a release built with it.
- **Numbering:** ADR-0231 was reserved for issue #748 on 2026-12-10; ADR-0223 to ADR-0230 are taken on other branches.
- **Issue:** #748. Replaces the rule rows of the r05 regional retail review, which the cumulative evidence set no longer
  carries (`docs/codebase/notes/building-potential-corrections.md`, "Cumulative evidence set").
- **Numbers:** none are copied here. Parameter values and their sources:
  `eqasim-data/data/braunschweig/buildings/corrections_2025/retail_rule_parameters.json` (each with a `source_id` of
  `sources.csv` in the same folder; values no source states are labelled ASSUMPTION there). Buildings, changed
  buildings and retail m2 before and after per case: key `retail_rule` of each build's `release.json`; one row per
  retail building in its `retail_rule_review.csv`.

## Context

The supplier delivery (`08_redistribution.gpkg`) allocates daily and non-daily retail sales area (m2) to buildings.
Some values cannot be right: a building carries more sales area than the area its uses occupy, or a kiosk, bakery
counter or fuel-station shop carries the sales area of a supermarket. The r05 regional review judged every building
with a script kept only locally (`regional.py`) and wrote its results as one decision row per building and field.
Those rows were frozen to one inventory, depended on a guard that read map-presence rows which are no longer part of
the evidence, and could not be reviewed without the local folder. The cumulative evidence set therefore dropped them,
keeping only the site-specific r05 estimates, and left the rule to code.

## Decision

`braunschweig.data.retail_plausibility.derive_retail_rule_decisions` judges every retail building once, in a fixed
case order; the first case that applies wins. The cases, their order and the formulas are in the module docstring of
`braunschweig/data/retail_plausibility.py` (the owner of the rule's wording). In short:

1. **Evidence first.** A building with an accepted evidence decision on a retail field that is valid on the release's
   `--as-of` date is left to the evidence, both fields (`protected`, or `protected_partial` when the other field holds
   sales area without such evidence). Validity follows the decision statuses of the build
   (`building_potential_corrections.decision_statuses`); an accepted decision outside its validity interval protects
   nothing, so the rule judges that building on that date. A removal of a component the building received from
   another zone (a pure ring removal, decision id prefix `ring-removal-`) is not evidence about the building and
   protects nothing (see "Ring removals").
2. **Open, not guessed.** Vacant or former uses, outdoor sales (garden centres, car dealers, building materials,
   DIY) and a large grocery format on a small floor area keep the delivered value with a reason; so does a building
   without an occupied area. The indoor area bounds nothing for outdoor sales, and a large format on a small
   footprint points to a wrong site extent rather than to a wrong value.
3. **Small formats get their format value.** A kiosk, bakery counter or fuel-station shop with daily retail gets the
   format value, at most a share of its occupied area, raised or lowered. "With daily retail" means the delivered daily
   value before any ring removal: the format value estimates the shop's own area, so a kiosk whose whole delivered
   daily value was received from another zone still gets it, and no daily retail is created where the delivery had none.
4. **Replace only what is physically impossible.** Where daily plus non-daily retail exceeds the occupied area (the
   building's `occupied_m2`, at most its floor area), the total becomes the estimate basis times the typical sales
   fraction of the building's size class, never more than before; both fields scale by one factor, so the
   daily/non-daily ratio stays. The estimate basis is primarily the area of the building's retail points of interest
   when they carry its two delivered retail values, and as fallback the occupied area; the review marks which one was
   used (`basis_kind`). Every other value is carried.
5. **The building envelope blocks increases.** A format value that would raise the retail total above the floor area
   is withdrawn and the building stays open. A change that lowers the total is kept even when the building stays
   above its floor area, because withdrawing it would keep the larger, less plausible value.

**Ring removals.** The supplier's distribution moved sales area of some zones into the buildings of touching zones;
owner decision 5 (2026-12-10) takes that component off again with one pure ring removal per building and field
(`docs/codebase/notes/building-potential-corrections.md`, "Components received from another zone").
`retail_plausibility.compose_retail_rule` checks the marker, applies the removals first and lets the rule judge every
building on the values after the removal, so the review reports the building's real case. Where the rule decides a
building and field that carries a removal, the rule's value supersedes the removal: the build drops the removal,
counts and logs it, and lists it in `retail_rule_review.csv` (reason `superseded by the retail rule`); removals on
fields the rule does not decide stay. Any other decision active on the build date on a field the rule decides makes
the build fail.

The rule edits no value itself. It emits ordinary decisions (`retail-rule-<building>-<field>`, method `estimated`,
disposition `accepted`, valid on the release's `--as-of` date, the parameters' source ids), which `build_release` appends to the
evidence before `apply_site_decisions`, so `decisions.csv` and `building_purpose_review.csv` show them as reviewed
replacements. The build is switched on by the manifest entry `retail_rule` (formats table and parameter file; on in
the committed `manifest.portable.json`); without it the build is unchanged. The build fails if a rule decision is not
applied, a judged building ends with other values than the rule set (`_check_retail_rule`), or a protected building and field ends without an applied evidence decision (`_check_protected_applied`; protection requires the evidence to apply, so a decision that stays `unresolved` cannot shield a delivered value from the rule). It logs one line with
the count and rate per case, one with the ring removals applied and superseded, and one with the primary and fallback
estimate basis of the replaced buildings, both as a share of all replaced buildings and as the primary-method rate
among the replaced buildings that have retail points of interest; that rate below the reporting bound
`estimate_basis_min_primary_share` of the parameter file (an ASSUMPTION) is logged as a warning, the sign of a broken
join. It writes
`retail_rule_review.csv`, `retail_rule_large_changes.csv` (buildings that lose more than `LARGE_CHANGE_M2`, for a
manual look; the rule still applies) and the `retail_rule` summary in `release.json` (its `retail_after_rule_m2`
is the area after the rule but before the evidence values are applied). The small formats, size classes and flags come from the committed retail format table
`retail_formats.csv` (`scripts/build_retail_format_table.py`).

## Differences to the r05 review

- **Trigger:** the occupied area, not the whole building's floor area. A value that fits the floor area but not the
  area the building's uses occupy (for example a shop floor beneath dwellings) is replaced.
- **No named shop needed:** r05 replaced a building only when its description named a shop or when its retail points
  of interest carried its values; otherwise it left it open. Here such a building goes through the same cases and is
  only marked `unnamed_retail_use` in the review (the tattoo studios at `DENIAL0100003w2z` and the service buildings
  next to Ahlumer Strasse 94 in Wolfenbuettel were open in r05 and are replaced now).
- **Every small format gets its format value**, also one below it; r05 only lowered a value and only when it exceeded
  the floor area or a multiple of the format value.
- **No open-review guard:** r05 left a building open while an unresolved review row touched it; those rows were
  almost all map-presence rows, which the evidence set dropped. A review-disposition decision does not protect a field; if the rule
  decides a field that carries one, the build fails (see "What stays open").
- **Small grocery check:** the check reads the format table's `large_grocery_format` flag, which also covers drugstores,
  department stores and shopping centres; r05 additionally required "supermarket" or "discount" in the description.
  A few department stores and shopping centres on small footprints are therefore reported as open small groceries
  instead of carried; no value differs.
- **Whole-word flag patterns:** the vacancy, nursery and named-shop conditions of the format table match whole words
  and a nursery counts as outdoor sales only when the description names no childcare. r05 matched substrings, so
  "former " flagged every transformer station as vacant, "nursery" exempted day nurseries as outdoor sales and "shop"
  named every workshop a shop. Against the r05 patterns 16 buildings lose the vacancy flag, 8 the outdoor-sales flag
  and 1,854 the named-retail flag (`unnamed_retail_use` in the review only); no format or size class changes.
- **Envelope guard only against increases:** r05 withdrew a format estimate whenever the building's total stayed
  above its floor area, also when the estimate lowered it; here only a raise is withdrawn (decision 5). The first
  wording of this rule in the work plan withdrew every such change; it was narrowed in review.
- **No rounding:** r05 rounded replaced values to 0.01 m2; the rule keeps the scaled values.
- **No occupied area:** such a building stays open in every case; r05's format formula would have set it to zero.
  The delivery has no retail building without an occupied area, so no value differs.
- **Ring removals first:** r05 judged the delivered values. Here the rule judges the values after the components
  received from another zone are removed. Two Broitzem recipients that r05 replaced by its area estimate
  (`DENIAL0100003v1d`, `DENIAL010000d2LM`) exceed their occupied area only through the received component and are
  carried after its removal; owner decision 5 takes precedence over the r05 estimate there. Ring removals on a field the rule
  does not decide stay applied (owner decision 5), so such a field is r05's value minus the removed component.

On the r05 inventory the rule reproduces every value r05 set with its format and area rules within 0.01 m2, except
where a ring removal changes the judged value (`tests/test_year_end_2025_release.py::test_rule_reproduces_the_r05_rule_values`).

## Rejected options

- **A typical sales share as a cap for every building.** A typical share is an estimate, not a bound: applied to every
  building it would also cut centres whose values fit their occupied areas, such as the City-Galerie Wolfsburg and the
  Schloss-Arkaden in Braunschweig (their owner and their operator publish the centres' figures: sources `evidence-15`
  and `evidence-16`). The rule carries both (`test_confirmed_centres_keep_their_values`). Seen in a review probe of
  the rule before this branch; that probe's figures are not evidence here.
- **Keeping the r05 rule rows as committed decisions.** They describe one inventory and need the local script to be
  reviewed or repeated; a rule in code with committed parameters is reviewable, applies to every delivery and is
  tested.
- **Keeping r05's floor-area trigger and named-shop condition.** Both leave physically impossible values in place
  (see "Differences to the r05 review").

## What stays open

- The open cases keep delivered values that may be wrong; they are reported per build, not bounded. Outdoor sales in
  particular need site evidence: part of their sales area lies outside the building footprints the rule compares
  with.
- Format values and sales fractions are typical values from the cited sources or ASSUMPTIONS; no site measurement
  exists for the replaced buildings. The large-change table lists the buildings where this matters most.
- The five sales fractions (shopping centre, department store, grocery, furniture, other) are an open ASSUMPTION the owner
  may confirm: they are the values of the r05 review, stated there as ZIA/HypZert VK/NUF x NUF/BGF ratios, but the table
  (source `zia-retail`) could not be retrieved on 2026-12-10 (HTTP 404), so neither the two table values per class nor
  their product is confirmed. Applying a floor-area share to the occupied or retail-POI area is also an ASSUMPTION.
- A field with only a review-disposition decision is not protected; when the rule decides such a field, the build
  fails until the review is accepted or rejected.
- An accepted decision whose effective day within its month is unknown still protects on dates inside that month,
  as the build leaves its status unresolved there; the rule does not judge such a field until the day is known.
- The model reads the result only through a release built with the rule (`building_potentials_path`); production does
  since the switch below.

## Production switch

On 2026-12-11 the owner decided in chat to make release 2025c the production default (issue #748).
Reason: 2025c corrects implausible retail and site values of 2025b (dated site corrections, the uniform
retail plausibility rule of this ADR, removal of the zone components the supplier moved between zones) and keeps the
municipal work totals (per-building work weights change only at the reviewed pinned sites, see the data record `building_potentials_2025c`); the destination-scoring change of #748 part 3 and the calibration of part 4 run on it.
`configs/base_bs.yml` and the local fixture config read
`braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg`; the stage and CLI defaults and the input
check F5 of `scripts/verify_braunschweig_inputs.py` follow. The shift place weights were refitted on the 2025c building
file with the same method (record `shift_place_weights`); the model stages that read the building file or the weights
compute again. Release 2025b stays as the previous release (setting `building_potentials_path` back to it also needs its
fit of the shift place weights, kept in git history). No new ADR: ADR-0216 handled the switch to 2025b inside its own
record the same way, and the switch fact itself is owned by the data record `building_potentials_2025c`.
