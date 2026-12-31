# ADR-0309 · 2026-12-31 · Three controls use the definitions of the seed: surroundings, vocational degree, lone parents

- **Status:** accepted (2026-12-31). The owner approved the plan on 2026-12-31 and the decision rules were fixed before the run. Production values: `configs/base_bs.yml`; the code defaults stay off. Not validated.
- **Outcome:** all eleven decision rules of the control run hold, so the three definitions are the production default. Figures and the measures that get slightly worse within their limits: [run record](../runs/popsim-control-definitions-100pct-2026-12-31.yml).
- **Related:** issue #927; ADR-0092 (car and bicycle shape), ADR-0198 (building-type targets per household), ADR-0204 (household universes), ADR-0308 (cell files). Settings and their valid values: `braunschweig.popsim.stage.config_keys`. Control run: run record [popsim-control-definitions-100pct-2026-12-31](../runs/popsim-control-definitions-100pct-2026-12-31.yml), which owns every figure of the run.

## Context

A control only helps if the census target and the MiD seed measure the same thing. PopulationSim compensates a difference by weighting unsuitable donor households up or suitable ones out. Three controls differed:

1. **Building type.** The census counts the building type of the own dwelling. MiD `haustyp` codes the building type of the settlement block the household lives in. ADR-0198 recorded that meaning but did not apply it to the control. The car and bicycle shape (ADR-0092) used the block shares of the MiD and mixed them with the own dwellings of the census.
2. **Vocational degree.** The census target counts every person from 15. In the MiD seed a part of these persons has no degree class (proxy interview, another degree, no answer), so no control counts them.
3. **Families with one adult.** The census counts a lone parent with a grown-up child at home as a lone-parent family. The seed class sees two adults (ADR-0204).

The building-type control stays: it steers the population strongly and describes the neighbourhood. It is redefined, not removed (decision of the project owner, 2026-12-31).

## Decision

1. **Surroundings instead of the own building** (`building_type_control: "surroundings"`). A 100 m cell is in one/two-family surroundings if it holds at least as many one/two-family buildings as apartment buildings and as other buildings. All its households count there. The counts are buildings, not dwellings (how hidden building counts are completed: data record [zensus2022_grid_cells](../registry/data/zensus2022_grid_cells.yml)); a cell without a count takes the sums of its 1 km square, then of its Kreis. Two controls replace the three building-type controls. The high weight of the class "other" goes with the old control.
2. **Tenure within the surroundings.** Four controls (owners and renters, each per kind of surroundings) replace the two tenure controls. With the surroundings and tenure steered separately, both margins of a 1 km square can be met while their combination is wrong, and swapping households inside the square cannot repair it. A local pre-test on a part of the region showed that loss in owner and renter households per cell; the pre-test is not committed evidence. Every cell has exactly one kind of surroundings, so no new data is needed.
3. **The same class for the car and bicycle shape.** The 1 km prior is mixed by the households per kind of surroundings instead of the dwellings (`braunschweig.popsim.ownership_grid`). The county anchors do not change.
4. **The own building is drawn after PopulationSim** for the home placement (`braunschweig.popsim.own_building_type`): the dwelling counts of the cell give the number of households per class, and tenure and household size decide which household gets the one/two-family house. The weights come from the committed profile table (data record `zensus2022_household_profile_by_building_type`), read from census cells whose dwellings are almost all of one kind.
5. **A vocational degree class for every person from 15** (`seed_resolve_vocational_degree`). Missing classes are drawn once per donor person from persons of the same age band, school degree and main activity (`braunschweig.popsim.attributes.resolve_vocational_degree`). The three county targets are scaled to the persons from 15 of the age controls.
6. **A share of lone parents counts as several adults** (`lone_parent_further_adult_share`). The share of the one-adult target of each cell moves to the multi-adult target (`braunschweig.popsim.minor_child_targets`). Production value: 0.27.

One key switches items 1 to 4 together, so no step reads the building type of a cell under the other definition. With all three keys at their code defaults the control tables, the seed, the stage output and the home placement are those of before.

## Assumptions

