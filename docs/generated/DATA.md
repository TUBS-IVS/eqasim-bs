<!-- THIS FILE IS GENERATED. DO NOT EDIT MANUALLY.
     Rebuild: python -m braunschweig.documentation build
     Sources: docs/registry/** + docs/decisions/ + docs/runs/ -->

# Data registry (generated)

One row per dataset record in `docs/registry/data/`. `Required for` uses
S=synthesis, M=matsim, P=production (r=required, o=optional, -=not needed).
Restricted datasets are never committed or redistributed.

| Dataset | Roles | Acquisition | Destination (eqasim-data/...) | Required S/M/P | Restricted |
|---|---|---|---|---|---|
| [adac_catalogue](../registry/data/adac_catalogue.yml) | derived_input | derived (`scripts/build_adac_catalogue.py`) | `data/braunschweig/kba/derived/adac_catalogue.json` | o/-/r | YES |
| [adult_education_venues](../registry/data/adult_education_venues.yml) | reference_table | committed (`scripts/extract_adult_education_venues.py`) | `data/braunschweig/adult_education/adult_education_venues.csv` | -/-/r | no |
| [alkis_buildings](../registry/data/alkis_buildings.yml) | spatial_input | manual_download (`scripts/preprocess_alkis_landuse.py`) | `data/braunschweig/buildings/gebaeude-ni.zip -> braunschweig/preprocessed/alkis_buildings.parquet` | r/-/r | no |
| [atkis_landuse](../registry/data/atkis_landuse.yml) | spatial_input | manual_download (`scripts/preprocess_alkis_landuse.py`) | `data/braunschweig/landuse/FS_LN_03_NI_260101.zip -> braunschweig/preprocessed/landuse.parquet` | r/-/r | no |
| [ba_gemband](../registry/data/ba_gemband.yml) | control, reference_table | manual_download | `data/braunschweig/gemband-dlk-0-202506-xlsx.xlsx` | o/-/o | no |
| [ba_pendler_detailed](../registry/data/ba_pendler_detailed.yml) | calibration_target | auto_script (`scripts/download_ba_pendler_detailed.py`) | `data/braunschweig/ (per-export file name)` | -/-/- | no |
| [ba_pendler_gemeinden_zgb_2025](../registry/data/ba_pendler_gemeinden_zgb_2025.yml) | validation_reference | manual_download | `data/braunschweig/statistik_pendler_20261218152443.csv` | -/-/- | no |
| [ba_pendleratlas](../registry/data/ba_pendleratlas.yml) | calibration_target, control | manual_download | `data/braunschweig/statistik_pendler_2026042493412.csv (+ ...93430.csv)` | r/-/r | no |
| [bast_permanent_counts_2024](../registry/data/bast_permanent_counts_2024.yml) | validation_reference | manual_download | `data/braunschweig/counts/bast_dz_2024_study_area.csv` | -/-/- | no |
| [bisko_wtw_factors_2024](../registry/data/bisko_wtw_factors_2024.yml) | reference_table | committed | `data/braunschweig/climate/bisko_wtw_factors_2024.csv` | -/-/- | no |
| [blended_kreis_targets](../registry/data/blended_kreis_targets.yml) | control, calibration_target | derived | `data/braunschweig/targets/target2026_*.csv` | o/-/o | no |
| [bosserhof_mappings](../registry/data/bosserhof_mappings.yml) | reference_table | committed | `data/braunschweig/buildings/bosserhof_class_to_{purpose,location_category}.csv` | o/-/r | no |
| [building_activity_potentials](../registry/data/building_activity_potentials.yml) | derived_input | derived | `data/braunschweig/buildings/building_activity_potentials.parquet` | o/-/- | no |
| [building_potential_corrections_2025](../registry/data/building_potential_corrections_2025.yml) | derived_input, spatial_input | committed (`scripts/prepare_building_potentials_2025.py`) | `data/braunschweig/buildings/corrections_2025/` | o/-/- | no |
| [building_potentials_2025c](../registry/data/building_potentials_2025c.yml) | derived_input, spatial_input | derived (`scripts/prepare_building_potentials_2025.py`) | `data/braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg` | r/-/r | YES |
| [building_potentials_redistribution](../registry/data/building_potentials_redistribution.yml) | derived_input, spatial_input | derived | `data/braunschweig/buildings/08_redistribution.gpkg` | o/-/r | no |
| [building_potentials_workplaces_2025](../registry/data/building_potentials_workplaces_2025.yml) | derived_input, spatial_input | derived (`scripts/prepare_workplace_potentials.py`) | `data/braunschweig/buildings/releases/<release_id>/workplace_potentials.gpkg` | -/-/- | no |
| [buildings_with_households](../registry/data/buildings_with_households.yml) | derived_input | derived | `data/braunschweig/popsim/buildings/buildings_with_households_zgb.parquet` | o/-/o | no |
| [che_student_origins](../registry/data/che_student_origins.yml) | reference_table | manual_download (`scripts/seed_che_student_origins.py`) | `data/braunschweig/schools/che_student_origins_ws2022_23.csv` | o/-/o | no |
| [clc_backbone](../registry/data/clc_backbone.yml) | spatial_input | manual_download | `data/ (user-provided)` | o/-/o | no |
| [cleancensus_kreis_controls](../registry/data/cleancensus_kreis_controls.yml) | control | derived | `data/braunschweig/popsim/kreis_controls/` | o/-/r | no |
| [copernicus_landuse_100m](../registry/data/copernicus_landuse_100m.yml) | derived_input | derived | `data/braunschweig/preprocessed/inspire_landuse.parquet` | -/-/- | no |
| [destatis_population_kreis](../registry/data/destatis_population_kreis.yml) | control | manual_download | `data/braunschweig/12411-0018_de.csv` | r/-/o | no |
| [detour_circuity_params](../registry/data/detour_circuity_params.yml) | calibration_target | committed | `data/braunschweig/calibration/detour_circuity_params.csv` | o/-/o | no |
| [education_role_mix](../registry/data/education_role_mix.yml) | reference_table | committed (`scripts/measure_education_role_mix.py`) | `data/braunschweig/calibration/education_role_mix_2026-12-07/role_mix_18_29_by_kreis.csv` | r/-/r | no |
| [entd_2008](../registry/data/entd_2008.yml) | donor | manual_download | `data/entd_2008/{Q_individu,Q_tcm_individu,Q_menage,Q_tcm_menage_0,K_deploc}.csv` | r/-/- | no |
| [etr2025_employed_by_kreis](../registry/data/etr2025_employed_by_kreis.yml) | reference_table | manual_download | `data/braunschweig/svb/etr2025_employed_by_kreis.csv` | -/-/o | no |
| [external_regional_rail_single_fares_2026](../registry/data/external_regional_rail_single_fares_2026.yml) | reference_table, assumption_basis | derived (`scripts/normalize_external_rail_single_fares.py`) | `docs/data/external-regional-rail-single-fares-2026.json` | -/o/r | no |
| [fleet_emissions](../registry/data/fleet_emissions.yml) | derived_input | derived (`scripts/build_fleet_emissions.py`) | `data/braunschweig/kba/derived/fleet_emissions.json` | o/-/r | YES |
| [fleet_model_age](../registry/data/fleet_model_age.yml) | derived_input, calibration_target | derived (`scripts/build_fleet_variant_power.py`) | `data/braunschweig/kba/derived/fleet_model_age.json` | o/-/r | YES |
| [fleet_variant_power](../registry/data/fleet_variant_power.yml) | derived_input, calibration_target | derived (`scripts/build_fleet_variant_power.py`) | `data/braunschweig/kba/derived/fleet_variant_power.json` | o/-/o | YES |
| [genesis_svb_residence](../registry/data/genesis_svb_residence.yml) | control | manual_download | `data/braunschweig/13111-06-02-4.xlsx` | r/-/o | no |
| [genesis_svb_workplace](../registry/data/genesis_svb_workplace.yml) | control | manual_download | `data/braunschweig/13111-01-03-5.xlsx` | r/-/r | no |
| [german_wide_freight_v3](../registry/data/german_wide_freight_v3.yml) | supply_input, network, assumption_basis | auto_script (`scripts/download_german_wide_freight.py`) | `data/braunschweig/freight/german-wide-freight-v3/` | -/r/r | no |
| [gtfs_feed](../registry/data/gtfs_feed.yml) | supply_input | manual_download | `data/gtfs_cordon/de_full_2026-06-02.zip` | -/r/r | no |
| [hbefa_emission_factors](../registry/data/hbefa_emission_factors.yml) | reference_table | restricted_delivery | `No fixed path. The four files are named by the config keys hbefa_cold_average_path,
hbefa_warm_average_path, hbefa_cold_detailed_path and hbefa_warm_detailed_path, which have no default
(stage braunschweig.data.hbefa). Keep the files outside the repository or under the gitignored
; never commit them. Convention since 2026-12-10: the HBEFA 5.1 client in
hbefa51/client/, raw exports in hbefa51/exports/ (gitignored by *).
Since 2026-12-17: the four converted tables and the two conversion reports in
hbefa51/matsim_tables/ (EFA_HOT_vehcat_hbefa51_2024_average.csv,
EFA_HOT_subsegm_hbefa51_2024_detailed.csv, EFA_ColdStart_vehcat_hbefa51_2024_average.csv,
EFA_ColdStart_subsegm_hbefa51_2024_detailed.csv); the institute copy of the same files in
X:\projekte\02_laufend\ZKfN - Urban Climate Future Lab (UCFL)\04_Bearbeitung\Emissionen_HBEFA51\matsim_tabellen\
and of the raw exports in X:\ivs\14_Daten\HBEFA\HBEFA_5.1\exports_roh\ (X: = \\ad.tu-bs.de\share\ivs\data).
Both copies are compared by sha256 after every copy. Never copy them onto the run server outside a run, and
never to project partners (licensing).
` | -/-/o | YES |
| [hsn_tsn_lookup](../registry/data/hsn_tsn_lookup.yml) | derived_input | scrape (`scripts/scrape_hsn_tsn.py`) | `data/braunschweig/kba/hsn_tsn_lookup.csv` | o/-/r | no |
| [incommuter_origin_weights](../registry/data/incommuter_origin_weights.yml) | derived_input | derived (`scripts/build_incommuter_origin_weights.py`) | `data/braunschweig/pendler/incommuter_origin_weights_2024.csv` | r/-/r | no |
| [inkar_household_income](../registry/data/inkar_household_income.yml) | control, reference_table | manual_download | `data/braunschweig/E_Haushaltseinkommen.xls` | r/-/r | no |
| [inkar_indicators](../registry/data/inkar_indicators.yml) | reference_table | manual_download | `data/braunschweig/E_*.xls` | o/-/o | no |
| [kba_fe4_licences](../registry/data/kba_fe4_licences.yml) | reference_table | manual_download | `data/germany/fe4_2024.xlsx` | o/-/- | no |
| [kba_fleet_derived](../registry/data/kba_fleet_derived.yml) | reference_table, calibration_target | committed (`scripts/extract_kba_fleet.py`) | `data/braunschweig/kba/derived/*.csv` | o/-/r | no |
| [kba_fz_registrations](../registry/data/kba_fz_registrations.yml) | reference_table | manual_download (`scripts/extract_kba_fleet.py`) | `data/braunschweig/kba/{fz27_202501.xlsx,fz12_2025.xlsx,raw/}` | o/-/o | no |
| [kba_private_cars_per_household](../registry/data/kba_private_cars_per_household.yml) | derived_input | derived (`scripts/build_private_cars_per_household.py`) | `data/braunschweig/kba/derived/kba_private_cars_per_household.csv` | o/-/o | no |
| [kba_wohnmobile_holder_age](../registry/data/kba_wohnmobile_holder_age.yml) | reference_table | committed (`scripts/extract_kba_fleet.py`) | `data/braunschweig/kba/derived/kba_wohnmobile_holder_age.csv` | o/-/r | no |
| [kita_capacity_evidence](../registry/data/kita_capacity_evidence.yml) | supply_input | committed | `data/braunschweig/schools/kita_capacity_evidence.csv` | -/-/r | no |
| [kita_group_sizes](../registry/data/kita_group_sizes.yml) | supply_input | committed | `data/braunschweig/schools/kita_group_sizes.csv` | -/-/r | no |
| [kita_site_supplements](../registry/data/kita_site_supplements.yml) | supply_input | committed | `data/braunschweig/schools/kita_site_supplements.csv` | -/-/r | no |
| [lod2_heights](../registry/data/lod2_heights.yml) | spatial_input | auto_script (`scripts/preprocess_lod2_heights.py`) | `data/braunschweig/preprocessed/lod2_heights.parquet` | r/-/r | no |
| [lsn_bbs_share_by_age](../registry/data/lsn_bbs_share_by_age.yml) | reference_table | committed | `data/braunschweig/nds_bbs_share_by_age.csv` | o/-/o | no |
| [lsn_income_tax](../registry/data/lsn_income_tax.yml) | reference_table | auto_script (`scripts/extract_lsn_income_tax_kreis.py`) | `data/braunschweig/lsn/lsn2022_income_tax_by_kreis.csv` | -/-/- | no |
| [lsn_kitas](../registry/data/lsn_kitas.yml) | supply_input | manual_download (`scripts/extract_nds_kitas.py`) | `data/braunschweig/schools/nds_kitas_zgb.csv` | o/-/r | no |
| [lsn_population_20_29_by_kreis](../registry/data/lsn_population_20_29_by_kreis.yml) | reference_table | manual_download | `data/braunschweig/popsim/lsn_population_20_29_by_kreis.csv` | -/-/o | no |
| [lsn_schools](../registry/data/lsn_schools.yml) | supply_input | manual_download (`scripts/extract_nds_schools.py`) | `data/braunschweig/schools/nds_schools_zgb.csv` | o/-/r | no |
| [lsn_universities](../registry/data/lsn_universities.yml) | supply_input | manual_download (`scripts/seed_nds_hochschulen.py`) | `data/braunschweig/schools/nds_hochschulen.csv` | o/-/o | no |
| [lsn_university_sites](../registry/data/lsn_university_sites.yml) | supply_input, reference_table | manual_download (`scripts/seed_lsn_university_sites.py`) | `data/braunschweig/schools/lsn_university_sites.csv` | o/-/o | no |
| [mid2023_P13](../registry/data/mid2023_P13.yml) | calibration_target, validation_reference, reference_table | committed (`scripts/extract_mid_tables.py`) | `data/braunschweig/mid/mid2023_P13.csv` | o/-/o | no |
| [mid2023_P13_commute_distance_by_rs7](../registry/data/mid2023_P13_commute_distance_by_rs7.yml) | calibration_target, reference_table | committed (`scripts/extract_mid_p13_rs7.py`) | `data/braunschweig/mid/mid2023_P13_commute_distance_by_rs7.csv` | -/-/- | no |
| [mid2023_P38_regular_business_trips](../registry/data/mid2023_P38_regular_business_trips.yml) | reference_table | committed (`scripts/extract_mid_zgb_trip_tables.py`) | `data/braunschweig/mid/mid2023_P38_*_regular_business_trip_*_by_kreis.csv` | -/-/- | no |
| [mid2023_T43_school_distance_by_rs7](../registry/data/mid2023_T43_school_distance_by_rs7.yml) | calibration_target, validation_reference | committed (`scripts/seed_mid_t43_school_distance.py`) | `data/braunschweig/mid/mid2023_T43_school_distance_by_rs7.csv` | -/-/- | no |
| [mid2023_age_by_area_holder](../registry/data/mid2023_age_by_area_holder.yml) | reference_table, assumption_basis | committed (`scripts/build_mid_age_by_area_holder.py`) | `data/braunschweig/kba/derived/mid2023_age_by_area_holder.csv` | o/-/r | no |
| [mid2023_b1](../registry/data/mid2023_b1.yml) | donor, reference_table | restricted_delivery | `The B1 package lives OUTSIDE this repository, in the sibling popsimprep checkout:
  <popsimprep>/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV/MiD2023_{Haushalte,Personen,Wege,
  Autos,Etappen,Reisen,Tagesreisen}.csv
That is the default path of scripts/build_mid_age_by_segment_status.py and
scripts/build_mid_antrieb_by_status.py (override with --mid-path). The three files the popsim
donor path needs are additionally synced to
data/braunschweig/popsim/mid2023_raw/MiD2023_{Haushalte,Personen,Wege}.csv on the run
host; the Autos file is NOT synced there.
The CODEBOOK package (MiD2023_Codeplaene_B1_Standard_v1.1.xlsx, MiD2023_HandbuchZurDatennutzung.pdf)
is synced to data/braunschweig/popsim/mid2023_raw/codebook/ from
X:/ivs/14_Daten/MiD/MiD2023/MiD2023_B1_Codebook_HandbuchDatennutzung. Local-only like the
microdata; it is the authority for variable value labels and settled the W_ZWECK 13-16 labels
for issue #241 (sheet "Wege"), which had previously been inferred from MiD's own derived
variables.
` | o/-/r | YES |
| [mid2023_bikes_by_rs7_haustyp](../registry/data/mid2023_bikes_by_rs7_haustyp.yml) | control, assumption_basis | committed (`scripts/extract_mid_ownership_by_rs7_haustyp.py`) | `data/braunschweig/mid/mid2023_bikes_by_rs7_haustyp.csv` | o/-/r | no |
| [mid2023_cars_by_rs7_haustyp](../registry/data/mid2023_cars_by_rs7_haustyp.yml) | control, assumption_basis | committed (`scripts/extract_mid_ownership_by_rs7_haustyp.py`) | `data/braunschweig/mid/mid2023_cars_by_rs7_haustyp.csv` | o/-/r | no |
| [mid2023_external_worker_days](../registry/data/mid2023_external_worker_days.yml) | reference_table | committed (`scripts/extract_external_worker_days.py`) | `data/braunschweig/mid/mid2023_external_worker_days.csv` | r/-/r | no |
| [mid2023_holder](../registry/data/mid2023_holder.yml) | reference_table | committed (`scripts/build_mid_holder.py`) | `data/braunschweig/kba/derived/mid2023_holder.csv` | o/-/r | no |
| [mid2023_home_charging](../registry/data/mid2023_home_charging.yml) | reference_table | committed (`scripts/build_mid_residential_parking.py`) | `data/braunschweig/kba/derived/mid2023_home_charging.csv` | o/-/r | no |
| [mid2023_home_office_day_donors](../registry/data/mid2023_home_office_day_donors.yml) | donor | derived | `<synpp cache of braunschweig.synthesis.commute_day.home_office_donors_stage; no file>` | r/-/r | YES |
| [mid2023_license_by_sex_cohort](../registry/data/mid2023_license_by_sex_cohort.yml) | validation_reference | committed (`scripts/extract_mid_license_by_sex_cohort.py`) | `data/braunschweig/mid/mid2023_license_by_sex_cohort.csv` | -/-/o | no |
| [mid2023_mit_tables](../registry/data/mid2023_mit_tables.yml) | reference_table | manual_download (`scripts/extract_mid_income_by_size.py`) | `data/braunschweig/mid/ (mid2023_income_by_*.csv sources)` | o/-/o | no |
| [mid2023_power](../registry/data/mid2023_power.yml) | derived_input | derived (`scripts/build_mid_power.py`) | `data/braunschweig/kba/derived/mid2023_power.csv` | o/-/r | YES |
| [mid2023_reference_tables](../registry/data/mid2023_reference_tables.yml) | reference_table, validation_reference, calibration_target | committed | `data/braunschweig/mid/mid2023_*.csv` | r/-/r | no |
| [mid2023_regional_district_cars](../registry/data/mid2023_regional_district_cars.yml) | calibration_target | committed | `data/braunschweig/kba/derived/mid2023_regional_district_cars.csv` | o/-/r | no |
| [mid2023_regional_home_office](../registry/data/mid2023_regional_home_office.yml) | reference_table | committed | `data/braunschweig/mid/mid2023_regional_home_office.csv` | -/-/- | no |
| [mid2023_regional_parking_charging](../registry/data/mid2023_regional_parking_charging.yml) | calibration_target | committed | `data/braunschweig/kba/derived/mid2023_regional_parking_charging.csv` | o/-/r | no |
| [mid2023_regional_power](../registry/data/mid2023_regional_power.yml) | calibration_target | committed | `data/braunschweig/kba/derived/mid2023_regional_power.csv` | o/-/r | no |
| [mid2023_regional_report](../registry/data/mid2023_regional_report.yml) | validation_reference, calibration_target | restricted_delivery (`scripts/extract_mid_tables.py`) | `data/braunschweig/mid/ (source PDFs local-only)` | o/-/o | YES |
| [mid2023_residential_parking](../registry/data/mid2023_residential_parking.yml) | reference_table | committed (`scripts/build_mid_residential_parking.py`) | `data/braunschweig/kba/derived/mid2023_residential_parking.csv` | o/-/r | no |
| [mid2023_student_reference](../registry/data/mid2023_student_reference.yml) | reference_table, validation_reference | committed (`scripts/extract_mid_student_reference.py`) | `data/braunschweig/mid/{mid2023_student_status_by_age,mid2023_student_education_distance_mode,mid2023_student_share_20_29_by_land,mid2023_student_behaviour_seed,mid2023_student_age_sex}.csv` | -/-/o | no |
| [mid2023_w_zwd_group_reference](../registry/data/mid2023_w_zwd_group_reference.yml) | validation_reference, reference_table | committed (`scripts/extract_mid_w_zwd_groups.py`) | `data/braunschweig/mid/mid2023_w_zwd_group_reference.csv` | -/-/- | no |
| [mid2023_w_zwd_group_reference_without_loops](../registry/data/mid2023_w_zwd_group_reference_without_loops.yml) | validation_reference, reference_table | committed (`scripts/extract_mid_w_zwd_groups.py`) | `data/braunschweig/mid/mid2023_w_zwd_group_reference_without_loops.csv` | -/-/- | no |
| [mid2023_w_zweck_by_hwzweck1](../registry/data/mid2023_w_zweck_by_hwzweck1.yml) | validation_reference, reference_table | committed (`scripts/extract_mid_w_zweck_hwzweck1.py`) | `data/braunschweig/mid/mid2023_w_zweck_by_hwzweck1.csv` | -/-/- | no |
| [mid2023_workday_location](../registry/data/mid2023_workday_location.yml) | validation_reference, reference_table | committed (`scripts/extract_mid_workday_location.py`) | `data/braunschweig/mid/mid2023_workday_location_by_commute_distance.csv` | r/-/r | no |
| [mikrozensus_pendler_modes](../registry/data/mikrozensus_pendler_modes.yml) | validation_reference, calibration_target | committed | `data/braunschweig/mikrozensus/{mid2023_commute_mode_by_distance_de,mid2023_commute_distance_de,mid_mode_margin_by_bundesland,mid_distance_margin_by_bundesland}.csv` | o/-/r | no |
| [mikrozensus_school_distance](../registry/data/mikrozensus_school_distance.yml) | calibration_target | auto_script (`scripts/seed_mikrozensus_school_distance.py`) | `data/braunschweig/mikrozensus/mikrozensus2024_school*.csv` | o/-/o | no |
| [mikrozensus_shift_work_by_division](../registry/data/mikrozensus_shift_work_by_division.yml) | assumption_basis | committed | `data/braunschweig/svb/mikrozensus_shift_work_by_division.csv` | o/-/o | no |
| [osm_cordon_ring](../registry/data/osm_cordon_ring.yml) | network | derived (`scripts/clip_osm_to_cordon_ring.py`) | `data/osm/germany-latest.zgb_ring.osm.pbf (+ osm/cordon/)` | -/r/r | no |
| [osm_niedersachsen](../registry/data/osm_niedersachsen.yml) | spatial_input, network | manual_download (`scripts/preprocess_osm_pois.py`) | `data/osm/niedersachsen-latest.osm.pbf -> braunschweig/preprocessed/osm_pois.parquet` | r/r/r | no |
| [own_work_weekday_loss_factors](../registry/data/own_work_weekday_loss_factors.yml) | reference_table | committed (`scripts/measure_own_work_target_transitions.py`) | `data/braunschweig/targets/own_work_weekday_loss_factors.csv` | r/-/r | no |
| [own_work_weekday_loss_factors_apprentices](../registry/data/own_work_weekday_loss_factors_apprentices.yml) | reference_table | committed (`scripts/measure_own_work_target_transitions.py`) | `data/braunschweig/targets/own_work_weekday_loss_factors_apprentices.csv` | r/-/r | no |
| [parking_coverage_register_2026](../registry/data/parking_coverage_register_2026.yml) | assumption_basis, reference_table | committed | `data/braunschweig/parking/parking_coverage_register_2026.csv` | -/r/r | no |
| [parking_garage_decay_calibration_2026](../registry/data/parking_garage_decay_calibration_2026.yml) | derived_input, calibration_target | derived (`scripts/parking/calibrate_garage_decay.py`) | `data/braunschweig/parking/parking_garage_decay_calibration_2026.csv` | -/-/o | no |
| [parking_garages_2026](../registry/data/parking_garages_2026.yml) | supply_input, reference_table | derived (`scripts/curation/parking_zones_2026/regional_garages.py`) | `data/braunschweig/parking/parking_garages_2026.geojson` | -/r/r | YES |
| [parking_lots_osm_2026](../registry/data/parking_lots_osm_2026.yml) | supply_input | derived (`scripts/build_parking_lots_from_osm.py`) | `data/braunschweig/parking/parking_lots_osm_2026.csv` | -/r/r | no |
| [parking_owner_transcriptions_2026_10_15](../registry/data/parking_owner_transcriptions_2026_10_15.yml) | supply_input, assumption_basis | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-15/` | -/-/- | YES |
| [parking_package_nachrecherche_2026_10_14](../registry/data/parking_package_nachrecherche_2026_10_14.yml) | supply_input, assumption_basis | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-14/Parkdaten_Nachrecherche_2026-10-14.zip` | -/-/- | YES |
| [parking_package_restluecken_2026_10_14](../registry/data/parking_package_restluecken_2026_10_14.yml) | supply_input, assumption_basis | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-14/Parkdaten_Restluecken_2026-10-14.zip` | -/-/- | YES |
| [parking_package_wolfsburg_parkdaten_2026_10_01](../registry/data/parking_package_wolfsburg_parkdaten_2026_10_01.yml) | spatial_input, supply_input | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-01/Wolfsburg_Parkdaten.zip` | -/-/- | YES |
| [parking_packages_municipal_2026_10_01](../registry/data/parking_packages_municipal_2026_10_01.yml) | spatial_input, supply_input | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-01/` | -/-/- | YES |
| [parking_packages_municipal_2026_10_07](../registry/data/parking_packages_municipal_2026_10_07.yml) | spatial_input, supply_input | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-07/` | -/-/- | YES |
| [parking_packages_municipal_2026_10_08](../registry/data/parking_packages_municipal_2026_10_08.yml) | supply_input, spatial_input | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-08/` | -/-/- | YES |
| [parking_packages_municipal_2026_10_13](../registry/data/parking_packages_municipal_2026_10_13.yml) | supply_input, spatial_input | restricted_delivery | `data/braunschweig/parking/raw_sources/municipal_2026-10-13/` | -/-/- | YES |
| [parking_paid_share_2026](../registry/data/parking_paid_share_2026.yml) | derived_input | derived (`scripts/build_parking_zones_from_osm.py`) | `data/braunschweig/parking/parking_paid_share_2026.csv.gz` | -/-/- | no |
| [parking_resident_districts_2026](../registry/data/parking_resident_districts_2026.yml) | spatial_input | derived (`scripts/curation/parking_zones_2026/resident_districts.py`) | `data/braunschweig/parking/parking_resident_districts_2026.geojson` | -/r/r | YES |
| [parking_tariffs_2026](../registry/data/parking_tariffs_2026.yml) | supply_input, reference_table | committed | `data/braunschweig/parking/parking_tariffs_2026.csv` | -/r/r | no |
| [parking_zones_2026](../registry/data/parking_zones_2026.yml) | spatial_input | derived (`scripts/build_parking_zones_from_osm.py`) | `data/braunschweig/parking/parking_zones_2026.geojson` | -/r/r | YES |
| [pendlerrechnung_2024_flows](../registry/data/pendlerrechnung_2024_flows.yml) | calibration_target, derived_input | derived (`scripts/build_incommuter_origin_weights.py`) | `data/braunschweig/pendler/pendlerrechnung2024_external_flows.csv` | -/-/- | no |
| [plug_in_power_examples](../registry/data/plug_in_power_examples.yml) | derived_input | committed | `data/braunschweig/kba/derived/plug_in_power_examples.csv` | o/-/r | no |
| [plug_in_power_supplement](../registry/data/plug_in_power_supplement.yml) | derived_input | committed | `data/braunschweig/kba/derived/plug_in_power_supplement.csv` | o/-/r | no |
| [regiostar](../registry/data/regiostar.yml) | spatial_input, reference_table | auto_script (`scripts/download_regiostar.py`) | `data/regiostar/regiostar_referenzdateien_2024.xlsx` | r/-/r | no |
| [rvb_visum_taz](../registry/data/rvb_visum_taz.yml) | spatial_input | restricted_delivery (`scripts/import_rvb_verkehrszellen.py`) | `data/braunschweig/taz/rvb_verkehrszellen_epsg25832.parquet` | -/-/- | YES |
| [shift_place_types](../registry/data/shift_place_types.yml) | reference_table | committed | `data/braunschweig/svb/shift_place_types.csv` | r/-/r | no |
| [shift_place_weights](../registry/data/shift_place_weights.yml) | reference_table | committed (`scripts/estimate_shift_place_weight.py`) | `data/braunschweig/svb/shift_place_weights.csv` | r/-/r | no |
| [shift_place_weights_leave_one_out](../registry/data/shift_place_weights_leave_one_out.yml) | reference_table | committed (`scripts/estimate_shift_place_weight.py`) | `data/braunschweig/svb/shift_place_weights_leave_one_out.csv` | -/-/- | no |
| [shift_site_sectors](../registry/data/shift_site_sectors.yml) | assumption_basis | committed | `data/braunschweig/svb/shift_site_sectors.csv` | o/-/o | no |
| [shift_site_shift_shares](../registry/data/shift_site_shift_shares.yml) | assumption_basis | committed | `data/braunschweig/svb/shift_site_shift_shares.csv` | o/-/o | no |
| [srv2023_absence_by_age_band](../registry/data/srv2023_absence_by_age_band.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_absence.py`) | `data/braunschweig/srv/srv2023_absence_by_age_band.csv` | r/-/r | no |
| [srv2023_absence_by_employment](../registry/data/srv2023_absence_by_employment.yml) | reference_table | committed (`scripts/extract_srv_absence_employment.py`) | `data/braunschweig/srv/srv2023_absence_by_employment.csv` | o/-/- | no |
| [srv2023_absence_composition_by_age_band](../registry/data/srv2023_absence_composition_by_age_band.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_absence.py`) | `data/braunschweig/srv/srv2023_absence_composition_by_age_band.csv` | -/-/o | no |
| [srv2023_absence_household_by_size](../registry/data/srv2023_absence_household_by_size.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_absence.py`) | `data/braunschweig/srv/srv2023_absence_household_by_size.csv` | r/-/r | no |
| [srv2023_absence_partial_subset_size](../registry/data/srv2023_absence_partial_subset_size.yml) | reference_table | committed (`scripts/extract_srv_absence.py`) | `data/braunschweig/srv/srv2023_absence_partial_subset_size.csv` | -/-/o | no |
| [srv2023_activity_duration_reference](../registry/data/srv2023_activity_duration_reference.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_departure_times.py`) | `data/braunschweig/srv/srv2023_activity_duration_reference.csv` | o/-/r | no |
| [srv2023_city_center_parking](../registry/data/srv2023_city_center_parking.yml) | calibration_target, validation_reference | committed (`scripts/extract_srv_commute_parking.py`) | `data/braunschweig/srv/srv2023_city_center_parking.csv` | -/-/o | no |
| [srv2023_commute_parking_by_workplace_class](../registry/data/srv2023_commute_parking_by_workplace_class.yml) | calibration_target, validation_reference | committed (`scripts/extract_srv_commute_parking.py`) | `data/braunschweig/srv/srv2023_commute_parking_by_workplace_class.csv` | -/r/r | no |
| [srv2023_departure_time_reference](../registry/data/srv2023_departure_time_reference.yml) | calibration_target, validation_reference, reference_table | committed (`scripts/extract_srv_departure_times.py`) | `data/braunschweig/srv/srv2023_departure_time_reference.csv` | r/-/r | no |
| [srv2023_education_by_age](../registry/data/srv2023_education_by_age.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_participation_universe.py`) | `data/braunschweig/srv/srv2023_education_by_age_by_kreis.csv` | -/-/o | no |
| [srv2023_education_distance_by_municipality_type](../registry/data/srv2023_education_distance_by_municipality_type.yml) | validation_reference | committed (`scripts/extract_srv_education_distance_by_municipality_type.py`) | `data/braunschweig/srv/srv2023_education_distance_by_municipality_type.csv` | -/-/- | no |
| [srv2023_escort_school_level_shares](../registry/data/srv2023_escort_school_level_shares.yml) | reference_table | committed (`scripts/derive_escort_location_weights.py`) | `data/braunschweig/srv/srv2023_escort_school_level_shares.csv` | r/-/r | no |
| [srv2023_fine_purpose_reference](../registry/data/srv2023_fine_purpose_reference.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_fine_purpose_reference.py`) | `data/braunschweig/srv/srv2023_fine_purpose_reference.csv` | -/-/- | no |
| [srv2023_holder](../registry/data/srv2023_holder.yml) | reference_table | committed (`scripts/build_mid_holder.py`) | `data/braunschweig/kba/derived/srv2023_holder.json` | o/-/r | no |
| [srv2023_license_by_sex_cohort](../registry/data/srv2023_license_by_sex_cohort.yml) | validation_reference | committed (`scripts/extract_srv_kreis_tables.py`) | `data/braunschweig/srv/srv2023_car_license_by_sex_cohort_18plus_by_kreis.csv` | -/-/o | no |
| [srv2023_mode_by_distance_band](../registry/data/srv2023_mode_by_distance_band.yml) | calibration_target | committed (`scripts/extract_srv_mode_by_distance_band.py`) | `data/braunschweig/srv/srv2023_mode_by_distance_band.csv` | r/-/r | no |
| [srv2023_morning_departure_from_workplace](../registry/data/srv2023_morning_departure_from_workplace.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_work_time_classes.py`) | `data/braunschweig/srv/srv2023_morning_departure_from_workplace.csv` | r/-/r | no |
| [srv2023_outbound_commute_share](../registry/data/srv2023_outbound_commute_share.yml) | validation_reference | committed (`scripts/extract_srv_outbound_commute_share.py`) | `data/braunschweig/srv/srv2023_outbound_commute_share_by_kreis.csv` | -/-/- | no |
| [srv2023_own_work_by_status_by_kreis](../registry/data/srv2023_own_work_by_status_by_kreis.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_participation_universe.py`) | `data/braunschweig/srv/srv2023_own_work_by_status_by_kreis.csv` | -/-/o | no |
| [srv2023_participation](../registry/data/srv2023_participation.yml) | control, reference_table | committed (`scripts/build_srv_participation_aggregate.py`) | `data/braunschweig/srv/srv2023_participation_by_kreis.csv` | o/-/o | no |
| [srv2023_plan_structure_reference](../registry/data/srv2023_plan_structure_reference.yml) | validation_reference | committed (`scripts/extract_srv_plan_structure.py`) | `data/braunschweig/srv/srv2023_plan_structure_reference.csv` | -/-/r | no |
| [srv2023_primary_distance_targets](../registry/data/srv2023_primary_distance_targets.yml) | calibration_target, validation_reference | committed (`scripts/extract_srv_primary_distance_targets.py`) | `data/braunschweig/srv/srv2023_commute_distance_by_kreis.csv` | -/-/r | no |
| [srv2023_raw](../registry/data/srv2023_raw.yml) | calibration_target, validation_reference | restricted_delivery (`scripts/derive_srv_location_types.py`) | `data/braunschweig/srv/srv2023_raw/SrV2023_{Personen,Wege,Haushalte}.csv and the
add-on modules SrV2023_Personen_Zusatz_{Braunschweig,RGB}.csv, codebook in
srv2023_raw/codebook/ (local-only, like the MiD B1 package; see mid2023_b1)
` | -/-/o | YES |
| [srv2023_reference_tables](../registry/data/srv2023_reference_tables.yml) | control, calibration_target, validation_reference | committed | `data/braunschweig/srv/srv2023_*.csv` | o/-/r | no |
| [srv2023_residential_parking](../registry/data/srv2023_residential_parking.yml) | reference_table | committed (`scripts/build_mid_residential_parking.py`) | `data/braunschweig/kba/derived/srv2023_residential_parking.json` | o/-/r | no |
| [srv2023_school_weight_factors](../registry/data/srv2023_school_weight_factors.yml) | reference_table | committed (`scripts/build_srv_school_weight.py`) | `data/braunschweig/srv/srv2023_school_weight_factors.csv` | -/-/o | no |
| [srv2023_secondary_destination_shares](../registry/data/srv2023_secondary_destination_shares.yml) | calibration_target | committed (`scripts/extract_srv_secondary_destinations.py`) | `data/braunschweig/srv/srv2023_secondary_destination_shares.csv` | -/-/- | no |
| [srv2023_secondary_district_shares_braunschweig](../registry/data/srv2023_secondary_district_shares_braunschweig.yml) | calibration_target | committed (`scripts/extract_srv_secondary_destinations.py`) | `data/braunschweig/srv/srv2023_secondary_district_shares_braunschweig.csv` | -/-/- | no |
| [srv2023_student_reference](../registry/data/srv2023_student_reference.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_student_reference.py`) | `data/braunschweig/srv/{srv2023_student_share_by_kreis,srv2023_education_status_by_age,srv2023_student_education_distance_by_kreis,srv2023_student_behaviour,srv2023_student_comparison,srv2023_student_parameters,srv2023_young_adult_status_by_kreis,srv2023_student_post_matsim_reference,srv2023_student_education_destination,srv2023_student_parameters_by_area,srv2023_education_leg_by_student_status,srv2023_student_area_rule,srv2023_education_leg_by_role}.csv` | r/-/r | no |
| [srv2023_ticket_groups4_14plus_by_kreis](../registry/data/srv2023_ticket_groups4_14plus_by_kreis.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_kreis_tables.py`) | `data/braunschweig/srv/srv2023_ticket_groups4_14plus_by_kreis.csv` | -/-/o | no |
| [srv2023_vrb_ticket_types_14plus](../registry/data/srv2023_vrb_ticket_types_14plus.yml) | validation_reference, reference_table | committed (`scripts/extract_srv_kreis_tables.py`) | `data/braunschweig/srv/srv2023_vrb_ticket_types_14plus.csv` | -/-/o | no |
| [srv2023_work_by_employment](../registry/data/srv2023_work_by_employment.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_participation_universe.py`) | `data/braunschweig/srv/srv2023_work_by_employment_by_kreis.csv` | -/-/o | no |
| [srv2023_work_participation](../registry/data/srv2023_work_participation.yml) | validation_reference | committed (`scripts/extract_srv_work_participation.py`) | `data/braunschweig/srv/srv2023_work_participation_by_kreis.csv` | -/-/r | no |
| [srv2023_work_time_class_by_destination](../registry/data/srv2023_work_time_class_by_destination.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_work_time_classes.py`) | `data/braunschweig/srv/srv2023_work_time_class_by_destination.csv` | -/-/o | no |
| [srv2023_work_time_class_by_home_kreis](../registry/data/srv2023_work_time_class_by_home_kreis.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_work_time_classes.py`) | `data/braunschweig/srv/srv2023_work_time_class_by_home_kreis.csv` | -/-/o | no |
| [srv2023_work_time_class_wolfsburg_inputs](../registry/data/srv2023_work_time_class_wolfsburg_inputs.yml) | calibration_target, reference_table | committed (`scripts/extract_srv_work_time_classes.py`) | `data/braunschweig/srv/srv2023_work_time_class_wolfsburg_inputs.csv` | -/-/o | no |
| [student_destination_points](../registry/data/student_destination_points.yml) | reference_table | committed (`scripts/build_student_balance.py`) | `data/braunschweig/schools/student_destination_points.csv` | -/-/- | no |
| [student_level_table](../registry/data/student_level_table.yml) | reference_table | committed (`scripts/build_student_balance.py`) | `data/braunschweig/popsim/student_level_table.csv` | r/-/r | no |
| [student_od_balance](../registry/data/student_od_balance.yml) | reference_table | committed (`scripts/build_student_balance.py`) | `data/braunschweig/schools/{student_od_table,student_balance_by_site,student_balance_out_commuters,student_balance_in_commuters_by_origin}.csv` | -/-/o | no |
| [svb_workplace_suppressed_cell_priors](../registry/data/svb_workplace_suppressed_cell_priors.yml) | reference_table | committed | `data/braunschweig/svb/svb_workplace_suppressed_cell_priors.csv` | r/-/r | no |
| [target2026_education_by_age_by_kreis](../registry/data/target2026_education_by_age_by_kreis.yml) | control, calibration_target | committed (`scripts/build_participation_universe_targets.py`) | `data/braunschweig/targets/target2026_education_{0_5,6_17,18plus}_by_kreis.csv` | o/-/o | no |
| [target2026_own_work_by_status_by_kreis](../registry/data/target2026_own_work_by_status_by_kreis.yml) | control, calibration_target | committed (`scripts/build_participation_universe_targets.py`) | `data/braunschweig/targets/target2026_own_work_by_status_by_kreis.csv` | o/-/o | no |
| [target2026_pt_ticket_group4_by_kreis](../registry/data/target2026_pt_ticket_group4_by_kreis.yml) | control, calibration_target | committed (`scripts/build_blended_kreis_targets.py`) | `data/braunschweig/targets/target2026_pt_ticket_group4_by_kreis.csv` | o/-/o | no |
| [target2026_work_by_employment_by_kreis](../registry/data/target2026_work_by_employment_by_kreis.yml) | control, calibration_target | committed (`scripts/build_participation_universe_targets.py`) | `data/braunschweig/targets/target2026_work_by_employment_by_kreis.csv` | o/-/o | no |
| [target2026_work_time_class_by_kreis](../registry/data/target2026_work_time_class_by_kreis.yml) | control, calibration_target | committed (`scripts/build_work_time_class_target.py`) | `data/braunschweig/targets/target2026_work_time_class_by_kreis.csv` | o/-/o | no |
| [urbistat_gemeinde_age](../registry/data/urbistat_gemeinde_age.yml) | derived_input | scrape (`scripts/scrape_urbistat_bs.py`) | `data/braunschweig/urbistat_age_gemeinden.csv` | o/-/- | no |
| [verbindungen](../registry/data/verbindungen.yml) | validation_reference, calibration_target, spatial_input | auto_script (`scripts/download_verbindungen.py`) | `data/verbindungen/` | r/-/r | no |
| [vg250_ew](../registry/data/vg250_ew.yml) | spatial_input | manual_download | `data/germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip` | r/r/r | no |
| [vrb_dated_price_inputs_2026](../registry/data/vrb_dated_price_inputs_2026.yml) | reference_table | committed | `docs/data/vrb-dated-price-inputs.json` | -/o/r | no |
| [vrb_price_stage_matrix_2022](../registry/data/vrb_price_stage_matrix_2022.yml) | assumption_basis, reference_table | committed | `docs/data/vrb-price-stage-matrix-2022.csv` | -/o/r | no |
| [vrb_tariff_zone_polygons](../registry/data/vrb_tariff_zone_polygons.yml) | spatial_input, supply_input | manual_download | `data/vrb/vrb_tarifzonen_rgb_25832.geojson` | -/r/r | no |
| [vrb_tariff_zones](../registry/data/vrb_tariff_zones.yml) | supply_input | scrape (`scripts/build_vrb_stations_json.py`) | `data/vrb/tarifzonen.html -> vrb/stations.json` | -/o/o | no |
| [workplace_pinned_sites](../registry/data/workplace_pinned_sites.yml) | assumption_basis | committed (`scripts/prepare_workplace_potentials.py`) | `data/braunschweig/svb/workplace_pinned_sites.csv` | r/-/r | no |
| [zensus2022_age_sex_size](../registry/data/zensus2022_age_sex_size.yml) | control | manual_download | `data/braunschweig/1000A-3082_de_flat.zip` | o/-/- | no |
| [zensus2022_employed_by_age_kreis](../registry/data/zensus2022_employed_by_age_kreis.yml) | control | derived (`scripts/extract_zensus2022_employed_by_age.py`) | `data/braunschweig/popsim/zensus2022_employed_by_age_kreis.csv` | o/-/r | no |
| [zensus2022_employment_age](../registry/data/zensus2022_employment_age.yml) | control | manual_download | `data/braunschweig/popsim/zensus2022_employment_by_age_ref.csv` | o/-/o | no |
| [zensus2022_grid_cells](../registry/data/zensus2022_grid_cells.yml) | control | derived | `data/braunschweig/popsim/cells/zensus2022_grid_{100m_de_prepared,1km_de_binned}.parquet` | r/-/r | no |
| [zensus2022_grid_open](../registry/data/zensus2022_grid_open.yml) | spatial_input | auto_script (`scripts/download_zensus_grid.py`) | `data/zensus_grid/population_100m.parquet` | r/-/o | no |
| [zensus2022_households_size](../registry/data/zensus2022_households_size.yml) | control | manual_download | `data/braunschweig/5000H-2001_de_flat.csv` | r/-/o | no |
| [zensus2022_households_type](../registry/data/zensus2022_households_type.yml) | control | manual_download | `data/braunschweig/1000A-2081_de_flat.zip` | o/-/- | no |
| [zensus2022_school_degree_by_kreis_age](../registry/data/zensus2022_school_degree_by_kreis_age.yml) | reference_table, control | derived (`scripts/build_srv_school_weight.py`) | `data/braunschweig/popsim/zensus2022_school_degree_by_kreis_age.csv` | o/-/r | no |
| [zensus2022_students_20_29_kreis](../registry/data/zensus2022_students_20_29_kreis.yml) | control, reference_table | derived (`scripts/extract_zensus2022_students_by_age.py`) | `data/braunschweig/popsim/zensus2022_students_20_29_kreis.csv` | o/-/o | no |
