# ADR-0221 · 2026-12-04 · The indicator catalogue is one YAML file, computed post-run from the archive

- **Status:** active (provisional where marked: the owner decisions listed under "Open points" are not taken)
- **Numbering:** drafted as 0220 on 2026-12-04; renumbered to 0221 on 2026-12-07 when merging `origin/main`, which had taken 0220 meanwhile (checked free across all remote branches).
- **Issue:** #728. **Feature record:** `indicator_catalogue`.
  **Method:** `docs/features/indicator-catalogue.md`.
- **Who decided what:** The co-maintainer asked for a state-of-the-art catalogue for UCFL tasks MOB-03 to MOB-07 with a running
  model link, computed offline after the simulation (2026-12-04). Every decision below was set by the implementing
  session (Claude), checked by an independent review (Fable model) and reported to the owner; each names how to
  reverse it.

## Context

- UCFL work package MOB owes a catalogue of urban-structure, travel-behaviour and climate-impact indicators
  (milestone MS2.1) and later the status-quo description from the model (MS2.3).
- The project's starting point was a literature table (WBCSD 2015, Kraus & Proff 2021, SuM4All 2017) without
  selection, units, spatial levels or model link.
- Research of 2026-12-04 (sources in the catalogue, VERIFIED or SECONDARY per item) found the binding EU
  Implementing Regulation (EU) 2026/1554 (11 urban mobility indicators, a transport model admissible for SU.1), the
  BMV/Difu 2025 set of 24 indicators, BISKO 2026 (territorial, well-to-wheel CO2e), and no published computation of a
  SUMI or SDG indicator set from a MATSim run.
- The run archive (`<output_path>/matsim_output`) already holds what most indicators need (trips, legs, persons with
  income, activities, facilities, network volumes, schedule, fleet).

## Decision

- **D1. One machine-readable source.** `braunschweig/indicators/catalogue.yml` holds every indicator (definition,
  unit, levels, sources, model status and method, assumptions, limitations), the MOB-06 hypotheses, the output
  gaps, the settings with their reasons and two crosswalks (starting table; EU UMI/SUMI/BMV). The Excel file for the
  partners is rendered from it (`python -m braunschweig.indicators.catalogue --xlsx`), never edited by hand.
- **D2. Read-only post-run stages, like ADR-0209.** `braunschweig.indicators.compute` reads the archive and the
  municipality polygons and RegioStaR types; `braunschweig.indicators.climate` reads `braunschweig.emissions.summary`.
  No upstream stage, no Java code and no simulation setting changes. Reverse: none needed; the stages are requested
  explicitly and are in no run list. (Added 2026-12-10, D14: the climate stage also reads the per-link and
  per-vehicle-type files of `braunschweig.emissions.events` and the vehicle-type lookups of
  `braunschweig.emissions.inputs`; still read-only, and the compute stage still depends on no emission stage.)
- **D3. Code and catalogue cannot drift.** The stages raise when an id marked `computed` (resp.
  `pending_emission_factors`) is not produced or an uncatalogued id is.
- **D4. Long table with numerator, denominator and sample count** per indicator x qualifier x zone x person group;
  cells below 30 sampled residents are flagged `low_sample`, not dropped (ASSUMPTION; key
  `indicators_min_persons_per_cell`).
- **D5. Zones:** study area = union of the municipalities (territorial; points in no polygon are `unassigned`,
  bounded by `indicators_max_unassigned_share`, default 1 %), district, municipality, RegioStaR-7 and the INSPIRE
  1 km grid (EPSG:3035 ids, joinable with Zensus 2022).
- **D6. Person groups:** equivalised household income quintiles (modified OECD scale) by value thresholds, so a
  household never splits; age band, sex, employment, car availability, ticket type.
- **D7. GHG hierarchy (provisional until the HBEFA licence):** headline = territorial well-to-wheel CO2e from HBEFA
  final energy x TREMOD/BISKO factors, public transport supply-based (CI02, `needs_external_data`); secondary =
  HBEFA tank-to-wheel CO2 (CI01; CO2_rep recommended). HBEFA CO2e is not used until its boundary is documented.
  The pollutant keys of the climate stage have no default. (Superseded in part 2026-12-11 by owner decision E2: the
  CO2 quantity defaults to CO2_rep and the energy column to FC_MJ; the air pollutants keep no default.)
- **D8. Two per-capita principles, never one bare "CO2 per resident":** CI03 = territorial emissions over residents
  (a BISKO comparison ratio); CI07 = the residents' own footprint (headline per capita, needs per-vehicle events).
- **D9. No annual values in the stages.** Annualisation is class-specific (cars vs trucks) and documented in the
  catalogue settings (BASt count-station ratios to be committed; Berlin 0.91 / 0.82 as transferred ASSUMPTION).
  (Ratios committed 2026-12-25, see "Decisions of 2026-12-25 (annual values)".)
- **D10. SDG 11.2.1 distances, straight line, with a detour bracket** (radius / 1.3, ASSUMPTION); the indicator name
  says it is not the SDG network method.
- **D11. EU AC.1 by line and access node** (GTFS stop id; per-link schedule copies merged), both readings of "in
  peak hours" reported; peak windows 07-08 and 16-17 (ASSUMPTION; the Member State fixes them).
- **D12. MOB-06 hypotheses are a model-internal gradient check:** Spearman across municipalities, at least 20
  usable municipalities, no p-values, each hypothesis tagged `input_inherited`, `mechanistic` or `emergent`; never
  reported as confirmation of the literature. (Added 2026-12-10, D14: the check also runs in the climate stage, for
  the hypotheses that name an indicator the compute stage does not produce.)