- **ASSUMPTION (block):** the 100 m census cell stands for the MiD settlement block. The MiD names no cell, so the rule cannot be checked cell by cell.
- **ASSUMPTION (other degree):** code 4 of `bildung2` counts as a vocational degree.
- **ASSUMPTION (missing degrees):** missing degrees are missing at random within age, school degree and activity.
- **ASSUMPTION (scaling range):** the county degree targets are scaled to the persons from 15 only while the factor lies within `braunschweig.popsim.mid.kreis_controls.SCALE_FACTOR_BOUNDS`; a larger difference is taken as a wrong table or age basis and stops the run (reasoning at the constant).
- **ASSUMPTION (share 0.27):** 0.27 of the lone-parent households with a minor have a further adult. The assumed range is 0.19 to 0.42. It comes from age gaps between household members in the MiD, which has no kinship variable; it is not a measurement.
- **ASSUMPTION (own building):** tenure and household size act independently on the own building, and households in cells of one kind of building stand for those buildings everywhere.
- **ASSUMPTION (limits of the decision rules):** the limits of the eleven rules that judge the control run, fixed before its start, are assumptions, not observed tolerances.

## Effect on home parking and charging

The parking and charging draws (`braunschweig.synthesis.vehicles.cars.household`, `braunschweig.synthesis.vehicles.residential_parking`) read `building_type_3class`, the class of the donor household. Their MiD distributions are broken down by the same block definition. With the surroundings control that class follows the surroundings of the cell, so the share of households in the one/two-family class changes, and with it the results of those draws. Their code does not change. The control run ends before the vehicles, so this effect is not measured; the next model run shows it.

## Rejected

1. **Surroundings, but tenure per cell only.** Two controls fewer, but owners and renters per cell are fitted less well (local pre-test, see decision 2).
2. **Remove the building-type control.** Simple, but the cells lose information. Rejected by the project owner.
3. **Give the MiD households an own building and keep the old control.** The MiD holds no information on it, so the building would be invented.
4. **Only search new control weights.** The search would adapt the weights to contradictory targets.

## Limits

- The control run compared the definitions on the v8 cell files. Production reads CleanCensus 2022 (ADR-0308), so the switch is adopted with a cell file on which they were not compared. Its PopulationSim inputs were built and checked (run record).
- The 2025 configuration (`configs/overlays/bs_2025.yml`) takes the same three keys, because it differs from the census run only in its input (ADR-0305, `tests/test_configs_composed.py`). For its files only the PopulationSim inputs were built, with the bundle `8354ed9ae5e3`. This check has to be repeated when a new bundle replaces it (run record).
- The controls are fitted to the census, so a better fit is not a validation. No behaviour is compared with an observation.
- The draw of the own building is judged only by its consistency with the dwelling counts and the placement match, not against an observed cross table: the grid does not cross building type with tenure or household size.
- The draw of the own building rounds to whole households per cell by largest remainder, which puts fewer households into other buildings than the unrounded split. The [run record](../runs/popsim-control-definitions-100pct-2026-12-31.yml) owns the figures (from its [stage_reports.json](../runs/artifacts/popsim-control-definitions-100pct-2026-12-31/stage_reports.json)).
- A cell file must hold the ten building counts; the stage stops otherwise.

## Consequences

- Switching any of the keys on changes the seed or the control tables, so PopulationSim and everything downstream recompute.
- With `"surroundings"` the household attribute `building_type_3class` means the settlement block. `own_building_type` holds the own building, and the home placement and its validation use it (`braunschweig.synthesis.locations.home_cell.household_type_column`).
- The importance entries of the old controls stay in the production profile; they apply while the keys are off.

## Evidence

- Tests: `tests/test_building_type_surroundings.py`, `tests/test_own_building_type.py`, `tests/test_vocational_degree_resolution.py`, `tests/test_popsim_minor_child_targets.py`, `tests/test_ownership_grid.py`, `tests/test_popsim_donor_fit.py`.
- [Run record](../runs/popsim-control-definitions-100pct-2026-12-31.yml): the full control run against the previous definitions, with its decision rules and figures.
