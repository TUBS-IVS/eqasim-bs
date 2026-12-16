# Shift days round two: what is compared, frozen before any result is read

Written 2026-12-11 (about 19:35 local) by the round-two lead, BEFORE any output of the joint run "full-run-1211" (main `da94254a`) was read. Goes verbatim into `docs/runs/shift-days-round-two-prod100-<date>.yml` (section `pre_registration`).

## Commit and switches (configs/base_bs.yml at da94254a)
- `departure_time_keep_work_time_class: true` (class guard, ADR-0224)
- `braunschweig.population.popsim.work_time_class_kreis_control: "on"`
- `braunschweig.shift_days.exchange_enabled: true`, `braunschweig.shift_days.site_floors_enabled: true` (ADR-0225), `braunschweig.shift_days.morning_return_enabled: true`
- `braunschweig.incommuters.shift_days_enabled: true`, `braunschweig.incommuters.site_floor_shares_enabled: true`
- `braunschweig.incommuters.night_days_enabled`: not in this commit (night days of commuters from outside are not part of this run)
- Analysis stage `braunschweig.analysis.synthesis.work_time_classes_vs_srv` must be in `run:` (overlay `configs/overlays/test_100pct.yml`).

## Inputs (sha256, first 16 hex, of the committed file at da94254a)
- pinned sites `svb/workplace_pinned_sites.csv` ed4d54eed7705500
- sector shares `svb/mikrozensus_shift_work_by_division.csv` 9046ce75cf3ad07f; site sectors `svb/shift_site_sectors.csv` 8a64795994d5fea3; site shift shares `svb/shift_site_shift_shares.csv` 841adca406c1a147
- place types `svb/shift_place_types.csv` bf57051f40896d8a; place weights `svb/shift_place_weights.csv` 4ca43102ecdff296 (fitted on building release 2025c, file sha256 615e2762bb9ac4f3...; config `building_potentials_path` = release 2025c: same release, no refit needed)
- target `targets/target2026_work_time_class_by_kreis.csv` 358015e1fd7f5c13
- SrV: first-departure reference `srv/srv2023_departure_time_reference.csv` 3ff269070367d0ad; by destination `srv/srv2023_work_time_class_by_destination.csv` 0d3b5d8c99378480; by home Kreis `srv/srv2023_work_time_class_by_home_kreis.csv` e1768aeedfd7a710
- The run session records the digest of the building file actually read and the seed.

## Acceptance (registered 3 December 2026; bounds recorded in the as-built paragraph of ADR-0219 decision 11; unchanged)
On the new PopulationSim population (functions of `control_acceptance`; judged against the solve's targets by `scripts/evaluate_work_time_class_runs.py`):
1. the work-time class control meets its target in every district: |realised - target| <= min(1.0 pp, max(0.3 pp, 10 % of target));
2. the school-degree control meets its census shares in every district (same bound);
3. at least 30 effective diaries behind the early and behind the late persons of every district, counted on the executed diary (matters here: the diary rule of #778 changes which diary a person executes);
4. needs a pair of runs (control off/on): NOT repeated in this run; say so.
On the synthesis (from `acceptance.csv` of the analysis stage):
5. of the persons PopulationSim counted in a shift class, at least 90 % still in that class after the first-departure model; plus the zero bound added by round two: the first-departure model changes no class (value = persons whose class differs between the two trip-table columns, bound 0);
6. place table, per place type and town with at least 20 expected persons of the class: class share at shift places above the town's background share; sites judged from 5 expected persons (shift buildings of a mixed site against the site's own ordinary buildings);
7. at least 90 % of the night days that can have a morning return start with one;
8. commuters from outside, per destination district with at least 200: early and late share of the final plans within max(1.0 pp, 20 %) of the expectation the allocation used (at floor sites the floor share where higher).
Cross-check, not calibrated: among residents of the seven surveyed districts, by work destination, early and late shares not below the SrV interval in Wolfsburg and Salzgitter (other groups flagged only).

## Reported without a bound
- per floor site and class: floor (ASSUMPTION: national sector shares / 2020 site counts for three Salzgitter steel sites), reserved, paired, persons at work, shortfall with cause; residents and commuters from outside apart
- per town: class persons before the exchange, without floors (recomputed, not applied) and after
- the class guard's counts: persons the unguarded offset would have moved, per class (stage info `trips_departure_time_diagnostics`)
- distinct and effective diaries per floor site
- the first-departure comparison with SrV of `departure_time_vs_srv` (shift persons are no longer mapped, so their cells can move away from the SrV curve)
- 1 MATSim iteration is not read for the shift part (no simulation comparison; not a validation)

## Limits stated in the report
Calibration to SrV by home district; the destination cut is the same survey in another cut; floors rest on a national sector statistic used for single sites; this run combines several changes (#747, #749, #753, #763, #752, #778, #748 packages), so no single effect is isolated; nothing here is an independent validation.