- **D13 (added 2026-12-10, MS2.1 report). The MOB-06 matrix covers all three groups and its confounders.** Set by the
  session preparing the MS2.1 report (Claude), not yet seen by the owner. The task plan asks for hypotheses between
  urban structure, behaviour AND climate impact, with influence and disturbance variables; H01-H07 covered structure
  -> behaviour only and H07 had no source. Added: a source for H07 (Van Acker & Witlox 2010; Cullinane 2002);
  H08 job proximity -> car driver km (the D with the largest VMT elasticities); H09 density -> CO2 footprint
  (CI07) and H10 car driver km -> CI07, tagged with the new mechanism `definitional`; a `confounders` block
  (self-selection, income and car ownership, long-distance compensation, ecological correlation), each with its
  model treatment. The catalogue now refuses a hypothesis without a source, an unknown mechanism and a confounder
  that names an unknown hypothesis. Every new source is metadata-verified via Crossref; its finding comes from the
  abstract, as its `checked` field says. H09 and H10 are `indicator_missing` and the present wiring cannot
  evaluate them even once CI07 exists (issue 692): the gradient check runs only in the compute stage, on that
  stage's own table, and CI07 comes from the emission chain, which the compute stage must not depend on (D2).
  Evaluating them needs the check to run on a table that also holds the climate-stage rows; that step is not
  built and belongs to the CI07 work. Reverse: delete the entries; nothing else reads them. (Superseded in part
  2026-12-10 by D14: that step is now built. The climate stage evaluates such hypotheses on the union of both long
  tables, so H09 and H10 are evaluated once CI07 is produced in either table; until then they stay
  `indicator_missing`.)
- **D14 (added 2026-12-10, proposal coverage). The catalogue covers the seven points of the research proposal that
  it lacked or held only thinly.** The owner compared the catalogue with the UCFL research proposal and asked for
  seven points to be covered: temporal and spatial spread of emissions; the extended literature analysis; TOPOI
  settlement types as spatial reference; land, resource and energy use; noise; data delivery to the project
  knowledge graph; an overarching frame tying the catalogue to the UN SDGs and the IPCC. The implementing session
  (Claude) set how each is covered; the individual choices below are not yet seen by the owner. Each point is also a
  `framework_crosswalk` row of framework `UCFL proposal` (codes 1a to 7) naming where it is covered.
  - *Spatial spread* = **CI14**, road emissions by zone (`pending_emission_factors`): `emissions_per_link.csv` of
    `braunschweig.emissions.events` summed per zone of every zone system, plus the CO2 density per km2 (VG250 land
    area; a grid cell is 1 km2). The compute stage writes the spatial key for it (`link_zones.csv.gz`, `zone_areas.csv`;
    a link belongs to the zone of its first vertex, as for TS01). Territorial (links outside the municipality union
    reach no zone) and ending at 24:00, because the tool's per-link file stops there; the stage report sets the
    study-area sum against the all-links sum and the summary's before-24:00 value. Why: it adds up over the zones of
    one system and is the link-level method class the inventory guidebook ranks most detailed. Cost: CI14 summed
    over the study area is below CI01 (whole network, whole simulated time), and the two coverages meet in one stage;
    they are kept apart by name, unit text and report.
  - *Temporal spread* = **CI16**, hourly emission profile, `offline_possible` only: it needs the time-stamped
    emission events of issue 692 (output gap G02). The tool's `emissions_grid_per_hour.csv` is not used (see
    Rejected). Cost: no temporal value until issue 692.
  - *Energy use* = **CI15**, road final energy (`pending_emission_factors`): the summary total in MWh (whole network,
    as CI01) and a split by HBEFA technology of the vehicle type from `emissions_per_vehicle_type.csv` and the lookup
    pre-check of `braunschweig.emissions.inputs`; a missing pre-check or a type with energy the pre-check does not
    know raises (corrected 2026-12-11 on the PR review: the earlier `<energy>/unknown` row and total-only output
    were unreachable, because the emission summary refuses both cases first). Cost: a
    technology split, not the delivered energy carrier of an energy balance (CI15 limitations).
  - *Land use* = **US13**, transport area per resident from the official land-use statistics (Regionalstatistik
    33111), `needs_external_data`: observed data, not model output; US10 (lane-km) stays the model proxy. Cost: one
    more external dataset to register before use. *Resource use* is no indicator: the crosswalk row 4c records
    which model quantities feed a material accounting (TS01, CI13, US10) and what lies outside a traffic model.
  - *Noise* = **CI08** corrected, still `offline_possible`: END reporting thresholds Lden 55 / Lnight 50 dB plus the
    WHO 2018 road values 53 / 45 dB side by side, as the EEA reports; the former Lnight 40 dB of the starting table
    is dropped (the 2009 WHO all-source night target). The method text says what the MATSim noise contrib can and
    cannot deliver (RLS-90/RLS-19, not CNOSSOS-EU). Cost: no noise value yet (open point).
  - *Extended literature analysis*: six research notes of 2026-12-10, kept outside the repository as per-feature
    working material, were carried into the catalogue: H01-H10 carry the evidence strength and effect sizes found,
    with their place in the source (H09 holds for everyday travel only; H03 and H04 are weak expectations; H10 is an
    accounting identity of the model, not an empirical hypothesis); confounders C05-C07 (public transport supply,
    household structure and city size, spatial fleet variation); CI01 and CI02 name their inventory comparability,
    accounting boundary (GPC) and the GWP sets in question; CI07 plans percentiles and a Gini coefficient; US07
    states its relation to SDG 11.2.1. Every source's `checked` field says what that pass actually read (abstract
    only, full text, working-paper version, figures extracted by a fetch tool and to be spot-checked); nothing was
    re-read when the catalogue was extended. Cost: the evidence statements are only as good as that reading, and
    the notes themselves are not in the repository.
  - *TOPOI settlement types*: an optional zone system `settlement_type` in the compute stage, off by default
    (settings entry `indicators_settlement_units_path`). It takes the layer of settlement units as an input
    (path, type column, version text) and ships or guesses none; a point inside no unit goes to the explicit,
    counted class `outside_settlement_units`, never to the nearest unit, and too many resident homes outside every
    unit stop the stage. Only the types are a zone system, not the single units. Cost: no run has used it yet; it
    waits for the layer and its version (open point).
  - *Knowledge-graph delivery*: block `export_contract`, a PROPOSAL of columns (RDF Data Cube, PROV-O, DCAT 3,
    GeoSPARQL as motivating standards), each with what the present long table already holds (`present`,
    `partial`, `dataset_level`, `missing`). Not agreed with the partner work package; nothing is exported. (Superseded
    2026-12-11 by the owner decision on the partner work packages: the block is the delivery format of this work
    package, no agreement is awaited; nothing is exported yet.)
  - *Overarching frame*: block `overarching_frame` (F01-F06), the Avoid / Shift / Improve role (IPCC AR6 WGIII) and
    the SDG, German-SDG and EU-SDG targets per catalogue group and for the headline indicators CI02 and CI07; and 76
    new `framework_crosswalk` rows (UN SDG, German and EU SDG sets, city and programme sets, model-based practice,
    UCFL proposal), each with an optional `source_key` and a relation word (same, counterpart, related). Values and
    targets of those sets are not entered (see Rejected); IPCC percentages are global literature statements, never
    targets for the region.
  - *Code consequences.* (1) The MOB-06 gradient check also runs in the climate stage
    (`climate.climate_relations` with `relations.hypotheses_beyond`), on the municipality rows of both long tables,
    for the hypotheses naming an indicator the compute stage does not produce; it writes
    `climate_indicator_relations_gemeinde.csv`. This answers an accepted review finding on the base PR: the compute
    stage must not depend on the emission chain (D2), so a hypothesis naming a climate indicator could never be
    evaluated (D13). (2) The climate stage refuses a CO2 quantity or air pollutant whose summary total names a unit
    other than kg (`climate.check_mass_units`), and an energy pollutant listed among the air pollutants
    (`climate.read_settings`), because CI01, CI03, CI05 and CI14 label these values as masses. The present emission
    summary names no unit, so the guard lists every pollutant as not checked (warned) and checks nothing until the
    emission summary writes `unit_total` (open emissions PR 744); its tests use a hand-made summary with that key.
    It does not raise on a missing key, which would stop every run before that PR. (Changed 2026-12-14 after PR 744
    merged: the summary writes `unit_total` for every pollutant, so a missing key now raises, and the energy column
    must carry `GJ`; the per-link file is taken from `files.per_link` of the events stage result, PR 759.) (2b, added 2026-12-11 on the
    branch review) CI03 divides the CI14 study-area sum of the CO2 quantity (links inside the municipality union,
    up to 24:00) by the residents of the same municipalities; before, it divided the whole-network total of CI01,
    mixing two territories. No value had been published. (3) `catalogue.validate_catalogue`
    refuses a crosswalk `source_key`, frame row or export-contract column that names an unknown source, group,
    indicator, role or status; the Excel view gains the sheets of the frame and of the contract.
  - Cost overall: the catalogue grows from 47 to 51 entries and by two blocks, and nothing of it is validated; no run
    on real emission tables exists, so the tests of CI14 and CI15 use only hand-made emission files. Reverse: per point,
    delete the entry, block or rows (nothing outside the catalogue reads US13, CI16, the frame or the contract); for
    CI14 / CI15 delete the entries together with `climate.zone_emission_rows` / `climate.energy_by_technology` and the
    two compute-stage outputs (D3 keeps code and catalogue in step); for the gradient check drop the
    `climate.climate_relations` call, which returns H09 and H10 to the D13 state.

