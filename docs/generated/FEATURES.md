<!-- THIS FILE IS GENERATED. DO NOT EDIT MANUALLY.
     Rebuild: python -m braunschweig.documentation build
     Sources: docs/registry/** + docs/decisions/ + docs/runs/ -->

# Feature registry (generated)

One row per declaration in `docs/registry/features/`. Evidence columns
report what the checker RESOLVES, not scientific quality; `validation`
may only name run manifests (no run, no claim).

| Feature | Area | Lifecycle | Prod | mid/open/ipf | Tests | OFF byte-id | Fallback | Reference | Validation | Assessment |
|---|---|---|---|---|---|---|---|---|---|---|
| [age_aware_composition](../registry/features/age_aware_composition.yml) | population | supported | off | -/-/A | 2 | -- | marker | assumption | unvalidated | pending |
| [alkis_home_matching](../registry/features/alkis_home_matching.yml) | home | active | ON | A/A/- | 2 | -- | marker | none | unvalidated | pending |
| [building_potentials_education](../registry/features/building_potentials_education.yml) | education | active | ON | A/A/- | 4 | not claimed | marker | none | unvalidated (`childcare-2026-12-15`) | pending |
| [building_potentials_secondary](../registry/features/building_potentials_secondary.yml) | secondary | active | ON | A/i/i | 5 | -- | none | committed | measured_vs_reference (`secondary-shopping-returns-2026-12-15`) | pending |
| [building_potentials_work](../registry/features/building_potentials_work.yml) | work | active | ON | A/i/i | 2 | not claimed | none | none | unvalidated | pending |
| [car_free_speed_cap](../registry/features/car_free_speed_cap.yml) | matsim | active | ON | A/A/A | 1 | proven | none | none | unvalidated | pending |
| [carless_routing_remode](../registry/features/carless_routing_remode.yml) | matsim | active | ON | A/A/s | 1 | -- | none | none | unvalidated | pending |
| [cell_accurate_homes](../registry/features/cell_accurate_homes.yml) | home | active | ON | A/A/- | 5 | -- | marker | none | unvalidated | pending |
| [commute_day_day_preferences](../registry/features/commute_day_day_preferences.yml) | behavior | active | ON | A/-/- | 4 | not claimed | marker | none | unvalidated | owner, 2026-12-18 |
| [commute_day_state](../registry/features/commute_day_state.yml) | behavior | active | ON | A/-/- | 10 | proven | marker | committed | measured_vs_reference (`commute-day-attribution-2026-12-15`, `commute-day-school-replay-2026-12-15`, `commute-day-habits-2026-12-15`, `commute-day-state-phase-b-proof-100pct-2026-09-06-rerun`, `commute-day-state-phase-b-proof-100pct-2026-09-05`, `commute-day-state-phase-b-sensitivity-far100-2026-09-06`) | Lasse Bienzeisler with Claude (Fable 5.1), 2026-09-06 |
| [commute_day_state_measurement](../registry/features/commute_day_state_measurement.yml) | validation | active | ON | A/s/s | 10 | -- | marker | committed | measured_vs_reference (`commute-day-state-phase-a-2026-09-05`, `commute-day-attribution-2026-12-15`, `commute-day-school-replay-2026-12-15`, `commute-day-habits-2026-12-15`) | pending |
| [consistent_car_availability](../registry/features/consistent_car_availability.yml) | attributes | active | off | -/-/A | 2 | proven | marker | committed | unvalidated | pending |
| [cordon_gates](../registry/features/cordon_gates.yml) | cordon | active | ON | A/A/- | 5 | -- | marker | none | unvalidated | pending |
| [cordon_mode_balancer](../registry/features/cordon_mode_balancer.yml) | cordon | active | ON | A/A/- | 2 | -- | marker | committed | unvalidated | pending |
| [cordon_network_ring](../registry/features/cordon_network_ring.yml) | cordon | active | ON | A/A/- | 4 | proven | none | none | unvalidated | pending |
| [day_absence_employment_cells](../registry/features/day_absence_employment_cells.yml) | behavior | active | ON | A/-/- | 2 | proven | marker | committed | unvalidated (`own419-absence-by-employment-100pct-2026-12-18`) | owner, 2026-12-18 |
| [day_absence_student_cells](../registry/features/day_absence_student_cells.yml) | behavior | active | ON | A/-/- | 3 | proven | marker | committed | unvalidated | pending |
| [departure_time_model](../registry/features/departure_time_model.yml) | behavior | active | ON | A/i/- | 8 | proven | marker | committed | unvalidated | pending |
| [detour_circuity_curve](../registry/features/detour_circuity_curve.yml) | secondary | supported | off | i/i/i | 3 | proven | none | committed | unvalidated | pending |
| [diary_plan_match](../registry/features/diary_plan_match.yml) | population | active | ON | A/-/- | 27 | proven | marker | committed | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | pending |
| [driving_licence_enrichment](../registry/features/driving_licence_enrichment.yml) | attributes | active | off | -/-/A | 1 | -- | none | committed | unvalidated | pending |
| [economic_status_bayes](../registry/features/economic_status_bayes.yml) | attributes | active | off | -/-/A | 2 | proven | marker | committed | unvalidated | pending |
| [education_enrollment_validation](../registry/features/education_enrollment_validation.yml) | validation | active | ON | A/s/- | 1 | -- | marker | none | unvalidated | pending |
| [education_gravity](../registry/features/education_gravity.yml) | education | active | ON | A/A/- | 12 | not claimed | marker | committed | unvalidated (`childcare-2026-12-15`) | pending |
| [einpendler_injection](../registry/features/einpendler_injection.yml) | cordon | active | ON | A/A/- | 7 | -- | marker | none | unvalidated | pending |
| [employees_suppressed_cells](../registry/features/employees_suppressed_cells.yml) | work | active | ON | A/A/A | 2 | proven | marker | none | unvalidated | pending |
| [employment_grid_control](../registry/features/employment_grid_control.yml) | attributes | active | ON | A/s/- | 6 | proven | marker | none | unvalidated (`popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) | pending |
| [employment_margin](../registry/features/employment_margin.yml) | attributes | parked | off | -/-/i | 1 | -- | marker | none | unvalidated | pending |
| [eqasim_java_fork](../registry/features/eqasim_java_fork.yml) | infrastructure | active | ON | A/A/A | 0 | -- | none | none | unvalidated (`matsim-e2e-2.2.0-kreis03101-2026-07-23`) | pending |
| [escort_passive_from_adult](../registry/features/escort_passive_from_adult.yml) | behavior | active | ON | A/i/- | 10 | proven | marker | committed | unvalidated | pending |
| [escort_passive_joint_location](../registry/features/escort_passive_joint_location.yml) | behavior | active | ON | A/i/- | 4 | proven | marker | committed | unvalidated (`i385-passive-joint-location-smoke-03101-2026-09-11`, `i385-passive-joint-location-production-smoke-03101-2026-09-15`) | pending |
| [escort_passive_joint_surrogate](../registry/features/escort_passive_joint_surrogate.yml) | behavior | active | ON | A/i/- | 5 | proven | marker | committed | unvalidated (`i409-passive-joint-surrogate-smoke-03101-2026-09-17`) | pending |
| [escort_purpose](../registry/features/escort_purpose.yml) | behavior | active | ON | A/-/- | 5 | proven | none | committed | measured_vs_reference (`escort-AB-5pct-2026-08-11`, `escort-anchorfix-5pct-2026-08-12`) | pending |
| [explicit_w_zweck_purposes](../registry/features/explicit_w_zweck_purposes.yml) | behavior | active | ON | A/-/- | 2 | proven | marker | none | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`) | pending |
| [fine_teen_age_bands](../registry/features/fine_teen_age_bands.yml) | population | active | ON | A/A/- | 5 | proven | marker | none | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`) | pending |
| [fleet_adac_catalogue](../registry/features/fleet_adac_catalogue.yml) | fleet | active | ON | A/A/- | 2 | proven | marker | none | unvalidated | pending |
| [fleet_area_age](../registry/features/fleet_area_age.yml) | fleet | active | ON | A/A/- | 2 | not claimed | marker | committed | unvalidated (`fleet-age-holdout-2026-12-14`) | pending |
| [fleet_consistency_v2](../registry/features/fleet_consistency_v2.yml) | fleet | active | ON | A/A/- | 4 | proven | marker | committed | unvalidated | pending |
| [fleet_electric_calibration](../registry/features/fleet_electric_calibration.yml) | fleet | active | ON | A/A/- | 1 | -- | marker | committed | unvalidated | pending |
| [fleet_euro_variant_exchange](../registry/features/fleet_euro_variant_exchange.yml) | fleet | active | ON | A/A/- | 5 | proven | marker | none | unvalidated (`fleet-euro-variant-exchange-residents-2026-12-14`, `fleet-joint-age-power-euro-residents-2026-12-14`) | pending |
| [fleet_gemeinde_bev_composition_tilt](../registry/features/fleet_gemeinde_bev_composition_tilt.yml) | fleet | active | ON | A/A/- | 2 | proven | marker | committed | unvalidated | pending |
| [fleet_holder](../registry/features/fleet_holder.yml) | fleet | active | ON | A/A/- | 1 | not claimed | marker | committed | unvalidated | pending |
| [fleet_home_parking_charging](../registry/features/fleet_home_parking_charging.yml) | fleet | active | ON | A/A/- | 1 | not claimed | marker | committed | unvalidated | pending |
| [fleet_hsn_tsn_attributes](../registry/features/fleet_hsn_tsn_attributes.yml) | fleet | active | ON | A/A/- | 4 | -- | marker | none | unvalidated | pending |
| [fleet_kba_emissions](../registry/features/fleet_kba_emissions.yml) | fleet | active | ON | A/A/- | 8 | proven | marker | none | unvalidated (`fleet-kba-emissions-residents-2026-12-13`, `fleet-euro-cross-age-residents-2026-12-14`, `fleet-hbefa-candidates-residents-2026-12-14`) | pending |
| [fleet_model_age_matching](../registry/features/fleet_model_age_matching.yml) | fleet | active | ON | A/A/- | 3 | proven | marker | none | unvalidated | pending |
| [fleet_power_age_margins](../registry/features/fleet_power_age_margins.yml) | fleet | active | ON | A/A/- | 2 | proven | marker | none | unvalidated | pending |
| [fleet_power_conditioning](../registry/features/fleet_power_conditioning.yml) | fleet | active | ON | A/A/- | 1 | proven | marker | none | unvalidated (`fleet-weak-power-2026-12-14`) | pending |
| [fleet_realism_upgrade](../registry/features/fleet_realism_upgrade.yml) | fleet | active | ON | A/A/- | 13 | not claimed | marker | committed | unvalidated | merge of issue, 2026-08-17 |
| [fleet_segment_brand_mix](../registry/features/fleet_segment_brand_mix.yml) | fleet | active | ON | A/A/- | 1 | -- | marker | committed | unvalidated | pending |
| [fleet_variant_age_power](../registry/features/fleet_variant_age_power.yml) | fleet | active | ON | A/A/- | 3 | proven | marker | none | unvalidated | pending |
| [fleet_wohnmobile_age_tilt](../registry/features/fleet_wohnmobile_age_tilt.yml) | fleet | active | ON | A/A/- | 1 | proven | marker | committed | unvalidated | pending |
| [freight_analysis_exclusion](../registry/features/freight_analysis_exclusion.yml) | freight | active | ON | A/-/- | 1 | -- | marker | none | unvalidated | pending |
| [freight_assumptions](../registry/features/freight_assumptions.yml) | freight | active | ON | A/i/i | 0 | -- | none | assumption | unvalidated | pending |
| [freight_boundary_links](../registry/features/freight_boundary_links.yml) | freight | active | ON | A/i/i | 2 | -- | marker | none | unvalidated (`freight-boundary-links-prod100-2026-10-15`, `freight-boundary-links-ab-1pct-2026-10-16`, `freight-junction-west-a2-prod100-2026-10-16`, `freight-a2-east-turnaround-prod100-2026-10-23`) | pending |
| [freight_longhaul_v3](../registry/features/freight_longhaul_v3.yml) | freight | active | ON | A/-/- | 5 | not claimed | none | assumption | unvalidated (`freight-tool-jar-1pct-2026-10-21`, `bast-count-comparison-prod100-2026-12-08`) | pending |
| [full_analysis](../registry/features/full_analysis.yml) | analysis | active | ON | A/s/s | 1 | -- | none | none | unvalidated | pending |
| [gate_facility_links](../registry/features/gate_facility_links.yml) | cordon | active | ON | A/A/- | 2 | proven | marker | none | unvalidated (`freight-a2-east-turnaround-prod100-2026-10-23`, `gate-facility-links-1pct-2026-10-23`) | pending |
| [general_day_absence](../registry/features/general_day_absence.yml) | behavior | active | ON | A/-/- | 10 | proven | marker | committed | measured_vs_reference (`general-day-absence-arm0-100pct-2026-09-09`, `general-day-absence-arm1-100pct-2026-09-09`, `general-day-absence-arm2-100pct-2026-09-09`, `general-day-absence-arm3-100pct-2026-09-18`, `general-day-absence-arm4-100pct-2026-09-18`) | Lasse Bienzeisler with Claude (Fable 5.1), 2026-09-23 |
| [gravity_od](../registry/features/gravity_od.yml) | work | active | ON | A/A/A | 4 | -- | none | none | unvalidated | pending |
| [gravity_slope_by_rs7](../registry/features/gravity_slope_by_rs7.yml) | work | active | ON | A/A/A | 3 | -- | marker | none | unvalidated | pending |
| [home_closure_model](../registry/features/home_closure_model.yml) | behavior | active | ON | A/i/- | 5 | proven | marker | committed | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | pending |
| [household_fleet](../registry/features/household_fleet.yml) | fleet | active | ON | A/A/A | 1 | proven | marker | committed | unvalidated | pending |
| [household_income_distribution](../registry/features/household_income_distribution.yml) | attributes | active | off | -/-/A | 1 | proven | marker | committed | unvalidated | pending |
| [household_size_margin](../registry/features/household_size_margin.yml) | population | active | off | -/-/A | 1 | -- | none | none | unvalidated | pending |
| [household_vehicle_sharing](../registry/features/household_vehicle_sharing.yml) | fleet | experimental | off | s/-/- | 4 | not claimed | none | none | unvalidated | pending |
| [housing_tenure](../registry/features/housing_tenure.yml) | attributes | active | ON | A/A/A | 1 | -- | marker | committed | unvalidated (`popsim-ladder-tenure-2026-11-18`) | pending |
| [income_aware_cars](../registry/features/income_aware_cars.yml) | attributes | active | off | -/-/A | 1 | proven | marker | committed | unvalidated | pending |
| [income_spatial_tilt](../registry/features/income_spatial_tilt.yml) | population | active | off | i/i/- | 3 | proven | marker | none | unvalidated | pending |
| [incommuter_donor_demographics](../registry/features/incommuter_donor_demographics.yml) | cordon | active | ON | A/A/- | 2 | not claimed | marker | none | unvalidated (`incommuter-donor-smoke-2026-09-14`, `incommuter-donor-pr-integration-2026-09-15`) | pending |
| [incommuter_gate_time_network](../registry/features/incommuter_gate_time_network.yml) | cordon | active | ON | A/i/- | 3 | proven | marker | none | unvalidated (`incommuter-homes-2026-12-16`) | pending |
| [incommuter_home_choice](../registry/features/incommuter_home_choice.yml) | cordon | active | ON | A/i/- | 4 | proven | marker | committed | unvalidated (`incommuter-homes-2026-12-16`) | pending |
| [incommuter_time_chronology](../registry/features/incommuter_time_chronology.yml) | cordon | active | ON | A/A/- | 3 | proven | marker | none | unvalidated (`incommuter-donor-smoke-2026-09-14`, `incommuter-donor-pr-integration-2026-09-15`) | pending |
| [indicator_catalogue](../registry/features/indicator_catalogue.yml) | analysis | experimental | off | s/-/- | 6 | not claimed | marker | none | unvalidated (`indicators-prod100-20260925-2026-12-04`, `indicators-prod100-cold-20261205-2026-12-10`) | pending |
| [initial_mode_choice](../registry/features/initial_mode_choice.yml) | matsim | active | ON | A/A/A | 2 | -- | marker | none | unvalidated | pending |
| [integerizer_quality](../registry/features/integerizer_quality.yml) | analysis | active | ON | A/s/- | 1 | -- | marker | none | unvalidated | pending |
| [ipf_synthesis_legacy](../registry/features/ipf_synthesis_legacy.yml) | population | supported | off | -/-/A | 4 | -- | marker | none | unvalidated | pending |
| [java_hang_watchdog](../registry/features/java_hang_watchdog.yml) | infrastructure | active | ON | A/A/A | 2 | proven | marker | none | unvalidated | pending |
| [joint_age_size_margin](../registry/features/joint_age_size_margin.yml) | population | supported | off | -/-/A | 1 | -- | none | none | unvalidated | pending |
| [kreis_income_control](../registry/features/kreis_income_control.yml) | attributes | active | off | i/i/- | 2 | proven | marker | committed | unvalidated | pending |
| [large_facility_access_links](../registry/features/large_facility_access_links.yml) | matsim | active | ON | A/A/A | 3 | not claimed | marker | none | unvalidated (`i465-large-facility-access-1pct-2026-10-23`) | pending |
| [leisure_unspecified_subtype](../registry/features/leisure_unspecified_subtype.yml) | secondary | active | ON | A/-/- | 6 | not claimed | marker | committed | unvalidated | pending |
| [lod2_height_volume_typing](../registry/features/lod2_height_volume_typing.yml) | home | active | ON | A/A/A | 3 | -- | marker | none | unvalidated | pending |
| [loop_trips_non_motorised](../registry/features/loop_trips_non_motorised.yml) | matsim | active | ON | A/A/A | 2 | proven | none | none | unvalidated (`i679-stroll-loops-ab-1pct-2026-11-25`) | pending |
| [matsim_output_archive](../registry/features/matsim_output_archive.yml) | infrastructure | active | ON | A/A/A | 1 | -- | marker | none | unvalidated | pending |
| [mid_passenger_availability](../registry/features/mid_passenger_availability.yml) | attributes | active | ON | A/-/- | 7 | proven | marker | assumption | unvalidated (`smoke-mid-passenger-availability-2026-09-15`) | Independent Sol implementation and integration reviews, 2026-09-15 |
| [mid_validation_report](../registry/features/mid_validation_report.yml) | validation | active | ON | A/s/s | 1 | -- | none | committed | unvalidated | pending |
| [minor_child_family_controls](../registry/features/minor_child_family_controls.yml) | population | active | ON | A/-/- | 4 | proven | marker | none | unvalidated (`popsim-ladder-inputs-b-2026-11-19`) | pending |
| [mode_choice](../registry/features/mode_choice.yml) | matsim | supported | off | i/i/i | 0 | -- | none | none | unvalidated | pending |
| [no_answer_codes_excluded](../registry/features/no_answer_codes_excluded.yml) | secondary | active | ON | A/-/- | 5 | proven | marker | committed | unvalidated | pending |
| [osm_road_enrichment](../registry/features/osm_road_enrichment.yml) | matsim | active | ON | A/A/A | 16 | proven | marker | assumption | unvalidated | pending |
| [outside_tour_modes](../registry/features/outside_tour_modes.yml) | cordon | active | ON | A/-/- | 9 | proven | marker | committed | unvalidated (`srv-reference-weight-2026-12-15`, `i453-i443-ab-1pct-2026-10-16`) | pending |
| [overnight_open_day_end](../registry/features/overnight_open_day_end.yml) | behavior | active | ON | A/-/- | 7 | proven | marker | committed | measured_vs_reference (`i694-overnight-open-end-smoke-1pct-2026-11-27`) | pending |
| [ownership_grid_1km](../registry/features/ownership_grid_1km.yml) | population | active | ON | A/-/- | 6 | proven | marker | committed | unvalidated (`smoke-ownership-grid-03101-2026-08-19`, `100pct-allfeat-i240-2026-08-20`, `popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) | pending |
| [parallel_chainsolvers](../registry/features/parallel_chainsolvers.yml) | infrastructure | active | ON | A/A/A | 5 | -- | marker | none | unvalidated | pending |
| [parking_cost_zones](../registry/features/parking_cost_zones.yml) | matsim | experimental | ON | A/A/- | 36 | proven | marker | committed | unvalidated (`parking-zones-smoke-zgb-1pct-2026-09-30`, `parking-v3-arms-2026-10-15`) | pending |
| [participation_universe_controls](../registry/features/participation_universe_controls.yml) | attributes | active | ON | A/i/- | 31 | proven | marker | committed | measured_vs_reference (`own-work-weekday-100pct-2026-12-16`, `own-work-four-status-100pct-2026-12-16`, `own-work-by-status-100pct-2026-12-15`, `srv-reference-weight-2026-12-15`, `participation-universe-controls-arm4-100pct-2026-09-08`) | Claude (Fable 5.1) subagent-driven task reviews plus one whole-branch review, 2026-09-07; the whole-branch review found the census age-column defect that would have aborted the arm-4 run, so the review is load-bearing evidence and not a formality. User sign-off outstanding., None |
| [per_band_commute_friction](../registry/features/per_band_commute_friction.yml) | work | supported | off | i/i/i | 1 | proven | marker | committed | unvalidated | pending |
| [performance_equivalence](../registry/features/performance_equivalence.yml) | infrastructure | active | ON | A/s/s | 7 | proven | marker | none | not_applicable (`performance-equivalence-2026-09-15`) | pending |
| [placement_income_l2](../registry/features/placement_income_l2.yml) | attributes | active | ON | A/A/- | 4 | proven | marker | committed | measured_vs_reference (`placement-income-l2-gate-2026-07-18`) | pending |
| [plan_feasibility_check](../registry/features/plan_feasibility_check.yml) | matsim | active | ON | A/A/A | 7 | -- | marker | assumption | unvalidated (`i453-i443-ab-1pct-2026-10-16`, `i465-wpe-smoke-1pct-2026-10-23`, `i576-plan-check-split-prod100-2026-11-06`) | pending |
| [popsim_data_dictionary](../registry/features/popsim_data_dictionary.yml) | population | active | off | A/s/- | 1 | -- | none | none | not_applicable (`popsim-data-dictionary-identity-2026-11-16`) | pending |
| [popsim_method](../registry/features/popsim_method.yml) | population | active | ON | A/A/- | 4 | -- | none | none | measured_vs_reference (`synth-100pct-2.2.0-2026-07-23`, `popsim-batch-diagnostics-prod100-20261031-2026-11-16`, `popsim-ladder-baseline-2026-11-16`, `popsim-ladder-arm1-2026-11-17`, `popsim-ladder-arm2-2026-11-17`, `popsim-ladder-arm3-2026-11-18`, `popsim-full-rerun-20261120`, `popsim-bs3-release-2026-11-25`) | pending |
| [population_validation](../registry/features/population_validation.yml) | validation | active | ON | A/s/s | 1 | -- | marker | none | unvalidated | pending |
| [portal_trips](../registry/features/portal_trips.yml) | cordon | active | ON | A/-/- | 29 | proven | marker | none | unvalidated (`portal-trips-ab-1pct-2026-10-09`, `i465-wpe-smoke-1pct-2026-10-23`, `i574-portal-replay-prod100-2026-11-06`) | pending |
| [post_run_emissions](../registry/features/post_run_emissions.yml) | analysis | experimental | off | s/-/- | 11 | -- | marker | none | unvalidated (`emissions-wiring-1pct-2026-11-26`, `emissions-road-type-parity-2026-11-26`, `emissions-events-tool-wiring-1pct-2026-11-27`, `emissions-events-named-pipe-1pct-2026-12-04`, `bast-count-comparison-prod100-2026-12-08`) | pending |
| [primary_location_far_class_rank](../registry/features/primary_location_far_class_rank.yml) | work | active | ON | A/A/A | 2 | proven | marker | none | unvalidated (`i465-primary-assignment-measure-1pct-2026-10-23`) | pending |
| [pt_subscription_conditioned](../registry/features/pt_subscription_conditioned.yml) | attributes | active | off | -/-/A | 1 | -- | marker | committed | unvalidated | pending |
| [pt_ticket_group_kreis_control](../registry/features/pt_ticket_group_kreis_control.yml) | attributes | active | ON | A/-/- | 6 | not claimed | marker | committed | unvalidated (`smoke-control-fit-03101-2026-08-19`, `smoke-control-fit-03101-v2-2026-08-19`, `smoke-pt-never-group-03101-off-2026-08-21`, `smoke-pt-never-group-03101-on-2026-08-21`) | pending |
| [purpose_main_fold_code_10](../registry/features/purpose_main_fold_code_10.yml) | behavior | active | ON | A/i/- | 8 | proven | marker | committed | unvalidated | pending |
| [qsim_departures_yield](../registry/features/qsim_departures_yield.yml) | matsim | active | ON | A/A/A | 2 | not claimed | none | none | unvalidated (`i465-large-facility-access-1pct-2026-10-23`) | pending |
| [rbw_leg_convention](../registry/features/rbw_leg_convention.yml) | behavior | active | ON | A/i/- | 4 | proven | marker | committed | measured_vs_reference (`plan-structure-fix-arm3-100pct-2026-09-07`) | pending |
| [reactivated_person_attributes](../registry/features/reactivated_person_attributes.yml) | attributes | active | off | -/-/A | 3 | proven | marker | committed | unvalidated | pending |
| [regular_work_locations](../registry/features/regular_work_locations.yml) | attributes | active | ON | A/-/- | 10 | proven | marker | none | unvalidated (`regular-work-locations-prod100-20261210`) | pending |
| [resource_adaptive_config](../registry/features/resource_adaptive_config.yml) | infrastructure | active | ON | A/A/A | 22 | not claimed | marker | none | unvalidated (`chainsolver-worker-private-memory-2026-09-17`, `chainsolver-pool-memory-2026-09-28`, `prod100-java-heap-driver-rss-2026-11-04`) | pending |
| [run_config_composition](../registry/features/run_config_composition.yml) | infrastructure | active | ON | A/s/s | 2 | -- | none | none | unvalidated | pending |
| [run_resource_recorder](../registry/features/run_resource_recorder.yml) | infrastructure | active | ON | A/A/A | 7 | proven | marker | none | unvalidated | pending |
| [secondary_chain_repair](../registry/features/secondary_chain_repair.yml) | secondary | active | ON | A/-/- | 2 | proven | marker | committed | measured_vs_reference (`secondary-chain-repair-2026-12-16`, `secondary-chain-repair-mixed-chains-2026-12-17`) | pending |
| [secondary_distance_by_purpose](../registry/features/secondary_distance_by_purpose.yml) | secondary | active | ON | A/i/i | 6 | proven | none | committed | measured_vs_reference (`secondary-shopping-returns-2026-12-15`, `secondary-fixed-anchors-2026-12-16`, `secondary-distance-layers-2026-12-16`) | pending |
| [secondary_distance_class_refinement](../registry/features/secondary_distance_class_refinement.yml) | secondary | active | ON | A/-/- | 3 | proven | marker | committed | measured_vs_reference (`secondary-distance-class-refinement-2026-12-18`) | pending |
| [secondary_loop_zero_displacement](../registry/features/secondary_loop_zero_displacement.yml) | secondary | active | ON | A/-/- | 12 | proven | marker | committed | unvalidated (`i679-stroll-loops-ab-1pct-2026-11-25`) | pending |
| [secondary_mid_weekday_universe](../registry/features/secondary_mid_weekday_universe.yml) | secondary | active | ON | A/-/- | 7 | proven | marker | committed | unvalidated | pending |
| [secondary_srv_location_types](../registry/features/secondary_srv_location_types.yml) | secondary | active | ON | A/-/- | 5 | proven | marker | committed | measured_vs_reference (`srv262-AB-5pct-2026-08-12`) | pending |
| [sector_aware_attraction_tilt](../registry/features/sector_aware_attraction_tilt.yml) | work | parked | off | i/i/i | 1 | -- | none | none | measured_vs_reference (`sector-aware-ab-2026-07-15`) | pending |
| [sex_aware_couples](../registry/features/sex_aware_couples.yml) | population | supported | off | -/-/A | 1 | proven | none | assumption | unvalidated | pending |
| [shared_stage_cache](../registry/features/shared_stage_cache.yml) | infrastructure | active | ON | A/s/s | 5 | -- | marker | none | unvalidated (`cache-migration-100pct-2026-10-22`, `content-addressed-cache-acceptance-100pct-2026-10-22`) | pending |
| [shift_days](../registry/features/shift_days.yml) | attributes | active | ON | A/i/- | 14 | proven | marker | committed | unvalidated (`shift-site-matching-2026-12-15`, `shift-days-round-two-prod100-2026-12-11`, `incommuter-night-days-1pct-2026-12-11`) | pending |
| [simwrapper_export](../registry/features/simwrapper_export.yml) | analysis | active | ON | A/-/- | 5 | not claimed | marker | none | unvalidated | pending |
| [simwrapper_layer1](../registry/features/simwrapper_layer1.yml) | analysis | supported | ON | A/A/A | 1 | not claimed | none | none | unvalidated | pending |
| [srv_participation_controls](../registry/features/srv_participation_controls.yml) | attributes | active | ON | A/i/- | 8 | proven | none | committed | unvalidated | pending |
| [srv_primary_distance_validation](../registry/features/srv_primary_distance_validation.yml) | validation | active | ON | A/s/s | 5 | -- | marker | committed | measured_vs_reference (`srv-primary-distance-baseline-2026-09-03`, `srv-primary-distance-baseline-2026-09-04`) | Lasse Bienzeisler with Claude (Fable 5.1), 2026-09-05 |
| [student_flows](../registry/features/student_flows.yml) | education | active | ON | A/A/- | 11 | proven | marker | assumption | unvalidated | pending |
| [student_incommuters](../registry/features/student_incommuters.yml) | cordon | active | ON | A/A/- | 3 | proven | marker | none | unvalidated | pending |
| [svb_wohn_work_production_mass](../registry/features/svb_wohn_work_production_mass.yml) | work | parked | off | i/i/i | 1 | proven | marker | none | measured_vs_reference (`verbindungen-ab-2026-07-16`) | pending |
| [taz_work_location_choice](../registry/features/taz_work_location_choice.yml) | work | parked | off | i/i/i | 3 | proven | none | committed | unvalidated | pending |
| [tier3_kreis_controls](../registry/features/tier3_kreis_controls.yml) | attributes | active | ON | A/i/- | 5 | -- | none | committed | unvalidated (`popsim-school-age-100pct-2026-12-15`, `popsim-input-consistency-2026-11-18`, `popsim-ladder-inputs-a-2026-11-18`) | pending |
| [tier_ab_caching](../registry/features/tier_ab_caching.yml) | infrastructure | active | ON | A/s/s | 5 | -- | none | none | unvalidated (`cache-migration-100pct-2026-10-22`, `content-addressed-cache-acceptance-100pct-2026-10-22`) | pending |
| [transit_next_day](../registry/features/transit_next_day.yml) | matsim | active | ON | A/A/A | 3 | proven | marker | assumption | unvalidated (`i465-wpe-smoke-1pct-2026-10-23`) | pending |
| [urban_parking](../registry/features/urban_parking.yml) | matsim | supported | off | i/i/i | 5 | -- | none | none | unvalidated | pending |
| [verbindungen_anchor](../registry/features/verbindungen_anchor.yml) | work | active | ON | A/A/A | 1 | proven | none | committed | measured_vs_reference (`anchor-holdout-2026-07-17`) | pending |
| [verbindungen_external_destinations](../registry/features/verbindungen_external_destinations.yml) | work | active | ON | A/-/- | 1 | proven | marker | committed | measured_vs_reference (`i419-verbindungen-external-destinations-100pct-2026-12-18`, `i419-verbindungen-external-destinations-rank-100pct-2026-12-18`) | owner, 2026-12-18 |
| [verbindungen_od_validation](../registry/features/verbindungen_od_validation.yml) | validation | active | ON | A/-/- | 2 | -- | none | none | measured_vs_reference (`verbindungen-ab-2026-07-16`) | pending |
| [vrb_zone_fare_model](../registry/features/vrb_zone_fare_model.yml) | matsim | experimental | ON | A/s/s | 8 | proven | marker | committed | unvalidated (`vrb-zone-fares-smoke-1pct-2026-09-25`, `vrb-zone-fares-routing-surcharge-1pct-2026-09-25`) | pending |
| [w_zwd_codeplan_sentinels](../registry/features/w_zwd_codeplan_sentinels.yml) | secondary | active | ON | A/-/- | 5 | proven | marker | committed | unvalidated | pending |
| [workplace_weights_2025](../registry/features/workplace_weights_2025.yml) | work | experimental | ON | A/-/- | 2 | -- | marker | none | unvalidated | pending |
