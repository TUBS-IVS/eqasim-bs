# KBA / MiD fleet reference data

This directory holds raw KBA and MiD source files (local-only, not committed to git)
and the derived tidy CSVs that **are** committed and consumed by the fleet synthesis.

The derived CSVs are produced by `scripts/extract_kba_fleet.py` (idempotent; re-run
to regenerate from the raw files), except the MiD tables, the register table of the car target, the tables of the holder of a household car,
the two household tables and the tables of vehicle types and gas cars, each of which names its builder below.
Do **not** hand-edit the derived CSVs; only the two `type_*_supplement.csv` and `fleet_site_marques.csv` are tables written by hand.

---

## raw/ subdirectory (local-only, gitignored)

The `raw/` subdirectory contains the source files that must be present locally to
re-run the extractor and the builders.  They are **not committed** (the `eqasim-data` tree is gitignored
for large binary files).

| File | Source | Stichtag / Period | Content |
|------|--------|-------------------|---------|
| `regionalstatistik_46251_02_fuel_kreis_20250101.csv` | Destatis Regionalstatistik 46251-02 | 01.01.2025 | Per-Kreis Pkw counts by fuel type (Benzin, Diesel, Gas, Hybrid, PHEV, Elektro, sonstige); latin-1 encoding, semicolon-separated, 8-row header |
| `regionalstatistik_46251_03_euro_kreis_20250101.csv` | Destatis Regionalstatistik 46251-03 | 01.01.2025 | Per-Kreis Pkw counts by Euro emission group (Euro 1–6, Sonstige), two rows per Kreis (insgesamt + Diesel subset); latin-1 encoding, semicolon-separated, 8-row header |
| `statista_kba_3438_pkw_age_national_2026.xlsx` | KBA / Statista ID 3438 | 01.01.2026 | National Pkw age-band distribution (6 bands: under 2 yr, 2–4, 5–9, 10–14, 15–29, 30+) as shares in percent; sheet "Daten" |
| `kba_ev_gemeinde_timeseries_2023_2026.csv` | KBA open data portal (per-Gemeinde EV timeseries) | Latest period: 2026.04 (April 2026) | Per-Gemeinde cumulative EV/BEV/PHEV/fuel-cell share timeseries (all reporting dates 2023–2026); utf-8-sig encoding, comma-separated |
| `kba_modellreihen_bestand_2020_2026.csv` | KBA Fahrzeugzulassungen — Modellreihen Bestand | 01.01.2026 | Per-model-series (Marke + Modellreihe) registered stock with Anzahl, Diesel, Hybrid, Hybrid_Plugin, BEV counts; utf-8-sig encoding, comma-separated |
| `kba_fz6_typen_bestand_20260101.xlsx` | KBA FZ 6 (published as `fz6_2026.xlsx`; page and checksum in the data record `kba_fz_registrations`) | 01.01.2026 | Sheet FZ 6.1: registered vehicles per type code (HSN and TSN) with maker and trade name; read by the two builders of the vehicle types and gas cars below and by `scripts/build_fleet_variant_power.py` |
| `kba_sv42_20250815.pdf` | KBA SV 4.2, archived copy (page and checksum in the data record `fleet_type_codes`) | 15.08.2025 | Type codes of cars and buses with fuel, rating, displacement and date of the code; read by `scripts/build_fleet_type_codes.py` and `scripts/build_fleet_variant_power.py` |
| `kba_sv221_20260915.pdf` | KBA SV 2.2.1 (page and checksum in the data record `fleet_emissions`) | 15.09.2026 | Type codes with fuel, rating and emission codes; read by `scripts/build_fleet_emissions.py` |
| `kba_sv1_202503.pdf` | KBA SV 1 (page and checksum in the data record `fleet_emissions`) | March 2025 | Meaning of the codes; read by `scripts/build_fleet_emissions.py` |
| `kba_ev_grid_5km_2026.gpkg` | KBA open data portal (5 km grid EV share) | April 2026 | 5 km × 5 km grid cells with per-cell EV share (``elektro_an`` in percent); EPSG:3857; suppressed cells carry ``ZS_Anteil_ == "-"`` |
| `fz27_202501.xlsx` | KBA FZ 27 (series 2025-01) | 01.01.2025 | Multi-sheet: FZ 27.10 segment × powertrain, FZ 27.15 Kreis × powertrain (ZGB only), FZ 27.17 Gemeinde × private BEV/PHEV (ZGB only), FZ 27.4 Niedersachsen fuel × Euro class, FZ 27.7 age band × fuel, FZ 27.11 brand × powertrain |
| `kba_ev_regiostar7_timeseries_2023_2026.csv` | KBA open data portal (per-RegioStaR7 EV timeseries) | Latest reporting period | National EV share by RegioStaR-7 code (71–77; code 99 "keine Zuordnung" dropped); utf-8-sig encoding, comma-separated. **OPTIONAL** input (Task B6): used ONLY as a logging-only national cross-check (`fleet_validation.crosscheck_ev_by_regiostar7`), never as an IPF control; `scripts/extract_kba_fleet.py::main()` skips `kba_ev_regiostar7.csv` gracefully (logged) if this file is absent |