## Rejected

- **Per-trip fares as the basis of the affordability indicator:** SUMI defines it on the monthly pass price, so a
  tariff value is needed, not a fare output.
- **UBA g CO2e/pkm for territorial public transport:** it embeds national occupancy, so emissions would rise with
  ridership at an unchanged timetable; kept only for person attribution (CI07).
- **Rank-based income quintiles (`rank(method="first")`):** file order would decide quintile membership of tied
  incomes and could split a household.
- **A scalar annualisation factor on total CO2:** cars and trucks need different factors.
- **Adding every indicator the other sets hold (UN SDG, German and EU SDG sets, city and programme sets) as a
  catalogue entry (D14):** which of them join the MS2.1 selection is the owner's open decision; a crosswalk row
  with its relation word records the link without widening the selection.
- **Entering published policy targets (KSG sector budget, city reduction targets, SDG values) as reference values
  (D14):** a policy target is not an observation, so comparing model output to it would fabricate a validation;
  the crosswalk names them as targets and enters no number.
- **Using the tool's `emissions_grid_per_hour.csv` for CI16 unverified (D14):** its single unnamed value per cell
  and hour is not identified (which pollutant, which unit, whether smoothed by the grid kernel, which moves mass
  across cell borders); an hourly profile built on it could be silently wrong. CI16 waits for the emission events
  of issue 692.
- **Computing noise (CI08) now (D14):** the MATSim noise contrib is not the official END method (RLS-based, not
  CNOSSOS-EU; no facade receivers), its receiver grid and computation method need settings that are not chosen,
  and Lnight must be derived from hourly bins; whether noise is computed at all is an open owner point.
- **Implementing the knowledge-graph export before the partner agrees on the contract (D14):** column names,
  code lists and identifiers would be fixed one-sidedly and probably rebuilt; the contract stays a proposal that
  records what the long table already holds. (Superseded 2026-12-11: the owner made the contract the delivery format
  of this work package, so it no longer waits for the partner; what stays rejected is exporting before the stage
  writes the missing columns.)

## Owner decisions of 2026-12-11

Taken by the owner on the recommendations of the implementing session. Each was recorded here before it was carried
out; each bullet says what is carried out (from 2026-12-11 the climate stage default CO2_rep depends on E2), and
the owner changes them.

- **Selection (E1).** (Amended 2026-12-18: the four tiers of "Decisions of 2026-12-18" replace the core set; the
  bullet keeps its wording as the record of the decision of 2026-12-11.) The catalogue keeps all 51 entries. A
  core set is marked for reporting: US01, US07, US12,
  MB03, MB04, MB05, MB16, MB17, TS01, CI02, CI07, CI11. Carried out 2026-12-11: entry key `core: true`
  (`catalogue.core_ids`; the validator refuses a non-boolean), Excel column `Kernset`.
