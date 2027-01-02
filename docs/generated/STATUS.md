<!-- THIS FILE IS GENERATED. DO NOT EDIT MANUALLY.
     Rebuild: python -m braunschweig.documentation build
     Sources: docs/registry/** + docs/decisions/ + docs/runs/ -->

# Model status (generated)

Grouped by model area; every cell is derived from the registries and the
resolved canonical production configuration (`configs/base_bs.yml` + `configs/overlays/test_100pct.yml`).
Pipeline cells: popsim_mid/popsim_open/simple_ipf_open with
A=active, s=supported, i=inactive (wired, off), -=not used.

- Production population method (resolved config): `popsim_mid`
- `mode_choice` in the resolved production config: `False` -- no calibrated modal split exists; run mode shares are not behaviourally validated, and mode-share convergence is stability, not validation.
- Features: 168 | stages: 158 | datasets: 199 | ADRs: 310 | run manifests: 292

## Population synthesis

11 stage(s), 5 in the production DAG. Datasets: `blended_kreis_targets`, `bs_2025_private_households`, `cleancensus_kreis_controls`, `destatis_population_kreis`, `education_role_mix`, `mid2023_b1`, `mid2023_bikes_by_rs7_haustyp`, `mid2023_cars_by_rs7_haustyp`, `own_work_weekday_loss_factors`, `own_work_weekday_loss_factors_apprentices`, `srv2023_reference_tables`, `srv2023_student_reference`, `student_level_table`, `urbistat_gemeinde_age`, `vg250_ew`, `zensus2022_age_sex_size`, `zensus2022_employed_by_age_kreis`, `zensus2022_employment_age`, `zensus2022_grid_cells`, `zensus2022_household_profile_by_building_type`, `zensus2022_households_size`, `zensus2022_households_type`, `zensus2022_school_degree_by_kreis_age`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Age-aware composition (#3b)](../registry/features/age_aware_composition.yml) | supported | off | -/-/A | unvalidated |  |
| [Realisable normal-weekday plan sources (#365)](../registry/features/diary_plan_match.yml) | active | ON | A/-/- | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | [#365](https://github.com/TUBS-IVS/eqasim-bs/issues/365) |
| [Fine teen age bands in the tier0 backbone (10-14 / 15-17 / 18-19)](../registry/features/fine_teen_age_bands.yml) | active | ON | A/A/- | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`) | [#320](https://github.com/TUBS-IVS/eqasim-bs/issues/320) |
| [Household-size margin](../registry/features/household_size_margin.yml) | active | off | -/-/A | unvalidated |  |
| [Swap whole households between 100 m cells after PopulationSim](../registry/features/household_swap.yml) | active | ON | A/-/- | unvalidated (`popsim-swap-denoise-100pct-2026-12-22`, `popsim-swap-denoise-final-file-100pct-2026-12-23`, `popsim-cell-file-v8-100pct-2026-12-26`, `popsim-cell-file-v10-100pct-2026-12-30`, `popsim-cell-file-2022-100pct-2026-12-31`, `popsim-cell-file-tolerance-100pct-2026-12-31`, `swap-age-weight-probe-2026-12-30`) | [#864](https://github.com/TUBS-IVS/eqasim-bs/issues/864) |
| [Income spatial tilt (Nettokaltmiete)](../registry/features/income_spatial_tilt.yml) | active | off | i/i/- | unvalidated |  |
| [IPF synthesis (legacy default)](../registry/features/ipf_synthesis_legacy.yml) | supported | off | -/-/A | unvalidated |  |
| [Joint age×size margin (#3)](../registry/features/joint_age_size_margin.yml) | supported | off | -/-/A | unvalidated |  |
| [Household controls by the under-18 definition (1 km census family table, seed class hh_minor_class)](../registry/features/minor_child_family_controls.yml) | active | ON | A/-/- | unvalidated (`popsim-ladder-inputs-b-2026-11-19`) | [#659](https://github.com/TUBS-IVS/eqasim-bs/issues/659) |
| [1 km car/bike ownership shape controls (MiD-conditional, raked to the blended Kreis anchors)](../registry/features/ownership_grid_1km.yml) | active | ON | A/-/- | unvalidated (`smoke-ownership-grid-03101-2026-08-19`, `100pct-allfeat-i240-2026-08-20`, `popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) | [#240](https://github.com/TUBS-IVS/eqasim-bs/issues/240) |
| [PopulationSim diagnostic data dictionary step (write_data_dictionary), switchable](../registry/features/popsim_data_dictionary.yml) | active | off | A/s/- | not_applicable (`popsim-data-dictionary-identity-2026-11-16`) |  |
| [popsim_open / popsim_mid](../registry/features/popsim_method.yml) | active | ON | A/A/- | measured_vs_reference (`synth-100pct-2.2.0-2026-07-23`, `popsim-batch-diagnostics-prod100-20261031-2026-11-16`, `popsim-ladder-baseline-2026-11-16`, `popsim-ladder-arm1-2026-11-17`, `popsim-ladder-arm2-2026-11-17`, `popsim-ladder-arm3-2026-11-18`, `popsim-full-rerun-20261120`, `popsim-bs3-release-2026-11-25`, `popsim-household-margins-v8`, `popsim-bs4-v8-2026-12-28`, `popsim-control-definitions-100pct-2026-12-31`, `popsim-private-households-100pct-2027-01-01`, `popsim-2025-home-100pct-2027-01-01`) |  |
| [Sex-aware couples (~1.1%)](../registry/features/sex_aware_couples.yml) | supported | off | -/-/A | unvalidated |  |

## Person & household attributes

6 stage(s), 3 in the production DAG. Datasets: `destatis_population_kreis`, `genesis_svb_residence`, `inkar_household_income`, `kba_fe4_licences`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Consistent car_availability](../registry/features/consistent_car_availability.yml) | active | off | -/-/A | unvalidated |  |
| [Driving licence (P17.1, 3-margin IPF)](../registry/features/driving_licence_enrichment.yml) | active | off | -/-/A | unvalidated |  |
| [Economic status (Bayes hhtype×region)](../registry/features/economic_status_bayes.yml) | active | off | -/-/A | unvalidated |  |
| [100m employment grid control (employed persons per cell by sex and age group)](../registry/features/employment_grid_control.yml) | active | ON | A/s/- | unvalidated (`popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) |  |
| [Employment margin (IPF)](../registry/features/employment_margin.yml) | PARKED | off | -/-/i | unvalidated |  |
| [Household income € + distribution](../registry/features/household_income_distribution.yml) | active | off | -/-/A | unvalidated |  |
| [Housing tenure (completeness)](../registry/features/housing_tenure.yml) | active | ON | A/A/A | unvalidated (`popsim-ladder-tenure-2026-11-18`) |  |
| [Income-aware #cars](../registry/features/income_aware_cars.yml) | active | off | -/-/A | unvalidated |  |
| [District household income balance after placement](../registry/features/income_balance.yml) | active | ON | A/-/- | measured_vs_reference (`income-balance-soft-bands-100pct-2026-12-22`, `income-balance-variants-2026-12-22`) | [#108](https://github.com/TUBS-IVS/eqasim-bs/issues/108) |
| [Kreis income control (popsim)](../registry/features/kreis_income_control.yml) | active | off | i/i/- | unvalidated |  |
| [MiD passenger access independent of driver access](../registry/features/mid_passenger_availability.yml) | active | ON | A/-/- | unvalidated (`smoke-mid-passenger-availability-2026-09-15`) | [#398](https://github.com/TUBS-IVS/eqasim-bs/issues/398) |
| [Participation controls conditional on their universe (#368)](../registry/features/participation_universe_controls.yml) | active | ON | A/i/- | measured_vs_reference (`far-commuter-factors-100pct-2026-12-26`, `own-work-weekday-100pct-2026-12-16`, `own-work-four-status-100pct-2026-12-16`, `own-work-by-status-100pct-2026-12-15`, `srv-reference-weight-2026-12-15`, `participation-universe-controls-arm4-100pct-2026-09-08`) | [#368](https://github.com/TUBS-IVS/eqasim-bs/issues/368) |
| [Placement income L2 (#108)](../registry/features/placement_income_l2.yml) | active | ON | A/A/- | measured_vs_reference (`placement-income-l2-gate-2026-07-18`) | [#108](https://github.com/TUBS-IVS/eqasim-bs/issues/108) |
| [PT subscription (P24.1, 3-margin IPF)](../registry/features/pt_subscription_conditioned.yml) | active | off | -/-/A | unvalidated |  |
| [PT-subscription per-Kreis control (four groups by default, three under the flag; MiD x SrV blend)](../registry/features/pt_ticket_group_kreis_control.yml) | active | ON | A/-/- | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`, `smoke-pt-never-group-03101-off-2026-08-21`, `smoke-pt-never-group-03101-on-2026-08-21`, `i308-ticket-groups-vs-srv-2026-12-22`) | [#321](https://github.com/TUBS-IVS/eqasim-bs/issues/321) |
| [Reactivated attrs (couple/studies/SPC)](../registry/features/reactivated_person_attributes.yml) | active | off | -/-/A | unvalidated |  |
| [Regular work locations of residents and in-commuters and regular education memberships (#203)](../registry/features/regular_work_locations.yml) | active | ON | A/-/- | unvalidated (`regular-work-locations-prod100-20261210`) | [#203](https://github.com/TUBS-IVS/eqasim-bs/issues/203) |
| [Shift days at the region's shift workplaces (#709)](../registry/features/shift_days.yml) | active | ON | A/i/- | unvalidated (`shift-site-matching-2026-12-15`, `shift-days-round-two-prod100-2026-12-11`, `incommuter-night-days-1pct-2026-12-11`) | [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) |
| [SrV participation controls (#224)](../registry/features/srv_participation_controls.yml) | active | ON | A/i/- | unvalidated | [#224](https://github.com/TUBS-IVS/eqasim-bs/issues/224) |
| [Tier-3 Kreis controls](../registry/features/tier3_kreis_controls.yml) | active | ON | A/i/- | unvalidated (`popsim-school-age-100pct-2026-12-15`, `popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) |  |

## Travel / activity behavior

20 stage(s), 11 in the production DAG. Datasets: `entd_2008`, `mid2023_b1`, `mid2023_home_office_day_donors`, `mid2023_reference_tables`, `mid2023_workday_location`, `shift_place_types`, `srv2023_absence_by_age_band`, `srv2023_absence_household_by_size`, `srv2023_departure_time_reference`, `srv2023_morning_departure_from_workplace`, `srv2023_student_reference`, `student_od_balance`, `workplace_pinned_sites`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Home-office replacement day preferences and joint far-commuter absence (#419 test state F)](../registry/features/commute_day_day_preferences.yml) | active | ON | A/-/- | unvalidated | [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419) |
| [Nobody travels to a workplace beyond 200 km on the reporting day](../registry/features/commute_day_far_no_travel.yml) | active | ON | A/-/- | unvalidated (`far-commuter-day-rule-2026-12-23`, `far-commuter-factors-100pct-2026-12-26`) | [#357](https://github.com/TUBS-IVS/eqasim-bs/issues/357) |
| [Commute-day-state model (far/weekly out-commuters)](../registry/features/commute_day_state.yml) | active | ON | A/-/- | measured_vs_reference (`commute-day-attribution-2026-12-15`, `commute-day-school-replay-2026-12-15`, `commute-day-habits-2026-12-15`, `commute-day-state-phase-b-proof-100pct-2026-09-06-rerun`, `commute-day-state-phase-b-proof-100pct-2026-09-05`, `commute-day-state-phase-b-sensitivity-far100-2026-09-06`) | [#244](https://github.com/TUBS-IVS/eqasim-bs/issues/244) |
| [Day absence of adults by employment status (#419 test)](../registry/features/day_absence_employment_cells.yml) | active | ON | A/-/- | unvalidated (`own419-absence-by-employment-100pct-2026-12-18`) | [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419) |
| [Day absence by cells - students by home area, other adults by age band (#140, Phase 4)](../registry/features/day_absence_student_cells.yml) | active | ON | A/-/- | unvalidated | [#140](https://github.com/TUBS-IVS/eqasim-bs/issues/140) |
| [Departure-time model (precision-aware de-rounding and SrV first-departure mapping)](../registry/features/departure_time_model.yml) | active | ON | A/i/- | unvalidated | [#123](https://github.com/TUBS-IVS/eqasim-bs/issues/123) |
| [Passive escort legs take the purpose of the paired same-household adult leg](../registry/features/escort_passive_from_adult.yml) | active | ON | A/i/- | unvalidated | [#372](https://github.com/TUBS-IVS/eqasim-bs/issues/372) |
| [Passive escort joint activities anchor at the accompanying adult's placed secondary location](../registry/features/escort_passive_joint_location.yml) | active | ON | A/i/- | unvalidated (`i385-passive-joint-location-smoke-03101-2026-09-11`, `i385-passive-joint-location-production-smoke-03101-2026-09-15`) | [#385](https://github.com/TUBS-IVS/eqasim-bs/issues/385) |
| [Passive escort children whose donor adult left the household anchor at a household surrogate](../registry/features/escort_passive_joint_surrogate.yml) | active | ON | A/i/- | unvalidated (`i409-passive-joint-surrogate-smoke-03101-2026-09-17`) | [#409](https://github.com/TUBS-IVS/eqasim-bs/issues/409) |
| [Escort purpose family: dedicated purpose, household anchoring, distance-by-type, passive education (#201/#256/#257)](../registry/features/escort_purpose.yml) | active | ON | A/-/- | measured_vs_reference (`escort-AB-5pct-2026-08-11`, `escort-anchorfix-5pct-2026-08-12`) | [#201](https://github.com/TUBS-IVS/eqasim-bs/issues/201) |
| [Explicit W_ZWECK purpose mapping with a coverage guard](../registry/features/explicit_w_zweck_purposes.yml) | active | ON | A/-/- | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`) | [#241](https://github.com/TUBS-IVS/eqasim-bs/issues/241) |
| [General reporting-day absence (two-stage SrV-anchored state draw)](../registry/features/general_day_absence.yml) | active | ON | A/-/- | measured_vs_reference (`general-day-absence-arm0-100pct-2026-09-09`, `general-day-absence-arm1-100pct-2026-09-09`, `general-day-absence-arm2-100pct-2026-09-09`, `general-day-absence-arm3-100pct-2026-09-18`, `general-day-absence-arm4-100pct-2026-09-18`) | [#370](https://github.com/TUBS-IVS/eqasim-bs/issues/370) |
| [Home-end closure with an observed dwell, counted in the seed (#367)](../registry/features/home_closure_model.yml) | active | ON | A/i/- | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | [#367](https://github.com/TUBS-IVS/eqasim-bs/issues/367) |
| [MiD legs that invent home-to-home trips are repaired when the trip table is loaded (#375)](../registry/features/mid_leg_repairs.yml) | active | ON | A/i/- | unvalidated (`mid-home-to-home-legs-2026-12-22`, `mid-night-shift-day-start-2026-12-24`, `business-trips-as-commercial-traffic-2027-01-02`) | [#375](https://github.com/TUBS-IVS/eqasim-bs/issues/375) |
| [Overnight travellers keep their day open instead of an invented return home (#694)](../registry/features/overnight_open_day_end.yml) | active | ON | A/-/- | measured_vs_reference (`i694-overnight-open-end-smoke-1pct-2026-11-27`) | [#694](https://github.com/TUBS-IVS/eqasim-bs/issues/694) |
| [MiD W_ZWECK 10 "anderer Zweck" follows MiD's own main-purpose fold (leisure)](../registry/features/purpose_main_fold_code_10.yml) | active | ON | A/i/- | unvalidated | [#373](https://github.com/TUBS-IVS/eqasim-bs/issues/373) |
| [rbW legs are movement within the work activity (#366)](../registry/features/rbw_leg_convention.yml) | active | ON | A/i/- | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | [#366](https://github.com/TUBS-IVS/eqasim-bs/issues/366) |

## Vehicle fleet

3 stage(s), 3 in the production DAG. Datasets: `adac_catalogue`, `fleet_emissions`, `fleet_model_age`, `fleet_site_marques`, `fleet_type_codes`, `fleet_variant_power`, `hsn_tsn_lookup`, `kba_fleet_derived`, `kba_household_fleet_margins`, `kba_model_gas_hydrogen`, `kba_segment_age`, `kba_vehicle_types`, `kba_wohnmobile_holder_age`, `mid2023_age_by_area_holder`, `mid2023_car_household_factors`, `mid2023_holder`, `mid2023_home_charging`, `mid2023_power`, `mid2023_regional_district_cars`, `mid2023_regional_parking_charging`, `mid2023_regional_power`, `mid2023_residential_parking`, `mid2023_segment_by_holder`, `plug_in_power_examples`, `plug_in_power_supplement`, `srv2023_company_car_rule`, `srv2023_holder`, `srv2023_residential_parking`, `type_catalogue_supplement`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Use ADAC model dates and system ratings in the household fleet](../registry/features/fleet_adac_catalogue.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Assign intact age and emission records within the sampled car stock](../registry/features/fleet_area_age.yml) | active | ON | A/A/- | unvalidated (`fleet-age-holdout-2026-12-14`, `fleet-holder-first-incommuters-2026-12-30`) | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Finished cars change places to fit their use and household (#929)](../registry/features/fleet_car_matching.yml) | active | ON | A/-/- | unvalidated (`fleet-car-matching-2026-12-31`) | [#929](https://github.com/TUBS-IVS/eqasim-bs/issues/929) |
| [Fleet consistency v2 + income-age](../registry/features/fleet_consistency_v2.yml) | active | ON | A/A/- | unvalidated |  |
| [District drive type shares kept after the factors of municipality and grid cell (#913)](../registry/features/fleet_district_shares_after_place_factors.yml) | active | ON | A/A/- | unvalidated (`fleet-district-shares-residents-2026-12-30`) | [#913](https://github.com/TUBS-IVS/eqasim-bs/issues/913) |
| [BEV/electric calibration](../registry/features/fleet_electric_calibration.yml) | active | ON | A/A/- | unvalidated |  |
| [Euro class of a car from the years in which the class could be registered](../registry/features/fleet_euro_by_registration_year.yml) | active | ON | A/A/- | unvalidated (`fleet-registered-proportions-residents-2026-12-26`) | [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869) |
| [Fit dated household engine variants, age bands and Euro labels](../registry/features/fleet_euro_variant_exchange.yml) | active | ON | A/A/- | unvalidated (`fleet-euro-variant-exchange-residents-2026-12-14`, `fleet-joint-age-power-euro-residents-2026-12-14`) | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Per-Gemeinde BEV:PHEV composition tilt (structure from FZ 27.17)](../registry/features/fleet_gemeinde_bev_composition_tilt.yml) | active | ON | A/A/- | unvalidated | [#317](https://github.com/TUBS-IVS/eqasim-bs/issues/317) |
| [No 5 km grid factor in the two cities of company fleets (#913)](../registry/features/fleet_grid_tilt_skips_company_fleet_cities.yml) | active | ON | A/A/- | unvalidated (`fleet-district-shares-residents-2026-12-30`) | [#913](https://github.com/TUBS-IVS/eqasim-bs/issues/913) |
| [Household car holder type and registration exposure](../registry/features/fleet_holder.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Holder of a household car drawn before the car (#910)](../registry/features/fleet_holder_first.yml) | active | ON | A/-/- | unvalidated (`fleet-holder-first-residents-2026-12-30`) | [#910](https://github.com/TUBS-IVS/eqasim-bs/issues/910) |
| [Holder of an in-commuter car drawn before the car (#917)](../registry/features/fleet_holder_first_incommuters.yml) | active | ON | A/A/- | unvalidated (`fleet-holder-first-incommuters-2026-12-30`) | [#917](https://github.com/TUBS-IVS/eqasim-bs/issues/917) |
| [Residential parking, household charging access and plug-in charging location](../registry/features/fleet_home_parking_charging.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Household fleet margins (drive type and Euro class of household cars)](../registry/features/fleet_household_margins.yml) | active | ON | A/A/- | unvalidated (`fleet-household-margins-residents-2026-12-23`) | [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869) |
| [HSN/TSN engine attrs (kW/ccm/fuel)](../registry/features/fleet_hsn_tsn_attributes.yml) | active | ON | A/A/- | unvalidated |  |
| [Reconcile household Euro groups with dated KBA engine evidence](../registry/features/fleet_kba_emissions.yml) | active | ON | A/A/- | unvalidated (`fleet-kba-emissions-residents-2026-12-13`, `fleet-euro-cross-age-residents-2026-12-14`, `fleet-hbefa-candidates-residents-2026-12-14`) | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Match household models to final ages and distinguish electrified engines](../registry/features/fleet_model_age_matching.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Balance household engine classes by drive and age](../registry/features/fleet_power_age_margins.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Survey power conditioning for weak HSN/TSN matches](../registry/features/fleet_power_conditioning.yml) | active | ON | A/A/- | unvalidated (`fleet-weak-power-2026-12-14`) | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Drive type of a car drawn before its model series](../registry/features/fleet_powertrain_first.yml) | active | ON | A/A/- | unvalidated (`fleet-powertrain-first-residents-2026-12-23`) | [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869) |
| [Fleet realism upgrade (all-Kreise fuel/euro, EV-income tilt, Euro-6 substage, RS7 cross-check)](../registry/features/fleet_realism_upgrade.yml) | active | ON | A/A/- | unvalidated | [#277](https://github.com/TUBS-IVS/eqasim-bs/issues/277) |
| [Ages, model series and vehicle types near the registered cars](../registry/features/fleet_registered_proportions.yml) | active | ON | A/A/- | unvalidated (`fleet-registered-proportions-residents-2026-12-26`) | [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869) |
| [German fleet segment+brand mix](../registry/features/fleet_segment_brand_mix.yml) | active | ON | A/A/- | unvalidated |  |
| [Marques of company cars by the work site of the owner (#910)](../registry/features/fleet_site_marques.yml) | active | ON | A/-/- | unvalidated (`fleet-holder-first-residents-2026-12-30`, `fleet-holder-first-incommuters-2026-12-30`) | [#910](https://github.com/TUBS-IVS/eqasim-bs/issues/910) |
| [Age and stock weighting for exact engine variants](../registry/features/fleet_variant_age_power.yml) | active | ON | A/A/- | unvalidated | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |
| [Wohnmobile holder-age tilt (exact-marginal Bayes)](../registry/features/fleet_wohnmobile_age_tilt.yml) | active | ON | A/A/- | unvalidated | [#315](https://github.com/TUBS-IVS/eqasim-bs/issues/315) |
| [Household fleet (vs default car)](../registry/features/household_fleet.yml) | active | ON | A/A/A | unvalidated |  |
| [Share real resident vehicles in MATSim](../registry/features/household_vehicle_sharing.yml) | active | ON | A/-/- | unvalidated (`household-cars-shared-2026-12-31`, `household-cars-new-population-2027-01-01`) | [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) |

## Home locations

5 stage(s), 3 in the production DAG. Datasets: `alkis_buildings`, `lod2_heights`, `vg250_ew`, `zensus2022_grid_open`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [ALKIS-typed home matching](../registry/features/alkis_home_matching.yml) | active | ON | A/A/- | unvalidated (`home-mfh-lod2-2026-12-21`, `home-building-table-2026-12-22`, `home-building-table-2026-12-23`) |  |
| [Cell-accurate homes (100m)](../registry/features/cell_accurate_homes.yml) | active | ON | A/A/- | unvalidated (`home-residuals-2026-12-21`, `popsim-private-households-100pct-2027-01-01`) |  |
| [LoD2 height/volume typing](../registry/features/lod2_height_volume_typing.yml) | active | ON | A/A/A | unvalidated |  |

## Work locations

12 stage(s), 10 in the production DAG. Datasets: `ba_pendleratlas`, `building_potentials_redistribution`, `building_potentials_workplaces_2025`, `genesis_svb_workplace`, `mid2023_reference_tables`, `svb_workplace_suppressed_cell_priors`, `verbindungen`, `vg250_ew`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Building potentials — work](../registry/features/building_potentials_work.yml) | active | ON | A/i/i | unvalidated |  |
| [Estimate of the suppressed municipal workplace cells (employees stage)](../registry/features/employees_suppressed_cells.yml) | active | ON | A/A/A | unvalidated | [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) |
| [Gravity OD (work/edu)](../registry/features/gravity_od.yml) | active | ON | A/A/A | unvalidated |  |
| [Per-RS7 gravity slope](../registry/features/gravity_slope_by_rs7.yml) | active | ON | A/A/A | unvalidated |  |
| [Pooled small commuter flows of the BA register](../registry/features/pendler_pooled_flows.yml) | active | ON | A/A/A | unvalidated (`pendler-pooled-flows-2026-12-23`, `pendler-hold-out-all-unnamed-2026-12-24`) |  |
| [Calibration: per-band commute friction](../registry/features/per_band_commute_friction.yml) | supported | off | i/i/i | unvalidated |  |
| [Far primary locations assigned by rank](../registry/features/primary_location_far_class_rank.yml) | active | ON | A/A/A | unvalidated (`i465-primary-assignment-measure-1pct-2026-10-23`) | [#465](https://github.com/TUBS-IVS/eqasim-bs/issues/465) |
| [Sector-aware attraction tilt (#128)](../registry/features/sector_aware_attraction_tilt.yml) | PARKED | off | i/i/i | measured_vs_reference (`sector-aware-ab-2026-07-15`) | [#128](https://github.com/TUBS-IVS/eqasim-bs/issues/128) |
| [svb_wohn work production mass (#132)](../registry/features/svb_wohn_work_production_mass.yml) | PARKED | off | i/i/i | measured_vs_reference (`verbindungen-ab-2026-07-16`) | [#132](https://github.com/TUBS-IVS/eqasim-bs/issues/132) |
| [TAZ sub-zonal work location choice](../registry/features/taz_work_location_choice.yml) | PARKED | off | i/i/i | unvalidated |  |
| [Inner VerBindungen calibration anchor (#193)](../registry/features/verbindungen_anchor.yml) | active | ON | A/A/A | measured_vs_reference (`anchor-holdout-2026-07-17`) | [#193](https://github.com/TUBS-IVS/eqasim-bs/issues/193) |
| [External workplace Gemeinde from the VerBindungen home-cell flows (#419)](../registry/features/verbindungen_external_destinations.yml) | active | ON | A/-/- | measured_vs_reference (`i419-verbindungen-external-destinations-100pct-2026-12-18`, `i419-verbindungen-external-destinations-rank-100pct-2026-12-18`) | [#419](https://github.com/TUBS-IVS/eqasim-bs/issues/419) |
| [Workplace weights 2025 (release script for the building work potentials)](../registry/features/workplace_weights_2025.yml) | EXPERIMENTAL | ON | A/-/- | unvalidated | [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) |

## Education

10 stage(s), 8 in the production DAG. Datasets: `adult_education_venues`, `kita_capacity_evidence`, `kita_group_sizes`, `kita_site_supplements`, `lsn_kitas`, `lsn_schools`, `lsn_universities`, `mikrozensus_shift_work_by_division`, `shift_place_weights`, `shift_site_sectors`, `shift_site_shift_shares`, `student_destination_points`, `student_od_balance`, `student_share_by_age`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Building potentials — education](../registry/features/building_potentials_education.yml) | active | ON | A/A/- | unvalidated (`childcare-2026-12-15`) |  |
| [Education gravity (schools/Kita/uni)](../registry/features/education_gravity.yml) | active | ON | A/A/- | unvalidated (`childcare-2026-12-15`) |  |
| [Student flows - students placed by the enrollment balance (#140, Phase 4)](../registry/features/student_flows.yml) | active | ON | A/A/- | unvalidated | [#140](https://github.com/TUBS-IVS/eqasim-bs/issues/140) |

## Secondary locations

11 stage(s), 10 in the production DAG. Datasets: `bosserhof_mappings`, `vg250_ew`, `zensus2022_grid_cells`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Building potentials — secondary](../registry/features/building_potentials_secondary.yml) | active | ON | A/i/i | measured_vs_reference (`secondary-shopping-returns-2026-12-15`) |  |
| [Calibration: Tier-3 detour/circuity curve](../registry/features/detour_circuity_curve.yml) | supported | off | i/i/i | unvalidated |  |
| [leisure_unspecified: MiD W_ZWECK 10 leisure legs are the fifth leisure subtype](../registry/features/leisure_unspecified_subtype.yml) | active | ON | A/-/- | unvalidated | [#373](https://github.com/TUBS-IVS/eqasim-bs/issues/373) |
| [exclude_no_answer_purpose_legs: a survey non-answer is never a modelled purpose, and a design code can never become a distance](../registry/features/no_answer_codes_excluded.yml) | active | ON | A/-/- | unvalidated | [#373](https://github.com/TUBS-IVS/eqasim-bs/issues/373) |
| [Chain repair: the desired distances of a secondary chain are repaired until they can connect its fixed ends (#818)](../registry/features/secondary_chain_repair.yml) | active | ON | A/-/- | measured_vs_reference (`secondary-chain-repair-2026-12-16`, `secondary-chain-repair-mixed-chains-2026-12-17`) | [#818](https://github.com/TUBS-IVS/eqasim-bs/issues/818) |
| [Calibration: purpose-resolved secondary](../registry/features/secondary_distance_by_purpose.yml) | active | ON | A/i/i | measured_vs_reference (`secondary-shopping-returns-2026-12-15`, `secondary-fixed-anchors-2026-12-16`, `secondary-distance-layers-2026-12-16`) |  |
| [Class refinement: subtype distance layers take the travel-time classes of their purpose layer (#818)](../registry/features/secondary_distance_class_refinement.yml) | active | ON | A/-/- | measured_vs_reference (`secondary-distance-class-refinement-2026-12-18`) | [#818](https://github.com/TUBS-IVS/eqasim-bs/issues/818) |
| [Strolls and dog walks are loops: a loop activity is placed at the place of the activity before it (#679)](../registry/features/secondary_loop_zero_displacement.yml) | active | ON | A/-/- | unvalidated (`i679-stroll-loops-ab-1pct-2026-11-25`) | [#679](https://github.com/TUBS-IVS/eqasim-bs/issues/679) |
| [secondary_mid_weekday_legs_only: the secondary layers and the MiD subtype deciders estimate on the weekday diary universe](../registry/features/secondary_mid_weekday_universe.yml) | active | ON | A/-/- | unvalidated | [#373](https://github.com/TUBS-IVS/eqasim-bs/issues/373) |
| [SrV-grounded secondary location types for leisure/other (#262)](../registry/features/secondary_srv_location_types.yml) | active | ON | A/-/- | measured_vs_reference (`srv262-AB-5pct-2026-08-12`) | [#262](https://github.com/TUBS-IVS/eqasim-bs/issues/262) |
| [W_ZWD no-detail codes (799, 699) are subtype sentinels, labels verified against the codeplan](../registry/features/w_zwd_codeplan_sentinels.yml) | active | ON | A/-/- | unvalidated | [#242](https://github.com/TUBS-IVS/eqasim-bs/issues/242) |

## Cordon / external demand

13 stage(s), 13 in the production DAG. Datasets: `ba_pendleratlas`, `destatis_population_kreis`, `fleet_site_marques`, `gtfs_feed`, `incommuter_origin_weights`, `kba_fleet_derived`, `kba_household_fleet_margins`, `kba_model_gas_hydrogen`, `kba_segment_age`, `kba_wohnmobile_holder_age`, `lsn_universities`, `mid2023_age_by_area_holder`, `mid2023_car_household_factors`, `mid2023_company_car_commute_terms`, `mid2023_external_worker_days`, `mid2023_holder`, `mid2023_segment_by_holder`, `mid2023_student_reference`, `mikrozensus_pendler_modes`, `mikrozensus_shift_work_by_division`, `osm_cordon_ring`, `shift_site_sectors`, `shift_site_shift_shares`, `srv2023_company_car_rule`, `srv2023_holder`, `srv2023_mode_by_distance_band`, `srv2023_morning_departure_from_workplace`, `srv2023_student_reference`, `srv2023_work_participation`, `student_destination_points`, `student_level_table`, `student_od_balance`, `vg250_ew`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Gates (road + PT/Bahnhof)](../registry/features/cordon_gates.yml) | active | ON | A/A/- | unvalidated |  |
| [Mode balancer](../registry/features/cordon_mode_balancer.yml) | active | ON | A/A/- | unvalidated |  |
| [Cordon network ring + cut](../registry/features/cordon_network_ring.yml) | active | ON | A/A/- | unvalidated |  |
| [Einpendler injection](../registry/features/einpendler_injection.yml) | active | ON | A/A/- | unvalidated |  |
| [Long trips enter and leave through the fastest gate on the nationwide network (#829)](../registry/features/gate_choice_by_travel_time.yml) | active | ON | A/i/- | unvalidated (`a39-south-cordon-gates-prod100-2027-01-02`, `gates-by-travel-time-2027-01-02`) | [#829](https://github.com/TUBS-IVS/eqasim-bs/issues/829) |
| [Cordon gate facilities linked to the carriageway feeding the inward gate link](../registry/features/gate_facility_links.yml) | active | ON | A/A/- | unvalidated (`freight-a2-east-turnaround-prod100-2026-10-23`, `gate-facility-links-1pct-2026-10-23`) | [#465](https://github.com/TUBS-IVS/eqasim-bs/issues/465) |
| [Preserve MiD in-commuter donor demographics](../registry/features/incommuter_donor_demographics.yml) | active | ON | A/A/- | unvalidated (`incommuter-donor-smoke-2026-09-14`, `incommuter-donor-pr-integration-2026-09-15`) | [#397](https://github.com/TUBS-IVS/eqasim-bs/issues/397) |
| [In-commuters depart by the free-flow time on the network (#709)](../registry/features/incommuter_gate_time_network.yml) | active | ON | A/i/- | unvalidated (`incommuter-homes-2026-12-16`) | [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) |
| [Homes of external employees follow their workplace, the entry gate follows home and workplace](../registry/features/incommuter_home_choice.yml) | active | ON | A/i/- | unvalidated (`incommuter-homes-2026-12-16`) | [#819](https://github.com/TUBS-IVS/eqasim-bs/issues/819) |
| [Chronological in-commuter plan-time repair](../registry/features/incommuter_time_chronology.yml) | active | ON | A/A/- | unvalidated (`incommuter-donor-smoke-2026-09-14`, `incommuter-donor-pr-integration-2026-09-15`) | [#397](https://github.com/TUBS-IVS/eqasim-bs/issues/397) |
| [Outside-tour modes judged against the regional survey](../registry/features/outside_tour_modes.yml) | active | ON | A/-/- | unvalidated (`srv-reference-weight-2026-12-15`, `i453-i443-ab-1pct-2026-10-16`) | [#453](https://github.com/TUBS-IVS/eqasim-bs/issues/453) |
| [Portal trips (long-distance legs through the cordon gates)](../registry/features/portal_trips.yml) | active | ON | A/-/- | unvalidated (`portal-trips-ab-1pct-2026-10-09`, `i465-wpe-smoke-1pct-2026-10-23`, `i574-portal-replay-prod100-2026-11-06`) | [#442](https://github.com/TUBS-IVS/eqasim-bs/issues/442) |
| [Homes of students from outside follow their site, drivers depart by the direct way](../registry/features/student_incommuter_homes.yml) | active | ON | A/A/- | unvalidated (`student-incommuter-homes-2026-12-23`) | [#875](https://github.com/TUBS-IVS/eqasim-bs/issues/875) |
| [Student in-commuters (#140)](../registry/features/student_incommuters.yml) | active | ON | A/A/- | unvalidated | [#140](https://github.com/TUBS-IVS/eqasim-bs/issues/140) |

## Freight

4 stage(s), 4 in the production DAG. Datasets: `german_wide_freight_v3`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Freight analysis exclusion](../registry/features/freight_analysis_exclusion.yml) | active | ON | A/-/- | unvalidated |  |
| [Assumptions (truck PCE / max velocity)](../registry/features/freight_assumptions.yml) | active | ON | A/i/i | unvalidated |  |
| [Freight boundary endpoints linked by capacity and trip direction](../registry/features/freight_boundary_links.yml) | active | ON | A/i/i | unvalidated (`freight-boundary-links-prod100-2026-10-15`, `freight-boundary-links-ab-1pct-2026-10-16`, `freight-junction-west-a2-prod100-2026-10-16`, `freight-a2-east-turnaround-prod100-2026-10-23`) | [#444](https://github.com/TUBS-IVS/eqasim-bs/issues/444) |
| [Long-haul freight injection (v3)](../registry/features/freight_longhaul_v3.yml) | active | ON | A/-/- | unvalidated (`freight-tool-jar-1pct-2026-10-21`, `bast-count-comparison-prod100-2026-12-08`, `freight-uncut-trips-prod100-2026-12-22`) |  |

## MATSim

15 stage(s), 14 in the production DAG. Datasets: `gtfs_feed`, `osm_niedersachsen`, `parking_coverage_register_2026`, `parking_garages_2026`, `parking_resident_districts_2026`, `parking_tariffs_2026`, `parking_zones_2026`, `srv2023_commute_parking_by_workplace_class`, `vrb_tariff_zone_polygons`, `vrb_tariff_zones`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Cap of the car free speed of the road network (#709)](../registry/features/car_free_speed_cap.yml) | active | ON | A/A/A | unvalidated | [#709](https://github.com/TUBS-IVS/eqasim-bs/issues/709) |
| [Carless routing re-mode](../registry/features/carless_routing_remode.yml) | active | ON | A/A/s | unvalidated |  |
| [One file for the values of the mode choice and the simulation (#23)](../registry/features/central_model_parameters.yml) | active | ON | A/A/A | unvalidated (`central-model-parameters-1pct-2027-01-02`, `one-walking-speed-prod100-2027-01-02`) | [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) |
| [Cost a car kilometre by the energy and upkeep of its car (#930)](../registry/features/driving_cost_per_car.yml) | active | ON | A/-/- | unvalidated (`driving-costs-2025-2027-01-01`) | [#930](https://github.com/TUBS-IVS/eqasim-bs/issues/930) |
| [Initial mode choice before iteration 0 with free-flow travel times](../registry/features/initial_mode_choice.yml) | active | ON | A/A/A | unvalidated | [#542](https://github.com/TUBS-IVS/eqasim-bs/issues/542) |
| [Large sites spread their car access over their parking lots or get one high-capacity link](../registry/features/large_facility_access_links.yml) | active | ON | A/A/A | unvalidated (`i465-large-facility-access-1pct-2026-10-23`) | [#465](https://github.com/TUBS-IVS/eqasim-bs/issues/465) |
| [Same-facility leisure trips and trips into an out-and-back stroll may only be walk or bicycle in the mode choice (#679)](../registry/features/loop_trips_non_motorised.yml) | active | ON | A/A/A | unvalidated (`i679-stroll-loops-ab-1pct-2026-11-25`) | [#679](https://github.com/TUBS-IVS/eqasim-bs/issues/679) |
| [Mode choice](../registry/features/mode_choice.yml) | supported | off | i/i/i | unvalidated |  |
| [Directed OSM road enrichment](../registry/features/osm_road_enrichment.yml) | active | ON | A/A/A | unvalidated |  |
| [Zone-based parking costs (sourced tariffs, SrV free-parking shares)](../registry/features/parking_cost_zones.yml) | EXPERIMENTAL | ON | A/A/- | unvalidated (`parking-zones-smoke-zgb-1pct-2026-09-30`, `parking-v2-arms-2026-10-09`, `parking-v3-arms-2026-10-15`, `prod100_cold_20261205`) | [#436](https://github.com/TUBS-IVS/eqasim-bs/issues/436) |
| [Plan feasibility check on the written population and the 30 h plan-time bound](../registry/features/plan_feasibility_check.yml) | active | ON | A/A/A | unvalidated (`i453-i443-ab-1pct-2026-10-16`, `i465-wpe-smoke-1pct-2026-10-23`, `i576-plan-check-split-prod100-2026-11-06`) | [#443](https://github.com/TUBS-IVS/eqasim-bs/issues/443) |
| [Planned car times contain the time lost at crossings (#772)](../registry/features/planned_car_times_with_crossing_penalty.yml) | active | ON | A/A/A | unvalidated (`planned-car-times-2027-01-02`) | [#772](https://github.com/TUBS-IVS/eqasim-bs/issues/772) |
| [Departing vehicles wait for the traffic already driving on a link](../registry/features/qsim_departures_yield.yml) | active | ON | A/A/A | unvalidated (`i465-large-facility-access-1pct-2026-10-23`) | [#465](https://github.com/TUBS-IVS/eqasim-bs/issues/465) |
| [Next-day departures in the transit schedule for the 30 h simulated day](../registry/features/transit_next_day.yml) | active | ON | A/A/A | unvalidated (`i465-wpe-smoke-1pct-2026-10-23`) | [#465](https://github.com/TUBS-IVS/eqasim-bs/issues/465) |
| [Cars overtake trucks, with travel times per mode and kinematic waves (#829)](../registry/features/truck_overtaking.yml) | active | ON | A/A/A | unvalidated (`a2-peine-ramp-detour-prod100-2027-01-02`, `truck-overtaking-1pct-2027-01-02`) | [#829](https://github.com/TUBS-IVS/eqasim-bs/issues/829) |
| [Urban parking (BS inner ring, legacy)](../registry/features/urban_parking.yml) | supported | off | i/i/i | unvalidated |  |
| [VRB zone fare model (compact, sourced prices)](../registry/features/vrb_zone_fare_model.yml) | EXPERIMENTAL | ON | A/s/s | unvalidated (`vrb-zone-fares-smoke-1pct-2026-09-25`, `vrb-zone-fares-routing-surcharge-1pct-2026-09-25`) | [#430](https://github.com/TUBS-IVS/eqasim-bs/issues/430) |

## Analysis

21 stage(s), 8 in the production DAG. Datasets: `dwd_hourly_weather_00662`, `hbefa_emission_factors`, `lod2_buildings_core`, `luen_nox_annual_means_2024`, `mid2023_student_reference`, `osm_cordon_ring`, `regiostar`, `srv2023_activity_duration_reference`, `srv2023_departure_time_reference`, `srv2023_plan_structure_reference`, `srv2023_student_reference`, `srv2023_work_time_class_by_destination`, `srv2023_work_time_class_by_home_kreis`, `student_level_table`, `student_od_balance`, `target2026_work_time_class_by_kreis`, `vg250_ew`, `zensus2022_employed_by_age_kreis`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Full analysis (dashboard+MiD)](../registry/features/full_analysis.yml) | active | ON | A/s/s | unvalidated |  |
| [Indicator catalogue of urban structure, travel behaviour and climate impact (UCFL MOB-03..07)](../registry/features/indicator_catalogue.yml) | EXPERIMENTAL | off | s/-/- | unvalidated (`transit-next-day-copies-prod100-cold-20261205-2026-12-25`, `indicators-prod100-20260925-2026-12-04`, `indicators-prod100-cold-20261205-2026-12-10`, `indicators-mb18-prod100-cold-20261205-2026-12-18`, `indicators-residents-prod100-cold-20261205-2026-12-23`, `indicators-us07-network-prod100-cold-20261205-2026-12-18`, `indicators-ts06-ts04-prod100-cold-20261205-2026-12-18`, `climate-stopandgo-prod100-cold-20261205-2026-12-18`, `climate-stopandgo-v2-prod100-cold-20261205-2026-12-19`, `climate-stopandgo-cordon-prod100-cold-20261205-2026-12-19`, `climate-stopandgo-cordon-nox-prod100-cold-20261205-2026-12-21`, `climate-residents-prod100-cold-20261205-2026-12-23`) | [#728](https://github.com/TUBS-IVS/eqasim-bs/issues/728) |
| [Integerizer quality (per-cell error map)](../registry/features/integerizer_quality.yml) | active | ON | A/i/- | unvalidated |  |
| [Post-run road-traffic emissions (HBEFA)](../registry/features/post_run_emissions.yml) | EXPERIMENTAL | off | s/-/- | unvalidated (`emissions-wiring-1pct-2026-11-26`, `emissions-road-type-parity-2026-11-26`, `emissions-events-tool-wiring-1pct-2026-11-27`, `emissions-events-named-pipe-1pct-2026-12-04`, `emissions-events-averagespeed-prod100-cold-20261205-2026-12-25`, `bast-count-comparison-prod100-2026-12-08`, `emissions-network-changes-1pct-2027-01-01`) | [#688](https://github.com/TUBS-IVS/eqasim-bs/issues/688) |
| [Results page of a run - outward and modeller pages from one data package (MOB-29)](../registry/features/results_page.yml) | EXPERIMENTAL | off | s/-/- | unvalidated (`results-page-prod100-cold-20261205-2026-12-18`, `results-page-residents-prod100-cold-20261205-2026-12-23`, `climate-stopandgo-cordon-nox-prod100-cold-20261205-2026-12-21`, `climate-residents-prod100-cold-20261205-2026-12-23`, `mid-validation-rerun-prod100-cold-20261205-2026-12-18`) | [#842](https://github.com/TUBS-IVS/eqasim-bs/issues/842) |
| [SimWrapper export (8 chart + 4 map + commuter tabs)](../registry/features/simwrapper_export.yml) | active | ON | A/-/- | unvalidated |  |
| [SimWrapper Layer-1 (MATSim Java contrib)](../registry/features/simwrapper_layer1.yml) | supported | ON | A/A/A | unvalidated |  |
| [Traffic NOx concentration and home exposure by person group (GRAL pilot)](../registry/features/traffic_nox_immission.yml) | EXPERIMENTAL | off | s/-/- | unvalidated (`emissions-events-averagespeed-prod100-cold-20261205-2026-12-25`, `immission-sources-prod100-cold-20261205-2026-12-25`) | [#760](https://github.com/TUBS-IVS/eqasim-bs/issues/760) |

## Validation

7 stage(s), 6 in the production DAG. Datasets: `mid2023_reference_tables`, `regiostar`, `srv2023_primary_distance_targets`, `srv2023_work_participation`, `verbindungen`, `vg250_ew`

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Commute day state -- Phase A measurement](../registry/features/commute_day_state_measurement.yml) | active | ON | A/s/s | measured_vs_reference (`commute-day-state-phase-a-2026-09-05`, `commute-day-attribution-2026-12-15`, `commute-day-school-replay-2026-12-15`, `commute-day-habits-2026-12-15`) | [#244](https://github.com/TUBS-IVS/eqasim-bs/issues/244) |
| [Education enrollment validation](../registry/features/education_enrollment_validation.yml) | active | ON | A/s/- | unvalidated |  |
| [MiD validation report](../registry/features/mid_validation_report.yml) | active | ON | A/s/s | unvalidated |  |
| [Population validation (controls/quality/geo)](../registry/features/population_validation.yml) | active | ON | A/s/s | unvalidated (`population-check-table-i771-2026-12-22`) |  |
| [SrV primary-distance validation per Kreis](../registry/features/srv_primary_distance_validation.yml) | active | ON | A/s/s | measured_vs_reference (`srv-primary-distance-baseline-2026-09-03`, `srv-primary-distance-baseline-2026-09-04`) | [#358](https://github.com/TUBS-IVS/eqasim-bs/issues/358) |
| [VerBindungen sub-Kreis OD validation (#124)](../registry/features/verbindungen_od_validation.yml) | active | ON | A/-/- | measured_vs_reference (`verbindungen-ab-2026-07-16`) | [#124](https://github.com/TUBS-IVS/eqasim-bs/issues/124) |

## Infrastructure

6 stage(s), 6 in the production DAG. Datasets: --

| Feature | Lifecycle | Prod | Pipelines | Validation | Issue |
|---|---|---|---|---|---|
| [Own eqasim-java-bs fork (2.3.1, matsim.output e2e-green 2026-07-23 at 2.2.0)](../registry/features/eqasim_java_fork.yml) | active | ON | A/A/A | unvalidated (`matsim-e2e-2.2.0-kreis03101-2026-07-23`) |  |
| [CPU-accumulation hang watchdog for the pipeline's Java subprocesses](../registry/features/java_hang_watchdog.yml) | active | ON | A/A/A | unvalidated | [#330](https://github.com/TUBS-IVS/eqasim-bs/issues/330) |
| [MATSim output archive (run-named durable copy)](../registry/features/matsim_output_archive.yml) | active | ON | A/A/A | unvalidated |  |
| [Parallel chainsolvers](../registry/features/parallel_chainsolvers.yml) | active | ON | A/A/A | unvalidated |  |
| [Result-preserving fleet, home, validation and donor kernels](../registry/features/performance_equivalence.yml) | active | ON | A/s/s | not_applicable (`performance-equivalence-2026-09-15`) |  |
| [Resource-adaptive configuration (machine-derived budget, ceiling clamps, chainsolver shard/worker split)](../registry/features/resource_adaptive_config.yml) | active | ON | A/A/A | unvalidated (`chainsolver-worker-private-memory-2026-09-17`, `chainsolver-pool-memory-2026-09-28`, `prod100-java-heap-driver-rss-2026-11-04`) |  |
| [Run-config composition (base + per-scale overlay)](../registry/features/run_config_composition.yml) | active | ON | A/s/s | unvalidated |  |
| [Per-run resource time series (tree CPU, peak per-process RSS, RAM/swap/disk/IO, stage-tagged)](../registry/features/run_resource_recorder.yml) | active | ON | A/A/A | unvalidated | [#350](https://github.com/TUBS-IVS/eqasim-bs/issues/350) |
| [Shared stage-cache (prime-on-launch)](../registry/features/shared_stage_cache.yml) | active | ON | A/s/s | unvalidated (`cache-migration-100pct-2026-10-22`, `content-addressed-cache-acceptance-100pct-2026-10-22`) |  |
| [Tier-A/B caching (32 stages + popsim)](../registry/features/tier_ab_caching.yml) | active | ON | A/s/s | unvalidated (`cache-migration-100pct-2026-10-22`, `content-addressed-cache-acceptance-100pct-2026-10-22`) |  |

## Spatial base data

14 stage(s), 12 in the production DAG. Datasets: `alkis_buildings`, `atkis_landuse`, `osm_niedersachsen`, `regiostar`, `verbindungen`, `vg250_ew`