Legacy raw files (also local-only, used by earlier extractors):

| File | Source | Content |
|------|--------|---------|
| `fz12_2025.xlsx` | KBA FZ 12.1 | Segment × model (Modellreihe); superseded for the `kba_segment_model.csv` output by the 2026 Modellreihen CSV, but kept as a cross-check |
| `output_mit_2023_bundesland_fahrzeuge.xlsx` | MiD 2023 | Segment × economic status by Bundesland |
| `output_mit_2023_raumtyp_fahrzeuge.xlsx` | MiD 2023 | Segment × economic status by RegioStaR Raumtyp |

### Committed exception: wohnmobile holder-age transcription (added 2026-08-20)

Unlike every other file in this subdirectory (including the legacy ones above), the
following raw input **is committed** to git: no downloadable table exists behind either
KBA source page, so the hand transcription itself is the source material (issue #315,
ADR-0093).

| File | Source | Stichtag / Period | Content |
|------|--------|-------------------|---------|
| `kba_wohnmobile_holder_age_20250401.csv` | Hand transcription of the KBA infographic "Eine Million Wohnmobile" (https://www.kba.de/DE/Statistik/Infografiken/Bestand_Wohnmobile/fz_news_bestand_wohnmobile_node.html) and PM 23/2025 (https://www.kba.de/DE/Presse/Pressemitteilungen/Allgemein/2025/pm23_2025_wohnmobile.html), both publishing identical figures | 2025-04-01 | Complete wohnmobile stock by registered-holder age class (eight natural-person classes plus a `not_attributed` residual); consumed by `extract_wohnmobile_holder_age` |

---

## derived/ subdirectory (committed to git)

The derived CSVs are committed so that the synthesis pipeline does not require the raw
files to run.  Re-running `scripts/extract_kba_fleet.py` regenerates them identically.

### New regionalization outputs (added 2026-07-02)

| File | Stichtag | Provenance | Content |
|------|----------|------------|---------|
| `kba_kreis_fuel.csv` | 2025-01-01 | Destatis Regionalstatistik 46251-02 | Per-Kreis Pkw counts and shares by fuel type (petrol, diesel, gas, bev, phev, hybrid, other); ALL German Kreise (~400 rows) so cross-cordon in-commuters get their real home-Kreis fuel mix; the 8 ZGB Kreise are a required subset (loader `_require_zgb_subset`) |
| `kba_kreis_euro.csv` | 2025-01-01 | Destatis Regionalstatistik 46251-03 | Per-Kreis Pkw counts and shares by Euro emission group (euro1–euro6, other); two rows per Kreis (teil=all / teil=diesel); ALL German Kreise (~400 rows), ZGB a required subset. Additive Euro-6 substage count/share columns (`euro6ab`, `euro6dtemp`, `euro6d`) partition the euro6 group for the conditional Euro-6 substage draw (Task B4) |
| `kba_age_national.csv` | 2026-01-01 | KBA / Statista ID 3438 | National Pkw age-band distribution (6 bands) as share_pct; VALIDATION ANCHOR only — not used as an IPF control; file is prepended with a `# mean_age_years=10.9 source=KBA/Statista ID3438 stichtag=2026-01-01` comment line |
| `kba_gemeinde_ev.csv` | 2026-04-01 | KBA per-Gemeinde EV timeseries | Per-Gemeinde EV/BEV/PHEV/fuel-cell shares (fractions); latest period only; ZGB Gemeinden only |
| `kba_model_fuel.csv` | 2026-01-01 | KBA Modellreihen Bestand 01.01.2026 | Per-model-series fuel shares (petrol, diesel, hybrid, phev, bev); with `kba_segment_model.csv` the national cars per series, segment and drive type, from which the draw takes the series of a car (ADR-0291) |
| `kba_ev_grid.csv` | 2026-04-01 | KBA 5 km EV grid (April 2026) | Per-cell EV share (fraction), cell bounding box in EPSG:3857 (minx/miny/maxx/maxy), suppression flag; ZGB bbox clip applied |
| `kba_ev_regiostar7.csv` | latest reporting period | KBA per-RegioStaR7 EV timeseries | National EV share (fraction) per RegioStaR-7 code (71–77); LOGGING-ONLY cross-check (Task B6), not an IPF control; consumed by `fleet_validation.crosscheck_ev_by_regiostar7` |
| `kba_fuel_euro6_substage_nds.csv` | 2025-01-01 | KBA FZ 27.4 (Niedersachsen) | National/NDS fuel × Euro-6 substage (`euro6ab`, `euro6dtemp`, `euro6d`) shares within each fuel's euro6 group; supplies the fuel-conditioned prior for the Euro-6 substage draw where a Kreis lacks its own 46251-03 substage columns (Task B4). Zero-euro6 fuels are guarded to share 0.0 (no NaN) |
| `mid2023_antrieb_by_status.csv` | (survey — no Stichtag) | MiD 2023 (`MiD2023_Autos`, A_ANTRIEB × oek_status) | A_GEW-weighted `P(powertrain \| economic status)` plus an `all` denominator row; drives the within-Kreis EV-income tilt (BEV/PHEV mass shifted toward higher-income households, per-Kreis electric aggregate preserved). Survey table — carries NO `stichtag` column, like its sibling `mid2023_age_by_segment_status.csv` (Task B1) |

### Register table for the car target (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `kba_private_cars_per_household.csv` | FZ 27.17 and FZ 27.5, Stichtag 01.01.2025; census households 2022; MiD 2023 | Private cars per census household for the eight ZGB districts and Lower Saxony, with the state-wide conversion factor; input of the car target in three districts (ADR-0286) | `scripts/build_private_cars_per_household.py` (needs the KBA workbook, the census table and the MiD household records, all local) |

### Household cars for drive type and Euro class (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `kba_kreis_holder.csv` | FZ 27.17 and FZ 27.16, Stichtag 01.01.2025 | Private and commercial cars per district (all German districts), published private battery-electric and plug-in cars with the cars of the municipalities that publish them; Wolfsburg's electric cars from its postcodes | `scripts/extract_kba_fleet.py` |
| `kba_state_holder_fuel.csv` | FZ 27.5, Stichtag 01.01.2025 | Cars per state, holder (private, commercial) and drive type; seed of the split by holder | `scripts/extract_kba_fleet.py` |
| `kba_state_fuel_euro.csv` | FZ 27.4, Stichtag 01.01.2025 | Cars per state, fuel and Euro class (all states, with Euro 6e) | `scripts/extract_kba_fleet.py` |
| `kba_kreis_fuel_household.csv` | The three tables above, `kba_kreis_fuel.csv`, `srv2023_holder.json`, `mid2023_holder.csv` | Household cars per district and drive type, in the schema of `kba_kreis_fuel.csv` plus `source` (private cars plus the company cars that households use; ADR-0290) | `scripts/build_household_fleet_margins.py` (committed inputs only) |
| `kba_kreis_euro_household.csv` | The same inputs and `kba_kreis_euro.csv` | Household cars per district and Euro class, in the schema of `kba_kreis_euro.csv` plus `source`, per fuel group, without the two booking errors of the registered table | `scripts/build_household_fleet_margins.py` |
| `kba_kreis_fuel_private.csv` | The inputs of `kba_kreis_fuel_household.csv` | Private cars per district and drive type, the private part of the household table, in its columns; a district without own private figures has its registered cars (`source = registered`; ADR-0303) | `scripts/build_household_fleet_margins.py` |
| `kba_kreis_euro_private.csv` | The inputs of `kba_kreis_euro_household.csv` | Private cars per district and Euro class, in the schema of `kba_kreis_euro_household.csv`, with the same class mix per fuel group | `scripts/build_household_fleet_margins.py` |

The household tables are read with `fleet_household_margins_enabled` (default on); the registered tables above stay the margins of the switch off.
The private tables are read with `fleet_holder_first_enabled` and `fleet_holder_first_incommuters_enabled` (both default on).

### Holder of a household car (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `mid2023_segment_by_holder.csv` | MiD 2023 B1 (restricted, local) | Size ratios of private and company cars, national; see the data record `mid2023_segment_by_holder` | `scripts/build_mid_segment_by_holder.py` |
| `srv2023_company_car_rule.json` | SrV 2023 (restricted, local) | Rule for who has a company car; see the data record `srv2023_company_car_rule` | `scripts/build_srv_company_car_rule.py` |
| `mid2023_company_car_commute_terms.json` | MiD 2023 B1 and SrV 2023 (restricted, local) | What a far way to work adds to that rule for in-commuters; see the data record `mid2023_company_car_commute_terms` | `scripts/build_mid_commute_company_car_terms.py` |
| `fleet_site_marques.csv` | Own assumption | Marques of company cars per pinned work site; see the data record `fleet_site_marques` | None, written by hand |

The first two are read with `fleet_holder_first_enabled` and `fleet_holder_first_incommuters_enabled`, the third with the latter only, the last with `fleet_site_marques_enabled` (all default on).

### Cars that fit their use and household (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `mid2023_car_household_factors.csv` | MiD 2023 B1 (restricted, local) | How much more often a kind of car occurs with a day distance, a kind of house and a size of the household; see the data record `mid2023_car_household_factors` | `scripts/build_mid_car_household_factors.py` |
| `mid2023_cars_driven_to_work.csv` | MiD 2023 B1 (restricted, local) | How much more often a kind of car occurs among the cars driven to work over a distance, for in-commuters; see the same data record | `scripts/build_mid_car_household_factors.py` (the same run) |

Both are read with `fleet_car_matching_enabled` (default on). With the switch on, a missing file stops the run.

### Vehicle types and gas cars per model series (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `kba_vehicle_types.csv` | FZ 6.1, Stichtag 01.01.2026 | Registered vehicle types that the scraped type catalogue lacks, cannot date or cannot place, with their cars and their KBA model series (ADR-0295; cars without a segment: ADR-0300) | `scripts/build_kba_vehicle_types.py` (needs the KBA workbook and the type data, all local) |
| `kba_model_gas_hydrogen.csv` | FZ 6.1, Stichtag 01.01.2026; FZ 27.10 and FZ 27.11, Stichtag 01.01.2025 | Estimated gas and hydrogen cars per model series, which the KBA counts as petrol cars of the series (ADR-0291) | `scripts/build_kba_model_gas_hydrogen.py` (same inputs; run it after the builder above) |
| `type_catalogue_supplement.csv` | One public page per row | Vehicle types of registered model series that the type catalogue lacks, looked up by hand (ADR-0295) | None, written by hand |
| `type_displacement_supplement.csv` | One public page per row | Displacement of types of `kba_vehicle_types.csv` that the KBA list SV 4.2 lacks, looked up by hand (ADR-0295) | None, written by hand |

All of them are read with `fleet_powertrain_first_enabled` (default on).

### Ages per segment (2026-12)

| File | Source | Content | Builder |
|------|--------|---------|---------|
| `kba_segment_age.csv` | FZ 6.1, Stichtag 01.01.2026; SV 4.2 of 15.08.2025; `kba_segment_model.csv`, `kba_model_fuel.csv` | Registered cars per segment, drive type and age band, estimated from the years in which their vehicle types were on sale (ADR-0300) | `scripts/build_kba_segment_age.py` (needs the type data, all local; run it after the other builders) |

It is read with `fleet_registered_proportions_enabled` (default on).

### Legacy outputs (present before 2026-07-02)

| File | Source | Content |
|------|--------|---------|
| `kba_segment_powertrain.csv` | FZ 27.10, Stichtag 01.01.2025 | Segment × powertrain national shares |
| `kba_kreis_powertrain.csv` | FZ 27.15, Stichtag 01.01.2025 | Per-Kreis BEV/PHEV/alt share (ZGB only) |
| `kba_gemeinde_private_bev.csv` | FZ 27.17, Stichtag 01.01.2025 | Per-Gemeinde private BEV/PHEV counts (ZGB only) |
| `kba_fuel_euro_nds.csv` | FZ 27.4, Stichtag 01.01.2025 | Niedersachsen fuel × Euro class |
| `kba_age_fuel.csv` | FZ 27.7, Stichtag 01.01.2025 | National age band × fuel |
| `kba_brand_powertrain.csv` | FZ 27.11, Stichtag 01.01.2025 | National brand × powertrain |
| `kba_segment_model.csv` | KBA Modellreihen 01.01.2026 (replacing FZ 12.1) | Cars per segment and model series, with the share in the segment |
| `mid2023_segment_by_status_bundesland.csv` | MiD 2023 | Segment × economic status by Bundesland |
| `mid2023_segment_by_status_raumtyp.csv` | MiD 2023 | Segment × economic status by RegioStaR Raumtyp |
| `mid2023_age_by_segment_status.csv` | MiD 2023 | Age band × segment × economic status |

### Wohnmobile holder-age tilt input (added 2026-08-20)

| File | Stichtag | Provenance | Content |
|------|----------|------------|---------|
| `kba_wohnmobile_holder_age.csv` | 2025-04-01 | KBA infographic "Eine Million Wohnmobile" + PM 23/2025 (hand-transcribed; no downloadable table exists) | Wohnmobile stock by registered-holder age class (eight natural-person classes with a renormalised `share_of_attributed`, plus a `not_attributed` residual row); holder-age reference for the wohnmobile segment tilt (issue #315, ADR-0093) |

---

## Column conventions

- `stichtag`: ISO date string (`YYYY-MM-DD`) of the KBA/Destatis reference date.
- `kreis_ags5`: 5-digit Amtlicher Gemeindeschlüssel for the Kreis.
- `ags8`: 8-digit AGS (Gemeinde-level).
- `*_share`: share as a fraction [0, 1] (not percent).
- `cell_id`: KBA 5 km grid cell identifier (e.g. `5kmN2695E4340`).
- `suppressed`: True if the KBA cell carries the `-` placeholder (small-count suppression).

---

## Provenance note

Multiple Stichtag vintages are present by design (see ADR-0050 and ADR-0051).  The 46251 fuel
and euro data share Stichtag 2025-01-01 and are combinable; the FZ 27.4 Euro-6 substage table
(`kba_fuel_euro6_substage_nds.csv`) shares this 2025-01-01 vintage.  The EV tilt data (Gemeinde
and grid) carry Stichtag 2026-04-01 and are used as ratio tilts, not hard counts, so the ~15-month
lag to the 46251 base is scientifically acceptable.  The Modellreihen and age data carry Stichtag
2026-01-01.  The MiD-2023 survey table (`mid2023_antrieb_by_status.csv`) carries NO `stichtag`
column — it is a household-survey distribution used as a within-Kreis ratio tilt, not a register
count.  No reconciliation of absolute counts across vintages is performed.

KBA register data counts vehicles REGISTERED in a Kreis (including company/leasing cars at
the business-seat address).  The synthesis produces HOUSEHOLD cars.  Spatial patterns and
order-of-magnitude comparisons are valid; exact numeric equality between KBA counts and
synthesised fleet counts is not expected and must not be asserted.