- **CO2 quantity (E2).** CO2_rep (fossil CO2) for the CO2 rows, CO2e for the greenhouse-gas row. Carried
  out 2026-12-11: `indicators_co2_pollutant` defaults to `CO2_rep`; `indicators_energy_pollutant` defaults to
  `FC_MJ` (the contrib's only energy column; set by the implementing session, reverse by removing the default);
  `indicators_air_pollutants` keeps no default (not decided). CI02 is CO2e from final energy and the BISKO factors,
  not an HBEFA pollutant. The GWP set behind the CO2e stays open; it is a fact to establish, not a choice. Found
  2026-12-11: the BISKO method paper counts CO2, CH4 and N2O as CO2 equivalents (section 3.3) but names no GWP set,
  so the BISKO side is still unknown and needs the ifeu/TREMOD documentation or a query to the authors.
- **Upstream chain (E3).** The BISKO factor set of balance year 2024 (the values read on 2026-12-10, listed under
  the open points). Carried out 2026-12-11 in part: the values were re-read from the paper (Tabelle 6, 10 and the
  scope split of Tabelle 16) and committed as `eqasim-data/data/braunschweig/climate/bisko_wtw_factors_2024.csv`
  (data record `bisko_wtw_factors_2024`, CC BY 4.0); CI02 names it as input. Not carried out: CI02 is not computed.
  The step needs the energy carrier of every HBEFA technology (plug-in hybrids split between fuel and electricity,
  gas vehicles counted with petrol or diesel as BISKO allows) and the supply-based public transport part, and it
  produces the headline climate number, so it waits for the first run on real HBEFA 5.1 tables (issue 688).
- **Partner work packages (settlement types, knowledge graph).** The transport work package does not wait for and
  does not adapt to the layers or schemas of the partner work packages: it delivers its own outputs in its own zone
  systems and its own long-table format, and the partners work with these data. Consequences: `export_contract` is
  the format this work package delivers, no longer a proposal that waits for an agreement; the zone system
  `settlement_type` stays an optional input, used once a layer is supplied, and no run depends on it. Carried out
  2026-12-11: the catalogue block, its crosswalk row, the Excel sheet (`Lieferformat (Export)`) and the method page
  call the contract the delivery format; nothing is exported yet.
- Not decided: whether noise (CI08) is computed (no recommendation was made).
- **Air quality (set by the implementing session 2026-12-11, not an owner decision).** Issue 760 plans concentrations
  and exposure as its own post-run chain. CI09 now points to it (method, inputs, limitations) and keeps the status
  `not_in_phase_1` until that issue's ADR fixes the dispersion model; the issue's stage
  `braunschweig.indicators.air_quality` will then split CI09 into concentration and exposure entries. Reverse:
  restore the former CI09 text.

## Decisions of 2026-12-18

Set by the implementing session (Claude) on the owner's go-ahead of 2026-12-18 ("everything we can do on our side:
do it"), following the recommendation discussed with him and checked by an outside review (Gemini). The owner can
change each of them; each bullet says how to reverse it. Proposal = UCFL proposal
(`Urban-Climate-Future-Lab_MWK-ZKfN_Proposal_231130.pdf`); the page numbers are those printed on the page unless
"PDF p." is written.

- **Four tiers replace the core set (amends E1).** Milestone MS2.1 (month 12) is the "Assessment of indicators
  traffic related climate impact" (Table 5, print p. A-13), and the MOB contribution to project milestone MS-1 is
  "Indicators of traffic related climate impact" (PDF p. 37). The core set of E1 mixed climate, structure and
  behaviour and left out the spatial and temporal spread of emissions that the method text names: the simulation
  "is used to analyze the amount as well as the temporal and spatial spread of emissions" (print p. 8). Every
  entry now carries one `tier`:
  - **A climate impact** (12): CI01, CI02, CI04, CI07, CI11, CI14, CI15, CI16, TS01, TS06, MB17, MB04 - amount,
    spatial and temporal spread, and the direct drivers in the Avoid-Shift-Improve frame. The MS2.1 report leads
    with it.
  - **B explanation** (24): US01-US13, MB01, MB02, MB03, MB05, MB06, MB08, MB09, MB10, MB11, MB13, TS02 - subtask
    S2-I.1, "investigate relevant indicators for urban structure, mobility behavior and climate impact.
    Additionally, the relationships between these different aspects will be studied", based on "an extended
    literature analysis" (Table 5, print p. A-13); the MOB-06 hypotheses.
  - **C further impacts** (7): CI05, CI08, CI09, CI10, MB07, MB15, TS04 - the scenario dimensions of subtask
    S2-II.2, "climate impact, accessibility, environmental and urban compatibility, safety costs, etc."; noise
    appears in the proposal only as context (pp. 5, 14, 15), in no MOB subtask or milestone.
  - **D check and external reporting counterparts** (9): CI03, CI06, CI12, CI13, MB12, MB14, MB16, TS03, TS05 -
    model diagnostics, the comparison ratio CI03 (it overlaps CI14 and CI02), and the model counterparts of
    statutory or external sets (EU urban mobility indicators SU.1, SU.2, HO.3, AC.1); not part of the climate
    statement.
  Carried out 2026-12-18: top-level block `tiers` (id, name, role, proposal anchor) in `catalogue.yml`, key `tier`
  on every entry, `catalogue.tier_ids` instead of `core_ids`; the validator refuses a missing or unknown tier, a
  `tiers` block that is not a list of mappings, a tier row without an id or with a duplicate id or a missing key,
  a tier no indicator uses, and a leftover `core` key; Excel column `Ebene` instead of `Kernset` and a sheet
  `Ebenen`; the command line prints the count per tier. Reverse: restore `core` from the E1 bullet and drop the
  block and the key.
- **Headline boundary is territorial, and the territory is split by relation (TS06 added).** Section 9.2
  (print p. 14): "For a holistic analysis of the climate impact of urban spaces, it is essential to consider the
  transportation originating in and traveling through them." The headline values stay territorial (BISKO), and
  the new entry TS06 splits the vehicle-km of a zone into internal, originating or terminating and through
  traffic relative to that zone (tier A, `offline_possible`, method stated, not built). The urban space of the
  sentence is the city, so the municipality Braunschweig is the zone it is about; at study-area level the split
  measures regional through traffic. Freight uses the category in its agent id only to know which ends were
  trimmed; that reading awaits a check of the extraction polygon of an archive. The rule for cordon agents is open.
  Every rule must be logged with counts. Reverse: delete TS06 and its crosswalk row.
- **CI02 territorial via the per-vehicle emission events.** The territorial final energy by carrier comes from the
  events of `braunschweig.emissions.vehicle_link_events` on the links of the territory, each with the carrier of
  its vehicle's type, so no uniform fleet mix is assumed; not the whole-network technology shares of CI15 applied
  to CI14. Status stays `needs_external_data` until the step is built. Reverse: restore the former CI02 method.
- **CI07 in tier A, home zone first.** CI07 is the resident-based climate outcome of the relations analysis (H09),
  because territorial zone values are shaped by through traffic. Home zone is its main breakdown; income is an
  additional breakdown that the proposal does not ask for (it names income only as model content, subtask
  S2-I.2). Reverse: restore the former CI07 name, definition and rationale and frame row F06.
- **Tier D instead of a cut.** Diagnostics and reporting counterparts stay in the catalogue, labelled so that no
  reader takes them for a climate result. Reverse: move them to another tier.
- **CI12 next to every tier-A emission value.** While drivers of the technology-less `default_car` exist, every
  emission value of tier A is printed next to the share of such drivers (CI12), because their emissions come from
  an average car. CI12 is a headcount share of resident drivers, so it is printed together with the vehicle-km
  share on average-table types from the emission summary (`summary.average_table_by_choice_vehicle_km_share` in
  `emissions_summary_report.json` of `braunschweig.emissions.summary`; that group holds `default_car` and
  `heavy_truck`, so it is not the car share alone). Recorded in the tier-A role of the `tiers` block. Reverse: drop
  the sentence there.
- **Emission species named for S2-I.3** ("Extend the agent-based traffic simulation to include a simulation of
  climate relevant emissions, identified in WP_I-1. Then, simulate the status quo", Table 5, print p. A-13):
  fossil CO2 (`CO2_rep`, E2), CO2e from CO2, CH4 and N2O, and final energy (`FC_MJ`). Air pollutants belong to
  tier C; black carbon belongs there too, as an air pollutant with a climate effect (short-lived climate forcer),
  not as part of the CO2e - to be added to `indicators_air_pollutants` of a run once its HBEFA 5.1 column is
  checked (not checked yet). Nothing is computed differently: the CO2 quantity and the energy column already default
  to these values, and `indicators_air_pollutants` keeps no default. Reverse: strike this bullet.
- **GWP set: a proposal, not a decision.** Report the CO2e with AR5 (comparability with SDG 13.2.2 and the German
  inventory) and AR6 GWP100 (UBA valuation guidance) side by side. Awaits the owner; the GWP set behind the BISKO
  factors stays unknown (see E2).
- **Tank-to-wheel stated where it matters.** CI14 and CI16 are tank-to-wheel: electric vehicles show no tailpipe
  CO2 and no exhaust pollutants on a link, in a zone or in an hour; their final energy is in the energy column of
  CI14; the upstream CO2e of their electricity is only in CI02, at study-area level (non-exhaust particles of
  electric vehicles are still emissions where the tables deliver them). Written into both entries. CI07 mixes the
  two accountings (car part tank-to-wheel CO2, public transport part well-to-wheel CO2e); its entry says so and
  names the consistent variant (car part from final energy x the BISKO factors) as planned.
- **Boundaries of tier A.** Headline numbers from different boundaries are not to be compared directly:

  | Boundary | Indicators |
  |---|---|
  | whole model network, whole simulated time | CI01, CI04, CI15 |
  | territory (links inside the municipality union), up to 24:00 | CI14 |
  | territory, after 24:00 included, road types of the per-vehicle events stage (planned) | CI02 |
  | whole model network, per hour (planned) | CI16 |
  | territory, link volumes of the archive | TS01, TS06 (TS06 also per district and municipality) |
  | residents (by home zone) | MB04, MB17, CI07, CI11 |

- **Stale texts corrected.** TS01 cites the BASt count comparison (run manifest
  `bast-count-comparison-prod100-2026-12-08`) per archive and says the territorial volumes are not validated;
  CI02, CI07, CI09, CI16, output gap G02 and the crosswalk row UCFL proposal 1b name the existing stage
  `braunschweig.emissions.vehicle_link_events` and what is missing (a reader in the indicator stages, a run on real
  HBEFA 5.1 tables); the crosswalk row BMV 6 cites the count comparison. The texts that quote or plan model values
  (TS01, TS06, CI07) carry the caveat that the model status quo is not accepted (run manifest
  `indicators-prod100-cold-20261205-2026-12-10`).
- **Effect on outputs.** No indicator value and no long table changes. The stage reports change (the coverage by
  status lists TS06 as `offline_possible`; `indicators_report.json` records the new catalogue sha256), and the
  synpp validation token of `braunschweig.indicators.compute` hashes the catalogue file, so that stage and the
  climate stage downstream of it re-run on the next pipeline call.

## Decisions of 2026-12-18, round 2 (TS06, TS04, US07 network, climate rows by vehicle class)

### Correction of 2026-12-25 (transit supply)

- **TS02 and TS04 count one working day of supply.** The archived schedule repeats the departures before 06:00 at +24 h
  for late riders of the 30 h simulation (`braunschweig.matsim.scenario.transit_next_day`). `read_transit_schedule` now
  leaves these copies out (recognised by id suffix and by an original exactly 24 h earlier on the same route; the count is
  in the stage report). The rides on them stay in the passenger-km. Effect on prod100_cold_20261205: TS02 -4.4 % (bus),
  -6.7 % (rail), -6.1 % (tram); TS04 18.95 -> 19.83 %, 10.07 -> 10.79 %, 13.84 -> 14.73 % (run manifest
  `transit-next-day-copies-prod100-cold-20261205-2026-12-25`). Reverse: return the copies from
  `_split_next_day_copies` as regular departures.

### Decisions

Set by the implementing session (Claude) after the owner asked on 2026-12-18 to keep building before the pull request
and to do everything that needs no new input data and no change to the simulation. The owner can change each of them;
each bullet says how to reverse it.

- **Scope of the round.** In: TS06 vehicle-km by relation to the zone (issue 836, the vehicle-km part), TS04 transit
  occupancy, the US07 qualifier `network` (issue 834), CO2, final energy and CO2 per vehicle-km by vehicle class
  (issue 837). Out: issue 833 (CI16, CI07, CI02 - needs committed energy-carrier and bus-propulsion sources, a wiring
  run on HBEFA tables, and a stage depending on `braunschweig.emissions.vehicle_link_events`, which the C1 rule of
  ADR-0209 forbids today), issue 835 (accessibility - Java routing and the central-place list as new data), CI08
  noise (a separate Java noise run with new receiver assumptions), issue 838 (new BASt reference tables). Reverse: take
  them up in the next round.
- **TS06 from one event pass, on by default.** `braunschweig.indicators.traffic_events` streams `output_events` once
  for every road vehicle (network mode car or truck; the schedule's transit vehicles left out) and classes each
  vehicle traffic interval per zone of every TS01 zone system as `internal`, `start_end` or `through`. Default on
  (`indicators_ts06_enabled`, `indicators_ts04_enabled`) although the pass costs about 48 min on a 100 % archive
  (2,891 s; the whole compute stage 57 min instead of 375 s on prod100_cold_20261205, whose archive has no C1
  inventory, so no other events pass ran; run manifest `indicators-ts06-ts04-prod100-cold-20261205-2026-12-18`): TS06 is a tier-A indicator, and an indicator that is off by default is missing from
  every production run. Issue 836 had proposed off by default unless cheap. Reverse: set the two switches false;
  a faster parser, or one pass shared with the C1 audit, would cut the cost.
- **Trip-end rule (ASSUMPTION).** An end next to the eqasim cordon activity `outside`, or a freight end trimmed at the
  extraction polygon (category in the agent id), lies outside every zone, also outside the study area; all other
  ends lie in the zone of their link (first-vertex rule of TS01); `interaction` stage activities are skipped; a trip
  without a following activity is placed by its last link and counted. On prod100_cold_20261205: 91.21 % of trip
  ends placed geometrically, 6.77 % by the cordon rule, 2.03 % by the freight rule, 1 stuck trip (run manifest `indicators-ts06-ts04-prod100-cold-20261205-2026-12-18`). Reverse:
  change the rule in `traffic_events`.
- **TS06 against TS01 is a conservation check, not a classification check.** `vol_car` / `vol_truck` of
  `output_links` count link LEAVE events (MATSim VolumesAnalyzer; equal to the leave counts on all 225,507 links of
  prod100_cold_20261205, run manifest `indicators-ts06-ts04-prod100-cold-20261205-2026-12-18`), TS06 counts the links a vehicle enters; so TS01 holds a trip's departure link, TS06 its
  arrival link. The stage raises when the study-area sum per mode differs by more than
  `indicators_ts06_max_conservation_difference_share` (default 0.01, ASSUMPTION; measured -0.004 % car, -0.007 %
  truck) and reports, not bounds, the per-zone differences. The classification itself is tested on a hand-computed
  toy network. The TS01 text and the `traffic.py` docstring said "link entries" and now say link leaves (no value
  changes).
- **TS04 from eqasim's schedule-based transit.** Transit vehicles do not move in the QSim of the archive: none of its
  2,015,805 PersonEntersVehicle events concerns a transit vehicle (they are all car and truck drivers), and every
  passenger ride is one `pt_transit` event (468,942; run manifest
  `indicators-ts06-ts04-prod100-cold-20261205-2026-12-18`). Passenger-km = `travelDistance` per transit mode, scaled by 1/sample size; capacity-km offered =
  route length x (seats + standing room) of each departure's vehicle type, not scaled (the schedule is full). The
  capacities are those of the archive's transit vehicle types (Bus 70, Tram 180, Rail 400, no standing room) - type
  defaults, not observed vehicles (ASSUMPTION). The engine has no capacity limit, so values above 100 % are possible.
  Transit vehicles moving in the QSim stop the stage; without `output_transitVehicles` TS04 becomes optional with a
  warning. Reverse: change the source in `traffic_events`.
- **US07 qualifier `network`, off by default.** Walking distance on the pyrosm walking network of the pipeline's OSM
  extract (data record `osm_cordon_ring`, which now records the observed vintage of the server copy), snap legs
  walked, nearest-node snapping, bounds `indicators_pt_walk_network_max_snap_meters` 100 and
  `indicators_pt_walk_network_max_far_snap_share` 0.05 (ASSUMPTIONS). Off by default: about 13 min and 26 GB peak
  memory on the 100 % archive (run manifest `indicators-us07-network-prod100-cold-20261205-2026-12-18`). The catalogue
  no longer claims that the straight line and the detour factor bracket the network value: on that run the network
  value lay below the detour value in all eight districts. Reverse: switch it on with
  `indicators_pt_walk_network_enabled`.
- **Vehicle class from the HBEFA category (issue 837).** `PASSENGER_CAR` -> `car`, `HEAVY_GOODS_VEHICLE` ->
  `heavy_truck`, assigned once in `braunschweig.emissions.summary` (new files `emissions_by_vehicle_class.csv`,
  `emissions_vehicle_km_by_type.csv`; existing files unchanged); CI01, CI04 and CI15 get the qualifiers
  `<pollutant>/car` and `<pollutant>/heavy_truck` next to the unchanged totals, CI04 per class over the class's own
  whole-network vehicle-km. An emitting type without a class stops the climate stage
  (`indicators_max_unclassified_vehicle_share`, default 0.0): the emission chain keeps only cars and heavy trucks
  (transit types are excluded, `vehicle_type_rules.csv`), so any unclassified type is a defect. The crosswalk row
  DNS 11.2.a (freight transport energy) now maps to CI15 `heavy_truck`, DNS 11.2.b to CI15 `car`. Reverse: raise the
  bound, or set `maps_to` of DNS 11.2.a back to TS01.
- **Tier ids must be strings.** A numeric tier id now gives a readable defect instead of a TypeError.
- **Effect on outputs.** The compute stage writes new TS06 and TS04 rows by default (existing rows unchanged, tested
  as content-identical with the switches off) and runs about 48 min longer on a 100 % archive; the summary stage
  writes two new files; the climate stage writes new qualifier rows; US07 is unchanged while its switch is off. No
  simulation stage changes.

## Decisions of 2026-12-23 (residents with a trip across the area border)

The owner asked on 2026-12-23 for the correction; the rules below were set by the implementing session (Claude). Post-run
only: no simulation stage changes. Numbers: measured on prod100_cold_20261205 (100 %).

- **Residents are the persons without a `subpopulation`.** Before, `groups.resident_mask` also required `isOutside`
  false, read as "lives outside". eqasim's PopulationCutter sets `isOutside` for every person whose cut plan holds an
  `outside` activity, so 86,117 of 1,129,483 residents (7.6 %; 67 % of them employed, all residents 47 %) were missing
  from every per-resident figure (US01, US03, US05, US07 to US10, US12, MB01 to MB18, CI11 to CI13, CI03, CI05).
  In-commuters, student in-commuters and freight all carry a subpopulation. An archive whose
  in-commuters carry no subpopulation (runs before ADR-0182, e.g. prod100_20261031; not tried) is refused: the cut turns the home
  beyond the border of most of them into an `outside` activity (on prod100_cold_20261205 78 % of the in-commuters have
  no home left, 4.5 % of residents and in-commuters together), and the stage raises when more than 1 % of the persons without a
  subpopulation have no home activity (`compute.check_residents_have_homes`, bound
  `indicators_max_residents_without_home_share`, an ASSUMPTION with its own setting since 2026-12-25; before, it shared
  the bound on homes outside the polygons). This is a test of a share and finds an archive that labels none of its
  in-commuters. It does not find a few unlabelled ones: below the bound those without a home are left out and counted
  (`residents_without_home`), and those whose cut plan keeps a home (22 % of the in-commuters there) would count as
  residents.
  The former condition left unlabelled in-commuters out, together with the residents who cross the border.
  Reverse: restore the second condition of `resident_mask`.
- **A row of `output_trips` counts as a trip when at least one end is a real activity.** The cut turns one trip into
  several rows. Compared with the uncut trips of the synthesis (3.53 per affected resident): all rows give 6.01, all
  rows without the mode `outside` 4.46, this rule 3.39 (equal number for 85.5 % of the affected residents, more for 2.1 %, fewer
  for 12.4 %). Only the number per person was compared, so an equal number can hide one trip too many and one too few.
  ASSUMPTION, not checked trip by trip, for both differences: more, because a trip inside that leaves and re-enters the
  area counts twice; fewer, because trips made wholly beyond the border are removed by the cut. For residents without a
  crossing every rule gives the uncut number. Over all residents 3.021 against 3.032. Reverse: `behaviour.counted_trips`.
- **Distances and times add up every piece in the area, and the connector has none.** Rows between two crossings add their
  distance and time to the figure of their mode without counting as a trip. The connector of mode `outside` is a
  straight line between two crossing points, a teleport of a few seconds and no travel (the time beyond the border is spent
  in the `outside` activities): it enters neither distance nor time, and MB13 has no row for
  mode `outside` (nor are its trips in MB13 `other` when `indicators_modes` leaves the mode out).
  Per-resident distances and times are therefore lower bounds for these residents. Reverse: drop the
  `OUTSIDE_MODE` filters in `behaviour.person_metrics`.
- **Every exclusion is counted** in the stage report: residents with a trip across the border, trip rows, counted trips,
  pieces between crossings, connectors, counted trips of mode `outside`, connector legs with their km and hours, and the
  trips of residents whose home lies in no municipality (in no MB18 row and in none of its counts).
- **A car driver (CI11, CI12) is a resident with a car leg**, as in the C1 path; before, one with a trip of main mode car.
  Reverse: `trips_car` in `compute`.
- **The results page refuses a stage with another resident definition** (`atlas.pro.residents_ledger`) and names the
  remaining limit instead of the defect (ADR-0273 D11).
- **Effect on outputs.** Every per-resident value changes (run manifest
  `indicators-residents-prod100-cold-20261205-2026-12-23`: person-km per resident 24.9 to 30.2, car driver km 16.9 to
  20.2, trips 2.99 to 3.02, car share of trips 52.3 to 53.2 %); vehicle-km, transit supply and territorial emissions do not
  (they count vehicles and links). Manifests of runs before this decision keep their values and definition.

## Open points (owner)


- (2026-12-18.) The selection is now the four tiers of "Decisions of 2026-12-18" (it amends E1). Open for the
  owner: the GWP set (proposal: AR5 and AR6 side by side); in TS06 the rule for cordon agents (open) and the
  freight reading (awaits the check of the extraction polygon); and whether the tier assignment fits the milestone
  report.

- (2026-12-11.) The selection, the CO2 quantity, the upstream factor table and the stance towards the partner work
  packages are decided, see "Owner decisions of 2026-12-11"; the bullets below keep their wording as the record of
  what was open. Still open: the GWP set, noise, the HBEFA 5.1 tables, and carrying the decisions out.

- The HBEFA 5.1 tables (licence obtained 2026-12, preparation in issue 688); which CO2 quantity (CO2_rep vs
  CO2_TOTAL); the WTW factor table to commit (TREMOD/BISKO). Read 2026-12-10: the BISKO method paper (catalogue
  source BISKO, 7th edition, balance year 2024) tabulates well-to-wheel factors itself: petrol 0.336 and diesel
  0.339 t CO2e/MWh for 2024 including the biofuel blend (Table 10, p. 26; gas vehicles are counted with petrol or
  diesel), federal grid mix 0.420 t CO2e/MWh (Table 6, p. 18). Committing them is still the owner's decision.
- Whether the catalogue's selection (47 entries, 34 computed now) is the MS2.1 selection or needs cutting.
  (Answered 2026-12-18: no cut; four tiers, see "Decisions of 2026-12-18"; 52 entries, 34 computed.)
  (2026-12-10, D14: now 51 entries, still 34 computed; CI14 and CI15 `pending_emission_factors`, US13
  `needs_external_data`, CI16 `offline_possible`; and which crosswalk rows of other sets join the selection.)
- (Added 2026-12-10, D14.) The TOPOI layer for the optional zone systems and its version (dataset DOI and version,
  unit id, type id, CRS) from the partner work package: the open TOPOI v1.0 covers two exemplary regions in Lower
  Saxony, and whether they cover the model study area is unknown. The zone system `settlement_type` exists, off by
  default; until the layer is chosen no run uses it.
- (Added 2026-12-10, D14.) Agreement on the export contract with the partner work package that runs the knowledge
  graph; until then `export_contract` is a proposal and nothing is exported.
- (Added 2026-12-10, D14.) The GWP set of the CO2e (AR5 as SDG 13.2.2 and the German inventory use, or AR6 as the
  UBA valuation guidance recommends); the GWP set behind HBEFA's CO2e and BISKO's factors is unknown (CI01, CI02).
- (Added 2026-12-10, D14.) Whether noise (CI08) is computed with the MATSim noise contrib, and with which computation
  method (RLS-90 or RLS-19) and receiver points.
- Already in place for these points (D14): CI14 and CI15 implemented, their tests on hand-made emission files, waiting
  for the HBEFA 5.1 tables; the climate-stage gradient check; the unit guard; US13, CI16, the frame and the export
  proposal in the catalogue.

## Decisions of 2026-12-25 (annual values)

Set by the implementing session (Claude) for issue #838; not owner decisions. D9 stays: no stage computes an annual
value. This section holds the reasons only. The measured values, methods and exclusions are in the data records
`bast_annual_factors_2024` and `mid2023_annual_person_factors`; the recommended value, its range and the rule per
indicator, with the list of what cannot be annualised yet, are in the catalogue setting `annualisation`.

- **Regional factors replace the Berlin assumption.** Ratio of all-days traffic to Monday-to-Friday traffic (the
  working-day column of the count comparison of issue #693) at the BASt stations of the study area, 2024. The Berlin pair
  stays as a comparison only; no source for it is on record.
- **One value per vehicle class; for cars the station median** (a judgement, ASSUMPTION). The median is the same on both
  road types, the weighted means are not, and weighting by the model's own road split puts the federal-road stations in
  place of all state, municipal and city roads, which have no station. The value may be slightly too low, so a report
  states the range. For heavy vehicles the weighted mean is kept, because the modelled truck traffic is mostly on
  motorways.
- **The modelled day, and the day of each factor** (the one statement of it; ADR-0106, "Universe statement"). The plans
  are drawn from MiD diaries of Monday to Friday without public holidays; school holidays are among them and MiD does not
  mark them. The controls steer participation to Tuesday to Thursday outside school holidays, so the modelled day is a
  normal weekday by construction for public holidays and only in expectation for school holidays. No source has exactly
  this day: the BASt working day is Monday to Friday outside school holidays, the MiD working day holds them. Both
  tables carry the other day as a variant.
- **Per-resident travel has its own factors, from MiD 2023** (`scripts/extract_mid_annual_person_factors.py`): all
  reporting days over the MiD working day above, with the legs of the plans (leg repairs of ADR-0279, no regular
  professional trips) and their treatment of unusable diaries on both sides.
  - *Why a range:* the model cuts a long trip at its border and keeps the inner part, which MiD cannot show. The lower end
    leaves trips over 100 km out, the upper end counts them whole. The centre counts each with its first 100 km, because
    that is the only one of the three readings that keeps a part; the 100 km are an ASSUMPTION.
  - *Why Germany:* the intervals of Lower Saxony are much wider, and all Germany values lie inside them.
  - *Strolls (review of 2026-12-31):* the model keeps a stroll that is not out-and-back at its start (ADR-0207), and the
    indicators sum the distances and times of the run archive, where its trip has none. For distances and times the factors
    therefore come from the readings that count such a stroll as a trip without km and minutes, by the model's own rules
    for legs with and without a detail code. If the indicators apply
    the stroll lengths one day (`docs/codebase/notes/leisure-loops.md`, "Loop lengths for analyses"), the readings with
    the full stroll length are the right ones.
  - *Known bias:* the model counts walks to stops and parked cars as walking, MiD does not. The factors for walk km (MB04)
    and active minutes (MB07) are therefore too high.
  - *Reverse:* take the other rows, or delete the table, its record, script and test and the paragraph in the setting
    `annualisation`.
- **Stations with fewer than 90 completely counted days are left out** (ASSUMPTION). The rule was set after looking at the
  day counts; the record shows that the weighted means hardly depend on it.
- **Rejected:** the weighted mean for cars (its weights are the station sites, and the model's weights lean on
  stations that do not stand for city streets; kept as the upper end of the range); a factor for all motor vehicles
  applied to cars (it mixes in the trucks' weekend drop); a factor per road type (the difference lies
  between the A2 and the other motorways, which TS01 does not separate, and most other roads have no station); the
  BASt working day with school holidays as denominator (the count comparison uses the one without; kept as a variant).
- **Effect on outputs:** none; only text and two reference tables. Reverse: restore the former text of the setting
  `annualisation` and delete the data record `bast_annual_factors_2024`, the three `bast_dz_2024_annual_factors_*` files
  and `scripts/build_bast_annual_factors.py` with its test.
